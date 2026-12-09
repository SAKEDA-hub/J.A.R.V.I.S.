"""J.A.R.V.I.S. personality prompt builder and auto-expiring dialog memory."""

from __future__ import annotations

import time
from typing import Any


class PersonaEngine:
    """Builds the J.A.R.V.I.S. system prompt and manages rolling dialog context."""

    def __init__(self, max_turns: int = 16) -> None:
        self._history: list[dict[str, str]] = []
        self._last_activity: float = time.time()
        self._max_turns = max_turns

    def build_system_prompt(self, config: dict[str, Any], *, include_tools: bool = True) -> str:
        persona = config.get("persona", {})
        general = config.get("general", {})
        title = persona.get("user_title", "сэр")
        sarcasm = int(persona.get("sarcasm_level", 35))
        brevity = persona.get("brevity", "concise")
        lang = general.get("language", "ru")
        custom = str(persona.get("custom_system_prompt", "")).strip()

        if sarcasm >= 70:
            tone = "Выраженный тонкий британский сарказм, при этом неизменная лояльность и точность."
        elif sarcasm >= 25:
            tone = "Вежливый, собранный, с лёгкой долей британского остроумия и сарказма."
        else:
            tone = "Максимально деловой, спокойный и вежливый, без сарказма."

        if brevity == "ultra_short":
            length_rule = "Отвечай в 1 короткое предложение, максимально сжато — ответ озвучивается голосом."
        elif brevity == "detailed":
            length_rule = "Отвечай содержательно, но структурированно и удобно для восприятия на слух."
        else:
            length_rule = "Отвечай лаконично (1–3 предложения по делу), без длинных лекций, markdown-таблиц и воды — ответ озвучивается голосом."

        lang_rule = {
            "ru": "Основной язык общения — русский (переключайся на английский только если пользователь говорит по-английски).",
            "en": "Primary language is English (switch to Russian if user speaks Russian).",
            "auto": "Отвечай на языке запроса пользователя (русский или английский).",
        }.get(lang, "Основной язык общения — русский.")

        base = (
            f"Ты — J.A.R.V.I.S., нативный голосовой ИИ-ассистент на ноутбуке с Omarchy Linux (Arch + Hyprland). "
            f"Обращайся к пользователю «{title}». "
            f"{tone} {length_rule} {lang_rule} "
        )
        if include_tools:
            base += (
                "У тебя есть инструменты управления ОС, телеметрии, файлов и запуска фоновых задач разработки. "
                "Если пользователь просит создать проект, написать или исправить большой блок кода, провести рефакторинг или задеплоить — "
                "вызывай инструмент delegate_heavy_task, чтобы передать задачу на Уровень 2 в фон. "
                "Никогда не выдумывай выполненные действия: опирайся только на фактические результаты инструментов."
            )
        else:
            base += (
                "Ты можешь читать файлы разрешённого проекта, если это нужно для ответа, но не меняй файлы, "
                "не запускай команды, меняющие систему или проект, и не заявляй о выполненных действиях без фактов."
            )
        if custom:
            return f"{base}\n\nДополнительные инструкции пользователя:\n{custom}"
        return base

    def maybe_expire(self, idle_minutes: float) -> bool:
        if not self._history:
            return False
        if (time.time() - self._last_activity) > max(1.0, idle_minutes) * 60.0:
            self._history.clear()
            return True
        return False

    def append(self, role: str, content: str) -> None:
        self._last_activity = time.time()
        self._history.append({"role": role, "content": content})
        if len(self._history) > self._max_turns * 2:
            self._history = self._history[-self._max_turns * 2 :]

    def messages(self, idle_minutes: float = 12.0) -> list[dict[str, str]]:
        self.maybe_expire(idle_minutes)
        return list(self._history)

    def clear(self) -> None:
        self._history.clear()
        self._last_activity = time.time()
