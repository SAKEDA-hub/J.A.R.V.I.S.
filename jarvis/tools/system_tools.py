"""Omarchy Linux (Hyprland + PipeWire + MPRIS D-Bus) system control tools."""

from __future__ import annotations

import asyncio
import atexit
import datetime as dt
import fcntl
import json
import os
import re
import shlex
import shutil
import struct
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

_DESKTOP_APPS_CACHE: list[dict[str, str]] | None = None

_COMMON_APP_ALIASES: dict[str, list[str]] = {
    "браузер": ["chromium", "firefox"],
    "browser": ["chromium", "firefox"],
    "хром": ["chromium", "google-chrome"],
    "хромиум": ["chromium"],
    "chromium": ["chromium"],
    "chrome": ["chromium", "google-chrome"],
    "фаерфокс": ["firefox"],
    "firefox": ["firefox"],
    "телеграм": ["Telegram", "telegram-desktop"],
    "телега": ["Telegram", "telegram-desktop"],
    "телеграмм": ["Telegram", "telegram-desktop"],
    "telegram": ["Telegram", "telegram-desktop"],
    "терминал": ["xdg-terminal-exec", "foot", "alacritty", "ghostty", "kitty"],
    "консоль": ["xdg-terminal-exec", "foot", "alacritty"],
    "terminal": ["xdg-terminal-exec", "foot", "alacritty"],
    "foot": ["foot"],
    "код": ["code"],
    "вс код": ["code"],
    "vscode": ["code"],
    "vs code": ["code"],
    "редактор": ["code", "xdg-terminal-exec nvim"],
    "текстовый редактор": ["code", "libreoffice --writer", "xdg-terminal-exec nvim"],
    "блокнот": ["code", "obsidian", "xdg-terminal-exec nvim"],
    "неовим": ["xdg-terminal-exec nvim", "foot nvim"],
    "neovim": ["xdg-terminal-exec nvim", "foot nvim"],
    "nvim": ["xdg-terminal-exec nvim", "foot nvim"],
    "вим": ["xdg-terminal-exec vim", "foot vim"],
    "vim": ["xdg-terminal-exec vim", "foot vim"],
    "нано": ["xdg-terminal-exec nano", "foot nano"],
    "nano": ["xdg-terminal-exec nano", "foot nano"],
    "либреофис": ["libreoffice --writer"],
    "libreoffice": ["libreoffice --writer"],
    "ворд": ["libreoffice --writer"],
    "word": ["libreoffice --writer"],
    "документ": ["libreoffice --writer"],
    "обсидиан": ["obsidian"],
    "obsidian": ["obsidian"],
    "заметки": ["obsidian"],
    "файлы": ["nautilus"],
    "проводник": ["nautilus"],
    "nautilus": ["nautilus"],
    "стим": ["steam"],
    "steam": ["steam"],
    "дискорд": ["omarchy-launch-webapp https://discord.com/channels/@me", "discord"],
    "discord": ["omarchy-launch-webapp https://discord.com/channels/@me", "discord"],
    "спотифай": ["spotify", "omarchy-launch-webapp https://open.spotify.com"],
    "spotify": ["spotify", "omarchy-launch-webapp https://open.spotify.com"],
    "музыка": ["spotify", "omarchy-launch-webapp https://music.youtube.com"],
    "музыку": ["spotify", "omarchy-launch-webapp https://music.youtube.com"],
}

_SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "ютуб": "https://www.youtube.com",
    "ютьюб": "https://www.youtube.com",
    "google": "https://www.google.com",
    "гугл": "https://www.google.com",
    "github": "https://github.com",
    "гитхаб": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "чат гпт": "https://chatgpt.com",
    "гпт": "https://chatgpt.com",
    "vk": "https://vk.com",
    "вк": "https://vk.com",
    "вконтакте": "https://vk.com",
    "twitch": "https://www.twitch.tv",
    "твич": "https://www.twitch.tv",
    "reddit": "https://www.reddit.com",
    "реддит": "https://www.reddit.com",
    "gmail": "https://mail.google.com",
    "почта": "https://mail.google.com",
    "telegram": "https://web.telegram.org",
    "whatsapp": "https://web.whatsapp.com",
    "ватсап": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "инстаграм": "https://www.instagram.com",
    "tiktok": "https://www.tiktok.com",
    "тикток": "https://www.tiktok.com",
    "wikipedia": "https://ru.wikipedia.org",
    "википедия": "https://ru.wikipedia.org",
    "translate": "https://translate.google.com",
    "переводчик": "https://translate.google.com",
    "яндекс": "https://ya.ru",
    "yandex": "https://ya.ru",
    "кинопоиск": "https://www.kinopoisk.ru",
    "spotify": "https://open.spotify.com",
}

_TERMINAL_CLASSES: frozenset[str] = frozenset(
    {"foot", "footclient", "alacritty", "kitty", "ghostty", "wezterm", "org.omarchy.agent", "com.mitchellh.ghostty"}
)


def _scan_desktop_apps() -> list[dict[str, str]]:
    global _DESKTOP_APPS_CACHE
    if _DESKTOP_APPS_CACHE is not None:
        return _DESKTOP_APPS_CACHE
    entries: list[dict[str, str]] = []
    dirs = [Path("/usr/share/applications"), Path.home() / ".local/share/applications"]
    for d in dirs:
        if not d.exists():
            continue
        for desktop_file in d.glob("*.desktop"):
            try:
                text = desktop_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            in_main = False
            name = ""
            exec_cmd = ""
            generic = ""
            no_display = False
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("["):
                    in_main = stripped == "[Desktop Entry]"
                    continue
                if not in_main:
                    continue
                if stripped.startswith("NoDisplay=true"):
                    no_display = True
                elif stripped.startswith("Name=") and not name:
                    name = stripped[5:].strip()
                elif stripped.startswith("GenericName=") and not generic:
                    generic = stripped[12:].strip()
                elif stripped.startswith("Exec=") and not exec_cmd:
                    raw = stripped[5:].strip()
                    exec_cmd = re.sub(r"\s+%[a-zA-Z]", "", raw).strip()
            if not no_display and name and exec_cmd:
                entries.append(
                    {
                        "id": desktop_file.stem.lower(),
                        "name": name,
                        "name_low": name.lower(),
                        "generic_low": generic.lower(),
                        "exec": exec_cmd,
                    }
                )
    _DESKTOP_APPS_CACHE = entries
    return entries


