import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: root

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        // Interactive Redlist Confirmation Banner (shown only when safety confirmation is pending)
        Rectangle {
            visible: jarvis.hasPendingConfirmation
            Layout.fillWidth: true
            implicitHeight: confirmCol.implicitHeight + 24
            radius: theme.radius
            color: "#29121B"
            border.color: theme.danger
            border.width: 2

            ColumnLayout {
                id: confirmCol
                anchors.fill: parent
                anchors.margins: 12
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "⚠ ТРЕБУЕТСЯ ПОДТВЕРЖДЕНИЕ"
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
                    font.pixelSize: 13
                    font.bold: true
                    wrapMode: Text.WordWrap
                }

                RowLayout {
                    spacing: 10
                    Button {
                        text: "Подтвердить"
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

        // Minimalist Centered J.A.R.V.I.S. Voice Core Stage
        Rectangle {
            id: coreStage
            Layout.fillWidth: true
            Layout.fillHeight: true
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 20
                spacing: 12

                // Top Header: "ГОЛОСОВОЕ ЯДРО" + Status & Wake-Word badges
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    Text {
                        text: "ГОЛОСОВОЕ ЯДРО"
                        color: theme.textSecondary
                        font.pixelSize: 12
                        font.bold: true
                        font.letterSpacing: 2.0
                    }

                    Item { Layout.fillWidth: true }

                    Rectangle {
                        radius: 99
                        color: jarvis.wakeWordActive ? theme.bgCardAlt : "#1C1E26"
                        border.color: jarvis.wakeWordActive ? theme.success : theme.border
                        border.width: 1
                        implicitWidth: wakeBadgeTxt.implicitWidth + 18
                        implicitHeight: 24

                        Text {
                            id: wakeBadgeTxt
                            anchors.centerIn: parent
                            text: jarvis.wakeWordActive ? "● «ДЖАРВИС» АКТИВЕН" : "○ «ДЖАРВИС» ВЫКЛ"
                            color: jarvis.wakeWordActive ? theme.success : theme.textSecondary
                            font.pixelSize: 10
                            font.bold: true
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: jarvis.toggleWakeWord()
                        }
                    }

                    Rectangle {
                        radius: 99
                        color: jarvis.connected ? theme.accentDim : "#2B1820"
                        border.color: jarvis.connected ? theme.accent : theme.danger
                        border.width: 1
                        implicitWidth: statusPillTxt.implicitWidth + 18
                        implicitHeight: 24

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

                Item { Layout.fillHeight: true }

                // Centerpiece Arc Reactor Emblem
                ReactorOrb {
                    Layout.alignment: Qt.AlignHCenter
                    readonly property int orbDim: Math.max(
                        210,
                        Math.min(340, Math.round(Math.min(coreStage.width - 60, coreStage.height - 170)))
                    )
                    Layout.preferredWidth: orbDim
                    Layout.preferredHeight: orbDim
                    connected: jarvis.connected
                    stateName: jarvis.daemonState
                    audioLevel: jarvis.audioLevel
                    wakeWordActive: jarvis.wakeWordActive
                    intensity: (jarvis.config.ui && jarvis.config.ui.reactor_intensity !== undefined)
                               ? jarvis.config.ui.reactor_intensity : 0.85
                    onClicked: jarvis.connected ? jarvis.togglePtt() : jarvis.startDaemon()
                }

                // Clean Status Line
                Text {
                    Layout.fillWidth: true
                    Layout.leftMargin: 24
                    Layout.rightMargin: 24
                    text: jarvis.statusMessage
                    color: theme.textPrimary
                    font.pixelSize: 14
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }

                Item { Layout.fillHeight: true }

                // Subtle Minimal Bottom Controls
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 10

                    Button {
                        text: jarvis.daemonState === "listening" ? "Стоп" : "Говорить"
                        highlighted: true
                        Material.background: jarvis.daemonState === "listening" ? theme.danger : theme.accent
                        Material.foreground: jarvis.daemonState === "listening" ? "#FFFFFF" : theme.accentForeground
                        Material.roundedScale: Math.min(8, theme.radius)
                        onClicked: jarvis.togglePtt()
                    }

                    Button {
                        text: jarvis.micMuted ? "Микр. выкл" : "Микр. вкл"
                        flat: true
                        Material.foreground: jarvis.micMuted ? theme.danger : theme.textSecondary
                        onClicked: jarvis.toggleMute()
                    }

                    Button {
                        text: "Тишина"
                        flat: true
                        Material.foreground: theme.textSecondary
                        onClicked: jarvis.stopSpeaking()
                    }
                }
            }
        }
    }
}
