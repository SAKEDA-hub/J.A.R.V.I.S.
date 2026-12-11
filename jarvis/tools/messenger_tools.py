"""Real-time D-Bus messenger notification monitor, contact search, chat opening, and message sending."""

from __future__ import annotations

import asyncio
import html
import json
import re
import shlex
import shutil
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from jarvis.tools import system_tools


@dataclass(frozen=True)
class IncomingMessage:
    id: str
    messenger_key: str
    messenger: str
    app_raw: str
    sender: str
    text: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "messenger_key": self.messenger_key,
            "messenger": self.messenger,
            "app_raw": self.app_raw,
            "sender": self.sender,
            "text": self.text,
            "timestamp": self.timestamp,
        }


_MESSENGER_SPECS: dict[str, dict[str, Any]] = {
    "telegram": {
        "name": "Telegram",
        "aliases": ("телеграм", "телега", "телеграмм", "тг", "tg", "telegram"),
        "window_needles": ("org.telegram.desktop", "telegramdesktop", "telegram", "ayugram", "kotatogram", "64gram"),
        "launch_cmds": (
            "Telegram",
            "telegram-desktop",
            "omarchy-launch-webapp https://web.telegram.org/k/",
        ),
    },
    "discord": {
        "name": "Discord",
        "aliases": ("дискорд", "дс", "ds", "discord", "vesktop"),
        "window_needles": ("discord", "vesktop", "webcord", "discord.com"),
        "launch_cmds": (
            "omarchy-launch-webapp https://discord.com/channels/@me",
            "discord",
            "vesktop",
        ),
    },
    "whatsapp": {
        "name": "WhatsApp",
        "aliases": ("ватсап", "ватсапп", "вотсап", "вацап", "wa", "whatsapp"),
        "window_needles": ("whatsapp", "web.whatsapp.com"),
        "launch_cmds": (
            "omarchy-launch-webapp https://web.whatsapp.com/",
        ),
    },
    "vk": {
        "name": "VK",
        "aliases": ("вк", "вконтакте", "vk", "vkontakte"),
        "window_needles": ("vk.com", "вконтакте", "vk messenger"),
        "launch_cmds": (
            "omarchy-launch-webapp https://vk.com/im",
        ),
    },
    "slack": {
        "name": "Slack",
        "aliases": ("слак", "slack"),
        "window_needles": ("slack",),
        "launch_cmds": (
            "slack",
            "omarchy-launch-webapp https://app.slack.com/client",
        ),
    },
    "signal": {
        "name": "Signal",
        "aliases": ("сигнал", "signal"),
        "window_needles": ("signal",),
        "launch_cmds": (
            "signal-desktop",
        ),
    },
    "viber": {
        "name": "Viber",
        "aliases": ("вайбер", "viber"),
        "window_needles": ("viber",),
        "launch_cmds": (
            "viber",
        ),
    },
    "element": {
        "name": "Element",
        "aliases": ("элемент", "element", "matrix"),
        "window_needles": ("element",),
        "launch_cmds": (
            "element-desktop",
        ),
    },
}

_IGNORED_NOTIFY_APPS: tuple[str, ...] = (
    "j.a.r.v.i.s",
    "jarvis",
    "dynamic island",
    "omarchy",
    "spotify",
    "networkmanager",
    "blueman",
    "upower",
    "power",
    "volume",
    "brightness",
    "grim",
    "screenshot",
    "hyprland",
    "systemd",
    "pacman",
    "pipewire",
)

_BROWSER_APP_HINTS: tuple[str, ...] = ("chromium", "chrome", "firefox", "brave", "vivaldi", "zen", "browser")

_MESSENGER_DETECT_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("telegram", "Telegram", ("telegram", "org.telegram", "kotatogram", "ayugram", "64gram", "телеграм")),
    ("discord", "Discord", ("discord", "vesktop", "webcord", "дискорд")),
    ("whatsapp", "WhatsApp", ("whatsapp", "web.whatsapp", "ватсап")),
    ("vk", "VK", ("vk.com", "vkontakte", "вконтакте", "vk messenger")),
    ("slack", "Slack", ("slack",)),
    ("signal", "Signal", ("signal",)),
    ("viber", "Viber", ("viber",)),
    ("element", "Element", ("element", "matrix")),
    ("instagram", "Instagram", ("instagram", "инстаграм")),
    ("mail", "Почта", ("thunderbird", "gmail", "mail.google", "proton mail", "outlook")),
)


