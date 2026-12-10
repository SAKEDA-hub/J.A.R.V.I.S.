import QtQuick

Item {
    id: root
    property string stateName: "idle"
    property real audioLevel: 0.0
    property real intensity: 0.85
    property bool connected: false
    property bool wakeWordActive: true
    signal clicked()

    implicitWidth: 230
    implicitHeight: 230

    property real phase: 0.0
    property real smoothLevel: 0.0

    readonly property color activeColor: {
        if (!connected) return "#54637A"
        if (stateName === "listening") return theme.success
        if (stateName === "thinking") return theme.warning
        if (stateName === "awaiting_confirmation") return theme.danger
        if (stateName === "error") return theme.danger
        return theme.accent
    }

    Timer {
        interval: 33
        running: root.visible
        repeat: true
        onTriggered: {
            const speed = stateName === "thinking" ? 0.095
                        : stateName === "listening" ? 0.065
                        : stateName === "speaking" ? 0.075
                        : 0.025
            root.phase = (root.phase + speed) % (Math.PI * 200)
            const target = stateName === "speaking"
                ? (0.35 + 0.25 * Math.abs(Math.sin(root.phase * 3.1)))
                : root.audioLevel
            root.smoothLevel = root.smoothLevel * 0.72 + target * 0.28
            canvas.requestPaint()
        }
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        antialiasing: true

        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const w = width
            const h = height
            const cx = w / 2
            const cy = h / 2
            const baseR = Math.min(w, h) * 0.36
            const pulse = 1.0 + root.smoothLevel * 0.14 + Math.sin(root.phase * 1.4) * 0.02 * root.intensity

            // Ambient radial halo
            const grad = ctx.createRadialGradient(cx, cy, baseR * 0.15, cx, cy, baseR * 1.38 * pulse)
            const c = root.activeColor
            grad.addColorStop(0.0, Qt.rgba(c.r, c.g, c.b, 0.34 * root.intensity))
            grad.addColorStop(0.55, Qt.rgba(c.r, c.g, c.b, 0.10 * root.intensity))
            grad.addColorStop(1.0, Qt.rgba(c.r, c.g, c.b, 0.0))
            ctx.fillStyle = grad
            ctx.beginPath()
            ctx.arc(cx, cy, baseR * 1.38 * pulse, 0, Math.PI * 2)
            ctx.fill()

            // Outer segmented HUD ring
            ctx.save()
            ctx.translate(cx, cy)
            ctx.rotate(root.phase * 0.45)
            ctx.lineWidth = 3.0
            for (let i = 0; i < 8; ++i) {
                const a0 = i * (Math.PI / 4) + 0.08
                const a1 = a0 + (Math.PI / 4) - 0.22
                ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, (i % 2 === 0 ? 0.85 : 0.35) * root.intensity)
                ctx.beginPath()
                ctx.arc(0, 0, baseR * 1.12, a0, a1)
                ctx.stroke()
            }
            ctx.restore()

            // Counter-rotating technical inner ring
            ctx.save()
            ctx.translate(cx, cy)
            ctx.rotate(-root.phase * 0.75)
            ctx.lineWidth = 2.0
            for (let j = 0; j < 12; ++j) {
                const a0 = j * (Math.PI / 6) + 0.05
                const a1 = a0 + (Math.PI / 6) - 0.20
                ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.55 * root.intensity)
                ctx.beginPath()
                ctx.arc(0, 0, baseR * 0.86, a0, a1)
                ctx.stroke()
            }
            ctx.restore()

            // Reactive voice waveform bars around perimeter
            const bars = 36
            ctx.save()
            ctx.translate(cx, cy)
            for (let b = 0; b < bars; ++b) {
                const ang = (b / bars) * Math.PI * 2
                const wave = Math.abs(Math.sin(ang * 3 + root.phase * 2.4))
                const extra = (4 + wave * 18 * root.smoothLevel + (root.stateName === "listening" ? 5 : 1)) * root.intensity
                const r1 = baseR * 0.64
                const r2 = r1 + extra
                ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.72)
                ctx.lineWidth = 2.2
                ctx.beginPath()
                ctx.moveTo(Math.cos(ang) * r1, Math.sin(ang) * r1)
                ctx.lineTo(Math.cos(ang) * r2, Math.sin(ang) * r2)
                ctx.stroke()
            }
            ctx.restore()

            // Core Arc Reactor disc
            const coreGrad = ctx.createRadialGradient(cx, cy, 4, cx, cy, baseR * 0.56)
            coreGrad.addColorStop(0.0, "#FFFFFF")
            coreGrad.addColorStop(0.28, Qt.rgba(c.r, c.g, c.b, 0.92))
            coreGrad.addColorStop(0.85, Qt.rgba(c.r, c.g, c.b, 0.25))
            coreGrad.addColorStop(1.0, Qt.rgba(c.r, c.g, c.b, 0.05))
            ctx.fillStyle = coreGrad
            ctx.beginPath()
            ctx.arc(cx, cy, baseR * 0.56 * pulse, 0, Math.PI * 2)
            ctx.fill()

            ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.9)
            ctx.lineWidth = 2.0
            ctx.beginPath()
            ctx.arc(cx, cy, baseR * 0.56 * pulse, 0, Math.PI * 2)
            ctx.stroke()
        }
    }

    Column {
        anchors.centerIn: parent
        spacing: 2
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: !root.connected ? "OFFLINE"
                : root.stateName === "listening" ? "СЛУШАЮ"
                : root.stateName === "thinking" ? "ДУМАЮ"
                : root.stateName === "speaking" ? "ГОВОРЮ"
                : root.stateName === "awaiting_confirmation" ? "ПОДТВЕРДИТЬ"
                : "J.A.R.V.I.S."
            color: "#FFFFFF"
            font.pixelSize: Math.max(13, Math.round(Math.min(root.width, root.height) * 0.068))
            font.bold: true
            font.letterSpacing: 2.0
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: !root.connected ? "Нажмите для запуска"
                : root.stateName === "listening" ? "Говорите..."
                : root.wakeWordActive ? "Скажите «Джарвис»"
                : "Нажмите или Space"
            color: "#D7ECFF"
            font.pixelSize: Math.max(10, Math.round(Math.min(root.width, root.height) * 0.042))
            opacity: 0.88
        }
    }

    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: root.clicked()
    }
}
