#!/usr/bin/env bash
set -euo pipefail

SRC="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
TARGET="${1:-$HOME/.config/omarchy/plugins/io.github.ofa14-prog.dynamic-island}"
JARVIS_ROOT="${JARVIS_ROOT:-$(CDPATH= cd -- "$SRC/../.." && pwd)}"

if [[ ! -d "$TARGET" ]]; then
    echo "Ошибка: папка плагина не найдена: $TARGET" >&2
    echo "Сначала установите omarchy-dynamic-island." >&2
    exit 1
fi

for rel in \
    Island.qml \
    components/qmldir \
    components/JarvisReactor.qml \
    pages/Bubble.qml \
    pages/CompactView.qml \
    pages/TabStrip.qml \
    pages/JarvisPage.qml; do
    mkdir -p "$TARGET/$(dirname "$rel")"
    cp "$SRC/$rel" "$TARGET/$rel"
done

mkdir -p "$TARGET/services"
sed "s|__JARVIS_ROOT__|$JARVIS_ROOT|g" \
    "$SRC/services/JarvisService.qml" > "$TARGET/services/JarvisService.qml"

echo "Интеграция J.A.R.V.I.S. скопирована в $TARGET"
echo "Путь J.A.R.V.I.S.: $JARVIS_ROOT"
