"""Modular Speech-to-Text engine: local faster-whisper (with hallucination filter), Gemini, or Whisper API."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import threading
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from jarvis.core.config_manager import ConfigManager

_WHISPER_INITIAL_PROMPT_RU = (
    "Джарвис, открой браузер, терминал, телеграм, дискорд, ватсап, воркспейс, пятое окно, "
    "напиши сообщение, открой чат, кто написал, открой его, ответь ему, "
    "напиши, впиши, нажми, кликни, прокрути, курсор, погода, где я нахожусь, "
    "буфер обмена, найди, напомни, таймер, блютуз, вайфай, ночной свет, "
    "громкость, яркость, пауза, закрой окно, стоп, выключись, шатдаун, подтверждаю, отмена."
)

# Common Russian Whisper hallucinations produced on background noise or short clicks
_HALLUCINATION_SUBSTRINGS: tuple[str, ...] = (
    "субтитры сделал",
    "субтитры создавал",
    "редактор субтитров",
    "продолжение следует",
    "спасибо за просмотр",
    "подписывайтесь на канал",
    "ставьте лайки",
    "dimatorzok",
    "amara.org",
    "с вами был",
    "до новых встреч",
    "перевод выполнен",
)

_EMPTY_PUNCT_RE = re.compile(r"^[\s.,!?;:\-—…\"'«»()\[\]]+$")


def _clean_stt_text(text: str) -> str:
    cleaned = text.strip().strip("\"'«»`").strip()
    if not cleaned or _EMPTY_PUNCT_RE.match(cleaned):
        return ""
    low = cleaned.lower()
    if any(h in low for h in _HALLUCINATION_SUBSTRINGS):
        return ""
    return cleaned


def _filter_whisper_segments(segments: Any) -> str:
    """Drop low-confidence / high-no_speech / repetitive Whisper hallucinations."""
    kept: list[str] = []
    for seg in segments:
        txt = str(getattr(seg, "text", "")).strip()
        if not txt:
            continue
        no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
        avg_logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
        comp_ratio = float(getattr(seg, "compression_ratio", 1.0) or 1.0)

        if no_speech > 0.75:
            continue
        if no_speech > 0.52 and avg_logprob < -0.95:
            continue
        if avg_logprob < -1.35:
            continue
        if comp_ratio > 2.4:
            continue
        cleaned = _clean_stt_text(txt)
        if cleaned:
            kept.append(cleaned)
    return _clean_stt_text(" ".join(kept))


def _wav_bytes_to_float32(wav_bytes: bytes) -> np.ndarray:
    """Decode 16-bit PCM WAV bytes directly into float32 numpy array (bypasses PyAV)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        channels = wf.getnchannels()
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        return samples


