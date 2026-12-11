"""Lightweight CLI controller (`jarvis-ctl`) talking to Jarvis Core via Unix IPC."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from jarvis.core.config_manager import ConfigManager


async def send_ipc_request(payload: dict, socket_path: Path) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(socket_path))
    try:
        # Read initial snapshot line
        await asyncio.wait_for(reader.readline(), timeout=3.0)
        req_id = "cli-1"
        payload["req_id"] = req_id
        writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await writer.drain()

        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=45.0)
            if not line:
                return {"ok": False, "message": "Connection closed"}
            msg = json.loads(line.decode("utf-8"))
            if msg.get("req_id") == req_id:
                return msg
    finally:
        writer.close()
        await writer.wait_closed()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis-ctl", description="Control J.A.R.V.I.S. Core daemon")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("ptt", help="Toggle Push-to-Talk voice listening")
    ask_p = sub.add_parser("ask", help="Send a text command to Jarvis")
    ask_p.add_argument("text", nargs="+", help="Command text")
    ask_p.add_argument("--no-speak", action="store_true", help="Do not play TTS")
    sub.add_parser("confirm", help="Confirm pending Redlist action")
    sub.add_parser("cancel", help="Cancel pending Redlist action")
    sub.add_parser("mute", help="Toggle microphone mute")
    sub.add_parser("quiet", help="Stop TTS playback immediately")
    abort_p = sub.add_parser("abort", help="Abort active task, voice capture, and playback immediately")
    abort_p.add_argument("--all", action="store_true", help="Also cancel background Tier 2 tasks")
    sub.add_parser("wake", help="Toggle hands-free wake word")
    sub.add_parser("status", help="Show daemon status")
    sub.add_parser("stop", help="Stop Jarvis Core daemon immediately")
    sub.add_parser("shutdown", help="Immediate shutdown of Jarvis Core daemon (even mid-task)")

    args = parser.parse_args(argv)
    cfg = ConfigManager()
    sock = cfg.ipc_socket_path()
    if not sock.exists():
        print("J.A.R.V.I.S. Core не запущен. Запустите: ~/jarvis-assistant/scripts/jarvis", file=sys.stderr)
        return 1

    if args.action == "ptt":
        payload = {"cmd": "ptt"}
    elif args.action == "ask":
        payload = {"cmd": "ask", "text": " ".join(args.text), "speak": not args.no_speak}
    elif args.action == "confirm":
        payload = {"cmd": "confirm_pending"}
    elif args.action == "cancel":
        payload = {"cmd": "cancel_pending"}
    elif args.action == "mute":
        payload = {"cmd": "toggle_mute"}
    elif args.action == "quiet":
        payload = {"cmd": "stop_speaking"}
    elif args.action == "abort":
        payload = {"cmd": "abort_task", "cancel_background": bool(getattr(args, "all", False))}
    elif args.action == "wake":
        payload = {"cmd": "toggle_wake_word"}
    elif args.action == "status":
        payload = {"cmd": "ping"}
    elif args.action in ("stop", "shutdown"):
        payload = {"cmd": "shutdown_daemon"}
    else:
        return 1

    try:
        resp = asyncio.run(send_ipc_request(payload, sock))
    except Exception as exc:
        print(f"Ошибка связи с Jarvis Core: {exc}", file=sys.stderr)
        return 1

    if resp.get("reply"):
        print(resp["reply"])
    elif resp.get("message"):
        print(resp["message"])
    else:
        print(json.dumps(resp, ensure_ascii=False))
    return 0 if resp.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
