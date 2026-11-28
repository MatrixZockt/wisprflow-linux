"""Global push-to-talk hotkey via evdev.

Uses /dev/input directly, which works identically on Wayland (Hyprland, Sway),
X11, GNOME and KDE without compositor-specific bindings. Requires the user to
be in the `input` group -- `whispr doctor` checks this.
"""

from __future__ import annotations

import glob
import os
import select
import threading
import time
from typing import Callable

from . import config

try:  # pragma: no cover - evdev is a hard dependency at runtime
    import evdev
    from evdev import ecodes
except Exception:  # pragma: no cover
    evdev = None  # type: ignore[assignment]
    ecodes = None  # type: ignore[assignment]


class HotkeyError(RuntimeError):
    pass


def key_code(name: str) -> int:
    if ecodes is None:
        raise HotkeyError("python-evdev is not installed")
    code = getattr(ecodes, name.strip().upper(), None)
    if code is None:
        for candidate in ("KEY_" + name.strip().upper(), name.strip().upper()):
            code = getattr(ecodes, candidate, None)
            if code is not None:
                break
    if code is None:
        raise HotkeyError(f"unknown key name: {name}")
    return int(code)


MODIFIER_CODES = (
    "KEY_LEFTCTRL",
    "KEY_RIGHTCTRL",
    "KEY_LEFTALT",
    "KEY_RIGHTALT",
    "KEY_LEFTSHIFT",
    "KEY_RIGHTSHIFT",
    "KEY_LEFTMETA",
    "KEY_RIGHTMETA",
)


class ChordCapture:
    """Chord state machine over evdev key names, separate for testing.

    A modifier released on its own is the whole shortcut (Super, Right Ctrl);
    a modifier plus another key completes immediately; Escape cancels.
    """

    def __init__(self) -> None:
        self.mods: list[str] = []
        self.held: set[str] = set()
        self.done: list[str] | None = None
        self.cancelled = False

    def feed(self, name: str, value: int) -> None:
        if value == 2 or not name or self.done or self.cancelled:
            return
        if value == 1:
            if name == "KEY_ESC":
                self.cancelled = True
                return
            if name in MODIFIER_CODES:
                if name not in self.mods:
                    self.mods.append(name)
                self.held.add(name)
                return
            self.done = self.mods + [name]
            return
        if name in MODIFIER_CODES:
            self.held.discard(name)
            if not self.held and self.mods:
                self.done = list(self.mods)


def capture_chord(timeout: float = 12.0, device: str = "") -> list[str] | None:
    """Read one shortcut straight from the keyboards.

    The app window cannot be trusted for this: pressing Super can hand focus to
    the desktop's launcher before the release arrives, and some compositors grab
    the key themselves. Reading /dev/input works the same on every desktop, and
    the keys still reach the compositor (we never grab the device).

    Returns evdev names, or None when cancelled (Esc) or timed out.
    """
    if evdev is None:
        raise HotkeyError("python-evdev is not installed")
    devices = _open_devices(device)
    if not devices:
        raise HotkeyError(permission_hint())
    capture = ChordCapture()
    deadline = time.monotonic() + max(1.0, float(timeout))
    try:
        while time.monotonic() < deadline and not capture.done and not capture.cancelled:
            fds = {}
            for dev in devices:
                try:
                    fds[dev.fd] = dev
                except Exception:
                    continue
            if not fds:
                return None
            ready, _, _ = select.select(list(fds), [], [], 0.25)
            for fd in ready:
                dev = fds[fd]
                try:
                    events = dev.read()
                except OSError:
                    devices = [d for d in devices if d is not dev]
                    if not devices:
                        return None
                    continue
                for event in events:
                    if event.type != ecodes.EV_KEY:
                        continue
                    capture.feed(ecodes.KEY.get(event.code, ""), event.value)
                    if capture.done or capture.cancelled:
                        break
        if capture.cancelled:
            return None
        return list(capture.done) if capture.done else None
    finally:
        for dev in devices:
            try:
                dev.close()
            except Exception:
                pass


def key_names(limit: int = 0) -> list[str]:
    if ecodes is None:
        return []
    names = [n for n in dir(ecodes) if n.startswith("KEY_")]
    names.sort()
    return names


def _open_devices(explicit: str = "") -> list["evdev.InputDevice"]:
    if evdev is None:
        raise HotkeyError("python-evdev is not installed")
    paths = [explicit] if explicit else sorted(glob.glob("/dev/input/event*"))
    devices = []
    for path in paths:
        try:
            dev = evdev.InputDevice(path)
        except (PermissionError, OSError):
            continue
        caps = dev.capabilities()
        # Keyboards report many key codes; skip touchpads and power buttons.
        key_caps = caps.get(ecodes.EV_KEY, [])
        if len(key_caps) < 20:
            try:
                dev.close()
            except Exception:
                pass
            continue
        devices.append(dev)
    return devices


def permission_hint() -> str:
    return (
        "Cannot read keyboard input devices. Fix it with:\n"
        "  sudo usermod -aG input $USER   # then log out and back in\n"
        "or run the daemon as a systemd user service after adding the group."
    )


