"""Unified Tool Registry with SafetyGuard enforcement and LLM Function Calling schemas."""

from __future__ import annotations

import shlex
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from jarvis.core.config_manager import ConfigManager
from jarvis.core.state import PendingConfirmation, RuntimeState
from jarvis.safety.guard import Decision, SafetyGuard
from jarvis.tools import dev_tools, system_tools, telemetry_tools


@dataclass
class ToolOutcome:
    ok: bool
    message: str
    requires_confirmation: bool = False
    delegated: bool = False


class ToolRegistry:
    """Executes all OS, telemetry, file, git, and shell actions through SafetyGuard."""

    def __init__(
        self,
        config_manager: ConfigManager,
        safety: SafetyGuard,
        state: RuntimeState,
        delegate_heavy_callback: Callable[[str, str], Awaitable[str]] | None = None,
    ) -> None:
        self._cfg = config_manager
        self._safety = safety
        self._state = state
        self._delegate_heavy = delegate_heavy_callback

    def set_delegate_heavy(self, callback: Callable[[str, str], Awaitable[str]]) -> None:
        self._delegate_heavy = callback

    def is_allowed_app(self, app_name: str) -> bool:
        """Return whether an exact app name or alias is explicitly listed."""
        query = app_name.strip().lower()
        for app in self._safety.perms.get("allowed_apps", []):
            names = {
                str(app.get("id", "")).lower(),
                str(app.get("name", "")).lower(),
                *(str(alias).lower() for alias in app.get("aliases", [])),
            }
            if query in names:
                return True
        return False

    def llm_schemas(self) -> list[dict[str, Any]]:
        """OpenAI/Gemini-compatible function calling definitions for Tier 1."""
        return [
            {
                "name": "get_system_telemetry",
                "description": "Получить текущую телеметрию ноутбука: CPU, RAM, диск, батарея, температура, громкость, воркспейс.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "control_volume",
                "description": "Управление громкостью звука ноутбука.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["up", "down", "set", "mute", "unmute"]},
                        "value": {"type": "integer", "description": "Процент 0-120 или шаг"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "control_brightness",
                "description": "Управление яркостью экрана.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["up", "down", "set"]},
                        "value": {"type": "integer", "description": "Процент 5-100 или шаг"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "control_media",
                "description": "Управление воспроизведением музыки/видео (пауза, следующий/предыдущий трек).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["play_pause", "play", "pause", "next", "previous", "stop"],
                        }
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "hyprland_action",
                "description": "Управление окнами и воркспейсами в Hyprland.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "dispatcher": {
                            "type": "string",
                            "enum": ["workspace", "movetoworkspace", "killactive", "fullscreen", "togglefloating"],
                        },
                        "arg": {"type": "string", "description": "Например номер воркспейса '2' или ''"},
                    },
                    "required": ["dispatcher"],
                },
            },
            {
                "name": "launch_app",
                "description": "Запустить приложение на ноутбуке (браузер, терминал, VS Code, Telegram, Spotify и др.).",
                "parameters": {
                    "type": "object",
                    "properties": {"app_name": {"type": "string"}},
                    "required": ["app_name"],
                },
            },
            {
                "name": "system_power",
                "description": "Блокировка экрана, сон, перезагрузка или выключение ноутбука.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["lock", "sleep", "reboot", "shutdown"]}
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "run_shell",
                "description": "Выполнить команду в bash-терминале (проходит проверку Белого/Красного списка безопасности).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "cwd": {"type": "string", "description": "Опциональная рабочая директория"},
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "read_file",
                "description": "Прочитать файл или список файлов в директории.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_file",
                "description": "Создать или записать файл внутри рабочей директории.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "delete_path",
                "description": "Удалить файл или папку (всегда требует подтверждения пользователя).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "git_operation",
                "description": "Выполнить git-операцию в репозитории (status, diff, log, commit, push).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_dir": {"type": "string"},
                        "operation": {"type": "string", "enum": ["status", "diff", "log", "commit", "push"]},
                        "message": {"type": "string", "description": "Сообщение коммита (для commit)"},
                    },
                    "required": ["repo_dir", "operation"],
                },
            },
            {
                "name": "web_search",
                "description": "Поиск актуальной информации в интернете.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": "get_weather",
                "description": "Узнать текущую погоду (по городу или автоматически по IP).",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                },
            },
            {
                "name": "delegate_heavy_task",
                "description": "Передать сложную задачу разработки, написания проекта, отладки или деплоя в фон на Уровень 2.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Краткое название задачи"},
                        "prompt": {"type": "string", "description": "Полное описание задачи"},
                    },
                    "required": ["title", "prompt"],
                },
            },
        ]

    async def _guard_and_run(
        self,
        action_name: str,
        description: str,
        verdict_decision: Decision,
        category: str,
        reason: str,
        details: str,
        executor: Callable[[], Awaitable[str]],
    ) -> ToolOutcome:
        title = self._cfg.config.get("persona", {}).get("user_title", "сэр")

        if verdict_decision == Decision.DENY:
            self._safety.record_audit(action_name, category, "deny", "blocked", details)
            await self._state.add_log("WARN", "safety", f"DENY {action_name}: {reason}")
            return ToolOutcome(
                ok=False,
                message=f"Отклонено политикой безопасности, {title}: {reason}",
            )

        if verdict_decision == Decision.CONFIRM:
            timeout = float(
                self._cfg.permissions.get("security", {}).get("confirmation_timeout_seconds", 25)
            )
            now = time.time()

            async def _confirmed_runner() -> str:
                self._safety.record_audit(action_name, category, "confirm", "approved", details)
                await self._state.add_log("INFO", "safety", f"APPROVED {action_name}: {details}")
                return await executor()

            pending = PendingConfirmation(
                id=uuid.uuid4().hex[:8],
                action_name=action_name,
                description=description,
                category=category,
                details=details,
                created_at=now,
                expires_at=now + timeout,
                callback=_confirmed_runner,
            )
            self._safety.record_audit(action_name, category, "confirm", "pending", details)
            await self._state.set_pending_confirmation(pending)
            await self._state.add_log("WARN", "safety", f"CONFIRM REQUIRED: {description}")
            return ToolOutcome(
                ok=True,
                requires_confirmation=True,
                message=(
                    f"Вы уверены, {title}, что хотите выполнить: {description}? "
                    'Скажите «подтверждаю» или «отмена».'
                ),
            )

        # Decision.ALLOW
        self._safety.record_audit(action_name, category, "allow", "executed", details)
        result = await executor()
        return ToolOutcome(ok=True, message=result)

    async def execute(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        title = self._cfg.config.get("persona", {}).get("user_title", "сэр")

        if name == "get_system_telemetry":
            v = self._safety.evaluate_category("telemetry")
            async def _run() -> str:
                t = await telemetry_tools.collect_telemetry()
                await self._state.set_telemetry(t)
                return telemetry_tools.format_telemetry_speech(t, title)
            return await self._guard_and_run(name, "Сводка по системе", v.decision, v.category, v.reason, "", _run)

        if name == "control_volume":
            v = self._safety.evaluate_category("media_control", str(args))
            return await self._guard_and_run(
                name,
                f"Громкость ({args.get('action')})",
                v.decision,
                v.category,
                v.reason,
                str(args),
                lambda: system_tools.set_volume(str(args.get("action", "up")), args.get("value")),
            )

        if name == "control_brightness":
            v = self._safety.evaluate_category("media_control", str(args))
            return await self._guard_and_run(
                name,
                f"Яркость ({args.get('action')})",
                v.decision,
                v.category,
                v.reason,
                str(args),
                lambda: system_tools.set_brightness(str(args.get("action", "up")), args.get("value")),
            )

        if name == "control_media":
            v = self._safety.evaluate_category("media_control", str(args))
            return await self._guard_and_run(
                name,
                f"Медиа ({args.get('action')})",
                v.decision,
                v.category,
                v.reason,
                str(args),
                lambda: system_tools.control_media(str(args.get("action", "play_pause"))),
            )

        if name == "hyprland_action":
            disp = str(args.get("dispatcher", ""))
            arg = str(args.get("arg", ""))
            cat = "close_window" if disp == "killactive" else "window_management"
            v = self._safety.evaluate_category(cat, f"{disp} {arg}")
            return await self._guard_and_run(
                name,
                f"Hyprland: {disp} {arg}".strip(),
                v.decision,
                v.category,
                v.reason,
                f"{disp} {arg}",
                lambda: system_tools.hyprland_dispatch(disp, arg),
            )

        if name == "launch_app":
            app_name = str(args.get("app_name", "")).strip()
            v, matched_app = self._safety.evaluate_app(app_name)
            cmd = str(matched_app["command"]) if matched_app else app_name
            if matched_app and matched_app.get("id") == "browser":
                browser_script = self._cfg.root / "scripts" / "jarvis-browser"
                cmd = f"bash {shlex.quote(str(browser_script))}"
            display = str(matched_app["name"]) if matched_app else app_name
            if matched_app and matched_app.get("id") == "browser":
                display = "Chromium с отдельным профилем J.A.R.V.I.S."
            return await self._guard_and_run(
                name,
                f"Запустить приложение «{display}» ({cmd})",
                v.decision,
                v.category,
                v.reason,
                cmd,
                lambda: system_tools.launch_detached(cmd, display_name=display),
            )

        if name == "system_power":
            act = str(args.get("action", "lock"))
            cat = {"lock": "system_lock", "sleep": "system_sleep"}.get(act, "system_power")
            v = self._safety.evaluate_category(cat, act)
            labels = {
                "lock": "заблокировать экран",
                "sleep": "перевести ноутбук в сон",
                "reboot": "перезагрузить компьютер",
                "shutdown": "выключить компьютер",
            }
            return await self._guard_and_run(
                name,
                labels.get(act, act),
                v.decision,
                v.category,
                v.reason,
                act,
                lambda: system_tools.system_power_action(act),
            )

        if name == "run_shell":
            cmd = str(args.get("command", "")).strip()
            cwd = args.get("cwd")
            min_policy = str(args.get("min_policy", "allow")).lower()
            v = self._safety.evaluate_shell(cmd)
            decision = v.decision
            reason = v.reason
            if min_policy == "deny":
                decision = Decision.DENY
                reason = "Команда отключена политикой макроса."
            elif min_policy == "confirm" and decision == Decision.ALLOW:
                decision = Decision.CONFIRM
                reason = "Пользовательский макрос требует подтверждения."

            async def _run_sh() -> str:
                res = await dev_tools.run_shell_command(cmd, cwd=cwd)
                if res["returncode"] == 0:
                    return res["stdout"] or "Команда выполнена успешно."
                return f"Код выхода {res['returncode']}: {res['stderr'] or res['stdout']}"
            return await self._guard_and_run(
                name,
                f"Выполнить команду `{cmd}`",
                decision,
                v.category,
                reason,
                cmd,
                _run_sh,
            )

        if name == "read_file":
            path = str(args.get("path", ""))
            v = self._safety.evaluate_file_op("read", path)
            async def _rf() -> str:
                return dev_tools.read_file_safe(path)
            return await self._guard_and_run(name, f"Прочитать {path}", v.decision, v.category, v.reason, path, _rf)

        if name == "write_file":
            path = str(args.get("path", ""))
            content = str(args.get("content", ""))
            v = self._safety.evaluate_file_op("write", path)
            async def _wf() -> str:
                return dev_tools.write_file_safe(path, content)
            return await self._guard_and_run(name, f"Записать файл {path}", v.decision, v.category, v.reason, path, _wf)

        if name == "delete_path":
            path = str(args.get("path", ""))
            v = self._safety.evaluate_file_op("delete", path)
            async def _df() -> str:
                return dev_tools.delete_path_safe(path)
            return await self._guard_and_run(name, f"Удалить {path}", v.decision, v.category, v.reason, path, _df)

        if name == "git_operation":
            repo = str(args.get("repo_dir", "~/jarvis-assistant"))
            op = str(args.get("operation", "status"))
            msg = str(args.get("message", "update")).strip()
            cat_map = {
                "status": "git_read",
                "diff": "git_read",
                "log": "git_read",
                "commit": "git_write",
                "push": "git_push",
            }
            v = self._safety.evaluate_category(cat_map.get(op, "git_push"), f"git {op} ({repo})")
            async def _git() -> str:
                if op == "status":
                    return await dev_tools.git_command(repo, ["status", "-sb"])
                if op == "diff":
                    return await dev_tools.git_command(repo, ["diff", "--stat"])
                if op == "log":
                    return await dev_tools.git_command(repo, ["log", "-n", "5", "--oneline"])
                if op == "commit":
                    await dev_tools.git_command(repo, ["add", "-A"])
                    return await dev_tools.git_command(repo, ["commit", "-m", msg])
                if op == "push":
                    return await dev_tools.git_command(repo, ["push"])
                return f"Неизвестная git-операция: {op}"
            return await self._guard_and_run(
                name,
                f"git {op} в {repo}",
                v.decision,
                v.category,
                v.reason,
                f"{repo}: git {op}",
                _git,
            )

        if name == "web_search":
            query = str(args.get("query", ""))
            v = self._safety.evaluate_category("web_search", query)
            return await self._guard_and_run(
                name,
                f"Поиск в сети: {query}",
                v.decision,
                v.category,
                v.reason,
                query,
                lambda: dev_tools.web_search(query),
            )

        if name == "get_weather":
            city = str(args.get("city", ""))
            v = self._safety.evaluate_category("web_search", f"weather {city}")
            return await self._guard_and_run(
                name,
                f"Погода ({city or 'авто'})",
                v.decision,
                v.category,
                v.reason,
                city,
                lambda: dev_tools.get_weather(city),
            )

        if name == "delegate_heavy_task":
            task_title = str(args.get("title", "Фоновая задача"))
            prompt = str(args.get("prompt", ""))
            if not self._delegate_heavy:
                return ToolOutcome(ok=False, message="Модуль фоновых задач Уровня 2 не подключён.")
            msg = await self._delegate_heavy(task_title, prompt)
            return ToolOutcome(ok=True, message=msg, delegated=True)

        return ToolOutcome(ok=False, message=f"Неизвестный инструмент: {name}")
