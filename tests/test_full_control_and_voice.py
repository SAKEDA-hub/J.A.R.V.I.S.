"""Tests for full laptop control tools, confirmation guardrails, Q&A routing, and Gemini/Edge TTS."""

from __future__ import annotations

import base64
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.core.persona import PersonaEngine
from jarvis.core.state import RuntimeState
from jarvis.router.model_router import ModelRouter
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import Decision, SafetyGuard
from jarvis.tools.registry import ToolOutcome, ToolRegistry
from jarvis.tts_stt.tts import TTSEngine, _parse_audio_mime, _pcm16_bytes_to_wav


@pytest.fixture
def env_bundle(tmp_path: Path):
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
    tools.set_delegate_heavy(tier2.launch)
    router = ModelRouter(cfg, safety, state, tier0, tier1, tier2, persona=persona)
    return cfg, state, safety, tools, tier0, tier1, router


def test_safety_word_boundaries_and_cancel_precedence(env_bundle) -> None:
    _, _, safety, _, _, _, _ = env_bundle

    # Short phrases must not falsely match inside other words
    assert safety.matches_confirm_phrase("данные о погоде") is False
    assert safety.matches_cancel_phrase("включи интернет") is False

    # Natural Russian confirmation and cancellation work cleanly
    assert safety.matches_confirm_phrase("Да") is True
    assert safety.matches_confirm_phrase("Да, сэр!") is True
    assert safety.matches_confirm_phrase("Давай") is True
    assert safety.matches_cancel_phrase("Нет") is True
    assert safety.matches_cancel_phrase("Отмена") is True

    # Cancel ALWAYS takes precedence over confirm in ambiguous utterances
    assert safety.matches_cancel_phrase("да нет, не надо") is True
    assert safety.matches_confirm_phrase("да нет, не надо") is False


def test_safety_shell_confirm_and_readonly_rules(env_bundle) -> None:
    _, _, safety, _, _, _, _ = env_bundle

    # Safe readonly inspection commands stay ALLOW
    assert safety.evaluate_shell("ip addr").decision == Decision.ALLOW
    assert safety.evaluate_shell("nmcli radio wifi").decision == Decision.ALLOW
    assert safety.evaluate_shell("omarchy version").decision == Decision.ALLOW
    assert safety.evaluate_shell("pacman -Q").decision == Decision.ALLOW

    # Sensitive / mutating / unrecognized shell commands require CONFIRM
    assert safety.evaluate_shell("pkexec pacman -Syu").decision == Decision.CONFIRM
    assert safety.evaluate_shell("kill 1234").decision == Decision.CONFIRM
    assert safety.evaluate_shell("omarchy pkg add htop").decision == Decision.CONFIRM
    assert safety.evaluate_shell("nmcli radio wifi off").decision == Decision.CONFIRM
    assert safety.evaluate_shell("touch ~/something.txt").decision == Decision.CONFIRM

    # Catastrophic commands remain HARD DENY
    assert safety.evaluate_shell("rm -rf /").decision == Decision.DENY