def resolve_messenger_key(raw: str) -> str:
    """Normalize a Russian/English messenger name to a canonical key."""
    q = (raw or "").strip().lower()
    if not q:
        return ""
    if q in _MESSENGER_SPECS:
        return q
    for key, spec in _MESSENGER_SPECS.items():
        if q == spec["name"].lower() or any(alias == q or alias in q for alias in spec["aliases"]):
            return key
    return q


def messenger_display_name(key: str) -> str:
    spec = _MESSENGER_SPECS.get(key)
    return str(spec["name"]) if spec else (key.capitalize() if key else "Мессенджер")


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", " ", raw or "", flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def classify_notification(
    app_name: str,
    summary: str,
    body: str,
    desktop_entry: str = "",
) -> tuple[str, str, str, str] | None:
    """Classify a D-Bus desktop notification as a messenger message.

    Returns (messenger_key, messenger_name, clean_sender, clean_body) or None if not a messenger.
    """
    app_low = (app_name or "").strip().lower()
    entry_low = (desktop_entry or "").strip().lower()
    clean_summary = _strip_html(summary)
    clean_body = _strip_html(body)
    sum_low = clean_summary.lower()
    body_low = clean_body.lower()

    if not clean_summary and not clean_body:
        return None

    # Never announce Jarvis's own notifications or OS system status alerts
    if any(ig in app_low or ig in entry_low for ig in _IGNORED_NOTIFY_APPS):
        return None

    haystack_app = f"{app_low} {entry_low}"
    matched_key = ""
    matched_name = ""

    for key, display, needles in _MESSENGER_DETECT_RULES:
        if any(n in haystack_app for n in needles):
            matched_key, matched_name = key, display
            break

    # Browser web notifications (WhatsApp Web, Discord Web, Telegram Web, VK, Instagram)
    if not matched_key and any(b in haystack_app for b in _BROWSER_APP_HINTS):
        haystack_web = f"{sum_low} {body_low}"
        for key, display, needles in _MESSENGER_DETECT_RULES:
            if any(n in haystack_web for n in needles):
                matched_key, matched_name = key, display
                break

    if not matched_key:
        return None

    # Clean sender name by stripping redundant messenger prefixes like "Telegram: Имя"
    sender = clean_summary or "Неизвестный контакт"
    sender = re.sub(
        rf"^(?:{re.escape(matched_name)}|Telegram Desktop|WhatsApp Web|Discord)\s*[:•—-]\s*",
        "",
        sender,
        flags=re.IGNORECASE,
    ).strip() or clean_summary

    return matched_key, matched_name, sender[:100], clean_body[:500]


def _unescape_dbus_string(raw: str) -> str:
    return (
        raw.replace('\\"', '"')
        .replace("\\n", " ")
        .replace("\\r", " ")
        .replace("\\t", " ")
        .replace("\\\\", "\\")
    )


def parse_dbus_notify_block(lines: list[str]) -> tuple[str, str, str, str] | None:
    """Parse one dbus-monitor `member=Notify` call block into (app_name, summary, body, desktop_entry)."""
    # Extract top-level string arguments in Notify signature: (susssasa{sv}i)
    # Specifically arg0=app_name, arg1=replaces_id(uint32), arg2=app_icon, arg3=summary, arg4=body
    top_strings: list[str] = []
    in_array = 0
    desktop_entry = ""
    expect_desktop_val = False

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("array ["):
            if not stripped.endswith("]"):
                in_array += 1
            i += 1
            continue
        if stripped == "]":
            in_array = max(0, in_array - 1)
            expect_desktop_val = False
            i += 1
            continue

        if in_array > 0:
            if 'string "desktop-entry"' in stripped:
                expect_desktop_val = True
            elif expect_desktop_val and 'string "' in stripped:
                m = re.search(r'string "(.*)"', stripped)
                if m:
                    desktop_entry = _unescape_dbus_string(m.group(1))
                expect_desktop_val = False
            i += 1
            continue

        if stripped.startswith('string "'):
            val = stripped[len('string "') :]
            # Handle multi-line quoted D-Bus strings cleanly
            while not (val.endswith('"') and not val.endswith('\\"')) and (i + 1) < len(lines):
                i += 1
                val += "\n" + lines[i]
            if val.endswith('"'):
                val = val[:-1]
            top_strings.append(_unescape_dbus_string(val))
        i += 1

    # Notify has 4 top-level strings: [app_name, app_icon, summary, body]
    if len(top_strings) < 4:
        return None
    return top_strings[0], top_strings[2], top_strings[3], desktop_entry


