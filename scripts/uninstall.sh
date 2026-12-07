#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# J.A.R.V.I.S. Clean Zero-Trace Uninstaller
# Restores Omarchy Linux to 100% original state.
# ==============================================================================

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
UNIT_FILE="$HOME/.config/systemd/user/jarvis.service"

echo "[1/3] Останавливаю Jarvis Core..."
"$ROOT/scripts/jarvis-ctl" stop >/dev/null 2>&1 || true

echo "[2/3] Удаляю пользовательские ярлыки и systemd --user сервис (если были установлены)..."
if [[ -f "$UNIT_FILE" ]]; then
    systemctl --user disable --now jarvis.service >/dev/null 2>&1 || true
    rm -f "$UNIT_FILE"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    echo "Удалён сервис: $UNIT_FILE"
fi
rm -f "$HOME/.local/share/applications/jarvis-studio.desktop"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/jarvis-studio.svg"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi

echo "[3/3] Очистка завершена."
if [[ "${1:-}" == "--purge" ]]; then
    echo "Удаляю папку проекта: $ROOT"
    rm -rf "$ROOT"
    echo "J.A.R.V.I.S. полностью удалён без следов в системе."
else
    echo "Чтобы удалить саму папку проекта без остатка, выполни:"
    echo "  rm -rf \"$ROOT\""
    echo "(Если ты вручную добавлял 2 строки хоткея в ~/.config/hypr/bindings.conf — просто удали их.)"
fi
