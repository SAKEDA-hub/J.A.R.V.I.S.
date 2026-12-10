"""J.A.R.V.I.S. personality prompt builder and auto-expiring dialog memory."""

from __future__ import annotations

import datetime as dt
import time
from typing import Any


class PersonaEngine:
    """Builds the J.A.R.V.I.S. system prompt and manages rolling dialog context."""

    def __init__(self, max_turns: int = 16) -> None:
        self._history: list[dict[str, str]] = []
        self._last_activity: float = time.time()
        self._max_turns = max_turns

    def build_system_prompt(
        self,
        config: dict[str, Any],
        *,
        include_tools: bool = True,
        runtime_context: dict[str, Any] | None = None,
    ) -> str:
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
                "У тебя есть полный контроль над экраном, мышью, клавиатурой и системой на Omarchy Linux (Hyprland/Wayland): "
                "hyprland_action (переключение столов workspace, перенос окон movetoworkspace, фокус/закрытие окон), "
                "list_open_windows, launch_app (любые приложения + опция workspace='empty' чтобы открыть на отдельном чистом экране), "
                "open_url (любые сайты и поиск YouTube/Google + опция workspace='empty' для отдельного экрана), "
                "click_on_screen (увидеть экран и нажать мышкой на любую кнопку, ссылку, видео, иконку или поле), "
                "mouse_action (перемещение мыши, клики, прокрутка вверх/вниз), describe_screen (посмотреть, что на экране), "
                "type_text (печать/вставка любого текста в активное окно с опцией press_enter), "
                "press_keys (горячие клавиши), control_volume/brightness/media, run_shell, файлы, git и delegate_heavy_task. "
                "Когда пользователь просит открыть приложение, сайт или выполнить задачу на экране, используй workspace='empty' "
                "(или указанный стол), чтобы аккуратно выносить работу на отдельный чистый рабочий стол, если это не просит сделать в текущем окне. "
                "Для любых нетипичных или составных просьб сам выстраивай цепочку инструментов и сразу выполняй их. "
                "Никогда не выдумывай выполненные действия и не отказывай, если задачу можно решить инструментами."
            )
        else:
            base += (
                "Ты можешь читать файлы разрешённого проекта, если это нужно для ответа, но не меняй файлы, "
                "не запускай команды, меняющие систему или проект, и не заявляй о выполненных действиях без фактов."
            )
        # Inject compact live situational context so Tier 1 doesn't waste tool calls on basics
        ctx_bits: list[str] = [f"Текущее время: {dt.datetime.now().strftime('%Y-%m-%d %H:%M')}"]
        if runtime_context:
            ws = runtime_context.get("workspace") or runtime_context.get("active_workspace")
            if ws:
                ctx_bits.append(f"активный стол: {ws}")
            vol = runtime_context.get("volume_percent")
            if vol is not None:
                ctx_bits.append(f"громкость: {vol}%")
            bat = runtime_context.get("battery_percent")
            if bat is not None:
                ctx_bits.append(f"батарея: {bat}%")
        base += f"\nТекущий контекст ПК: {', '.join(ctx_bits)}."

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
