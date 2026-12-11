import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ColumnLayout {
    id: root
    spacing: 14

    Column {
        spacing: 4
        Text {
            text: "Фоновые задачи (Уровень 2) и Консоль ядра"
            color: theme.textPrimary
            font.pixelSize: 22
            font.bold: true
        }
        Text {
            text: "Отслеживай асинхронные задачи кодинга и живые события Jarvis Core."
            color: theme.textSecondary
            font.pixelSize: 12
        }
    }

    // Background Tasks Card
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 280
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
                    text: "АСИНХРОННЫЕ ЗАДАЧИ УРОВНЯ 2"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: "Всего: " + jarvis.tasks.length
                    color: theme.textSecondary
                    font.pixelSize: 11
                }
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 8
                model: jarvis.tasks

                delegate: Rectangle {
                    width: ListView.view.width
                    implicitHeight: taskCol.implicitHeight + 20
                    radius: Math.min(8, theme.radius)
                    color: theme.bgCardAlt
                    border.color: modelData.status === "running" ? theme.accent : theme.border
                    border.width: 1

                    ColumnLayout {
                        id: taskCol
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: "[" + (modelData.provider || "") + "] " + (modelData.title || "")
                                color: theme.textPrimary
                                font.pixelSize: 13
                                font.bold: true
                                elide: Text.ElideRight
                            }
                            Text {
                                text: (modelData.status || "").toUpperCase()
                                color: modelData.status === "completed" ? theme.success
                                     : modelData.status === "failed" ? theme.danger
                                     : theme.warning
                                font.pixelSize: 11
                                font.bold: true
                            }
                            Button {
                                visible: modelData.status === "running"
                                text: "Отмена"
                                flat: true
                                Material.foreground: theme.danger
                                onClicked: jarvis.cancelTask(modelData.id)
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: modelData.error ? ("Ошибка: " + modelData.error)
                                : modelData.output ? modelData.output.slice(0, 220)
                                : (modelData.logs && modelData.logs.length > 0 ? modelData.logs[modelData.logs.length - 1] : "")
                            color: theme.textSecondary
                            font.family: "monospace"
                            font.pixelSize: 11
                            wrapMode: Text.WordWrap
                        }

                        Text {
                            visible: modelData.status === "completed"
                            text: modelData.quality_status === "passed" ? "Проверка ИИ: ревью и автоматические проверки пройдены"
                                : modelData.quality_status === "needs_human" ? "Проверка ИИ: требуется ручное внимание"
                                : modelData.quality_status === "not_applicable" ? "Проверка ИИ: не требовалась"
                                : "Проверка ИИ: подтверждённый отчёт не найден"
                            color: modelData.quality_status === "passed" ? theme.success
                                : modelData.quality_status === "not_applicable" ? theme.textSecondary
                                : theme.warning
                            font.pixelSize: 10
                            wrapMode: Text.WordWrap
                        }
                    }
                }

                Label {
                    anchors.centerIn: parent
                    visible: jarvis.tasks.length === 0
                    text: "Нет фоновых задач. Скажите «В режиме эксперта создай...» чтобы запустить задачу в фоне."
                    color: theme.textSecondary
                    font.pixelSize: 12
                }
            }
        }
    }

    // Live Daemon Log Console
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
            spacing: 8

            Text {
                text: "ЖИВАЯ КОНСОЛЬ JARVIS CORE"
                color: theme.textSecondary
                font.pixelSize: 11
                font.bold: true
                font.letterSpacing: 1.4
            }

            ListView {
                id: logList
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 4
                model: jarvis.logs
                onCountChanged: Qt.callLater(positionViewAtEnd)

                delegate: RowLayout {
                    width: logList.width
                    spacing: 8
                    Text {
                        text: "[" + (modelData.level || "INFO") + "]"
                        color: modelData.level === "ERROR" ? theme.danger
                             : modelData.level === "WARN" ? theme.warning
                             : theme.accent
                        font.family: "monospace"
                        font.pixelSize: 11
                        font.bold: true
                    }
                    Text {
                        text: (modelData.source || "core") + ":"
                        color: theme.textSecondary
                        font.family: "monospace"
                        font.pixelSize: 11
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData.message || ""
                        color: theme.textPrimary
                        font.family: "monospace"
                        font.pixelSize: 11
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }
        }
    }
}
