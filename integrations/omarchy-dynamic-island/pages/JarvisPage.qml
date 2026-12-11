import QtQuick
import "../components"

// Minimalist Iron Man Arc Reactor drop-down view inside Omarchy Dynamic Island.
Page {
  id: page

  property var island
  readonly property var j: island.jarvis
  readonly property color coreColor: !j.alive ? Theme.secondary
    : (j.dropDown || j.state === "listening") ? Theme.green
    : j.state === "thinking" ? "#F59E0B"
    : j.state === "awaiting_confirmation" || j.state === "error" ? Theme.red
    : "#38BDF8"

  implicitHeight: body.implicitHeight + 22

  Column {
    id: body
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    anchors.topMargin: 6
    spacing: 12

    // Centerpiece Animated J.A.R.V.I.S. Arc Reactor with rotating HUD rings
    Item {
      width: parent.width
      height: 132

      JarvisReactor {
        id: reactor
        anchors.centerIn: parent
        width: 130
        height: 130
        alive: page.j.alive
        stateName: page.j.dropDown && page.j.state !== "listening" ? "listening" : page.j.state
        audioLevel: page.j.audioLevel
        coreColor: page.coreColor
      }

      Column {
        anchors.centerIn: parent
        spacing: 1
        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          textFormat: Text.PlainText
          text: !page.j.alive ? "OFFLINE"
            : (page.j.dropDown || page.j.state === "listening") ? "СЛУШАЮ"
            : page.j.state === "thinking" ? "ДУМАЮ"
            : page.j.state === "speaking" ? "ГОВОРЮ"
            : page.j.state === "awaiting_confirmation" ? "ДОСТУП"
            : "J.A.R.V.I.S."
          color: "#FFFFFF"
          font.family: Theme.font
          font.pixelSize: 11
          font.weight: Font.Bold
          font.letterSpacing: 1.4
        }
      }

      MouseArea {
        anchors.fill: reactor
        cursorShape: Qt.PointingHandCursor
        onClicked: page.j.toggleTalk()
      }
    }

    // Crisp status subtitle
    Column {
      width: parent.width
      spacing: 3

      ShimmerText {
        anchors.horizontalCenter: parent.horizontalCenter
        label: !page.j.alive ? "Ядро остановлено"
          : (page.j.dropDown || page.j.state === "listening") ? "Слушаю вас, сэр…"
          : page.j.state === "thinking" ? "Выполняю команду…"
          : page.j.state === "speaking" ? "Отвечаю…"
          : page.j.state === "awaiting_confirmation" ? "Требуется подтверждение"
          : page.j.recentlyDone ? "Выполнено ✓"
          : "Голосовое ядро активно"
        running: page.shown && (page.j.dropDown || page.j.state === "listening" || page.j.state === "thinking")
        font.pixelSize: 14
        font.weight: Font.DemiBold
        baseColor: page.coreColor
        glowColor: "#FFFFFF"
      }

      Label {
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        text: page.j.hasPending
          ? page.j.pendingDescription
          : (page.j.lastReply !== "" && !page.j.dropDown && page.j.state === "idle" ? page.j.lastReply : page.j.status)
        font.pixelSize: 12
        color: Theme.secondary
        maximumLineCount: 4
        wrapMode: Text.WordWrap
      }
    }

    // Safety Confirmation Controls (shown ONLY when Jarvis asks for extra permission)
    Row {
      visible: page.j.hasPending
      width: parent.width
      spacing: 8

      IslandButton {
        width: (parent.width - 8) / 2
        size: 36
        text: "Подтвердить"
        tint: Theme.green
        prominent: true
        onClicked: page.j.confirm()
      }
      IslandButton {
        width: (parent.width - 8) / 2
        size: 36
        text: "Отмена"
        tint: Theme.red
        onClicked: page.j.cancel()
      }
    }

    // Mid-task Abort & Shutdown Row (visible immediately whenever Jarvis is busy)
    Row {
      visible: page.j.alive && !page.j.hasPending && page.j.busy
      width: parent.width
      spacing: 8

      IslandButton {
        width: (parent.width - 8) / 2
        size: 36
        fontSize: 13
        text: "Прервать"
        tint: Theme.red
        prominent: true
        onClicked: page.j.abortTask()
      }

      IslandButton {
        width: (parent.width - 8) / 2
        size: 36
        fontSize: 13
        text: "Шатдаун"
        tint: Theme.red
        onClicked: page.j.shutdownCore()
      }
    }

    // Compact action row (idle or offline)
    Row {
      visible: !page.j.hasPending && !page.j.busy
      width: parent.width
      spacing: 8

      IslandButton {
        width: page.j.alive ? (parent.width - 16) / 3 : parent.width
        size: 34
        fontSize: 13
        text: !page.j.alive ? "Запустить ядро" : "Говорить"
        tint: page.coreColor
        prominent: true
        onClicked: page.j.toggleTalk()
      }

      IslandButton {
        visible: page.j.alive
        width: (parent.width - 16) / 3
        size: 34
        fontSize: 12
        text: page.j.wakeWord ? "«Джарвис»: ВКЛ" : "«Джарвис»: ВЫКЛ"
        tint: page.j.wakeWord ? Theme.green : Theme.secondary
        onClicked: page.j.toggleWakeWord()
      }

      IslandButton {
        visible: page.j.alive
        width: (parent.width - 16) / 3
        size: 34
        fontSize: 12
        text: "Шатдаун"
        tint: Theme.red
        onClicked: page.j.shutdownCore()
      }
    }
  }
}
