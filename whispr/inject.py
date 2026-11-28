"""Insert dictated text into whatever window has focus.

Backends, tried in order depending on the session:
  * Wayland: wtype (virtual-keyboard protocol), paste via clipboard + Ctrl+V
  * X11:     xdotool
  * uinput:  ydotool (works on GNOME Wayland and anywhere else)

Pasting is preferred because it is instant and handles long text; typing is the
fallback when the clipboard path is unavailable.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time

from . import config


class InjectError(RuntimeError):
    pass


TERMINALS = {
    "kitty",
    "alacritty",
    "foot",
    "wezterm",
    "org.wezfurlong.wezterm",
    "konsole",
    "gnome-terminal",
    "gnome-terminal-server",
    "com.mitchellh.ghostty",
    "ghostty",
    "xterm",
    "urxvt",
    "st",
    "terminator",
    "tilix",
    "kgx",
    "blackbox",
    "org.gnome.console",
    "io.elementary.terminal",
    "hyper",
    "tabby",
}


def session_kind() -> str:
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def _run(cmd: list[str], stdin: bytes | None = None, timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


# --------------------------------------------------------------------------- #
# Clipboard helpers
# --------------------------------------------------------------------------- #


def clipboard_read() -> str:
    for binary, cmd in (
        ("wl-paste", ["wl-paste", "--no-newline"]),
        ("xclip", ["xclip", "-selection", "clipboard", "-o"]),
        ("xsel", ["xsel", "--clipboard", "--output"]),
    ):
        if not shutil.which(binary):
            continue
        try:
            result = _run(cmd, timeout=3)
            if result.returncode == 0:
                return result.stdout.decode("utf-8", "replace")
        except Exception:
            continue
    return ""


def clipboard_write(text: str) -> bool:
    for binary, cmd in (
        ("wl-copy", ["wl-copy", "--type", "text/plain;charset=utf-8"]),
        ("xclip", ["xclip", "-selection", "clipboard"]),
        ("xsel", ["xsel", "--clipboard", "--input"]),
    ):
        if not shutil.which(binary):
            continue
        try:
            # wl-copy forks a child that keeps serving the selection and
            # inherits our pipes; capturing them made every dictation wait for
            # the full timeout before pasting anything.
            result = subprocess.run(
                cmd,
                input=text.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                start_new_session=True,
            )
            if result.returncode == 0:
                return True
        except Exception:
            continue
    return False


# --------------------------------------------------------------------------- #
# Active window
# --------------------------------------------------------------------------- #


def active_window_class() -> str:
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        try:
            result = _run(["hyprctl", "activewindow", "-j"], timeout=2)
            data = json.loads(result.stdout.decode("utf-8", "replace") or "{}")
            return str(data.get("class") or data.get("initialClass") or "")
        except Exception:
            return ""
    for tool, args in (
        ("swaymsg", ["swaymsg", "-t", "get_tree"]),
    ):
        if shutil.which(tool) and os.environ.get("SWAYSOCK"):
            try:
                tree = json.loads(_run(args, timeout=2).stdout.decode("utf-8", "replace"))
                node = _sway_focused(tree)
                if node:
                    return str(node.get("app_id") or node.get("name") or "")
            except Exception:
                return ""
    return ""


def _sway_focused(node: dict) -> dict | None:
    if node.get("focused"):
        return node
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        found = _sway_focused(child)
        if found:
            return found
    return None


def is_terminal(window_class: str) -> bool:
    return window_class.lower() in TERMINALS


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #


# evdev key codes. ydotool writes straight into the kernel's uinput device, so
# the chord lands on the physical key position whatever the layout is --
# wtype instead looks keysyms up in the compositor keymap and mangles text on
# non-US layouts (on a German one it types "12234536278490..." for a sentence).
_KEY_CODES = {
    "ctrl": 29,
    "control": 29,
    "shift": 42,
    "alt": 56,
    "super": 125,
    "meta": 125,
    "v": 47,
    "insert": 110,
}


def _hyprctl_layout() -> str:
    if not (os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl")):
        return ""
    try:
        result = _run(["hyprctl", "getoption", "input:kb_layout"], timeout=2)
        first = result.stdout.decode("utf-8", "replace").strip().splitlines()[0]
        return first.split(":", 1)[-1].strip().lower()
    except Exception:
        return ""


def _wtype_is_trustworthy() -> bool:
    """wtype only types correctly when the keymap is the layout it assumes."""
    layout = _hyprctl_layout()
    if not layout:
        return True  # not Hyprland: no evidence either way
    return layout.startswith("us") or layout.startswith("gb")


def _ydotool_available() -> bool:
    return shutil.which("ydotool") is not None


def _ydotool_key(shortcut: str) -> None:
    """Send a chord through uinput, by key code (layout independent)."""
    parts = [p.strip().lower() for p in shortcut.split("+") if p.strip()]
    if len(parts) < 2:
        raise InjectError(f"unsupported shortcut: {shortcut}")
    codes = []
    for part in parts:
        code = _KEY_CODES.get(part)
        if code is None:
            raise InjectError(f"unsupported key: {part}")
        codes.append(code)
    sequence = [f"{code}:1" for code in codes[:-1]]
    sequence += [f"{codes[-1]}:1", f"{codes[-1]}:0"]
    sequence += [f"{code}:0" for code in reversed(codes[:-1])]
    result = _run(["ydotool", "key", *sequence], timeout=5)
    if result.returncode != 0:
        raise InjectError(result.stderr.decode("utf-8", "replace").strip() or "ydotool failed")


def _wtype_type(text: str) -> None:
    """Type text with wtype, sending Return for each newline."""
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line:
            result = _run(["wtype", "-"], stdin=line.encode(), timeout=30)
            if result.returncode != 0:
                raise InjectError(result.stderr.decode("utf-8", "replace").strip())
        if index != len(lines) - 1:
            result = _run(["wtype", "-k", "Return"], timeout=5)
            if result.returncode != 0:
                raise InjectError(result.stderr.decode("utf-8", "replace").strip())


def _wtype_key(shortcut: str) -> None:
    """Send a key chord like ctrl+v or ctrl+shift+v through wtype."""
    parts = [p.strip().lower() for p in shortcut.split("+") if p.strip()]
    if not parts:
        raise InjectError("empty paste shortcut")
    modifiers, key = parts[:-1], parts[-1]
    mod_map = {
        "ctrl": "ctrl",
        "control": "ctrl",
        "shift": "shift",
        "alt": "alt",
        "super": "logo",
        "meta": "logo",
    }
    cmd = ["wtype"]
    for mod in modifiers:
        mapped = mod_map.get(mod)
        if not mapped:
            raise InjectError(f"unsupported modifier: {mod}")
        cmd += ["-M", mapped]
    cmd += ["-k", key]
    for mod in reversed(modifiers):
        cmd += ["-m", mod_map[mod]]
    result = _run(cmd, timeout=10)
    if result.returncode != 0:
        raise InjectError(result.stderr.decode("utf-8", "replace").strip())


def _send_shortcut(shortcut: str) -> None:
    """Fire one chord, trying the backends that actually work on this box."""
    errors: list[str] = []
    if _ydotool_available():
        try:
            _ydotool_key(shortcut)
            return
        except Exception as exc:
            errors.append(f"ydotool: {exc}")
    if shutil.which("wtype"):
        try:
            _wtype_key(shortcut)
            return
        except Exception as exc:
            errors.append(f"wtype: {exc}")
    if shutil.which("xdotool"):
        try:
            result = _run(["xdotool", "key", "--clearmodifiers", shortcut], timeout=5)
            if result.returncode != 0:
                raise InjectError(result.stderr.decode("utf-8", "replace").strip())
            return
        except Exception as exc:
            errors.append(f"xdotool: {exc}")
    raise InjectError("; ".join(errors) or "no keyboard backend available")


def _paste_via_clipboard(text: str, cfg: config.Config, window_class: str) -> None:
    restore = bool(cfg.get("inject.restore_clipboard", True))
    previous = clipboard_read() if restore else ""
    if not clipboard_write(text):
        raise InjectError("no clipboard tool available")
    # The clipboard owner is a separate process; pasting before it has the
    # text is what made an earlier build paste whatever was copied before.
    for _ in range(12):
        if clipboard_read().strip() == text.strip():
            break
        time.sleep(0.02)
    else:
        raise InjectError("clipboard did not take the text")
    shortcut = str(cfg.get("inject.paste_shortcut", "ctrl+v"))
    if is_terminal(window_class):
        shortcut = str(cfg.get("inject.terminal_paste_shortcut", "ctrl+shift+v"))
    try:
        _send_shortcut(shortcut)
    finally:
        # Only give the old clipboard back if nothing else claimed it in the
        # meantime, otherwise a quick copy by the user would be overwritten.
        # Done off-thread so the pill is not held on screen for it.
        if previous:
            delay = float(cfg.get("inject.restore_delay", 0.35))

            def restore() -> None:
                time.sleep(delay)
                if clipboard_read().strip() == text.strip():
                    clipboard_write(previous)

            threading.Thread(target=restore, name="clipboard-restore", daemon=True).start()


def _ydotool_type(text: str, delay_ms: int) -> None:
    if not shutil.which("ydotool"):
        raise InjectError("ydotool not installed")
    result = _run(
        ["ydotool", "type", "--key-delay", str(max(0, delay_ms)), "--", text],
        timeout=60,
    )
    if result.returncode != 0:
        raise InjectError(result.stderr.decode("utf-8", "replace").strip() or "ydotool failed")


def _type_with_best_backend(text: str, delay_ms: int) -> None:
    """Type the text with the backend that is correct on this layout."""
    errors: list[str] = []
    order: list[tuple[str, callable]] = []
    if session_kind() == "x11" and shutil.which("xdotool"):
        order.append(("xdotool", lambda: _xdotool_type(text, delay_ms)))
    if _ydotool_available():
        order.append(("ydotool", lambda: _ydotool_type(text, delay_ms)))
    if session_kind() == "wayland" and shutil.which("wtype") and _wtype_is_trustworthy():
        order.append(("wtype", lambda: _wtype_type(text)))
    for name, fn in order:
        try:
            fn()
            return
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise InjectError("; ".join(errors) or "no typing backend available")


def _xdotool_type(text: str, delay_ms: int) -> None:
    if not shutil.which("xdotool"):
        raise InjectError("xdotool not installed")
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line:
            result = _run(
                ["xdotool", "type", "--clearmodifiers", "--delay", str(max(0, delay_ms)), "--", line],
                timeout=60,
            )
            if result.returncode != 0:
                raise InjectError(result.stderr.decode("utf-8", "replace").strip())
        if index != len(lines) - 1:
            _run(["xdotool", "key", "--clearmodifiers", "Return"], timeout=5)


def available_methods() -> dict[str, bool]:
    kind = session_kind()
    return {
        "wtype": shutil.which("wtype") is not None and kind == "wayland",
        "xdotool": shutil.which("xdotool") is not None and kind == "x11",
        "ydotool": shutil.which("ydotool") is not None,
        "clipboard": shutil.which("wl-copy") is not None or shutil.which("xclip") is not None
        or shutil.which("xsel") is not None,
    }


def resolve_method(cfg: config.Config) -> str:
    method = str(cfg.get("inject.method", "auto")).lower()
    if method in ("paste", "type"):
        return method
    if method in ("wtype", "xdotool", "ydotool"):
        return method
    kind = session_kind()
    if kind == "wayland" and shutil.which("wtype"):
        return "paste" if available_methods()["clipboard"] else "type"
    if kind == "x11" and shutil.which("xdotool"):
        return "type"
    if shutil.which("ydotool"):
        return "ydotool"
    raise InjectError(
        "no text injection backend found (install wtype on Wayland or xdotool on X11)"
    )


def inject(text: str, cfg: config.Config) -> str:
    """Insert text into the focused app. Returns the method used."""
    if not text:
        return "none"
    method = resolve_method(cfg)
    window_class = active_window_class()
    delay = int(cfg.get("inject.type_delay_ms", 2))
    errors: list[str] = []

    attempts: list[tuple[str, callable]] = []
    if method == "paste":
        attempts.append(("paste", lambda: _paste_via_clipboard(text, cfg, window_class)))
        attempts.append(("type", lambda: _type_with_best_backend(text, delay)))
    elif method == "type":
        attempts.append(("type", lambda: _type_with_best_backend(text, delay)))
    elif method == "xdotool":
        attempts.append(("xdotool", lambda: _xdotool_type(text, delay)))
    elif method == "ydotool":
        attempts.append(("ydotool", lambda: _ydotool_type(text, delay)))

    for name, fn in attempts:
        try:
            fn()
            return name
        except Exception as exc:  # try the next strategy
            errors.append(f"{name}: {exc}")

    # Last-ditch cross-backend attempts.
    try:
        if _ydotool_available() and method != "ydotool":
            _ydotool_type(text, delay)
            return "ydotool"
        if session_kind() == "wayland" and shutil.which("wtype") and method != "type":
            if _wtype_is_trustworthy():
                _wtype_type(text)
                return "type"
    except Exception as exc:
        errors.append(str(exc))

    raise InjectError("could not insert text (" + "; ".join(errors) + ")")
