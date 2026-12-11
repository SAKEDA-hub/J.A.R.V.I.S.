"""Zero-token local wake-word listener (openWakeWord or continuous Silero VAD + Whisper spotter)."""

from __future__ import annotations

import asyncio
import collections
import math
import re
from typing import Any, Awaitable, Callable

import numpy as np

from jarvis.core.config_manager import ConfigManager
from jarvis.core.state import JarvisState, RuntimeState
from jarvis.tts_stt.audio_io import (
    AudioIO,
    DEFAULT_CHUNK_SAMPLES,
    HighPassFilter,
    SAMPLE_RATE,
    StreamingSileroVAD,
    normalize_speech_audio,
    open_resampling_input_stream,
    pcm16_to_wav_bytes,
)
from jarvis.tts_stt.stt import STTEngine

_FUZZY_WAKE_RE = re.compile(
    r"\b(?:джарв\w*|жарв\w*|чарв\w*|джадис|жардис|джарфес|джаркас|жаркас|jarv\w*|garvis|charvis)\b",
    re.IGNORECASE | re.UNICODE,
)

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None  # type: ignore[assignment]


class WakeWordListener:
    """Listens locally for 'Джарвис' / 'Jarvis' with 0 cloud tokens while idle."""

    def __init__(
        self,
        config_manager: ConfigManager,
        state: RuntimeState,
        stt: STTEngine,
        on_wake: Callable[[str], Awaitable[None]],
        audio: AudioIO | None = None,
        should_skip_cloud_retranscribe: Callable[[str], bool] | None = None,
    ) -> None:
        self._cfg = config_manager
        self._state = state
        self._stt = stt
        self._on_wake = on_wake
        self._audio = audio
        self._should_skip_cloud_retranscribe = should_skip_cloud_retranscribe
        self._running = False
        self._task: asyncio.Task[Any] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _strip_leading_wake(self, text: str, wake_words: list[str]) -> tuple[bool, str]:
        low = text.lower().strip()
        for ww in wake_words:
            if not ww:
                continue
            idx = low.find(ww)
            if idx != -1:
                remainder = text[idx + len(ww) :].strip(" ,.!?:;-—")
                return True, remainder
        m = _FUZZY_WAKE_RE.search(text)
        if m:
            remainder = text[m.end() :].strip(" ,.!?:;-—")
            return True, remainder
        return False, ""

    def _match_wake_word(self, text: str) -> tuple[bool, str]:
        wake_words = [
            str(w).lower().strip()
            for w in self._cfg.config.get("voice", {}).get("wake_words", ["джарвис", "jarvis"])
        ]
        matched, remainder = self._strip_leading_wake(text, wake_words)
        if not matched:
            return False, ""
        # Strip repeated wake words ("Джарвис, Джарвис, открой браузер")
        while remainder:
            again, next_rem = self._strip_leading_wake(remainder, wake_words)
            if not again:
                break
            # Only strip if the repeated wake word is at the very start of remainder
            low_rem = remainder.lower().lstrip()
            starts_with_ww = any(low_rem.startswith(ww) for ww in wake_words if ww) or bool(
                _FUZZY_WAKE_RE.match(low_rem)
            )
            if not starts_with_ww:
                break
            remainder = next_rem
        return True, remainder

    def _can_listen_now(self) -> bool:
        voice_cfg = self._cfg.config.get("voice", {})
        enabled = bool(voice_cfg.get("wake_word_enabled", True)) and self._state.wake_word_active
        can_state = self._state.state in (JarvisState.IDLE, JarvisState.AWAITING_CONFIRMATION)
        return self._running and enabled and not self._state.mic_muted and can_state

    async def _loop(self) -> None:
        if sd is None:
            await self._state.add_log("WARN", "wake", "PortAudio недоступен: Wake Word отключён.")
            return

        oww_model = None
        engine_pref = str(self._cfg.config.get("voice", {}).get("wake_word_engine", "auto")).lower()
        if engine_pref in ("auto", "openwakeword"):
            try:
                from openwakeword.model import Model as OWWModel  # type: ignore[import-not-found]

                oww_model = OWWModel()
                await self._state.add_log("INFO", "wake", "Активирован локальный движок openWakeWord (0 токенов).")
            except Exception:
                oww_model = None

        if oww_model is None and not self._stt.has_local_whisper():
            await self._state.add_log(
                "INFO",
                "wake",
                "Локальный Wake Word ожидает установки faster-whisper или openWakeWord. "
                "Push-to-Talk (Space в окне / Super+J) готов к работе.",
            )
            return

        if oww_model is None:
            vad_probe = StreamingSileroVAD()
            vad_label = "Silero Neural VAD + faster-whisper" if vad_probe.available else "Adaptive VAD + faster-whisper"
            await self._state.add_log(
                "INFO",
                "wake",
                f"Активирован локальный {vad_label} детектор «Джарвис» (0 токенов в ожидании).",
            )

        while self._running:
            if not self._can_listen_now():
                await asyncio.sleep(0.15)
                continue

            if self._audio is not None:
                rem = self._audio.remaining_echo_cooldown(0.45)
                if rem > 0.0:
                    await asyncio.sleep(min(0.15, rem))
                    continue

            voice_cfg = self._cfg.config.get("voice", {})
            try:
                if oww_model is not None:
                    await self._listen_openwakeword(oww_model, voice_cfg)
                else:
                    await self._listen_local_vad_whisper(voice_cfg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._state.add_log("WARN", "wake", f"Wake listener pause: {exc}")
                await asyncio.sleep(1.5)

    async def _listen_openwakeword(self, oww_model: Any, voice_cfg: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=40)
        dev = voice_cfg.get("input_device", "default")
        dev_arg = None if dev in ("", "default") else dev
        thresh = float(voice_cfg.get("wake_sensitivity", 0.55))

        def _cb(indata: np.ndarray, frames: int, t: Any, status: Any) -> None:
            pcm16 = np.clip(indata[:, 0] * 32767.0, -32768, 32767).astype(np.int16)
            try:
                loop.call_soon_threadsafe(q.put_nowait, pcm16)
            except Exception:
                pass

        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=1280, device=dev_arg, callback=_cb
        ):
            while self._can_listen_now() and self._state.state == JarvisState.IDLE:
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue
                if self._audio is not None and self._audio.is_in_echo_cooldown(0.45):
                    oww_model.reset()
                    continue
                preds = oww_model.predict(chunk)
                if any(score >= thresh for score in preds.values()):
                    oww_model.reset()
                    break
            else:
                return

        await self._on_wake("")

    async def _listen_local_vad_whisper(self, voice_cfg: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=128)
        dev = voice_cfg.get("input_device", "default")
        dev_arg = None if dev in ("", "default") else dev
        base_thresh = float(voice_cfg.get("vad_energy_threshold", 0.008))
        silence_sec = float(voice_cfg.get("vad_silence_seconds", 0.65))
        block_size = DEFAULT_CHUNK_SAMPLES  # 64 ms = 2 x 512 Silero frames
        chunk_sec = block_size / SAMPLE_RATE

        min_speech_chunks = 2  # >= 128 ms of speech for fast wake pickup (Silero rejects key clicks)
        silence_limit = max(6, int(math.ceil(max(0.45, silence_sec) / chunk_sec)))
        max_burst_chunks = max(120, int(12.0 / chunk_sec))  # ~12.0 s max wake+command/dictation burst

        def _enqueue(chunk: np.ndarray) -> None:
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(chunk)
            except asyncio.QueueFull:
                pass

        def _on_chunk(chunk: np.ndarray) -> None:
            try:
                loop.call_soon_threadsafe(_enqueue, chunk)
            except Exception:
                pass

        hpf = HighPassFilter()
        silero = StreamingSileroVAD()
        pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=8)  # ~512 ms
        noise_window: collections.deque[float] = collections.deque(maxlen=24)

        candidate_buf: list[np.ndarray] = []
        buf: list[np.ndarray] = []
        triggered = False
        active_speech_chunks = 0
        quiet_chunks = 0

        wake_result: tuple[str, bytes | None] | None = None

        with open_resampling_input_stream(
            device=dev_arg,
            block_16k=block_size,
            on_chunk_16k=_on_chunk,
        ):
            while self._can_listen_now():
                # Re-read live threshold/device changes; reopen stream if input device changed
                cur_voice = self._cfg.config.get("voice", {})
                if cur_voice.get("input_device", "default") != dev:
                    return
                base_thresh = float(cur_voice.get("vad_energy_threshold", base_thresh))

                try:
                    raw_chunk = await asyncio.wait_for(q.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue

                if self._audio is not None and self._audio.is_in_echo_cooldown(0.45):
                    pre_roll.clear()
                    candidate_buf.clear()
                    buf.clear()
                    triggered = False
                    active_speech_chunks = 0
                    quiet_chunks = 0
                    silero.reset()
                    continue

                chunk = hpf.process(raw_chunk)
                rms = float(np.sqrt(np.mean(np.square(chunk))))
                prob = silero.speech_prob(chunk) if silero.available else 0.0

                floor = float(np.median(noise_window)) if len(noise_window) >= 4 else 0.0
                start_energy = min(0.045, max(base_thresh, floor * 2.0))
                cont_energy = min(0.032, max(base_thresh * 0.60, floor * 1.40))

                if silero.available:
                    min_voice_rms = max(0.0018, min(base_thresh * 0.40, floor * 1.30))
                    is_speech = (
                        (prob >= 0.42 and rms >= min_voice_rms)
                        if not triggered
                        else (prob >= 0.24 and rms >= min_voice_rms * 0.65)
                    )
                else:
                    is_speech = rms >= (cont_energy if triggered else start_energy)

                if not triggered and not is_speech:
                    noise_window.append(rms)

                burst_ready = False
                if is_speech:
                    if not triggered:
                        candidate_buf.append(chunk)
                        if len(candidate_buf) >= min_speech_chunks:
                            triggered = True
                            buf.extend(pre_roll)
                            pre_roll.clear()
                            buf.extend(candidate_buf)
                            active_speech_chunks = len(candidate_buf)
                            candidate_buf.clear()
                            quiet_chunks = 0
                    else:
                        buf.append(chunk)
                        active_speech_chunks += 1
                        quiet_chunks = 0
                        if len(buf) >= max_burst_chunks:
                            burst_ready = True
                elif triggered:
                    buf.append(chunk)
                    quiet_chunks += 1
                    if quiet_chunks >= silence_limit or len(buf) >= max_burst_chunks:
                        burst_ready = True
                else:
                    if candidate_buf:
                        pre_roll.extend(candidate_buf)
                        candidate_buf.clear()
                    pre_roll.append(chunk)

                if not burst_ready:
                    continue

                utterance_chunks = buf
                speech_frames = active_speech_chunks
                buf = []
                triggered = False
                active_speech_chunks = 0
                quiet_chunks = 0
                silero.reset()

                if speech_frames < min_speech_chunks:
                    continue

                audio = normalize_speech_audio(np.concatenate(utterance_chunks))
                pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
                wav_bytes = pcm16_to_wav_bytes(pcm16)

                # Always use 0-token local Whisper for idle wake-word detection
                text = await self._stt.transcribe_local(wav_bytes)
                if not text:
                    continue

                # If awaiting safety confirmation, release mic and forward straight through
                if (
                    self._state.state == JarvisState.AWAITING_CONFIRMATION
                    and self._state.pending_confirmation is not None
                ):
                    wake_result = (text, None)
                    break

                matched, remainder = self._match_wake_word(text)
                if matched:
                    wake_result = (remainder, wav_bytes if remainder else None)
                    break

        if wake_result is None:
            return

        remainder, wav_bytes = wake_result
        if remainder and wav_bytes is not None:
            # Skip cloud re-transcription ONLY when local transcript already matches a clear Tier 0 rule
            # or user explicitly pinned local-only faster_whisper. For names, messages & questions,
            # fast Gemini STT gives far cleaner Russian/English accuracy!
            stt_cfg = self._cfg.config.get("stt", {})
            provider = str(stt_cfg.get("provider", "auto")).lower()
            fast_local = bool(
                self._should_skip_cloud_retranscribe and self._should_skip_cloud_retranscribe(remainder)
            )
            if provider != "faster_whisper" and not fast_local:
                try:
                    accurate = await self._stt.transcribe(wav_bytes)
                    if accurate:
                        m2, rem2 = self._match_wake_word(accurate)
                        if m2 and rem2:
                            remainder = rem2
                        elif not m2:
                            remainder = accurate
                except Exception:
                    pass

        await self._on_wake(remainder)
