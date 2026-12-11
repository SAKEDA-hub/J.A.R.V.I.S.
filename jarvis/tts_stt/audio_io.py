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
    """2nd-order Butterworth ~95 Hz IIR high-pass filter (pure NumPy, stateful across chunks).

    Eliminates Intel DMIC DC offset, 50/60 Hz hum, laptop fan rumble, and desk knocks
    cleanly while preserving the 150-7500 Hz speech band with zero phase distortion in passband.
    """

    def __init__(self, cutoff_hz: float = 95.0, sample_rate: int = SAMPLE_RATE) -> None:
        w0 = 2.0 * math.pi * (cutoff_hz / float(sample_rate))
        cos_w0 = math.cos(w0)
        alpha = math.sin(w0) / math.sqrt(2.0)  # Butterworth Q = 1/sqrt(2)
        a0 = 1.0 + alpha
        self._b0 = ((1.0 + cos_w0) / 2.0) / a0
        self._b1 = (-(1.0 + cos_w0)) / a0
        self._b2 = ((1.0 + cos_w0) / 2.0) / a0
        self._a1 = (-2.0 * cos_w0) / a0
        self._a2 = (1.0 - alpha) / a0
        self._z1 = 0.0
        self._z2 = 0.0

    def reset(self) -> None:
        self._z1 = 0.0
        self._z2 = 0.0

    def process(self, chunk: np.ndarray) -> np.ndarray:
        x = np.asarray(chunk, dtype=np.float32)
        if x.size == 0:
            return x
        out = np.empty_like(x)
        b0, b1, b2, a1, a2 = self._b0, self._b1, self._b2, self._a1, self._a2
        z1, z2 = self._z1, self._z2
        for i in range(x.size):
            xi = float(x[i])
            yi = b0 * xi + z1
            z1 = b1 * xi - a1 * yi + z2
            z2 = b2 * xi - a2 * yi
            out[i] = yi
        self._z1, self._z2 = z1, z2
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


