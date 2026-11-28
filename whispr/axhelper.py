"""Accessibility context for dictation, read through AT-SPI.

Their Windows/macOS client asks the operating system for the focused text field
through the accessibility API and sends the text around the caret as
``context.textbox_contents``. Linux exposes the same information through AT-SPI
(the accessibility bus), which GTK, Qt and LibreOffice implement.

This module is a standalone helper because the daemon runs in a virtualenv
without PyGObject; it is executed with the system interpreter and speaks one
JSON object per line over stdin/stdout. ``whispr/ax.py`` is the client.

Keep the pure helpers at the top free of gi imports so they can be unit tested.
"""

from __future__ import annotations

import json
import subprocess
import sys

TEXT_ROLES = {"entry", "text", "password text", "document text", "paragraph"}
# A terminal has no text field to read, but its role still tells the client
# which paste chord to send: ctrl+v is quoted-insert in a shell, not paste.
TERMINAL_ROLES = {"terminal"}
SECURE_ROLES = {"password text"}
CONTENTS_LIMIT = 500
AFTER_LIMIT = 200


def clip_context(text: str, caret: int, selection: tuple[int, int] | None = None) -> dict:
    """Split a field's text around the caret the way their client does."""
    text = text or ""
    caret = max(0, min(int(caret), len(text)))
    selected = ""
    if selection:
        start, end = selection
        start = max(0, min(int(start), len(text)))
        end = max(start, min(int(end), len(text)))
        selected = text[start:end]
    before = text[:caret][-CONTENTS_LIMIT:]
    after = text[caret:][:AFTER_LIMIT]
    contents = (before + after)[: CONTENTS_LIMIT + AFTER_LIMIT]
    return {
        "contents": contents,
        "beforeText": before,
        "afterText": after,
        "selectedText": selected,
        "caretOffset": caret,
    }


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def active_window_class() -> str:
    """Focused window class from the compositor, used to pick the right app."""
    out = _run(["hyprctl", "activewindow", "-j"])
    if out.strip().startswith("{"):
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = {}
        return str(data.get("class") or data.get("initialClass") or "")
    return ""


def _normalize(value: str) -> str:
    return "".join(ch for ch in (value or "").lower() if ch.isalnum())


def _matches(app_name: str, window_class: str) -> bool:
    app = _normalize(app_name)
    window = _normalize(window_class)
    if not app or not window:
        return False
    return app in window or window in app


def _gi():
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    return Atspi


def _states(node, Atspi) -> set[str]:
    try:
        return {state.value_nick for state in node.get_state_set().get_states()}
    except Exception:  # noqa: BLE001
        return set()


def _walk(node, Atspi, depth: int = 0, limit: int = 20):
    if depth > limit:
        return
    yield node
    try:
        for index in range(node.get_child_count()):
            child = node.get_child_at_index(index)
            if child is None:
                continue
            yield from _walk(child, Atspi, depth + 1, limit)
    except Exception:  # noqa: BLE001
        return


def _read(node, Atspi) -> dict | None:
    """Text, caret and selection from a node that implements the Text interface."""
    try:
        count = Atspi.Text.get_character_count(node)
        caret = Atspi.Text.get_caret_offset(node)
    except Exception:  # noqa: BLE001
        return None
    if count < 0:
        return None
    try:
        text = Atspi.Text.get_text(node, 0, int(count))
    except Exception:  # noqa: BLE001
        text = ""
    selection = None
    try:
        if Atspi.Text.get_n_selections(node) > 0:
            bounds = Atspi.Text.get_selection(node, 0)
            selection = (int(bounds.start_offset), int(bounds.end_offset))
    except Exception:  # noqa: BLE001
        selection = None
    if caret < 0:
        caret = int(count)
    return {"text": text or "", "caret": caret, "selection": selection}


def _app_of(node):
    try:
        app = node.get_application()
        return app.get_name() if app else ""
    except Exception:  # noqa: BLE001
        return ""


def context(app_hint: str = "") -> dict:
    """The focused field, or one in the active window, as their client sends it."""
    Atspi = _gi()
    try:
        Atspi.init()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"AT-SPI unavailable: {exc}"}
    desktop = Atspi.get_desktop(0)
    focused = None
    terminal_node = None
    candidates = []
    for node in _walk(desktop, Atspi):
        role = ""
        try:
            role = node.get_role_name() or ""
        except Exception:  # noqa: BLE001
            continue
        if role not in TEXT_ROLES:
            if role in TERMINAL_ROLES and "focused" in _states(node, Atspi):
                terminal_node = node
            continue
        states = _states(node, Atspi)
        if "focused" in states:
            focused = node
            break
        if "editable" in states or role in SECURE_ROLES:
            candidates.append(node)
    if focused is None and candidates:
        hint = app_hint or active_window_class()
        for node in candidates:
            if hint and _matches(_app_of(node), hint):
                focused = node
                break
        if focused is None and not hint:
            focused = candidates[0]
    if focused is None:
        payload = {"ok": False, "error": "no focused text field"}
        # The focused terminal has no readable field, but naming it is what
        # keeps its dictation out of "a shell printed a v" territory.
        if terminal_node is not None:
            payload["role"] = "terminal"
            payload["app"] = _app_of(terminal_node)
        return payload

    role = ""
    try:
        role = focused.get_role_name() or ""
    except Exception:  # noqa: BLE001
        pass
    states = _states(focused, Atspi)
    payload = {
        "ok": True,
        "role": role,
        "app": _app_of(focused),
        "secure": role in SECURE_ROLES,
        "editable": "editable" in states,
    }
    if payload["secure"]:
        # Never put a password field's contents on the wire.
        payload.update(
            {"contents": "", "beforeText": "", "afterText": "", "selectedText": "", "caretOffset": 0}
        )
        return payload
    data = _read(focused, Atspi)
    if data is None:
        payload.update(
            {"contents": "", "beforeText": "", "afterText": "", "selectedText": "", "caretOffset": 0}
        )
        return payload
    payload.update(clip_context(data["text"], data["caret"], data["selection"]))
    return payload


def main(argv: list[str]) -> int:
    hint = ""
    if "--app" in argv:
        index = argv.index("--app")
        if index + 1 < len(argv):
            hint = argv[index + 1]
    if "--once" in argv:
        print(json.dumps(context(hint)))
        return 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        if request.get("cmd") != "context":
            print(json.dumps({"ok": False, "error": "unknown command"}), flush=True)
            continue
        try:
            answer = context(str(request.get("app") or hint))
        except Exception as exc:  # noqa: BLE001
            answer = {"ok": False, "error": str(exc)}
        print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
