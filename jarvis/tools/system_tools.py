"""Omarchy Linux (Hyprland + PipeWire + MPRIS D-Bus) system control tools."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shlex
import shutil
import struct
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
    "редактор": ["code"],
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
    if query:
        low_u = raw_url.lower()
        if any(k in low_u for k in ("youtube", "ютуб", "ютьюб")):
            target = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
        else:
            target = f"https://www.google.com/search?q={urllib.parse.quote_plus(query)}"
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


# Linux /dev/uinput constants for native Wayland virtual mouse clicks & scrolling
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
_REL_WHEEL = 0x08
_BTN_LEFT = 0x110
_BTN_RIGHT = 0x111
_BTN_MIDDLE = 0x112


def _uinput_emit_mouse(button: int | None = None, clicks: int = 1, wheel: int = 0) -> None:
    """Emit virtual mouse button click(s) or scroll wheel events via /dev/uinput."""
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_KEY)
        fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_REL)
        for btn in (_BTN_LEFT, _BTN_RIGHT, _BTN_MIDDLE):
            fcntl.ioctl(fd, _UI_SET_KEYBIT, btn)
        for rel in (_REL_X, _REL_Y, _REL_WHEEL):
            fcntl.ioctl(fd, _UI_SET_RELBIT, rel)

        # struct uinput_user_dev: name[80], id(4xH), ff_effects_max(I), absmax/min/fuzz/flat (4x64xi)
        name = b"jarvis-virtual-mouse".ljust(80, b"\x00")
        header = struct.pack("=80sHHHHI", name, 0x03, 0x1234, 0x5678, 1, 0)
        uidev = header + b"\x00" * (64 * 4 * 4)
        os.write(fd, uidev)
        fcntl.ioctl(fd, _UI_DEV_CREATE)
        time.sleep(0.08)

        def _send(ev_type: int, code: int, val: int) -> None:
            now = time.time()
            sec = int(now)
            usec = int((now - sec) * 1_000_000)
            os.write(fd, struct.pack("=llHHi", sec, usec, ev_type, code, val))

        if button is not None:
            for i in range(max(1, clicks)):
                _send(_EV_KEY, button, 1)
                _send(_EV_SYN, _SYN_REPORT, 0)
                time.sleep(0.03)
                _send(_EV_KEY, button, 0)
                _send(_EV_SYN, _SYN_REPORT, 0)
                if i + 1 < clicks:
                    time.sleep(0.06)
        if wheel != 0:
            steps = abs(wheel)
            direction = 1 if wheel > 0 else -1
            for _ in range(steps):
                _send(_EV_REL, _REL_WHEEL, direction)
                _send(_EV_SYN, _SYN_REPORT, 0)
                time.sleep(0.025)
        time.sleep(0.04)
    finally:
        try:
            fcntl.ioctl(fd, _UI_DEV_DESTROY)
        except Exception:
            pass
        os.close(fd)


async def move_cursor(x: int, y: int) -> str:
    """Move the Hyprland cursor to exact logical screen coordinates (x, y)."""
    lua = f"hl.dsp.cursor.move({{ x = {int(x)}, y = {int(y)} }})"
    code, out, err = await _exec(["hyprctl", "dispatch", lua])
    if code != 0 or "error:" in out.lower():
        raise RuntimeError(f"Не удалось переместить курсор: {err or out or code}")
    return f"Курсор перемещён в ({int(x)}, {int(y)})."


async def mouse_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    amount: int = 3,
) -> str:
    """Move mouse cursor and perform click/double-click/right-click/scroll on Wayland/Hyprland."""
    act = action.strip().lower()
    if x is not None and y is not None:
        await move_cursor(int(x), int(y))
        await asyncio.sleep(0.06)

    if act == "move":
        if x is None or y is None:
            raise RuntimeError("Для перемещения курсора нужны координаты x и y.")
        return f"Курсор перемещён в ({int(x)}, {int(y)})."
    if act in ("click", "left_click"):
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_LEFT, 1, 0)
        return "Левый клик выполнен."
    if act == "double_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_LEFT, 2, 0)
        return "Двойной клик выполнен."
    if act == "right_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_RIGHT, 1, 0)
        return "Правый клик выполнен."
    if act == "middle_click":
        await asyncio.to_thread(_uinput_emit_mouse, _BTN_MIDDLE, 1, 0)
        return "Средний клик выполнен."
    if act == "scroll_up":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, max(1, min(15, int(amount))))
        return "Прокрутил вверх."
    if act == "scroll_down":
        await asyncio.to_thread(_uinput_emit_mouse, None, 0, -max(1, min(15, int(amount))))
        return "Прокрутил вниз."
    raise RuntimeError(f"Неизвестное действие мыши: {action}")


async def get_active_monitor_logical_size() -> tuple[int, int, int, int]:
    """Return (origin_x, origin_y, logical_width, logical_height) for the focused Hyprland monitor."""
    code, out, _ = await _exec(["hyprctl", "monitors", "-j"])
    if code == 0 and out:
        try:
            mons = json.loads(out)
            focused = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
            if focused:
                scale = float(focused.get("scale", 1.0)) or 1.0
                w = max(1, round(float(focused.get("width", 1920)) / scale))
                h = max(1, round(float(focused.get("height", 1080)) / scale))
                ox = int(focused.get("x", 0))
                oy = int(focused.get("y", 0))
                return ox, oy, w, h
        except Exception:
            pass
    return 0, 0, 1200, 750


async def capture_screen_jpeg() -> tuple[bytes, int, int, int, int]:
    """Capture current screen as JPEG bytes via grim + return logical monitor geometry."""
    if not shutil.which("grim"):
        raise RuntimeError("Утилита grim не установлена для захвата экрана.")
    ox, oy, lw, lh = await get_active_monitor_logical_size()
    proc = await asyncio.create_subprocess_exec(
        "grim",
        "-t",
        "jpeg",
        "-q",
        "72",
        "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=5.0)
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"Ошибка grim: {err.decode('utf-8', errors='replace')}")
    return out, ox, oy, lw, lh


async def _active_window_class() -> str:
    code, out, _ = await _exec(["hyprctl", "activewindow", "-j"], timeout=2.0)
    if code != 0 or not out:
        return ""
    try:
        return str(json.loads(out).get("class", "")).lower()
    except Exception:
        return ""


async def type_text(text: str, press_enter: bool = False) -> str:
    """Type Unicode/Russian/Latin text into the currently focused Wayland window."""
    if not text:
        raise RuntimeError("Пустой текст для ввода.")

    # Clipboard + Ctrl+V (or Ctrl+Shift+V in terminals) works reliably for Cyrillic & Latin on Wayland
    if shutil.which("wl-copy") and shutil.which("wtype"):
        proc = await asyncio.create_subprocess_exec(
            "wl-copy",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(text.encode("utf-8")), timeout=3.0)
        await asyncio.sleep(0.06)
        win_cls = await _active_window_class()
        if win_cls in _TERMINAL_CLASSES:
            paste_cmd = ["wtype", "-M", "ctrl", "-M", "shift", "-k", "v", "-m", "shift", "-m", "ctrl"]
        else:
            paste_cmd = ["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"]
        code, _, err = await _exec(paste_cmd, timeout=3.0)
        if code != 0:
            raise RuntimeError(f"Ошибка вставки текста: {err or code}")
        if press_enter:
            await asyncio.sleep(0.08)
            await _exec(["wtype", "-k", "Return"], timeout=2.0)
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


async def press_keys(keys: str) -> str:
    """Send a keyboard key or shortcut (e.g. 'enter', 'ctrl+c', 'ctrl+t', 'escape')."""
    if not shutil.which("wtype"):
        raise RuntimeError("Утилита wtype не установлена.")
    raw = keys.strip().lower()
    if not raw:
        raise RuntimeError("Не указаны клавиши.")

    key_aliases = {
        "enter": "Return",
        "return": "Return",
        "esc": "Escape",
        "escape": "Escape",
        "tab": "Tab",
        "space": "space",
        "backspace": "BackSpace",
        "delete": "Delete",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
    }
    mod_aliases = {
        "ctrl": "ctrl",
        "control": "ctrl",
        "shift": "shift",
        "alt": "alt",
        "super": "logo",
        "win": "logo",
        "meta": "logo",
    }

    parts = [p.strip() for p in re.split(r"[+\s]+", raw) if p.strip()]
    mods: list[str] = []
    main_key = ""
    for p in parts:
        if p in mod_aliases:
            mods.append(mod_aliases[p])
        else:
            main_key = key_aliases.get(p, p)

    if not main_key:
        raise RuntimeError(f"Нераспознанная клавиша: {keys}")

    cmd = ["wtype"]
    for m in mods:
        cmd.extend(["-M", m])
    cmd.extend(["-k", main_key])
    for m in reversed(mods):
        cmd.extend(["-m", m])

    code, _, err = await _exec(cmd, timeout=3.0)
    if code != 0:
        raise RuntimeError(f"Ошибка нажатия {keys}: {err or code}")
    return f"Нажал {keys}."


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
    proc = await asyncio.create_subprocess_exec(
        "wl-copy",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.communicate(text.encode("utf-8"))
    return "Скопировано в буфер обмена."
