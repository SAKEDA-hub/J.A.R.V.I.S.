"""End-to-end IPC daemon test covering snapshot, ask, live config updates, and .env security."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest

from jarvis.core.daemon import JarvisDaemon


async def _ipc_roundtrip(sock: Path, payload: dict) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(sock))
    try:
        snapshot_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
        assert json.loads(snapshot_line.decode())["type"] == "snapshot"
        payload["req_id"] = "t1"
        writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await writer.drain()
        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            msg = json.loads(line.decode("utf-8"))
            if msg.get("req_id") == "t1":
                return msg
    finally:
        writer.close()
        await writer.wait_closed()


@pytest.mark.asyncio
async def test_daemon_ipc_and_secrets_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JARVIS_IPC_SOCKET", raising=False)
    src_cfg = Path(__file__).resolve().parents[1] / "config"
    shutil.copytree(src_cfg, tmp_path / "config")
    # Isolate IPC socket and WS port inside tmp_path so tests never touch a live daemon
    daemon = JarvisDaemon(root_dir=tmp_path, enable_audio_loops=False)
    daemon.cfg.save_config_patch(
        {"general": {"ws_port": 18765, "ipc_socket": "runtime/jarvis.ipc"}}
    )
    daemon._ipc_path = daemon.cfg.ipc_socket_path()
    daemon._island_state_path = daemon._ipc_path.parent / "jarvis-island.json"

    await daemon.start()
    try:
        sock = tmp_path / "runtime" / "jarvis.ipc"
        assert sock.exists()

        # 1. Ask a Tier 0 command over IPC
        resp = await _ipc_roundtrip(sock, {"cmd": "ask", "text": "который час", "speak": False})
        assert resp["ok"] is True
        assert resp["tier"] == "L0"

        # 2. Update theme & persona live
        upd = await _ipc_roundtrip(
            sock,
            {"cmd": "update_config", "patch": {"persona": {"user_title": "босс"}, "ui": {"theme_preset": "stark_gold"}}},
        )
        assert upd["ok"] is True
        assert daemon.cfg.config["persona"]["user_title"] == "босс"

        # 3. Update secret -> stored chmod 600 and returned masked
        sec = await _ipc_roundtrip(sock, {"cmd": "update_secrets", "secrets": {"GEMINI_API_KEY": "sk-test-secret-9988"}})
        assert sec["ok"] is True
        assert sec["secrets"]["GEMINI_API_KEY"]["configured"] is True
        assert "9988" in sec["secrets"]["GEMINI_API_KEY"]["preview"]
        assert "sk-test" not in sec["secrets"]["GEMINI_API_KEY"]["preview"]
        mode = os.stat(tmp_path / ".env").st_mode & 0o777
        assert mode == 0o600
    finally:
        await daemon.stop()
