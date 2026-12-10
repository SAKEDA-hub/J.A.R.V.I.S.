# Omarchy Dynamic Island — J.A.R.V.I.S. Integration

Интеграция J.A.R.V.I.S. в плагин **Omarchy Dynamic Island** (`ofa14-prog/omarchy-dynamic-island`, базовый коммит `fe09021`).

## Что входит
- `services/JarvisService.qml` — реактивный мост к состоянию демона (`/run/user/$UID/jarvis-island.json` + управление через `jarvis-ctl`)
- `components/JarvisReactor.qml` — анимация колец реактора с откликом на `audioLevel`
- `pages/JarvisPage.qml` — раскрытая карточка J.A.R.V.I.S. в чёлке (статус, последний ответ, подтверждение опасных действий, PTT/Wake Word)
- `Island.qml`, `components/qmldir`, `pages/Bubble.qml`, `pages/CompactView.qml`, `pages/TabStrip.qml` — компактный вид и авто-раскрытие чёлки при пробуждении
- `upstream-diff.patch` — точный diff относительно оригинального `omarchy-dynamic-island`

## Установка
Убедитесь, что установлен плагин `io.github.ofa14-prog.dynamic-island` в `~/.config/omarchy/plugins/io.github.ofa14-prog.dynamic-island`, затем выполните:

```bash
./integrations/omarchy-dynamic-island/install.sh
```
