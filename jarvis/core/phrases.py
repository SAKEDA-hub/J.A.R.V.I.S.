"""Iconic J.A.R.V.I.S. (Iron Man) Russian-dub voice phrases for instant device responses."""

from __future__ import annotations

import random

PHRASES: dict[str, tuple[str, ...]] = {
    "wake": (
        "К вашим услугам, сэр.",
        "Я на связи, сэр.",
        "Слушаю вас, сэр.",
        "Да, сэр.",
    ),
    "greeting": (
        "Добро пожаловать домой, сэр.",
        "Все системы в норме, сэр. К вашим услугам.",
        "Рад вас слышать, сэр.",
    ),
    "action_done": (
        "Будет сделано, сэр.",
        "Уже выполняю, сэр.",
        "Считайте, что сделано, сэр.",
        "Так точно, сэр.",
        "Приступаю, сэр.",
        "Готово, сэр.",
    ),
    "app_launch": (
        "Уже открываю, сэр.",
        "Запускаю, сэр.",
        "Будет сделано, сэр.",
    ),
    "window": (
        "Переключаю, сэр.",
        "Готово, сэр.",
        "Так точно, сэр.",
    ),
    "media": (
        "Настроил, сэр.",
        "Принято, сэр.",
        "Готово, сэр.",
    ),
    "typing": (
        "Печатаю, сэр.",
        "Записываю, сэр.",
        "Уже ввожу, сэр.",
    ),
    "mouse": (
        "Нажимаю, сэр.",
        "Кликаю, сэр.",
        "Так точно, сэр.",
    ),
    "power_lock": (
        "Блокирую доступ, сэр.",
        "Протокол блокировки активирован, сэр.",
    ),
    "power_other": (
        "Перевожу системы в режим ожидания, сэр.",
        "Будет сделано, сэр.",
    ),
    "delegated": (
        "Приступаю к расчётам в фоновом режиме, сэр.",
        "Задача принята, сэр. Сообщу по завершении.",
    ),
}

TOOL_TO_CATEGORY: dict[str, str] = {
    "launch_app": "app_launch",
    "open_in_editor": "app_launch",
    "open_url": "app_launch",
    "hyprland_action": "window",
    "focus_window": "window",
    "type_text": "typing",
    "click_and_type": "typing",
    "press_keys": "action_done",
    "mouse_action": "mouse",
    "click_on_screen": "mouse",
    "control_volume": "media",
    "control_brightness": "media",
    "control_media": "media",
    "toggle_nightlight": "media",
    "take_screenshot": "action_done",
    "set_clipboard": "action_done",
    "set_timer": "action_done",
    "system_power": "power_other",
    "run_shell": "action_done",
    "write_file": "action_done",
    "edit_file": "action_done",
    "delete_path": "action_done",
    "git_operation": "action_done",
}

# Safe, non-informational device tools that execute directly without needing a 2nd LLM summary
# or carrying SafetyGuard confirmation risk on normal use.
# NOTE: run_shell, delete_path, write_file, edit_file, system_power, click_on_screen, and
# click_and_type are intentionally excluded so outputs/errors/confirmations stay accurate.
INSTANT_ACTION_TOOLS: frozenset[str] = frozenset(
    {
        "launch_app",
        "open_in_editor",
        "open_url",
        "hyprland_action",
        "focus_window",
        "type_text",
        "press_keys",
        "mouse_action",
        "control_volume",
        "control_brightness",
        "control_media",
        "toggle_nightlight",
    }
)


def core_precache_phrases(title: str = "сэр") -> list[str]:
    """Return a compact high-frequency phrase set for rate-limited cloud TTS prewarming."""
    picks = [
        PHRASES["wake"][0],
        PHRASES["wake"][1],
        PHRASES["wake"][2],
        PHRASES["action_done"][0],
        PHRASES["action_done"][5],
        PHRASES["app_launch"][0],
        PHRASES["window"][0],
        PHRASES["media"][0],
        PHRASES["typing"][0],
    ]
    return [_apply_title(p, title) for p in picks]


def _apply_title(phrase: str, title: str) -> str:
    clean_title = (title or "сэр").strip() or "сэр"
    if clean_title == "сэр":
        return phrase
    return phrase.replace("сэр", clean_title)


def pick_phrase(category: str, title: str = "сэр") -> str:
    """Pick a short J.A.R.V.I.S. Iron Man phrase for the given action category."""
    pool = PHRASES.get(category) or PHRASES["action_done"]
    return _apply_title(random.choice(pool), title)


def phrase_for_tool(tool_name: str, args: dict | None = None, title: str = "сэр") -> str:
    """Pick an Iron Man phrase appropriate for a completed device tool."""
    if tool_name == "system_power" and args and str(args.get("action", "")).lower() == "lock":
        return pick_phrase("power_lock", title=title)
    cat = TOOL_TO_CATEGORY.get(tool_name, "action_done")
    return pick_phrase(cat, title=title)


def all_precache_phrases(title: str = "сэр") -> list[str]:
    """Return deduplicated list of all canned J.A.R.V.I.S. phrases for TTS pre-caching."""
    seen: set[str] = set()
    result: list[str] = []
    for pool in PHRASES.values():
        for raw in pool:
            text = _apply_title(raw, title)
            if text not in seen:
                seen.add(text)
                result.append(text)
    return result
