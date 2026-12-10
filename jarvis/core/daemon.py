"""J.A.R.V.I.S. Core Daemon — asyncio engine with Unix IPC + local WebSocket bridge."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import time
from pathlib import Path
from typing import Any

import websockets

from jarvis.core.config_manager import ConfigManager, atomic_write_text
from jarvis.core.memory_store import LocalMemoryStore
from jarvis.core.persona import PersonaEngine
from jarvis.core.phrases import all_precache_phrases, pick_phrase
from jarvis.core.state import BackgroundTaskRecord, JarvisState, RuntimeState
from jarvis.router.model_router import ModelRouter
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import SafetyGuard
from jarvis.tools import system_tools, telemetry_tools
from jarvis.tools.registry import ToolRegistry
from jarvis.tts_stt.audio_io import AudioIO, list_input_devices
from jarvis.tts_stt.stt import STTEngine
from jarvis.tts_stt.tts import TTSEngine
from jarvis.tts_stt.wake_word import WakeWordListener


def _sanitize_error(exc: Exception) -> str:
    """Mask query-string API keys from HTTP client error messages."""
    return re.sub(r"([?&]key=)[^&\s\"']+", r"\1***", str(exc))


class JarvisDaemon:
    """Native local brain orchestrating voice I/O, safety, routing, IPC, and WebSocket."""

    def __init__(self, root_dir: Path | None = None, enable_audio_loops: bool = True) -> None:
        self.cfg = ConfigManager(root_dir=root_dir)
        self.state = RuntimeState()
        self.memory = LocalMemoryStore(self.cfg)
        self.safety = SafetyGuard(self.cfg)
        self.persona = PersonaEngine()
        self.audio = AudioIO()
        self.stt = STTEngine(self.cfg)
        self.tts = TTSEngine(self.cfg, self.audio, on_error=self._on_tts_error)

        self.tools = ToolRegistry(self.cfg, self.safety, self.state)
        self.tier0 = Tier0Rules(self.cfg, self.tools)
        self.tier1 = Tier1FastBrain(self.cfg, self.persona, self.tools)
        self.tier2 = Tier2HeavyEngine(
            self.cfg,
            self.state,
            on_task_finished=self._on_tier2_finished,
            memory_store=self.memory,
        )
        self.tools.set_delegate_heavy(self.tier2.launch)

        self.router = ModelRouter(
            self.cfg,
            self.safety,
            self.state,
            self.tier0,
            self.tier1,
            self.tier2,
            persona=self.persona,
            memory_store=self.memory,
        )
        self.wake_listener = WakeWordListener(
            self.cfg,
            self.state,
            self.stt,
            on_wake=self._on_wake_triggered,
            audio=self.audio,
            should_skip_cloud_retranscribe=self.tier0.is_fast_local_command,
        )

        self._enable_audio_loops = enable_audio_loops
        self._voice_lock = asyncio.Lock()
        self._cmd_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._ipc_server: asyncio.AbstractServer | None = None
        self._ws_server: Any = None
        self._bg_loops: list[asyncio.Task[Any]] = []
        self._ipc_path = self.cfg.ipc_socket_path()
        self._island_state_path = self._ipc_path.parent / "jarvis-island.json"
        self._last_reply: str = ""
        self._done_at_ms: int = 0
        self._waking_to_listen: bool = False
        self._last_island_level_write: float = 0.0

    async def _persist_interaction_trace(
        self,
        *,
        route: str,
        status: str,
        latency_ms: int,
        tokens: int,
        prompt: str,
        response: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            router_cfg = self.cfg.config.get("router", {})
            if route == "L1":
                provider = str(router_cfg.get("tier1_provider", "unknown"))
                model = str(router_cfg.get("tier1_model", ""))
            elif route == "L2":
                provider = str(router_cfg.get("tier2_provider", "unknown"))
                model = str(router_cfg.get("tier2_model", ""))
            elif route == "MEMORY":
                provider, model = "sqlite", ""
            elif route == "L0":
                provider, model = "local", ""
            else:
                provider, model = route.lower(), ""
            await self.memory.record_interaction(
                project_path=self.memory.current_project(),
                route=route,
                provider=provider,
                status=status,
                latency_ms=latency_ms,
                tokens=tokens,
                prompt=prompt,
                response=response,
                metadata={**(metadata or {}), "model": model},
            )
        except Exception as exc:
            await self.state.add_log(
                "WARN", "memory", f"Не удалось сохранить след диалога ({type(exc).__name__})."
            )

    def _write_island_state(self, *, alive: bool = True) -> None:
        """Publish lightweight state JSON in-place so Qt FileView inotify triggers immediately."""
        try:
            pending = self.state.pending_confirmation
            if self.state.state in (JarvisState.THINKING, JarvisState.ERROR, JarvisState.AWAITING_CONFIRMATION):
                self._waking_to_listen = False
            drop_down = bool(
                alive and (self._waking_to_listen or self.state.state == JarvisState.LISTENING)
            )
            payload = {
                "alive": alive,
                "state": self.state.state.value if alive else "offline",
                "drop_down": drop_down,
                "status": self.state.status_message[:140] if alive else "Ядро остановлено",
                "last_reply": self._last_reply[:160],
                "wake_word": bool(self.state.wake_word_active),
                "mic_muted": bool(self.state.mic_muted),
                "audio_level": round(float(self.state.audio_level), 3),
                "pending": (
                    {"description": pending.description[:140], "id": pending.id}
                    if (alive and pending is not None)
                    else None
                ),
                "done_at": self._done_at_ms,
                "ts": int(time.time() * 1000),
            }
            raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            self._island_state_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(self._island_state_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
        except Exception:
            pass

    async def _island_event_bridge(self, payload: dict[str, Any]) -> None:
        ev_type = payload.get("type")
        if ev_type in ("state", "confirmation"):
            self._write_island_state(alive=True)
        elif ev_type == "audio_level":
            if self.state.state == JarvisState.LISTENING or float(payload.get("level", 0.0)) == 0.0:
                now = time.monotonic()
                if now - self._last_island_level_write >= 0.09 or float(payload.get("level", 0.0)) == 0.0:
                    self._last_island_level_write = now
                    self._write_island_state(alive=True)
        elif ev_type == "transcript_item":
            item = payload.get("item") or {}
            if item.get("role") == "assistant":
                self._last_reply = str(item.get("text", "")).strip()
                self._done_at_ms = int(time.time() * 1000)
                self._write_island_state(alive=True)

    def full_snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "runtime": self.state.snapshot(),
            "settings": self.cfg.snapshot(),
            "audit": self.safety.get_audit_log(),
            "audio_devices": list_input_devices(),
            "capabilities": {
                "local_whisper": self.stt.has_local_whisper(),
                "ipc_socket": str(self._ipc_path),
                "ws_enabled": bool(self.cfg.config.get("general", {}).get("ws_enabled", False)),
                "ws_url": (
                    f"ws://{self.cfg.config.get('general', {}).get('ws_host', '127.0.0.1')}:"
                    f"{self.cfg.config.get('general', {}).get('ws_port', 8765)}"
                    if self.cfg.config.get("general", {}).get("ws_enabled", False)
                    else ""
                ),
            },
        }

    async def start(self) -> None:
        self.cfg.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        if self.memory.initialization_error:
            await self.state.add_log(
                "WARN",
                "memory",
                f"Постоянная память недоступна ({self.memory.initialization_error}); голосовой помощник продолжит работу без неё.",
            )

        if self._ipc_path.exists():
            self._ipc_path.unlink(missing_ok=True)

        self._ipc_server = await asyncio.start_unix_server(
            self._handle_ipc_client, path=str(self._ipc_path)
        )
        os.chmod(self._ipc_path, 0o600)

        general = self.cfg.config.get("general", {})
        if general.get("ws_enabled", False):
            ws_host = str(general.get("ws_host", "127.0.0.1"))
            ws_port = int(general.get("ws_port", 8765))
            try:
                self._ws_server = await websockets.serve(self._handle_ws_client, ws_host, ws_port)
                await self.state.add_log("WARN", "core", "WebSocket bridge enabled without client authentication.")
            except OSError as exc:
                await self.state.add_log("WARN", "core", f"WebSocket port {ws_port} busy: {exc}")

        self.state.wake_word_active = bool(self.cfg.config.get("voice", {}).get("wake_word_enabled", True))
        self.state.subscribe(self._island_event_bridge)
        await self.state.add_log("INFO", "core", f"Unix IPC listening on {self._ipc_path}")

        self._bg_loops = [
            asyncio.create_task(self._telemetry_loop()),
            asyncio.create_task(self._confirmation_watcher_loop()),
        ]
        if self._enable_audio_loops:
            if self.stt.has_local_whisper():
                self._bg_loops.append(asyncio.create_task(self._preload_local_stt()))
            self._bg_loops.append(asyncio.create_task(self._prewarm_tts_cache()))
            self.wake_listener.start()

        idle_msg = (
            "Жду команду «Джарвис», сэр."
            if self.state.wake_word_active and self.stt.has_local_whisper()
            else "Все системы в норме, сэр."
        )
        await self.state.set_state(JarvisState.IDLE, idle_msg)
        self._write_island_state(alive=True)

    async def _prewarm_tts_cache(self) -> None:
        title = str(self.cfg.config.get("persona", {}).get("user_title", "сэр"))
        try:
            warmed = await self.tts.prewarm_cache(all_precache_phrases(title=title))
            if warmed:
                await self.state.add_log("INFO", "tts", f"Кэш быстрых фраз J.A.R.V.I.S. прогрет ({warmed} фраз).")
        except Exception as exc:
            await self.state.add_log("WARN", "tts", f"Прогрев кэша TTS пропущен: {exc}")

    async def _preload_local_stt(self) -> None:
        await self.state.add_log("INFO", "voice", "Загружаю локальную модель распознавания речи…")
        try:
            if await self.stt.preload_local_model():
                await self.state.add_log("INFO", "voice", "Локальная модель распознавания готова.")
        except Exception as exc:
            await self.state.add_log("WARN", "voice", f"Не удалось заранее загрузить Whisper: {exc}")

    async def stop(self) -> None:
        self._stop_event.set()
        self.state.unsubscribe(self._island_event_bridge)
        self._write_island_state(alive=False)
        await self.wake_listener.stop()
        await self.audio.stop_playback()
        await self.stt.aclose()
        await self.tier1.aclose()
        for task in self._bg_loops:
            task.cancel()
        if self._ipc_server:
            self._ipc_server.close()
            await self._ipc_server.wait_closed()
        if self._ws_server:
            self._ws_server.close()
            await self._ws_server.wait_closed()
        if self._ipc_path.exists():
            self._ipc_path.unlink(missing_ok=True)

    async def run_forever(self) -> None:
        await self.start()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._stop_event.set)
            except NotImplementedError:
                pass
        await self._stop_event.wait()
        await self.stop()

    async def _telemetry_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                data = await telemetry_tools.collect_telemetry()
                await self.state.set_telemetry(data)
            except Exception:
                pass
            await asyncio.sleep(2.5)

    async def _confirmation_watcher_loop(self) -> None:
        while not self._stop_event.is_set():
            pending = self.state.pending_confirmation
            if pending and time.time() > pending.expires_at:
                self.safety.record_audit(
                    pending.action_name, pending.category, "confirm", "expired", pending.details
                )
                await self.state.set_pending_confirmation(None)
                await self.state.set_state(JarvisState.IDLE, "Время ожидания подтверждения истекло.")
                await self.state.emit("audit_update", {"audit": self.safety.get_audit_log()})
            await asyncio.sleep(1.0)

    async def _on_tier2_finished(self, record: BackgroundTaskRecord) -> None:
        title = str(self.cfg.config.get("persona", {}).get("user_title", "сэр"))
        sfx = bool(self.cfg.config.get("general", {}).get("sound_effects", True))
        notify = bool(self.cfg.config.get("general", {}).get("desktop_notifications", True))

        if record.status == "completed":
            quality_summary = {
                "passed": "Ревью и автоматические проверки пройдены; нужен ваш итоговый просмотр.",
                "needs_human": "Нужна ручная проверка результата.",
                "not_applicable": "Готово.",
                "unknown": "Отчёт о проверках не найден; проверьте результат вручную.",
            }.get(record.quality_status, "Проверьте результат вручную.")
            summary = f"Задача «{record.title}» завершена. {quality_summary} {title}."
            await self.audio.play_chime("done", enabled=sfx)
            await system_tools.send_desktop_notification("J.A.R.V.I.S. — Задача готова", record.title, enabled=notify)
            await self.state.add_transcript("assistant", f"{summary}\n{record.output[:360]}", tier="L2")
            await self._speak_if_idle(summary)
        elif record.status == "failed":
            summary = f"Не удалось завершить задачу «{record.title}», {title}: {record.error[:120]}"
            await self.audio.play_chime("error", enabled=sfx)
            await system_tools.send_desktop_notification("J.A.R.V.I.S. — Ошибка задачи", record.error[:180], urgency="critical", enabled=notify)
            await self.state.add_transcript("assistant", summary, tier="L2")
            await self._speak_if_idle(summary)

    async def _on_tts_error(self, message: str) -> None:
        await self.state.add_log("ERROR", "tts", message)

    def _idle_status_text(self) -> str:
        title = str(self.cfg.config.get("persona", {}).get("user_title", "сэр"))
        if self.state.wake_word_active and self.stt.has_local_whisper():
            return f"Жду команду «Джарвис», {title}."
        return f"Готов к работе, {title}."

    async def _speak_if_idle(self, text: str, keep_state: JarvisState | None = None) -> None:
        if self._voice_lock.locked():
            return
        async with self._voice_lock:
            await self.state.set_state(JarvisState.SPEAKING, "Озвучиваю ответ...")
            try:
                await self.tts.speak(text)
            finally:
                if keep_state is not None:
                    await self.state.set_state(keep_state, "Слушаю вас, сэр...")
                else:
                    target = (
                        JarvisState.AWAITING_CONFIRMATION
                        if self.state.pending_confirmation
                        else JarvisState.IDLE
                    )
                    await self.state.set_state(target, self._idle_status_text())

    async def _on_wake_triggered(self, remainder: str) -> None:
        sfx = bool(self.cfg.config.get("general", {}).get("sound_effects", True))
        if remainder:
            self._waking_to_listen = False
            await self.audio.play_chime("wake", enabled=sfx)
            await self.process_text_command(remainder, speak=True)
        else:
            title = str(self.cfg.config.get("persona", {}).get("user_title", "сэр"))
            self._waking_to_listen = True
            await self.state.set_state(JarvisState.SPEAKING, "Слушаю вас, сэр...")
            await self.audio.play_chime("wake", enabled=sfx)
            await self._speak_if_idle(
                pick_phrase("wake", title=title),
                keep_state=JarvisState.LISTENING,
            )
            await asyncio.sleep(0.08)
            try:
                await self._voice_turn_pipeline(play_chime=False)
            finally:
                self._waking_to_listen = False
                self._write_island_state(alive=True)

    async def trigger_voice_capture(self, play_chime: bool = True) -> dict[str, Any]:
        """Start Push-to-Talk voice recording -> STT -> Router -> TTS."""
        if self.state.state == JarvisState.LISTENING:
            self.audio.request_stop_recording()
            return {"ok": True, "message": "Останавливаю запись..."}

        if self._voice_lock.locked():
            return {"ok": False, "message": "Джарвис уже обрабатывает команду."}

        # Transition immediately so WakeWordListener pauses before the pipeline starts
        await self.state.set_state(JarvisState.LISTENING, "Слушаю вас, сэр...")
        asyncio.create_task(self._voice_turn_pipeline(play_chime=play_chime))
        return {"ok": True, "message": "Слушаю, сэр."}

    async def _voice_turn_pipeline(self, play_chime: bool = True) -> None:
        async with self._voice_lock:
            sfx = bool(self.cfg.config.get("general", {}).get("sound_effects", True))
            voice_cfg = self.cfg.config.get("voice", {})
            await self.audio.stop_playback()
            if play_chime:
                await self.audio.play_chime("wake", enabled=sfx)
            await self.state.set_state(JarvisState.LISTENING, "Слушаю вас, сэр...")

            try:
                wav_bytes = await self.audio.record_utterance(
                    device=str(voice_cfg.get("input_device", "default")),
                    vad_threshold=float(voice_cfg.get("vad_energy_threshold", 0.014)),
                    silence_seconds=float(voice_cfg.get("vad_silence_seconds", 0.55)),
                    max_seconds=float(voice_cfg.get("max_record_seconds", 15.0)),
                    on_level=self.state.set_audio_level,
                )
                self._waking_to_listen = False
                if not wav_bytes:
                    await self.state.set_state(JarvisState.IDLE, self._idle_status_text())
                    return

                await self.state.set_state(JarvisState.THINKING, "Распознаю речь...")
                text = await self.stt.transcribe(wav_bytes)
                if not text:
                    await self.state.set_state(JarvisState.IDLE, self._idle_status_text())
                    return
            except Exception as exc:
                self._waking_to_listen = False
                safe_err = _sanitize_error(exc)
                await self.state.add_log("ERROR", "voice", safe_err)
                await self.state.add_transcript("assistant", f"Голосовой ввод недоступен: {safe_err}", tier="ERROR")
                await self.state.set_state(JarvisState.ERROR, f"Ошибка голоса: {safe_err}")
                await asyncio.sleep(1.5)
                await self.state.set_state(JarvisState.IDLE, self._idle_status_text())
                return

        await self.process_text_command(text, speak=True)

    async def process_text_command(self, text: str, speak: bool = True) -> dict[str, Any]:
        cleaned = text.strip()
        if not cleaned:
            return {"ok": False, "reply": ""}

        async with self._cmd_lock:
            return await self._process_text_command_locked(cleaned, speak=speak)

    async def _process_text_command_locked(self, cleaned: str, speak: bool = True) -> dict[str, Any]:

        self._waking_to_listen = False
        route_started = time.perf_counter()
        await self.state.add_transcript("user", cleaned)
        await self.state.set_state(JarvisState.THINKING, "Анализирую команду...")
        early_speak_task: asyncio.Task[Any] | None = None

        def _start_early_speak(phrase: str) -> None:
            nonlocal early_speak_task
            if speak and self._enable_audio_loops and early_speak_task is None:
                early_speak_task = asyncio.create_task(self._speak_if_idle(phrase))

        try:
            res = await self.router.route(
                cleaned,
                on_action_start=_start_early_speak if (speak and self._enable_audio_loops) else None,
            )
        except Exception as exc:
            safe_err = _sanitize_error(exc)
            await self.state.add_log("ERROR", "router", safe_err)
            res_msg = f"Произошла ошибка выполнения, сэр: {safe_err}"
            await self._persist_interaction_trace(
                route="ERROR",
                status="failed",
                latency_ms=int((time.perf_counter() - route_started) * 1000),
                tokens=0,
                prompt=cleaned,
                response=res_msg,
            )
            await self.state.add_transcript("assistant", res_msg, tier="ERROR")
            await self.state.set_state(JarvisState.IDLE, self._idle_status_text())
            return {"ok": False, "reply": res_msg}

        await self._persist_interaction_trace(
            route=res.tier,
            status="awaiting_confirmation" if res.requires_confirmation else "completed",
            latency_ms=res.latency_ms,
            tokens=res.tokens,
            prompt=cleaned,
            response=res.reply,
            metadata={
                "requires_confirmation": res.requires_confirmation,
                "already_spoken": res.already_spoken,
            },
        )

        await self.state.add_transcript(
            "assistant",
            res.reply,
            tier=res.tier,
            latency_ms=res.latency_ms,
            tokens=res.tokens,
        )
        await self.state.emit("audit_update", {"audit": self.safety.get_audit_log()})

        sfx = bool(self.cfg.config.get("general", {}).get("sound_effects", True))
        if res.requires_confirmation:
            await self.audio.play_chime("confirm", enabled=sfx)
            notify = bool(self.cfg.config.get("general", {}).get("desktop_notifications", True))
            await system_tools.send_desktop_notification(
                "J.A.R.V.I.S. — Требуется подтверждение",
                res.reply,
                urgency="critical",
                enabled=notify,
            )

        if early_speak_task is not None and res.already_spoken:
            await early_speak_task
        elif speak and self._enable_audio_loops:
            if early_speak_task is not None:
                await early_speak_task
            await self._speak_if_idle(res.reply)
        else:
            target = (
                JarvisState.AWAITING_CONFIRMATION
                if self.state.pending_confirmation
                else JarvisState.IDLE
            )
            await self.state.set_state(target, self._idle_status_text())

        return {
            "ok": True,
            "reply": res.reply,
            "tier": res.tier,
            "latency_ms": res.latency_ms,
            "requires_confirmation": res.requires_confirmation,
        }

    async def handle_command(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = str(req.get("cmd", "")).lower()

        if cmd == "get_snapshot":
            return self.full_snapshot()

        if cmd == "ping":
            return {"type": "pong", "ok": True, "state": self.state.state.value}

        if cmd == "ptt":
            return {"type": "ack", **(await self.trigger_voice_capture())}

        if cmd == "ask":
            text = str(req.get("text", ""))
            speak = bool(req.get("speak", True))
            result = await self.process_text_command(text, speak=speak)
            return {"type": "reply", **result}

        if cmd == "confirm_pending":
            result = await self.process_text_command("подтверждаю", speak=bool(req.get("speak", True)))
            return {"type": "reply", **result}

        if cmd == "cancel_pending":
            result = await self.process_text_command("отмена", speak=bool(req.get("speak", True)))
            return {"type": "reply", **result}

        if cmd == "toggle_mute":
            self.state.mic_muted = not self.state.mic_muted
            await self.state.set_state(self.state.state, "Микрофон заглушён." if self.state.mic_muted else "Микрофон активен.")
            return {"type": "ack", "ok": True, "mic_muted": self.state.mic_muted}

        if cmd == "toggle_wake_word":
            self.state.wake_word_active = not self.state.wake_word_active
            self.cfg.save_config_patch({"voice": {"wake_word_enabled": self.state.wake_word_active}})
            await self.state.set_state(self.state.state)
            await self.state.emit("settings_update", {"settings": self.cfg.snapshot()})
            return {"type": "ack", "ok": True, "wake_word_active": self.state.wake_word_active}

        if cmd == "stop_speaking":
            await self.audio.stop_playback()
            await self.state.set_state(JarvisState.IDLE, "Озвучка остановлена.")
            return {"type": "ack", "ok": True}

        if cmd == "clear_context":
            self.persona.clear()
            await self.state.add_log("INFO", "persona", "Контекст диалога очищен.")
            return {"type": "ack", "ok": True}

        if cmd == "update_config":
            patch = req.get("patch")
            if not isinstance(patch, dict):
                return {"type": "error", "ok": False, "message": "Invalid patch"}
            self.cfg.save_config_patch(patch)
            self.state.wake_word_active = bool(self.cfg.config.get("voice", {}).get("wake_word_enabled", True))
            await self.state.add_log("INFO", "config", "Настройки config.yaml сохранены и применены.")
            await self.state.emit("settings_update", {"settings": self.cfg.snapshot()})
            return {"type": "ack", "ok": True, "settings": self.cfg.snapshot()}

        if cmd == "update_permissions":
            perms = req.get("permissions")
            if not isinstance(perms, dict):
                return {"type": "error", "ok": False, "message": "Invalid permissions"}
            self.cfg.save_permissions(perms)
            await self.state.add_log("INFO", "safety", "Политика безопасности permissions.yaml обновлена.")
            await self.state.emit("settings_update", {"settings": self.cfg.snapshot()})
            return {"type": "ack", "ok": True, "settings": self.cfg.snapshot()}

        if cmd == "update_commands":
            commands_doc = req.get("commands")
            if not isinstance(commands_doc, dict):
                return {"type": "error", "ok": False, "message": "Invalid commands"}
            self.cfg.save_commands(commands_doc)
            await self.state.add_log("INFO", "commands", "Пользовательские команды commands.yaml обновлены.")
            await self.state.emit("settings_update", {"settings": self.cfg.snapshot()})
            return {"type": "ack", "ok": True, "settings": self.cfg.snapshot()}

        if cmd == "update_secrets":
            updates = req.get("secrets")
            if not isinstance(updates, dict):
                return {"type": "error", "ok": False, "message": "Invalid secrets"}
            masked = self.cfg.update_secrets({str(k): str(v) for k, v in updates.items()})
            await self.state.add_log("INFO", "config", "Ключи .env безопасно обновлены (chmod 600).")
            await self.state.emit("settings_update", {"settings": self.cfg.snapshot()})
            return {"type": "ack", "ok": True, "secrets": masked}

        if cmd == "test_voice":
            title = str(self.cfg.config.get("persona", {}).get("user_title", "сэр"))
            sample_text = str(
                req.get("text")
                or f"Добрый день, {title}. Голосовой модуль Джарвиса работает в штатном режиме."
            )
            asyncio.create_task(self._speak_if_idle(sample_text))
            return {"type": "ack", "ok": True}

        if cmd == "cancel_task":
            task_id = str(req.get("task_id", ""))
            ok = await self.tier2.cancel_task(task_id)
            return {"type": "ack", "ok": ok}

        if cmd == "shutdown_daemon":
            asyncio.get_running_loop().call_later(0.1, self._stop_event.set)
            return {"type": "ack", "ok": True, "message": "Останавливаю Jarvis Core..."}

        return {"type": "error", "ok": False, "message": f"Unknown command: {cmd}"}

    async def _handle_ipc_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        write_lock = asyncio.Lock()

        async def _send(payload: dict[str, Any]) -> None:
            raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            async with write_lock:
                writer.write(raw)
                await writer.drain()

        self.state.subscribe(_send)
        try:
            await _send(self.full_snapshot())
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    req = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    await _send({"type": "error", "ok": False, "message": "Malformed JSON"})
                    continue
                req_id = req.get("req_id")
                resp = await self.handle_command(req)
                if req_id is not None:
                    resp["req_id"] = req_id
                await _send(resp)
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            self.state.unsubscribe(_send)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_ws_client(self, websocket: Any) -> None:
        async def _send(payload: dict[str, Any]) -> None:
            await websocket.send(json.dumps(payload, ensure_ascii=False))

        self.state.subscribe(_send)
        try:
            await _send(self.full_snapshot())
            async for message in websocket:
                if isinstance(message, bytes):
                    # Binary WAV audio frame (ready for external/ESP32 clients!)
                    try:
                        text = await self.stt.transcribe(message)
                        if text:
                            await self.process_text_command(text, speak=True)
                    except Exception as exc:
                        await _send({"type": "error", "ok": False, "message": str(exc)})
                else:
                    try:
                        req = json.loads(message)
                    except json.JSONDecodeError:
                        continue
                    resp = await self.handle_command(req)
                    await _send(resp)
        except Exception:
            pass
        finally:
            self.state.unsubscribe(_send)


def main() -> None:
    daemon = JarvisDaemon()
    asyncio.run(daemon.run_forever())


if __name__ == "__main__":
    main()