def resample_to_16k(chunk: np.ndarray, src_rate: int) -> np.ndarray:
    """Resample arbitrary mono float32 audio chunk cleanly to 16 kHz."""
    x = np.asarray(chunk, dtype=np.float32).reshape(-1)
    if src_rate == SAMPLE_RATE or x.size == 0:
        return x
    if src_rate == 48000 and x.size >= 3:
        n = (x.size // 3) * 3
        return x[:n].reshape(-1, 3).mean(axis=1).astype(np.float32)
    dst_len = max(1, int(round(x.size * (SAMPLE_RATE / float(src_rate)))))
    src_idx = np.linspace(0.0, x.size - 1, dst_len, dtype=np.float32)
    return np.interp(src_idx, np.arange(x.size, dtype=np.float32), x).astype(np.float32)


def open_resampling_input_stream(
    *,
    device: int | str | None,
    block_16k: int,
    on_chunk_16k: Callable[[np.ndarray], None],
) -> Any:
    """Open PortAudio InputStream at 16 kHz, falling back to 48/44.1 kHz with clean decimation."""
    if sd is None:
        raise RuntimeError("Библиотека sounddevice / PortAudio недоступна.")

    rates_to_try = (SAMPLE_RATE, 48000, 44100)
    last_exc: Exception | None = None
    for rate in rates_to_try:
        blk = int(round(block_16k * (rate / float(SAMPLE_RATE))))
        buf_acc: list[np.ndarray] = []

        def _make_cb(sr: int) -> Callable[..., None]:
            def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
                mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                if sr == SAMPLE_RATE:
                    on_chunk_16k(mono)
                    return
                res = resample_to_16k(mono, sr)
                buf_acc.append(res)
                merged = np.concatenate(buf_acc)
                buf_acc.clear()
                offset = 0
                while offset + block_16k <= merged.size:
                    on_chunk_16k(merged[offset : offset + block_16k])
                    offset += block_16k
                if offset < merged.size:
                    buf_acc.append(merged[offset:])
            return _cb

        try:
            return sd.InputStream(
                samplerate=rate,
                channels=1,
                dtype="float32",
                blocksize=blk,
                device=device,
                callback=_make_cb(rate),
            )
        except Exception as exc:
            last_exc = exc
            continue
    raise RuntimeError(f"Не удалось открыть микрофон ({device or 'default'}): {last_exc}")


async def is_system_mic_muted() -> bool:
    """Return True if the PipeWire default audio source is currently muted."""
    if not shutil.which("wpctl"):
        return False
    try:
        proc = await asyncio.create_subprocess_exec(
            "wpctl",
            "get-volume",
            "@DEFAULT_AUDIO_SOURCE@",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=1.5)
        return "[MUTED]" in out.decode("utf-8", errors="replace").upper()
    except Exception:
        return False


async def unmute_system_mic() -> bool:
    """Unmute PipeWire default audio source if muted; returns True if it was unmuted."""
    if not await is_system_mic_muted():
        return False
    try:
        proc = await asyncio.create_subprocess_exec(
            "wpctl",
            "set-mute",
            "@DEFAULT_AUDIO_SOURCE@",
            "0",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.communicate(), timeout=1.5)
        return proc.returncode == 0
    except Exception:
        return False


def normalize_speech_audio(audio: np.ndarray) -> np.ndarray:
    """Remove residual DC, softly gate stationary noise floor, and apply smooth AGC for clear STT."""
    if audio.size == 0:
        return audio.astype(np.float32)
    x = np.asarray(audio, dtype=np.float32)
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(np.square(x))))
    if peak <= 0.0018 or rms <= 1e-5:
        return x

    # Soft noise gate on stationary background frames (reduces fan hiss between words)
    frame_len = 320  # 20 ms at 16 kHz
    if x.size >= frame_len * 6:
        n_frames = x.size // frame_len
        framed = x[: n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(np.square(framed), axis=1))
        noise_floor = float(np.percentile(frame_rms, 15))
        speech_p90 = float(np.percentile(frame_rms, 90))
        if noise_floor > 0.0 and speech_p90 > noise_floor * 2.4:
            gate_thresh = noise_floor * 1.45
            gains = np.where(frame_rms >= gate_thresh, 1.0, 0.30).astype(np.float32)
            # Smooth gate transitions across adjacent frames to prevent clicks
            kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
            smooth_gains = np.convolve(gains, kernel, mode="same")
            x = x.copy()
            x[: n_frames * frame_len] = (framed * smooth_gains[:, None]).reshape(-1)
            rms = float(np.sqrt(np.mean(np.square(x))))
            peak = float(np.max(np.abs(x)))

    # Aim for healthy speech RMS (~0.115) without clipping peaks (> 0.88), up to 10x for quiet laptop DMICs
    target_rms_gain = 0.115 / max(rms, 1e-5)
    max_peak_gain = 0.88 / max(peak, 1e-5)
    gain = min(10.0, max(1.0, min(target_rms_gain, max_peak_gain)))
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

    def __init__(self, voice_enhance: bool = False) -> None:
        self._playback_proc: asyncio.subprocess.Process | None = None
        self._stop_recording_event = asyncio.Event()
        self._last_playback_end: float = 0.0
        self._is_playing: bool = False
        self.voice_enhance: bool = voice_enhance
        self._cancel_gen: int = 0

    @property
    def cancel_generation(self) -> int:
        return self._cancel_gen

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

    async def stop_playback(self, *, bump_cancel: bool = True) -> None:
        if bump_cancel:
            self._cancel_gen += 1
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

    async def _run_player(self, cmd: list[str]) -> int:
        self._is_playing = True
        self._playback_proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await self._playback_proc.wait()
        finally:
            self._playback_proc = None
            self._is_playing = False
            self._last_playback_end = time.monotonic()

    async def play_file(self, path: Path, *, speech: bool = False) -> None:
        await self.stop_playback(bump_cancel=False)
        ext = path.suffix.lower()
        mpv_bin = shutil.which("mpv")

        if speech and self.voice_enhance and mpv_bin:
            # Subtle cinematic vocal warmth + clarity + light leveling for J.A.R.V.I.S. speech
            af = (
                "lavfi=[equalizer=f=135:width_type=h:w=130:g=2.2,"
                "highshelf=f=5500:g=1.4,"
                "acompressor=threshold=-18dB:ratio=2.2:attack=10:release=110]"
            )
            code = await self._run_player(
                [mpv_bin, "--no-video", "--really-quiet", "--ao=pipewire,pulse,alsa", f"--af={af}", str(path)]
            )
            if code == 0:
                return
            # If stopped externally, don't retry
            if not path.exists():
                return

        cmd: list[str] | None = None
        if ext == ".wav" and shutil.which("pw-play"):
            cmd = ["pw-play", str(path)]
        elif mpv_bin:
            cmd = [mpv_bin, "--no-video", "--really-quiet", "--ao=pipewire,pulse,alsa", str(path)]
        elif shutil.which("ffplay"):
            cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]
        elif shutil.which("paplay"):
            cmd = ["paplay", str(path)]

        if not cmd:
            return
        await self._run_player(cmd)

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

        def _on_chunk(chunk: np.ndarray) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, chunk)
            except Exception:
                pass

        hpf = HighPassFilter()
        silero = StreamingSileroVAD()

        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=8)  # ~512 ms pre-roll
        candidate_buf: list[np.ndarray] = []
        frames_collected: list[np.ndarray] = []
        noise_window: collections.deque[float] = collections.deque(maxlen=20)
        speech_started = False
        active_speech_chunks = 0
        silence_chunks = 0

        min_speech_chunks = 2  # >= 128 ms of continuous speech to reject key clicks
        max_chunks = max(20, int(max_seconds / chunk_sec))
        silence_limit = max(5, int(math.ceil(silence_seconds / chunk_sec)))
        initial_wait_limit = max(60, int(6.0 / chunk_sec))

        try:
            with open_resampling_input_stream(
                device=dev_arg,
                block_16k=block_size,
                on_chunk_16k=_on_chunk,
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
                    level = min(1.0, rms * 24.0)
                    if on_level:
                        await on_level(level)

                    prob = silero.speech_prob(chunk) if silero.available else 0.0

                    # Adaptive noise floor updated ONLY on quiet/non-speech frames
                    floor = float(np.median(noise_window)) if len(noise_window) >= 3 else 0.0
                    start_energy = min(0.045, max(vad_threshold, floor * 2.0))
                    cont_energy = min(0.032, max(vad_threshold * 0.60, floor * 1.40))

                    if silero.available:
                        min_voice_rms = max(0.0018, min(vad_threshold * 0.40, floor * 1.30))
                        is_speech = (
                            (prob >= 0.42 and rms >= min_voice_rms)
                            if not speech_started
                            else (prob >= 0.24 and rms >= min_voice_rms * 0.65)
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
