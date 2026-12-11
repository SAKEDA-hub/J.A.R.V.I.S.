import QtQuick
import Quickshell
import Quickshell.Io

// Lightweight bridge to J.A.R.V.I.S. Core daemon via state JSON + jarvis-ctl.
Item {
  id: svc

  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || "/tmp"
  readonly property string jarvisRoot: (Quickshell.env("HOME") || "") + "/jarvis-assistant"
  readonly property string ctlBin: jarvisRoot + "/scripts/jarvis-ctl"
  readonly property string launcherBin: jarvisRoot + "/scripts/jarvis"

  property bool alive: false
  property string state: "offline"     // offline | idle | listening | thinking | speaking | awaiting_confirmation | error
  property bool dropDown: false        // true when Jarvis was woken and is actively listening
  property string status: "Ядро остановлено"
  property string lastReply: ""
  property bool wakeWord: true
  property bool micMuted: false
  property bool sysMicMuted: false
  property real audioLevel: 0.0
  property string pendingDescription: ""
  property string pendingId: ""
  property double doneAt: 0
  property double updatedAt: 0
  property double nowMs: Date.now()

  property string _lastHandledDoneKey: ""
  property string _lastPendingId: ""
  property bool _prevDropDown: false
  property string _prevState: "offline"

  readonly property bool hasPending: alive && pendingDescription !== ""
  readonly property bool busy: alive && (dropDown || state === "listening" || state === "thinking" || state === "speaking")
  readonly property bool recentlyDone: alive && !dropDown && state === "idle" && doneAt > 0 && (nowMs - doneAt) < 3800
  readonly property bool live: busy || hasPending || recentlyDone

  signal listeningStarted()
  signal listeningEnded()
  signal actionStarted()
  signal completed(string reply)
  signal confirmationNeeded(string description)
  signal confirmationResolved()

  function toggleTalk() {
    if (!alive) {
      startCore()
      return
    }
    Quickshell.execDetached([ctlBin, "ptt"])
  }
  function confirm() { Quickshell.execDetached([ctlBin, "confirm"]) }
  function cancel() { Quickshell.execDetached([ctlBin, "cancel"]) }
  function stopSpeaking() { Quickshell.execDetached([ctlBin, "quiet"]) }
  function abortTask() { Quickshell.execDetached([ctlBin, "abort", "--all"]) }
  function shutdownCore() { Quickshell.execDetached([ctlBin, "shutdown"]) }
  function toggleWakeWord() { Quickshell.execDetached([ctlBin, "wake"]) }
  function startCore() { Quickshell.execDetached([launcherBin, "daemon-bg"]) }

  function _applyJson(raw) {
    if (!raw || raw.trim() === "") return
    try {
      var d = JSON.parse(raw)
      if (!d || typeof d !== "object") return
      var isAlive = d.alive === true
      svc.alive = isAlive
      svc.state = isAlive ? String(d.state || "idle") : "offline"
      var nowDrop = isAlive && (d.drop_down === true || svc.state === "listening")
      svc.dropDown = nowDrop
      svc.status = String(d.status || "").substring(0, 140)
      svc.lastReply = String(d.last_reply || "").substring(0, 280)
      svc.wakeWord = d.wake_word !== false
      svc.micMuted = d.mic_muted === true
      svc.sysMicMuted = d.sys_mic_muted === true
      svc.audioLevel = Number(d.audio_level || 0)
      var pend = d.pending
      svc.pendingDescription = (pend && pend.description) ? String(pend.description).substring(0, 180) : ""
      svc.pendingId = (pend && pend.id) ? String(pend.id) : ""
      svc.doneAt = Number(d.done_at || 0)
      svc.updatedAt = Number(d.ts || Date.now())
      svc.nowMs = Date.now()

      // Auto-drop notch when Jarvis is woken/listening; smoothly retract once he finishes hearing!
      if (nowDrop && !svc._prevDropDown) {
        svc._prevDropDown = true
        svc.listeningStarted()
      } else if (!nowDrop && svc._prevDropDown) {
        svc._prevDropDown = false
        svc.listeningEnded()
      }

      // Whenever Jarvis begins executing/thinking/speaking an action, collapse any open Jarvis notch!
      var prevSt = svc._prevState
      svc._prevState = svc.state
      if (!nowDrop && (svc.state === "thinking" || svc.state === "speaking") && prevSt !== svc.state) {
        svc.actionStarted()
      }

      if (svc.hasPending && svc.pendingId !== "" && svc.pendingId !== svc._lastPendingId) {
        svc._lastPendingId = svc.pendingId
        svc.confirmationNeeded(svc.pendingDescription)
      } else if (!svc.hasPending && svc._lastPendingId !== "") {
        svc._lastPendingId = ""
        svc.confirmationResolved()
      }

      var doneKey = String(svc.doneAt) + ":" + svc.lastReply
      if (isAlive && svc.doneAt > 0 && svc.lastReply !== "" && doneKey !== svc._lastHandledDoneKey) {
        svc._lastHandledDoneKey = doneKey
        if ((Date.now() - svc.doneAt) < 4000) {
          svc.completed(svc.lastReply)
        }
      }
    } catch (e) {
      // Ignore partial JSON mid-write
    }
  }

  FileView {
    id: stateFile
    path: svc.runtimeDir + "/jarvis-island.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: svc._applyJson(text())
    onLoadFailed: {
      svc.alive = false
      svc.state = "offline"
      svc.dropDown = false
    }
  }

  // Fast fallback tick during active voice turns + gentle idle check
  Timer {
    interval: svc.busy || svc.recentlyDone ? 250 : 900
    repeat: true
    running: true
    onTriggered: {
      svc.nowMs = Date.now()
      stateFile.reload()
    }
  }
}