class MessengerInbox:
    """Rolling in-memory store of incoming messenger messages captured from D-Bus."""

    def __init__(self, max_items: int = 60) -> None:
        self._items: list[IncomingMessage] = []
        self._max_items = max_items
        self._last_seen: dict[tuple[str, str, str], float] = {}

    def record(
        self,
        messenger_key: str,
        messenger: str,
        app_raw: str,
        sender: str,
        text: str,
    ) -> IncomingMessage | None:
        now = time.time()
        dedup_key = (messenger_key, sender.lower(), text.lower()[:120])
        prev_ts = self._last_seen.get(dedup_key, 0.0)
        if (now - prev_ts) < 5.0:
            return None
        self._last_seen[dedup_key] = now
        if len(self._last_seen) > 120:
            cutoff = now - 30.0
            self._last_seen = {k: v for k, v in self._last_seen.items() if v >= cutoff}

        msg = IncomingMessage(
            id=uuid.uuid4().hex[:8],
            messenger_key=messenger_key,
            messenger=messenger,
            app_raw=app_raw,
            sender=sender,
            text=text,
            timestamp=now,
        )
        self._items.append(msg)
        if len(self._items) > self._max_items:
            self._items = self._items[-self._max_items :]
        return msg

    def latest(self, messenger: str = "", sender: str = "") -> IncomingMessage | None:
        mkey = resolve_messenger_key(messenger)
        s_low = (sender or "").strip().lower()
        for item in reversed(self._items):
            if mkey and item.messenger_key != mkey:
                continue
            if s_low and s_low not in item.sender.lower():
                continue
            return item
        return None

    def recent(self, messenger: str = "", sender: str = "", limit: int = 8) -> list[IncomingMessage]:
        mkey = resolve_messenger_key(messenger)
        s_low = (sender or "").strip().lower()
        matched: list[IncomingMessage] = []
        for item in reversed(self._items):
            if mkey and item.messenger_key != mkey:
                continue
            if s_low and s_low not in item.sender.lower():
                continue
            matched.append(item)
            if len(matched) >= max(1, min(30, limit)):
                break
        return matched

    @staticmethod
    def format_speech_alert(msg: IncomingMessage, title: str = "сэр") -> str:
        snippet = msg.text.strip()
        if len(snippet) > 160:
            snippet = snippet[:157].rstrip() + "..."
        if snippet:
            return f"Вам написал {msg.sender} в {msg.messenger}, {title}: {snippet}"
        return f"Новое сообщение от {msg.sender} в {msg.messenger}, {title}."

    def format_inbox_summary(self, messenger: str = "", sender: str = "", limit: int = 6) -> str:
        items = self.recent(messenger=messenger, sender=sender, limit=limit)
        if not items:
            scope = f" в {messenger_display_name(resolve_messenger_key(messenger))}" if messenger else ""
            who = f" от «{sender}»" if sender else ""
            return f"Новых входящих сообщений{who}{scope} пока не поступало."
        lines: list[str] = []
        now = time.time()
        for it in items:
            ago_s = max(0, int(now - it.timestamp))
            if ago_s < 60:
                ago = "только что"
            elif ago_s < 3600:
                ago = f"{ago_s // 60} мин назад"
            else:
                ago = f"{ago_s // 3600} ч назад"
            body = it.text[:140] if it.text else "(без текста)"
            lines.append(f"- [{it.messenger}, {ago}] {it.sender}: {body}")
        return "\n".join(lines)


