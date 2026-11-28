"""Shortcut capture, independent of GTK so it can be unit tested.

The app turns GDK key names ("Control_R", "F8") into the evdev names the daemon
expects ("KEY_RIGHTCTRL", "KEY_F8") and decides when a combination is finished.
A modifier released on its own completes the shortcut, which is how
"hold Right Ctrl" is recorded as a shortcut at all.
"""

from __future__ import annotations

MODIFIERS = {
    "Control_L": "KEY_LEFTCTRL",
    "Control_R": "KEY_RIGHTCTRL",
    "Alt_L": "KEY_LEFTALT",
    "Alt_R": "KEY_RIGHTALT",
    "Shift_L": "KEY_LEFTSHIFT",
    "Shift_R": "KEY_RIGHTSHIFT",
    "Super_L": "KEY_LEFTMETA",
    "Super_R": "KEY_RIGHTMETA",
    "Meta_L": "KEY_LEFTMETA",
    "Meta_R": "KEY_RIGHTMETA",
    "ISO_Level3_Shift": "KEY_RIGHTALT",
}

NAMED_KEYS = {
    "space": "KEY_SPACE",
    "Return": "KEY_ENTER",
    "KP_Enter": "KEY_KPENTER",
    "Tab": "KEY_TAB",
    "Esc": "KEY_ESC",
    "BackSpace": "KEY_BACKSPACE",
    "Delete": "KEY_DELETE",
    "Insert": "KEY_INSERT",
    "Home": "KEY_HOME",
    "End": "KEY_END",
    "Prior": "KEY_PAGEUP",
    "Next": "KEY_PAGEDOWN",
    "Up": "KEY_UP",
    "Down": "KEY_DOWN",
    "Left": "KEY_LEFT",
    "Right": "KEY_RIGHT",
    "Caps_Lock": "KEY_CAPSLOCK",
    "grave": "KEY_GRAVE",
    "minus": "KEY_MINUS",
    "equal": "KEY_EQUAL",
    "bracketleft": "KEY_LEFTBRACE",
    "bracketright": "KEY_RIGHTBRACE",
    "backslash": "KEY_BACKSLASH",
    "semicolon": "KEY_SEMICOLON",
    "apostrophe": "KEY_APOSTROPHE",
    "comma": "KEY_COMMA",
    "period": "KEY_DOT",
    "slash": "KEY_SLASH",
}

MOD_ORDER = [
    "KEY_LEFTCTRL",
    "KEY_RIGHTCTRL",
    "KEY_LEFTALT",
    "KEY_RIGHTALT",
    "KEY_LEFTSHIFT",
    "KEY_RIGHTSHIFT",
    "KEY_LEFTMETA",
    "KEY_RIGHTMETA",
]

LABELS = {
    "KEY_LEFTCTRL": "Left Ctrl",
    "KEY_RIGHTCTRL": "Right Ctrl",
    "KEY_LEFTALT": "Left Alt",
    "KEY_RIGHTALT": "Right Alt",
    "KEY_LEFTSHIFT": "Left Shift",
    "KEY_RIGHTSHIFT": "Right Shift",
    "KEY_LEFTMETA": "Super",
    "KEY_RIGHTMETA": "Super",
    "KEY_SPACE": "Space",
    "KEY_ENTER": "Enter",
    "KEY_ESC": "Esc",
    "KEY_TAB": "Tab",
    "KEY_CAPSLOCK": "Caps Lock",
    "KEY_BACKSPACE": "Backspace",
}


def to_evdev(name: str) -> str:
    """Map a GDK key name to the evdev name used in the config."""
    if name in MODIFIERS:
        return MODIFIERS[name]
    if name in NAMED_KEYS:
        return NAMED_KEYS[name]
    if not name:
        return ""
    if len(name) == 1 and name.isalnum():
        return "KEY_" + name.upper()
    return "KEY_" + name.upper()


def order(keys: list[str]) -> list[str]:
    """Modifiers first, in a stable order, with the main key last."""
    return sorted(
        keys,
        key=lambda key: MOD_ORDER.index(key) if key in MOD_ORDER else len(MOD_ORDER),
    )


def pretty(keys) -> str:
    """Human label for a shortcut, e.g. ["KEY_RIGHTCTRL"] -> "Right Ctrl"."""
    parts = []
    for token in keys:
        key = str(token).upper().replace("KEY_", "KEY_")
        if not key.startswith("KEY_"):
            key = "KEY_" + key
        parts.append(LABELS.get(key, key[4:].title() if len(key) > 4 else key[4:]))
    return " + ".join(part for part in parts if part)


class Capture:
    """Collects one shortcut from a key sequence.

    press()/release() return ("cancel" | "preview" | "commit", keys):
    preview while modifiers are being held, commit once the combination is
    complete, cancel when Escape is pressed.
    """

    def __init__(self) -> None:
        self.mods: list[str] = []
        self.held: set[str] = set()

    def press(self, name: str) -> tuple[str, list[str]]:
        if name == "Escape":
            return ("cancel", [])
        code = to_evdev(name)
        if not code:
            return ("preview", list(self.mods))
        if code in MOD_ORDER:
            if code not in self.mods:
                self.mods.append(code)
            self.held.add(code)
            return ("preview", order(self.mods))
        return ("commit", order(self.mods) + [code])

    def release(self, name: str) -> tuple[str, list[str]] | None:
        code = to_evdev(name)
        if code not in MOD_ORDER:
            return None
        self.held.discard(code)
        if self.held:
            return ("preview", order(self.mods))
        if self.mods:
            # A modifier released alone is the whole shortcut (e.g. Right Ctrl).
            return ("commit", order(self.mods))
        return None
