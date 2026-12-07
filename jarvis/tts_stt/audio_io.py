"""PipeWire-compatible audio recording (VAD + RMS metering), chimes, and playback."""

from __future__ import annotations

import asyncio
import io
import math
import shutil
import tempfile
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - headless environments without portaudio
    sd = None  # type: ignore[assignment]


SAMPLE_RATE = 16000


def list_input_devices() -> list[dict[str, Any]]:
    """Return available PipeWire/PortAudio microphone inputs."""
    devices: list[dict[str, Any]] = [{"index": -1, "name": "default"}]
    if sd is None:
        return devices
    try:
        for idx, info in enumerate(sd.query_devices()):
            if info.get("max_input_channels", 0) > 0:
                devices.append({"index": idx, "name": str(info.get("name", f"Input {idx}"))})
    except Exception:
        pass
    return devices


def pcm16_to_wav_bytes(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.astype(np.int16).tobytes())
    return buf.getvalue()


class AudioIO:
    """Manages non-blocking microphone recording, HUD chimes, and speech playback."""

    def __init__(self) -> None:
        self._playback_proc: asyncio.subprocess.Process | None = None
        self._stop_recording_event = asyncio.Event()

    def request_stop_recording(self) -> None:
        self._stop_recording_event.set()

    async def stop_playback(self) -> None:
        proc = self._playback_proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                proc.kill()
        self._playback_proc = None

    async def play_file(self, path: Path) -> None:
        await self.stop_playback()
        ext = path.suffix.lower()
        cmd: list[str] | None = None
        if ext == ".wav" and shutil.which("pw-play"):
            cmd = ["pw-play", str(path)]
        elif shutil.which("mpv"):
            cmd = ["mpv", "--no-video", "--really-quiet", "--ao=pipewire,pulse,alsa", str(path)]
        elif shutil.which("ffplay"):
            cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]
        elif shutil.which("paplay"):
            cmd = ["paplay", str(path)]

        if not cmd:
            return

        self._playback_proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await self._playback_proc.wait()
        finally:
            self._playback_proc = None

    async def play_chime(self, kind: str = "wake", enabled: bool = True) -> None:
        """Synthesize a clean futuristic J.A.R.V.I.S. HUD chime and play via PipeWire."""
        if not enabled:
            return
        sr = 24000
        patterns: dict[str, list[tuple[float, float]]] = {
            "wake": [(587.33, 0.065), (880.0, 0.095)],
            "done": [(659.25, 0.06), (987.77, 0.07), (1318.5, 0.10)],
            "confirm": [(523.25, 0.08), (440.0, 0.11)],
            "error": [(330.0, 0.09), (246.94, 0.13)],
        }
        notes = patterns.get(kind, patterns["wake"])
        segments: list[np.ndarray] = []
        for freq, dur in notes:
            t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
            envelope = np.sin(np.pi * t / dur) ** 0.7
            tone = (0.20 * np.sin(2.0 * math.pi * freq * t) + 0.05 * np.sin(4.0 * math.pi * freq * t)) * envelope
            segments.append((tone * 32767.0).astype(np.int16))
        pcm = np.concatenate(segments)
        wav_bytes = pcm16_to_wav_bytes(pcm, sample_rate=sr)

        with tempfile.NamedTemporaryFile(prefix="jarvis_chime_", suffix=".wav", delete=False) as tf:
            tf.write(wav_bytes)
            tmp_path = Path(tf.name)
        try:
            await self.play_file(tmp_path)
        finally:
            tmp_path.unlink(missing_ok=True)

    async def record_utterance(
        self,
        *,
        device: str = "default",
        vad_threshold: float = 0.015,
        silence_seconds: float = 1.3,
        max_seconds: float = 18.0,
        on_level: Callable[[float], Awaitable[None]] | None = None,
    ) -> bytes:
        """Record a single spoken command with automatic end-of-speech VAD and live RMS metering."""
        if sd is None:
            raise RuntimeError("Библиотека sounddevice / PortAudio недоступна.")

        self._stop_recording_event.clear()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=120)
        block_size = int(SAMPLE_RATE * 0.08)  # 80 ms chunks
        dev_arg: int | str | None = None if device in ("", "default") else device

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            chunk = indata[:, 0].copy()
            try:
                loop.call_soon_threadsafe(queue.put_nowait, chunk)
            except Exception:
                pass

        frames_collected: list[np.ndarray] = []
        speech_started = False
        silence_chunks = 0
        max_chunks = max(10, int(max_seconds / 0.08))
        silence_limit = max(4, int(silence_seconds / 0.08))
        initial_wait_limit = max(35, int(4.5 / 0.08))

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=block_size,
                device=dev_arg,
                callback=_callback,
            ):
                for idx in range(max_chunks):
                    if self._stop_recording_event.is_set():
                        break
                    try:
                        chunk = await asyncio.wait_for(queue.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        continue

                    frames_collected.append(chunk)
                    rms = float(np.sqrt(np.mean(np.square(chunk))))
                    level = min(1.0, rms * 14.0)
                    if on_level:
                        await on_level(level)

                    if rms >= vad_threshold:
                        speech_started = True
                        silence_chunks = 0
                    elif speech_started:
                        silence_chunks += 1
                        if silence_chunks >= silence_limit:
                            break
                    elif idx >= initial_wait_limit:
                        # No speech heard within initial wait window
                        break
        finally:
            if on_level:
                await on_level(0.0)

        if not frames_collected or not speech_started:
            return b""

        audio = np.concatenate(frames_collected)
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        return pcm16_to_wav_bytes(pcm16, sample_rate=SAMPLE_RATE)
