"""Modular Text-to-Speech engine: Edge-TTS, ElevenLabs, Piper, and Local Voice Clone."""

from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
from pathlib import Path

import edge_tts
import httpx

from jarvis.core.config_manager import ConfigManager
from jarvis.tts_stt.audio_io import AudioIO


class TTSEngine:
    """Synthesizes J.A.R.V.I.S. speech and plays it through PipeWire."""

    def __init__(self, config_manager: ConfigManager, audio: AudioIO) -> None:
        self._cfg = config_manager
        self._audio = audio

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

    async def speak(self, text: str) -> None:
        clean = self._clean_for_speech(text)
        if not clean:
            return

        tts_cfg = self._cfg.config.get("tts", {})
        provider = str(tts_cfg.get("provider", "edge_tts")).lower()
        audio_path: Path | None = None

        try:
            if provider == "elevenlabs":
                audio_path = await self._synth_elevenlabs(clean, tts_cfg)
            elif provider == "piper":
                audio_path = await self._synth_piper(clean, tts_cfg)
            elif provider == "local_clone":
                audio_path = await self._synth_local_clone(clean, tts_cfg)
            else:
                audio_path = await self._synth_edge(clean, tts_cfg)
        except Exception:
            # Always fall back to Edge-TTS so Jarvis stays responsive
            if provider != "edge_tts":
                try:
                    audio_path = await self._synth_edge(clean, tts_cfg)
                except Exception:
                    return
            else:
                return

        if audio_path and audio_path.exists():
            try:
                await self._audio.play_file(audio_path)
            finally:
                audio_path.unlink(missing_ok=True)

    async def _synth_edge(self, text: str, tts_cfg: dict) -> Path:
        voice = (
            str(tts_cfg.get("edge_voice_en", "en-GB-RyanNeural"))
            if self._looks_english(text)
            else str(tts_cfg.get("edge_voice_ru", "ru-RU-DmitryNeural"))
        )
        rate = str(tts_cfg.get("rate", "+6%"))
        pitch = str(tts_cfg.get("pitch", "-4Hz"))

        with tempfile.NamedTemporaryFile(prefix="jarvis_tts_", suffix=".mp3", delete=False) as tf:
            out_path = Path(tf.name)

        comm = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
        await comm.save(str(out_path))
        return out_path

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
