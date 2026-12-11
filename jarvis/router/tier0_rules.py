"""Tier 0: Instant deterministic local rules (0 tokens, < 0.1s) + custom user macros."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any, Callable

from jarvis.core.config_manager import ConfigManager
from jarvis.core.phrases import phrase_for_tool, pick_phrase
from jarvis.tools.registry import ToolRegistry

_COMPLEX_INTENT_RE = re.compile(
    r"(?:\s+и\s+(?:открой|запусти|напиши|впиши|вбей|найди|перенеси|перейди|закрой|включи|поставь|нажми|кликни|ответь)"
    r"|\b(?:напиши|напечатай|впиши|заполни|вбей|введи|вставь|ответь|найди\s+(?:в|контакт)|загугли|поищи|сайт|ютуб|youtube|гугл|google|гитхаб|github|вк|vk|твич|twitch|chatgpt"
    r"|нажми|кликни|щелкни|щёлкни|прокрути|пролистай|мышк\w*|мышь|курсор\w*|перетащ\w*|буфер\w*|скопируй|блютуз|bluetooth|вайфай|wi-?fi"
    r"|что\s+на\s+экране|посмотри\s+на\s+экран)\b)",
    re.IGNORECASE | re.UNICODE,
)

_STOP_PHRASES: frozenset[str] = frozenset(
    {
        "стоп",
        "отмена",
        "отмени",
        "отменить",
        "хватит",
        "прерви",
        "прервать",
        "остановись",
        "останови",
        "замолчи",
        "тихо",
        "тишина",
        "заткнись",
        "stop",
        "cancel",
        "abort",
        "quiet",
        "silence",
    }
)

_JARVIS_SHUTDOWN_PHRASES: tuple[str, ...] = (
    "шатдаун",
    "шат даун",
    "выключись",
    "отключись",
    "выключи джарвиса",
    "выключить джарвиса",
    "останови джарвиса",
    "отключи джарвиса",
    "заверши работу джарвиса",
    "заверши работу",
    "shutdown jarvis",
    "shut down jarvis",
    "kill jarvis",
)

_WAKE_PREFIX_RE = re.compile(
    r"^(?:(?:эй|привет|слушай|окей|ok|hey|ну)\s+)?"
    r"(?:джарвис|джадис|джарвіс|чарвис|жарвис|джаркас|жаркас|jarvis)[\s,.:;!?—-]+",
    re.IGNORECASE | re.UNICODE,
)

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:пожалуйста|будь\s+добр|давай|можешь|сможешь|ну|слушай|а\s+ну)[\s,]+)+",
    re.IGNORECASE | re.UNICODE,
)

_POLITE_SUFFIX_RE = re.compile(r"[\s,]+(?:пожалуйста|плиз|please)$", re.IGNORECASE | re.UNICODE)

# Informational questions must never trigger destructive/state-mutating Tier 0 actions
_IS_INFO_QUESTION_RE = re.compile(
    r"^(?:почему|зачем|как\s+(?!дела\b)|каким\s+образом|что\s+такое|кто\s+такой|кто\s+такая|"
    r"какой|какая|какие|какое|сколько|когда|где|кто|что|можно\s+ли|правда\s+ли|в\s+ч[её]м|чем\s+отличается|"
    r"объясни|расскажи|подскажи|переведи|посчитай|реши|"
    r"why\b|how\s+to\b|how\s+do\b|what\b|who\b|where\b|when\b|which\b|explain\b|tell\s+me\b)",
    re.IGNORECASE | re.UNICODE,
)

_WORKSPACE_ACTION_VERB_RE = re.compile(
    r"\b(?:перейди|перейти|переключи\w*|перенеси|перемести\w*|отправ\w*|перетащ\w*|кинь|"
    r"открой|открыть|покажи|верни\w*|давай|switch|move|go)\b",
    re.IGNORECASE | re.UNICODE,
)

_ORDINAL_WS_MAP: dict[str, str] = {
    "перв": "1",
    "втор": "2",
    "трет": "3",
    "четверт": "4",
    "четвёрт": "4",
    "пят": "5",
    "шест": "6",
    "седьм": "7",
    "восьм": "8",
    "девят": "9",
    "десят": "10",
}

_RU_TENS: dict[str, int] = {
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
}

_RU_NUMBERS: dict[str, int] = {
    "ноль": 0,
    "нуль": 0,
    "один": 1,
    "одна": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "сто": 100,
    "максимум": 100,
    "полную": 100,
    "минимум": 10,
    **_RU_TENS,
}

_RU_UNITS: dict[str, int] = {
    "один": 1,
    "одна": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
}

_GREETINGS: frozenset[str] = frozenset(
    {
        "привет",
        "здравствуй",
        "здравствуйте",
        "доброе утро",
        "добрый день",
        "добрый вечер",
        "хай",
        "hello",
        "hi",
        "hey",
    }
)


@dataclass
class Tier0Match:
    handled: bool
    reply: str = ""
    requires_confirmation: bool = False
    already_spoken: bool = False


class Tier0Rules:
    """Matches clear system commands and user-defined custom voice macros locally."""

    def __init__(self, config_manager: ConfigManager, tools: ToolRegistry) -> None:
        self._cfg = config_manager
        self._tools = tools

    def _title(self) -> str:
        return str(self._cfg.config.get("persona", {}).get("user_title", "сэр"))

    @staticmethod
    def _normalize_input(raw_text: str) -> str:
        text = raw_text.strip()
        # Strip one or more repeated wake prefixes ("Джарвис, Джарвис, открой браузер")
        while True:
            next_text = _WAKE_PREFIX_RE.sub("", text).strip()
            if next_text == text:
                break
            text = next_text
        low = re.sub(r"[?!.,;]+$", "", text.lower()).strip()
        low = re.sub(r"\s+", " ", low)
        # Strip polite fillers only if meaningful text remains
        cand = _POLITE_SUFFIX_RE.sub("", _POLITE_PREFIX_RE.sub("", low)).strip()
        return cand or low

    @staticmethod
    def _extract_int(text: str) -> int | None:
        match = re.search(r"\b(\d{1,3})\b", text)
        if match:
            return int(match.group(1))
        words = re.findall(r"[а-яёa-z]+", text.lower())
        for i, w in enumerate(words):
            if w in _RU_TENS:
                val = _RU_TENS[w]
                if i + 1 < len(words) and words[i + 1] in _RU_UNITS:
                    val += _RU_UNITS[words[i + 1]]
                return val
            if w in _RU_NUMBERS:
                return _RU_NUMBERS[w]
        return None

    @staticmethod
    def _extract_workspace(text: str) -> str | None:
        ws_noun = r"(?:воркспейс\w*|(?:рабоч\w*\s+)?стол\w*|окн\w*|экран\w*|workspace)"
        m = re.search(rf"{ws_noun}\s+(\d{{1,2}})\b", text)
        if m:
            return m.group(1)
        m2 = re.search(rf"\b(\d{{1,2}})(?:-?(?:й|м|е|ом|ем))?\s+{ws_noun}", text)
        if m2:
            return m2.group(1)
        for stem, num in _ORDINAL_WS_MAP.items():
            if re.search(rf"\b{stem}\w*\s+{ws_noun}", text):
                return num
            if re.search(rf"{ws_noun}\s+{stem}\w*", text):
                return num
        return None

    @staticmethod
    def _is_info_question(low: str) -> bool:
        return bool(_IS_INFO_QUESTION_RE.search(low))

    def is_fast_local_command(self, raw_text: str) -> bool:
        """Non-mutating check: returns True if local text already clearly matches a Tier 0 rule.

        Used by WakeWordListener to skip slow cloud STT re-transcription on obvious 0-token commands.
        """
        low = self._normalize_input(raw_text)
        if not low or _COMPLEX_INTENT_RE.search(low):
            return False

        if re.fullmatch(r"(?:джарвис|джадис|джарвіс|чарвис|жарвис|jarvis)", low):
            return True

        words_set = set(low.split())
        if low in _STOP_PHRASES or (words_set and words_set.issubset(_STOP_PHRASES)):
            return True

        if any(p in low for p in _JARVIS_SHUTDOWN_PHRASES) and not any(
            hw in low for hw in ("компьютер", "ноутбук", "пк", "систему", "laptop", "computer")
        ):
            return True

        if any(
            p in low
            for p in (
                "кто мне писал",
                "кто написал",
                "что мне написали",
                "открой его",
                "открой её",
                "открой это сообщение",
                "открой сообщение",
                "открой последнего",
                "открой чат с ним",
                "проверь сообщения",
            )
        ):
            return True

        for cmd in self._cfg.commands.get("commands", []):
            if not cmd.get("enabled", True):
                continue
            triggers = [str(t).lower().strip() for t in cmd.get("triggers", [])]
            if any(t and (low == t or t in low) for t in triggers):
                return True

        greeting_text = re.sub(r"[^\w\s]", " ", low, flags=re.UNICODE)
        greeting_text = re.sub(r"\b(?:джарвис|джадис|чарвис|жарвис|джаркас|жаркас|jarvis)\b", " ", greeting_text)
        greeting_text = re.sub(r"\s+", " ", greeting_text).strip()
        if greeting_text in _GREETINGS:
            return True

        if any(p in low for p in ("который час", "сколько времени", "текущее время", "what time")):
            return True
        if any(p in low for p in ("какое сегодня число", "какая дата", "какой день", "what date")):
            return True
        if any(
            p in low
            for p in (
                "статус системы",
                "сводка по системе",
                "телеметрия",
                "заряд батареи",
                "сколько заряда",
                "состояние ноутбука",
                "system status",
            )
        ):
            return True

        if any(p in low for p in ("где я нахожусь", "моё местоположение", "мое местоположение", "в каком я городе", "where am i")):
            return True

        if self._is_info_question(low):
            return False

        if any(p in low for p in ("ночной свет", "ночной режим экрана", "фильтр синего", "night light", "nightlight")):
            return True

        if any(w in low for w in ("громче", "тише", "без звука", "выключи звук", "включи звук", "заглуши", "mute", "unmute")):
            return True
        if any(w in low for w in ("громкость", "яркость")) and self._extract_int(low) is not None and len(low.split()) <= 6:
            return True
        if low in ("пауза", "поставь на паузу", "продолжи музыку", "включи музыку", "следующий трек", "предыдущий трек", "pause", "play pause", "next track", "previous track"):
            return True
        if any(p in low for p in ("закрой окно", "закрыть окно", "на весь экран", "полный экран", "плавающее окно", "заблокируй экран")):
            return True
        ws_num = self._extract_workspace(low)
        if ws_num and (_WORKSPACE_ACTION_VERB_RE.search(low) or len(low.split()) <= 4):
            return True

        app_match = re.match(r"^(?:открой|открыть|запусти|запустить|включи|open|launch)\s+(.+)$", low)
        if app_match and len(low.split()) <= 5:
            from jarvis.tools.system_tools import resolve_app_command

            cleaned_target = re.sub(r"\s+(?:здесь|тут|на этом экране|на этом столе)$", "", app_match.group(1).strip()).strip()
            if (
                cleaned_target
                and not re.match(r"^музык\w*\s+\S+", cleaned_target)
                and len(cleaned_target.split()) <= 2
                and resolve_app_command(cleaned_target) is not None
            ):
                return True

        return False

    async def try_handle(
        self,
        raw_text: str,
        on_action_start: Callable[[str], None] | None = None,
    ) -> Tier0Match:
        low = self._normalize_input(raw_text)
        if not low:
            return Tier0Match(handled=False)

        title = self._title()

        # 0. Standalone wake-word call ("Джарвис") -> instant Iron Man acknowledgement
        if re.fullmatch(r"(?:джарвис|джадис|джарвіс|чарвис|жарвис|jarvis)", low):
            return Tier0Match(True, pick_phrase("wake", title=title))

        # 0b. Instant local Stop / Cancel / Quiet (never waste LLM tokens or joke on "отмена"!)
        words_set = set(low.split())
        if low in _STOP_PHRASES or (words_set and words_set.issubset(_STOP_PHRASES)):
            await self._tools.execute("abort_current_task", {})
            return Tier0Match(True, f"Остановлено, {title}.")

        # 0c. Voice shutdown of J.A.R.V.I.S. daemon itself (separate from laptop shutdown!)
        if any(p in low for p in _JARVIS_SHUTDOWN_PHRASES) and not any(
            hw in low for hw in ("компьютер", "ноутбук", "пк", "систему", "laptop", "computer")
        ):
            outcome = await self._tools.execute("shutdown_jarvis", {})
            return Tier0Match(True, outcome.message or f"Отключаюсь, {title}.")

        # 0d. Instant messenger inbox & "open last sender" shortcuts
        if any(
            p in low
            for p in (
                "кто мне писал",
                "кто написал",
                "что мне написали",
                "последние сообщения",
                "входящие сообщения",
                "проверь сообщения",
                "есть новые сообщения",
            )
        ):
            outcome = await self._tools.execute("list_incoming_messages", {})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        if any(
            p in low
            for p in (
                "открой его",
                "открой её",
                "открой ее",
                "открой это сообщение",
                "открой сообщение",
                "открой последнего",
                "открой чат с ним",
                "открой чат с ней",
                "открой переписку с ним",
                "покажи это сообщение",
            )
        ):
            outcome = await self._tools.execute("open_last_message", {})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        if any(p in low for p in ("не озвучивай сообщения", "выключи озвучку сообщений", "отключи озвучку сообщений")):
            outcome = await self._tools.execute("toggle_message_announcements", {"enabled": False})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        if any(p in low for p in ("озвучивай сообщения", "включи озвучку сообщений")):
            outcome = await self._tools.execute("toggle_message_announcements", {"enabled": True})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # Let Tier 1 LLM think flexibly on compound/multi-step, website, or typing commands!
        if _COMPLEX_INTENT_RE.search(low):
            return Tier0Match(handled=False)

        # 1. User-defined custom voice commands from config/commands.yaml
        for cmd in self._cfg.commands.get("commands", []):
            if not cmd.get("enabled", True):
                continue
            triggers = [str(t).lower().strip() for t in cmd.get("triggers", [])]
            if any(t and (low == t or t in low) for t in triggers):
                action_type = str(cmd.get("action_type", "shell"))
                command_str = str(cmd.get("command", "")).strip()
                policy = str(cmd.get("policy", "allow")).lower()
                custom_resp = str(cmd.get("response", "")).strip()

                if action_type == "app":
                    outcome = await self._tools.execute("launch_app", {"app_name": command_str})
                    reply = custom_resp or (
                        pick_phrase("app_launch", title=title)
                        if (outcome.ok and not outcome.requires_confirmation)
                        else outcome.message
                    )
                    return Tier0Match(True, reply, outcome.requires_confirmation)

                if action_type == "hyprland":
                    parts = command_str.split(maxsplit=1)
                    disp = parts[0] if parts else ""
                    arg = parts[1] if len(parts) > 1 else ""
                    outcome = await self._tools.execute("hyprland_action", {"dispatcher": disp, "arg": arg})
                    reply = custom_resp or (
                        pick_phrase("window", title=title)
                        if (outcome.ok and not outcome.requires_confirmation)
                        else outcome.message
                    )
                    return Tier0Match(True, reply, outcome.requires_confirmation)

                # Default: shell macro (respects explicit macro policy + SafetyGuard!)
                outcome = await self._tools.execute(
                    "run_shell",
                    {"command": command_str, "min_policy": policy},
                )
                if outcome.requires_confirmation or not outcome.ok:
                    return Tier0Match(True, outcome.message, outcome.requires_confirmation)
                reply = custom_resp or pick_phrase("action_done", title=title)
                return Tier0Match(True, reply, False)

        # 2. Greetings should be instant and must not invoke a remote model.
        greeting_text = re.sub(r"[^\w\s]", " ", low, flags=re.UNICODE)
        greeting_text = re.sub(r"\b(?:джарвис|джадис|чарвис|жарвис|джаркас|жаркас|jarvis)\b", " ", greeting_text)
        greeting_text = re.sub(r"\s+", " ", greeting_text).strip()
        if greeting_text in _GREETINGS:
            return Tier0Match(True, pick_phrase("greeting", title=title))

        # 3. Time & Date
        if any(p in low for p in ("который час", "сколько времени", "текущее время", "what time")):
            now = dt.datetime.now()
            return Tier0Match(True, f"Сейчас {now.strftime('%H:%M')}, {title}.")

        if any(p in low for p in ("какое сегодня число", "какая дата", "какой день", "what date")):
            now = dt.datetime.now()
            months = (
                "января", "февраля", "марта", "апреля", "мая", "июня",
                "июля", "августа", "сентября", "октября", "ноября", "декабря",
            )
            return Tier0Match(True, f"Сегодня {now.day} {months[now.month - 1]} {now.year} года, {title}.")

        # 4. System Telemetry (instant)
        if any(
            p in low
            for p in (
                "статус системы",
                "сводка по системе",
                "телеметрия",
                "заряд батареи",
                "сколько заряда",
                "состояние ноутбука",
                "system status",
            )
        ):
            outcome = await self._tools.execute("get_system_telemetry", {})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 5. Weather shortcut (safe informational lookup, allowed before question guard)
        weather_match = re.match(
            r"^(?:(?:какая\s+)?(?:сегодня\s+|сейчас\s+)?погод\w*|подскажи\s+погоду|сколько\s+градусов(?:\s+на\s+улице)?)"
            r"(?:\s+(?:сегодня|сейчас|на\s+улице))?(?:\s+в\s+(.+))?$",
            low,
        )
        if weather_match:
            city = (weather_match.group(1) or "").strip()
            outcome = await self._tools.execute("get_weather", {"city": city})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 5b. Location query shortcut (safe informational lookup)
        if any(
            p in low
            for p in (
                "где я нахожусь",
                "где я сейчас",
                "моё местоположение",
                "мое местоположение",
                "в каком я городе",
                "какой мой город",
                "моя геолокация",
                "where am i",
                "my location",
            )
        ):
            outcome = await self._tools.execute("get_location", {})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # Informational questions ("как закрыть окно", "какая скорость звука") must go to Tier 1 LLM!
        if self._is_info_question(low):
            return Tier0Match(handled=False)

        # 5c. Night light toggle
        if any(p in low for p in ("ночной свет", "ночной режим экрана", "фильтр синего", "night light", "nightlight")):
            outcome = await self._tools.execute("toggle_nightlight", {})
            reply = (
                pick_phrase("media", title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        # 5d. Quick voice timer / reminder ("поставь таймер на 5 минут", "напомни через 10 минут ...")
        timer_match = re.match(
            r"^(?:(?:поставь|заведи|установи)\s+таймер\s+(?:на\s+)?|таймер\s+(?:на\s+)?|напомни\s+через\s+)"
            r"(\d{1,3}|[а-яё]+)\s*(секунд\w*|сек\b|минут\w*|мин\b|час\w*)"
            r"(?:\s+(?:чтобы\s+|про\s+|о\s+)?(.+))?$",
            low,
        )
        if timer_match:
            qty = self._extract_int(timer_match.group(1))
            unit = timer_match.group(2)
            label = (timer_match.group(3) or "Таймер").strip()
            if qty and qty > 0:
                mult = 3600 if unit.startswith("час") else (60 if unit.startswith("мин") else 1)
                outcome = await self._tools.execute("set_timer", {"seconds": qty * mult, "label": label})
                return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 5e. Quick focus existing window ("переключись на телеграм / браузер / код")
        focus_match = re.match(r"^(?:переключись|перейди|фокус)\s+на\s+(?:окно\s+)?(.+)$", low)
        if focus_match and not self._extract_workspace(low):
            target_win = focus_match.group(1).strip()
            if target_win and len(target_win.split()) <= 3:
                outcome = await self._tools.execute("focus_window", {"query": target_win})
                if outcome.ok:
                    reply = (
                        pick_phrase("window", title=title)
                        if not outcome.requires_confirmation
                        else outcome.message
                    )
                    return Tier0Match(True, reply, outcome.requires_confirmation)

        # 6. Volume control (PipeWire wpctl)
        if any(w in low for w in ("громкость", "звук", "volume", "тише", "громче", "без звука", "mute")):
            num = self._extract_int(low)
            vol_args: dict[str, Any] | None = None
            if any(w in low for w in ("выключи звук", "без звука", "заглуши", "mute")):
                vol_args = {"action": "mute"}
            elif any(w in low for w in ("включи звук", "верни звук", "unmute")):
                vol_args = {"action": "unmute"}
            elif any(w in low for w in ("поставь", "установи", "сделай на", "сделай", "set")) and num is not None:
                vol_args = {"action": "set", "value": num}
            elif any(w in low for w in ("громче", "прибавь", "увеличь", "выше", "up")):
                vol_args = {"action": "up", "value": num or 10}
            elif any(w in low for w in ("тише", "убавь", "уменьши", "ниже", "down")):
                vol_args = {"action": "down", "value": num or 10}
            elif num is not None and len(low.split()) <= 6:
                vol_args = {"action": "set", "value": num}
            if vol_args is not None:
                outcome = await self._tools.execute("control_volume", vol_args)
                reply = (
                    pick_phrase("media", title=title)
                    if (outcome.ok and not outcome.requires_confirmation)
                    else outcome.message
                )
                return Tier0Match(True, reply, outcome.requires_confirmation)

        # 7. Brightness control
        if any(w in low for w in ("яркость", "brightness", "темнее экран", "ярче экран")):
            num = self._extract_int(low)
            br_args: dict[str, Any] | None = None
            if any(w in low for w in ("поставь", "установи", "сделай", "на", "set")) and num is not None:
                br_args = {"action": "set", "value": num}
            elif any(w in low for w in ("ярче", "прибавь", "увеличь", "выше", "up")):
                br_args = {"action": "up", "value": num or 15}
            elif any(w in low for w in ("темнее", "убавь", "уменьши", "ниже", "down")):
                br_args = {"action": "down", "value": num or 15}
            elif num is not None and len(low.split()) <= 6:
                br_args = {"action": "set", "value": num}
            if br_args is not None:
                outcome = await self._tools.execute("control_brightness", br_args)
                reply = (
                    pick_phrase("media", title=title)
                    if (outcome.ok and not outcome.requires_confirmation)
                    else outcome.message
                )
                return Tier0Match(True, reply, outcome.requires_confirmation)

        # 8. Media controls (avoid hijacking "включи музыку <исполнитель/песня>")
        media_action: str | None = None
        if any(p in low for p in ("пауза", "поставь на паузу", "продолжи музыку", "play pause", "pause")):
            media_action = "play_pause"
        elif low in ("включи музыку", "музыку включи", "продолжи воспроизведение"):
            media_action = "play_pause"
        elif any(p in low for p in ("следующий трек", "дальше трек", "переключи трек", "next track")):
            media_action = "next"
        elif any(p in low for p in ("предыдущий трек", "верни трек", "previous track")):
            media_action = "previous"
        if media_action:
            outcome = await self._tools.execute("control_media", {"action": media_action})
            reply = (
                pick_phrase("media", title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        # 9. Compound app launch in workspace ("открой браузер в пятом окне / на 3 воркспейсе")
        ws_num = self._extract_workspace(low)
        app_match = re.match(r"^(?:открой|открыть|запусти|запустить|включи|open|launch)\s+(.+)$", low)
        if app_match and ws_num:
            raw_target = app_match.group(1)
            cleaned_app = re.sub(
                r"\s+(?:в|на)\s+(?:\d{1,2}(?:-?\w+)?|\w+)\s+(?:воркспейс\w*|(?:рабоч\w*\s+)?стол\w*|окн\w*|экран\w*|workspace).*$",
                "",
                raw_target,
            ).strip()
            cleaned_app = re.sub(
                r"\s+(?:в|на)\s+(?:воркспейс\w*|(?:рабоч\w*\s+)?стол\w*|окн\w*|экран\w*|workspace)\s+\S+.*$",
                "",
                cleaned_app,
            ).strip()
            if cleaned_app:
                await self._tools.execute("hyprland_action", {"dispatcher": "workspace", "arg": ws_num})
                outcome = await self._tools.execute("launch_app", {"app_name": cleaned_app})
                reply = (
                    pick_phrase("app_launch", title=title)
                    if (outcome.ok and not outcome.requires_confirmation)
                    else outcome.message
                )
                return Tier0Match(True, reply, outcome.requires_confirmation)

        # 10. Hyprland window / workspace controls
        if ws_num and (_WORKSPACE_ACTION_VERB_RE.search(low) or len(low.split()) <= 4):
            phrase = pick_phrase("window", title=title)
            if on_action_start:
                on_action_start(phrase)
            is_move_window = (
                any(w in low for w in ("перенеси", "перемести", "отправь", "перетащи", "кинь", "move"))
                and "меня" not in low
            )
            if is_move_window:
                outcome = await self._tools.execute("hyprland_action", {"dispatcher": "movetoworkspace", "arg": ws_num})
            else:
                outcome = await self._tools.execute("hyprland_action", {"dispatcher": "workspace", "arg": ws_num})
            if outcome.ok and not outcome.requires_confirmation:
                return Tier0Match(True, phrase, False, already_spoken=bool(on_action_start))
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        if any(p in low for p in ("закрой окно", "закрыть окно", "закрой это", "close window")) and not low.startswith("не "):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "killactive", "arg": ""})
            reply = (
                pick_phrase("window", title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        if any(p in low for p in ("на весь экран", "полный экран", "fullscreen")):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "fullscreen", "arg": "0"})
            reply = (
                pick_phrase("window", title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        if any(p in low for p in ("плавающее окно", "сделай окно плавающим", "toggle floating")):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "togglefloating", "arg": ""})
            reply = (
                pick_phrase("window", title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        # 11. Power controls (Lock / Sleep / Reboot / Shutdown — routed through SafetyGuard!)
        power_action: str | None = None
        if any(p in low for p in ("заблокируй экран", "блокировка экрана", "lock screen")):
            power_action = "lock"
        elif any(p in low for p in ("спящий режим", "усыпи ноутбук", "режим сна", "sleep laptop")):
            power_action = "sleep"
        elif any(p in low for p in ("перезагрузи компьютер", "перезагрузи ноутбук", "перезагрузка", "reboot")):
            power_action = "reboot"
        elif any(p in low for p in ("выключи компьютер", "выключи ноутбук", "выключение", "shutdown")):
            power_action = "shutdown"
        if power_action:
            outcome = await self._tools.execute("system_power", {"action": power_action})
            reply = (
                phrase_for_tool("system_power", {"action": power_action}, title=title)
                if (outcome.ok and not outcome.requires_confirmation)
                else outcome.message
            )
            return Tier0Match(True, reply, outcome.requires_confirmation)

        # 12. Application launching ("открой ...", "запусти ...")
        if app_match:
            target_app = app_match.group(1).strip()
            here_only = any(w in low for w in (" здесь", " тут", " на этом экране", " на этом столе"))
            cleaned_target = re.sub(r"\s+(?:здесь|тут|на этом экране|на этом столе)$", "", target_app).strip()
            # Delegate queries like "включи музыку Цоя" or long phrases with extra intent to Tier 1 LLM
            if not cleaned_target or re.match(r"^музык\w*\s+\S+", cleaned_target) or len(cleaned_target.split()) > 2:
                return Tier0Match(handled=False)
            # Only short-circuit in Tier 0 if it clearly resolves to a known local app;
            # otherwise let Tier 1 LLM decide (e.g. open_url or smart reasoning).
            from jarvis.tools.system_tools import resolve_app_command

            if resolve_app_command(cleaned_target) is None:
                return Tier0Match(handled=False)
            phrase = pick_phrase("app_launch", title=title)
            if on_action_start:
                on_action_start(phrase)
            launch_args: dict[str, Any] = {"app_name": cleaned_target}
            if not here_only:
                launch_args["workspace"] = "empty"
            outcome = await self._tools.execute("launch_app", launch_args)
            if outcome.ok and not outcome.requires_confirmation:
                return Tier0Match(True, phrase, False, already_spoken=bool(on_action_start))
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        return Tier0Match(handled=False)
