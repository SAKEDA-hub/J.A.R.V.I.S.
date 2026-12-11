"""Developer & information tools: projects, files, safe editing, git, shell, location, weather, web search."""

from __future__ import annotations

import asyncio
import fnmatch
import html
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".next",
        "target",
        ".idea",
    }
)

_LOCATION_CACHE: dict[str, Any] = {"ts": 0.0, "data": {}}
_LOCATION_TTL_SECONDS = 3600.0


async def run_shell_command(
    command: str,
    cwd: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    work_dir = os.path.expanduser(cwd) if cwd else os.path.expanduser("~")
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=work_dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return {
            "returncode": 124,
            "stdout": "",
            "stderr": f"Превышен таймаут ({timeout} с).",
        }
    return {
        "returncode": proc.returncode or 0,
        "stdout": stdout.decode("utf-8", errors="replace").strip()[:4000],
        "stderr": stderr.decode("utf-8", errors="replace").strip()[:2000],
    }


def read_file_safe(path: str, max_chars: int = 8000) -> str:
    target = Path(os.path.expanduser(path)).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Файл не найден: {target}")
    if target.is_dir():
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        return f"Содержимое директории {target}:\n" + "\n".join(entries[:100])
    content = target.read_text(encoding="utf-8", errors="replace")
    if len(content) > max_chars:
        return content[:max_chars] + f"\n... [обрезано, всего {len(content)} символов]"
    return content


def write_file_safe(path: str, content: str) -> str:
    target = Path(os.path.expanduser(path)).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Записано {len(content)} символов в {target}."


def edit_file_safe(
    path: str,
    new_text: str,
    *,
    old_text: str = "",
    mode: str = "replace",
) -> str:
    """Safely update an existing file via exact replace, append, or prepend (or create on append)."""
    target = Path(os.path.expanduser(path)).resolve()
    norm_mode = (mode or "replace").strip().lower()

    if norm_mode == "append":
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
        sep = "\n" if existing and not existing.endswith("\n") and not new_text.startswith("\n") else ""
        updated = existing + sep + new_text
        target.write_text(updated, encoding="utf-8")
        return f"Добавил {len(new_text)} символов в конец {target}."

    if norm_mode == "prepend":
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
        sep = "\n" if existing and not new_text.endswith("\n") else ""
        updated = new_text + sep + existing
        target.write_text(updated, encoding="utf-8")
        return f"Добавил {len(new_text)} символов в начало {target}."

    if not target.exists():
        raise FileNotFoundError(f"Файл не найден для редактирования: {target}")
    existing = target.read_text(encoding="utf-8", errors="replace")
    if not old_text:
        raise ValueError("Для mode='replace' нужно указать old_text (заменяемый фрагмент).")
    if old_text not in existing:
        raise ValueError(f"Фрагмент для замены не найден в {target}.")
    updated = existing.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return f"Обновил фрагмент в {target}."


def delete_path_safe(path: str) -> str:
    target = Path(os.path.expanduser(path)).resolve()
    if not target.exists():
        return f"Путь не существует: {target}"
    if target.is_dir():
        shutil.rmtree(target)
        return f"Папка удалена: {target}"
    target.unlink()
    return f"Файл удалён: {target}"


def _detect_project_stack(project_dir: Path) -> str:
    markers: list[str] = []
    if (project_dir / ".git").exists():
        markers.append("git")
    if (project_dir / "pyproject.toml").exists() or (project_dir / "requirements.txt").exists():
        markers.append("Python")
    if (project_dir / "package.json").exists():
        markers.append("Node/JS")
    if (project_dir / "Cargo.toml").exists():
        markers.append("Rust")
    if (project_dir / "go.mod").exists():
        markers.append("Go")
    if any(project_dir.glob("*.pro")) or (project_dir / "CMakeLists.txt").exists():
        markers.append("C++/Qt")
    if (project_dir / "Island.qml").exists() or (project_dir / "manifest.json").exists():
        markers.append("QML")
    return ", ".join(markers) if markers else "папка"


def list_projects_safe(allowed_workspaces: list[str]) -> str:
    """List user projects across configured allowed_workspaces."""
    seen: set[Path] = set()
    lines: list[str] = []

    for raw in allowed_workspaces:
        root = Path(os.path.expanduser(str(raw))).resolve()
        if not root.is_dir() or root in seen:
            continue
        seen.add(root)
        # If the workspace itself is a project (e.g. ~/jarvis-assistant), list it directly
        if (root / ".git").exists() or (root / "pyproject.toml").exists() or (root / "package.json").exists():
            lines.append(f"- {root.name}: {root} [{_detect_project_stack(root)}]")
            continue
        children = sorted(
            (p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.name.lower(),
        )
        for child in children[:40]:
            if child in seen:
                continue
            seen.add(child)
            lines.append(f"- {child.name}: {child} [{_detect_project_stack(child)}]")

    return "\n".join(lines) if lines else "Проекты в разрешённых рабочих папках не найдены."


def find_files_safe(root_dir: str, pattern: str = "*", max_results: int = 60) -> str:
    """Recursively find files matching glob/substring pattern inside a directory."""
    root = Path(os.path.expanduser(root_dir)).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Папка не найдена: {root}")
    pat = (pattern or "*").strip()
    is_glob = any(ch in pat for ch in "*?[]")
    pat_low = pat.lower()
    matches: list[str] = []

    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _IGNORED_DIRS and not d.startswith("."))
        for fname in sorted(files):
            if is_glob:
                ok = fnmatch.fnmatch(fname.lower(), pat_low)
            else:
                ok = pat_low in fname.lower()
            if ok:
                rel = os.path.relpath(os.path.join(cur, fname), root)
                matches.append(rel)
                if len(matches) >= max_results:
                    return f"Найдено (первые {max_results}) в {root}:\n" + "\n".join(matches)

    if not matches:
        return f"Файлы по запросу «{pat}» в {root} не найдены."
    return f"Файлы в {root}:\n" + "\n".join(matches)


async def git_command(repo_dir: str, subcommand: list[str]) -> str:
    target = os.path.expanduser(repo_dir)
    if not os.path.isdir(target):
        return f"Директория не найдена: {target}"
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        target,
        *subcommand,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    text = (out.decode("utf-8", errors="replace") + "\n" + err.decode("utf-8", errors="replace")).strip()
    return text[:3000] or f"git {' '.join(subcommand)} выполнен (код {proc.returncode})."


async def resolve_user_location(location_cfg: dict[str, Any] | None = None, *, force_refresh: bool = False) -> dict[str, str]:
    """Return user's city/region/district/country/timezone/coords from config + cached IP geolocation."""
    cfg = location_cfg or {}
    city = str(cfg.get("city", "")).strip()
    region = str(cfg.get("region", "")).strip()
    district = str(cfg.get("district", "")).strip()
    auto_detect = bool(cfg.get("auto_detect", True))

    detected: dict[str, str] = {}
    if auto_detect:
        now = time.time()
        cached = _LOCATION_CACHE.get("data") or {}
        if not force_refresh and cached and (now - float(_LOCATION_CACHE.get("ts", 0.0))) < _LOCATION_TTL_SECONDS:
            detected = dict(cached)
        else:
            try:
                async with httpx.AsyncClient(timeout=4.5) as client:
                    resp = await client.get("https://ipinfo.io/json")
                    if resp.status_code == 200:
                        raw = resp.json()
                        loc_pair = str(raw.get("loc", "")).split(",")
                        lat = loc_pair[0].strip() if len(loc_pair) == 2 else ""
                        lon = loc_pair[1].strip() if len(loc_pair) == 2 else ""
                        detected = {
                            "city": str(raw.get("city", "")).strip(),
                            "region": str(raw.get("region", "")).strip(),
                            "country": str(raw.get("country", "")).strip(),
                            "timezone": str(raw.get("timezone", "")).strip(),
                            "lat": lat,
                            "lon": lon,
                        }
                    if not detected.get("city"):
                        resp2 = await client.get(
                            "http://ip-api.com/json/?fields=status,country,regionName,city,timezone,lat,lon&lang=ru"
                        )
                        if resp2.status_code == 200:
                            r2 = resp2.json()
                            if r2.get("status") == "success":
                                detected = {
                                    "city": str(r2.get("city", "")).strip(),
                                    "region": str(r2.get("regionName", "")).strip(),
                                    "country": str(r2.get("country", "")).strip(),
                                    "timezone": str(r2.get("timezone", "")).strip(),
                                    "lat": str(r2.get("lat", "")).strip(),
                                    "lon": str(r2.get("lon", "")).strip(),
                                }
                    if detected.get("city") or detected.get("country"):
                        _LOCATION_CACHE["ts"] = now
                        _LOCATION_CACHE["data"] = dict(detected)
            except Exception:
                if cached:
                    detected = dict(cached)

    merged = {
        "city": city or detected.get("city", ""),
        "region": region or detected.get("region", ""),
        "district": district,
        "country": detected.get("country", ""),
        "timezone": detected.get("timezone", ""),
        "lat": detected.get("lat", ""),
        "lon": detected.get("lon", ""),
    }
    return merged


def format_location_label(loc: dict[str, str]) -> str:
    parts = [p for p in (loc.get("city"), loc.get("district"), loc.get("region"), loc.get("country")) if p]
    return ", ".join(parts)


async def _wikipedia_fallback(query: str) -> str:
    """Fast free Wikipedia OpenSearch + summary fallback for factual questions."""
    is_ru = bool(re.search(r"[а-яА-ЯёЁ]", query))
    lang = "ru" if is_ru else "en"
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            sr = await client.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "opensearch",
                    "search": query,
                    "limit": "3",
                    "namespace": "0",
                    "format": "json",
                },
                headers={"User-Agent": "JarvisAssistant/1.0"},
            )
            if sr.status_code != 200:
                return ""
            payload = sr.json()
            titles = payload[1] if isinstance(payload, list) and len(payload) >= 2 else []
            if not titles:
                return ""
            top_title = str(titles[0])
            sum_r = await client.get(
                f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote_plus(top_title.replace(' ', '_'))}",
                headers={"User-Agent": "JarvisAssistant/1.0"},
            )
            if sum_r.status_code == 200:
                extract = str(sum_r.json().get("extract", "")).strip()
                if extract:
                    return f"Wikipedia ({top_title}): {extract[:700]}"
    except Exception:
        return ""
    return ""


