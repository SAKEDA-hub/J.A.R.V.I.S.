import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth

    function clonePerms() {
        return JSON.parse(JSON.stringify(jarvis.permissions || {}))
    }

    function setCategoryPolicy(catKey, policy) {
        const p = clonePerms()
        if (!p.categories) p.categories = {}
        p.categories[catKey] = policy
        jarvis.savePermissions(p)
    }

    function setAppPolicy(idx, policy) {
        const p = clonePerms()
        if (!p.allowed_apps || idx < 0 || idx >= p.allowed_apps.length) return
        p.allowed_apps[idx].policy = policy
        jarvis.savePermissions(p)
    }

    function removeApp(idx) {
        const p = clonePerms()
        if (!p.allowed_apps || idx < 0 || idx >= p.allowed_apps.length) return
        p.allowed_apps.splice(idx, 1)
        jarvis.savePermissions(p)
    }

    function addApp(name, aliasesStr, command, policy) {
        if (!name.trim() || !command.trim()) return
        const p = clonePerms()
        if (!p.allowed_apps) p.allowed_apps = []
        const aliases = aliasesStr.split(",").map(s => s.trim().toLowerCase()).filter(s => s.length > 0)
        if (aliases.length === 0) aliases.push(name.trim().toLowerCase())
        p.allowed_apps.push({
            id: name.trim().toLowerCase().replace(/\s+/g, "_"),
            name: name.trim(),
            aliases: aliases,
            command: command.trim(),
            policy: policy
        })
        jarvis.savePermissions(p)
    }

    function addWorkspace(path) {
        if (!path.trim()) return
        const p = clonePerms()
        if (!p.allowed_workspaces) p.allowed_workspaces = []
        if (p.allowed_workspaces.indexOf(path.trim()) === -1)
            p.allowed_workspaces.push(path.trim())
        jarvis.savePermissions(p)
    }

    function removeWorkspace(idx) {
        const p = clonePerms()
        if (!p.allowed_workspaces) return
        p.allowed_workspaces.splice(idx, 1)
        jarvis.savePermissions(p)
    }

    ColumnLayout {
        width: root.availableWidth
        spacing: 16

        // Header
        Column {
            spacing: 4
            Text {
                text: "Доступы и Безопасность"
                color: theme.textPrimary
                font.pixelSize: 22
                font.bold: true
            }
            Text {
                text: "Управляй тем, что Джарвис может запускать сразу (Белый список), на что обязан спрашивать повторное разрешение (Красный список), а что заблокировано полностью."
                color: theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                width: root.availableWidth - 20
            }
        }

        // Category Matrix Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: catCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: catCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "ПОЛИТИКА ПО КАТЕГОРИЯМ ДЕЙСТВИЙ"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                Repeater {
                    model: [
                        { key: "app_launch", title: "Запуск разрешённых программ", desc: "Браузер, терминал, IDE и т.д." },
                        { key: "media_control", title: "Звук, яркость, медиа и таймеры", desc: "wpctl, brightnessctl, MPRIS, ночной свет" },
                        { key: "window_management", title: "Управление окнами Hyprland", desc: "Воркспейсы, фокус, полный экран" },
                        { key: "input_control", title: "Ввод текста и клавиш", desc: "Печать текста и горячих клавиш в окна" },
                        { key: "mouse_control", title: "Курсор, клики и прокрутка", desc: "Управление мышью и перетаскивание" },
                        { key: "screen_vision", title: "Зрение экрана (скриншот + Vision)", desc: "Поиск полей ввода и кнопок на экране" },
                        { key: "location_access", title: "Геолокация и погода", desc: "Определение города, региона и часового пояса" },
                        { key: "messenger_read", title: "Чтение входящих уведомлений мессенджеров", desc: "Кто, где и что написал (Telegram, Discord, WhatsApp, VK)" },
                        { key: "messenger_open", title: "Поиск контактов и открытие чатов", desc: "Фокус мессенджера и открытие переписки" },
                        { key: "messenger_send", title: "Отправка сообщений от вашего имени", desc: "Рекомендуется: Подтверждать" },
                        { key: "sensitive_ui_action", title: "Чувствительные клики (оплата / удаление)", desc: "Рекомендуется: Подтверждать" },
                        { key: "network_toggle_off", title: "Отключение Wi-Fi / сети", desc: "Рекомендуется: Подтверждать" },
                        { key: "file_write_workspace", title: "Создание / правка файлов в рабочих папках", desc: "Код и документы в разрешённых папках" },
                        { key: "file_delete", title: "Удаление файлов и папок (rm)", desc: "Рекомендуется: Подтверждать" },
                        { key: "git_push", title: "Отправка кода (git push)", desc: "Пуш в удалённый репозиторий" },
                        { key: "shell_general", title: "Произвольные команды терминала", desc: "Нестандартные bash-команды (рекомендуется: Подтверждать)" },
                        { key: "system_sleep", title: "Спящий режим ноутбука", desc: "systemctl suspend" },
                        { key: "system_power", title: "Перезагрузка и выключение ПК", desc: "systemctl reboot / poweroff" },
                        { key: "sudo_commands", title: "Команды с правами sudo", desc: "Повышение привилегий" },
                        { key: "system_config_edit", title: "Изменение системных конфигов Omarchy", desc: "Рекомендуется: Запрет" }
                    ]
                    delegate: Rectangle {
                        id: catCard
                        Layout.fillWidth: true
                        implicitHeight: 52
                        radius: Math.min(8, theme.radius)
                        color: theme.bgCardAlt

                        readonly property string catKey: modelData.key
                        readonly property string curPolicy: (jarvis.permissions.categories && jarvis.permissions.categories[catKey])
                                                            ? jarvis.permissions.categories[catKey] : "confirm"

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 10

                            Column {
                                Layout.fillWidth: true
                                spacing: 1
                                Text {
                                    text: modelData.title
                                    color: theme.textPrimary
                                    font.pixelSize: 13
                                    font.bold: true
                                }
                                Text {
                                    text: modelData.desc
                                    color: theme.textSecondary
                                    font.pixelSize: 11
                                }
                            }

                            Row {
                                spacing: 6
                                Repeater {
                                    model: [
                                        { val: "allow", lbl: "Разрешить", col: theme.success },
                                        { val: "confirm", lbl: "Подтверждать", col: theme.warning },
                                        { val: "deny", lbl: "Запрет", col: theme.danger }
                                    ]
                                    delegate: Rectangle {
                                        readonly property bool active: catCard.curPolicy === modelData.val
                                        implicitWidth: pTxt.implicitWidth + 18
                                        implicitHeight: 28
                                        radius: 6
                                        color: active ? modelData.col : theme.bgCard
                                        border.color: active ? modelData.col : theme.border
                                        border.width: 1
                                        Text {
                                            id: pTxt
                                            anchors.centerIn: parent
                                            text: modelData.lbl
                                            color: active ? "#070B12" : theme.textSecondary
                                            font.pixelSize: 11
                                            font.bold: active
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.setCategoryPolicy(catCard.catKey, modelData.val)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // Allowed Applications Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: appsCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: appsCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "РАЗРЕШЁННЫЕ ПРОГРАММЫ ДЛЯ ЗАПУСКА ГОЛОСОМ"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                Repeater {
                    model: jarvis.permissions.allowed_apps || []
                    delegate: Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 50
                        radius: Math.min(8, theme.radius)
                        color: theme.bgCardAlt

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 10

                            Column {
                                Layout.fillWidth: true
                                Text {
                                    text: (modelData.name || "") + "  (" + (modelData.command || "") + ")"
                                    color: theme.textPrimary
                                    font.pixelSize: 13
                                    font.bold: true
                                }
                                Text {
                                    text: "Голосовые имена: " + (modelData.aliases ? modelData.aliases.join(", ") : "")
                                    color: theme.textSecondary
                                    font.pixelSize: 11
                                }
                            }

                            ComboBox {
                                implicitWidth: 155
                                model: ["allow", "confirm", "deny"]
                                currentIndex: Math.max(0, model.indexOf(modelData.policy || "allow"))
                                onActivated: root.setAppPolicy(index, currentText)
                            }

                            Button {
                                text: "✕"
                                flat: true
                                Material.foreground: theme.danger
                                onClicked: root.removeApp(index)
                            }
                        }
                    }
                }

                // Add New App Form
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    TextField {
                        id: newAppName
                        Layout.preferredWidth: 150
                        placeholderText: "Название (напр. Discord)"
                        color: theme.textPrimary
                    }
                    TextField {
                        id: newAppAliases
                        Layout.fillWidth: true
                        placeholderText: "Фразы через запятую (дискорд, discord)"
                        color: theme.textPrimary
                    }
                    TextField {
                        id: newAppCmd
                        Layout.preferredWidth: 180
                        placeholderText: "Команда (discord)"
                        color: theme.textPrimary
                    }
                    ComboBox {
                        id: newAppPolicy
                        implicitWidth: 120
                        model: ["allow", "confirm"]
                    }
                    Button {
                        text: "+ Добавить"
                        highlighted: true
                        Material.background: theme.accent
                        Material.foreground: theme.accentForeground
                        onClicked: {
                            root.addApp(newAppName.text, newAppAliases.text, newAppCmd.text, newAppPolicy.currentText)
                            newAppName.text = ""
                            newAppAliases.text = ""
                            newAppCmd.text = ""
                        }
                    }
                }
            }
        }

        // Allowed Workspaces + Security Audit side-by-side
        RowLayout {
            Layout.fillWidth: true
            spacing: 14

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                implicitHeight: Math.max(220, wsCol.implicitHeight + 28)
                color: theme.bgCard
                radius: theme.radius
                border.color: theme.border
                border.width: 1

                ColumnLayout {
                    id: wsCol
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 8

                    Text {
                        text: "РАЗРЕШЁННЫЕ РАБОЧИЕ ПАПКИ"
                        color: theme.textSecondary
                        font.pixelSize: 11
                        font.bold: true
                        font.letterSpacing: 1.4
                    }

                    Repeater {
                        model: jarvis.permissions.allowed_workspaces || []
                        delegate: RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: modelData
                                color: theme.textPrimary
                                font.family: "monospace"
                                font.pixelSize: 12
                            }
                            Button {
                                text: "✕"
                                flat: true
                                Material.foreground: theme.danger
                                onClicked: root.removeWorkspace(index)
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        TextField {
                            id: newWsInput
                            Layout.fillWidth: true
                            placeholderText: "~/my-workspace"
                            color: theme.textPrimary
                        }
                        Button {
                            text: "Добавить"
                            Material.background: theme.accent
                            Material.foreground: theme.accentForeground
                            onClicked: {
                                root.addWorkspace(newWsInput.text)
                                newWsInput.text = ""
                            }
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredWidth: 1.3
                implicitHeight: 240
                color: theme.bgCard
                radius: theme.radius
                border.color: theme.border
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 8

                    Text {
                        text: "ЖУРНАЛ БЕЗОПАСНОСТИ (AUDIT LOG)"
                        color: theme.textSecondary
                        font.pixelSize: 11
                        font.bold: true
                        font.letterSpacing: 1.4
                    }

                    ListView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 6
                        model: jarvis.auditLog
                        delegate: Rectangle {
                            width: ListView.view.width
                            implicitHeight: 36
                            radius: 6
                            color: theme.bgCardAlt
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 8
                                Text {
                                    text: (modelData.decision || "").toUpperCase()
                                    color: modelData.decision === "deny" ? theme.danger
                                         : modelData.decision === "confirm" ? theme.warning
                                         : theme.success
                                    font.pixelSize: 10
                                    font.bold: true
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: (modelData.action || "") + " • " + (modelData.outcome || "") + " (" + (modelData.details || "") + ")"
                                    color: theme.textPrimary
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
