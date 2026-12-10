"""Tests for TTSEngine fallback, timeout/retry, and error reporting."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.tts_stt.tts import TTSEngine


@pytest.mark.asyncio
async def test_edge_tts_falls_back_to_neutral_rate_pitch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    cfg.save_config_patch({"tts": {"provider": "edge_tts", "rate": "+6%", "pitch": "-4Hz"}})

    audio = AsyncMock()
    tts = TTSEngine(cfg, audio)

    seen_calls: list[tuple[str, str]] = []

    class FakeCommunicate:
        def __init__(self, text: str, voice: str, rate: str, pitch: str) -> None:
            self.rate = rate
            self.pitch = pitch
            seen_calls.append((rate, pitch))

        async def save(self, out_path: str) -> None:
            if self.rate != "+0%" or self.pitch != "+0Hz":
                raise TimeoutError("simulated rate/pitch timeout")
            Path(out_path).write_bytes(b"FAKE_MP3_DATA")

    monkeypatch.setattr("jarvis.tts_stt.tts.edge_tts.Communicate", FakeCommunicate)

    await tts.speak("Слушаю вас, сэр.")

    assert seen_calls == [("+6%", "-4Hz"), ("+0%", "+0Hz")]
    audio.play_file.assert_awaited_once()


@pytest.mark.asyncio
async def test_tts_reports_error_when_all_attempts_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(root_dir=tmp_path)
    cfg.save_config_patch({"tts": {"provider": "edge_tts", "rate": "+0%", "pitch": "+0Hz"}})

    audio = AsyncMock()
    errors: list[str] = []

    async def on_error(msg: str) -> None:
        errors.append(msg)

    tts = TTSEngine(cfg, audio, on_error=on_error)

    class FailingCommunicate:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def save(self, out_path: str) -> None:
            raise RuntimeError("network down")

    monkeypatch.setattr("jarvis.tts_stt.tts.edge_tts.Communicate", FailingCommunicate)

    await tts.speak("Тест")

    assert len(errors) == 1
    assert "edge_tts" in errors[0]
    audio.play_file.assert_not_awaited()
