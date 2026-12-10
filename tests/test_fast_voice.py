"""Tests for fast Iron Man phrases, TTS cache, Tier 0 compound commands, and WakeWord matching."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.core.phrases import PHRASES, all_precache_phrases
from jarvis.core.state import RuntimeState
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.safety.guard import SafetyGuard
from jarvis.tools.registry import ToolOutcome, ToolRegistry
from jarvis.tts_stt.stt import STTEngine
from jarvis.tts_stt.tts import TTSEngine
from jarvis.tts_stt.wake_word import WakeWordListener


@pytest.mark.asyncio
async def test_tier0_compound_app_and_ordinal_workspace(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    tools = ToolRegistry(cfg, safety, state)

    executed: list[tuple[str, dict]] = []

    async def fake_execute(name: str, args: dict) -> ToolOutcome:
        executed.append((name, args))
        return ToolOutcome(ok=True, message="OK")

    tools.execute = fake_execute  # type: ignore[method-assign]
    tier0 = Tier0Rules(cfg, tools)

    res = await tier0.try_handle("Джадис, открой браузер в пятом окне.")
    assert res.handled is True
    assert executed == [
        ("hyprland_action", {"dispatcher": "workspace", "arg": "5"}),
        ("launch_app", {"app_name": "браузер"}),
    ]
    assert res.reply in PHRASES["app_launch"]


@pytest.mark.asyncio
async def test_tts_cache_hits_on_repeated_iron_man_phrase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    cfg.save_config_patch({"tts": {"provider": "edge_tts", "rate": "+0%", "pitch": "+0Hz"}})
    audio = AsyncMock()
    tts = TTSEngine(cfg, audio)

    synth_count = 0

    class FakeCommunicate:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def save(self, out_path: str) -> None:
            nonlocal synth_count
            synth_count += 1
            Path(out_path).write_bytes(b"FAKE_MP3")

    monkeypatch.setattr("jarvis.tts_stt.tts.edge_tts.Communicate", FakeCommunicate)

    await tts.speak("Будет сделано, сэр.")
    await tts.speak("Будет сделано, сэр.")

    assert synth_count == 1
    assert audio.play_file.await_count == 2


def test_wake_word_fuzzy_russian_matching(tmp_path: Path) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    stt = STTEngine(cfg)

    async def _noop(_rem: str) -> None:
        return None

    ww = WakeWordListener(cfg, state, stt, on_wake=_noop)
    assert ww._match_wake_word("Джарвис, открой браузер") == (True, "открой браузер")
    assert ww._match_wake_word("Джадис громче") == (True, "громче")
    assert ww._match_wake_word("Жарвис") == (True, "")
    assert ww._match_wake_word("просто обычный разговор") == (False, "")
    assert len(all_precache_phrases()) >= 10


@pytest.mark.asyncio
async def test_complex_and_typing_commands_delegate_to_llm(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    tools = ToolRegistry(cfg, safety, state)
    tier0 = Tier0Rules(cfg, tools)

    assert (await tier0.try_handle("Напиши привет как дела")).handled is False
    assert (await tier0.try_handle("Открой ютуб и найди железный человек")).handled is False
    assert (await tier0.try_handle("Перенеси окно на 5 рабочий стол и открой браузер")).handled is False


@pytest.mark.asyncio
async def test_tier0_speaks_before_executing_action(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    tools = ToolRegistry(cfg, safety, state)
    order: list[str] = []

    async def fake_execute(name: str, args: dict) -> ToolOutcome:
        order.append(f"exec:{name}")
        return ToolOutcome(ok=True, message="OK")

    tools.execute = fake_execute  # type: ignore[method-assign]
    tier0 = Tier0Rules(cfg, tools)

    res = await tier0.try_handle(
        "Перенеси на пятый рабочий стол",
        on_action_start=lambda phrase: order.append(f"speak:{phrase}"),
    )
    assert res.handled is True
    assert res.already_spoken is True
    assert order[0].startswith("speak:")
    assert order[1] == "exec:hyprland_action"


@pytest.mark.asyncio
async def test_tier0_switch_me_vs_move_window_and_lua_dispatch(tmp_path: Path) -> None:
    from jarvis.tools.system_tools import build_hyprland_lua_dispatch

    assert build_hyprland_lua_dispatch("workspace", "5") == 'hl.dsp.focus({ workspace = "5" })'
    assert (
        build_hyprland_lua_dispatch("movetoworkspace", "5")
        == 'hl.dsp.window.move({ workspace = "5", follow = true })'
    )
    assert build_hyprland_lua_dispatch("killactive", "") == "hl.dsp.window.close()"

    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    tools = ToolRegistry(cfg, safety, state)
    calls: list[tuple[str, dict]] = []

    async def fake_execute(name: str, args: dict) -> ToolOutcome:
        calls.append((name, args))
        return ToolOutcome(ok=True, message="OK")

    tools.execute = fake_execute  # type: ignore[method-assign]
    tier0 = Tier0Rules(cfg, tools)

    await tier0.try_handle("Джарвис перенеси меня на пятый рабочий стол")
    assert calls[-1] == ("hyprland_action", {"dispatcher": "workspace", "arg": "5"})

    await tier0.try_handle("Джарвис перенеси окно на третий рабочий стол")
    assert calls[-1] == ("hyprland_action", {"dispatcher": "movetoworkspace", "arg": "3"})


@pytest.mark.asyncio
async def test_island_state_bridge_syncs_state_and_resets_drop_down(tmp_path: Path) -> None:
    import json
    from jarvis.core.daemon import JarvisDaemon
    from jarvis.core.state import JarvisState

    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    daemon = JarvisDaemon(root_dir=tmp_path, enable_audio_loops=False)
    daemon._island_state_path = tmp_path / "jarvis-island.json"
    daemon.state.subscribe(daemon._island_event_bridge)

    daemon._waking_to_listen = True
    await daemon.state.set_state(JarvisState.LISTENING, "Слушаю вас, сэр...")
    snap1 = json.loads(daemon._island_state_path.read_text(encoding="utf-8"))
    assert snap1["state"] == "listening"
    assert snap1["drop_down"] is True

    await daemon.state.set_state(JarvisState.THINKING, "Анализирую команду...")
    snap2 = json.loads(daemon._island_state_path.read_text(encoding="utf-8"))
    assert snap2["state"] == "thinking"
    assert snap2["drop_down"] is False

    await daemon.state.add_transcript("assistant", "Переключаю, сэр.", tier="L0")
    await daemon.state.set_state(JarvisState.IDLE, "Жду команду «Джарвис», сэр.")
    snap3 = json.loads(daemon._island_state_path.read_text(encoding="utf-8"))
    assert snap3["state"] == "idle"
    assert snap3["drop_down"] is False
    assert snap3["last_reply"] == "Переключаю, сэр."
    assert snap3["done_at"] > 0
