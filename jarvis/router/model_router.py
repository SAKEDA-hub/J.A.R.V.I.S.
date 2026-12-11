"""3-Tier Model Router: Confirmation intercept -> Tier 0 -> Expert/Tier 2 -> Tier 1."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

from jarvis.core.config_manager import ConfigManager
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
    ) -> None:
        self._cfg = config_manager
        self._safety = safety
        self._state = state
        self._tier0 = tier0
        self._tier1 = tier1
        self._tier2 = tier2
        self._persona: PersonaEngine | None = persona or getattr(tier1, "_persona", None)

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
        t1 = await self._tier1.ask(
            cleaned,
            on_action_start=on_action_start,
            runtime_context=self._state.telemetry,
        )
        return RouteResponse(
            reply=t1.reply,
            tier="L2" if t1.delegated else "L1",
            latency_ms=int((time.perf_counter() - start) * 1000),
            tokens=t1.tokens,
            requires_confirmation=t1.requires_confirmation,
            already_spoken=t1.already_spoken,
        )
