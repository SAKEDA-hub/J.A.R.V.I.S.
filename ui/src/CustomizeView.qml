import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth

    function cfgGet(section, key, fallback) {
        if (!jarvis.config || !jarvis.config[section]) return fallback
        const v = jarvis.config[section][key]
        return (v !== undefined && v !== null) ? v : fallback
    }

    function applyTheme(presetId) {
        theme.preset = presetId
        jarvis.saveConfigPatch({ ui: { theme_preset: presetId } })
    }

    function saveCustomization() {
        jarvis.saveConfigPatch({
            general: {
                desktop_notifications: notifToggle.checked,
                sound_effects: sfxToggle.checked,
                context_idle_timeout_minutes: Math.round(ctxTimeout.value)
            },
            location: {
                auto_detect: locAutoToggle.checked,
                city: locCityInput.text.trim(),
                district: locDistrictInput.text.trim(),
                region: locRegionInput.text.trim()
            },
            persona: {
                user_title: userTitleInput.text.trim() || "сэр",
                sarcasm_level: Math.round(sarcasmSlider.value),
                brevity: brevityCombo.currentText,
                custom_system_prompt: customPromptArea.text
            },
            ui: {
                theme_preset: theme.preset,
                reactor_intensity: Number(reactorSlider.value.toFixed(2)),
                start_fullscreen: fullscreenStartToggle.checked
            }
        })
    }

    ColumnLayout {
        width: root.availableWidth
        spacing: 16

        Column {
            spacing: 4
            Text {
                text: "Кастомизация и Интеграция с Omarchy"
                color: theme.textPrimary
                font.pixelSize: 22
                font.bold: true
            }
            Text {
                text: "Выбери визуальную тему, настрой характер Джарвиса и скопируй безопасные сниппеты для Hyprland / systemd --user."
                color: theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                width: root.availableWidth - 20
            }
        }

        // Visual Themes Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: themeCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: themeCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 12

                Text {
                    text: "ВИЗУАЛЬНАЯ ТЕМА СТУДИИ"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Repeater {
                        model: [
                            { id: "stark_cyan", name: "Stark Cyan HUD", desc: "Классический реактор", swatch: "#00D8FF" },
                            { id: "stark_gold", name: "Mark LXXXV Gold", desc: "Золото и титан", swatch: "#FFB703" },
                            { id: "emerald_hud", name: "Tactical Emerald", desc: "Изумрудный терминал", swatch: "#10F29A" },
                            { id: "omarchy_live", name: "Omarchy Live", desc: "Акцент системы", swatch: theme.omarchyAccent }
                        ]
                        delegate: Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: 74
                            radius: Math.min(10, theme.radius)
                            color: theme.preset === modelData.id ? theme.accentDim : theme.bgCardAlt
                            border.color: theme.preset === modelData.id ? modelData.swatch : theme.border
                            border.width: theme.preset === modelData.id ? 2 : 1

                            RowLayout {
                                anchors.fill: parent
                                anchors.margins: 12
                                spacing: 10
                                Rectangle {
                                    width: 24; height: 24; radius: 12
                                    color: modelData.swatch
                                }
                                Column {
                                    Layout.fillWidth: true
                                    Text {
                                        text: modelData.name
                                        color: theme.textPrimary
                                        font.pixelSize: 12
                                        font.bold: true
                                    }
                                    Text {
                                        text: modelData.desc
                                        color: theme.textSecondary
                                        font.pixelSize: 10
                                    }
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.applyTheme(modelData.id)
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 16
                    Text {
                        text: "Яркость реактора: " + Math.round(reactorSlider.value * 100) + "%"
                        color: theme.textSecondary
                        font.pixelSize: 12
                    }
                    Slider {
                        id: reactorSlider
                        from: 0.25; to: 1.0; stepSize: 0.05
                        value: root.cfgGet("ui", "reactor_intensity", 0.85)
                        Material.accent: theme.accent
                    }
                    CheckBox {
                        id: notifToggle
                        text: "Уведомления ОС"
                        checked: root.cfgGet("general", "desktop_notifications", true)
                        Material.accent: theme.accent
                    }
                    CheckBox {
                        id: sfxToggle
                        text: "HUD-звуки"
                        checked: root.cfgGet("general", "sound_effects", true)
                        Material.accent: theme.accent
                    }
                    CheckBox {
                        id: fullscreenStartToggle
                        text: "Открывать на весь экран"
                        checked: root.cfgGet("ui", "start_fullscreen", false)
                        Material.accent: theme.accent
                    }
                }
            }
        }

        // Persona Customization Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: persCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: persCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "ХАРАКТЕР И ЛИЧНОСТЬ J.A.R.V.I.S."
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 3
                    columnSpacing: 12
                    rowSpacing: 8

                    TextField {
                        id: userTitleInput
                        Layout.fillWidth: true
                        placeholderText: "Обращение к тебе (сэр / босс / имя)"
                        text: root.cfgGet("persona", "user_title", "сэр")
                        color: theme.textPrimary
                    }
                    ComboBox {
                        id: brevityCombo
                        Layout.fillWidth: true
                        model: ["ultra_short", "concise", "detailed"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("persona", "brevity", "concise")))
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "Память: " + Math.round(ctxTimeout.value) + " мин"
                            color: theme.textSecondary
                            font.pixelSize: 12
                        }
                        Slider {
                            id: ctxTimeout
                            Layout.fillWidth: true
                            from: 3; to: 30; stepSize: 1
                            value: root.cfgGet("general", "context_idle_timeout_minutes", 12)
                            Material.accent: theme.accent
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "Уровень британского сарказма: " + Math.round(sarcasmSlider.value) + "%"
                        color: theme.textSecondary
                        font.pixelSize: 12
                    }
                    Slider {
                        id: sarcasmSlider
                        Layout.fillWidth: true
                        from: 0; to: 100; stepSize: 5
                        value: root.cfgGet("persona", "sarcasm_level", 35)
                        Material.accent: theme.accent
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    CheckBox {
                        id: locAutoToggle
                        text: "Авто-геолокация"
                        checked: root.cfgGet("location", "auto_detect", true)
                        Material.accent: theme.accent
                    }
                    TextField {
                        id: locCityInput
                        Layout.fillWidth: true
                        placeholderText: "Город (пусто = авто)"
                        text: root.cfgGet("location", "city", "")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: locDistrictInput
                        Layout.fillWidth: true
                        placeholderText: "Район"
                        text: root.cfgGet("location", "district", "")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: locRegionInput
                        Layout.fillWidth: true
                        placeholderText: "Регион / область"
                        text: root.cfgGet("location", "region", "")
                        color: theme.textPrimary
                    }
                }

                TextArea {
                    id: customPromptArea
                    Layout.fillWidth: true
                    implicitHeight: 74
                    placeholderText: "Дополнительные инструкции для System Prompt (опционально)..."
                    text: root.cfgGet("persona", "custom_system_prompt", "")
                    color: theme.textPrimary
                    wrapMode: TextEdit.Wrap
                }

                Button {
                    text: "Сохранить кастомизацию и характер"
                    highlighted: true
                    Material.background: theme.accent
                    Material.foreground: theme.accentForeground
                    Material.roundedScale: Math.min(8, theme.radius)
                    onClicked: root.saveCustomization()
                }
            }
        }

        // Safe Omarchy Integration Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: intCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: intCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "БЕЗОПАСНАЯ ИНТЕГРАЦИЯ С OMARCHY LINUX (БЕЗ ПРАВКИ ТВОИХ КОНФИГОВ)"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                Text {
                    Layout.fillWidth: true
                    text: "1) Горячие клавиши Hyprland (Omarchy Lua — ~/.config/hypr/bindings.lua):"
                    color: theme.textSecondary
                    font.pixelSize: 12
                }

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: hyprCode.implicitHeight + 16
                    radius: 8
                    color: theme.bgWindow
                    border.color: theme.border
                    border.width: 1
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        Text {
                            id: hyprCode
                            Layout.fillWidth: true
                            text: "local jarvis = (os.getenv(\"HOME\") or \"\") .. \"/jarvis-assistant\"\no.bind(\"SUPER + ALT + J\", \"J.A.R.V.I.S. Voice\", jarvis .. \"/scripts/jarvis-ctl ptt\")\no.bind(\"SUPER + SHIFT + J\", \"J.A.R.V.I.S. Studio\", jarvis .. \"/scripts/jarvis detach\")\no.bind(\"SUPER + CTRL + J\", \"J.A.R.V.I.S. Abort Task\", jarvis .. \"/scripts/jarvis-ctl abort --all\")\no.bind(\"SUPER + CTRL + SHIFT + J\", \"J.A.R.V.I.S. Shutdown\", jarvis .. \"/scripts/jarvis-ctl shutdown\")"
                            color: theme.accent
                            font.family: "monospace"
                            font.pixelSize: 11
                            wrapMode: Text.WrapAnywhere
                        }
                        Button {
                            text: "Копировать"
                            Material.background: theme.bgCardAlt
                            Material.foreground: theme.textPrimary
                            onClicked: jarvis.copyToClipboard(hyprCode.text)
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: "2) Автозапуск только для текущего пользователя (systemd --user, без sudo):"
                    color: theme.textSecondary
                    font.pixelSize: 12
                }

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: sysdCode.implicitHeight + 16
                    radius: 8
                    color: theme.bgWindow
                    border.color: theme.border
                    border.width: 1
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        Text {
                            id: sysdCode
                            Layout.fillWidth: true
                            text: "mkdir -p ~/.config/systemd/user && cp ~/jarvis-assistant/config/jarvis.service.template ~/.config/systemd/user/jarvis.service && systemctl --user daemon-reload && systemctl --user enable --now jarvis.service"
                            color: theme.success
                            font.family: "monospace"
                            font.pixelSize: 11
                            wrapMode: Text.WrapAnywhere
                        }
                        Button {
                            text: "Копировать"
                            Material.background: theme.bgCardAlt
                            Material.foreground: theme.textPrimary
                            onClicked: jarvis.copyToClipboard(sysdCode.text)
                        }
                    }
                }
            }
        }
    }
}
