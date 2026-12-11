"""Tier 2: Async Heavy Artillery (CLI coding agents: claude/codex/opencode/gemini/aider OR Pro LLM)."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
import uuid
from typing import Awaitable, Callable

import httpx

from jarvis.core.config_manager import ConfigManager
from jarvis.core.memory_store import LocalMemoryStore, project_root_for
from jarvis.core.state import BackgroundTaskRecord, RuntimeState
from jarvis.router.opencode_client import resolve_opencode_workspace, run_opencode


class Tier2HeavyEngine:
    """Launches heavy coding / deep reasoning tasks asynchronously via asyncio.create_task."""

    def __init__(
        self,
        config_manager: ConfigManager,
        state: RuntimeState,
        on_task_finished: Callable[[BackgroundTaskRecord], Awaitable[None]],
        memory_store: LocalMemoryStore | None = None,
    ) -> None:
        self._cfg = config_manager
        self._state = state
        self._on_finished = on_task_finished
        self._memory = memory_store

    @staticmethod
    def _quality_status(output: str) -> str:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            return "unknown"
        match = re.fullmatch(
            r"JARVIS_QUALITY_STATUS:\s*(PASS|NEEDS_HUMAN|NOT_APPLICABLE)",
            lines[-1],
            flags=re.IGNORECASE,
        )
        if not match:
            return "unknown"
        return {
            "PASS": "passed",
            "NEEDS_HUMAN": "needs_human",
            "NOT_APPLICABLE": "not_applicable",
        }[match.group(1).upper()]

    async def _persist_task(self, record: BackgroundTaskRecord) -> None:
        if self._memory is None:
            return
        try:
            await self._memory.record_task(
                task_id=record.id,
                project_path=record.project_path,
                provider=record.provider,
                status=record.status,
                quality_status=record.quality_status,
                started_at=record.started_at,
                finished_at=record.finished_at,
                prompt=record.prompt,
                response=record.output or record.error,
                metadata={"log_count": len(record.logs)},
            )
        except Exception as exc:
            await self._state.add_log(
                "WARN", "memory", f"Не удалось сохранить след задачи ({type(exc).__name__})."
            )

    def _default_workspace(self) -> str:
        workspaces = self._cfg.permissions.get("allowed_workspaces", ["~/Work"])
        for raw in workspaces:
            expanded = os.path.expanduser(raw)
            if os.path.isdir(expanded):
                return expanded
        return os.path.expanduser("~")

    async def launch(self, title: str, prompt: str) -> str:
        router_cfg = self._cfg.config.get("router", {})
        provider = str(router_cfg.get("tier2_provider", "claude_cli")).lower()
        user_title = str(self._cfg.config.get("persona", {}).get("user_title", "сэр"))

        project = self._memory.current_project() if self._memory else None
        record = BackgroundTaskRecord(
            id=uuid.uuid4().hex[:8],
            title=title[:80],
            prompt=prompt,
            provider=provider,
            status="running",
            project_path=str(project) if project else "",
            logs=[f"Задача запущена через {provider}..."],
        )
        await self._state.update_task(record)
        await self._persist_task(record)
        await self._state.add_log("INFO", "tier2", f"Started background task [{record.id}] {title} ({provider})")

        handle = asyncio.create_task(self._run_background(record))
        self._state.task_handles[record.id] = handle

        return f"Принял, {user_title}, подключаю основные мощности. Сообщу, когда задача «{title}» будет готова."

    async def cancel_task(self, task_id: str) -> bool:
        handle = self._state.task_handles.get(task_id)
        record = self._state.tasks.get(task_id)
        if handle and not handle.done():
            handle.cancel()
        if record and record.status == "running":
            record.status = "cancelled"
            record.finished_at = time.time()
            record.logs.append("Задача отменена пользователем.")
            await self._state.update_task(record)
            await self._persist_task(record)
            return True
        return False

    async def _run_background(self, record: BackgroundTaskRecord) -> None:
        try:
            provider = record.provider
            if provider.endswith("_cli"):
                output = await self._run_cli_agent(record, provider)
            else:
                output = await self._run_cloud_heavy(record, provider)

            record.quality_status = self._quality_status(output) if provider == "opencode_cli" else "unknown"
            record.output = output.strip()[:6000]
            record.status = "completed"
            record.finished_at = time.time()
            record.logs.append("Задача успешно завершена.")
            await self._state.update_task(record)
            await self._persist_task(record)
            await self._state.add_log("INFO", "tier2", f"Task [{record.id}] completed.")
            await self._on_finished(record)
        except asyncio.CancelledError:
            record.status = "cancelled"
            record.finished_at = time.time()
            await self._state.update_task(record)
            await self._persist_task(record)
        except Exception as exc:
            record.status = "failed"
            record.error = str(exc)
            record.finished_at = time.time()
            record.logs.append(f"Ошибка: {exc}")
            await self._state.update_task(record)
            await self._persist_task(record)
            await self._state.add_log("ERROR", "tier2", f"Task [{record.id}] failed: {exc}")
            await self._on_finished(record)
        finally:
            self._state.task_handles.pop(record.id, None)

    async def _run_cli_agent(self, record: BackgroundTaskRecord, provider: str) -> str:
        if provider == "opencode_cli":
            workspace = resolve_opencode_workspace(self._cfg)
            record.project_path = str(project_root_for(workspace))
            prompt = record.prompt
            if self._memory is not None:
                try:
                    memory_context = self._memory.remember_context(record.project_path, record.prompt)
                    if memory_context:
                        prompt += "\n\n" + memory_context
                except Exception as exc:
                    await self._state.add_log(
                        "WARN", "memory", f"Не удалось добавить заметки к задаче ({type(exc).__name__})."
                    )
            record.logs.append(f"OpenCode: оркестратор запущен в {workspace}...")
            await self._state.update_task(record)
            await self._persist_task(record)
            return await run_opencode(
                self._cfg,
                agent="jarvis",
                prompt=prompt,
                title=f"J.A.R.V.I.S.: {record.title}",
                timeout_seconds=3600,
            )

        cwd = self._default_workspace()
        record.project_path = str(project_root_for(cwd))
        cli_map: dict[str, list[str]] = {
            "claude_cli": ["claude", "-p", record.prompt],
            "codex_cli": ["codex", "exec", record.prompt],
            "gemini_cli": ["gemini", "-p", record.prompt],
            "aider_cli": ["aider", "--message", record.prompt, "--yes-always"],
        }
        args = cli_map.get(provider, ["claude", "-p", record.prompt])
        if not shutil.which(args[0]):
            # Fallback to cloud heavy model if configured
            if self._cfg.get_secret("GEMINI_API_KEY"):
                record.logs.append(f"CLI '{args[0]}' не найден, переключаюсь на Gemini Pro API.")
                await self._state.update_task(record)
                return await self._run_cloud_heavy(record, "gemini")
            raise RuntimeError(f"CLI-агент '{args[0]}' не найден в PATH.")

        record.logs.append(f"Запуск `{args[0]}` в {cwd}...")
        await self._state.update_task(record)

        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        chunks: list[str] = []
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            decoded = line.decode("utf-8", errors="replace").rstrip()
            if decoded:
                chunks.append(decoded)
                record.logs.append(decoded[:240])
                if len(record.logs) % 4 == 0:
                    await self._state.update_task(record)

        code = await proc.wait()
        combined = "\n".join(chunks).strip()
        if code != 0:
            raise RuntimeError(combined[-400:] or f"{args[0]} завершился с кодом {code}")
        return combined or "Готово."

    async def _run_cloud_heavy(self, record: BackgroundTaskRecord, provider: str) -> str:
        model = str(self._cfg.config.get("router", {}).get("tier2_model", "gemini-3.8-flash"))
        system_msg = (
            "Ты — старший инженер-архитектор в режиме эксперта J.A.R.V.I.S. "
            "Дай чёткий, практичный и структурированный результат."
        )

        if provider == "gemini":
            key = self._cfg.get_secret("GEMINI_API_KEY")
            if not key:
                raise RuntimeError("Не задан GEMINI_API_KEY для Уровня 2.")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(
                    url,
                    params={"key": key},
                    json={
                        "systemInstruction": {"parts": [{"text": system_msg}]},
                        "contents": [{"role": "user", "parts": [{"text": record.prompt}]}],
                    },
                )
                if resp.status_code >= 400:
                    raise RuntimeError(f"Gemini Tier 2 HTTP {resp.status_code}: {resp.text[:200]}")
                parts = resp.json()["candidates"][0]["content"]["parts"]
                return " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

        if provider == "anthropic":
            key = self._cfg.get_secret("ANTHROPIC_API_KEY")
            if not key:
                raise RuntimeError("Не задан ANTHROPIC_API_KEY.")
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": model if "claude" in model else "claude-sonnet-4-20250514",
                        "max_tokens": 2048,
                        "system": system_msg,
                        "messages": [{"role": "user", "content": record.prompt}],
                    },
                )
                resp.raise_for_status()
                blocks = resp.json().get("content", [])
                return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")

        # OpenAI / DeepSeek / OpenRouter fallback
        endpoints = {
            "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
            "deepseek": ("https://api.deepseek.com/v1/chat/completions", "DEEPSEEK_API_KEY"),
            "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
        }
        url, key_name = endpoints.get(provider, endpoints["openai"])
        key = self._cfg.get_secret(key_name)
        if not key:
            raise RuntimeError(f"Не задан {key_name} для провайдера {provider}.")
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": record.prompt},
                    ],
                },
            )
            resp.raise_for_status()
            return str(resp.json()["choices"][0]["message"]["content"])
