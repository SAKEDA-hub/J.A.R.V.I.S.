import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth

    function cloneCommands() {
        return JSON.parse(JSON.stringify(jarvis.customCommands || []))
    }

    function toggleEnabled(idx) {
        const list = cloneCommands()
        list[idx].enabled = !list[idx].enabled
        jarvis.saveCustomCommands(list)
    }

    function removeCmd(idx) {
        const list = cloneCommands()
        list.splice(idx, 1)
        jarvis.saveCustomCommands(list)
    }

    function addCmd() {
        if (!cName.text.trim() || !cTriggers.text.trim() || !cCommand.text.trim()) return
        const list = cloneCommands()
        const triggers = cTriggers.text.split(",").map(s => s.trim().toLowerCase()).filter(s => s.length > 0)
        list.push({
            id: "cmd_" + Date.now(),
            name: cName.text.trim(),
            triggers: triggers,
            action_type: cType.currentText,
            command: cCommand.text.trim(),
            policy: cPolicy.currentText,
            response: cReply.text.trim() || ("Выполнено: " + cName.text.trim() + ", сэр."),
            enabled: true
        })
        jarvis.saveCustomCommands(list)
        cName.text = ""
        cTriggers.text = ""
        cCommand.text = ""
        cReply.text = ""
    }

    ColumnLayout {
        width: root.availableWidth
        spacing: 16

        Column {
            spacing: 4
            Text {
                text: "Голосовые команды и макросы"
                color: theme.textPrimary
                font.pixelSize: 22
                font.bold: true
            }
            Text {
                text: "Свои мгновенные команды Уровня 0 (0 токенов, <0.1 сек). Для опасных макросов включай политику confirm — Джарвис переспросит «подтверждаю»."
                color: theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                width: root.availableWidth - 20
            }
        }

        // Existing Custom Commands
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: listCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: listCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "АКТИВНЫЕ ПОЛЬЗОВАТЕЛЬСКИЕ МАКРОСЫ (config/commands.yaml)"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                Repeater {
                    model: jarvis.customCommands
                    delegate: Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 68
                        radius: Math.min(8, theme.radius)
                        color: theme.bgCardAlt
                        border.color: modelData.enabled ? theme.border : "transparent"
                        border.width: 1

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 10

                            Switch {
                                checked: modelData.enabled !== false
                                Material.accent: theme.accent
                                onToggled: root.toggleEnabled(index)
                            }

                            Column {
                                Layout.fillWidth: true
                                spacing: 2
                                Row {
                                    spacing: 8
                                    Text {
                                        text: modelData.name || ""
                                        color: theme.textPrimary
                                        font.pixelSize: 13
                                        font.bold: true
                                    }
                                    Rectangle {
                                        radius: 4
                                        color: modelData.policy === "confirm" ? "#3A2812" : "#123026"
                                        implicitWidth: polLbl.implicitWidth + 10
                                        implicitHeight: 18
                                        Text {
                                            id: polLbl
                                            anchors.centerIn: parent
                                            text: (modelData.action_type || "shell") + " • " + (modelData.policy || "allow")
                                            color: modelData.policy === "confirm" ? theme.warning : theme.success
                                            font.pixelSize: 10
                                            font.bold: true
                                        }
                                    }
                                }
                                Text {
                                    text: "Фразы: «" + (modelData.triggers ? modelData.triggers.join("», «") : "") + "»"
                                    color: theme.accent
                                    font.pixelSize: 11
                                }
                                Text {
                                    text: modelData.command || ""
                                    color: theme.textSecondary
                                    font.family: "monospace"
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                    width: Math.min(540, parent.width)
                                }
                            }

                            Button {
                                text: "Тест"
                                Material.background: theme.bgCard
                                Material.foreground: theme.accent
                                onClicked: {
                                    if (modelData.triggers && modelData.triggers.length > 0)
                                        jarvis.sendText(modelData.triggers[0], true)
                                }
                            }

                            Button {
                                text: "✕"
                                flat: true
                                Material.foreground: theme.danger
                                onClicked: root.removeCmd(index)
                            }
                        }
                    }
                }
            }
        }

        // Create New Voice Macro Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: formCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: formCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "ДОБАВИТЬ НОВУЮ ГОЛОСОВУЮ КОМАНДУ"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 12
                    rowSpacing: 8

                    TextField {
                        id: cName
                        Layout.fillWidth: true
                        placeholderText: "Название команды (напр. Режим кодинга)"
                        color: theme.textPrimary
                    }
                    TextField {
                        id: cTriggers
                        Layout.fillWidth: true
                        placeholderText: "Голосовые фразы через запятую (режим кода, пора кодить)"
                        color: theme.textPrimary
                    }
                    ComboBox {
                        id: cType
                        Layout.fillWidth: true
                        model: ["shell", "app", "hyprland"]
                    }
                    ComboBox {
                        id: cPolicy
                        Layout.fillWidth: true
                        model: ["allow", "confirm"]
                    }
                    TextField {
                        id: cCommand
                        Layout.columnSpan: 2
                        Layout.fillWidth: true
                        placeholderText: "Команда (напр. code ~/Work  или  workspace 3)"
                        color: theme.textPrimary
                        font.family: "monospace"
                    }
                    TextField {
                        id: cReply
                        Layout.columnSpan: 2
                        Layout.fillWidth: true
                        placeholderText: "Ответ Джарвиса голосом (напр. Открываю рабочее пространство, сэр.)"
                        color: theme.textPrimary
                    }
                }

                Button {
                    text: "+ Сохранить голосовую команду"
                    highlighted: true
                    Material.background: theme.accent
                    Material.foreground: theme.accentForeground
                    Material.roundedScale: Math.min(8, theme.radius)
                    onClicked: root.addCmd()
                }
            }
        }
    }
}
