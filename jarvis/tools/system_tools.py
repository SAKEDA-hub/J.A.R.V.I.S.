"""Omarchy Linux (Hyprland + PipeWire + MPRIS D-Bus) system control tools."""

from __future__ import annotations

import asyncio
import shlex
import shutil
from typing import Any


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


async def hyprland_dispatch(dispatcher: str, arg: str = "") -> str:
    args = ["hyprctl", "dispatch", dispatcher]
    if arg:
        args.append(arg)
    code, out, err = await _exec(args)
    if code != 0:
        return f"Ошибка Hyprland: {err or out or code}"
    return "Выполнено в Hyprland."


async def launch_detached(command: str, display_name: str = "") -> str:
    """Launch a desktop application detached from the daemon process group."""
    parts = shlex.split(command)
    if not parts:
        return "Пустая команда запуска."
    binary = parts[0]
    if not shutil.which(binary):
        return f"Приложение '{binary}' не найдено в системе."
    await asyncio.create_subprocess_exec(
        *parts,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    return f"Запустил {display_name or binary}."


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
