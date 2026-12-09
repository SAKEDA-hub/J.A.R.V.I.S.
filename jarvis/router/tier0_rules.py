"""Tier 0: Instant deterministic local rules (0 tokens, < 0.1s) + custom user macros."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any

from jarvis.core.config_manager import ConfigManager
from jarvis.tools.registry import ToolRegistry


@dataclass
class Tier0Match:
    handled: bool
    reply: str = ""
    requires_confirmation: bool = False


class Tier0Rules:
    """Matches clear system commands and user-defined custom voice macros locally."""

    def __init__(self, config_manager: ConfigManager, tools: ToolRegistry) -> None:
        self._cfg = config_manager
        self._tools = tools

    def _title(self) -> str:
        return str(self._cfg.config.get("persona", {}).get("user_title", "сэр"))

    @staticmethod
    def _extract_int(text: str) -> int | None:
        match = re.search(r"\b(\d{1,3})\b", text)
        return int(match.group(1)) if match else None

    async def try_handle(self, raw_text: str) -> Tier0Match:
        text = raw_text.strip()
        low = re.sub(r"[?!.,]+$", "", text.lower()).strip()
        if not low:
            return Tier0Match(handled=False)

        title = self._title()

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
                    return Tier0Match(True, custom_resp or outcome.message, outcome.requires_confirmation)

                if action_type == "hyprland":
                    parts = command_str.split(maxsplit=1)
                    disp = parts[0] if parts else ""
                    arg = parts[1] if len(parts) > 1 else ""
                    outcome = await self._tools.execute("hyprland_action", {"dispatcher": disp, "arg": arg})
                    return Tier0Match(True, custom_resp or outcome.message, outcome.requires_confirmation)

                # Default: shell macro (respects explicit macro policy + SafetyGuard!)
                outcome = await self._tools.execute(
                    "run_shell",
                    {"command": command_str, "min_policy": policy},
                )
                if outcome.requires_confirmation or not outcome.ok:
                    return Tier0Match(True, outcome.message, outcome.requires_confirmation)
                reply = custom_resp or outcome.message
                return Tier0Match(True, reply, False)

        # 2. Greetings should be instant and must not invoke a remote model.
        greeting_text = re.sub(r"[^\w\s]", " ", low, flags=re.UNICODE)
        greeting_text = re.sub(r"\b(?:джарвис|чарвис|жарвис|джаркас|жаркас|jarvis)\b", " ", greeting_text)
        greeting_text = re.sub(r"\s+", " ", greeting_text).strip()
        if greeting_text in {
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
        }:
            return Tier0Match(True, f"Привет, {title}. Слушаю.")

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

        # 3. System Telemetry (instant)
        if any(p in low for p in (
            "статус системы", "сводка по системе", "телеметрия",
            "заряд батареи", "сколько заряда", "состояние ноутбука", "system status",
        )):
            outcome = await self._tools.execute("get_system_telemetry", {})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 4. Volume control (PipeWire wpctl)
        if any(w in low for w in ("громкость", "звук", "volume", "тише", "громче", "без звука", "mute")):
            num = self._extract_int(low)
            if any(w in low for w in ("выключи звук", "без звука", "заглуши", "mute")):
                outcome = await self._tools.execute("control_volume", {"action": "mute"})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)
            if any(w in low for w in ("включи звук", "верни звук", "unmute")):
                outcome = await self._tools.execute("control_volume", {"action": "unmute"})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)
            if any(w in low for w in ("поставь", "установи", "сделай на", "set")) and num is not None:
                outcome = await self._tools.execute("control_volume", {"action": "set", "value": num})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)
            if any(w in low for w in ("громче", "прибавь", "увеличь", "выше", "up")):
                outcome = await self._tools.execute("control_volume", {"action": "up", "value": num or 10})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)
            if any(w in low for w in ("тише", "убавь", "уменьши", "ниже", "down")):
                outcome = await self._tools.execute("control_volume", {"action": "down", "value": num or 10})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)
            if num is not None:
                outcome = await self._tools.execute("control_volume", {"action": "set", "value": num})
                return Tier0Match(True, f"{outcome.message}", outcome.requires_confirmation)

        # 5. Brightness control
        if any(w in low for w in ("яркость", "brightness", "темнее экран", "ярче экран")):
            num = self._extract_int(low)
            if any(w in low for w in ("поставь", "установи", "на", "set")) and num is not None:
                outcome = await self._tools.execute("control_brightness", {"action": "set", "value": num})
                return Tier0Match(True, outcome.message, outcome.requires_confirmation)
            if any(w in low for w in ("ярче", "прибавь", "увеличь", "выше", "up")):
                outcome = await self._tools.execute("control_brightness", {"action": "up", "value": num or 15})
                return Tier0Match(True, outcome.message, outcome.requires_confirmation)
            if any(w in low for w in ("темнее", "убавь", "уменьши", "ниже", "down")):
                outcome = await self._tools.execute("control_brightness", {"action": "down", "value": num or 15})
                return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 6. Media controls
        if any(p in low for p in ("пауза", "поставь на паузу", "продолжи музыку", "включи музыку", "play pause", "pause")):
            outcome = await self._tools.execute("control_media", {"action": "play_pause"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)
        if any(p in low for p in ("следующий трек", "дальше трек", "переключи трек", "next track")):
            outcome = await self._tools.execute("control_media", {"action": "next"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)
        if any(p in low for p in ("предыдущий трек", "верни трек", "previous track")):
            outcome = await self._tools.execute("control_media", {"action": "previous"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 7. Hyprland window / workspace controls
        ws_match = re.search(r"(?:воркспейс|рабочий стол|экран|workspace)\s+(\d{1,2})", low)
        if ws_match:
            ws_num = ws_match.group(1)
            if any(w in low for w in ("перенеси", "перемести", "отправь", "move")):
                outcome = await self._tools.execute("hyprland_action", {"dispatcher": "movetoworkspace", "arg": ws_num})
                return Tier0Match(True, f"Перенёс окно на воркспейс {ws_num}, {title}.", outcome.requires_confirmation)
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "workspace", "arg": ws_num})
            return Tier0Match(True, f"Воркспейс {ws_num}, {title}.", outcome.requires_confirmation)

        if any(p in low for p in ("закрой окно", "закрыть окно", "закрой это", "close window")):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "killactive", "arg": ""})
            return Tier0Match(True, f"Окно закрыто, {title}." if not outcome.requires_confirmation else outcome.message, outcome.requires_confirmation)

        if any(p in low for p in ("на весь экран", "полный экран", "fullscreen")):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "fullscreen", "arg": "0"})
            return Tier0Match(True, f"Переключил полноэкранный режим, {title}.", outcome.requires_confirmation)

        if any(p in low for p in ("плавающее окно", "сделай окно плавающим", "toggle floating")):
            outcome = await self._tools.execute("hyprland_action", {"dispatcher": "togglefloating", "arg": ""})
            return Tier0Match(True, f"Переключил плавающий режим окна, {title}.", outcome.requires_confirmation)

        # 8. Power controls (Lock / Sleep / Reboot / Shutdown — routed through SafetyGuard!)
        if any(p in low for p in ("заблокируй экран", "блокировка экрана", "lock screen")):
            outcome = await self._tools.execute("system_power", {"action": "lock"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)
        if any(p in low for p in ("спящий режим", "усыпи ноутбук", "режим сна", "sleep laptop")):
            outcome = await self._tools.execute("system_power", {"action": "sleep"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)
        if any(p in low for p in ("перезагрузи компьютер", "перезагрузи ноутбук", "перезагрузка", "reboot")):
            outcome = await self._tools.execute("system_power", {"action": "reboot"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)
        if any(p in low for p in ("выключи компьютер", "выключи ноутбук", "выключение", "shutdown")):
            outcome = await self._tools.execute("system_power", {"action": "shutdown"})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 9. Application launching ("открой ...", "запусти ...")
        app_match = re.match(r"^(?:открой|открыть|запусти|запустить|open|launch)\s+(.+)$", low)
        if app_match:
            target_app = app_match.group(1).strip()
            if self._tools.is_allowed_app(target_app):
                outcome = await self._tools.execute("launch_app", {"app_name": target_app})
                return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        # 10. Weather shortcut
        weather_match = re.match(r"^(?:какая\s+)?погода(?:\s+в\s+(.+))?$", low)
        if weather_match:
            city = (weather_match.group(1) or "").strip()
            outcome = await self._tools.execute("get_weather", {"city": city})
            return Tier0Match(True, outcome.message, outcome.requires_confirmation)

        return Tier0Match(handled=False)
