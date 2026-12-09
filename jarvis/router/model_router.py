"""3-Tier Model Router: Confirmation intercept -> Tier 0 -> Expert/Tier 2 -> Tier 1."""

from __future__ import annotations

import time
from dataclasses import dataclass

from jarvis.core.config_manager import ConfigManager
from jarvis.core.state import RuntimeState
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import SafetyGuard


@dataclass
class RouteResponse:
    reply: str
    tier: str
    latency_ms: int
    tokens: int = 0
    requires_confirmation: bool = False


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
        "реализуй",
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
    ) -> None:
        self._cfg = config_manager
        self._safety = safety
        self._state = state
        self._tier0 = tier0
        self._tier1 = tier1
        self._tier2 = tier2

    async def route(self, text: str) -> RouteResponse:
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
                if self._safety.matches_confirm_phrase(cleaned):
                    await self._state.set_pending_confirmation(None)
                    result = await pending.callback()
                    return RouteResponse(
                        reply=f"Подтверждение принято, {title}. {result}",
                        tier="SAFETY",
                        latency_ms=int((time.perf_counter() - start) * 1000),
                    )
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
                task_prompt = cleaned.replace(trig, "").strip(" ,:.-") or cleaned
                msg = await self._tier2.launch(title=task_prompt[:64], prompt=task_prompt)
                return RouteResponse(
                    reply=msg,
                    tier="L2",
                    latency_ms=int((time.perf_counter() - start) * 1000),
                )

        # 2. Tier 0 — Instant deterministic local rules (0 tokens)
        if router_cfg.get("tier0_enabled", True):
            t0 = await self._tier0.try_handle(cleaned)
            if t0.handled:
                return RouteResponse(
                    reply=t0.reply,
                    tier="L0",
                    latency_ms=int((time.perf_counter() - start) * 1000),
                    tokens=0,
                    requires_confirmation=t0.requires_confirmation,
                )

        # 3. Direct coding auto-escalation if no Tier 1 key is set or auto_escalate_coding is on
        if router_cfg.get("auto_escalate_coding", True) and any(h in low for h in self.CODING_HINTS):
            msg = await self._tier2.launch(title=cleaned[:64], prompt=cleaned)
            return RouteResponse(
                reply=msg,
                tier="L2",
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        # 4. Tier 1 — Fast Brain with Function Calling
        t1 = await self._tier1.ask(cleaned)
        return RouteResponse(
            reply=t1.reply,
            tier="L2" if t1.delegated else "L1",
            latency_ms=int((time.perf_counter() - start) * 1000),
            tokens=t1.tokens,
            requires_confirmation=t1.requires_confirmation,
        )
