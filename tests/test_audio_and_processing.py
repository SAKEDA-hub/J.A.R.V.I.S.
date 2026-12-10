"""Tests for upgraded audio DSP/Silero VAD, STT hallucination filtering, and smart routing."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.core.daemon import JarvisDaemon
from jarvis.core.persona import PersonaEngine
from jarvis.core.phrases import INSTANT_ACTION_TOOLS
from jarvis.core.state import JarvisState, RuntimeState
from jarvis.router.model_router import ModelRouter
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import SafetyGuard
from jarvis.tools.registry import ToolOutcome, ToolRegistry
from jarvis.tts_stt.audio_io import (
    AudioIO,
    HighPassFilter,
    SAMPLE_RATE,
    StreamingSileroVAD,
    normalize_speech_audio,
)
from jarvis.tts_stt.stt import STTEngine, _clean_stt_text, _filter_whisper_segments
from jarvis.tts_stt.wake_word import WakeWordListener


def test_high_pass_filter_removes_dc_and_preserves_speech_tone() -> None:
    hpf = HighPassFilter()
    t = np.arange(SAMPLE_RATE, dtype=np.float32) / SAMPLE_RATE
    dc_plus_voice = 0.25 + 0.10 * np.sin(2.0 * np.pi * 440.0 * t)
    chunks = [hpf.process(dc_plus_voice[i : i + 1024]) for i in range(0, 1024 * 12, 1024)]
    settled = np.concatenate(chunks[2:])
    assert abs(float(np.mean(settled))) < 0.01
    rms = float(np.sqrt(np.mean(np.square(settled))))
    # 440 Hz sine of amplitude 0.10 has RMS ~0.0707
    assert 0.05 < rms < 0.09


def test_normalize_speech_audio_boosts_quiet_mic_and_ignores_silence() -> None:
    silence = np.zeros(4096, dtype=np.float32)
    out_silence = normalize_speech_audio(silence)
    assert float(np.max(np.abs(out_silence))) == 0.0

    t = np.arange(4096, dtype=np.float32) / SAMPLE_RATE
    quiet_voice = (0.02 * np.sin(2.0 * np.pi * 350.0 * t)).astype(np.float32)
    boosted = normalize_speech_audio(quiet_voice)
    assert float(np.max(np.abs(boosted))) > 0.08
    assert float(np.max(np.abs(boosted))) <= 1.0


def test_streaming_silero_vad_low_prob_on_silence() -> None:
    vad = StreamingSileroVAD()
    if not vad.available:
        pytest.skip("Silero VAD ONNX not available in this environment")
    silence_chunk = np.zeros(1024, dtype=np.float32)
    prob = vad.speech_prob(silence_chunk)
    assert 0.0 <= prob < 0.2


def test_audio_echo_cooldown() -> None:
    audio = AudioIO()
    assert audio.is_in_echo_cooldown(0.45) is False
    audio._last_playback_end = time.monotonic()
    assert audio.is_in_echo_cooldown(0.45) is True
    assert audio.remaining_echo_cooldown(0.45) > 0.0
    audio._last_playback_end = time.monotonic() - 1.0
    assert audio.is_in_echo_cooldown(0.45) is False


def test_stt_hallucination_and_noise_filters() -> None:
    assert _clean_stt_text("Субтитры сделал DimaTorzok") == ""
    assert _clean_stt_text("Спасибо за просмотр!") == ""
    assert _clean_stt_text("...") == ""
    assert _clean_stt_text("«Джарвис, открой браузер»") == "Джарвис, открой браузер"

    segs = [
        SimpleNamespace(text="Джарвис", no_speech_prob=0.88, avg_logprob=-1.2, compression_ratio=1.1),
        SimpleNamespace(text="Субтитры сделал", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=1.0),
        SimpleNamespace(text="повтор повтор повтор", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=3.1),
        SimpleNamespace(text="Открой терминал", no_speech_prob=0.05, avg_logprob=-0.25, compression_ratio=1.1),
    ]
    assert _filter_whisper_segments(segs) == "Открой терминал"


def test_wake_word_strips_repeated_prefix(tmp_path: Path) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    stt = STTEngine(cfg)

    async def _noop(_rem: str) -> None:
        return None

    ww = WakeWordListener(cfg, state, stt, on_wake=_noop)
    assert ww._match_wake_word("Джарвис, Джарвис, открой браузер") == (True, "открой браузер")
    assert ww._match_wake_word("Эй, Жарвис, сделай громче") == (True, "сделай громче")


@pytest.mark.asyncio
async def test_tier0_russian_numbers_fillers_and_question_guard(tmp_path: Path) -> None:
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

    # Spoken Russian numbers & polite fillers
    res = await tier0.try_handle("Пожалуйста, поставь громкость на двадцать пять")
    assert res.handled is True
    assert calls[-1] == ("control_volume", {"action": "set", "value": 25})

    res2 = await tier0.try_handle("Джарвис, Джарвис, сделай громкость пятьдесят пожалуйста")
    assert res2.handled is True
    assert calls[-1] == ("control_volume", {"action": "set", "value": 50})

    # Informational questions MUST NOT execute destructive/system actions
    assert (await tier0.try_handle("Как закрыть окно в hyprland?")).handled is False
    assert (await tier0.try_handle("Почему пропадает звук через 5 минут?")).handled is False
    assert (await tier0.try_handle("Почему зависло второе окно?")).handled is False

    # Specific music query delegates to Tier 1, bare "включи музыку" handled by Tier 0
    assert (await tier0.try_handle("Включи музыку Цоя")).handled is False
    res3 = await tier0.try_handle("Включи музыку")
    assert res3.handled is True
    assert calls[-1] == ("control_media", {"action": "play_pause"})

    # Fast local predicate skips cloud STT for clear Tier 0 commands only
    assert tier0.is_fast_local_command("сделай громче") is True
    assert tier0.is_fast_local_command("перейди на пятый стол") is True
    assert tier0.is_fast_local_command("как закрыть окно в hyprland") is False
    assert tier0.is_fast_local_command("открой ютуб и найди котиков") is False


@pytest.mark.asyncio
async def test_router_records_tier0_memory_and_does_not_escalate_questions_to_tier2(
    tmp_path: Path,
) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    persona = PersonaEngine()
    tools = ToolRegistry(cfg, safety, state)
    tier0 = Tier0Rules(cfg, tools)
    tier1 = Tier1FastBrain(cfg, persona, tools)

    async def _noop_done(_rec):
        return None

    tier2 = Tier2HeavyEngine(cfg, state, on_task_finished=_noop_done)
    tier2.launch = AsyncMock(return_value="TIER2_LAUNCHED")  # type: ignore[method-assign]
    tier1.ask = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(
            reply="Вот объяснение, сэр.",
            tokens=12,
            requires_confirmation=False,
            delegated=False,
            already_spoken=False,
        )
    )
    router = ModelRouter(cfg, safety, state, tier0, tier1, tier2, persona=persona)

    # Tier 0 turn gets recorded in PersonaEngine memory
    res_t0 = await router.route("Который час?")
    assert res_t0.tier == "L0"
    hist = persona.messages()
    assert len(hist) == 2
    assert hist[0]["role"] == "user" and "Который час" in hist[0]["content"]
    assert hist[1]["role"] == "assistant" and "Сейчас" in hist[1]["content"]

    # Question containing coding hint MUST stay on Tier 1, NOT launch Tier 2
    res_q = await router.route("Как написать скрипт на Python?")
    assert res_q.tier == "L1"
    tier2.launch.assert_not_awaited()
    tier1.ask.assert_awaited_once()


def test_instant_action_tools_excludes_informational_and_confirmation_tools() -> None:
    for unsafe_or_info in ("run_shell", "delete_path", "write_file", "system_power", "click_on_screen"):
        assert unsafe_or_info not in INSTANT_ACTION_TOOLS


@pytest.mark.asyncio
async def test_tier1_run_shell_returns_output_to_model_instead_of_short_circuit(
    tmp_path: Path,
) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    persona = PersonaEngine()
    tools = ToolRegistry(cfg, safety, state)

    tools.execute = AsyncMock(return_value=ToolOutcome(ok=True, message="Linux 6.18.0-arch1"))  # type: ignore[method-assign]
    tier1 = Tier1FastBrain(cfg, persona, tools)

    responses = [
        SimpleNamespace(
            status_code=200,
            json=lambda: {
                "usageMetadata": {"totalTokenCount": 40},
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"functionCall": {"name": "run_shell", "args": {"command": "uname -r"}}}
                            ]
                        }
                    }
                ],
            },
        ),
        SimpleNamespace(
            status_code=200,
            json=lambda: {
                "usageMetadata": {"totalTokenCount": 30},
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "Версия ядра — 6.18.0-arch1, сэр."}]
                        }
                    }
                ],
            },
        ),
    ]
    call_idx = 0

    async def fake_post(_api_key, _model, _payload):
        nonlocal call_idx
        resp = responses[call_idx]
        call_idx += 1
        return resp, ""

    tier1._post_gemini_with_fallback = fake_post  # type: ignore[method-assign]
    early_spoken: list[str] = []

    res = await tier1._ask_gemini(
        "fake-key",
        "gemini-3.1-flash-lite",
        "sys",
        [],
        "Какая версия ядра?",
        on_action_start=early_spoken.append,
    )
    assert call_idx == 2
    assert early_spoken == []
    assert "6.18.0" in res.reply
    assert res.already_spoken is False


@pytest.mark.asyncio
async def test_island_bridge_publishes_audio_level_while_listening(tmp_path: Path) -> None:
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    daemon = JarvisDaemon(root_dir=tmp_path, enable_audio_loops=False)
    daemon._island_state_path = tmp_path / "jarvis-island.json"
    daemon.state.subscribe(daemon._island_event_bridge)

    await daemon.state.set_state(JarvisState.LISTENING, "Слушаю вас, сэр...")
    await daemon.state.set_audio_level(0.65)
    snap = json.loads(daemon._island_state_path.read_text(encoding="utf-8"))
    assert snap["state"] == "listening"
    assert snap["audio_level"] == pytest.approx(0.65, abs=0.01)
