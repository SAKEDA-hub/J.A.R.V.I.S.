import QtQuick

// Iron Man J.A.R.V.I.S. Arc Reactor with counter-rotating segmented HUD rings
// and reactive voice waveform bars (mirrors the desktop Studio reactor).
Item {
  id: orb

  property string stateName: "idle"   // offline | idle | listening | thinking | speaking | awaiting_confirmation | error
  property bool alive: true
  property bool compact: false
  property real audioLevel: 0.0
  property color coreColor: !alive ? Theme.secondary
    : stateName === "listening" ? Theme.green
    : stateName === "thinking" ? "#F59E0B"
    : stateName === "awaiting_confirmation" || stateName === "error" ? Theme.red
    : "#38BDF8"

  property real phase: 0.0
  property real smoothLevel: 0.0

  implicitWidth: compact ? 24 : 126
  implicitHeight: implicitWidth

  Timer {
    interval: 33
    running: orb.visible && !Theme.reduceMotion && orb.alive
    repeat: true
    onTriggered: {
      var speed = orb.stateName === "thinking" ? 0.105
                : orb.stateName === "listening" ? 0.072
                : orb.stateName === "speaking" ? 0.082
                : 0.028
      orb.phase = (orb.phase + speed) % (Math.PI * 200)
      var synthetic = orb.stateName === "speaking"
          ? (0.38 + 0.30 * Math.abs(Math.sin(orb.phase * 3.4)))
          : orb.stateName === "listening"
          ? (0.28 + 0.32 * Math.abs(Math.sin(orb.phase * 2.6 + 0.7)) + orb.audioLevel * 0.45)
          : orb.stateName === "thinking"
          ? (0.18 + 0.14 * Math.abs(Math.sin(orb.phase * 4.2)))
          : 0.04
      orb.smoothLevel = orb.smoothLevel * 0.70 + Math.min(1.0, synthetic) * 0.30
      canvas.requestPaint()
    }
  }

  onCoreColorChanged: canvas.requestPaint()
  onStateNameChanged: canvas.requestPaint()
  onWidthChanged: canvas.requestPaint()

  Canvas {
    id: canvas
    anchors.fill: parent
    antialiasing: true

    onPaint: {
      var ctx = getContext("2d")
      ctx.reset()
      var w = width
      var h = height
      if (w <= 2 || h <= 2) return
      var cx = w / 2
      var cy = h / 2
      var c = orb.coreColor
      var baseR = Math.min(w, h) * (orb.compact ? 0.40 : 0.36)
      var pulse = 1.0 + orb.smoothLevel * (orb.compact ? 0.08 : 0.12) + Math.sin(orb.phase * 1.5) * 0.02

      // Ambient radial halo
      var grad = ctx.createRadialGradient(cx, cy, baseR * 0.12, cx, cy, baseR * 1.38 * pulse)
      grad.addColorStop(0.0, Qt.rgba(c.r, c.g, c.b, orb.compact ? 0.40 : 0.34))
      grad.addColorStop(0.55, Qt.rgba(c.r, c.g, c.b, 0.10))
      grad.addColorStop(1.0, Qt.rgba(c.r, c.g, c.b, 0.0))
      ctx.fillStyle = grad
      ctx.beginPath()
      ctx.arc(cx, cy, baseR * 1.38 * pulse, 0, Math.PI * 2)
      ctx.fill()

      // Outer segmented HUD ring (clockwise)
      var outerSegs = orb.compact ? 4 : 8
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(orb.phase * 0.55)
      ctx.lineWidth = orb.compact ? 2.0 : 2.8
      for (var i = 0; i < outerSegs; ++i) {
        var a0 = i * (Math.PI * 2 / outerSegs) + 0.10
        var a1 = a0 + (Math.PI * 2 / outerSegs) - 0.28
        ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, (i % 2 === 0 ? 0.92 : 0.42))
        ctx.beginPath()
        ctx.arc(0, 0, baseR * 1.12, a0, a1)
        ctx.stroke()
      }
      ctx.restore()

      // Counter-rotating technical inner ring
      var innerSegs = orb.compact ? 6 : 12
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(-orb.phase * 0.92)
      ctx.lineWidth = orb.compact ? 1.5 : 1.9
      for (var j = 0; j < innerSegs; ++j) {
        var b0 = j * (Math.PI * 2 / innerSegs) + 0.06
        var b1 = b0 + (Math.PI * 2 / innerSegs) - 0.22
        ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.62)
        ctx.beginPath()
        ctx.arc(0, 0, baseR * 0.84, b0, b1)
        ctx.stroke()
      }
      ctx.restore()

      // Reactive voice waveform bars (expanded mode)
      if (!orb.compact) {
        var bars = 32
        ctx.save()
        ctx.translate(cx, cy)
        for (var k = 0; k < bars; ++k) {
          var ang = (k / bars) * Math.PI * 2
          var wave = Math.abs(Math.sin(ang * 3 + orb.phase * 2.6))
          var extra = 3 + wave * 13 * orb.smoothLevel + (orb.stateName === "listening" ? 4 : 1)
          var r1 = baseR * 0.62
          var r2 = r1 + extra
          ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.78)
          ctx.lineWidth = 2.0
          ctx.beginPath()
          ctx.moveTo(Math.cos(ang) * r1, Math.sin(ang) * r1)
          ctx.lineTo(Math.cos(ang) * r2, Math.sin(ang) * r2)
          ctx.stroke()
        }
        ctx.restore()
      }

      // Glowing core Arc Reactor disc
      var coreR = baseR * (orb.compact ? 0.50 : 0.54) * pulse
      var coreGrad = ctx.createRadialGradient(cx, cy, 1, cx, cy, coreR)
      coreGrad.addColorStop(0.0, "#FFFFFF")
      coreGrad.addColorStop(0.32, Qt.rgba(c.r, c.g, c.b, 0.92))
      coreGrad.addColorStop(0.85, Qt.rgba(c.r, c.g, c.b, 0.24))
      coreGrad.addColorStop(1.0, Qt.rgba(c.r, c.g, c.b, 0.04))
      ctx.fillStyle = coreGrad
      ctx.beginPath()
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2)
      ctx.fill()

      ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.92)
      ctx.lineWidth = orb.compact ? 1.2 : 1.8
      ctx.beginPath()
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2)
      ctx.stroke()
    }
  }
}
