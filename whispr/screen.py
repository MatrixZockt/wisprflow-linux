"""Screen OCR context, matching what their client sends in `ocr_context`.

Their desktop client screenshots the focused window and sends the words it reads
as extra context for the formatter. On Linux that is `grim` (wlroots/Hyprland)
plus `tesseract`; both are honoured only when they are installed, so a machine
without them simply sends no OCR context.
"""

from __future__ import annotations

import json
import shutil
import subprocess

MAX_WORDS = 200


def _active_geometry() -> str:
    """`x,y wxh` of the focused window, or an empty string."""
    try:
        out = subprocess.run(
            ["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=3
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    if not out.strip().startswith("{"):
        return ""
    try:
        data = json.loads(out)
        x, y = data.get("at") or (0, 0)
        width, height = data.get("size") or (0, 0)
    except (json.JSONDecodeError, TypeError, ValueError):
        return ""
    if not width or not height:
        return ""
    return f"{int(x)},{int(y)} {int(width)}x{int(height)}"


def available() -> bool:
    return bool(shutil.which("grim") and shutil.which("tesseract"))


def ocr_words(limit: int = MAX_WORDS) -> list[str]:
    """Words visible in the focused window, or an empty list."""
    grim = shutil.which("grim")
    tesseract = shutil.which("tesseract")
    if not grim or not tesseract:
        return []
    geometry = _active_geometry()
    if not geometry:
        return []
    try:
        shot = subprocess.run(
            [grim, "-g", geometry, "-t", "png", "-"],
            capture_output=True,
            timeout=6,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if shot.returncode != 0 or not shot.stdout:
        return []
    try:
        read = subprocess.run(
            [tesseract, "stdin", "stdout", "--psm", "6"],
            input=shot.stdout,
            capture_output=True,
            timeout=12,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    text = read.stdout.decode("utf-8", "replace")
    words: list[str] = []
    seen: set[str] = set()
    for word in text.split():
        clean = "".join(ch for ch in word if ch.isalnum() or ch in "-'")
        if len(clean) < 2:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        words.append(clean)
        if len(words) >= limit:
            break
    return words
