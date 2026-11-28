from whispr.hotkey import ChordCapture, ChordState, key_code


def test_chord_state_hold_edges():
    from evdev import ecodes

    state = ChordState([ecodes.KEY_RIGHTCTRL])
    assert state.feed(ecodes.KEY_RIGHTCTRL, 1) == ["press"]
    # Autorepeat must not re-trigger.
    assert state.feed(ecodes.KEY_RIGHTCTRL, 2) == []
    assert state.feed(ecodes.KEY_RIGHTCTRL, 0) == ["release"]


def test_chord_requires_all_keys():
    from evdev import ecodes

    state = ChordState([ecodes.KEY_LEFTMETA, ecodes.KEY_SPACE])
    assert state.feed(ecodes.KEY_LEFTMETA, 1) == []
    assert state.feed(ecodes.KEY_SPACE, 1) == ["press"]
    # Releasing one key ends the hold.
    assert state.feed(ecodes.KEY_LEFTMETA, 0) == ["release"]


def test_unrelated_key_does_not_trigger():
    from evdev import ecodes

    state = ChordState([ecodes.KEY_RIGHTCTRL])
    assert state.feed(ecodes.KEY_A, 1) == []


def test_key_code_lookup_accepts_plain_names():
    from evdev import ecodes

    assert key_code("KEY_RIGHTCTRL") == ecodes.KEY_RIGHTCTRL
    assert key_code("RIGHTCTRL") == ecodes.KEY_RIGHTCTRL


def test_capture_records_super_released_alone():
    # The desktop opens its Super menu on press; the recorder reads the keyboard
    # itself, so the release still arrives and completes the shortcut.
    capture = ChordCapture()
    capture.feed("KEY_LEFTMETA", 1)
    assert capture.done is None
    capture.feed("KEY_LEFTMETA", 0)
    assert capture.done == ["KEY_LEFTMETA"]


def test_capture_records_super_chord():
    capture = ChordCapture()
    capture.feed("KEY_LEFTMETA", 1)
    capture.feed("KEY_D", 1)
    assert capture.done == ["KEY_LEFTMETA", "KEY_D"]


def test_capture_escape_cancels():
    capture = ChordCapture()
    capture.feed("KEY_LEFTMETA", 1)
    capture.feed("KEY_ESC", 1)
    assert capture.cancelled
    assert capture.done is None


def test_key_code_rejects_unknown():
    import pytest

    from whispr.hotkey import HotkeyError

    with pytest.raises(HotkeyError):
        key_code("KEY_DOES_NOT_EXIST")