class HotkeyListener(threading.Thread):
    """Watches the configured chord and reports press/release edges.

    Callbacks:
      on_press()    -- chord became fully held
      on_release()  -- chord stopped being fully held
      on_cancel()   -- cancel key pressed while active (e.g. Escape)
      on_error(msg) -- device problems
    """

    def __init__(
        self,
        cfg: config.Config,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
        on_cancel: Callable[[], None] | None = None,
        on_state: Callable[[bool, str], None] | None = None,
    ):
        super().__init__(name="hotkey", daemon=True)
        self.cfg = cfg
        self.on_press = on_press
        self.on_release = on_release
        self.on_cancel = on_cancel
        self.on_state = on_state
        self._stop = threading.Event()
        self._devices: list[object] = []
        self._held: set[int] = set()
        self._active = False
        self._last_scan = 0.0
        self._chord: list[int] = []
        self._cancel_code: int | None = None
        self._mode = "hold"
        self.armed = False  # daemon sets True while recording

    # -- config ------------------------------------------------------------ #

    def reload(self) -> None:
        self._chord = [key_code(k) for k in self.cfg.get("hotkey.keys", [])]
        cancel = self.cfg.get("hotkey.cancel_key", "KEY_ESC")
        self._cancel_code = key_code(cancel) if cancel else None
        self._mode = str(self.cfg.get("hotkey.mode", "hold"))

    # -- device handling --------------------------------------------------- #

    def _scan(self) -> None:
        explicit = str(self.cfg.get("hotkey.device") or "")
        devices = _open_devices(explicit)
        if not devices:
            if self.on_state:
                self.on_state(False, permission_hint())
            self._devices = []
            return
        self._devices = devices
        if self.on_state:
            self.on_state(True, f"{len(devices)} input device(s)")

    def _chord_held(self) -> bool:
        return bool(self._chord) and all(code in self._held for code in self._chord)

    def _handle_key(self, code: int, value: int) -> None:
        if value == 2:  # autorepeat
            return
        if value == 1:
            self._held.add(code)
            if self._cancel_code is not None and code == self._cancel_code and self.armed:
                if self.on_cancel:
                    self.on_cancel()
                return
            if self._chord_held() and not self._active:
                self._active = True
                self.on_press()
        elif value == 0:
            self._held.discard(code)
            if self._active and not self._chord_held():
                self._active = False
                self.on_release()

    # -- main loop --------------------------------------------------------- #

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:  # pragma: no cover - exercised live
        try:
            self.reload()
        except HotkeyError as exc:
            if self.on_state:
                self.on_state(False, str(exc))
            return
        while not self._stop.is_set():
            if not self._devices:
                self._scan()
                if not self._devices:
                    time.sleep(2.0)
                    continue
            fds = {}
            for dev in self._devices:
                try:
                    fds[dev.fd] = dev
                except Exception:
                    continue
            if not fds:
                self._devices = []
                continue
            try:
                ready, _, _ = select.select(list(fds), [], [], 0.5)
            except (OSError, ValueError):
                self._devices = []
                continue
            for fd in ready:
                dev = fds[fd]
                try:
                    for event in dev.read():
                        if event.type == ecodes.EV_KEY:
                            self._handle_key(event.code, event.value)
                except OSError:
                    # Device disappeared (keyboard unplugged, suspend).
                    try:
                        dev.close()
                    except Exception:
                        pass
                    self._devices = [d for d in self._devices if d is not dev]
                    self._held.clear()
                    if self._active:
                        self._active = False
                        self.on_release()
            # Periodically rescan so hot-plugged keyboards start working.
            now = time.monotonic()
            if now - self._last_scan > 5.0:
                self._last_scan = now
                if not str(self.cfg.get("hotkey.device") or ""):
                    self._rescan_if_needed()

    def _rescan_if_needed(self) -> None:
        expected = len(glob.glob("/dev/input/event*"))
        if expected > len(self._devices):
            existing = {d.path for d in self._devices if hasattr(d, "path")}
            for path in sorted(glob.glob("/dev/input/event*")):
                if path in existing:
                    continue
                try:
                    dev = evdev.InputDevice(path)
                except (PermissionError, OSError):
                    continue
                caps = dev.capabilities().get(ecodes.EV_KEY, [])
                if len(caps) < 20:
                    try:
                        dev.close()
                    except Exception:
                        pass
                    continue
                self._devices.append(dev)

    def close(self) -> None:
        self.stop()
        for dev in self._devices:
            try:
                dev.close()
            except Exception:
                pass
        self._devices = []


# --------------------------------------------------------------------------- #
# Testable core: the chord state machine on its own
# --------------------------------------------------------------------------- #


class ChordState:
    """Pure state machine for the hotkey, separated for unit testing."""

    def __init__(self, chord: list[int], mode: str = "hold"):
        self.chord = list(chord)
        self.mode = mode
        self.held: set[int] = set()
        self.active = False
        self.events: list[str] = []

    def feed(self, code: int, value: int) -> list[str]:
        fired: list[str] = []
        if value == 2:
            return fired
        if value == 1:
            self.held.add(code)
            if self.satisfied() and not self.active:
                self.active = True
                fired.append("press")
        elif value == 0:
            self.held.discard(code)
            if self.active and not self.satisfied():
                self.active = False
                fired.append("release")
        return fired

    def satisfied(self) -> bool:
        return bool(self.chord) and all(code in self.held for code in self.chord)
