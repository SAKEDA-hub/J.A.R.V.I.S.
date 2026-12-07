"""Integration tests for Tier 0 rules, Redlist confirmation flow, and Expert Mode routing."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jarvis.core.config_manager import ConfigManager
from jarvis.core.persona import PersonaEngine
from jarvis.core.state import RuntimeState
from jarvis.router.model_router import ModelRouter
from jarvis.router.tier0_rules import Tier0Rules
from jarvis.router.tier1_fast import Tier1FastBrain
from jarvis.router.tier2_heavy import Tier2HeavyEngine
from jarvis.safety.guard import SafetyGuard
from jarvis.tools.registry import ToolRegistry


@pytest.fixture
def router_bundle(tmp_path: Path):
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    cfg = ConfigManager(root_dir=tmp_path)
    state = RuntimeState()
    safety = SafetyGuard(cfg)
    persona = PersonaEngine()
    tools = ToolRegistry(cfg, safety, state)
    tier0 = Tier0Rules(cfg, tools)
    tier1 = Tier1FastBrain(cfg, persona, tools)

    async def _noop_done(_rec):
        return None

    tier2 = Tier2HeavyEngine(cfg, state, on_task_finished=_noop_done)
    tools.set_delegate_heavy(tier2.launch)
    router = ModelRouter(cfg, safety, state, tier0, tier1, tier2)
    return cfg, state, safety, router


@pytest.mark.asyncio
async def test_tier0_time_zero_tokens(router_bundle) -> None:
    _, _, _, router = router_bundle
    res = await router.route("Который час?")
    assert res.tier == "L0"
    assert res.tokens == 0
    assert "Сейчас" in res.reply


@pytest.mark.asyncio
async def test_redlist_confirmation_and_cancel_flow(router_bundle) -> None:
    _, state, safety, router = router_bundle
    res1 = await router.route("Выключи компьютер")
    assert res1.requires_confirmation is True
    assert state.pending_confirmation is not None
    assert "подтверждаю" in res1.reply.lower()

    res2 = await router.route("отмена")
    assert res2.tier == "SAFETY"
    assert state.pending_confirmation is None
    assert any(e["outcome"] == "cancelled" for e in safety.get_audit_log())


@pytest.mark.asyncio
async def test_custom_confirm_macro_requires_confirmation(router_bundle) -> None:
    cfg, state, _, router = router_bundle
    cfg.save_commands(
        {
            "commands": [
                {
                    "id": "safe_but_confirm",
                    "name": "Тестовый макрос",
                    "triggers": ["тест макрос"],
                    "action_type": "shell",
                    "command": "echo hello_macro",
                    "policy": "confirm",
                    "response": "Сделано",
                    "enabled": True,
                }
            ]
        }
    )
    res = await router.route("тест макрос")
    assert res.requires_confirmation is True
    assert state.pending_confirmation is not None

    res_ok = await router.route("подтверждаю")
    assert res_ok.tier == "SAFETY"
    assert "hello_macro" in res_ok.reply
