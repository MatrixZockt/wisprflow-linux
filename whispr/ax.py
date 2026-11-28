"""Client for the AT-SPI context helper.

The daemon runs in a virtualenv without PyGObject, so ``axhelper.py`` is started
with the system interpreter once and answers JSON lines for each dictation.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import threading
from pathlib import Path
from typing import Any

_HELPER = Path(__file__).with_name("axhelper.py")


def resolve_python() -> str:
    for candidate in (os.environ.get("WHISPR_PYTHON", ""), "/usr/bin/python3", "python3"):
        if candidate and (os.path.sep not in candidate or Path(candidate).exists()):
            return candidate
    return "python3"


class Context:
    """A long-lived accessibility reader with a hard timeout."""

    def __init__(self, python: str = "", script: Path | None = None) -> None:
        self.python = python or resolve_python()
        self.script = script or _HELPER
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._broken = False

    def _start(self) -> bool:
        if self._broken or not self.script.exists():
            return False
        try:
            self._proc = subprocess.Popen(
                [self.python, str(self.script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except OSError:
            self._broken = True
            return False
        return True

    def _stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass

    def context(self, app: str = "", timeout: float = 2.5) -> dict[str, Any] | None:
        """Focused field details, or None when AT-SPI has nothing to say."""
        with self._lock:
            if self._broken:
                return None
            if self._proc is None or self._proc.poll() is not None:
                self._stop()
                if not self._start():
                    return None
            proc = self._proc
            assert proc is not None and proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(json.dumps({"cmd": "context", "app": app}) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                self._stop()
                return None
            try:
                ready, _, _ = select.select([proc.stdout], [], [], timeout)
            except (OSError, ValueError):
                self._stop()
                return None
            if not ready:
                # The helper is stuck on a dead accessibility bus; restart it.
                self._stop()
                return None
            try:
                line = proc.stdout.readline()
            except (OSError, ValueError):
                self._stop()
                return None
            if not line:
                self._stop()
                return None
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                return None
            if not isinstance(data, dict) or not data.get("ok"):
                return None
            return data

    def close(self) -> None:
        with self._lock:
            self._stop()


def to_textbox(ctx: dict[str, Any] | None) -> dict[str, Any] | None:
    """Turn the helper's answer into the request's textbox_contents shape."""
    if not ctx or not ctx.get("ok"):
        return None
    return {
        "contents": str(ctx.get("contents") or ""),
        "beforeText": str(ctx.get("beforeText") or ""),
        "selectedText": str(ctx.get("selectedText") or ""),
        "afterText": str(ctx.get("afterText") or ""),
        "accessibilityIsFunctioning": True,
        "couldNotGetTextBoxInfo": False,
        "isEditable": bool(ctx.get("editable")),
    }
