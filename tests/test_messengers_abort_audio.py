"""Tests for mid-task abort/shutdown, D-Bus messenger notifications, contact messaging, Piper TTS fallback, and audio DSP."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.core.daemon import JarvisDaemon
from jarvis.core.state import JarvisState, RuntimeState
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.safety.guard import SafetyGuard
from jarvis.tools import messenger_tools
from jarvis.tools.registry import ToolOutcome, ToolRegistry
from jarvis.tts_stt.audio_io import HighPassFilter, SAMPLE_RATE, normalize_speech_audio, resample_to_16k
from jarvis.tts_stt.tts import TTSEngine


def test_dbus_notify_parser_and_messenger_classifier() -> None:
    sample_block = [
        'method call time=1796892391.318 sender=:1.5837 -> destination=:1.16 serial=9 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify',
        '   string "Telegram Desktop"',
        '   uint32 0',
        '   string ""',
        '   string "Алексей"',
        '   string "<b>Привет!</b> Ты свободен сегодня?"',
        '   array [',
        '   ]',
        '   array [',
        '      dict entry(',
        '         string "desktop-entry"',
        '         variant             string "org.telegram.desktop"',
        '      )',
        '   ]',
    ]
    parsed = messenger_tools.parse_dbus_notify_block(sample_block)
    assert parsed is not None
    app_name, summary, body, desktop_entry = parsed
    assert app_name == "Telegram Desktop"
    assert summary == "Алексей"
    assert desktop_entry == "org.telegram.desktop"

    classified = messenger_tools.classify_notification(app_name, summary, body, desktop_entry)
    assert classified is not None
    mkey, mname, sender, text = classified
    assert (mkey, mname, sender) == ("telegram", "Telegram", "Алексей")
    assert text == "Привет! Ты свободен сегодня?"

    # Browser web notification for WhatsApp is detected cleanly
    wa = messenger_tools.classify_notification("Chromium", "WhatsApp: Мама", "Позвони вечером")
    assert wa == ("whatsapp", "WhatsApp", "Мама", "Позвони вечером")

    # Jarvis's own notifications and OS alerts must NEVER be announced as messenger messages
    assert messenger_tools.classify_notification("J.A.R.V.I.S.", "Напоминание", "Чай готов") is None
    assert messenger_tools.classify_notification("Spotify", "Now Playing", "Track") is None


@pytest.mark.asyncio
async def test_messenger_inbox_open_last_and_confirm_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    inbox = messenger_tools.MessengerInbox()
    tools = ToolRegistry(cfg, safety, state, messenger_inbox=inbox)

    msg = inbox.record("telegram", "Telegram", "Telegram Desktop", "Максим", "Жду тебя в 7")
    assert msg is not None
    # Duplicate within 5 seconds is ignored
    assert inbox.record("telegram", "Telegram", "Telegram Desktop", "Максим", "Жду тебя в 7") is None

    # List incoming messages
    list_res = await tools.execute("list_incoming_messages", {})
    assert list_res.ok is True
    assert "Максим" in list_res.message
    assert "Жду тебя в 7" in list_res.message

    # Open last message targets Максим in Telegram
    open_mock = AsyncMock(return_value="Открыл чат с «Максим» в Telegram.")
    monkeypatch.setattr(messenger_tools, "open_messenger_chat", open_mock)
    open_res = await tools.execute("open_last_message", {})
    assert open_res.ok is True
    open_mock.assert_awaited_once()
    assert open_mock.call_args.args[:2] == ("telegram", "Максим")

    # Sending message requires mandatory confirmation by default!
    send_res = await tools.execute(
        "send_messenger_message",
        {"reply_to_last": True, "message": "Буду вовремя!"},
    )
    assert send_res.requires_confirmation is True
    assert state.pending_confirmation is not None
    assert state.pending_confirmation.category == "messenger_send"
    assert "Максим" in state.pending_confirmation.description
    assert "Буду вовремя!" in state.pending_confirmation.description


@pytest.mark.asyncio
async def test_tier0_stop_shutdown_and_messenger_shortcuts(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    tools = ToolRegistry(cfg, safety, state)

    calls: list[tuple[str, dict]] = []

    async def fake_exec(name: str, args: dict) -> ToolOutcome:
        calls.append((name, args))
        return ToolOutcome(ok=True, message="OK")

    tools.execute = fake_exec  # type: ignore[method-assign]
    tier0 = Tier0Rules(cfg, tools)

    # Bare "отмена" / "стоп" handled locally (0 tokens), never sent to LLM!
    r_stop = await tier0.try_handle("отмена отмена")
    assert r_stop.handled is True
    assert calls[-1][0] == "abort_current_task"

    # Voice shutdown of Jarvis daemon itself
    r_sd = await tier0.try_handle("Джарвис, шатдаун")
    assert r_sd.handled is True
    assert calls[-1][0] == "shutdown_jarvis"

    # Laptop shutdown MUST still route to system_power (NOT shutdown_jarvis)!
    r_pc = await tier0.try_handle("выключи компьютер")
    assert r_pc.handled is True
    assert calls[-1] == ("system_power", {"action": "shutdown"})

    # Incoming messenger shortcuts
    r_who = await tier0.try_handle("Кто мне писал?")
    assert r_who.handled is True
    assert calls[-1] == ("list_incoming_messages", {})

    r_open = await tier0.try_handle("Открой его")
    assert r_open.handled is True
    assert calls[-1] == ("open_last_message", {})


@pytest.mark.asyncio
async def test_daemon_abort_interrupts_running_task_over_same_ipc_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JARVIS_IPC_SOCKET", raising=False)
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    daemon = JarvisDaemon(root_dir=tmp_path, enable_audio_loops=False)
    daemon.cfg.save_config_patch({"general": {"ipc_socket": "runtime/jarvis.ipc"}})
    daemon._ipc_path = daemon.cfg.ipc_socket_path()
    daemon._island_state_path = daemon._ipc_path.parent / "jarvis-island.json"

    started = asyncio.Event()

    async def slow_route(*args, **kwargs):
        started.set()
        await asyncio.sleep(10.0)

    daemon.router.route = slow_route  # type: ignore[method-assign]

    await daemon.start()
    try:
        sock = tmp_path / "runtime" / "jarvis.ipc"
        reader, writer = await asyncio.open_unix_connection(str(sock))
        try:
            # Consume initial snapshot
            await asyncio.wait_for(reader.readline(), timeout=3.0)

            # 1. Start a long-running ask command
            writer.write(
                (json.dumps({"cmd": "ask", "text": "длинная задача", "speak": False, "req_id": "ask-1"}) + "\n").encode()
            )
            await writer.drain()
            await asyncio.wait_for(started.wait(), timeout=2.0)

            # 2. Send abort_task over the SAME persistent IPC socket while ask-1 is running!
            writer.write(
                (json.dumps({"cmd": "abort_task", "cancel_background": True, "req_id": "abort-1"}) + "\n").encode()
            )
            await writer.drain()

            seen: dict[str, dict] = {}
            deadline = asyncio.get_running_loop().time() + 3.0
            while ("abort-1" not in seen or "ask-1" not in seen) and asyncio.get_running_loop().time() < deadline:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                msg = json.loads(line.decode())
                if "req_id" in msg:
                    seen[msg["req_id"]] = msg

            assert seen["abort-1"]["ok"] is True
            assert seen["abort-1"]["aborted"] is True
            assert seen["ask-1"]["aborted"] is True
            assert daemon.state.state == JarvisState.IDLE
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await daemon.stop()


@pytest.mark.asyncio
async def test_tts_cascades_from_edge_failure_to_local_piper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    fake_model = tmp_path / "models" / "piper" / "ru_RU-dmitri-medium.onnx"
    fake_model.parent.mkdir(parents=True, exist_ok=True)
    fake_model.write_bytes(b"FAKE_ONNX")
    cfg.save_config_patch({"tts": {"provider": "edge_tts", "piper_model_path": str(fake_model)}})

    audio = AsyncMock()
    audio.cancel_generation = 0
    tts = TTSEngine(cfg, audio)

    class FailingEdge:
        def __init__(self, *args, **kwargs):
            pass

        async def save(self, out_path: str) -> None:
            raise TimeoutError("edge timeout")

    async def fake_piper(text: str, tts_cfg: dict) -> Path:
        p = tmp_path / "piper_out.wav"
        p.write_bytes(b"RIFF" + b"\x00" * 60)
        return p

    monkeypatch.setattr("jarvis.tts_stt.tts.edge_tts.Communicate", FailingEdge)
    monkeypatch.setattr(tts, "_synth_piper", fake_piper)

    await tts.speak("Проверка резервного голоса, сэр.")
    audio.play_file.assert_awaited_once()


def test_butterworth_hpf_resampler_and_noise_gated_agc() -> None:
    # 48 kHz -> 16 kHz decimation preserves signal length cleanly
    sig48 = np.sin(2.0 * np.pi * 440.0 * np.arange(4800, dtype=np.float32) / 48000.0).astype(np.float32)
    sig16 = resample_to_16k(sig48, 48000)
    assert sig16.size == 1600

    # Butterworth 95 Hz HPF strongly rejects 30 Hz rumble while preserving 440 Hz speech
    hpf = HighPassFilter()
    t = np.arange(SAMPLE_RATE, dtype=np.float32) / SAMPLE_RATE
    rumble = 0.25 * np.sin(2.0 * np.pi * 30.0 * t).astype(np.float32)
    speech = 0.10 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    out_r = hpf.process(rumble)[4000:]
    hpf.reset()
    out_s = hpf.process(speech)[4000:]
    assert float(np.sqrt(np.mean(out_r**2))) < 0.025
    assert 0.06 < float(np.sqrt(np.mean(out_s**2))) < 0.08

    # Noise-gated AGC attenuates quiet background tail while boosting speech
    quiet_tail = (0.004 * np.random.default_rng(42).standard_normal(4000)).astype(np.float32)
    voice_seg = (0.025 * np.sin(2.0 * np.pi * 380.0 * np.arange(4000, dtype=np.float32) / SAMPLE_RATE)).astype(np.float32)
    combined = np.concatenate([quiet_tail, voice_seg, quiet_tail])
    norm = normalize_speech_audio(combined)
    voice_rms = float(np.sqrt(np.mean(norm[4200:7800] ** 2)))
    tail_rms = float(np.sqrt(np.mean(norm[:3200] ** 2)))
    assert voice_rms > tail_rms * 5.0