class MessengerMonitor:
    """Async background D-Bus listener capturing incoming messenger notifications in real time."""

    def __init__(
        self,
        inbox: MessengerInbox,
        on_incoming: Callable[[IncomingMessage], Awaitable[None]],
    ) -> None:
        self._inbox = inbox
        self._on_incoming = on_incoming
        self._running = False
        self._task: asyncio.Task[Any] | None = None
        self._proc: asyncio.subprocess.Process | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._running = False
        proc = self._proc
        self._proc = None
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                proc.kill()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _flush_block(self, block: list[str]) -> None:
        if not block:
            return
        parsed = parse_dbus_notify_block(block)
        if not parsed:
            return
        app_name, summary, body, desktop_entry = parsed
        classified = classify_notification(app_name, summary, body, desktop_entry=desktop_entry)
        if not classified:
            return
        mkey, mname, sender, text = classified
        msg = self._inbox.record(mkey, mname, app_name, sender, text)
        if msg is not None:
            try:
                await self._on_incoming(msg)
            except Exception:
                pass

    async def _run_loop(self) -> None:
        if not shutil.which("dbus-monitor"):
            return
        while self._running:
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    "dbus-monitor",
                    "--session",
                    "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                assert self._proc.stdout is not None
                block: list[str] = []
                in_notify = False

                while self._running:
                    try:
                        raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=0.6)
                    except asyncio.TimeoutError:
                        if in_notify and block:
                            await self._flush_block(block)
                            block = []
                            in_notify = False
                        continue
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line.startswith("method call ") or line.startswith("signal "):
                        if in_notify and block:
                            await self._flush_block(block)
                            block = []
                        in_notify = "member=Notify" in line
                        if in_notify:
                            block = [line]
                    elif in_notify:
                        block.append(line)

                if in_notify and block:
                    await self._flush_block(block)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2.5)
            finally:
                proc = self._proc
                self._proc = None
                if proc and proc.returncode is None:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                    except Exception:
                        proc.kill()


async def _find_messenger_window(messenger_key: str) -> dict[str, Any] | None:
    spec = _MESSENGER_SPECS.get(messenger_key)
    needles = spec["window_needles"] if spec else (messenger_key,)
    code, out, _ = await system_tools._exec(["hyprctl", "clients", "-j"], timeout=2.5)
    if code != 0 or not out:
        return None
    try:
        clients = json.loads(out)
    except Exception:
        return None
    for c in clients:
        cls = str(c.get("class", "")).lower()
        title = str(c.get("title", "")).lower()
        initial = str(c.get("initialTitle", "")).lower()
        if any(n in cls or n in title or n in initial for n in needles):
            return c
    return None


