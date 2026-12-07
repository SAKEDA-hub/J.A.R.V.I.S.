"""Developer tools: workspace files, git, safe shell execution, weather, web search."""

from __future__ import annotations

import asyncio
import html
import os
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx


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


def delete_path_safe(path: str) -> str:
    target = Path(os.path.expanduser(path)).resolve()
    if not target.exists():
        return f"Путь не существует: {target}"
    if target.is_dir():
        shutil.rmtree(target)
        return f"Папка удалена: {target}"
    target.unlink()
    return f"Файл удалён: {target}"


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


async def web_search(query: str, max_results: int = 4) -> str:
    """Lightweight web search via DuckDuckGo HTML endpoint (no API key required)."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) JarvisAssistant/0.1"}
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            body = resp.text
    except Exception as exc:
        return f"Не удалось выполнить поиск в сети: {exc}"

    titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', body, flags=re.DOTALL)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', body, flags=re.DOTALL)
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()

    results = []
    for idx in range(min(max_results, len(titles))):
        t = clean(titles[idx])
        sn = clean(snippets[idx]) if idx < len(snippets) else ""
        results.append(f"{idx + 1}. {t}: {sn}")

    return "\n".join(results) if results else "По запросу ничего не найдено."


async def get_weather(city: str = "") -> str:
    """Fetch concise current weather from wttr.in."""
    loc = quote_plus(city.strip()) if city.strip() else ""
    url = f"https://wttr.in/{loc}?format=%l:+%C,+%t,+ветер+%w,+влажность+%h&lang=ru"
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "curl/8.0"})
            resp.raise_for_status()
            return resp.text.strip()
    except Exception as exc:
        return f"Не удалось получить погоду: {exc}"
