"""Unified Tool Registry with SafetyGuard enforcement and LLM Function Calling schemas."""

from __future__ import annotations

import asyncio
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
from jarvis.tools import dev_tools, messenger_tools, system_tools, telemetry_tools

_SENSITIVE_UI_CLICK_RE = re.compile(
    r"(?:удал\w*\s+(?:аккаунт|профил|канал|сервер|файл|диск|репозитор|проект|баз)"
    r"|оплат\w*|купи\w*|оформит\w*\s+заказ|перевест\w*\s+ден|отправ\w*\s+перевод|подтверд\w*\s+оплат"
    r"|форматир\w*|сброс\w*\s+(?:настро|парол|до\s+завод)"
    r"|delete\s+account|delete\s+repo|purchase|checkout|pay\s+now|transfer\s+money|format\s+disk)",
    re.IGNORECASE | re.UNICODE,
)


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
        schedule_timer_callback: Callable[[int, str], Awaitable[str]] | None = None,
        messenger_inbox: messenger_tools.MessengerInbox | None = None,
        shutdown_daemon_callback: Callable[[], Awaitable[str]] | None = None,
        abort_task_callback: Callable[[], Awaitable[str]] | None = None,
    ) -> None:
        self._cfg = config_manager
        self._safety = safety
        self._state = state
        self._delegate_heavy = delegate_heavy_callback
        self._schedule_timer = schedule_timer_callback
        self._messenger_inbox = messenger_inbox or messenger_tools.MessengerInbox()
        self._shutdown_daemon = shutdown_daemon_callback
        self._abort_task = abort_task_callback

    def set_delegate_heavy(self, callback: Callable[[str, str], Awaitable[str]]) -> None:
        self._delegate_heavy = callback

    def set_schedule_timer(self, callback: Callable[[int, str], Awaitable[str]]) -> None:
        self._schedule_timer = callback

    def set_messenger_inbox(self, inbox: messenger_tools.MessengerInbox) -> None:
        self._messenger_inbox = inbox

    def set_daemon_controls(
        self,
        *,
        on_abort: Callable[[], Awaitable[str]] | None = None,
        on_shutdown: Callable[[], Awaitable[str]] | None = None,
    ) -> None:
        self._abort_task = on_abort
        self._shutdown_daemon = on_shutdown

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
                "name": "get_desktop_context",
                "description": "Узнать текущую позицию курсора (x, y), размер экрана, активное окно (класс, заголовок, стол) и список открытых окон.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "focus_window",
                "description": "Переключиться на уже открытое окно по названию приложения или заголовку (например 'телеграм', 'браузер', 'код', 'терминал').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Имя приложения или часть заголовка окна"},
                    },
                    "required": ["query"],
                },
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
                "name": "open_in_editor",
                "description": "Открыть текстовый редактор (VS Code, Neovim, LibreOffice Writer, Obsidian), опционально сразу с нужным файлом или папкой.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Опциональный путь к файлу или папке"},
                        "editor": {"type": "string", "description": "Опционально: 'code', 'nvim', 'libreoffice', 'obsidian'"},
                        "workspace": {"type": "string", "description": "Опционально: 'empty' или номер стола '1'..'10'"},
                    },
                },
            },
            {
                "name": "open_url",
                "description": "Открыть сайт, ссылку или выполнить поиск в браузере (YouTube, Google, GitHub, VK, ChatGPT и любые сайты). Можно указать workspace='empty' чтобы открыть на отдельном чистом экране.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL или название сайта (например 'youtube', 'https://github.com')"},
                        "search_query": {"type": "string", "description": "Опциональный поисковый запрос (в YouTube, Google, Яндекс, Wikipedia, GitHub)"},
                        "workspace": {"type": "string", "description": "Опционально: 'empty' (отдельный свободный рабочий стол) или номер стола '1'..'10'"},
                    },
                },
            },
            {
                "name": "click_on_screen",
                "description": "Посмотреть на экран и навести/нажать мышкой на указанный элемент интерфейса (кнопка, ссылка, видео, вкладка, поле ввода, иконка и т.д.).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Описание элемента на экране (например 'кнопка Войти', 'первое видео', 'строка поиска')"},
                        "click_type": {"type": "string", "enum": ["click", "double_click", "right_click", "hover"], "description": "Тип действия (по умолчанию 'click')"},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "click_and_type",
                "description": "Найти на экране нужное поле ввода (поиск, чат, адресная строка, форма), кликнуть по нему, при необходимости очистить и сразу вписать туда нужный текст (и нажать Enter).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Описание поля ввода (например 'строка поиска', 'поле сообщения', 'адресная строка')"},
                        "text": {"type": "string", "description": "Текст, который нужно вписать"},
                        "press_enter": {"type": "boolean", "description": "Нажать ли Enter после ввода текста"},
                        "clear_first": {"type": "boolean", "description": "Очистить ли старое содержимое поля перед вводом"},
                    },
                    "required": ["target", "text"],
                },
            },
            {
                "name": "mouse_action",
                "description": "Управление мышкой и курсором: перемещение (move/hover/move_relative), клики (click/double_click/triple_click/right_click/middle_click), перетаскивание (drag), прокрутка (scroll_up/scroll_down/scroll_left/scroll_right).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "move",
                                "hover",
                                "move_relative",
                                "click",
                                "double_click",
                                "triple_click",
                                "right_click",
                                "middle_click",
                                "scroll_up",
                                "scroll_down",
                                "scroll_left",
                                "scroll_right",
                                "drag",
                            ],
                        },
                        "x": {"type": "integer", "description": "Координата X (или сдвиг dX для move_relative)"},
                        "y": {"type": "integer", "description": "Координата Y (или сдвиг dY для move_relative)"},
                        "end_x": {"type": "integer", "description": "Конечная координата X (для drag)"},
                        "end_y": {"type": "integer", "description": "Конечная координата Y (для drag)"},
                        "amount": {"type": "integer", "description": "Количество шагов прокрутки (1-20, по умолчанию 4)"},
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
                "description": "Напечатать/вставить произвольный текст (русский или английский) прямо туда, где сейчас стоит курсор ввода (чат, браузер, редактор, терминал).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Текст, который нужно напечатать"},
                        "press_enter": {"type": "boolean", "description": "Нажать ли Enter после ввода текста"},
                        "clear_first": {"type": "boolean", "description": "Очистить ли поле перед вводом (Ctrl+A + BackSpace)"},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "press_keys",
                "description": "Нажать клавишу, сочетание клавиш или серию через запятую (например 'enter', 'escape', 'ctrl+t', 'ctrl+l, backspace', 'alt+tab', 'f5').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "keys": {"type": "string", "description": "Клавиша, комбинация или последовательность через запятую"},
                        "repeat": {"type": "integer", "description": "Сколько раз повторить нажатие (1-20, по умолчанию 1)"},
                    },
                    "required": ["keys"],
                },
            },
            {
                "name": "wait_seconds",
                "description": "Короткая пауза (0.2–8 сек) между шагами автоматизации, чтобы страница или приложение успело загрузиться перед кликом/вводом.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "seconds": {"type": "number", "description": "Длительность паузы в секундах (по умолчанию 1.5)"},
                    },
                },
            },
            {
                "name": "get_clipboard",
                "description": "Прочитать текущий текст из буфера обмена ноутбука.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "set_clipboard",
                "description": "Скопировать указанный текст в буфер обмена ноутбука.",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
            {
                "name": "get_location",
                "description": "Узнать текущее местоположение ноутбука/пользователя: город, район, регион, страну, часовой пояс и координаты.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "force_refresh": {"type": "boolean", "description": "Обновить геолокацию по сети заново"},
                    },
                },
            },
            {
                "name": "set_location",
                "description": "Сохранить постоянный город, район и регион пользователя в настройках J.A.R.V.I.S.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "city": {"type": "string", "description": "Город"},
                        "region": {"type": "string", "description": "Область / регион"},
                        "district": {"type": "string", "description": "Район"},
                    },
                    "required": ["city"],
                },
            },
            {
                "name": "control_network",
                "description": "Управление Wi-Fi и сетью ноутбука (статус, список сетей, включение/выключение Wi-Fi, подключение).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "list", "wifi_on", "wifi_off", "connect", "disconnect"]},
                        "target": {"type": "string", "description": "Название сети SSID (для connect)"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "control_bluetooth",
                "description": "Управление Bluetooth ноутбука (статус, список устройств, вкл/выкл, подключить/отключить наушники или устройство).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["status", "devices", "on", "off", "connect", "disconnect"]},
                        "target": {"type": "string", "description": "Имя или MAC-адрес устройства"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "toggle_nightlight",
                "description": "Включить или выключить ночной свет (фильтр синего цвета экрана) в Omarchy.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "take_screenshot",
                "description": "Сделать скриншот экрана и сохранить его в ~/Pictures/Screenshots.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "description": "Опциональное имя файла"},
                    },
                },
            },
            {
                "name": "set_timer",
                "description": "Поставить голосовой таймер или напоминание: когда время выйдет, Джарвис подаст сигнал, покажет уведомление и объявит голосом.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "seconds": {"type": "integer", "description": "Длительность в секундах (например 300 для 5 минут)"},
                        "label": {"type": "string", "description": "Текст напоминания (например 'выключить чайник')"},
                    },
                    "required": ["seconds"],
                },
            },
            {
                "name": "system_power",
                "description": "Блокировка экрана, сон, перезагрузка или выключение ноутбука (сон/перезагрузка/выключение требуют подтверждения).",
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
                "description": "Выполнить команду в bash-терминале (безопасные команды чтения выполняются сразу, опасные/изменяющие требуют подтверждения).",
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
                "name": "list_projects",
                "description": "Показать список проектов пользователя в разрешённых рабочих папках.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "find_files",
                "description": "Найти файлы по имени или маске внутри папки.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "root_dir": {"type": "string", "description": "Папка для поиска (например '~/Work' или '~/Downloads')"},
                        "pattern": {"type": "string", "description": "Шаблон имени файла (например '*.py' или 'отчет')"},
                    },
                    "required": ["root_dir"],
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
                "description": "Создать или полностью перезаписать файл внутри рабочей директории.",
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
                "name": "edit_file",
                "description": "Точечно отредактировать файл (заменить фрагмент, дописать в конец или в начало) без полной перезаписи.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "new_text": {"type": "string"},
                        "old_text": {"type": "string", "description": "Заменяемый фрагмент (для mode='replace')"},
                        "mode": {"type": "string", "enum": ["replace", "append", "prepend"]},
                    },
                    "required": ["path", "new_text"],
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
                "description": "Поиск актуальной информации и фактов в интернете (используй для свежих новостей, курсов, событий и вопросов, где нужна проверка).",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": "get_weather",
                "description": "Узнать текущую погоду (по указанному городу или автоматически по местоположению пользователя).",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                },
            },
            {
                "name": "list_incoming_messages",
                "description": "Посмотреть историю последних входящих сообщений из мессенджеров (Telegram, Discord, WhatsApp, VK и др.): кто, где и что написал.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "messenger": {"type": "string", "description": "Опционально: фильтр по мессенджеру ('telegram', 'discord', 'whatsapp', 'vk')"},
                        "sender": {"type": "string", "description": "Опционально: фильтр по имени отправителя"},
                        "limit": {"type": "integer", "description": "Количество сообщений (по умолчанию 6)"},
                    },
                },
            },
            {
                "name": "open_last_message",
                "description": "Открыть мессенджер и чат с тем контактом, который последним прислал сообщение (например когда пользователь говорит «открой его» или «открой это сообщение»).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "messenger": {"type": "string", "description": "Опционально: конкретный мессенджер"},
                        "sender": {"type": "string", "description": "Опционально: имя отправителя"},
                    },
                },
            },
            {
                "name": "open_messenger_chat",
                "description": "Найти контакт в мессенджере (Telegram, Discord, WhatsApp, VK, Slack, Signal) и открыть переписку с ним.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "contact": {"type": "string", "description": "Имя, ник или название контакта/чата"},
                        "messenger": {"type": "string", "description": "Мессенджер: 'telegram', 'discord', 'whatsapp', 'vk', 'slack', 'signal' (по умолчанию telegram)"},
                    },
                    "required": ["contact"],
                },
            },
            {
                "name": "send_messenger_message",
                "description": "Найти контакт в мессенджере, открыть чат и написать/отправить сообщение от имени пользователя (проходит обязательное подтверждение).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "contact": {"type": "string", "description": "Имя или ник получателя (можно оставить пустым если reply_to_last=true)"},
                        "message": {"type": "string", "description": "Текст сообщения"},
                        "messenger": {"type": "string", "description": "Мессенджер ('telegram', 'discord', 'whatsapp', 'vk', 'slack')"},
                        "reply_to_last": {"type": "boolean", "description": "Если true — ответить тому, кто последним написал входящее сообщение"},
                    },
                    "required": ["message"],
                },
            },
            {
                "name": "toggle_message_announcements",
                "description": "Включить или выключить автоматическую голосовую озвучку новых входящих сообщений из мессенджеров.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "enabled": {"type": "boolean", "description": "true — озвучивать входящие сообщения, false — не озвучивать"},
                    },
                    "required": ["enabled"],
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

        if name == "get_desktop_context":
            v = self._safety.evaluate_category("window_management", "get_desktop_context")
            return await self._guard_and_run(
                name,
                "Контекст рабочего стола и курсора",
                v.decision,
                v.category,
                v.reason,
                "desktop_context",
                system_tools.get_desktop_context,
            )

        if name == "focus_window":
            query = str(args.get("query", "")).strip()
            v = self._safety.evaluate_category("window_management", f"focus_window: {query}")
            return await self._guard_and_run(
                name,
                f"Переключиться на окно «{query}»",
                v.decision,
                v.category,
                v.reason,
                query,
                lambda: system_tools.focus_window_by_query(query),
            )

        if name == "open_in_editor":
            path = str(args.get("path", "")).strip()
            editor = str(args.get("editor", "")).strip()
            workspace = str(args.get("workspace", "")).strip()
            v = self._safety.evaluate_category("app_launch", f"open_in_editor {editor} {path}")
            return await self._guard_and_run(
                name,
                f"Открыть редактор {editor or 'по умолчанию'}",
                v.decision,
                v.category,
                v.reason,
                f"{editor} {path}".strip(),
                lambda: system_tools.open_in_editor(path=path, editor=editor, workspace=workspace),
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
            end_x = args.get("end_x")
            end_y = args.get("end_y")
            amount = int(args.get("amount") or 4)
            v = self._safety.evaluate_category("mouse_control", f"{act} ({x},{y})")
            return await self._guard_and_run(
                name,
                f"Мышь: {act}",
                v.decision,
                v.category,
                v.reason,
                f"{act} x={x} y={y} end=({end_x},{end_y})",
                lambda: system_tools.mouse_action(
                    act, x=x, y=y, amount=amount, end_x=end_x, end_y=end_y
                ),
            )

        if name == "click_on_screen":
            target = str(args.get("target", "")).strip()
            click_type = str(args.get("click_type", "click")).strip()
            if _SENSITIVE_UI_CLICK_RE.search(target):
                v = self._safety.evaluate_category("sensitive_ui_action", f"click_on_screen: {target}")
            else:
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

        if name == "click_and_type":
            target = str(args.get("target", "")).strip()
            text = str(args.get("text", ""))
            press_enter = bool(args.get("press_enter", False))
            clear_first = bool(args.get("clear_first", False))
            if _SENSITIVE_UI_CLICK_RE.search(target):
                v = self._safety.evaluate_category("sensitive_ui_action", f"click_and_type: {target}")
            else:
                v = self._safety.evaluate_category("input_control", f"{target} <- {text[:60]}")
            return await self._guard_and_run(
                name,
                f"Кликнуть «{target}» и ввести «{text[:60]}»",
                v.decision,
                v.category,
                v.reason,
                f"{target}: {text[:100]}",
                lambda: self._vision_click_and_type(
                    target, text, press_enter=press_enter, clear_first=clear_first
                ),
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
            clear_first = bool(args.get("clear_first", False))
            v = self._safety.evaluate_category("input_control", text[:80])
            return await self._guard_and_run(
                name,
                f"Ввести текст: {text[:60]}",
                v.decision,
                v.category,
                v.reason,
                text[:120],
                lambda: system_tools.type_text(text, press_enter=press_enter, clear_first=clear_first),
            )

        if name == "press_keys":
            keys = str(args.get("keys", "")).strip()
            repeat = int(args.get("repeat") or 1)
            v = self._safety.evaluate_category("input_control", keys)
            return await self._guard_and_run(
                name,
                f"Нажать клавиши: {keys}",
                v.decision,
                v.category,
                v.reason,
                f"{keys} x{repeat}",
                lambda: system_tools.press_keys(keys, repeat=repeat),
            )

        if name == "wait_seconds":
            sec = float(args.get("seconds") or 1.5)
            return ToolOutcome(ok=True, message=await system_tools.wait_seconds(sec))

        if name == "get_clipboard":
            v = self._safety.evaluate_category("clipboard_control", "get_clipboard")
            return await self._guard_and_run(
                name,
                "Прочитать буфер обмена",
                v.decision,
                v.category,
                v.reason,
                "wl-paste",
                system_tools.get_clipboard,
            )

        if name == "set_clipboard":
            text = str(args.get("text", ""))
            v = self._safety.evaluate_category("clipboard_control", text[:80])
            return await self._guard_and_run(
                name,
                f"Скопировать в буфер: {text[:60]}",
                v.decision,
                v.category,
                v.reason,
                text[:120],
                lambda: system_tools.copy_to_clipboard(text),
            )

        if name == "get_location":
            force_refresh = bool(args.get("force_refresh", False))
            v = self._safety.evaluate_category("location_access", "get_location")

            async def _get_loc() -> str:
                loc = await dev_tools.resolve_user_location(
                    self._cfg.config.get("location"), force_refresh=force_refresh
                )
                label = dev_tools.format_location_label(loc)
                if not label:
                    return "Местоположение пока не определено. Можно указать город командой «мой город ...»."
                extras: list[str] = []
                if loc.get("timezone"):
                    extras.append(f"часовой пояс {loc['timezone']}")
                if loc.get("lat") and loc.get("lon"):
                    extras.append(f"координаты {loc['lat']}, {loc['lon']}")
                suffix = f" ({', '.join(extras)})" if extras else ""
                return f"Текущее местоположение: {label}{suffix}."

            return await self._guard_and_run(
                name,
                "Определить местоположение",
                v.decision,
                v.category,
                v.reason,
                "location",
                _get_loc,
            )

        if name == "set_location":
            city = str(args.get("city", "")).strip()
            region = str(args.get("region", "")).strip()
            district = str(args.get("district", "")).strip()
            v = self._safety.evaluate_category("location_access", f"set_location {city}")

            async def _set_loc() -> str:
                if not city:
                    raise ValueError("Укажите название города.")
                patch: dict[str, Any] = {"location": {"city": city}}
                if region:
                    patch["location"]["region"] = region
                if district:
                    patch["location"]["district"] = district
                self._cfg.save_config_patch(patch)
                await self._state.emit("settings_update", {"settings": self._cfg.snapshot()})
                label = ", ".join(p for p in (city, district, region) if p)
                return f"Запомнил местоположение: {label}."

            return await self._guard_and_run(
                name,
                f"Сохранить местоположение: {city}",
                v.decision,
                v.category,
                v.reason,
                city,
                _set_loc,
            )

        if name == "control_network":
            act = str(args.get("action", "status")).strip().lower()
            target = str(args.get("target", "")).strip()
            cat = "network_toggle_off" if act in ("wifi_off", "disconnect") else "network_read"
            v = self._safety.evaluate_category(cat, f"network {act} {target}".strip())
            labels = {
                "status": "Проверить статус сети",
                "list": "Список Wi-Fi сетей",
                "wifi_on": "Включить Wi-Fi",
                "wifi_off": "Выключить Wi-Fi",
                "connect": f"Подключиться к Wi-Fi «{target}»",
                "disconnect": "Отключить текущий Wi-Fi",
            }
            return await self._guard_and_run(
                name,
                labels.get(act, f"Сеть: {act}"),
                v.decision,
                v.category,
                v.reason,
                f"{act} {target}".strip(),
                lambda: system_tools.control_network(act, target),
            )

        if name == "control_bluetooth":
            act = str(args.get("action", "status")).strip().lower()
            target = str(args.get("target", "")).strip()
            v = self._safety.evaluate_category("bluetooth_control", f"bluetooth {act} {target}".strip())
            return await self._guard_and_run(
                name,
                f"Bluetooth: {act} {target}".strip(),
                v.decision,
                v.category,
                v.reason,
                f"{act} {target}".strip(),
                lambda: system_tools.control_bluetooth(act, target),
            )

        if name == "toggle_nightlight":
            v = self._safety.evaluate_category("media_control", "toggle_nightlight")
            return await self._guard_and_run(
                name,
                "Переключить ночной свет",
                v.decision,
                v.category,
                v.reason,
                "nightlight",
                system_tools.toggle_nightlight,
            )

        if name == "take_screenshot":
            fname = str(args.get("filename", "")).strip()
            v = self._safety.evaluate_category("screen_vision", f"take_screenshot {fname}")
            return await self._guard_and_run(
                name,
                "Сделать снимок экрана",
                v.decision,
                v.category,
                v.reason,
                fname or "auto",
                lambda: system_tools.take_screenshot(fname),
            )

        if name == "set_timer":
            seconds = max(1, min(86400, int(args.get("seconds") or 60)))
            label = str(args.get("label", "Таймер")).strip() or "Таймер"
            v = self._safety.evaluate_category("media_control", f"timer {seconds}s {label}")

            async def _sched() -> str:
                if self._schedule_timer:
                    return await self._schedule_timer(seconds, label)
                mins = max(1, round(seconds / 60))
                code, out, err = await system_tools._exec(["omarchy", "reminder", str(mins), label], timeout=4.0)
                if code == 0:
                    return out or f"Напоминание «{label}» поставлено на {mins} мин."
                raise RuntimeError(f"Не удалось поставить таймер: {err or code}")

            return await self._guard_and_run(
                name,
                f"Таймер на {seconds} сек: {label}",
                v.decision,
                v.category,
                v.reason,
                f"{seconds}s {label}",
                _sched,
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

        if name == "list_projects":
            v = self._safety.evaluate_category("file_read", "list_projects")
            workspaces = list(self._cfg.permissions.get("allowed_workspaces", []))

            async def _lp() -> str:
                return dev_tools.list_projects_safe(workspaces)

            return await self._guard_and_run(
                name, "Список проектов", v.decision, v.category, v.reason, "workspaces", _lp
            )

        if name == "find_files":
            root_dir = str(args.get("root_dir", "~/Work"))
            pattern = str(args.get("pattern", "*"))
            v = self._safety.evaluate_file_op("read", root_dir)

            async def _ff() -> str:
                return dev_tools.find_files_safe(root_dir, pattern)

            return await self._guard_and_run(
                name,
                f"Поиск файлов «{pattern}» в {root_dir}",
                v.decision,
                v.category,
                v.reason,
                f"{root_dir}/{pattern}",
                _ff,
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

        if name == "edit_file":
            path = str(args.get("path", ""))
            new_text = str(args.get("new_text", ""))
            old_text = str(args.get("old_text", ""))
            mode = str(args.get("mode", "replace"))
            v = self._safety.evaluate_file_op("write", path)

            async def _ef() -> str:
                return dev_tools.edit_file_safe(path, new_text, old_text=old_text, mode=mode)

            return await self._guard_and_run(
                name,
                f"Редактировать файл {path} ({mode})",
                v.decision,
                v.category,
                v.reason,
                path,
                _ef,
            )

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
            city = str(args.get("city", "")).strip()
            v = self._safety.evaluate_category("web_search", f"weather {city}")

            async def _weather() -> str:
                loc = await dev_tools.resolve_user_location(self._cfg.config.get("location"))
                return await dev_tools.get_weather(
                    city=city,
                    fallback_city=loc.get("city", ""),
                    lat=loc.get("lat", "") if not city else "",
                    lon=loc.get("lon", "") if not city else "",
                )

            return await self._guard_and_run(
                name,
                f"Погода ({city or 'авто'})",
                v.decision,
                v.category,
                v.reason,
                city,
                _weather,
            )

        if name == "list_incoming_messages":
            messenger = str(args.get("messenger", "")).strip()
            sender = str(args.get("sender", "")).strip()
            limit = int(args.get("limit") or 6)
            v = self._safety.evaluate_category("messenger_read", f"inbox {messenger} {sender}".strip())

            async def _inbox() -> str:
                return self._messenger_inbox.format_inbox_summary(
                    messenger=messenger, sender=sender, limit=limit
                )

            return await self._guard_and_run(
                name, "Проверить входящие сообщения", v.decision, v.category, v.reason, f"{messenger} {sender}".strip(), _inbox
            )

        if name == "open_last_message":
            messenger = str(args.get("messenger", "")).strip()
            sender = str(args.get("sender", "")).strip()
            msg = self._messenger_inbox.latest(messenger=messenger, sender=sender)
            if msg is None:
                return ToolOutcome(ok=False, message="Пока нет зафиксированных входящих сообщений, чтобы открыть чат.")
            v = self._safety.evaluate_category("messenger_open", f"{msg.messenger}: {msg.sender}")
            return await self._guard_and_run(
                name,
                f"Открыть чат с «{msg.sender}» в {msg.messenger}",
                v.decision,
                v.category,
                v.reason,
                f"{msg.messenger}:{msg.sender}",
                lambda: messenger_tools.open_messenger_chat(
                    msg.messenger_key, msg.sender, vision_locate=self._locate_screen_point
                ),
            )

        if name == "open_messenger_chat":
            contact = str(args.get("contact", "")).strip()
            raw_m = str(args.get("messenger", "")).strip()
            if not raw_m:
                # If contact recently wrote to us, automatically pick their messenger!
                recent = self._messenger_inbox.latest(sender=contact) if contact else None
                raw_m = recent.messenger_key if recent else str(
                    self._cfg.config.get("messengers", {}).get("default_messenger", "telegram")
                )
            mkey = messenger_tools.resolve_messenger_key(raw_m) or "telegram"
            mname = messenger_tools.messenger_display_name(mkey)
            v = self._safety.evaluate_category("messenger_open", f"{mname}: {contact}")
            return await self._guard_and_run(
                name,
                f"Найти и открыть «{contact}» в {mname}",
                v.decision,
                v.category,
                v.reason,
                f"{mname}:{contact}",
                lambda: messenger_tools.open_messenger_chat(
                    mkey, contact, vision_locate=self._locate_screen_point
                ),
            )

        if name == "send_messenger_message":
            message = str(args.get("message", "")).strip()
            contact = str(args.get("contact", "")).strip()
            raw_m = str(args.get("messenger", "")).strip()
            reply_to_last = bool(args.get("reply_to_last", False))

            if reply_to_last or not contact:
                last_msg = self._messenger_inbox.latest(messenger=raw_m, sender=contact)
                if last_msg is None:
                    return ToolOutcome(ok=False, message="Не знаю кому ответить — уточните имя контакта и мессенджер.")
                contact = last_msg.sender
                raw_m = last_msg.messenger_key
            elif not raw_m:
                recent = self._messenger_inbox.latest(sender=contact)
                raw_m = recent.messenger_key if recent else str(
                    self._cfg.config.get("messengers", {}).get("default_messenger", "telegram")
                )

            mkey = messenger_tools.resolve_messenger_key(raw_m) or "telegram"
            mname = messenger_tools.messenger_display_name(mkey)
            v = self._safety.evaluate_category("messenger_send", f"{mname} -> {contact}: {message[:80]}")
            return await self._guard_and_run(
                name,
                f"отправить сообщение для «{contact}» в {mname}: «{message[:80]}»",
                v.decision,
                v.category,
                v.reason,
                f"{mname} -> {contact}: {message[:120]}",
                lambda: messenger_tools.send_messenger_message(
                    mkey, contact, message, vision_locate=self._locate_screen_point
                ),
            )

        if name == "toggle_message_announcements":
            enabled = bool(args.get("enabled", True))
            v = self._safety.evaluate_category("messenger_read", f"announce={enabled}")

            async def _toggle_ann() -> str:
                self._cfg.save_config_patch({"messengers": {"announce_incoming": enabled}})
                await self._state.emit("settings_update", {"settings": self._cfg.snapshot()})
                return (
                    "Включил озвучку входящих сообщений из мессенджеров."
                    if enabled
                    else "Отключил автоматическую озвучку входящих сообщений."
                )

            return await self._guard_and_run(
                name,
                "Озвучка входящих сообщений",
                v.decision,
                v.category,
                v.reason,
                f"announce={enabled}",
                _toggle_ann,
            )

        if name == "abort_current_task":
            if self._abort_task:
                return ToolOutcome(ok=True, message=await self._abort_task())
            return ToolOutcome(ok=True, message="Остановлено.")

        if name == "shutdown_jarvis":
            if self._shutdown_daemon:
                return ToolOutcome(ok=True, message=await self._shutdown_daemon())
            return ToolOutcome(ok=True, message="Завершаю работу.")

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
        base_contents = [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                ],
            }
        ]
        last_err = ""
        models = ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3-flash-preview")
        async with httpx.AsyncClient(timeout=15.0) as client:
            for model in models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                payload: dict[str, Any] = {
                    "contents": base_contents,
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": 512,
                        "thinkingConfig": {"thinkingLevel": "MINIMAL"},
                    },
                }
                try:
                    resp = await client.post(url, params={"key": api_key}, json=payload)
                    if resp.status_code == 400 and "thinking" in resp.text.lower():
                        payload["generationConfig"].pop("thinkingConfig", None)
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
                text_out = " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text_out:
                    return text_out
                last_err = f"{model} empty output"
        raise RuntimeError(f"Vision API временно недоступен ({last_err}).")

    async def _locate_screen_point(self, target: str) -> tuple[int, int]:
        jpeg_bytes, ox, oy, lw, lh = await system_tools.capture_screen_jpeg()
        prompt = (
            f"Locate the exact clickable center of the UI element on this screenshot matching: {target!r}. "
            "Use a 0-1000 normalized coordinate system where (0,0) is top-left and (1000,1000) is bottom-right. "
            'Return ONLY valid JSON with no markdown fences: {"found": true, "x": 500, "y": 500}. '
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
        return px, py

    async def _vision_click_on_screen(self, target: str, click_type: str = "click") -> str:
        px, py = await self._locate_screen_point(target)
        await system_tools.mouse_action(click_type, x=px, y=py)
        verb = "Навёл курсор на" if click_type == "hover" else "Кликнул по"
        return f"{verb} «{target}» в ({px}, {py})."

    async def _vision_click_and_type(
        self,
        target: str,
        text: str,
        *,
        press_enter: bool = False,
        clear_first: bool = False,
    ) -> str:
        px, py = await self._locate_screen_point(target)
        await system_tools.mouse_action("click", x=px, y=py)
        await asyncio.sleep(0.18)
        typed_msg = await system_tools.type_text(text, press_enter=press_enter, clear_first=clear_first)
        return f"Кликнул по «{target}» ({px}, {py}). {typed_msg}"

    async def _vision_describe_screen(self, question: str) -> str:
        jpeg_bytes, _, _, _, _ = await system_tools.capture_screen_jpeg()
        prompt = (
            f"Кратко по-русски (1-3 предложения, без markdown, для озвучки голосом) ответь по этому скриншоту на вопрос пользователя: {question}"
        )
        return await self._gemini_vision_query(prompt, jpeg_bytes)
