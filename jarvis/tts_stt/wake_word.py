"""Zero-token local wake-word listener (openWakeWord or local VAD + Whisper keyword spotter)."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Awaitable, Callable

import numpy as np

from jarvis.core.config_manager import ConfigManager
from jarvis.core.state import JarvisState, RuntimeState
from jarvis.tts_stt.audio_io import SAMPLE_RATE, pcm16_to_wav_bytes
from jarvis.tts_stt.stt import STTEngine

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None  # type: ignore[assignment]


class WakeWordListener:
    """Listens locally for 'Джарвис' / 'Jarvis' with 0 cloud tokens while idle."""

    def __init__(
        self,
        config_manager: ConfigManager,
        state: RuntimeState,
        stt: STTEngine,
        on_wake: Callable[[str], Awaitable[None]],
    ) -> None:
        self._cfg = config_manager
        self._state = state
        self._stt = stt
        self._on_wake = on_wake
        self._running = False
        self._task: asyncio.Task[Any] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _match_wake_word(self, text: str) -> tuple[bool, str]:
        wake_words = [
            str(w).lower().strip()
            for w in self._cfg.config.get("voice", {}).get("wake_words", ["джарвис", "jarvis"])
        ]
        low = text.lower().strip()
        for ww in wake_words:
            if not ww:
                continue
            idx = low.find(ww)
            if idx != -1:
                remainder = text[idx + len(ww) :].strip(" ,.!?:;-")
                return True, remainder
        # Fuzzy Russian phonetic matches for small Whisper models
        if re.search(r"\b(?:джарв\w*|jarv\w*|чарвис|жарвис)\b", low):
            cleaned = re.sub(r"^.*?\b(?:джарв\w*|jarv\w*|чарвис|жарвис)\b", "", text, flags=re.IGNORECASE)
            return True, cleaned.strip(" ,.!?:;-")
        return False, ""

    async def _loop(self) -> None:
        if sd is None:
            await self._state.add_log("WARN", "wake", "PortAudio недоступен: Wake Word отключён.")
            return

        # Try openWakeWord first if user installed it
        oww_model = None
        engine_pref = str(self._cfg.config.get("voice", {}).get("wake_word_engine", "auto")).lower()
        if engine_pref in ("auto", "openwakeword"):
            try:
                from openwakeword.model import Model as OWWModel  # type: ignore[import-not-found]
                oww_model = OWWModel()
                await self._state.add_log("INFO", "wake", "Активирован локальный движок openWakeWord (0 токенов).")
            except Exception:
                oww_model = None

        if oww_model is None and not self._stt.has_local_whisper():
            await self._state.add_log(
                "INFO",
                "wake",
                "Локальный Wake Word ожидает установки faster-whisper или openWakeWord. "
                "Push-to-Talk (Space в окне / Super+J) готов к работе.",
            )
            return

        if oww_model is None:
            await self._state.add_log(
                "INFO",
                "wake",
                "Активирован локальный VAD + faster-whisper детектор «Джарвис» (0 токенов в ожидании).",
            )

        while self._running:
            voice_cfg = self._cfg.config.get("voice", {})
            enabled = bool(voice_cfg.get("wake_word_enabled", True)) and self._state.wake_word_active
            if not enabled or self._state.mic_muted or self._state.state != JarvisState.IDLE:
                await asyncio.sleep(0.35)
                continue

            try:
                if oww_model is not None:
                    await self._listen_openwakeword(oww_model, voice_cfg)
                else:
                    await self._listen_local_vad_whisper(voice_cfg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._state.add_log("WARN", "wake", f"Wake listener pause: {exc}")
                await asyncio.sleep(2.0)

    async def _listen_openwakeword(self, oww_model: Any, voice_cfg: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=30)
        dev = voice_cfg.get("input_device", "default")
        dev_arg = None if dev in ("", "default") else dev
        thresh = float(voice_cfg.get("wake_sensitivity", 0.55))

        def _cb(indata: np.ndarray, frames: int, t: Any, status: Any) -> None:
            pcm16 = np.clip(indata[:, 0] * 32767.0, -32768, 32767).astype(np.int16)
            try:
                loop.call_soon_threadsafe(q.put_nowait, pcm16)
            except Exception:
                pass

        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=1280, device=dev_arg, callback=_cb
        ):
            while self._running and self._state.state == JarvisState.IDLE and self._state.wake_word_active and not self._state.mic_muted:
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=0.3)
                except asyncio.TimeoutError:
                    continue
                preds = oww_model.predict(chunk)
                if any(score >= thresh for score in preds.values()):
                    oww_model.reset()
                    await self._on_wake("")
                    return

    async def _listen_local_vad_whisper(self, voice_cfg: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=60)
        dev = voice_cfg.get("input_device", "default")
        dev_arg = None if dev in ("", "default") else dev
        vad_thresh = float(voice_cfg.get("vad_energy_threshold", 0.015)) * 1.2

        def _cb(indata: np.ndarray, frames: int, t: Any, status: Any) -> None:
            try:
                loop.call_soon_threadsafe(q.put_nowait, indata[:, 0].copy())
            except Exception:
                pass

        buf: list[np.ndarray] = []
        triggered = False
        quiet_chunks = 0

        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=1600, device=dev_arg, callback=_cb
        ):
            while self._running and self._state.state == JarvisState.IDLE and self._state.wake_word_active and not self._state.mic_muted:
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue
                rms = float(np.sqrt(np.mean(np.square(chunk))))
                if rms >= vad_thresh:
                    triggered = True
                    quiet_chunks = 0
                    buf.append(chunk)
                elif triggered:
                    buf.append(chunk)
                    quiet_chunks += 1
                    if quiet_chunks >= 7 or len(buf) >= 35:  # ~0.7s silence or 3.5s max burst
                        break

        if not buf or len(buf) < 4:
            return

        audio = np.concatenate(buf)
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        wav_bytes = pcm16_to_wav_bytes(pcm16)
        text = await self._stt.transcribe(wav_bytes)
        if not text:
            return
        matched, remainder = self._match_wake_word(text)
        if matched:
            await self._on_wake(remainder)
