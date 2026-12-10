"""Runtime state machine, transcript, pending confirmations, and background tasks."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable


class JarvisState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    ERROR = "error"


@dataclass(frozen=True)
class TranscriptEntry:
    id: str
    role: str           # user | assistant | system | tool
    text: str
    timestamp: float
    tier: str = ""      # L0 | L1 | L2 | SAFETY
    latency_ms: int = 0
    tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "text": self.text,
            "timestamp": self.timestamp,
            "tier": self.tier,
            "latency_ms": self.latency_ms,
            "tokens": self.tokens,
        }


@dataclass
class PendingConfirmation:
    id: str
    action_name: str
    description: str
    category: str
    details: str
    created_at: float
    expires_at: float
    callback: Callable[[], Awaitable[str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action_name": self.action_name,
            "description": self.description,
            "category": self.category,
            "details": self.details,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }


@dataclass
class BackgroundTaskRecord:
    id: str
    title: str
    prompt: str
    provider: str
    status: str = "running"      # running | completed | failed | cancelled
    quality_status: str = "unknown"  # passed | needs_human | not_applicable | unknown
    project_path: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    output: str = ""
    error: str = ""
    logs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "prompt": self.prompt,
            "provider": self.provider,
            "status": self.status,
            "quality_status": self.quality_status,
            "project_path": self.project_path,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output": self.output,
            "error": self.error,
            "logs": list(self.logs[-60:]),
        }


class RuntimeState:
    """Central reactive store broadcasting events to GUI and WebSocket clients."""

    def __init__(self, max_transcript: int = 200, max_logs: int = 300) -> None:
        self.state: JarvisState = JarvisState.IDLE
        self.status_message: str = "Готов к работе, сэр."
        self.mic_muted: bool = False
        self.wake_word_active: bool = True
        self.audio_level: float = 0.0

        self.transcript: list[TranscriptEntry] = []
        self.logs: list[dict[str, Any]] = []
        self.tasks: dict[str, BackgroundTaskRecord] = {}
        self.task_handles: dict[str, asyncio.Task[Any]] = {}
        self.pending_confirmation: PendingConfirmation | None = None
        self.telemetry: dict[str, Any] = {}

        self._max_transcript = max_transcript
        self._max_logs = max_logs
        self._subscribers: list[Callable[[dict[str, Any]], Awaitable[None]]] = []

    def subscribe(self, callback: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        if callback in self._subscribers:
            self._subscribers.remove(callback)

    async def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "ts": time.time(), **payload}
        stale: list[Callable[[dict[str, Any]], Awaitable[None]]] = []
        for sub in list(self._subscribers):
            try:
                await sub(event)
            except Exception:
                stale.append(sub)
        for sub in stale:
            self.unsubscribe(sub)

    async def set_state(self, state: JarvisState, message: str = "") -> None:
        self.state = state
        if message:
            self.status_message = message
        await self.emit(
            "state",
            {
                "state": self.state.value,
                "message": self.status_message,
                "mic_muted": self.mic_muted,
                "wake_word_active": self.wake_word_active,
            },
        )

    async def add_transcript(
        self,
        role: str,
        text: str,
        tier: str = "",
        latency_ms: int = 0,
        tokens: int = 0,
    ) -> TranscriptEntry:
        entry = TranscriptEntry(
            id=uuid.uuid4().hex[:10],
            role=role,
            text=text,
            timestamp=time.time(),
            tier=tier,
            latency_ms=latency_ms,
            tokens=tokens,
        )
        self.transcript.append(entry)
        if len(self.transcript) > self._max_transcript:
            self.transcript = self.transcript[-self._max_transcript :]
        await self.emit("transcript_item", {"item": entry.to_dict()})
        return entry

    async def add_log(self, level: str, source: str, message: str) -> None:
        item = {
            "ts": time.time(),
            "level": level.upper(),
            "source": source,
            "message": message,
        }
        self.logs.append(item)
        if len(self.logs) > self._max_logs:
            self.logs = self.logs[-self._max_logs :]
        await self.emit("log", {"entry": item})

    async def set_pending_confirmation(
        self, pending: PendingConfirmation | None
    ) -> None:
        self.pending_confirmation = pending
        if pending is not None:
            await self.set_state(
                JarvisState.AWAITING_CONFIRMATION,
                f"Ожидаю подтверждение: {pending.description}",
            )
        await self.emit(
            "confirmation",
            {"pending": pending.to_dict() if pending else None},
        )

    async def update_task(self, record: BackgroundTaskRecord) -> None:
        self.tasks[record.id] = record
        await self.emit("task_update", {"task": record.to_dict()})

    async def set_audio_level(self, level: float) -> None:
        self.audio_level = max(0.0, min(1.0, level))
        await self.emit("audio_level", {"level": round(self.audio_level, 3)})

    async def set_telemetry(self, data: dict[str, Any]) -> None:
        self.telemetry = data
        await self.emit("telemetry", {"telemetry": data})

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "message": self.status_message,
            "mic_muted": self.mic_muted,
            "wake_word_active": self.wake_word_active,
            "audio_level": self.audio_level,
            "transcript": [e.to_dict() for e in self.transcript[-80:]],
            "logs": list(self.logs[-100:]),
            "tasks": [t.to_dict() for t in self.tasks.values()],
            "pending_confirmation": (
                self.pending_confirmation.to_dict()
                if self.pending_confirmation
                else None
            ),
            "telemetry": self.telemetry,
        }
