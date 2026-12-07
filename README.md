# J.A.R.V.I.S. — Native Voice AI Assistant & Studio for Omarchy Linux

Полностью нативный голосовой ИИ-ассистент и десктопная студия управления (**Qt6 Quick / C++17 + Python asyncio**) поверх **Omarchy Linux (Arch + Hyprland / Wayland)** — без браузера, без правки системных конфигов и со 100% изоляцией в одной папке.

## Архитектура

```text
┌────────────────────────────────────────────────────────────────────┐
│                J.A.R.V.I.S. Native Studio (Qt6 / QML)              │
│  Arc Reactor HUD • Доступы • Команды • ИИ/Голос • Задачи • Темы    │
└───────────────────────────────┬────────────────────────────────────┘
                                │ Unix IPC (runtime/jarvis.ipc)
┌───────────────────────────────▼────────────────────────────────────┐
│            Jarvis Core Daemon (Python asyncio + WebSocket)         │
│  ┌─────────────┐  ┌──────────────────┐  ┌───────────────────────┐  │
│  │ Voice I/O   │→ │  3-Tier Router   │→ │     SafetyGuard       │  │
│  │ PipeWire    │  │ L0: Local Rules  │  │ ALLOW / CONFIRM / DENY│  │
│  │ Wake + STT  │  │ L1: Fast LLM     │  │   + Security Audit    │  │
│  │ Edge/11L TTS│  │ L2: Async Heavy  │  └───────────┬───────────┘  │
│  └─────────────┘  └──────────────────┘              ▼              │
│                   Hyprland • wpctl • MPRIS • Git • Files • CLI     │
└────────────────────────────────────────────────────────────────────┘
```

## Быстрый старт

```bash
cd ~/jarvis-assistant

# 1. Установка в изолированный .venv и сборка нативного Qt6 UI
./scripts/install.sh

# (Опционально) Для 100% локального STT и Wake Word без токенов:
./scripts/install.sh --with-local-stt

# 2. Запуск Jarvis Core + нативного окна J.A.R.V.I.S. Studio
./scripts/jarvis
```

API-ключи (`GEMINI_API_KEY`, `ELEVENLABS_API_KEY` и др.) можно добавить прямо в окне **J.A.R.V.I.S. Studio → «ИИ и Голос»** (сохраняются локально в `.env` с правами `chmod 600`).

## Горячие клавиши

Внутри окна **J.A.R.V.I.S. Studio**:

| Клавиша | Действие |
|---|---|
| `Space` | Push-to-Talk (начать / остановить запись голоса) |
| `Esc` | Прервать текущую озвучку Джарвиса |
| `Ctrl+1` … `Ctrl+6` | Переключение вкладок студии |

Глобальный хоткей в Hyprland (опционально — вставь вручную из `config/hyprland-snippet.conf` в `~/.config/hypr/bindings.conf`):
- `Super + J` — Push-to-Talk
- `Super + Shift + J` — Открыть J.A.R.V.I.S. Studio

## Безопасность и полная обратимость для Omarchy Linux

- Всё живёт строго в `~/jarvis-assistant` + `.venv`. Глобальный Python и системные dotfiles Omarchy **не изменяются**.
- Автозапуск — только опциональный пользовательский `systemd --user` (`config/jarvis.service.template`).
- Полное удаление без следов:
  ```bash
  ~/jarvis-assistant/scripts/uninstall.sh --purge
  ```

## Полный список команд

Смотри файл [`COMMANDS.txt`](COMMANDS.txt) в корне репозитория.