@pytest.mark.asyncio
async def test_sensitive_ui_click_and_wifi_off_require_confirmation(env_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    _, state, _, tools, _, _, _ = env_bundle

    # Normal click_and_type executes immediately
    monkeypatch.setattr(tools, "_vision_click_and_type", AsyncMock(return_value="Кликнул и ввёл"))
    ok_res = await tools.execute(
        "click_and_type",
        {"target": "строка поиска YouTube", "text": "железный человек", "press_enter": True},
    )
    assert ok_res.ok is True
    assert ok_res.requires_confirmation is False

    # Sensitive UI click (payment / account deletion) requires mandatory confirmation
    pay_res = await tools.execute("click_on_screen", {"target": "кнопка Оплатить заказ"})
    assert pay_res.requires_confirmation is True
    assert state.pending_confirmation is not None
    assert state.pending_confirmation.category == "sensitive_ui_action"

    # Disabling Wi-Fi requires mandatory confirmation
    await state.set_pending_confirmation(None)
    wifi_res = await tools.execute("control_network", {"action": "wifi_off"})
    assert wifi_res.requires_confirmation is True
    assert state.pending_confirmation is not None
    assert state.pending_confirmation.category == "network_toggle_off"


@pytest.mark.asyncio
async def test_location_and_timer_tools(env_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, _, _, tools, _, _, _ = env_bundle

    # Save explicit location and read it back
    set_res = await tools.execute("set_location", {"city": "Алматы", "district": "Бостандыкский", "region": "Алматы"})
    assert set_res.ok is True
    assert cfg.config["location"]["city"] == "Алматы"

    monkeypatch.setattr(
        "jarvis.tools.dev_tools.resolve_user_location",
        AsyncMock(return_value={"city": "Алматы", "district": "Бостандыкский", "region": "Алматы", "country": "KZ", "timezone": "Asia/Almaty", "lat": "43.23", "lon": "76.89"}),
    )
    loc_res = await tools.execute("get_location", {})
    assert loc_res.ok is True
    assert "Алматы" in loc_res.message
    assert "Asia/Almaty" in loc_res.message

    # Spoken timer callback wiring
    timers: list[tuple[int, str]] = []

    async def fake_timer(seconds: int, label: str) -> str:
        timers.append((seconds, label))
        return f"Таймер «{label}» поставлен на {seconds} сек."

    tools.set_schedule_timer(fake_timer)
    t_res = await tools.execute("set_timer", {"seconds": 180, "label": "чай"})
    assert t_res.ok is True
    assert timers == [(180, "чай")]


@pytest.mark.asyncio
async def test_tier0_ordinary_questions_delegate_and_new_shortcuts_work(env_bundle) -> None:
    _, _, _, tools, tier0, _, _ = env_bundle
    calls: list[tuple[str, dict]] = []

    async def fake_exec(name: str, args: dict) -> ToolOutcome:
        calls.append((name, args))
        return ToolOutcome(ok=True, message="OK")

    tools.execute = fake_exec  # type: ignore[method-assign]

    # Ordinary questions containing device words MUST go to Tier 1 LLM, never execute actions!
    for q in (
        "Какая скорость звука в воздухе?",
        "Сколько планет в солнечной системе?",
        "Кто изобрёл браузер?",
        "Когда появилась музыка?",
        "Что такое фотосинтез?",
        "Переведи слово свобода на английский",
    ):
        assert (await tier0.try_handle(q)).handled is False, f"Tier 0 hijacked question: {q}"

    # Location shortcut
    r_loc = await tier0.try_handle("Где я нахожусь?")
    assert r_loc.handled is True
    assert calls[-1] == ("get_location", {})

    # Night light shortcut
    r_nl = await tier0.try_handle("Включи ночной свет")
    assert r_nl.handled is True
    assert calls[-1] == ("toggle_nightlight", {})

    # Quick voice timer shortcut
    r_tm = await tier0.try_handle("Поставь таймер на 5 минут проверить чайник")
    assert r_tm.handled is True
    assert calls[-1] == ("set_timer", {"seconds": 300, "label": "проверить чайник"})


def test_tts_speech_cleaner_and_chunker() -> None:
    raw = "Привет! **J.A.R.V.I.S.** проверил [сайт](https://example.com/a/b): сейчас -8°C, ветер 15 km/h, свободно 42 GB 🚀"
    cleaned = TTSEngine._clean_for_speech(raw)
    assert "Джарвис" in cleaned
    assert "J.A.R.V.I.S" not in cleaned
    assert "https://" not in cleaned
    assert "-8 градусов" in cleaned
    assert "километров в час" in cleaned
    assert "гигабайт" in cleaned
    assert "🚀" not in cleaned

    long_text = (
        "Фотосинтез — это процесс, с помощью которого растения преобразуют солнечный свет в химическую энергию. "
        "Во время этого процесса они поглощают углекислый газ и воду, образуя глюкозу и выделяя кислород. "
        "Именно благодаря фотосинтезу в атмосфере Земли поддерживается кислород, необходимый для жизни."
    )
    chunks = TTSEngine._split_speech_chunks(long_text)
    assert len(chunks) >= 2
    assert " ".join(chunks) == long_text


@pytest.mark.asyncio
async def test_gemini_tts_l16_wav_wrapping_and_edge_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    cfg.save_config_patch({"tts": {"provider": "gemini_tts", "gemini_voice": "Charon"}})
    cfg.secrets["GEMINI_API_KEY"] = "test-key"

    # 1. Verify raw L16 PCM -> valid WAV wrapping
    kind, rate, ch = _parse_audio_mime("audio/l16; rate=24000; channels=1")
    assert (kind, rate, ch) == ("l16", 24000, 1)
    wav_bytes = _pcm16_bytes_to_wav(b"\x00\x00" * 100, sample_rate=24000, channels=1)
    assert wav_bytes.startswith(b"RIFF")

    # 2. Verify Gemini TTS synthesis succeeds, caches, and plays
    audio = AsyncMock()
    audio.cancel_generation = 0
    tts = TTSEngine(cfg, audio)

    fake_b64 = base64.b64encode(b"\x01\x00" * 400).decode("ascii")
    post_count = 0

    class FakeClient:
        is_closed = False

        async def post(self, *args, **kwargs):
            nonlocal post_count
            post_count += 1
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "inlineData": {
                                            "mimeType": "audio/l16; rate=24000; channels=1",
                                            "data": fake_b64,
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

        async def aclose(self):
            pass

    monkeypatch.setattr(tts, "_get_client", lambda: FakeClient())

    await tts.speak("Слушаю вас, сэр.")
    await tts.speak("Слушаю вас, сэр.")
    assert post_count == 1
    assert audio.play_file.await_count == 2

    # 3. Verify seamless fallback to Edge-TTS when Gemini TTS returns 503
    class FailingGeminiClient:
        is_closed = False

        async def post(self, *args, **kwargs):
            return SimpleNamespace(status_code=503, text="overloaded")

        async def aclose(self):
            pass

    class FakeEdgeCommunicate:
        def __init__(self, *args, **kwargs):
            pass

        async def save(self, out_path: str) -> None:
            Path(out_path).write_bytes(b"EDGE_FALLBACK_MP3")

    monkeypatch.setattr(tts, "_get_client", lambda: FailingGeminiClient())
    monkeypatch.setattr("jarvis.tts_stt.tts.edge_tts.Communicate", FakeEdgeCommunicate)

    await tts.speak("Новый ответ после перегрузки.")
    assert audio.play_file.await_count == 3


@pytest.mark.asyncio
async def test_tier1_skips_dead_model_and_retries_without_thinking_config(env_bundle) -> None:
    _, _, _, _, _, tier1, _ = env_bundle
    seen_urls: list[str] = []
    seen_payloads: list[dict] = []

    class FakeHttpClient:
        is_closed = False

        async def post(self, url: str, params=None, json=None):
            seen_urls.append(url)
            seen_payloads.append(json)
            if "thinkingConfig" in (json.get("generationConfig") or {}):
                return SimpleNamespace(status_code=400, text="Invalid thinkingConfig field")
            return SimpleNamespace(status_code=200, text="ok")

    tier1._client = FakeHttpClient()  # type: ignore[assignment]
    resp, err = await tier1._post_gemini_with_fallback(
        "fake-key",
        "gemini-3.1-flash-lite",
        {"contents": [], "generationConfig": {"maxOutputTokens": 512, "thinkingConfig": {"thinkingLevel": "MINIMAL"}}},
    )
    assert err == ""
    assert resp is not None and resp.status_code == 200
    assert all("gemini-3.1-flash-lite:" not in u for u in seen_urls)
    assert "thinkingConfig" not in seen_payloads[-1]["generationConfig"]
