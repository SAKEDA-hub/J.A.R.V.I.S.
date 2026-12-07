#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# J.A.R.V.I.S. Isolated Installer for Omarchy Linux
# - Strictly isolated inside this repository folder + local .venv
# - NEVER uses --break-system-packages or sudo
# - NEVER modifies your Omarchy / Hyprland / Waybar / PipeWire configs
# ==============================================================================

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

echo "[1/4] Создаю изолированное окружение Python (.venv)..."
if [[ ! -d "$ROOT/.venv" ]]; then
    python3 -m venv "$ROOT/.venv"
fi

echo "[2/4] Устанавливаю Python-зависимости строго в .venv..."
"$ROOT/.venv/bin/pip" install --upgrade pip
"$ROOT/.venv/bin/pip" install -r "$ROOT/requirements.txt"
"$ROOT/.venv/bin/python" -c "import pathlib, site; p = pathlib.Path(site.getsitepackages()[0]) / 'jarvis_assistant.pth'; p.write_text('$ROOT\n', encoding='utf-8')"

if [[ "${1:-}" == "--with-local-stt" ]]; then
    echo "[2b] Устанавливаю локальный faster-whisper (0 токенов STT)..."
    "$ROOT/.venv/bin/pip" install faster-whisper
fi

echo "[3/4] Компилирую нативное Qt6 Quick приложение (jarvis-ui)..."
chmod +x "$ROOT/ui/bin/build" "$ROOT/scripts/jarvis" "$ROOT/scripts/jarvis-ctl" "$ROOT/scripts/uninstall.sh"
"$ROOT/ui/bin/build"

echo "[4/4] Проверяю локальный .env..."
if [[ ! -f "$ROOT/.env" ]]; then
    cp "$ROOT/.env.example" "$ROOT/.env"
    chmod 600 "$ROOT/.env"
fi

echo ""
echo "Готово! J.A.R.V.I.S. установлен строго внутри: $ROOT"
echo "Запуск:  $ROOT/scripts/jarvis"
echo "Совет:   API-ключи можно вписать прямо внутри окна J.A.R.V.I.S. Studio -> «ИИ и Голос»."
