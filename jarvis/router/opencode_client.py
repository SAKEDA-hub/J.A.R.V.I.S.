"""Small, shell-free adapter for the OpenCode CLI."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

from jarvis.core.config_manager import ConfigManager


def resolve_opencode_workspace(cfg: ConfigManager) -> Path:
    """Choose a configured workspace and keep it inside J.A.R.V.I.S.'s allow-list."""
    allowed_raw = cfg.permissions.get("allowed_workspaces", [])
    allowed = [Path(os.path.expanduser(str(p))).resolve() for p in allowed_raw]
    configured = str(cfg.config.get("router", {}).get("opencode_workspace", "")).strip()

    candidates = [Path(os.path.expanduser(configured)).resolve()] if configured else allowed
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if any(candidate == root or root in candidate.parents for root in allowed):
            return candidate

    if configured:
        raise RuntimeError(
            "Папка OpenCode не найдена или находится вне allowed_workspaces. "
            "Укажите проект внутри разрешённой рабочей папки."
        )
    raise RuntimeError(
        "Не найдена рабочая папка для OpenCode. Создайте папку из allowed_workspaces "
        "или укажите router.opencode_workspace в config/config.yaml."
    )


def _jarvis_browser_profile() -> Path:
    data_root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data_root / "jarvis" / "browser-profile"


async def run_opencode(
    cfg: ConfigManager,
    *,
    agent: str,
    prompt: str,
    title: str,
    model: str = "",
    timeout_seconds: float = 900.0,
) -> str:
    """Run OpenCode without a shell and return its final text output."""
    executable = shutil.which("opencode")
    if not executable:
        raise RuntimeError("OpenCode CLI не найден. Установите его и проверьте PATH.")

    # Browser-only sessions do not need the user's project workspace. Keep
    # their filesystem and shell permissions denied and run them from the app.
    workspace = cfg.root if agent == "browser_operator" else resolve_opencode_workspace(cfg)
    if agent == "browser_operator" and os.path.lexists(_jarvis_browser_profile() / "SingletonLock"):
        raise RuntimeError(
            "Сначала закройте окно «J.A.R.V.I.S. Browser», затем повторите запрос. "
            "Аккаунты и куки останутся в отдельном профиле."
        )
    # Keep a private server so this call uses J.A.R.V.I.S.'s agent config, and
    # request machine-readable output so CLI diagnostics are never spoken.
    args = [executable, "run", "--standalone", "--format", "json", "--agent", agent, "--title", title[:72]]
    if model.strip():
        args.extend(["--model", model.strip()])
    args.append(prompt)

    env = os.environ.copy()
    config_name = "opencode.browser.jsonc" if agent == "browser_operator" else "opencode.jsonc"
    env["OPENCODE_CONFIG"] = str(cfg.root / config_name)
    env["OPENCODE_CONFIG_DIR"] = str(cfg.root / ".opencode")
    env["JARVIS_ROOT"] = str(cfg.root)

    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(workspace),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.wait()
        raise RuntimeError(f"OpenCode не завершил задачу за {int(timeout_seconds)} секунд.") from exc
    except asyncio.CancelledError:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=3)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
        raise

    output = stdout.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        detail = _extract_text(output) or f"код завершения {process.returncode}"
        raise RuntimeError(f"OpenCode завершился с ошибкой: {detail}")
    reply = _extract_text(output)
    if not reply:
        raise RuntimeError("OpenCode завершил задачу без текстового ответа.")
    return reply


_ANSI_ESCAPE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def _extract_text(output: str) -> str:
    """Extract only completed assistant text from OpenCode's NDJSON output."""
    text_parts: list[str] = []
    for raw_line in output.splitlines():
        line = _ANSI_ESCAPE.sub("", raw_line).strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "text":
            continue
        part = event.get("part")
        text = part.get("text", "") if isinstance(part, dict) else event.get("text", "")
        if isinstance(text, str) and text.strip():
            text_parts.append(text.strip())
    return "\n".join(text_parts).strip()
