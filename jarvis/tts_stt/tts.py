"""Modular Text-to-Speech engine: Gemini Neural TTS, Edge-TTS, ElevenLabs, Piper, and Local Clone."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import re
import shutil
import socket
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp
import edge_tts
import httpx

from jarvis.core.config_manager import ConfigManager
from jarvis.tts_stt.audio_io import AudioIO

logger = logging.getLogger(__name__)

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u27BF"
    "]+",
    flags=re.UNICODE,
)


def _pcm16_bytes_to_wav(pcm_bytes: bytes, sample_rate: int = 24000, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit PCM bytes (e.g. Gemini audio/l16) in a valid WAV header."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(max(1, channels))
        wf.setsampwidth(2)
        wf.setframerate(max(8000, sample_rate))
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _parse_audio_mime(mime: str) -> tuple[str, int, int]:
    """Return (kind, sample_rate, channels) from a MIME string like 'audio/l16; rate=24000; channels=1'."""
    low = (mime or "").lower()
    rate_m = re.search(r"rate=(\d+)", low)
    ch_m = re.search(r"channels=(\d+)", low)
    rate = int(rate_m.group(1)) if rate_m else 24000
    channels = int(ch_m.group(1)) if ch_m else 1
    if "wav" in low:
        return "wav", rate, channels
    if "mpeg" in low or "mp3" in low:
        return "mp3", rate, channels
    if "ogg" in low or "opus" in low:
        return "ogg", rate, channels
    return "l16", rate, channels


class TTSEngine:
    """Synthesizes J.A.R.V.I.S. speech with caching, sentence streaming, and automatic fallback."""

    def __init__(
        self,
        config_manager: ConfigManager,
        audio: AudioIO,
        on_error: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._cfg = config_manager
        self._audio = audio
        self._on_error = on_error
        self._client: httpx.AsyncClient | None = None
        self._edge_connector: aiohttp.TCPConnector | None = None
        self._gemini_cooldown_until: float = 0.0
        self._piper_lock = threading.Lock()
        self._piper_voice: Any = None
        self._piper_loaded_path: str = ""

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=4.5),
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            )
        return self._client

    def _get_edge_connector(self) -> aiohttp.TCPConnector:
        if self._edge_connector is None or self._edge_connector.closed:
            # Force IPv4 so Edge-TTS never stalls waiting on blackholed/unreachable IPv6 endpoints
            self._edge_connector = aiohttp.TCPConnector(
                family=socket.AF_INET,
                ttl_dns_cache=300,
                limit=4,
            )
        return self._edge_connector

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
        if self._edge_connector is not None and not self._edge_connector.closed:
            await self._edge_connector.close()
            self._edge_connector = None

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        """Convert Markdown, technical tokens, and symbols into smooth natural spoken Russian/English."""
        cleaned = re.sub(r"```.*?```", " код выведен в консоль ", text, flags=re.DOTALL)
        # Convert markdown links [title](url) -> title
        cleaned = re.sub(r"\[([^\]]+)\]\((?:https?://|file://)[^)]+\)", r"\1", cleaned)
        # Replace bare URLs with a short spoken hint
        cleaned = re.sub(r"https?://(?:www\.)?([^\s/]+)[^\s]*", r"\1", cleaned)
        # Speak assistant name naturally instead of spelling out letters
        cleaned = re.sub(r"\bJ\.A\.R\.V\.I\.S\.?", "Джарвис", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bJARVIS\b", "Джарвис", cleaned)
        # Friendly units for Russian speech
        cleaned = re.sub(r"(-?\d+(?:[.,]\d+)?)\s*°\s*[CС]\b", r"\1 градусов", cleaned)
        cleaned = re.sub(r"\b(?:km/h|км/ч)\b", "километров в час", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(?:GB|ГБ)\b", "гигабайт", cleaned)
        cleaned = re.sub(r"\b(?:MB|МБ)\b", "мегабайт", cleaned)
        cleaned = _EMOJI_RE.sub("", cleaned)
        cleaned = cleaned.replace("•", ", ").replace("→", " — ").replace("->", " — ")
        cleaned = re.sub(r"[`*_#>\[\]~|]", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:1800]

    @staticmethod
    def _split_speech_chunks(clean_text: str) -> list[str]:
        """Split long multi-sentence speech into smooth natural chunks for low-latency streaming."""
        if len(clean_text) <= 145:
            return [clean_text]
        parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", clean_text) if p.strip()]
        if len(parts) <= 1:
            return [clean_text]

        chunks: list[str] = []
        current = ""
        for sent in parts:
            if not current:
                current = sent
            elif len(current) < 65 and len(current) + 1 + len(sent) <= 210:
                current = f"{current} {sent}"
            else:
                chunks.append(current)
                current = sent
        if current:
            if chunks and len(current) < 40 and len(chunks[-1]) + 1 + len(current) <= 230:
                chunks[-1] = f"{chunks[-1]} {current}"
            else:
                chunks.append(current)
        return chunks

    @staticmethod
    def _looks_english(text: str) -> bool:
        latin = len(re.findall(r"[A-Za-z]", text))
        cyr = len(re.findall(r"[А-Яа-яЁё]", text))
        return latin > cyr * 2 and latin > 8

    def _cache_dir(self) -> Path:
        path = self._cfg.runtime_dir / "tts_cache"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _cache_path_for(self, clean_text: str, tts_cfg: dict, provider: str) -> Path | None:
        """Return deterministic disk-cache path for short reusable phrases (<= 160 chars)."""
        if len(clean_text) > 160:
            return None
        if provider == "gemini_tts":
            model = str(tts_cfg.get("gemini_model", "gemini-3.8-flash-tts"))
            voice = str(tts_cfg.get("gemini_voice", "Charon"))
            sig = f"gemini_tts_v2|{model}|{voice}|{clean_text}"
            ext = ".wav"
        elif provider == "edge_tts":
            voice = (
                str(tts_cfg.get("edge_voice_en", "en-GB-RyanNeural"))
                if self._looks_english(clean_text)
                else str(tts_cfg.get("edge_voice_ru", "ru-RU-DmitryNeural"))
            )
            rate = str(tts_cfg.get("rate", "+0%"))
            pitch = str(tts_cfg.get("pitch", "+0Hz"))
            sig = f"edge_tts|{voice}|{rate}|{pitch}|{clean_text}"
            ext = ".mp3"
        elif provider == "elevenlabs":
            model_id = str(tts_cfg.get("elevenlabs_model", "eleven_multilingual_v2"))
            voice_id = self._cfg.get_secret("ELEVENLABS_VOICE_ID")
            sig = f"elevenlabs|{voice_id}|{model_id}|{clean_text}"
            ext = ".mp3"
        elif provider == "piper":
            model_path = str(tts_cfg.get("piper_model_path", ""))
            sig = f"piper|{model_path}|{clean_text}"
            ext = ".wav"
        else:
            return None
        digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]
        return self._cache_dir() / f"{digest}{ext}"

    async def prewarm_cache(self, phrases: list[str]) -> int:
        """Synthesize and cache canned J.A.R.V.I.S. phrases in background for 0ms playback."""
        tts_cfg = self._cfg.config.get("tts", {})
        provider = str(tts_cfg.get("provider", "edge_tts")).lower()
        spacing = 0.9 if provider == "gemini_tts" else 0.75
        warmed = 0
        for raw in phrases:
            clean = self._clean_for_speech(raw)
            if not clean:
                continue
            cache_path = self._cache_path_for(clean, tts_cfg, provider)
            if cache_path is None or (cache_path.exists() and cache_path.stat().st_size > 0):
                continue
            try:
                if provider == "gemini_tts":
                    tmp = await self._synth_gemini(clean, tts_cfg)
                elif provider == "elevenlabs":
                    tmp = await self._synth_elevenlabs(clean, tts_cfg)
                elif provider == "piper":
                    tmp = await self._synth_piper(clean, tts_cfg)
                else:
                    tmp = await self._synth_edge(clean, tts_cfg)
                if tmp.exists() and tmp.stat().st_size > 0:
                    shutil.move(str(tmp), str(cache_path))
                    warmed += 1
                else:
                    tmp.unlink(missing_ok=True)
            except Exception as exc:
                logger.debug("TTS prewarm skipped for %r: %s", clean, exc)
            await asyncio.sleep(spacing)
        return warmed

    def _resolve_piper_model(self, tts_cfg: dict, *, allow_default: bool = False) -> Path | None:
        raw = str(tts_cfg.get("piper_model_path", "")).strip()
        if raw:
            p = self._cfg.resolve_path(raw)
            if p.is_file():
                return p
        if allow_default:
            default_local = self._cfg.models_dir / "piper" / "ru_RU-dmitri-medium.onnx"
            if default_local.is_file():
                return default_local
        return None

    def has_local_piper(self) -> bool:
        tts_cfg = self._cfg.config.get("tts", {})
        if self._resolve_piper_model(tts_cfg, allow_default=False) is None:
            return False
        try:
            import piper_tts  # noqa: F401
            return True
        except ImportError:
            return bool(shutil.which("piper"))

    def _ensure_piper_voice(self, model_path: Path) -> Any:
        with self._piper_lock:
            key = str(model_path)
            if self._piper_voice is not None and self._piper_loaded_path == key:
                return self._piper_voice
            from piper_tts import PiperVoice

            self._piper_voice = PiperVoice.load(model_path)
            self._piper_loaded_path = key
            return self._piper_voice

    async def _synthesize_chunk(
        self,
        clean_chunk: str,
        tts_cfg: dict,
        provider: str,
    ) -> tuple[Path | None, bool]:
        """Synthesize (or hit cache for) a single chunk with automatic cloud -> local Piper cascade."""
        # If Gemini TTS recently hit HTTP 429 quota limit, skip straight to Edge-TTS during cooldown
        effective_provider = provider
        if provider == "gemini_tts" and time.monotonic() < self._gemini_cooldown_until:
            effective_provider = "edge_tts"

        cache_path = self._cache_path_for(clean_chunk, tts_cfg, effective_provider)
        if cache_path is not None and cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path, True

        audio_path: Path | None = None
        should_cache = cache_path is not None

        async def _try_provider(prov: str) -> Path:
            if prov == "gemini_tts":
                return await self._synth_gemini(clean_chunk, tts_cfg)
            if prov == "elevenlabs":
                return await self._synth_elevenlabs(clean_chunk, tts_cfg)
            if prov == "piper":
                return await self._synth_piper(clean_chunk, tts_cfg)
            if prov == "local_clone":
                return await self._synth_local_clone(clean_chunk, tts_cfg)
            return await self._synth_edge(clean_chunk, tts_cfg)

        try:
            audio_path = await _try_provider(effective_provider)
        except Exception as exc:
            err_detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            logger.warning("TTS provider '%s' failed: %s", effective_provider, err_detail)

            # Cascade fallbacks: (edge_tts if not already tried) -> (local neural Piper if installed)
            fallbacks: list[str] = []
            if effective_provider != "edge_tts":
                fallbacks.append("edge_tts")
            if effective_provider != "piper" and self.has_local_piper():
                fallbacks.append("piper")

            last_fb_err = err_detail
            for fb in fallbacks:
                fb_cache = self._cache_path_for(clean_chunk, tts_cfg, fb)
                if fb_cache is not None and fb_cache.exists() and fb_cache.stat().st_size > 0:
                    return fb_cache, True
                try:
                    audio_path = await _try_provider(fb)
                    should_cache = False
                    break
                except Exception as fb_exc:
                    last_fb_err = f"{type(fb_exc).__name__}: {fb_exc}" if str(fb_exc) else type(fb_exc).__name__
                    logger.warning("TTS fallback '%s' failed: %s", fb, last_fb_err)

            if audio_path is None:
                msg = f"TTS ({effective_provider}) failed: {last_fb_err}"
                logger.error(msg)
                if self._on_error:
                    await self._on_error(msg)
                return None, False

        if audio_path and audio_path.exists():
            if should_cache and cache_path is not None and audio_path.stat().st_size > 0:
                try:
                    shutil.move(str(audio_path), str(cache_path))
                    return cache_path, True
                except Exception:
                    return audio_path, False
            return audio_path, False
        return None, False

    async def speak(self, text: str) -> None:
        clean = self._clean_for_speech(text)
        if not clean:
            return

        tts_cfg = self._cfg.config.get("tts", {})
        provider = str(tts_cfg.get("provider", "edge_tts")).lower()
        if hasattr(self._audio, "voice_enhance"):
            self._audio.voice_enhance = bool(tts_cfg.get("voice_enhance", False))

        chunks = self._split_speech_chunks(clean)
        start_gen = getattr(self._audio, "cancel_generation", 0)

        next_task: asyncio.Task[tuple[Path | None, bool]] | None = asyncio.create_task(
            self._synthesize_chunk(chunks[0], tts_cfg, provider)
        )

        try:
            for idx in range(len(chunks)):
                assert next_task is not None
                audio_path, is_cached = await next_task
                next_task = None

                # Abort cleanly if user stopped playback between chunks
                if getattr(self._audio, "cancel_generation", 0) != start_gen:
                    if audio_path and not is_cached:
                        audio_path.unlink(missing_ok=True)
                    return

                # Prefetch next sentence concurrently while playing current sentence
                if idx + 1 < len(chunks):
                    next_task = asyncio.create_task(
                        self._synthesize_chunk(chunks[idx + 1], tts_cfg, provider)
                    )

                if audio_path and audio_path.exists():
                    try:
                        await self._audio.play_file(audio_path, speech=True)
                    except TypeError:
                        # Compatibility with mocks/fakes accepting only (path)
                        await self._audio.play_file(audio_path)
                    except Exception as exc:
                        msg = f"Audio playback failed: {exc}"
                        logger.error(msg)
                        if self._on_error:
                            await self._on_error(msg)
                        return
                    finally:
                        if not is_cached:
                            audio_path.unlink(missing_ok=True)
        finally:
            if next_task is not None:
                if not next_task.done():
                    next_task.cancel()
                    try:
                        res = await next_task
                        if res and res[0] and not res[1]:
                            res[0].unlink(missing_ok=True)
                    except (asyncio.CancelledError, Exception):
                        pass
                else:
                    try:
                        res = next_task.result()
                        if res and res[0] and not res[1]:
                            res[0].unlink(missing_ok=True)
                    except Exception:
                        pass

    async def _synth_gemini(self, text: str, tts_cfg: dict) -> Path:
        api_key = self._cfg.get_secret("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Для Gemini TTS нужен GEMINI_API_KEY.")

        primary_model = str(tts_cfg.get("gemini_model", "gemini-3.8-flash-tts")).strip()
        voice_name = str(tts_cfg.get("gemini_voice", "Charon")).strip() or "Charon"

        candidates = [primary_model]
        for fb in ("gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview"):
            if fb not in candidates:
                candidates.append(fb)

        # Send ONLY the exact spoken text so the TTS model never speaks meta-instructions aloud
        payload = {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice_name}
                    }
                },
            },
        }

        client = self._get_client()
        last_err = ""
        for model in candidates:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                resp = await client.post(url, params={"key": api_key}, json=payload, timeout=9.5)
            except httpx.HTTPError as exc:
                last_err = f"{model}: {type(exc).__name__}"
                continue
            if resp.status_code == 429:
                # Cool down Gemini TTS for 10 minutes after quota/rate-limit hit
                self._gemini_cooldown_until = time.monotonic() + 600.0
                last_err = f"{model}: HTTP 429"
                continue
            if resp.status_code in (404, 500, 502, 503, 504):
                last_err = f"{model}: HTTP {resp.status_code}"
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini TTS HTTP {resp.status_code}: {resp.text[:160]}")

            data = resp.json()
            cands = data.get("candidates") or []
            parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
            inline = next((p.get("inlineData") for p in parts if isinstance(p, dict) and p.get("inlineData")), None)
            if not inline or not inline.get("data"):
                last_err = f"{model}: empty audio"
                continue

            raw_bytes = base64.b64decode(inline["data"])
            kind, rate, channels = _parse_audio_mime(str(inline.get("mimeType", "")))
            if kind == "l16" and not raw_bytes.startswith(b"RIFF"):
                out_bytes = _pcm16_bytes_to_wav(raw_bytes, sample_rate=rate, channels=channels)
                suffix = ".wav"
            elif kind == "mp3":
                out_bytes = raw_bytes
                suffix = ".mp3"
            elif kind == "ogg":
                out_bytes = raw_bytes
                suffix = ".ogg"
            else:
                out_bytes = raw_bytes
                suffix = ".wav"

            with tempfile.NamedTemporaryFile(prefix="jarvis_gemtts_", suffix=suffix, delete=False) as tf:
                tf.write(out_bytes)
                return Path(tf.name)

        raise RuntimeError(f"Gemini TTS недоступен ({last_err})")

    async def _synth_edge(self, text: str, tts_cfg: dict) -> Path:
        voice = (
            str(tts_cfg.get("edge_voice_en", "en-GB-RyanNeural"))
            if self._looks_english(text)
            else str(tts_cfg.get("edge_voice_ru", "ru-RU-DmitryNeural"))
        )
        rate = str(tts_cfg.get("rate", "+0%"))
        pitch = str(tts_cfg.get("pitch", "+0Hz"))

        attempts: list[tuple[str, str]] = [(rate, pitch)]
        if (rate, pitch) != ("+0%", "+0Hz"):
            attempts.append(("+0%", "+0Hz"))
        else:
            attempts.append(("+0%", "+0Hz"))

        last_exc: Exception | None = None
        for idx, (r, p) in enumerate(attempts):
            with tempfile.NamedTemporaryFile(prefix="jarvis_tts_", suffix=".mp3", delete=False) as tf:
                out_path = Path(tf.name)
            try:
                try:
                    comm = edge_tts.Communicate(
                        text,
                        voice=voice,
                        rate=r,
                        pitch=p,
                        connector=self._get_edge_connector(),
                        connect_timeout=8,
                        receive_timeout=18,
                        max_retries=1,
                    )
                except TypeError:
                    # Compatibility with test mocks accepting only (text, voice, rate, pitch)
                    comm = edge_tts.Communicate(text, voice=voice, rate=r, pitch=p)
                await asyncio.wait_for(comm.save(str(out_path)), timeout=16.0)
                if out_path.exists() and out_path.stat().st_size > 0:
                    return out_path
                raise RuntimeError("Edge-TTS returned empty audio file.")
            except Exception as exc:
                out_path.unlink(missing_ok=True)
                last_exc = exc
                err_detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                logger.warning("Edge-TTS attempt %d (%s, %s, %s) failed: %s", idx + 1, voice, r, p, err_detail)
                if idx + 1 < len(attempts):
                    await asyncio.sleep(0.45)

        last_detail = f"{type(last_exc).__name__}: {last_exc}" if last_exc and str(last_exc) else type(last_exc).__name__
        raise RuntimeError(f"Edge-TTS failed after {len(attempts)} attempts: {last_detail}")

    async def _synth_elevenlabs(self, text: str, tts_cfg: dict) -> Path:
        api_key = self._cfg.get_secret("ELEVENLABS_API_KEY")
        voice_id = self._cfg.get_secret("ELEVENLABS_VOICE_ID")
        if not api_key or not voice_id:
            raise RuntimeError("Не заданы ELEVENLABS_API_KEY или ELEVENLABS_VOICE_ID.")

        model_id = str(tts_cfg.get("elevenlabs_model", "eleven_multilingual_v2"))
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                url,
                headers={
                    "xi-api-key": api_key,
                    "Accept": "audio/mpeg",
                    "Content-Type": "application/json",
                },
                json={
                    "text": text,
                    "model_id": model_id,
                    "voice_settings": {"stability": 0.55, "similarity_boost": 0.78},
                },
            )
            resp.raise_for_status()
            with tempfile.NamedTemporaryFile(prefix="jarvis_11l_", suffix=".mp3", delete=False) as tf:
                tf.write(resp.content)
                return Path(tf.name)

    async def _synth_piper(self, text: str, tts_cfg: dict) -> Path:
        model_path = self._resolve_piper_model(tts_cfg, allow_default=True)
        if model_path is None:
            raise RuntimeError("Файл модели Piper TTS (.onnx) не найден.")

        with tempfile.NamedTemporaryFile(prefix="jarvis_piper_", suffix=".wav", delete=False) as tf:
            out_path = Path(tf.name)

        # Prefer in-process piper_tts Python ONNX engine (stays loaded in RAM, ~0.2-0.5s latency!)
        try:
            from piper_tts import SynthesisConfig

            length_scale = float(tts_cfg.get("piper_length_scale", 0.94))

            def _sync_piper() -> None:
                voice = self._ensure_piper_voice(model_path)
                with wave.open(str(out_path), "wb") as wf:
                    voice.synthesize_wav(
                        text,
                        wf,
                        syn_config=SynthesisConfig(length_scale=length_scale),
                    )

            await asyncio.to_thread(_sync_piper)
            if out_path.exists() and out_path.stat().st_size > 44:
                return out_path
        except ImportError:
            pass
        except Exception:
            out_path.unlink(missing_ok=True)
            raise

        piper_bin = shutil.which("piper")
        if not piper_bin:
            out_path.unlink(missing_ok=True)
            raise RuntimeError("Piper TTS (piper_tts пакет или бинарник piper) не найден.")

        proc = await asyncio.create_subprocess_exec(
            piper_bin,
            "--model",
            str(model_path),
            "--output_file",
            str(out_path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate(text.encode("utf-8"))
        if proc.returncode != 0:
            out_path.unlink(missing_ok=True)
            raise RuntimeError("Ошибка синтеза Piper TTS.")
        return out_path

    async def _synth_local_clone(self, text: str, tts_cfg: dict) -> Path:
        sample = self._cfg.resolve_path(str(tts_cfg.get("voice_sample_path", "voice_samples/jarvis.wav")))
        if not sample.exists():
            raise RuntimeError(f"Сэмпл голоса не найден: {sample}")
        engine = str(tts_cfg.get("local_clone_engine", "f5_tts"))
        cli = shutil.which("f5-tts_infer-cli") if engine == "f5_tts" else shutil.which(engine)
        if not cli:
            raise RuntimeError(
                f"Локальный движок клонирования '{engine}' не установлен (рекомендуется GPU или Gemini/ElevenLabs/Edge-TTS)."
            )
        with tempfile.NamedTemporaryFile(prefix="jarvis_clone_", suffix=".wav", delete=False) as tf:
            out_path = Path(tf.name)
        proc = await asyncio.create_subprocess_exec(
            cli,
            "--ref_audio",
            str(sample),
            "--gen_text",
            text,
            "--output_file",
            str(out_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        if proc.returncode != 0 or not out_path.exists():
            out_path.unlink(missing_ok=True)
            raise RuntimeError("Ошибка локального клонирования речи.")
        return out_path