def resolve_app_command(app_query: str) -> str | None:
    """Resolve Russian/English app name or command to an actually installed executable command."""
    q = app_query.strip().lower()
    if not q:
        return None

    # 1. Exact or substring match against known Russian/English aliases
    for alias, candidates in _COMMON_APP_ALIASES.items():
        if q == alias or alias in q:
            for cand in candidates:
                parts = shlex.split(cand)
                if parts and shutil.which(parts[0]):
                    return cand

    # 2. Direct executable check in PATH
    parts = shlex.split(app_query.strip())
    if parts and shutil.which(parts[0]):
        return app_query.strip()

    # 3. Search installed .desktop entries (including Omarchy webapps)
    for app in _scan_desktop_apps():
        if q in (app["name_low"], app["id"]) or q in app["name_low"] or (app["name_low"] and app["name_low"] in q):
            cmd_parts = shlex.split(app["exec"])
            if cmd_parts and (shutil.which(cmd_parts[0]) or Path(cmd_parts[0]).is_file()):
                return app["exec"]

    return None


async def _exec(args: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    if not shutil.which(args[0]):
        return 127, "", f"Утилита '{args[0]}' не установлена в системе."
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", f"Таймаут выполнения {args[0]}."
    return (
        proc.returncode or 0,
        out.decode("utf-8", errors="replace").strip(),
        err.decode("utf-8", errors="replace").strip(),
    )


async def set_volume(action: str, value: int | None = None) -> str:
    """Control PipeWire volume safely via wpctl (fallback pactl)."""
    if shutil.which("wpctl"):
        if action == "mute":
            await _exec(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
            return "Переключил беззвучный режим."
        if action == "unmute":
            await _exec(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
            return "Звук включён."
        if action == "up":
            step = max(1, min(50, value or 10))
            await _exec(["wpctl", "set-volume", "-l", "1.2", "@DEFAULT_AUDIO_SINK@", f"{step}%+"])
            return f"Увеличил громкость на {step} процентов."
        if action == "down":
            step = max(1, min(50, value or 10))
            await _exec(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{step}%-"])
            return f"Уменьшил громкость на {step} процентов."
        if action == "set" and value is not None:
            clamped = max(0, min(120, value))
            await _exec(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped}%"])
            return f"Установил громкость на {clamped} процентов."

    if shutil.which("pactl"):
        if action == "mute":
            await _exec(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
            return "Переключил беззвучный режим."
        if action == "up":
            step = max(1, min(50, value or 10))
            await _exec(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"+{step}%"])
            return f"Увеличил громкость на {step} процентов."
        if action == "down":
            step = max(1, min(50, value or 10))
            await _exec(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"-{step}%"])
            return f"Уменьшил громкость на {step} процентов."
        if action == "set" and value is not None:
            clamped = max(0, min(120, value))
            await _exec(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{clamped}%"])
            return f"Установил громкость на {clamped} процентов."

    return "Не найдены wpctl или pactl для управления звуком."


async def set_brightness(action: str, value: int | None = None) -> str:
    if not shutil.which("brightnessctl"):
        return "Утилита brightnessctl не установлена."
    if action == "up":
        step = max(5, min(50, value or 15))
        await _exec(["brightnessctl", "set", f"+{step}%"])
        return f"Увеличил яркость на {step} процентов."
    if action == "down":
        step = max(5, min(50, value or 15))
        await _exec(["brightnessctl", "set", f"{step}%-"])
        return f"Уменьшил яркость на {step} процентов."
    if action == "set" and value is not None:
        clamped = max(5, min(100, value))
        await _exec(["brightnessctl", "set", f"{clamped}%"])
        return f"Установил яркость на {clamped} процентов."
    return "Неизвестное действие яркости."


async def control_media(action: str) -> str:
    """Control media playback via playerctl or native D-Bus MPRIS (works without playerctl)."""
    mpris_map = {
        "play_pause": ("play-pause", "PlayPause", "Переключил воспроизведение."),
        "pause": ("pause", "Pause", "Поставил на паузу."),
        "play": ("play", "Play", "Возобновил воспроизведение."),
        "next": ("next", "Next", "Переключил на следующий трек."),
        "previous": ("previous", "Previous", "Вернул предыдущий трек."),
        "stop": ("stop", "Stop", "Остановил воспроизведение."),
    }
    if action not in mpris_map:
        return f"Неизвестная медиа-команда: {action}."

    pctl_cmd, dbus_method, ok_msg = mpris_map[action]
    if shutil.which("playerctl"):
        code, _, _ = await _exec(["playerctl", pctl_cmd])
        if code == 0:
            return ok_msg

    # Native D-Bus MPRIS fallback using busctl (always present on systemd/Arch)
    if shutil.which("busctl"):
        code, out, _ = await _exec(["busctl", "--user", "list", "--no-legend"])
        if code == 0:
            players = [
                line.split()[0]
                for line in out.splitlines()
                if line.startswith("org.mpris.MediaPlayer2.")
            ]
            for player in players:
                c, _, _ = await _exec(
                    [
                        "busctl",
                        "--user",
                        "call",
                        player,
                        "/org/mpris/MediaPlayer2",
                        "org.mpris.MediaPlayer2.Player",
                        dbus_method,
                    ]
                )
                if c == 0:
                    return ok_msg
            return "Активных медиаплееров не найдено."

    return "Нет доступного плеера или интерфейса MPRIS."


def _lua_quote(value: str) -> str:
    """Safely quote a string literal for Hyprland 0.56+ Lua hyprctl dispatch."""
    cleaned = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return f'"{cleaned}"'


def build_hyprland_lua_dispatch(dispatcher: str, arg: str = "") -> str | None:
    """Map standard Hyprland dispatcher names to Hyprland 0.56+ Lua hl.dsp.* calls."""
    disp = dispatcher.strip().lower()
    a = arg.strip()

    if disp == "workspace":
        return f"hl.dsp.focus({{ workspace = {_lua_quote(a or '1')} }})"
    if disp == "movetoworkspace":
        return f"hl.dsp.window.move({{ workspace = {_lua_quote(a or '1')}, follow = true }})"
    if disp == "movetoworkspacesilent":
        return f"hl.dsp.window.move({{ workspace = {_lua_quote(a or '1')}, follow = false }})"
    if disp in ("killactive", "closewindow"):
        return "hl.dsp.window.close()"
    if disp == "fullscreen":
        mode = "maximized" if a in ("1", "maximized") else "fullscreen"
        return f"hl.dsp.window.fullscreen({{ mode = {_lua_quote(mode)} }})"
    if disp == "togglefloating":
        return 'hl.dsp.window.float({ action = "toggle" })'
    if disp == "focuswindow":
        return f"hl.dsp.focus({{ window = {_lua_quote(a)} }})"
    if disp == "movefocus":
        direction = a if a in ("l", "r", "u", "d") else "r"
        return f"hl.dsp.focus({{ direction = {_lua_quote(direction)} }})"
    if disp.startswith("hl.dsp."):
        return dispatcher.strip()
    return None


async def hyprland_dispatch(dispatcher: str, arg: str = "") -> str:
    lua_expr = build_hyprland_lua_dispatch(dispatcher, arg)
    if lua_expr:
        code, out, err = await _exec(["hyprctl", "dispatch", lua_expr])
        if code == 0 and "error:" not in out.lower() and "invalid" not in out.lower():
            return f"Выполнено в Hyprland: {dispatcher} {arg}".strip()
        # Fallback for older non-Lua Hyprland versions
        legacy_args = ["hyprctl", "dispatch", dispatcher]
        if arg:
            legacy_args.append(arg)
        code2, out2, err2 = await _exec(legacy_args)
        if code2 == 0 and "error:" not in out2.lower() and "invalid" not in out2.lower():
            return f"Выполнено в Hyprland: {dispatcher} {arg}".strip()
        raise RuntimeError(f"Ошибка Hyprland: {err or out or code}")

    args = ["hyprctl", "dispatch", dispatcher]
    if arg:
        args.append(arg)
    code, out, err = await _exec(args)
    if code != 0 or "error:" in out.lower() or "invalid" in out.lower():
        raise RuntimeError(f"Ошибка Hyprland: {err or out or code}")
    return f"Выполнено в Hyprland: {dispatcher} {arg}".strip()


async def list_open_windows() -> str:
    code, out, err = await _exec(["hyprctl", "clients", "-j"])
    if code != 0:
        raise RuntimeError(f"Не удалось получить список окон: {err or code}")
    try:
        clients = json.loads(out)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Неверный JSON от hyprctl: {exc}") from exc
    lines: list[str] = []
    for c in clients:
        ws = c.get("workspace", {}).get("id", "?")
        cls = c.get("class", "")
        title = str(c.get("title", ""))[:60]
        lines.append(f"WS {ws}: [{cls}] {title}")
    return "\n".join(lines) if lines else "Открытых окон нет."


async def find_empty_workspace() -> str:
    """Return the lowest unused workspace ID (starting from 2, or 1 if none) on Hyprland."""
    code, out, _ = await _exec(["hyprctl", "workspaces", "-j"])
    used: set[int] = set()
    if code == 0 and out:
        try:
            for ws in json.loads(out):
                wid = int(ws.get("id", 0))
                if wid > 0:
                    used.add(wid)
        except Exception:
            pass
    for candidate in range(2, 11):
        if candidate not in used:
            return str(candidate)
    return str(max(used, default=1) + 1)


async def _prepare_workspace(workspace: str) -> str:
    ws = workspace.strip().lower()
    if not ws:
        return ""
    target = await find_empty_workspace() if ws in ("empty", "new", "separate", "отдельный", "новый", "свободный") else ws
    await hyprland_dispatch("workspace", target)
    await asyncio.sleep(0.12)
    return target


async def launch_detached(command: str, workspace: str = "", display_name: str = "") -> str:
    """Launch a desktop application detached from the daemon process group, optionally on a separate workspace."""
    resolved = resolve_app_command(command) or command.strip()
    parts = shlex.split(resolved)
    if not parts:
        raise RuntimeError("Пустая команда запуска.")
    binary = parts[0]
    if not shutil.which(binary) and not Path(binary).is_file():
        raise RuntimeError(f"Приложение '{command}' не найдено в системе.")
    ws_used = await _prepare_workspace(workspace) if workspace else ""
    await asyncio.create_subprocess_exec(
        *parts,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    return f"Запустил {display_name or binary}" + (f" на рабочем столе {ws_used}." if ws_used else ".")


async def open_url(url: str = "", search_query: str = "", workspace: str = "") -> str:
    """Open a website URL or web search directly in the default browser, optionally on a separate workspace."""
    raw_url = url.strip()
    query = search_query.strip()

    target = ""
    if raw_url and re.match(r"^https?://", raw_url, re.IGNORECASE) and (
        "?" in raw_url or len(urllib.parse.urlparse(raw_url).path.strip("/")) > 0
    ):
        # Full concrete URL (including already-formatted search URL) — use directly
        target = raw_url
    elif query:
        low_u = raw_url.lower()
        clean_q = re.sub(
            r"\b(?:youtube|ютуб|ютьюб|google|гугл|яндекс|yandex|wikipedia|википедия)\b",
            "",
            query,
            flags=re.IGNORECASE | re.UNICODE,
        ).strip()
        clean_q = re.sub(r"\s+", " ", clean_q) or query
        if any(k in low_u for k in ("youtube", "ютуб", "ютьюб")):
            target = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean_q)}"
        elif any(k in low_u for k in ("яндекс", "yandex")):
            target = f"https://ya.ru/search/?text={urllib.parse.quote_plus(clean_q)}"
        elif any(k in low_u for k in ("wiki", "вики")):
            target = f"https://ru.wikipedia.org/w/index.php?search={urllib.parse.quote_plus(clean_q)}"
        elif any(k in low_u for k in ("github", "гитхаб")):
            target = f"https://github.com/search?q={urllib.parse.quote_plus(clean_q)}"
        else:
            target = f"https://www.google.com/search?q={urllib.parse.quote_plus(clean_q)}"
    elif raw_url:
        low = raw_url.lower().strip(" /")
        if low in _SITE_SHORTCUTS:
            target = _SITE_SHORTCUTS[low]
        elif re.match(r"^https?://", raw_url, re.IGNORECASE):
            target = raw_url
        elif "." in raw_url and " " not in raw_url:
            target = f"https://{raw_url}"
        else:
            matched = next((u for k, u in _SITE_SHORTCUTS.items() if k in low), "")
            target = matched or f"https://www.google.com/search?q={urllib.parse.quote_plus(raw_url)}"
    else:
        target = "https://www.google.com"

    browser = shutil.which("chromium") or shutil.which("firefox") or shutil.which("xdg-open")
    if not browser:
        raise RuntimeError("Браузер не найден в системе.")

    ws_used = await _prepare_workspace(workspace) if workspace else ""
    cmd = [browser, "--new-window", target] if ws_used and Path(browser).name in ("chromium", "firefox") else [browser, target]
    await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    return f"Открыл {target}" + (f" на рабочем столе {ws_used}." if ws_used else ".")


async def open_in_editor(path: str = "", editor: str = "", workspace: str = "") -> str:
    """Open a text editor (optionally targeting a specific file or project folder)."""
    ed = editor.strip().lower()
    target = str(Path(os.path.expanduser(path.strip())).resolve()) if path.strip() else ""
    term = shutil.which("xdg-terminal-exec") or shutil.which("foot") or shutil.which("alacritty") or shutil.which("kitty")

    cmd: list[str]
    label: str
    if any(k in ed for k in ("nvim", "neovim", "неовим")):
        if not shutil.which("nvim") or not term:
            raise RuntimeError("Neovim или терминал не найдены в системе.")
        cmd = [term, "nvim", target] if target else [term, "nvim"]
        label = "Neovim"
    elif any(k in ed for k in ("vim", "вим")):
        if not shutil.which("vim") or not term:
            raise RuntimeError("Vim или терминал не найдены в системе.")
        cmd = [term, "vim", target] if target else [term, "vim"]
        label = "Vim"
    elif any(k in ed for k in ("nano", "нано")):
        if not shutil.which("nano") or not term:
            raise RuntimeError("Nano или терминал не найдены в системе.")
        cmd = [term, "nano", target] if target else [term, "nano"]
        label = "Nano"
    elif any(k in ed for k in ("libre", "writer", "word", "ворд", "документ")):
        if not shutil.which("libreoffice"):
            raise RuntimeError("LibreOffice не установлен в системе.")
        cmd = ["libreoffice", "--writer", target] if target else ["libreoffice", "--writer"]
        label = "LibreOffice Writer"
    elif any(k in ed for k in ("obsidian", "обсидиан", "заметк")):
        if not shutil.which("obsidian"):
            raise RuntimeError("Obsidian не установлен в системе.")
        cmd = ["obsidian", target] if target else ["obsidian"]
        label = "Obsidian"
    else:
        if shutil.which("code"):
            cmd = ["code", target] if target else ["code"]
            label = "VS Code"
        elif shutil.which("nvim") and term:
            cmd = [term, "nvim", target] if target else [term, "nvim"]
            label = "Neovim"
        elif shutil.which("libreoffice"):
            cmd = ["libreoffice", "--writer", target] if target else ["libreoffice", "--writer"]
            label = "LibreOffice Writer"
        else:
            raise RuntimeError("Подходящий текстовый редактор не найден в системе.")

    ws_used = await _prepare_workspace(workspace) if workspace else ""
    await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    what = f"{label} ({Path(target).name})" if target else label
    return f"Открыл {what}" + (f" на рабочем столе {ws_used}." if ws_used else ".")


async def wait_seconds(seconds: float = 1.5) -> str:
    """Pause briefly between multi-step UI/browser automation actions (0.2..8.0 s)."""
    dur = max(0.2, min(8.0, float(seconds)))
    await asyncio.sleep(dur)
    return f"Подождал {dur:.1f} сек."


# Linux /dev/uinput constants for native Wayland virtual mouse clicks, drag & scrolling
_UI_SET_EVBIT = 0x40045564
_UI_SET_KEYBIT = 0x40045565
_UI_SET_RELBIT = 0x40045566
_UI_DEV_CREATE = 0x5501
_UI_DEV_DESTROY = 0x5502
_EV_SYN = 0x00
_EV_KEY = 0x01
_EV_REL = 0x02
_SYN_REPORT = 0x00
_REL_X = 0x00
_REL_Y = 0x01
_REL_HWHEEL = 0x06
_REL_WHEEL = 0x08
_BTN_LEFT = 0x110
_BTN_RIGHT = 0x111
_BTN_MIDDLE = 0x112


class _PersistentVirtualMouse:
    """Thread-safe persistent /dev/uinput virtual mouse for instant Wayland clicks, drag, and scroll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fd: int | None = None

    def _ensure_open_locked(self) -> int:
        if self._fd is not None:
            return self._fd
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_KEY)
            fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_REL)
            for btn in (_BTN_LEFT, _BTN_RIGHT, _BTN_MIDDLE):
                fcntl.ioctl(fd, _UI_SET_KEYBIT, btn)
            for rel in (_REL_X, _REL_Y, _REL_WHEEL, _REL_HWHEEL):
                fcntl.ioctl(fd, _UI_SET_RELBIT, rel)
            name = b"jarvis-virtual-mouse".ljust(80, b"\x00")
            header = struct.pack("=80sHHHHI", name, 0x03, 0x1234, 0x5678, 1, 0)
            uidev = header + b"\x00" * (64 * 4 * 4)
            os.write(fd, uidev)
            fcntl.ioctl(fd, _UI_DEV_CREATE)
            # Let udev/libinput register the virtual input device once
            time.sleep(0.14)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        self._fd = fd
        return fd

    def _send_locked(self, fd: int, ev_type: int, code: int, val: int) -> None:
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        os.write(fd, struct.pack("=llHHi", sec, usec, ev_type, code, val))

    def _close_locked(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is not None:
            try:
                fcntl.ioctl(fd, _UI_DEV_DESTROY)
            except Exception:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def emit(
        self,
        button: int | None = None,
        clicks: int = 1,
        wheel: int = 0,
        hwheel: int = 0,
    ) -> None:
        with self._lock:
            for attempt in range(2):
                try:
                    fd = self._ensure_open_locked()
                    if button is not None:
                        for i in range(max(1, clicks)):
                            self._send_locked(fd, _EV_KEY, button, 1)
                            self._send_locked(fd, _EV_SYN, _SYN_REPORT, 0)
                            time.sleep(0.028)
                            self._send_locked(fd, _EV_KEY, button, 0)
                            self._send_locked(fd, _EV_SYN, _SYN_REPORT, 0)
                            if i + 1 < clicks:
                                time.sleep(0.055)
                    if wheel != 0:
                        steps = abs(wheel)
                        direction = 1 if wheel > 0 else -1
                        for _ in range(steps):
                            self._send_locked(fd, _EV_REL, _REL_WHEEL, direction)
                            self._send_locked(fd, _EV_SYN, _SYN_REPORT, 0)
                            time.sleep(0.022)
                    if hwheel != 0:
                        steps = abs(hwheel)
                        direction = 1 if hwheel > 0 else -1
                        for _ in range(steps):
                            self._send_locked(fd, _EV_REL, _REL_HWHEEL, direction)
                            self._send_locked(fd, _EV_SYN, _SYN_REPORT, 0)
                            time.sleep(0.022)
                    return
                except OSError:
                    self._close_locked()
                    if attempt == 1:
                        raise

    def set_button(self, button: int, pressed: bool) -> None:
        with self._lock:
            fd = self._ensure_open_locked()
            self._send_locked(fd, _EV_KEY, button, 1 if pressed else 0)
            self._send_locked(fd, _EV_SYN, _SYN_REPORT, 0)


_VIRTUAL_MOUSE = _PersistentVirtualMouse()
atexit.register(_VIRTUAL_MOUSE.close)


def close_virtual_mouse() -> None:
    """Release the persistent virtual /dev/uinput mouse cleanly on daemon shutdown."""
    _VIRTUAL_MOUSE.close()


def _uinput_emit_mouse(
    button: int | None = None,
    clicks: int = 1,
    wheel: int = 0,
    hwheel: int = 0,
) -> None:
    """Emit virtual mouse button click(s) or scroll wheel events via persistent /dev/uinput device."""
    _VIRTUAL_MOUSE.emit(button=button, clicks=clicks, wheel=wheel, hwheel=hwheel)


async def get_cursor_position() -> tuple[int, int]:
    """Return current logical (x, y) Hyprland cursor coordinates."""
    code, out, err = await _exec(["hyprctl", "cursorpos"], timeout=2.0)
    if code != 0 or not out:
        raise RuntimeError(f"Не удалось получить позицию курсора: {err or code}")
    match = re.search(r"(-?\d+)\s*,\s*(-?\d+)", out)
    if not match:
        raise RuntimeError(f"Неверный формат cursorpos: {out}")
    return int(match.group(1)), int(match.group(2))


async def move_cursor(x: int, y: int) -> str:
    """Move the Hyprland cursor to exact logical screen coordinates (x, y)."""
    lua = f"hl.dsp.cursor.move({{ x = {int(x)}, y = {int(y)} }})"
    code, out, err = await _exec(["hyprctl", "dispatch", lua])
    if code != 0 or "error:" in out.lower():
        # Legacy fallback for older Hyprland
        c2, o2, e2 = await _exec(["hyprctl", "dispatch", "movecursor", str(int(x)), str(int(y))])
        if c2 != 0 or "error:" in o2.lower():
            raise RuntimeError(f"Не удалось переместить курсор: {err or out or e2 or code}")
    return f"Курсор перемещён в ({int(x)}, {int(y)})."


async def mouse_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    amount: int = 4,
    end_x: int | None = None,
    end_y: int | None = None,
) -> str:
    """Move cursor and perform click/double/triple/right/middle click, scroll, or drag on Wayland/Hyprland."""
    act = action.strip().lower()

    if act == "move_relative":
        dx = int(x or 0)
        dy = int(y or 0)
        cx, cy = await get_cursor_position()
        nx, ny = max(0, cx + dx), max(0, cy + dy)
        await move_cursor(nx, ny)
        return f"Сдвинул курсор на ({dx}, {dy}) в ({nx}, {ny})."

    if act == "drag":
        if end_x is None or end_y is None:
            raise RuntimeError("Для перетаскивания (drag) нужны конечные координаты end_x и end_y.")
        if x is not None and y is not None:
            sx, sy = int(x), int(y)
            await move_cursor(sx, sy)
            await asyncio.sleep(0.05)
        else:
            sx, sy = await get_cursor_position()
        ex, ey = int(end_x), int(end_y)
        await asyncio.to_thread(_VIRTUAL_MOUSE.set_button, _BTN_LEFT, True)
        try:
            await asyncio.sleep(0.05)
            steps = 12
            for i in range(1, steps + 1):
                ix = int(round(sx + (ex - sx) * (i / steps)))
                iy = int(round(sy + (ey - sy) * (i / steps)))
                await move_cursor(ix, iy)
                await asyncio.sleep(0.018)
            await asyncio.sleep(0.04)
        finally:
            await asyncio.to_thread(_VIRTUAL_MOUSE.set_button, _BTN_LEFT, False)
        return f"Перетащил курсор из ({sx}, {sy}) в ({ex}, {ey})."

    if x is not None and y is not None:
        await move_cursor(int(x), int(y))
        await asyncio.sleep(0.05)

    if act in ("move", "hover"):
        if x is None or y is None:
            raise RuntimeError("Для перемещения курсора нужны координаты x и y.")
        return f"Курсор перемещён в ({int(x)}, {int(y)})."
    if act in ("click", "left_click"):
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_LEFT, 1, 0, 0)
        return "Левый клик выполнен."
    if act == "double_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_LEFT, 2, 0, 0)
        return "Двойной клик выполнен."
    if act == "triple_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_LEFT, 3, 0, 0)
        return "Тройной клик выполнен."
    if act == "right_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_RIGHT, 1, 0, 0)
        return "Правый клик выполнен."
    if act == "middle_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_MIDDLE, 1, 0, 0)
        return "Средний клик выполнен."
    if act == "scroll_up":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, max(1, min(20, int(amount))), 0)
        return "Прокрутил вверх."
    if act == "scroll_down":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, -max(1, min(20, int(amount))), 0)
        return "Прокрутил вниз."
    if act == "scroll_left":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, 0, -max(1, min(20, int(amount))))
        return "Прокрутил влево."
    if act == "scroll_right":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, 0, max(1, min(20, int(amount))))
        return "Прокрутил вправо."
    raise RuntimeError(f"Неизвестное действие мыши: {action}")


async def get_active_monitor_info() -> tuple[str, int, int, int, int]:
    """Return (name, origin_x, origin_y, logical_width, logical_height) for the focused Hyprland monitor."""
    code, out, _ = await _exec(["hyprctl", "monitors", "-j"])
    if code == 0 and out:
        try:
            mons = json.loads(out)
            focused = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
            if focused:
                name = str(focused.get("name", "")).strip()
                scale = float(focused.get("scale", 1.0)) or 1.0
                w = max(1, round(float(focused.get("width", 1920)) / scale))
                h = max(1, round(float(focused.get("height", 1080)) / scale))
                ox = int(focused.get("x", 0))
                oy = int(focused.get("y", 0))
                return name, ox, oy, w, h
        except Exception:
            pass
    return "", 0, 0, 1200, 750


async def get_active_monitor_logical_size() -> tuple[int, int, int, int]:
    """Return (origin_x, origin_y, logical_width, logical_height) for the focused Hyprland monitor."""
    _, ox, oy, w, h = await get_active_monitor_info()
    return ox, oy, w, h


async def capture_screen_jpeg() -> tuple[bytes, int, int, int, int]:
    """Capture focused monitor as JPEG bytes via grim + return logical monitor geometry."""
    if not shutil.which("grim"):
        raise RuntimeError("Утилита grim не установлена для захвата экрана.")
    mon_name, ox, oy, lw, lh = await get_active_monitor_info()
    cmd = ["grim"]
    if mon_name:
        cmd.extend(["-o", mon_name])
    cmd.extend(["-t", "jpeg", "-q", "72", "-"])
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=5.0)
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"Ошибка grim: {err.decode('utf-8', errors='replace')}")
    return out, ox, oy, lw, lh


async def _active_window_info() -> dict[str, Any]:
    code, out, _ = await _exec(["hyprctl", "activewindow", "-j"], timeout=2.0)
    if code != 0 or not out:
        return {}
    try:
        data = json.loads(out)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


async def _active_window_class() -> str:
    info = await _active_window_info()
    return str(info.get("class", "")).lower()


async def get_desktop_context() -> str:
    """Return active monitor size, cursor coordinates, active window details, and open windows."""
    mon_name, ox, oy, lw, lh = await get_active_monitor_info()
    try:
        cx, cy = await get_cursor_position()
        cursor_str = f"({cx}, {cy})"
    except Exception:
        cursor_str = "неизвестно"
    active = await _active_window_info()
    cls = str(active.get("class", "-"))
    title = str(active.get("title", "-"))[:90]
    ws = active.get("workspace", {}).get("id", "-")
    at = active.get("at") or [0, 0]
    size = active.get("size") or [0, 0]
    try:
        windows = await list_open_windows()
    except Exception:
        windows = ""
    lines = [
        f"Монитор: {mon_name or 'default'} ({lw}x{lh}, смещение {ox},{oy})",
        f"Курсор: {cursor_str}",
        f"Активное окно: [{cls}] «{title}» (WS {ws}, позиция {at[0]},{at[1]}, размер {size[0]}x{size[1]})",
    ]
    if windows:
        lines.append("Открытые окна:\n" + windows)
    return "\n".join(lines)


_WINDOW_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "браузер": ("chromium", "chrome", "firefox", "brave", "vivaldi", "zen"),
    "хром": ("chromium", "chrome"),
    "хромиум": ("chromium",),
    "фаерфокс": ("firefox",),
    "телеграм": ("telegram", "org.telegram"),
    "телега": ("telegram", "org.telegram"),
    "телеграмм": ("telegram", "org.telegram"),
    "терминал": ("foot", "alacritty", "kitty", "ghostty", "wezterm"),
    "консоль": ("foot", "alacritty", "kitty", "ghostty"),
    "код": ("code", "vscodium", "cursor"),
    "вс код": ("code",),
    "редактор": ("code", "nvim", "neovim", "obsidian", "libreoffice"),
    "файлы": ("nautilus", "thunar", "dolphin"),
    "проводник": ("nautilus", "thunar", "dolphin"),
    "обсидиан": ("obsidian",),
    "дискорд": ("discord", "vesktop"),
    "спотифай": ("spotify",),
    "стим": ("steam",),
    "джарвис": ("jarvis",),
    "ютуб": ("youtube",),
}


async def focus_window_by_query(query: str) -> str:
    """Focus an already-open Hyprland window matching app name, class, or title."""
    q = query.strip().lower()
    if not q:
        raise RuntimeError("Не указано имя окна для переключения.")
    code, out, err = await _exec(["hyprctl", "clients", "-j"], timeout=2.5)
    if code != 0 or not out:
        raise RuntimeError(f"Не удалось получить список окон: {err or code}")
    clients = json.loads(out)
    needles: list[str] = [q]
    for alias, syns in _WINDOW_QUERY_SYNONYMS.items():
        if q == alias or alias in q:
            needles.extend(syns)

    best: dict[str, Any] | None = None
    best_score = 0
    for c in clients:
        cls = str(c.get("class", "")).lower()
        title = str(c.get("title", "")).lower()
        initial = str(c.get("initialTitle", "")).lower()
        score = 0
        for n in needles:
            if not n:
                continue
            if cls == n:
                score = max(score, 100)
            elif n in cls:
                score = max(score, 80)
            elif n in title or n in initial:
                score = max(score, 60)
        if score > best_score:
            best_score = score
            best = c

    if not best:
        raise RuntimeError(f"Открытое окно «{query}» не найдено.")
    addr = str(best.get("address", "")).strip()
    ws_id = best.get("workspace", {}).get("id", "?")
    label = str(best.get("title") or best.get("class") or query)[:60]
    if addr:
        await hyprland_dispatch("focuswindow", f"address:{addr}")
    else:
        await hyprland_dispatch("focuswindow", f"class:{best.get('class', '')}")
    return f"Переключился на окно «{label}» (стол {ws_id})."


async def _set_clipboard_raw(text: str) -> bool:
    """Copy UTF-8 text to Wayland clipboard without hanging on forked wl-copy server."""
    if not shutil.which("wl-copy"):
        return False
    proc = await asyncio.create_subprocess_exec(
        "wl-copy",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.communicate(text.encode("utf-8")), timeout=2.5)
        return proc.returncode == 0
    except asyncio.TimeoutError:
        proc.kill()
        return False


async def get_clipboard(max_chars: int = 4000) -> str:
    """Read plain text currently stored in the Wayland clipboard."""
    if not shutil.which("wl-paste"):
        raise RuntimeError("Утилита wl-paste не установлена.")
    code, out, _ = await _exec(["wl-paste", "-n"], timeout=2.0)
    if code != 0 or not out:
        return "Буфер обмена пуст или не содержит текст."
    if len(out) > max_chars:
        return out[:max_chars] + f"\n... [обрезано, всего {len(out)} символов]"
    return out


async def _snapshot_clipboard_text() -> str | None:
    if not shutil.which("wl-paste"):
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "wl-paste",
            "-n",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=0.6)
        if proc.returncode == 0 and len(out) <= 65536:
            return out.decode("utf-8")
    except Exception:
        pass
    return None


async def _restore_clipboard_later(previous: str) -> None:
    try:
        await asyncio.sleep(0.35)
        await _set_clipboard_raw(previous)
    except Exception:
        pass


async def type_text(text: str, press_enter: bool = False, clear_first: bool = False) -> str:
    """Type Unicode/Russian/Latin text into the currently focused Wayland window without clobbering clipboard."""
    if not text:
        raise RuntimeError("Пустой текст для ввода.")

    win_cls = await _active_window_class()
    is_terminal = win_cls in _TERMINAL_CLASSES

    if clear_first and shutil.which("wtype"):
        if is_terminal:
            await _exec(["wtype", "-M", "ctrl", "-k", "u", "-m", "ctrl"], timeout=2.0)
        else:
            await _exec(["wtype", "-M", "ctrl", "-k", "a", "-m", "ctrl"], timeout=2.0)
            await asyncio.sleep(0.04)
            await _exec(["wtype", "-k", "BackSpace"], timeout=2.0)
        await asyncio.sleep(0.04)

    # Clipboard + Ctrl+V (or Ctrl+Shift+V in terminals) works reliably for Cyrillic & Latin on Wayland
    if shutil.which("wl-copy") and shutil.which("wtype"):
        prev_clip = await _snapshot_clipboard_text()
        copied = await _set_clipboard_raw(text)
        if copied:
            await asyncio.sleep(0.06)
            if is_terminal:
                paste_cmd = ["wtype", "-M", "ctrl", "-M", "shift", "-k", "v", "-m", "shift", "-m", "ctrl"]
            else:
                paste_cmd = ["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"]
            code, _, err = await _exec(paste_cmd, timeout=3.0)
            if code != 0:
                raise RuntimeError(f"Ошибка вставки текста: {err or code}")
            if press_enter:
                await asyncio.sleep(0.08)
                await _exec(["wtype", "-k", "Return"], timeout=2.0)
            if prev_clip is not None and prev_clip != text:
                asyncio.create_task(_restore_clipboard_later(prev_clip))
            return f"Ввёл текст: {text[:80]}"

    if shutil.which("wtype"):
        cmd = ["wtype", "--", text]
        code, _, err = await _exec(cmd, timeout=4.0)
        if code != 0:
            raise RuntimeError(f"Ошибка wtype: {err or code}")
        if press_enter:
            await asyncio.sleep(0.06)
            await _exec(["wtype", "-k", "Return"], timeout=2.0)
        return f"Ввёл текст: {text[:80]}"

    raise RuntimeError("Утилита wtype не установлена для ввода текста.")


async def press_keys(keys: str, repeat: int = 1) -> str:
    """Send a keyboard key, shortcut, or comma-separated sequence (e.g. 'ctrl+l, backspace')."""
    if not shutil.which("wtype"):
        raise RuntimeError("Утилита wtype не установлена.")
    raw_seq = keys.strip().lower()
    if not raw_seq:
        raise RuntimeError("Не указаны клавиши.")

    key_aliases = {
        "enter": "Return",
        "return": "Return",
        "энтер": "Return",
        "ввод": "Return",
        "esc": "Escape",
        "escape": "Escape",
        "эскейп": "Escape",
        "tab": "Tab",
        "таб": "Tab",
        "space": "space",
        "пробел": "space",
        "backspace": "BackSpace",
        "бэкспейс": "BackSpace",
        "delete": "Delete",
        "del": "Delete",
        "insert": "Insert",
        "home": "Home",
        "end": "End",
        "pageup": "Prior",
        "page_up": "Prior",
        "pgup": "Prior",
        "pagedown": "Next",
        "page_down": "Next",
        "pgdn": "Next",
        "print": "Print",
        "up": "Up",
        "вверх": "Up",
        "down": "Down",
        "вниз": "Down",
        "left": "Left",
        "влево": "Left",
        "right": "Right",
        "вправо": "Right",
        **{f"f{n}": f"F{n}" for n in range(1, 13)},
    }
    mod_aliases = {
        "ctrl": "ctrl",
        "control": "ctrl",
        "shift": "shift",
        "alt": "alt",
        "super": "logo",
        "win": "logo",
        "meta": "logo",
        "logo": "logo",
    }

    combos = [c.strip() for c in raw_seq.split(",") if c.strip()]
    times = max(1, min(20, int(repeat or 1)))

    for _ in range(times):
        for combo in combos:
            parts = [p.strip() for p in re.split(r"[+\s]+", combo) if p.strip()]
            mods: list[str] = []
            main_key = ""
            for p in parts:
                if p in mod_aliases:
                    mods.append(mod_aliases[p])
                else:
                    main_key = key_aliases.get(p, p)

            if not main_key:
                raise RuntimeError(f"Нераспознанная клавиша: {combo}")

            cmd = ["wtype"]
            for m in mods:
                cmd.extend(["-M", m])
            cmd.extend(["-k", main_key])
            for m in reversed(mods):
                cmd.extend(["-m", m])

            code, _, err = await _exec(cmd, timeout=3.0)
            if code != 0:
                raise RuntimeError(f"Ошибка нажатия {combo}: {err or code}")
            if len(combos) > 1 or times > 1:
                await asyncio.sleep(0.05)

    return f"Нажал {keys}" + (f" ({times} раз)." if times > 1 else ".")


async def control_network(action: str, target: str = "") -> str:
    """Inspect or control Wi-Fi / network connections via NetworkManager (nmcli)."""
    if not shutil.which("nmcli"):
        raise RuntimeError("Утилита nmcli не установлена.")
    act = action.strip().lower()
    if act == "status":
        _, radio, _ = await _exec(["nmcli", "radio", "wifi"], timeout=3.0)
        _, active, _ = await _exec(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"], timeout=3.0)
        conns = ", ".join(line.split(":")[0] for line in active.splitlines() if line.strip()) or "нет активных подключений"
        return f"Wi-Fi: {radio or 'неизвестно'}. Активные сети: {conns}."
    if act == "list":
        code, out, err = await _exec(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list"], timeout=6.0)
        if code != 0:
            raise RuntimeError(f"Ошибка сканирования Wi-Fi: {err or code}")
        rows = [line for line in out.splitlines() if line.strip() and not line.startswith("::")]
        return "Доступные сети Wi-Fi:\n" + "\n".join(rows[:10]) if rows else "Сети Wi-Fi не найдены."
    if act == "wifi_on":
        code, _, err = await _exec(["nmcli", "radio", "wifi", "on"], timeout=4.0)
        if code != 0:
            raise RuntimeError(f"Не удалось включить Wi-Fi: {err or code}")
        return "Wi-Fi включён."
    if act == "wifi_off":
        code, _, err = await _exec(["nmcli", "radio", "wifi", "off"], timeout=4.0)
        if code != 0:
            raise RuntimeError(f"Не удалось выключить Wi-Fi: {err or code}")
        return "Wi-Fi выключен."
    if act == "connect":
        ssid = target.strip()
        if not ssid:
            raise RuntimeError("Укажите название сети Wi-Fi для подключения.")
        code, out, err = await _exec(["nmcli", "dev", "wifi", "connect", ssid], timeout=12.0)
        if code != 0:
            raise RuntimeError(f"Не удалось подключиться к {ssid}: {err or out or code}")
        return f"Подключил к сети Wi-Fi «{ssid}»."
    if act == "disconnect":
        _, devs, _ = await _exec(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "dev"], timeout=3.0)
        wifi_dev = next(
            (line.split(":")[0] for line in devs.splitlines() if ":wifi:connected" in line),
            "",
        )
        if not wifi_dev:
            return "Активное Wi-Fi подключение не найдено."
        code, _, err = await _exec(["nmcli", "dev", "disconnect", wifi_dev], timeout=5.0)
        if code != 0:
            raise RuntimeError(f"Не удалось отключить Wi-Fi: {err or code}")
        return f"Отключил Wi-Fi на интерфейсе {wifi_dev}."
    raise RuntimeError(f"Неизвестное действие сети: {action}")


async def control_bluetooth(action: str, target: str = "") -> str:
    """Inspect or control Bluetooth adapter and paired devices via bluetoothctl."""
    if not shutil.which("bluetoothctl"):
        raise RuntimeError("Утилита bluetoothctl не установлена.")
    act = action.strip().lower()
    if act == "status":
        _, show, _ = await _exec(["bluetoothctl", "show"], timeout=3.0)
        powered = "включён" if "Powered: yes" in show else "выключен"
        _, conn, _ = await _exec(["bluetoothctl", "devices", "Connected"], timeout=3.0)
        names = [line.split(maxsplit=2)[2] for line in conn.splitlines() if len(line.split(maxsplit=2)) == 3]
        dev_str = ", ".join(names) if names else "нет подключённых устройств"
        return f"Bluetooth {powered}. Подключено: {dev_str}."
    if act == "devices":
        _, out, _ = await _exec(["bluetoothctl", "devices", "Paired"], timeout=3.0)
        return out or "Сопряжённых Bluetooth-устройств нет."
    if act == "on":
        code, _, err = await _exec(["bluetoothctl", "power", "on"], timeout=4.0)
        if code != 0:
            raise RuntimeError(f"Не удалось включить Bluetooth: {err or code}")
        return "Bluetooth включён."
    if act == "off":
        code, _, err = await _exec(["bluetoothctl", "power", "off"], timeout=4.0)
        if code != 0:
            raise RuntimeError(f"Не удалось выключить Bluetooth: {err or code}")
        return "Bluetooth выключен."
    if act in ("connect", "disconnect"):
        q = target.strip().lower()
        if not q:
            raise RuntimeError("Укажите имя или MAC-адрес Bluetooth-устройства.")
        mac = target.strip()
        if not re.fullmatch(r"([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", mac):
            _, out, _ = await _exec(["bluetoothctl", "devices"], timeout=3.0)
            matched_mac = ""
            matched_name = ""
            for line in out.splitlines():
                parts = line.split(maxsplit=2)
                if len(parts) == 3 and q in parts[2].lower():
                    matched_mac, matched_name = parts[1], parts[2]
                    break
            if not matched_mac:
                raise RuntimeError(f"Устройство Bluetooth «{target}» не найдено среди известных.")
            mac = matched_mac
            label = matched_name
        else:
            label = mac
        code, out, err = await _exec(["bluetoothctl", act, mac], timeout=10.0)
        if code != 0:
            raise RuntimeError(f"Ошибка Bluetooth {act}: {err or out or code}")
        verb = "Подключил" if act == "connect" else "Отключил"
        return f"{verb} Bluetooth-устройство «{label}»."
    raise RuntimeError(f"Неизвестное действие Bluetooth: {action}")


async def toggle_nightlight() -> str:
    """Toggle Omarchy night light (blue light filter)."""
    if shutil.which("omarchy"):
        code, out, err = await _exec(["omarchy", "toggle", "nightlight"], timeout=4.0)
        if code == 0:
            return out or "Переключил ночной свет экрана."
        raise RuntimeError(f"Ошибка переключения ночного света: {err or out or code}")
    if shutil.which("omarchy-toggle-nightlight"):
        code, out, err = await _exec(["omarchy-toggle-nightlight"], timeout=4.0)
        if code == 0:
            return out or "Переключил ночной свет экрана."
        raise RuntimeError(f"Ошибка переключения ночного света: {err or out or code}")
    raise RuntimeError("Команда omarchy toggle nightlight не найдена.")


async def take_screenshot(filename: str = "") -> str:
    """Capture a screenshot of the focused monitor into ~/Pictures/Screenshots."""
    if not shutil.which("grim"):
        raise RuntimeError("Утилита grim не установлена.")
    out_dir = Path.home() / "Pictures" / "Screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ._-]", "_", filename.strip()) if filename.strip() else ""
    if not safe_name:
        safe_name = f"jarvis-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.png"
    elif not safe_name.lower().endswith(".png"):
        safe_name += ".png"
    dest = out_dir / safe_name
    mon_name, _, _, _, _ = await get_active_monitor_info()
    cmd = ["grim", "-o", mon_name, str(dest)] if mon_name else ["grim", str(dest)]
    code, _, err = await _exec(cmd, timeout=5.0)
    if code != 0:
        raise RuntimeError(f"Ошибка скриншота: {err or code}")
    return f"Снимок экрана сохранён в {dest}."


async def send_desktop_notification(
    title: str,
    body: str,
    urgency: str = "normal",
    enabled: bool = True,
) -> None:
    if not enabled or not shutil.which("notify-send"):
        return
    await _exec(
        [
            "notify-send",
            "-a",
            "J.A.R.V.I.S.",
            "-u",
            urgency,
            "-t",
            "4500",
            title,
            body[:240],
        ],
        timeout=2.0,
    )


async def system_power_action(action: str) -> str:
    if action == "lock":
        for cmd in (["hyprlock"], ["omarchy-lock-screen"], ["loginctl", "lock-session"]):
            if shutil.which(cmd[0]):
                await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    start_new_session=True,
                )
                return "Экран заблокирован."
        return "Не найдена утилита блокировки экрана."
    if action == "sleep":
        code, _, err = await _exec(["systemctl", "suspend"])
        return "Перевожу ноутбук в спящий режим." if code == 0 else f"Ошибка сна: {err}"
    if action == "reboot":
        code, _, err = await _exec(["systemctl", "reboot"])
        return "Перезагружаю систему." if code == 0 else f"Ошибка перезагрузки: {err}"
    if action == "shutdown":
        code, _, err = await _exec(["systemctl", "poweroff"])
        return "Выключаю компьютер." if code == 0 else f"Ошибка выключения: {err}"
    return f"Неизвестное действие питания: {action}."


async def copy_to_clipboard(text: str) -> str:
    if not shutil.which("wl-copy"):
        return "Утилита wl-copy не найдена."
    ok = await _set_clipboard_raw(text)
    return "Скопировано в буфер обмена." if ok else "Не удалось записать в буфер обмена."