class STTEngine:
    """Transcribes WAV audio bytes into text with local-first zero-token preference."""

    def __init__(self, config_manager: ConfigManager) -> None:
        self._cfg = config_manager
        self._whisper_model: Any = None
        self._loaded_model_key: tuple[str, str] | None = None
        self._model_lock = threading.Lock()
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(14.0, connect=4.5),
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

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
            cpu_threads = max(2, min(6, (os.cpu_count() or 4) // 2))
            self._whisper_model = WhisperModel(
                model_size,
                device="cpu",
                compute_type=compute_type,
                cpu_threads=cpu_threads,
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

    async def transcribe_local(self, wav_bytes: bytes) -> str:
        """Fast 0-token local Whisper transcription (used for background Wake Word detection)."""
        if not wav_bytes or not self.has_local_whisper():
            return ""
        stt_cfg = self._cfg.config.get("stt", {})
        return await self._transcribe_faster_whisper(
            wav_bytes,
            model_size=str(stt_cfg.get("whisper_model", "tiny")),
            compute_type=str(stt_cfg.get("whisper_compute_type", "int8")),
            language=str(stt_cfg.get("language", "ru")),
        )

    async def transcribe(self, wav_bytes: bytes) -> str:
        if not wav_bytes:
            return ""
        stt_cfg = self._cfg.config.get("stt", {})
        provider = str(stt_cfg.get("provider", "auto")).lower()
        language = str(stt_cfg.get("language", "ru"))
        whisper_model = str(stt_cfg.get("whisper_model", "tiny")).lower()

        if provider == "faster_whisper" and self.has_local_whisper():
            return await self._transcribe_faster_whisper(
                wav_bytes,
                model_size=whisper_model,
                compute_type=str(stt_cfg.get("whisper_compute_type", "int8")),
                language=language,
                beam_size=2,
            )

        # In auto mode: prefer fast Gemini STT for high-accuracy Russian/English dictation & contact names,
        # automatically falling back to local faster-whisper (beam_size=2) if offline or rate-limited.
        if provider in ("auto", "gemini") and self._cfg.get_secret("GEMINI_API_KEY"):
            try:
                res = await self._transcribe_gemini(wav_bytes, language)
                if res:
                    return res
            except Exception:
                if self.has_local_whisper():
                    return await self._transcribe_faster_whisper(
                        wav_bytes,
                        model_size=whisper_model,
                        compute_type=str(stt_cfg.get("whisper_compute_type", "int8")),
                        language=language,
                        beam_size=2,
                    )
                raise

        if provider == "auto" and self.has_local_whisper():
            return await self._transcribe_faster_whisper(
                wav_bytes,
                model_size=whisper_model,
                compute_type=str(stt_cfg.get("whisper_compute_type", "int8")),
                language=language,
                beam_size=2,
            )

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
        beam_size: int = 1,
    ) -> str:
        def _sync() -> str:
            model = self._ensure_whisper(model_size, compute_type)
            audio = _wav_bytes_to_float32(wav_bytes)
            if audio.size < 2400:  # < 150 ms
                return ""
            lang_arg = None if language == "auto" else language
            prompt = _WHISPER_INITIAL_PROMPT_RU if lang_arg in (None, "ru") else None
            segments, _ = model.transcribe(
                audio,
                language=lang_arg,
                beam_size=beam_size,
                best_of=1,
                temperature=0.0,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 250, "speech_pad_ms": 150},
                condition_on_previous_text=False,
                without_timestamps=True,
                no_speech_threshold=0.65,
                compression_ratio_threshold=2.4,
                initial_prompt=prompt,
            )
            return _filter_whisper_segments(segments)

        return await asyncio.to_thread(_sync)

    async def _transcribe_gemini(self, wav_bytes: bytes, language: str) -> str:
        api_key = self._cfg.get_secret("GEMINI_API_KEY")
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        prompt = (
            f"Точно расшифруй голосовую команду из аудио (основной язык: {language}). "
            "Возможные слова: Джарвис, браузер, телеграм, дискорд, ватсап, вк, ютуб, воркспейс, "
            "рабочий стол, напиши сообщение, открой чат, кто написал, открой его, ответь ему, "
            "впиши, кликни, перенеси окно, стоп, шатдаун, выключись, подтверждаю, отмена. "
            "Сохраняй имена контактов и диктуемый текст максимально точно. "
            "Верни ТОЛЬКО произнесённый текст без пояснений и кавычек. Если речи нет или только шум, верни пустую строку."
        )
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 256,
                "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            },
        }
        models = ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.5-transcribe")
        client = self._get_client()
        last_err = ""
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            req_payload = dict(payload)
            if "transcribe" in model:
                req_payload = {
                    "contents": payload["contents"],
                    "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
                }
            try:
                resp = await client.post(url, params={"key": api_key}, json=req_payload)
                if resp.status_code == 400 and "thinking" in resp.text.lower():
                    fallback_payload = {
                        "contents": payload["contents"],
                        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
                    }
                    resp = await client.post(url, params={"key": api_key}, json=fallback_payload)
            except httpx.HTTPError as exc:
                last_err = f"{model} {type(exc).__name__}"
                continue
            if resp.status_code in (404, 429, 500, 502, 503, 504):
                last_err = f"{model} HTTP {resp.status_code}"
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini STT HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts") or []
            raw = " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            return _clean_stt_text(raw)
        raise RuntimeError(f"Gemini STT временно недоступен ({last_err})")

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
        client = self._get_client()
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            data=data,
            files=files,
            timeout=20.0,
        )
        resp.raise_for_status()
        return _clean_stt_text(str(resp.json().get("text", "")))
