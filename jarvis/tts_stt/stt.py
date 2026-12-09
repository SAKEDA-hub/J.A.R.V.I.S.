"""Modular Speech-to-Text engine: local faster-whisper, Gemini audio, or OpenAI Whisper API."""

from __future__ import annotations

import asyncio
import base64
import tempfile
import threading
from pathlib import Path
from typing import Any

import httpx

from jarvis.core.config_manager import ConfigManager


class STTEngine:
    """Transcribes WAV audio bytes into text with local-first zero-token preference."""

    def __init__(self, config_manager: ConfigManager) -> None:
        self._cfg = config_manager
        self._whisper_model: Any = None
        self._loaded_model_key: tuple[str, str] | None = None
        self._model_lock = threading.Lock()

    def has_local_whisper(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    def _ensure_whisper(self, model_size: str, compute_type: str) -> Any:
        with self._model_lock:
            key = (model_size, compute_type)
            if self._whisper_model is not None and self._loaded_model_key == key:
                return self._whisper_model
            from faster_whisper import WhisperModel

            download_root = str(self._cfg.models_dir / "whisper")
            Path(download_root).mkdir(parents=True, exist_ok=True)
            self._whisper_model = WhisperModel(
                model_size,
                device="cpu",
                compute_type=compute_type,
                download_root=download_root,
            )
            self._loaded_model_key = key
            return self._whisper_model

    async def preload_local_model(self) -> bool:
        """Load the configured local model in the background before the first utterance."""
        stt_cfg = self._cfg.config.get("stt", {})
        if str(stt_cfg.get("provider", "auto")).lower() not in ("auto", "faster_whisper"):
            return False
        if not self.has_local_whisper():
            return False
        await asyncio.to_thread(
            self._ensure_whisper,
            str(stt_cfg.get("whisper_model", "tiny")),
            str(stt_cfg.get("whisper_compute_type", "int8")),
        )
        return True

    async def transcribe(self, wav_bytes: bytes) -> str:
        if not wav_bytes:
            return ""
        stt_cfg = self._cfg.config.get("stt", {})
        provider = str(stt_cfg.get("provider", "auto")).lower()
        language = str(stt_cfg.get("language", "ru"))

        if provider in ("auto", "faster_whisper") and self.has_local_whisper():
            return await self._transcribe_faster_whisper(
                wav_bytes,
                model_size=str(stt_cfg.get("whisper_model", "tiny")),
                compute_type=str(stt_cfg.get("whisper_compute_type", "int8")),
                language=language,
            )

        if provider in ("auto", "gemini") and self._cfg.get_secret("GEMINI_API_KEY"):
            return await self._transcribe_gemini(wav_bytes, language)

        if provider in ("auto", "openai_whisper"):
            if self._cfg.get_secret("GROQ_API_KEY"):
                return await self._transcribe_whisper_http(
                    wav_bytes,
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    self._cfg.get_secret("GROQ_API_KEY"),
                    "whisper-large-v3-turbo",
                    language,
                )
            if self._cfg.get_secret("OPENAI_API_KEY"):
                return await self._transcribe_whisper_http(
                    wav_bytes,
                    "https://api.openai.com/v1/audio/transcriptions",
                    self._cfg.get_secret("OPENAI_API_KEY"),
                    "whisper-1",
                    language,
                )

        raise RuntimeError(
            "STT недоступен: установите faster-whisper в .venv или укажите GEMINI_API_KEY / GROQ_API_KEY / OPENAI_API_KEY."
        )

    async def _transcribe_faster_whisper(
        self,
        wav_bytes: bytes,
        model_size: str,
        compute_type: str,
        language: str,
    ) -> str:
        def _sync() -> str:
            model = self._ensure_whisper(model_size, compute_type)
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(wav_bytes)
                tmp = Path(tf.name)
            try:
                lang_arg = None if language == "auto" else language
                segments, _ = model.transcribe(
                    str(tmp),
                    language=lang_arg,
                    beam_size=1,
                    vad_filter=True,
                )
                return " ".join(seg.text.strip() for seg in segments).strip()
            finally:
                tmp.unlink(missing_ok=True)

        return await asyncio.to_thread(_sync)

    async def _transcribe_gemini(self, wav_bytes: bytes, language: str) -> str:
        api_key = self._cfg.get_secret("GEMINI_API_KEY")
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        prompt = (
            f"Точно расшифруй речь из аудио (основной язык: {language}). "
            "Верни ТОЛЬКО произнесённый текст без пояснений и кавычек. Если речи нет, верни пустую строку."
        )
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 200},
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, params={"key": api_key}, json=payload)
            resp.raise_for_status()
            parts = resp.json()["candidates"][0]["content"]["parts"]
            return " ".join(p.get("text", "") for p in parts).strip()

    async def _transcribe_whisper_http(
        self,
        wav_bytes: bytes,
        url: str,
        api_key: str,
        model: str,
        language: str,
    ) -> str:
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {"model": model}
        if language != "auto":
            data["language"] = language
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                data=data,
                files=files,
            )
            resp.raise_for_status()
            return str(resp.json().get("text", "")).strip()
