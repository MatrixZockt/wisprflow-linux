"""Tiny newline-delimited JSON protocol over a Unix socket.

Used by the CLI to talk to the daemon (`whispr toggle`, `whispr status`, ...).
"""

from __future__ import annotations

import json
import socket
from typing import Any

from . import config


class IPCError(RuntimeError):
    pass


def request(payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    path = config.socket_path()
    if not path.exists():
        raise IPCError("daemon is not running (start it with: whispr daemon)")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(path))
        sock.sendall((json.dumps(payload) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        if not data.strip():
            raise IPCError("daemon closed the connection without a response")
        return json.loads(data.decode("utf-8", "replace"))
    finally:
        sock.close()


def send(command: str, **kwargs: Any) -> dict[str, Any]:
    return request({"cmd": command, **kwargs})


def is_running() -> bool:
    try:
        reply = request({"cmd": "ping"}, timeout=2.0)
        return bool(reply.get("ok"))
    except Exception:
        return False
