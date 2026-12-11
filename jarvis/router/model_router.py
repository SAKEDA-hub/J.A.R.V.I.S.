"""3-Tier Model Router: Confirmation intercept -> Tier 0 -> Expert/Tier 2 -> Tier 1."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from jarvis.core.config_manager import ConfigManager
from jarvis.core.memory_store import LocalMemoryStore
from jarvis.core.persona import PersonaEngine
from jarvis.core.state import RuntimeState
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import SafetyGuard

_QUESTION_START_RE = re.compile(
    r"^(?:как\s+|почему\s+|зачем\s+|что\s+|кто\s+|где\s+|когда\s+|сколько\s+|какой\s+|какая\s+|какие\s+|"
    r"можно\s+ли\b|объясни\b|расскажи\b|подскажи\b|"
    r"how\s+to\b|how\s+do\b|why\b|what\b|who\b|where\b|when\b|explain\b|tell\s+me\b)",
    re.IGNORECASE | re.UNICODE,
)


@dataclass
class RouteResponse:
    reply: str
    tier: str
    latency_ms: int
    tokens: int = 0
    requires_confirmation: bool = False
    already_spoken: bool = False


class ModelRouter:
    """Dispatches user utterances across Safety confirmation, Tier 0, Tier 1, and Tier 2."""

    CODING_HINTS: tuple[str, ...] = (
        "создай проект",
        "напиши приложение",
        "напиши скрипт",
        "исправь баг",
        "почини баг",
        "исправь базу",
        "исправить базу",
        "почини базу",
        "исправить код",
        "исправь проект",
        "сделай в проекте",
        "добавь в проект",
        "внеси изменения в проект",
        "сделай рефакторинг",
        "задеплой",
        "напиши код",
        "build a project",
        "fix the bug",
        "fix the database",
        "change the code",
    )

    def __init__(
        self,
        config_manager: ConfigManager,
        safety: SafetyGuard,
        state: RuntimeState,
        tier0: Tier0Rules,
        tier1: Tier1FastBrain,
        tier2: Tier2HeavyEngine,
        persona: PersonaEngine | None = None,
        memory_store: LocalMemoryStore | None = None,
    ) -> None:
        self._cfg = config_manager
        self._safety = safety
        self._state = state
        self._tier0 = tier0
        self._tier1 = tier1
        self._tier2 = tier2
        self._persona: PersonaEngine | None = persona or getattr(tier1, "_persona", None)
        self._memory = memory_store

    def _handle_memory_command(self, text: str) -> str | None:
        if self._memory is None:
            return None
        title = str(self._cfg.config.get("persona", {}).get("user_title", "сэр"))
        remember = re.match(
            r"^(?:джарвис[,:]?\s+)?(?:запомни(?:\s+для\s+проекта)?|"
            r"сохрани\s+в\s+память|добавь\s+в\s+память)\s*(?:что\s+)?(.+?)\s*[.!?]*$",
            text.strip(),
            flags=re.IGNORECASE | re.UNICODE,
        )
        recall = re.match(
            r"^(?:джарвис[,:]?\s+)?(?:что\s+ты\s+помнишь|что\s+сохранено\s+в\s+памяти|"
            r"покажи\s+память)(?:\s+(?:о|про|по)\s+проект\w*)?\s*[.!?]*$",
            text.strip(),
            flags=re.IGNORECASE | re.UNICODE,
        )
        forget = re.match(
            r"^(?:джарвис[,:]?\s+)?забудь(?:\s+из\s+памяти)?\s+(?:что\s+)?(.+?)\s*[.!?]*$",
            text.strip(),
            flags=re.IGNORECASE | re.UNICODE,
        )
        history = re.match(
            r"^(?:джарвис[,:]?\s+)?(?:покажи\s+)?(?:последние\s+задачи|историю\s+задач|"
            r"последние\s+проверки|журнал\s+задач)\s*[.!?]*$",
            text.strip(),
            flags=re.IGNORECASE | re.UNICODE,
        )
        if not remember and not recall and not history and not forget:
            return None
        if not self._memory.enabled:
            return f"Постоянная память выключена в настройках, {title}."

        project = self._memory.current_project()
        if project is None:
            return (
                "Не удалось определить папку проекта. Укажите её в настройках «ИИ и Голос», "
                "затем повторите команду."
            )
        if forget:
            removed = self._memory.forget_memory(project, forget.group(1))
            return (
                "Удалил совпавшую заметку из памяти проекта."
                if removed == 1
                else f"Удалил из памяти проекта {removed} заметок."
                if removed > 1
                else "Совпадающей заметки в памяти проекта нет."
            )
        if history:
            tasks = self._memory.recent_tasks(project, limit=5)
            if not tasks:
                return "Для этого проекта в журнале пока нет фоновых задач."
            status_labels = {
                "completed": "завершена",
                "failed": "ошибка",
                "running": "выполняется",
                "cancelled": "отменена",
            }
            quality_labels = {
                "passed": "проверки пройдены",
                "needs_human": "нужна ручная проверка",
                "not_applicable": "проверка не требовалась",
                "unknown": "отчёт о проверках отсутствует",
            }
            entries = []
            for task in tasks:
                stamp = datetime.fromtimestamp(task["created_at"]).strftime("%d.%m %H:%M")
                status = status_labels.get(task["status"], task["status"])
                quality = quality_labels.get(task["quality_status"], "статус проверки неизвестен")
                entries.append(
                    f"{stamp}: {task['task_id']} через {task['provider']}, {status}, {quality}"
                )
            return "Журнал задач проекта: " + "; ".join(entries)
        if remember:
            note = remember.group(1).strip()
            if not note:
                return "Скажите, что именно сохранить в памяти проекта."
            added = self._memory.remember(project, note)
            return (
                f"{('Запомнил' if added else 'Эта заметка уже сохранена')} в локальной памяти проекта, {title}."
            )

        notes = self._memory.search_memory(project, limit=5)
        if not notes:
            return "В постоянной памяти этого проекта пока нет заметок."
        return "Память проекта: " + "; ".join(f"{index}. {note}" for index, note in enumerate(notes, 1))

    def _record_memory(self, user_text: str, assistant_reply: str) -> None:
        if self._persona is not None and user_text and assistant_reply:
            self._persona.append("user", user_text)
            self._persona.append("assistant", assistant_reply)

    async def route(
        self,
        text: str,
        on_action_start: Callable[[str], None] | None = None,
    ) -> RouteResponse:
        start = time.perf_counter()
        cleaned = text.strip()
        title = str(self._cfg.config.get("persona", {}).get("user_title", "сэр"))

        # 0. Intercept pending Redlist confirmation first!
        pending = self._state.pending_confirmation
        if pending is not None:
            if time.time() > pending.expires_at:
                await self._state.set_pending_confirmation(None)
                self._safety.record_audit(
                    pending.action_name, pending.category, "confirm", "expired", pending.details
                )
            else:
                if self._safety.matches_cancel_phrase(cleaned):
                    await self._state.set_pending_confirmation(None)
                    self._safety.record_audit(
                        pending.action_name, pending.category, "confirm", "cancelled", pending.details
                    )
                    return RouteResponse(
                        reply=f"Действие отменено, {title}.",
                        tier="SAFETY",
                        latency_ms=int((time.perf_counter() - start) * 1000),
                    )
                if self._safety.matches_confirm_phrase(cleaned):
                    await self._state.set_pending_confirmation(None)
                    result = await pending.callback()
                    return RouteResponse(
                        reply=f"Подтверждение принято, {title}. {result}",
                        tier="SAFETY",
                        latency_ms=int((time.perf_counter() - start) * 1000),
                    )
                return RouteResponse(
                    reply=(
                        f"Ожидаю подтверждение для: {pending.description}. "
                        'Скажите «подтверждаю» или «отмена».'
                    ),
                    tier="SAFETY",
                    latency_ms=int((time.perf_counter() - start) * 1000),
                    requires_confirmation=True,
                )

        # 1. Explicit Expert Mode trigger -> Tier 2 async background
        try:
            memory_reply = self._handle_memory_command(cleaned)
        except Exception as exc:
            await self._state.add_log(
                "WARN", "memory", f"Не удалось выполнить команду памяти ({type(exc).__name__})."
            )
            memory_reply = "Постоянная память сейчас недоступна."
        if memory_reply is not None:
            self._record_memory(cleaned, memory_reply)
            return RouteResponse(
                reply=memory_reply,
                tier="MEMORY",
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        router_cfg = self._cfg.config.get("router", {})
        low = cleaned.lower()
        for trig in router_cfg.get("expert_triggers", []):
            t = str(trig).lower().strip()
            if t and t in low:
                task_prompt = re.sub(re.escape(t), "", cleaned, flags=re.IGNORECASE).strip(" ,:.-") or cleaned
                msg = await self._tier2.launch(title=task_prompt[:64], prompt=task_prompt)
                self._record_memory(cleaned, msg)
                return RouteResponse(
                    reply=msg,
                    tier="L2",
                    latency_ms=int((time.perf_counter() - start) * 1000),
                )

        # 2. Tier 0 — Instant deterministic local rules (0 tokens)
        if router_cfg.get("tier0_enabled", True):
            t0 = await self._tier0.try_handle(cleaned, on_action_start=on_action_start)
            if t0.handled:
                # Share Tier 0 turn with PersonaEngine so Tier 1 follow-ups ("закрой его", "а завтра?") have context
                if not t0.requires_confirmation:
                    self._record_memory(cleaned, t0.reply)
                return RouteResponse(
                    reply=t0.reply,
                    tier="L0",
                    latency_ms=int((time.perf_counter() - start) * 1000),
                    tokens=0,
                    requires_confirmation=t0.requires_confirmation,
                    already_spoken=t0.already_spoken,
                )

        # 3. Direct coding auto-escalation (skip informational questions like "как написать скрипт?")
        if (
            router_cfg.get("auto_escalate_coding", True)
            and not _QUESTION_START_RE.search(low)
            and any(h in low for h in self.CODING_HINTS)
        ):
            msg = await self._tier2.launch(title=cleaned[:64], prompt=cleaned)
            self._record_memory(cleaned, msg)
            return RouteResponse(
                reply=msg,
                tier="L2",
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        # 4. Tier 1 — Fast Brain with Function Calling + live PC telemetry context
        memory_context = ""
        if self._memory is not None:
            project = self._memory.current_project()
            if project is not None:
                try:
                    memory_context = self._memory.remember_context(project, cleaned)
                except Exception as exc:
                    await self._state.add_log(
                        "WARN", "memory", f"Не удалось прочитать заметки проекта ({type(exc).__name__})."
                    )
        t1 = await self._tier1.ask(
            cleaned,
            on_action_start=on_action_start,
            runtime_context=self._state.telemetry,
            memory_context=memory_context,
        )
        return RouteResponse(
            reply=t1.reply,
            tier="L2" if t1.delegated else "L1",
            latency_ms=int((time.perf_counter() - start) * 1000),
            tokens=t1.tokens,
            requires_confirmation=t1.requires_confirmation,
            already_spoken=t1.already_spoken,
        )
