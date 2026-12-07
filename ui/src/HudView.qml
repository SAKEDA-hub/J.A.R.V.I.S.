import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: root

    RowLayout {
        anchors.fill: parent
        spacing: 16

        // Left Panel: Arc Reactor + Quick Controls + Telemetry
        ColumnLayout {
            Layout.preferredWidth: 320
            Layout.fillHeight: true
            spacing: 14

            // Reactor Card
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 370
                color: theme.bgCard
                radius: theme.radius
                border.color: theme.border
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "ГОЛОСОВОЕ ЯДРО"
                            color: theme.textSecondary
                            font.pixelSize: 11
                            font.bold: true
                            font.letterSpacing: 1.4
                        }
                        Item { Layout.fillWidth: true }
                        Rectangle {
                            radius: 99
                            color: jarvis.connected ? theme.accentDim : "#2B1820"
                            border.color: jarvis.connected ? theme.accent : theme.danger
                            border.width: 1
                            implicitWidth: statusPillTxt.implicitWidth + 16
                            implicitHeight: 22
                            Text {
                                id: statusPillTxt
                                anchors.centerIn: parent
                                text: jarvis.connected ? jarvis.daemonState.toUpperCase() : "ОТКЛЮЧЁН"
                                color: jarvis.connected ? theme.accent : theme.danger
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }
                    }

                    ReactorOrb {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: 215
                        Layout.preferredHeight: 215
                        connected: jarvis.connected
                        stateName: jarvis.daemonState
                        audioLevel: jarvis.audioLevel
                        intensity: (jarvis.config.ui && jarvis.config.ui.reactor_intensity !== undefined)
                                   ? jarvis.config.ui.reactor_intensity : 0.85
                        onClicked: jarvis.connected ? jarvis.togglePtt() : jarvis.startDaemon()
                    }

                    Text {
                        Layout.fillWidth: true
                        text: jarvis.statusMessage
                        color: theme.textPrimary
                        font.pixelSize: 12
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Button {
                            Layout.fillWidth: true
                            text: jarvis.daemonState === "listening" ? "Стоп" : "Говорить"
                            highlighted: true
                            Material.background: jarvis.daemonState === "listening" ? theme.danger : theme.accent
                            Material.foreground: jarvis.daemonState === "listening" ? "#FFFFFF" : theme.accentForeground
                            Material.roundedScale: Math.min(8, theme.radius)
                            onClicked: jarvis.togglePtt()
                        }

                        Button {
                            text: jarvis.wakeWordActive ? "«Джарвис»: ВКЛ" : "«Джарвис»: ВЫКЛ"
                            Material.background: jarvis.wakeWordActive ? theme.bgCardAlt : "#1C1E26"
                            Material.foreground: jarvis.wakeWordActive ? theme.success : theme.textSecondary
                            Material.roundedScale: Math.min(8, theme.radius)
                            onClicked: jarvis.toggleWakeWord()
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Button {
                            Layout.fillWidth: true
                            text: jarvis.micMuted ? "Микр. выкл" : "Микр. вкл"
                            flat: true
                            Material.foreground: jarvis.micMuted ? theme.danger : theme.textSecondary
                            onClicked: jarvis.toggleMute()
                        }
                        Button {
                            Layout.fillWidth: true
                            text: "Тишина"
                            flat: true
                            Material.foreground: theme.textSecondary
                            onClicked: jarvis.stopSpeaking()
                        }
                        Button {
                            Layout.fillWidth: true
                            text: "Сброс памяти"
                            flat: true
                            Material.foreground: theme.textSecondary
                            onClicked: jarvis.clearContext()
                        }
                    }
                }
            }

            // Live System Telemetry Card
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: theme.bgCard
                radius: theme.radius
                border.color: theme.border
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    Text {
                        text: "ТЕЛЕМЕТРИЯ OMARCHY"
                        color: theme.textSecondary
                        font.pixelSize: 11
                        font.bold: true
                        font.letterSpacing: 1.4
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        columns: 2
                        columnSpacing: 10
                        rowSpacing: 10

                        Repeater {
                            model: [
                                { label: "CPU", val: (jarvis.telemetry.cpu_percent !== undefined ? jarvis.telemetry.cpu_percent + "%" : "--") },
                                { label: "RAM", val: (jarvis.telemetry.ram_used_gb !== undefined ? jarvis.telemetry.ram_used_gb + " / " + jarvis.telemetry.ram_total_gb + " GB" : "--") },
                                { label: "ТЕМП.", val: (jarvis.telemetry.temp_c !== undefined && jarvis.telemetry.temp_c >= 0 ? jarvis.telemetry.temp_c + " °C" : "--") },
                                { label: "БАТАРЕЯ", val: (jarvis.telemetry.battery_percent !== undefined && jarvis.telemetry.battery_percent >= 0 ? jarvis.telemetry.battery_percent + "%" + (jarvis.telemetry.battery_plugged ? " ⚡" : "") : "AC") },
                                { label: "ЗВУК", val: (jarvis.telemetry.volume_percent !== undefined && jarvis.telemetry.volume_percent >= 0 ? (jarvis.telemetry.volume_muted ? "MUTE" : jarvis.telemetry.volume_percent + "%") : "--") },
                                { label: "ДИСК СВОБ.", val: (jarvis.telemetry.disk_free_gb !== undefined ? jarvis.telemetry.disk_free_gb + " GB" : "--") }
                            ]
                            delegate: Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: 54
                                radius: Math.min(8, theme.radius)
                                color: theme.bgCardAlt
                                border.color: theme.border
                                border.width: 1

                                Column {
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.left: parent.left
                                    anchors.leftMargin: 10
                                    spacing: 2
                                    Text {
                                        text: modelData.label
                                        color: theme.textSecondary
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                    Text {
                                        text: modelData.val
                                        color: theme.textPrimary
                                        font.pixelSize: 14
                                        font.bold: true
                                    }
                                }
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }

                    Text {
                        Layout.fillWidth: true
                        text: "WS: " + (jarvis.telemetry.workspace || "-") + "  •  Окно: " + (jarvis.telemetry.active_window || "-")
                        color: theme.textSecondary
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }
            }
        }

        // Right Panel: Pending Confirmation Banner + Live Dialog Feed + Command Input
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 12

            // Interactive Redlist Confirmation Banner
            Rectangle {
                visible: jarvis.hasPendingConfirmation
                Layout.fillWidth: true
                implicitHeight: confirmCol.implicitHeight + 28
                radius: theme.radius
                color: "#29121B"
                border.color: theme.danger
                border.width: 2

                ColumnLayout {
                    id: confirmCol
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "⚠ ТРЕБУЕТСЯ ПОВТОРНОЕ ПОДТВЕРЖДЕНИЕ (КРАСНЫЙ СПИСОК)"
                            color: theme.danger
                            font.pixelSize: 12
                            font.bold: true
                            font.letterSpacing: 0.8
                        }
                        Item { Layout.fillWidth: true }
                        Text {
                            text: "Скажите «подтверждаю» или «отмена»"
                            color: theme.warning
                            font.pixelSize: 11
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: jarvis.pendingConfirmation.description || ""
                        color: "#FFFFFF"
                        font.pixelSize: 14
                        font.bold: true
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        visible: (jarvis.pendingConfirmation.details || "").length > 0
                        Layout.fillWidth: true
                        text: "Команда / цель: " + (jarvis.pendingConfirmation.details || "")
                        color: theme.textSecondary
                        font.pixelSize: 12
                        font.family: "monospace"
                        wrapMode: Text.WrapAnywhere
                    }

                    RowLayout {
                        spacing: 10
                        Button {
                            text: "Подтвердить выполнение"
                            highlighted: true
                            Material.background: theme.danger
                            Material.foreground: "#FFFFFF"
                            Material.roundedScale: Math.min(8, theme.radius)
                            onClicked: jarvis.confirmPending()
                        }
                        Button {
                            text: "Отмена"
                            Material.background: theme.bgCardAlt
                            Material.foreground: theme.textPrimary
                            Material.roundedScale: Math.min(8, theme.radius)
                            onClicked: jarvis.cancelPending()
                        }
                    }
                }
            }

            // Dialog Transcript Card
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: theme.bgCard
                radius: theme.radius
                border.color: theme.border
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "КОНСОЛЬ ДИАЛОГА И КОМАНД"
                            color: theme.textSecondary
                            font.pixelSize: 11
                            font.bold: true
                            font.letterSpacing: 1.4
                        }
                        Item { Layout.fillWidth: true }
                        Text {
                            text: jarvis.capabilities.local_whisper ? "STT: Локальный Whisper (0 ток.)" : "STT: Облачный / PTT"
                            color: jarvis.capabilities.local_whisper ? theme.success : theme.warning
                            font.pixelSize: 11
                        }
                    }

                    ListView {
                        id: chatList
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 10
                        model: jarvis.transcript
                        onCountChanged: Qt.callLater(positionViewAtEnd)

                        delegate: Item {
                            width: chatList.width
                            implicitHeight: bubble.implicitHeight

                            readonly property bool isUser: modelData.role === "user"

                            Rectangle {
                                id: bubble
                                width: Math.min(chatList.width * 0.86, Math.max(220, bubbleCol.implicitWidth + 28))
                                implicitHeight: bubbleCol.implicitHeight + 20
                                anchors.right: isUser ? parent.right : undefined
                                anchors.left: isUser ? undefined : parent.left
                                radius: Math.min(12, theme.radius)
                                color: isUser ? theme.accentDim : theme.bgCardAlt
                                border.color: isUser ? theme.accent : theme.border
                                border.width: 1

                                ColumnLayout {
                                    id: bubbleCol
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 4

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            text: isUser ? "ВЫ" : "J.A.R.V.I.S."
                                            color: isUser ? theme.accent : theme.secondary
                                            font.pixelSize: 10
                                            font.bold: true
                                            font.letterSpacing: 1.0
                                        }
                                        Rectangle {
                                            visible: (modelData.tier || "").length > 0
                                            radius: 4
                                            color: modelData.tier === "L0" ? "#133228"
                                                 : modelData.tier === "SAFETY" ? "#3A1722"
                                                 : modelData.tier === "L2" ? "#2E2414"
                                                 : "#152538"
                                            implicitWidth: tierLbl.implicitWidth + 10
                                            implicitHeight: 16
                                            Text {
                                                id: tierLbl
                                                anchors.centerIn: parent
                                                text: modelData.tier === "L0" ? "L0 • 0 ток." : modelData.tier
                                                color: modelData.tier === "L0" ? theme.success
                                                     : modelData.tier === "SAFETY" ? theme.danger
                                                     : theme.accent
                                                font.pixelSize: 9
                                                font.bold: true
                                            }
                                        }
                                        Text {
                                            visible: (modelData.latency_ms || 0) > 0
                                            text: modelData.latency_ms + " ms"
                                            color: theme.textSecondary
                                            font.pixelSize: 10
                                        }
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.text || ""
                                        color: theme.textPrimary
                                        font.pixelSize: 13
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }
                        }

                        Label {
                            anchors.centerIn: parent
                            visible: chatList.count === 0
                            text: "Скажите «Джарвис...», нажмите Space или введите команду ниже.\nНапример: «статус системы», «громкость 50», «открой терминал»."
                            color: theme.textSecondary
                            horizontalAlignment: Text.AlignHCenter
                            font.pixelSize: 13
                        }
                    }

                    // Quick Action Chips
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: [
                                "Статус системы",
                                "Который час",
                                "Погода",
                                "Открой терминал",
                                "Перезагрузи компьютер"
                            ]
                            delegate: Rectangle {
                                radius: 99
                                color: chipArea.containsMouse ? theme.accentDim : theme.bgCardAlt
                                border.color: theme.border
                                border.width: 1
                                implicitWidth: chipTxt.implicitWidth + 18
                                implicitHeight: 26
                                Text {
                                    id: chipTxt
                                    anchors.centerIn: parent
                                    text: modelData
                                    color: theme.textPrimary
                                    font.pixelSize: 11
                                }
                                MouseArea {
                                    id: chipArea
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: jarvis.sendText(modelData, true)
                                }
                            }
                        }
                    }

                    // Command Input Bar
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        TextField {
                            id: cmdInput
                            Layout.fillWidth: true
                            placeholderText: "Введите команду или вопрос для J.A.R.V.I.S. (Enter — отправить)..."
                            color: theme.textPrimary
                            placeholderTextColor: theme.textSecondary
                            font.pixelSize: 13
                            Material.accent: theme.accent
                            onAccepted: {
                                if (text.trim().length > 0) {
                                    jarvis.sendText(text, speakToggle.checked)
                                    text = ""
                                }
                            }
                        }

                        CheckBox {
                            id: speakToggle
                            text: "Озвучить"
                            checked: true
                            Material.accent: theme.accent
                        }

                        Button {
                            text: "Отправить"
                            highlighted: true
                            Material.background: theme.accent
                            Material.foreground: theme.accentForeground
                            Material.roundedScale: Math.min(8, theme.radius)
                            onClicked: {
                                if (cmdInput.text.trim().length > 0) {
                                    jarvis.sendText(cmdInput.text, speakToggle.checked)
                                    cmdInput.text = ""
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