async def ensure_messenger_focused(messenger_key: str) -> str:
    """Focus an open messenger window, or launch the messenger and wait for its window."""
    key = resolve_messenger_key(messenger_key) or "telegram"
    name = messenger_display_name(key)

    win = await _find_messenger_window(key)
    if win is not None:
        addr = str(win.get("address", "")).strip()
        if addr:
            await system_tools.hyprland_dispatch("focuswindow", f"address:{addr}")
        await asyncio.sleep(0.22)
        return name

    spec = _MESSENGER_SPECS.get(key)
    if not spec:
        raise RuntimeError(f"Мессенджер «{messenger_key}» не поддерживается.")

    launched = False
    for raw_cmd in spec["launch_cmds"]:
        parts = shlex.split(raw_cmd)
        if parts and shutil.which(parts[0]):
            await asyncio.create_subprocess_exec(
                *parts,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            launched = True
            break

    if not launched:
        raise RuntimeError(f"Не найдена команда запуска для {name}.")

    # Poll Hyprland for the window up to 6.0 seconds instead of blind sleeping
    for _ in range(20):
        await asyncio.sleep(0.30)
        win = await _find_messenger_window(key)
        if win is not None:
            addr = str(win.get("address", "")).strip()
            if addr:
                await system_tools.hyprland_dispatch("focuswindow", f"address:{addr}")
            await asyncio.sleep(0.35)
            return name

    await asyncio.sleep(0.4)
    return name


VisionLocateFn = Callable[[str], Awaitable[tuple[int, int]]]


async def open_messenger_chat(
    messenger: str,
    contact: str,
    *,
    vision_locate: VisionLocateFn | None = None,
) -> str:
    """Open or focus a messenger, search for `contact`, and open their chat."""
    key = resolve_messenger_key(messenger) or "telegram"
    clean_contact = (contact or "").strip()
    name = await ensure_messenger_focused(key)
    if not clean_contact:
        return f"Открыл {name}."

    # Fast keyboard quick-switcher for Discord & Slack
    if key in ("discord", "slack"):
        await system_tools.press_keys("ctrl+k")
        await asyncio.sleep(0.28)
        await system_tools.type_text(clean_contact, press_enter=False, clear_first=True)
        await asyncio.sleep(0.55)
        await system_tools.press_keys("enter")
        await asyncio.sleep(0.25)
        return f"Открыл чат с «{clean_contact}» в {name}."

    # Hybrid Vision + Shortcut contact search for Telegram, WhatsApp, VK, Signal
    search_prompts = {
        "telegram": "поле поиска контактов и чатов слева сверху в Telegram (Search / Поиск)",
        "whatsapp": "поле поиска чатов слева сверху в WhatsApp (Поиск или новый чат)",
        "vk": "поле поиска диалогов и контактов в VK Мессенджере",
        "signal": "поле поиска контактов в Signal",
    }
    search_prompt = search_prompts.get(key, f"поле поиска контактов и чатов в {name}")

    located_search = False
    if vision_locate is not None:
        try:
            sx, sy = await vision_locate(search_prompt)
            await system_tools.mouse_action("click", x=sx, y=sy)
            await asyncio.sleep(0.18)
            located_search = True
        except Exception:
            located_search = False

    if not located_search:
        if key == "telegram":
            await system_tools.press_keys("escape, escape")
            await asyncio.sleep(0.16)
            await system_tools.press_keys("ctrl+f")
        elif key == "whatsapp":
            await system_tools.press_keys("ctrl+alt+slash")
        else:
            await system_tools.press_keys("ctrl+k")
        await asyncio.sleep(0.22)

    await system_tools.type_text(clean_contact, press_enter=False, clear_first=True)
    await asyncio.sleep(0.75)

    clicked_contact = False
    if vision_locate is not None:
        try:
            cx, cy = await vision_locate(
                f"контакт или чат «{clean_contact}» в списке результатов поиска в {name}"
            )
            await system_tools.mouse_action("click", x=cx, y=cy)
            await asyncio.sleep(0.25)
            clicked_contact = True
        except Exception:
            clicked_contact = False

    if not clicked_contact:
        await system_tools.press_keys("down, enter")
        await asyncio.sleep(0.25)

    return f"Открыл чат с «{clean_contact}» в {name}."


async def send_messenger_message(
    messenger: str,
    contact: str,
    message: str,
    *,
    vision_locate: VisionLocateFn | None = None,
) -> str:
    """Open the contact's chat in the messenger, focus the composer, and send `message`."""
    clean_msg = (message or "").strip()
    if not clean_msg:
        raise RuntimeError("Пустой текст сообщения.")
    key = resolve_messenger_key(messenger) or "telegram"
    name = messenger_display_name(key)

    await open_messenger_chat(key, contact, vision_locate=vision_locate)
    await asyncio.sleep(0.32)

    if vision_locate is not None:
        try:
            ix, iy = await vision_locate(
                f"поле ввода текста сообщения внизу открытого чата в {name} (Написать сообщение / Write a message)"
            )
            await system_tools.mouse_action("click", x=ix, y=iy)
            await asyncio.sleep(0.16)
        except Exception:
            # Telegram/Discord/WhatsApp normally auto-focus the composer when opening a chat
            pass

    await system_tools.type_text(clean_msg, press_enter=True, clear_first=False)
    return f"Отправил сообщение для «{contact}» в {name}: «{clean_msg[:80]}»."