async def web_search(query: str, max_results: int = 4) -> str:
    """Lightweight web search via DuckDuckGo HTML endpoint with Wikipedia fallback (no API key required)."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) JarvisAssistant/1.0"}
    results: list[str] = []
    ddg_err = ""
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            body = resp.text
        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', body, flags=re.DOTALL)
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', body, flags=re.DOTALL)
        clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()
        for idx in range(min(max_results, len(titles))):
            t = clean(titles[idx])
            sn = clean(snippets[idx]) if idx < len(snippets) else ""
            if t:
                results.append(f"{idx + 1}. {t}: {sn}")
    except Exception as exc:
        ddg_err = str(exc)

    if results:
        return "\n".join(results)

    wiki = await _wikipedia_fallback(query)
    if wiki:
        return wiki
    if ddg_err:
        return f"Не удалось выполнить поиск в сети: {ddg_err}"
    return "По запросу ничего не найдено."


async def get_weather(city: str = "", fallback_city: str = "", lat: str = "", lon: str = "") -> str:
    """Fetch concise current weather from wttr.in (with Open-Meteo fallback) using city or user's location."""
    target = city.strip() or fallback_city.strip()
    loc = quote_plus(target) if target else ""
    url = f"https://wttr.in/{loc}?format=%l:+%C,+%t,+ветер+%w,+влажность+%h&lang=ru"
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "curl/8.0"})
            resp.raise_for_status()
            text = resp.text.strip()
            if text and "Unknown location" not in text:
                text = re.sub(r"[↑↓←→↖↗↘↙]", "", text)
                text = text.replace("km/h", "км/ч").replace("  ", " ").strip()
                return text
    except Exception:
        pass

    if lat and lon:
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m",
                    },
                )
                r.raise_for_status()
                cur = r.json().get("current") or {}
                temp = cur.get("temperature_2m")
                hum = cur.get("relative_humidity_2m")
                wind = cur.get("wind_speed_10m")
                label = target or f"{lat}, {lon}"
                return f"{label}: температура {temp}°C, ветер {wind} км/ч, влажность {hum}%."
        except Exception as exc:
            return f"Не удалось получить погоду: {exc}"

    return "Не удалось получить погоду для указанного местоположения."
