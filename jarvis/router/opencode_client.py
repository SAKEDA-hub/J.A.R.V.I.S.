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

    # With no explicit project, keep coding work in the J.A.R.V.I.S. checkout
    # when it is already inside the user's allow-list. Never default to a broad
    # parent such as ~/Documents if the application checkout is an allowed repo.
    candidates = (
        [Path(os.path.expanduser(configured)).resolve()]
        if configured
        else [cfg.root, *allowed]
    )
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


def _sandbox_opencode(
    cfg: ConfigManager,
    args: list[str],
    env: dict[str, str],
    workspace: Path,
    agent: str,
) -> tuple[list[str], dict[str, str], Path, tuple[int, ...]]:
    """Constrain the coding agent to its project using a Linux bubblewrap namespace."""
    if agent != "jarvis":
        return args, env, workspace, ()

    mode = str(cfg.config.get("sandbox", {}).get("opencode_mode", "bubblewrap")).lower()
    if mode == "off":
        return args, env, workspace, ()
    if mode != "bubblewrap":
        raise RuntimeError("sandbox.opencode_mode должен быть `bubblewrap` или `off`.")

    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise RuntimeError(
            "Для безопасного запуска OpenCode нужен bubblewrap (`bwrap`). "
            "Установите его или явно задайте sandbox.opencode_mode: off."
        )

    app_root = cfg.root.resolve()
    project_root = workspace.resolve()
    executable = Path(args[0]).resolve()
    original_home = Path.home().resolve()
    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME") or original_home / ".local/share")
    if not xdg_data_home.is_absolute():
        xdg_data_home = original_home / ".local/share"
    auth_file = xdg_data_home / "opencode" / "auth.json"

    command = list(args)
    command[0] = "/tmp/jarvis-tools/opencode"
    wrapped = [
        bwrap,
        "--die-with-parent",
        "--unshare-user",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--new-session",
        "--ro-bind", "/", "/",
        # The selected project is the only host directory mounted writable.
        "--tmpfs", "/workspace",
        "--bind", str(project_root), "/workspace",
        # J.A.R.V.I.S. policies and agent instructions are available read-only.
        "--tmpfs", "/jarvis-app",
        "--ro-bind", str(app_root), "/jarvis-app",
        "--tmpfs", "/tmp",
        "--dir", "/tmp/jarvis-tools",
        "--ro-bind", str(executable), "/tmp/jarvis-tools/opencode",
        "--dir", "/tmp/jarvis-home",
        "--dir", "/tmp/jarvis-home/.config",
        "--dir", "/tmp/jarvis-home/.local",
        "--dir", "/tmp/jarvis-home/.local/share",
        "--dir", "/tmp/jarvis-home/.local/share/opencode",
        "--dir", "/tmp/jarvis-home/.cache",
    ]
    pass_fds: tuple[int, ...] = ()
    if auth_file.is_file():
        auth_fd = os.open(auth_file, os.O_RDONLY)
        pass_fds = (auth_fd,)
        wrapped.extend([
            "--perms", "0400",
            "--ro-bind-data", str(auth_fd), "/tmp/jarvis-home/.local/share/opencode/auth.json",
        ])

    # Hide user files, mounted drives, and desktop IPC sockets from the coding agent.
    wrapped.extend([
        "--tmpfs", "/home",
        "--tmpfs", "/mnt",
        "--tmpfs", "/media",
        "--tmpfs", "/root",
        "--tmpfs", "/run/user",
        "--tmpfs", "/run/media",
        "--proc", "/proc",
        "--dev", "/dev",
        "--chdir", "/workspace",
    ])

    sandbox_env = {
        "PATH": "/tmp/jarvis-tools:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/tmp/jarvis-home",
        "XDG_CONFIG_HOME": "/tmp/jarvis-home/.config",
        "XDG_DATA_HOME": "/tmp/jarvis-home/.local/share",
        "XDG_CACHE_HOME": "/tmp/jarvis-home/.cache",
        "OPENCODE_CONFIG": "/jarvis-app/opencode.jsonc",
        "OPENCODE_CONFIG_DIR": "/jarvis-app/.opencode",
        "JARVIS_ROOT": "/jarvis-app",
        "USER": "jarvis",
        "LOGNAME": "jarvis",
        "LANG": env.get("LANG", "C.UTF-8"),
        "TERM": env.get("TERM", "xterm-256color"),
    }
    # Preserve explicitly configured provider credentials when those are how the
    # local OpenCode installation authenticates instead of auth.json.
    for key in (
        "OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY",
    ):
        if env.get(key):
            sandbox_env[key] = env[key]

    wrapped.extend(["--", *command])
    return wrapped, sandbox_env, Path("/workspace"), pass_fds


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

    command, process_env, process_cwd, pass_fds = _sandbox_opencode(cfg, args, env, workspace, agent)
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(process_cwd),
            env=process_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            pass_fds=pass_fds,
        )
    finally:
        for fd in pass_fds:
            os.close(fd)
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
