"""Modular Text-to-Speech engine: Edge-TTS, ElevenLabs, Piper, and Local Voice Clone."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Awaitable, Callable

import edge_tts
import httpx

from jarvis.core.config_manager import ConfigManager
from jarvis.tts_stt.audio_io import AudioIO

logger = logging.getLogger(__name__)


class TTSEngine:
    """Synthesizes J.A.R.V.I.S. speech and plays it through PipeWire."""

    def __init__(
        self,
        config_manager: ConfigManager,
        audio: AudioIO,
        on_error: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._cfg = config_manager
        self._audio = audio
        self._on_error = on_error

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        cleaned = re.sub(r"```.*?```", " код в консоли ", text, flags=re.DOTALL)
        cleaned = re.sub(r"[`*_#>\[\]]", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:1000]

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
        if provider == "edge_tts":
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
        warmed = 0
        for raw in phrases:
            clean = self._clean_for_speech(raw)
            if not clean:
                continue
            cache_path = self._cache_path_for(clean, tts_cfg, provider)
            if cache_path is None or (cache_path.exists() and cache_path.stat().st_size > 0):
                continue
            try:
                if provider == "elevenlabs":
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
            await asyncio.sleep(0.35)
        return warmed

    async def speak(self, text: str) -> None:
        clean = self._clean_for_speech(text)
        if not clean:
            return

        tts_cfg = self._cfg.config.get("tts", {})
        provider = str(tts_cfg.get("provider", "edge_tts")).lower()
        cache_path = self._cache_path_for(clean, tts_cfg, provider)

        # Fast path: play pre-cached Iron Man phrase immediately (0ms synthesis latency)
        if cache_path is not None and cache_path.exists() and cache_path.stat().st_size > 0:
            try:
                await self._audio.play_file(cache_path)
                return
            except Exception as exc:
                msg = f"Audio playback failed: {exc}"
                logger.error(msg)
                if self._on_error:
                    await self._on_error(msg)
                return

        audio_path: Path | None = None
        should_cache = cache_path is not None

        try:
            if provider == "elevenlabs":
                audio_path = await self._synth_elevenlabs(clean, tts_cfg)
            elif provider == "piper":
                audio_path = await self._synth_piper(clean, tts_cfg)
            elif provider == "local_clone":
                audio_path = await self._synth_local_clone(clean, tts_cfg)
            else:
                audio_path = await self._synth_edge(clean, tts_cfg)
        except Exception as exc:
            err_detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            logger.warning("TTS provider '%s' failed: %s", provider, err_detail)
            # Always fall back to Edge-TTS so Jarvis stays responsive
            if provider != "edge_tts":
                try:
                    audio_path = await self._synth_edge(clean, tts_cfg)
                    should_cache = False
                except Exception as fallback_exc:
                    fb_detail = (
                        f"{type(fallback_exc).__name__}: {fallback_exc}"
                        if str(fallback_exc)
                        else type(fallback_exc).__name__
                    )
                    msg = f"TTS fallback (edge_tts) failed: {fb_detail}"
                    logger.error(msg)
                    if self._on_error:
                        await self._on_error(msg)
                    return
            else:
                msg = f"TTS (edge_tts) failed: {err_detail}"
                logger.error(msg)
                if self._on_error:
                    await self._on_error(msg)
                return

        if audio_path and audio_path.exists():
            is_cached_file = False
            if should_cache and cache_path is not None and audio_path.stat().st_size > 0:
                try:
                    shutil.move(str(audio_path), str(cache_path))
                    audio_path = cache_path
                    is_cached_file = True
                except Exception:
                    is_cached_file = False
            try:
                await self._audio.play_file(audio_path)
            except Exception as exc:
                msg = f"Audio playback failed: {exc}"
                logger.error(msg)
                if self._on_error:
                    await self._on_error(msg)
            finally:
                if not is_cached_file:
                    audio_path.unlink(missing_ok=True)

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
                comm = edge_tts.Communicate(text, voice=voice, rate=r, pitch=p)
                await asyncio.wait_for(comm.save(str(out_path)), timeout=12.0)
                if out_path.exists() and out_path.stat().st_size > 0:
                    return out_path
                raise RuntimeError("Edge-TTS returned empty audio file.")
            except Exception as exc:
                out_path.unlink(missing_ok=True)
                last_exc = exc
                err_detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                logger.warning("Edge-TTS attempt %d (%s, %s, %s) failed: %s", idx + 1, voice, r, p, err_detail)
                if idx + 1 < len(attempts):
                    await asyncio.sleep(0.25)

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
        piper_bin = shutil.which("piper")
        model_path = str(tts_cfg.get("piper_model_path", "")).strip()
        if not piper_bin or not model_path or not Path(model_path).expanduser().exists():
            raise RuntimeError("Piper TTS или файл модели .onnx не найден.")

        with tempfile.NamedTemporaryFile(prefix="jarvis_piper_", suffix=".wav", delete=False) as tf:
            out_path = Path(tf.name)

        proc = await asyncio.create_subprocess_exec(
            piper_bin,
            "--model",
            str(Path(model_path).expanduser()),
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
                f"Локальный движок клонирования '{engine}' не установлен (рекомендуется GPU или ElevenLabs/Edge-TTS)."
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
