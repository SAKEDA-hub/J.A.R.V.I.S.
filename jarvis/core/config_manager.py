"""Atomic configuration, permissions, custom commands, and .env manager."""

from __future__ import annotations

import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values


PROJECT_ROOT = Path(__file__).resolve().parents[2]

SECRET_KEYS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "GROQ_API_KEY",
    "OLLAMA_BASE_URL",
    "ELEVENLABS_API_KEY",
    "ELEVENLABS_VOICE_ID",
    "OPENWEATHER_API_KEY",
)


def atomic_write_text(path: Path, content: str, mode: int | None = None) -> None:
    """Write text atomically via a sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict created by recursively merging patch into base."""
    merged = deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


class ConfigManager:
    """Manages YAML config files and local .env secrets inside the project folder."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root = (root_dir or PROJECT_ROOT).resolve()
        self.config_dir = self.root / "config"
        self.runtime_dir = self.root / "runtime"
        self.logs_dir = self.root / "logs"
        self.models_dir = self.root / "models"

        self.config_path = self.config_dir / "config.yaml"
        self.permissions_path = self.config_dir / "permissions.yaml"
        self.commands_path = self.config_dir / "commands.yaml"
        self.env_path = self.root / ".env"

        self.config: dict[str, Any] = {}
        self.permissions: dict[str, Any] = {}
        self.commands: dict[str, Any] = {}
        self.secrets: dict[str, str] = {}
        self._config_mtime_ns: int = 0

        self.reload_all()

    def reload_all(self) -> None:
        self.config = self._load_yaml(self.config_path)
        self._config_mtime_ns = self.config_path.stat().st_mtime_ns if self.config_path.exists() else 0
        self.permissions = self._load_yaml(self.permissions_path)
        self.commands = self._load_yaml(self.commands_path)
        self.secrets = self._load_env()

    @staticmethod
    def _load_yaml(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    def _load_env(self) -> dict[str, str]:
        values: dict[str, str] = {}
        if self.env_path.exists():
            parsed = dotenv_values(self.env_path)
            for k, v in parsed.items():
                if v is not None:
                    values[k] = str(v)
        for key in SECRET_KEYS:
            env_val = os.environ.get(key)
            if env_val and not values.get(key):
                values[key] = env_val
        return values

    def get_secret(self, key: str, default: str = "") -> str:
        return self.secrets.get(key, "") or os.environ.get(key, "") or default

    def masked_secrets(self) -> dict[str, dict[str, Any]]:
        """Return safe UI metadata for secrets without exposing full values."""
        result: dict[str, dict[str, Any]] = {}
        for key in SECRET_KEYS:
            val = self.get_secret(key)
            if key == "OLLAMA_BASE_URL":
                result[key] = {
                    "configured": bool(val),
                    "preview": val or "http://127.0.0.1:11434",
                    "is_secret": False,
                }
            elif val:
                tail = val[-4:] if len(val) > 6 else "***"
                result[key] = {
                    "configured": True,
                    "preview": f"••••{tail}",
                    "is_secret": True,
                }
            else:
                result[key] = {
                    "configured": False,
                    "preview": "",
                    "is_secret": True,
                }
        return result

    def save_config_patch(self, patch: dict[str, Any]) -> dict[str, Any]:
        if self.config_path.exists():
            disk_mtime = self.config_path.stat().st_mtime_ns
            if disk_mtime != self._config_mtime_ns:
                self.config = self._load_yaml(self.config_path)
        self.config = deep_merge(self.config, patch)
        self._save_yaml(self.config_path, self.config)
        self._config_mtime_ns = self.config_path.stat().st_mtime_ns if self.config_path.exists() else 0
        return deepcopy(self.config)

    def save_permissions(self, permissions: dict[str, Any]) -> dict[str, Any]:
        self.permissions = deepcopy(permissions)
        self._save_yaml(self.permissions_path, self.permissions)
        return deepcopy(self.permissions)

    def save_commands(self, commands_doc: dict[str, Any]) -> dict[str, Any]:
        self.commands = deepcopy(commands_doc)
        self._save_yaml(self.commands_path, self.commands)
        return deepcopy(self.commands)

    def update_secrets(self, updates: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Update local .env atomically with chmod 0600 (only allowed keys)."""
        current = self._load_env()
        for key, value in updates.items():
            if key not in SECRET_KEYS:
                continue
            cleaned = value.strip()
            if cleaned == "__CLEAR__":
                current.pop(key, None)
            elif cleaned:
                current[key] = cleaned

        lines = [
            "# J.A.R.V.I.S. Assistant local secrets (auto-managed, chmod 600)",
        ]
        for key in SECRET_KEYS:
            val = current.get(key, "")
            # Escape double quotes to preserve valid dotenv format.
            safe_val = val.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{key}="{safe_val}"')

        atomic_write_text(self.env_path, "\n".join(lines) + "\n", mode=0o600)
        self.secrets = self._load_env()
        return self.masked_secrets()

    @staticmethod
    def _save_yaml(path: Path, data: dict[str, Any]) -> None:
        dumped = yaml.safe_dump(
            data,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
            width=100,
        )
        atomic_write_text(path, dumped, mode=0o644)

    def resolve_path(self, raw_path: str) -> Path:
        p = Path(os.path.expandvars(os.path.expanduser(raw_path)))
        if not p.is_absolute():
            p = self.root / p
        return p.resolve()

    def ipc_socket_path(self) -> Path:
        raw_path = os.environ.get("JARVIS_IPC_SOCKET") or str(
            self.config.get("general", {}).get("ipc_socket", "runtime/jarvis.ipc")
        )
        return self.resolve_path(raw_path)

    def snapshot(self) -> dict[str, Any]:
        return {
            "project_root": str(self.root),
            "config": deepcopy(self.config),
            "permissions": deepcopy(self.permissions),
            "commands": deepcopy(self.commands),
            "secrets": self.masked_secrets(),
        }
