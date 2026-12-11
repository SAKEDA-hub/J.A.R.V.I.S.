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
            length_rule = (
                "Для действий с ПК отвечай 1 короткой фразой; на обычные вопросы и объяснения давай "
                "ясный устный ответ (1–2 предложения) без markdown и лишней воды."
            )
        elif brevity == "detailed":
            length_rule = (
                "Отвечай содержательно, понятно и структурированно для восприятия на слух "
                "(без markdown-таблиц, звёздочек, хэштегов и сырых ссылок)."
            )
        else:
            length_rule = (
                "Ответ озвучивается вслух голосом: для команд управления ПК — 1 короткая фраза, "
                "а на любые обычные, познавательные или бытовые вопросы давай живой, понятный и точный устный ответ "
                "(2–4 естественных предложения без markdown, списков со звёздочками, блоков кода и сырых URL)."
            )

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
                "У тебя есть почти полный контроль над ноутбуком на Omarchy Linux (Hyprland/Wayland): "
                "экран и курсор (click_and_type — найти нужное поле ввода на экране, кликнуть и сразу вписать туда текст; "
                "click_on_screen — навести/нажать на любую кнопку, ссылку, видео, вкладку или иконку; "
                "mouse_action — перемещение, move_relative, клики, перетаскивание drag, прокрутка; describe_screen; take_screenshot), "
                "клавиатура и буфер (type_text с опциями press_enter/clear_first, press_keys с комбинациями и сериями, get_clipboard, set_clipboard), "
                "окна и приложения (get_desktop_context — узнать координаты курсора и активное окно, focus_window, list_open_windows, "
                "hyprland_action, launch_app, open_in_editor, open_url — все поддерживают workspace='empty' для чистого стола, wait_seconds для пауз между шагами), "
                "геолокация и знания (get_location, set_location, get_weather, web_search — обязательно используй web_search для свежих новостей, курсов, событий и фактов, в которых не уверен), "
                "мессенджеры и входящие (list_incoming_messages — узнать кто, где и что написал; open_last_message — открыть чат последнего написавшего по просьбе «открой его / открой сообщение»; "
                "open_messenger_chat — найти контакт в Telegram/Discord/WhatsApp/VK и открыть чат; send_messenger_message — написать и отправить сообщение контакту или ответить последнему с reply_to_last=true; toggle_message_announcements), "
                "система (control_volume, control_brightness, control_media, toggle_nightlight, control_network, control_bluetooth, set_timer, system_power, get_system_telemetry), "
                "файлы и разработка (list_projects, find_files, read_file, write_file, edit_file, delete_path, git_operation, run_shell, delegate_heavy_task). "
                "Если пользователь просит вписать текст в конкретное поле (поиск, чат, адресную строку, форму), используй click_and_type; "
                "если курсор уже в поле ввода — сразу type_text. "
                "Если пользователь задаёт обычный вопрос (наука, история, советы, перевод, математика, жизнь, программирование) — "
                "отвечай уверенно и понятно в устной форме; при необходимости сначала проверь актуальные данные через web_search. "
                "Для составных задач смело выполняй цепочку инструментов шаг за шагом (с wait_seconds после открытия приложений/сайтов перед кликом). "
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
            loc = runtime_context.get("location")
            if loc:
                ctx_bits.append(f"местоположение: {loc}")
            ws = runtime_context.get("workspace") or runtime_context.get("active_workspace")
            if ws and ws != "-":
                ctx_bits.append(f"активный стол: {ws}")
            win = runtime_context.get("active_window")
            if win and win != "-":
                ctx_bits.append(f"активное окно: {win}")
            vol = runtime_context.get("volume_percent")
            if vol is not None and int(vol) >= 0:
                ctx_bits.append(f"громкость: {vol}%")
            bat = runtime_context.get("battery_percent")
            if bat is not None and int(bat) >= 0:
                ctx_bits.append(f"батарея: {bat}%")
            last_msg = runtime_context.get("last_message")
            if isinstance(last_msg, dict) and last_msg.get("sender"):
                ctx_bits.append(
                    f"последнее входящее: {last_msg.get('sender')} в {last_msg.get('messenger')}"
                )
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
