"""PipeWire-compatible audio recording (Silero neural VAD + HPF + AGC), chimes, and playback."""

from __future__ import annotations

import asyncio
import collections
import io
import math
import shutil
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - headless environments without portaudio
    sd = None  # type: ignore[assignment]


SAMPLE_RATE = 16000
VAD_FRAME_SAMPLES = 512  # 32 ms at 16 kHz (exact Silero VAD v6 frame size)
VAD_CONTEXT_SAMPLES = 64
DEFAULT_CHUNK_SAMPLES = 1024  # 64 ms = 2 x 512 Silero frames

_SILERO_SESSION_LOCK = threading.Lock()
_SILERO_SESSION: Any = None
_SILERO_INIT_TRIED = False


def _get_silero_session() -> Any:
    """Lazy-load the bundled Silero VAD v6 ONNX session once across the process."""
    global _SILERO_SESSION, _SILERO_INIT_TRIED
    if _SILERO_INIT_TRIED:
        return _SILERO_SESSION
    with _SILERO_SESSION_LOCK:
        if _SILERO_INIT_TRIED:
            return _SILERO_SESSION
        _SILERO_INIT_TRIED = True
        try:
            from faster_whisper.vad import get_vad_model

            model = get_vad_model()
            _SILERO_SESSION = getattr(model, "session", None)
        except Exception:
            _SILERO_SESSION = None
    return _SILERO_SESSION


class HighPassFilter:
    """Continuous ~100 Hz high-pass filter using moving-average subtraction (pure NumPy).

    Removes Intel DMIC DC offset, laptop fan hum (< 80 Hz), and desk thumps while
    preserving the 150-4000 Hz speech band cleanly.
    """

    def __init__(self, window_samples: int = 160) -> None:
        self._window = max(8, window_samples)
        self._tail = np.zeros(self._window - 1, dtype=np.float32)

    def reset(self) -> None:
        self._tail.fill(0.0)

    def process(self, chunk: np.ndarray) -> np.ndarray:
        x = np.asarray(chunk, dtype=np.float32)
        if x.size == 0:
            return x
        padded = np.concatenate((self._tail, x))
        csum = np.empty(padded.size + 1, dtype=np.float64)
        csum[0] = 0.0
        np.cumsum(padded, out=csum[1:])
        mov_avg = ((csum[self._window :] - csum[: -self._window]) / self._window).astype(np.float32)
        out = x - mov_avg
        tail_len = self._tail.size
        if padded.size >= tail_len:
            self._tail = padded[-tail_len:].copy()
        return out


class StreamingSileroVAD:
    """Stateful streaming wrapper over Silero VAD v6 ONNX (0.15 ms per 32 ms frame)."""

    def __init__(self, session: Any | None = None) -> None:
        self._session = session if session is not None else _get_silero_session()
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros(VAD_CONTEXT_SAMPLES, dtype=np.float32)

    @property
    def available(self) -> bool:
        return self._session is not None

    def reset(self) -> None:
        self._h.fill(0.0)
        self._c.fill(0.0)
        self._context.fill(0.0)

    def speech_prob(self, chunk: np.ndarray) -> float:
        """Return maximum speech probability [0.0..1.0] across 512-sample sub-frames."""
        if self._session is None:
            return 0.0
        x = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if x.size < VAD_FRAME_SAMPLES:
            return 0.0

        n_frames = x.size // VAD_FRAME_SAMPLES
        max_prob = 0.0
        for idx in range(n_frames):
            frame = x[idx * VAD_FRAME_SAMPLES : (idx + 1) * VAD_FRAME_SAMPLES]
            inp = np.concatenate((self._context, frame))[None, :]
            self._context = frame[-VAD_CONTEXT_SAMPLES:].copy()
            out, self._h, self._c = self._session.run(
                None,
                {"input": inp, "h": self._h, "c": self._c},
            )
            prob = float(out.reshape(-1)[0])
            if prob > max_prob:
                max_prob = prob
        return max_prob


