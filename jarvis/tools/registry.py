"""Unified Tool Registry with SafetyGuard enforcement and LLM Function Calling schemas."""

from __future__ import annotations

import base64
import json
import re
import shlex
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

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
                "description": "Управление окнами и рабочими столами (воркспейсами) в Hyprland: переключить стол (workspace), перенести текущее окно на стол (movetoworkspace), закрыть окно (killactive), полный экран (fullscreen), плавающее окно (togglefloating), сфокусировать окно (focuswindow, например 'class:chromium').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "dispatcher": {
                            "type": "string",
                            "enum": [
                                "workspace",
                                "movetoworkspace",
                                "movetoworkspacesilent",
                                "killactive",
                                "fullscreen",
                                "togglefloating",
                                "focuswindow",
                                "movefocus",
                            ],
                        },
                        "arg": {"type": "string", "description": "Номер стола '1'..'10', направление 'l'/'r'/'u'/'d', или 'class:chromium'"},
                    },
                    "required": ["dispatcher"],
                },
            },
            {
                "name": "list_open_windows",
                "description": "Посмотреть список открытых окон и на каких рабочих столах они находятся.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "launch_app",
                "description": "Запустить любое установленное приложение на ПК (браузер, Chromium, Firefox, Telegram, терминал, VS Code, Obsidian, Discord, Steam, Spotify, файлы и др.). Можно указать отдельный рабочий стол ('empty' для чистого свободного стола или номер '1'..'10').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string"},
                        "workspace": {"type": "string", "description": "Опционально: 'empty' (отдельный пустой рабочий стол) или номер стола '1'..'10'"},
                    },
                    "required": ["app_name"],
                },
            },
            {
                "name": "open_url",
                "description": "Открыть сайт, ссылку или выполнить поиск в браузере (YouTube, Google, GitHub, VK, ChatGPT и любые сайты). Можно указать workspace='empty' чтобы открыть на отдельном чистом экране.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL или название сайта (например 'youtube', 'https://github.com')"},
                        "search_query": {"type": "string", "description": "Опциональный поисковый запрос (в YouTube или Google)"},
                        "workspace": {"type": "string", "description": "Опционально: 'empty' (отдельный свободный рабочий стол) или номер стола '1'..'10'"},
                    },
                },
            },
            {
                "name": "click_on_screen",
                "description": "Посмотреть на экран и нажать мышкой на указанный элемент интерфейса (кнопка, ссылка, видео, вкладка, поле ввода, иконка и т.д.).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Описание элемента, куда нужно кликнуть (например 'кнопка Войти', 'первое видео', 'строка поиска')"},
                        "click_type": {"type": "string", "enum": ["click", "double_click", "right_click"], "description": "Тип клика (по умолчанию 'click')"},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "mouse_action",
                "description": "Управление мышкой: перемещение, клик, двойной клик, правый клик или прокрутка колёсиком вверх/вниз.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["move", "click", "double_click", "right_click", "middle_click", "scroll_up", "scroll_down"]},
                        "x": {"type": "integer", "description": "Опциональная координата X на экране"},
                        "y": {"type": "integer", "description": "Опциональная координата Y на экране"},
                        "amount": {"type": "integer", "description": "Количество шагов прокрутки (для scroll_up/scroll_down, по умолчанию 4)"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "describe_screen",
                "description": "Сделать снимок экрана и посмотреть, что сейчас открыто на мониторе.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "Что именно проверить или найти на экране"},
                    },
                },
            },
            {
                "name": "type_text",
                "description": "Напечатать/вставить произвольный текст (русский или английский) в текущее активное окно (чат, браузер, редактор, терминал).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Текст, который нужно напечатать"},
                        "press_enter": {"type": "boolean", "description": "Нажать ли Enter после ввода текста"},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "press_keys",
                "description": "Нажать клавишу или сочетание клавиш (например 'enter', 'escape', 'ctrl+t', 'ctrl+w', 'ctrl+l', 'ctrl+c', 'ctrl+s').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "keys": {"type": "string", "description": "Клавиша или комбинация (например 'ctrl+t', 'enter')"},
                    },
                    "required": ["keys"],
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
        try:
            result = await executor()
            return ToolOutcome(ok=True, message=result)
        except Exception as exc:
            await self._state.add_log("ERROR", "tools", f"{action_name} failed: {exc}")
            return ToolOutcome(ok=False, message=str(exc))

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

        if name == "list_open_windows":
            v = self._safety.evaluate_category("window_management", "list_open_windows")
            return await self._guard_and_run(
                name,
                "Список открытых окон",
                v.decision,
                v.category,
                v.reason,
                "clients",
                system_tools.list_open_windows,
            )

        if name == "launch_app":
            app_name = str(args.get("app_name", "")).strip()
            workspace = str(args.get("workspace", "")).strip()
            v, matched_app = self._safety.evaluate_app(app_name)
            if matched_app:
                cmd = str(matched_app["command"])
                display = str(matched_app["name"])
                if (
                    matched_app.get("id") == "browser"
                    and str(self._cfg.config.get("router", {}).get("tier1_provider", "")).lower() == "opencode_cli"
                ):
                    browser_script = self._cfg.root / "scripts" / "jarvis-browser"
                    if browser_script.exists():
                        cmd = f"bash {shlex.quote(str(browser_script))}"
                        display = "Chromium с отдельным профилем J.A.R.V.I.S."
            else:
                resolved = system_tools.resolve_app_command(app_name)
                if resolved:
                    cmd = resolved
                    display = app_name
                    # Known installed desktop app inherits general app_launch category policy
                    v = self._safety.evaluate_category("app_launch", cmd)
                else:
                    cmd = app_name
                    display = app_name
            return await self._guard_and_run(
                name,
                f"Запустить приложение «{display}» ({cmd})",
                v.decision,
                v.category,
                v.reason,
                f"{cmd} [ws={workspace}]" if workspace else cmd,
                lambda: system_tools.launch_detached(cmd, workspace=workspace, display_name=display),
            )

        if name == "open_url":
            url = str(args.get("url", "")).strip()
            search_query = str(args.get("search_query", "")).strip()
            workspace = str(args.get("workspace", "")).strip()
            v = self._safety.evaluate_category("app_launch", url or search_query)
            return await self._guard_and_run(
                name,
                f"Открыть в браузере: {url or search_query}",
                v.decision,
                v.category,
                v.reason,
                f"{url} {search_query}".strip(),
                lambda: system_tools.open_url(url=url, search_query=search_query, workspace=workspace),
            )

        if name == "mouse_action":
            act = str(args.get("action", "click")).strip()
            x = args.get("x")
            y = args.get("y")
            amount = int(args.get("amount") or 4)
            v = self._safety.evaluate_category("mouse_control", f"{act} ({x},{y})")
            return await self._guard_and_run(
                name,
                f"Мышь: {act}",
                v.decision,
                v.category,
                v.reason,
                f"{act} x={x} y={y}",
                lambda: system_tools.mouse_action(act, x=x, y=y, amount=amount),
            )

        if name == "click_on_screen":
            target = str(args.get("target", "")).strip()
            click_type = str(args.get("click_type", "click")).strip()
            v = self._safety.evaluate_category("mouse_control", f"click_on_screen: {target}")
            return await self._guard_and_run(
                name,
                f"Нажать на экране: {target}",
                v.decision,
                v.category,
                v.reason,
                target,
                lambda: self._vision_click_on_screen(target, click_type=click_type),
            )

        if name == "describe_screen":
            question = str(args.get("question", "Кратко опиши, что сейчас открыто на экране.")).strip()
            v = self._safety.evaluate_category("screen_vision", question)
            return await self._guard_and_run(
                name,
                "Анализ экрана",
                v.decision,
                v.category,
                v.reason,
                question,
                lambda: self._vision_describe_screen(question),
            )

        if name == "type_text":
            text = str(args.get("text", ""))
            press_enter = bool(args.get("press_enter", False))
            v = self._safety.evaluate_category("input_control", text[:80])
            return await self._guard_and_run(
                name,
                f"Ввести текст: {text[:60]}",
                v.decision,
                v.category,
                v.reason,
                text[:120],
                lambda: system_tools.type_text(text, press_enter=press_enter),
            )

        if name == "press_keys":
            keys = str(args.get("keys", "")).strip()
            v = self._safety.evaluate_category("input_control", keys)
            return await self._guard_and_run(
                name,
                f"Нажать клавиши: {keys}",
                v.decision,
                v.category,
                v.reason,
                keys,
                lambda: system_tools.press_keys(keys),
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

    async def _gemini_vision_query(self, prompt: str, jpeg_bytes: bytes) -> str:
        api_key = self._cfg.get_secret("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Для зрительного анализа экрана нужен GEMINI_API_KEY.")
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 256},
        }
        last_err = ""
        async with httpx.AsyncClient(timeout=15.0) as client:
            for model in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                try:
                    resp = await client.post(url, params={"key": api_key}, json=payload)
                except httpx.HTTPError as exc:
                    last_err = f"{model} {type(exc).__name__}"
                    continue
                if resp.status_code in (404, 429, 500, 502, 503, 504):
                    last_err = f"{model} HTTP {resp.status_code}"
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Vision API HTTP {resp.status_code}: {resp.text[:160]}")
                candidates = resp.json().get("candidates") or []
                if not candidates:
                    raise RuntimeError("Vision API вернул пустой ответ.")
                parts = (candidates[0].get("content") or {}).get("parts") or []
                return " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        raise RuntimeError(f"Vision API временно недоступен ({last_err}).")

    async def _vision_click_on_screen(self, target: str, click_type: str = "click") -> str:
        jpeg_bytes, ox, oy, lw, lh = await system_tools.capture_screen_jpeg()
        prompt = (
            f"Find the exact center of the UI element on this screenshot matching: {target!r}. "
            'Return ONLY valid JSON with normalized 0-1000 coordinates: {"found": true, "x": 500, "y": 500}. '
            'If the element is not visible on the screenshot, return {"found": false, "x": 0, "y": 0}.'
        )
        raw = await self._gemini_vision_query(prompt, jpeg_bytes)
        match = re.search(r"\{.*?\}", raw, flags=re.DOTALL)
        if not match:
            raise RuntimeError(f"Не удалось определить координаты элемента «{target}».")
        data = json.loads(match.group(0))
        if not data.get("found"):
            raise RuntimeError(f"Элемент «{target}» не найден на текущем экране.")
        nx = max(0.0, min(1000.0, float(data.get("x", 0))))
        ny = max(0.0, min(1000.0, float(data.get("y", 0))))
        px = ox + int(round((nx / 1000.0) * lw))
        py = oy + int(round((ny / 1000.0) * lh))
        await system_tools.mouse_action(click_type, x=px, y=py)
        return f"Кликнул по «{target}» в ({px}, {py})."

    async def _vision_describe_screen(self, question: str) -> str:
        jpeg_bytes, _, _, _, _ = await system_tools.capture_screen_jpeg()
        prompt = (
            f"Кратко по-русски (1-2 предложения) ответь по этому скриншоту на вопрос пользователя: {question}"
        )
        return await self._gemini_vision_query(prompt, jpeg_bytes)
