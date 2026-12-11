import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: win
    visible: true
    width: 1120
    height: 680
    minimumWidth: 680
    minimumHeight: 520
    title: "J.A.R.V.I.S. Studio — Omarchy Linux"
    color: theme.bgWindow

    Material.theme: Material.Dark
    Material.accent: theme.accent
    Material.background: theme.bgWindow
    Material.roundedScale: Math.min(12, theme.radius)

    property int currentTab: 0
    property bool isFullscreen: win.visibility === Window.FullScreen
    property bool fullscreenSynced: false

    function toggleFullscreen() {
        if (win.visibility === Window.FullScreen)
            win.showNormal()
        else
            win.showFullScreen()
    }

    Component.onCompleted: {
        if (cliFullscreen)
            win.showFullScreen()
    }

    Connections {
        target: jarvis
        function onSettingsChanged() {
            if (!win.fullscreenSynced && jarvis.config && jarvis.config.ui) {
                win.fullscreenSynced = true
                if (cliFullscreen || jarvis.config.ui.start_fullscreen === true)
                    win.showFullScreen()
            }
        }
    }

    // Global Keyboard Shortcuts
    Shortcut {
        sequence: "F11"
        context: Qt.ApplicationShortcut
        onActivated: win.toggleFullscreen()
    }
    Shortcut {
        sequence: "Alt+Return"
        context: Qt.ApplicationShortcut
        onActivated: win.toggleFullscreen()
    }
    Shortcut {
        sequence: "Space"
        context: Qt.ApplicationShortcut
        enabled: !(win.activeFocusItem instanceof TextInput || win.activeFocusItem instanceof TextEdit)
        onActivated: jarvis.togglePtt()
    }
    Shortcut {
        sequence: "Escape"
        context: Qt.ApplicationShortcut
        onActivated: jarvis.abortTask(false)
    }
    Shortcut { sequence: "Ctrl+1"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 0 }
    Shortcut { sequence: "Ctrl+2"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 1 }
    Shortcut { sequence: "Ctrl+3"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 2 }
    Shortcut { sequence: "Ctrl+4"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 3 }
    Shortcut { sequence: "Ctrl+5"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 4 }
    Shortcut { sequence: "Ctrl+6"; context: Qt.ApplicationShortcut; onActivated: win.currentTab = 5 }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        // Left Navigation Rail
        Rectangle {
            Layout.preferredWidth: Math.max(185, Math.min(220, Math.round(win.width * 0.20)))
            Layout.fillHeight: true
            color: theme.bgSidebar

            Rectangle {
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                width: 1
                color: theme.border
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 6

                // Brand Header
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Rectangle {
                        width: 34
                        height: 34
                        radius: 17
                        color: theme.accentDim
                        border.color: theme.accent
                        border.width: 2
                        Rectangle {
                            anchors.centerIn: parent
                            width: 12
                            height: 12
                            radius: 6
                            color: jarvis.connected ? theme.accent : theme.danger
                        }
                    }
                    Column {
                        Text {
                            text: "J.A.R.V.I.S."
                            color: theme.textPrimary
                            font.pixelSize: 16
                            font.bold: true
                            font.letterSpacing: 2.0
                        }
                        Text {
                            text: "Native Studio • Omarchy"
                            color: theme.textSecondary
                            font.pixelSize: 10
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    Layout.bottomMargin: 6
                    height: 1
                    color: theme.border
                }

                Repeater {
                    model: [
                        { title: "Голосовой HUD", sub: "Пульт и диалог", icon: "◉" },
                        { title: "Доступы и Защита", sub: "Белый / Красный список", icon: "⛨" },
                        { title: "Команды и Макросы", sub: "Свои фразы и действия", icon: "⌘" },
                        { title: "ИИ и Голос", sub: "Модели, ключи, STT/TTS", icon: "◈" },
                        { title: "Задачи и Консоль", sub: "Фон L2 и логи ядра", icon: "▤" },
                        { title: "Кастомизация", sub: "Темы, характер, ОС", icon: "✦" }
                    ]
                    delegate: Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 50
                        radius: Math.min(10, theme.radius)
                        color: win.currentTab === index ? theme.accentDim
                             : navMouse.containsMouse ? theme.bgCard
                             : "transparent"
                        border.color: win.currentTab === index ? theme.accent : "transparent"
                        border.width: 1

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 10
                            Text {
                                text: modelData.icon
                                color: win.currentTab === index ? theme.accent : theme.textSecondary
                                font.pixelSize: 16
                            }
                            Column {
                                Layout.fillWidth: true
                                spacing: 1
                                Text {
                                    text: modelData.title
                                    color: win.currentTab === index ? theme.textPrimary : theme.textSecondary
                                    font.pixelSize: 13
                                    font.bold: win.currentTab === index
                                }
                                Text {
                                    text: modelData.sub
                                    color: theme.textSecondary
                                    font.pixelSize: 10
                                    opacity: 0.8
                                }
                            }
                        }

                        MouseArea {
                            id: navMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: win.currentTab = index
                        }
                    }
                }

                Item { Layout.fillHeight: true }

                // Window Mode Controls (Fullscreen F11)
                Button {
                    Layout.fillWidth: true
                    implicitHeight: 34
                    text: win.isFullscreen ? "✕ Оконный режим (F11)" : "⛶ На весь экран (F11)"
                    Material.background: theme.bgCardAlt
                    Material.foreground: theme.accent
                    Material.roundedScale: Math.min(8, theme.radius)
                    font.pixelSize: 11
                    onClicked: win.toggleFullscreen()
                }

                // Daemon Status Footer
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 82
                    radius: Math.min(10, theme.radius)
                    color: theme.bgCard
                    border.color: jarvis.connected ? theme.border : theme.danger
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 6
                        RowLayout {
                            spacing: 6
                            Rectangle {
                                width: 8; height: 8; radius: 4
                                color: jarvis.connected ? theme.success : theme.danger
                            }
                            Text {
                                text: jarvis.connected ? "Jarvis Core активен" : "Jarvis Core остановлен"
                                color: theme.textPrimary
                                font.pixelSize: 11
                                font.bold: true
                            }
                        }
                        Button {
                            Layout.fillWidth: true
                            implicitHeight: 30
                            text: jarvis.connected ? "Остановить ядро" : "Запустить ядро"
                            Material.background: jarvis.connected ? theme.bgCardAlt : theme.accent
                            Material.foreground: jarvis.connected ? theme.textSecondary : theme.accentForeground
                            Material.roundedScale: Math.min(6, theme.radius)
                            font.pixelSize: 11
                            onClicked: jarvis.connected ? jarvis.stopDaemon() : jarvis.startDaemon()
                        }
                    }
                }
            }
        }

        // Main Content Area
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            StackLayout {
                anchors.fill: parent
                anchors.margins: 12
                currentIndex: win.currentTab

                HudView {}
                PermissionsView {}
                CommandsView {}
                VoiceAiView {}
                TasksConsoleView {}
                CustomizeView {}
            }

            // Floating Toast Notification
            Rectangle {
                visible: jarvis.toastMessage.length > 0
                anchors.bottom: parent.bottom
                anchors.right: parent.right
                anchors.margins: 20
                radius: Math.min(10, theme.radius)
                color: theme.bgCardAlt
                border.color: theme.accent
                border.width: 1
                implicitWidth: toastLbl.implicitWidth + 28
                implicitHeight: 38
                z: 100

                Text {
                    id: toastLbl
                    anchors.centerIn: parent
                    text: jarvis.toastMessage
                    color: theme.textPrimary
                    font.pixelSize: 12
                    font.bold: true
                }
            }
        }
    }
}