def normalize_speech_audio(audio: np.ndarray) -> np.ndarray:
    """Remove residual DC and apply gentle RMS+peak AGC with soft limiting for clear STT."""
    if audio.size == 0:
        return audio.astype(np.float32)
    x = np.asarray(audio, dtype=np.float32)
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(np.square(x))))
    if peak <= 0.003 or rms <= 1e-5:
        return x

    # Aim for healthy speech RMS (~0.09) without clipping peaks (> 0.85)
    target_rms_gain = 0.095 / rms
    max_peak_gain = 0.85 / peak
    gain = min(6.0, max(1.0, min(target_rms_gain, max_peak_gain)))
    if gain > 1.05:
        x = x * gain
    # Soft clip any residual transients above 0.92
    if float(np.max(np.abs(x))) > 0.92:
        x = np.tanh(x * 1.15) * 0.95
    return np.clip(x, -1.0, 1.0).astype(np.float32)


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
    """Manages non-blocking microphone recording, HUD chimes, echo cooldown, and playback."""

    def __init__(self) -> None:
        self._playback_proc: asyncio.subprocess.Process | None = None
        self._stop_recording_event = asyncio.Event()
        self._last_playback_end: float = 0.0
        self._is_playing: bool = False

    def request_stop_recording(self) -> None:
        self._stop_recording_event.set()

    def is_playing(self) -> bool:
        return self._is_playing or (
            self._playback_proc is not None and self._playback_proc.returncode is None
        )

    def remaining_echo_cooldown(self, cooldown_seconds: float = 0.45) -> float:
        """Return seconds remaining in post-playback echo guard window."""
        if self.is_playing():
            return cooldown_seconds
        if self._last_playback_end <= 0.0:
            return 0.0
        elapsed = time.monotonic() - self._last_playback_end
        return max(0.0, cooldown_seconds - elapsed)

    def is_in_echo_cooldown(self, cooldown_seconds: float = 0.45) -> bool:
        return self.remaining_echo_cooldown(cooldown_seconds) > 0.0

    async def stop_playback(self) -> None:
        proc = self._playback_proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                proc.kill()
            self._last_playback_end = time.monotonic()
        self._playback_proc = None
        self._is_playing = False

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

        self._is_playing = True
        self._playback_proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await self._playback_proc.wait()
        finally:
            self._playback_proc = None
            self._is_playing = False
            self._last_playback_end = time.monotonic()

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
        vad_threshold: float = 0.014,
        silence_seconds: float = 0.65,
        max_seconds: float = 18.0,
        on_level: Callable[[float], Awaitable[None]] | None = None,
    ) -> bytes:
        """Record one spoken command with HPF, Silero neural VAD + energy hysteresis, pre-roll, and AGC."""
        if sd is None:
            raise RuntimeError("Библиотека sounddevice / PortAudio недоступна.")

        self._stop_recording_event.clear()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=180)
        block_size = DEFAULT_CHUNK_SAMPLES  # 64 ms (2 x 512 samples)
        chunk_sec = block_size / SAMPLE_RATE
        dev_arg: int | str | None = None if device in ("", "default") else device

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            chunk = indata[:, 0].copy()
            try:
                loop.call_soon_threadsafe(queue.put_nowait, chunk)
            except Exception:
                pass

        hpf = HighPassFilter()
        silero = StreamingSileroVAD()

        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=6)  # ~384 ms pre-roll
        candidate_buf: list[np.ndarray] = []
        frames_collected: list[np.ndarray] = []
        noise_window: collections.deque[float] = collections.deque(maxlen=20)
        speech_started = False
        active_speech_chunks = 0
        silence_chunks = 0

        min_speech_chunks = 2  # >= 128 ms of continuous speech to reject key clicks
        max_chunks = max(20, int(max_seconds / chunk_sec))
        silence_limit = max(5, int(math.ceil(silence_seconds / chunk_sec)))
        initial_wait_limit = max(60, int(5.0 / chunk_sec))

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
                        raw_chunk = await asyncio.wait_for(queue.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        continue

                    chunk = hpf.process(raw_chunk)
                    rms = float(np.sqrt(np.mean(np.square(chunk))))
                    level = min(1.0, rms * 18.0)
                    if on_level:
                        await on_level(level)

                    prob = silero.speech_prob(chunk) if silero.available else 0.0

                    # Adaptive noise floor updated ONLY on quiet/non-speech frames
                    floor = float(np.median(noise_window)) if len(noise_window) >= 3 else 0.0
                    start_energy = min(0.055, max(vad_threshold, floor * 2.2))
                    cont_energy = min(0.040, max(vad_threshold * 0.65, floor * 1.45))

                    if silero.available:
                        min_voice_rms = max(0.0028, min(vad_threshold * 0.45, floor * 1.35))
                        is_speech = (
                            (prob >= 0.48 and rms >= min_voice_rms)
                            if not speech_started
                            else (prob >= 0.30 and rms >= min_voice_rms * 0.7)
                        )
                    else:
                        is_speech = rms >= (cont_energy if speech_started else start_energy)

                    if not speech_started and not is_speech:
                        noise_window.append(rms)

                    if is_speech:
                        if not speech_started:
                            candidate_buf.append(chunk)
                            if len(candidate_buf) >= min_speech_chunks:
                                speech_started = True
                                frames_collected.extend(pre_roll)
                                pre_roll.clear()
                                frames_collected.extend(candidate_buf)
                                active_speech_chunks += len(candidate_buf)
                                candidate_buf.clear()
                                silence_chunks = 0
                        else:
                            frames_collected.append(chunk)
                            active_speech_chunks += 1
                            silence_chunks = 0
                    elif speech_started:
                        frames_collected.append(chunk)
                        silence_chunks += 1
                        if silence_chunks >= silence_limit:
                            break
                    else:
                        if candidate_buf:
                            pre_roll.extend(candidate_buf)
                            candidate_buf.clear()
                        pre_roll.append(chunk)
                        if idx >= initial_wait_limit:
                            break
        finally:
            if on_level:
                await on_level(0.0)

        if not frames_collected or not speech_started or active_speech_chunks < min_speech_chunks:
            return b""

        audio = normalize_speech_audio(np.concatenate(frames_collected))
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        return pcm16_to_wav_bytes(pcm16, sample_rate=SAMPLE_RATE)
