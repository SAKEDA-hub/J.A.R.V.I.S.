"""Real-time hardware and Hyprland telemetry tools for Omarchy Linux."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
from typing import Any

import psutil


async def _run_capture(args: list[str], timeout: float = 2.0) -> str:
    if not shutil.which(args[0]):
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return stdout.decode("utf-8", errors="replace").strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


async def get_volume_info() -> dict[str, Any]:
    out = await _run_capture(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    if not out:
        return {"percent": -1, "muted": False}
    match = re.search(r"([0-9]+\.[0-9]+)", out)
    percent = int(round(float(match.group(1)) * 100)) if match else -1
    muted = "[MUTED]" in out.upper()
    return {"percent": percent, "muted": muted}


async def get_brightness_percent() -> int:
    out = await _run_capture(["brightnessctl", "-m"])
    if not out:
        return -1
    # format: device,class,cur,percent%,max
    parts = out.split(",")
    if len(parts) >= 4 and parts[3].endswith("%"):
        try:
            return int(parts[3].rstrip("%"))
        except ValueError:
            return -1
    return -1


async def get_hyprland_context() -> dict[str, Any]:
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return {"workspace": "-", "active_window": "-"}
    ws_raw, win_raw = await asyncio.gather(
        _run_capture(["hyprctl", "-j", "activeworkspace"]),
        _run_capture(["hyprctl", "-j", "activewindow"]),
    )
    ws_name = "-"
    win_title = "-"
    try:
        if ws_raw:
            ws = json.loads(ws_raw)
            ws_name = str(ws.get("name") or ws.get("id") or "-")
    except json.JSONDecodeError:
        pass
    try:
        if win_raw:
            win = json.loads(win_raw)
            win_title = str(win.get("class") or win.get("title") or "-")
    except json.JSONDecodeError:
        pass
    return {"workspace": ws_name, "active_window": win_title[:48]}


def get_cpu_temp_c() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None
    if not temps:
        return None
    for key in ("coretemp", "k10temp", "zenpower", "acpitz", "x86_pkg_temp"):
        entries = temps.get(key)
        if entries:
            return round(float(entries[0].current), 1)
    first = next(iter(temps.values()), [])
    return round(float(first[0].current), 1) if first else None


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return str(s.getsockname()[0])
    except Exception:
        return "127.0.0.1"


async def collect_telemetry() -> dict[str, Any]:
    """Collect full system telemetry snapshot for HUD and voice summaries."""
    cpu = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    batt = psutil.sensors_battery()
    temp = get_cpu_temp_c()
    vol, bright, hypr = await asyncio.gather(
        get_volume_info(),
        get_brightness_percent(),
        get_hyprland_context(),
    )

    return {
        "cpu_percent": round(cpu, 1),
        "cpu_cores": psutil.cpu_count(logical=True) or 1,
        "ram_percent": round(mem.percent, 1),
        "ram_used_gb": round(mem.used / (1024**3), 1),
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "disk_percent": round(disk.percent, 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "battery_percent": round(batt.percent) if batt else -1,
        "battery_plugged": bool(batt.power_plugged) if batt else True,
        "temp_c": temp if temp is not None else -1,
        "volume_percent": vol["percent"],
        "volume_muted": vol["muted"],
        "brightness_percent": bright,
        "workspace": hypr["workspace"],
        "active_window": hypr["active_window"],
        "ip": get_local_ip(),
    }


def format_telemetry_speech(t: dict[str, Any], title: str = "сэр") -> str:
    parts = [
        f"Процессор загружен на {t['cpu_percent']} процентов",
        f"оперативная память — {t['ram_used_gb']} из {t['ram_total_gb']} гигабайт",
        f"на диске свободно {t['disk_free_gb']} гигабайт",
    ]
    if t.get("temp_c", -1) >= 0:
        parts.append(f"температура {t['temp_c']} градусов")
    if t.get("battery_percent", -1) >= 0:
        charge = "на зарядке" if t.get("battery_plugged") else "от батареи"
        parts.append(f"заряд {t['battery_percent']} процентов, {charge}")
    return f"Сводка по системе, {title}: " + ", ".join(parts) + "."
