"""Policy evaluation engine for Whitelist / Redlist (Confirm) / Denylist + Audit Log."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from jarvis.core.config_manager import ConfigManager


class Decision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


@dataclass(frozen=True)
class SafetyVerdict:
    decision: Decision
    category: str
    reason: str
    details: str = ""


class SafetyGuard:
    """Evaluates every command, file path, and app launch against permissions.yaml."""

    SAFE_READONLY_PREFIXES: tuple[str, ...] = (
        "ls",
        "pwd",
        "whoami",
        "date",
        "uptime",
        "uname",
        "hostname",
        "timedatectl",
        "df",
        "du ",
        "free",
        "lsblk",
        "sensors",
        "ps",
        "ss ",
        "ip ",
        "stat ",
        "file ",
        "which ",
        "whereis ",
        "echo ",
        "cat ",
        "head ",
        "tail ",
        "wc ",
        "find ",
        "rg ",
        "grep ",
        "git status",
        "git log",
        "git diff",
        "git branch",
        "hyprctl ",
        "wpctl ",
        "brightnessctl ",
        "pactl ",
        "grim ",
        "nmcli radio",
        "nmcli dev",
        "nmcli connection show",
        "bluetoothctl show",
        "bluetoothctl devices",
        "pacman -Q",
        "pacman -Si",
        "omarchy version",
        "omarchy commands",
        "omarchy theme",
        "omarchy reminder",
    )

    def __init__(self, config_manager: ConfigManager, max_audit: int = 200) -> None:
        self._cfg = config_manager
        self._audit: list[dict[str, Any]] = []
        self._max_audit = max_audit

    @property
    def perms(self) -> dict[str, Any]:
        return self._cfg.permissions

    def record_audit(
        self,
        action: str,
        category: str,
        decision: str,
        outcome: str,
        details: str = "",
    ) -> dict[str, Any]:
        entry = {
            "ts": time.time(),
            "action": action,
            "category": category,
            "decision": decision,
            "outcome": outcome,
            "details": details[:400],
        }
        self._audit.append(entry)
        if len(self._audit) > self._max_audit:
            self._audit = self._audit[-self._max_audit :]
        return entry

    def get_audit_log(self, limit: int = 80) -> list[dict[str, Any]]:
        return list(self._audit[-limit:])

    def _category_decision(self, category: str, fallback: Decision = Decision.CONFIRM) -> Decision:
        raw = str(self.perms.get("categories", {}).get(category, fallback.value)).lower()
        try:
            return Decision(raw)
        except ValueError:
            return fallback

    def _expand(self, raw_path: str) -> Path:
        return Path(os.path.expanduser(raw_path)).resolve()

    def is_protected_path(self, target: str | Path) -> bool:
        resolved = self._expand(str(target))
        for raw in self.perms.get("protected_paths", []):
            prot = self._expand(raw)
            if resolved == prot or prot in resolved.parents:
                return True
        return False

    def is_in_allowed_workspace(self, target: str | Path) -> bool:
        resolved = self._expand(str(target))
        for raw in self.perms.get("allowed_workspaces", []):
            ws = self._expand(raw)
            if resolved == ws or ws in resolved.parents:
                return True
        return False

    def evaluate_category(self, category: str, details: str = "") -> SafetyVerdict:
        decision = self._category_decision(category, Decision.CONFIRM)
        reasons = {
            Decision.ALLOW: f"Категория '{category}' в Белом списке.",
            Decision.CONFIRM: f"Категория '{category}' требует повторного подтверждения.",
            Decision.DENY: f"Категория '{category}' запрещена политикой безопасности.",
        }
        return SafetyVerdict(decision=decision, category=category, reason=reasons[decision], details=details)

    def evaluate_app(self, app_query: str) -> tuple[SafetyVerdict, dict[str, Any] | None]:
        q = app_query.strip().lower()
        for app in self.perms.get("allowed_apps", []):
            aliases = [str(a).lower() for a in app.get("aliases", [])]
            names = {str(app.get("id", "")).lower(), str(app.get("name", "")).lower(), *aliases}
            if q in names or any(q and a in q for a in aliases):
                policy = str(app.get("policy", "allow")).lower()
                try:
                    dec = Decision(policy)
                except ValueError:
                    dec = Decision.CONFIRM
                return (
                    SafetyVerdict(
                        decision=dec,
                        category="app_launch",
                        reason=f"Приложение '{app.get('name')}' имеет политику '{dec.value}'.",
                        details=str(app.get("command", "")),
                    ),
                    app,
                )
        # Unlisted app requires confirmation so Jarvis never launches arbitrary binaries silently.
        return (
            SafetyVerdict(
                decision=Decision.CONFIRM,
                category="app_launch",
                reason=f"Приложение '{app_query}' отсутствует в списке разрешённых.",
                details=app_query,
            ),
            None,
        )

    def evaluate_file_op(self, op: str, target_path: str) -> SafetyVerdict:
        resolved = self._expand(target_path)
        if self.is_protected_path(resolved):
            if op == "read":
                return SafetyVerdict(
                    decision=Decision.CONFIRM,
                    category="system_config_edit",
                    reason=f"Путь {resolved} защищён системной политикой.",
                    details=str(resolved),
                )
            dec = self._category_decision("system_config_edit", Decision.DENY)
            return SafetyVerdict(
                decision=dec,
                category="system_config_edit",
                reason=f"Изменение защищённого системного пути {resolved} заблокировано.",
                details=str(resolved),
            )

        if op == "delete":
            return self.evaluate_category("file_delete", details=str(resolved))

        if op == "read":
            if self.is_in_allowed_workspace(resolved):
                return self.evaluate_category("file_read", details=str(resolved))
            return SafetyVerdict(
                decision=Decision.CONFIRM,
                category="file_read",
                reason=f"Файл {resolved} находится вне разрешённых рабочих директорий.",
                details=str(resolved),
            )

        # write / create / edit
        if self.is_in_allowed_workspace(resolved):
            return self.evaluate_category("file_write_workspace", details=str(resolved))
        return self.evaluate_category("file_write_outside", details=str(resolved))

    def evaluate_shell(self, command: str) -> SafetyVerdict:
        cmd = command.strip()
        if not cmd:
            return SafetyVerdict(Decision.DENY, "shell_general", "Пустая команда.")

        # 1. Hard denylist regex check
        for pattern in self.perms.get("deny_patterns", []):
            if re.search(pattern, cmd, flags=re.IGNORECASE):
                return SafetyVerdict(
                    decision=Decision.DENY,
                    category="shell_general",
                    reason=f"Команда заблокирована правилом безопасности ({pattern}).",
                    details=cmd,
                )

        # 2. Protected path modification check
        for raw in self.perms.get("protected_paths", []):
            expanded = str(self._expand(raw))
            if raw in cmd or expanded in cmd:
                if any(w in cmd for w in (">", "rm ", "mv ", "cp ", "sed -i", "tee ", "chmod", "chown")):
                    dec = self._category_decision("system_config_edit", Decision.DENY)
                    return SafetyVerdict(
                        decision=dec,
                        category="system_config_edit",
                        reason=f"Запрещена автоматическая правка защищённого пути ({raw}).",
                        details=cmd,
                    )

        # 3. Redlist confirmation patterns
        for pattern in self.perms.get("confirm_patterns", []):
            if re.search(pattern, cmd, flags=re.IGNORECASE):
                return SafetyVerdict(
                    decision=Decision.CONFIRM,
                    category="shell_general",
                    reason=f"Опасная команда ({pattern}) требует повторного подтверждения.",
                    details=cmd,
                )

        # 4. Safe read-only prefix check (only when no shell chaining/redirection)
        has_metachars = any(tok in cmd for tok in (";", "&&", "||", "|", "`", "$(", ">", "<"))
        if not has_metachars:
            for prefix in self.SAFE_READONLY_PREFIXES:
                if cmd == prefix.strip() or cmd.startswith(prefix):
                    return self.evaluate_category("shell_safe", details=cmd)

        # 5. Default policy for general shell commands
        strict = bool(self.perms.get("security", {}).get("strict_shell_confirm", True))
        if strict:
            return self.evaluate_category("shell_general", details=cmd)
        return SafetyVerdict(Decision.ALLOW, "shell_general", "Разрешено политикой.", details=cmd)

    @staticmethod
    def _phrase_matches(text: str, phrase: str) -> bool:
        p = phrase.strip().lower()
        if not p:
            return False
        if text == p:
            return True
        # Short single-word phrases (e.g. "да", "нет", "yes", "no") require strict word boundaries
        if len(p) <= 4 or " " not in p:
            return bool(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, flags=re.UNICODE))
        return p in text

    def matches_cancel_phrase(self, text: str) -> bool:
        low = re.sub(r"[?!.,;]+", " ", text.strip().lower())
        low = re.sub(r"\s+", " ", low).strip()
        phrases = [str(p).lower() for p in self.perms.get("security", {}).get("cancel_phrases", [])]
        return any(self._phrase_matches(low, p) for p in phrases)

    def matches_confirm_phrase(self, text: str) -> bool:
        if self.matches_cancel_phrase(text):
            return False
        low = re.sub(r"[?!.,;]+", " ", text.strip().lower())
        low = re.sub(r"\s+", " ", low).strip()
        phrases = [str(p).lower() for p in self.perms.get("security", {}).get("confirm_phrases", [])]
        return any(self._phrase_matches(low, p) for p in phrases)
