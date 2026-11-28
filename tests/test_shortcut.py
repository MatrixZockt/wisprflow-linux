from whispr import shortcut


def test_single_modifier_released_alone_is_the_shortcut():
    capture = shortcut.Capture()
    assert capture.press("Control_R") == ("preview", ["KEY_RIGHTCTRL"])
    assert capture.release("Control_R") == ("commit", ["KEY_RIGHTCTRL"])


def test_modifier_plus_key_commits_on_the_key_press():
    capture = shortcut.Capture()
    capture.press("Control_L")
    assert capture.press("c") == ("commit", ["KEY_LEFTCTRL", "KEY_C"])


def test_two_modifiers_commit_together_when_the_last_one_is_released():
    capture = shortcut.Capture()
    capture.press("Control_L")
    capture.press("Shift_L")
    assert capture.release("Shift_L") == ("preview", ["KEY_LEFTCTRL", "KEY_LEFTSHIFT"])
    assert capture.release("Control_L") == ("commit", ["KEY_LEFTCTRL", "KEY_LEFTSHIFT"])


def test_escape_cancels_without_a_shortcut():
    capture = shortcut.Capture()
    assert capture.press("Escape") == ("cancel", [])
    assert capture.mods == []


def test_super_alone_is_a_valid_shortcut():
    capture = shortcut.Capture()
    assert capture.press("Super_L") == ("preview", ["KEY_LEFTMETA"])
    assert capture.release("Super_L") == ("commit", ["KEY_LEFTMETA"])


def test_super_chord_commits_on_the_key_press():
    capture = shortcut.Capture()
    capture.press("Super_L")
    assert capture.press("d") == ("commit", ["KEY_LEFTMETA", "KEY_D"])
    assert shortcut.pretty(["KEY_LEFTMETA", "KEY_D"]) == "Super + D"
    assert shortcut.to_evdev("Meta_R") == "KEY_RIGHTMETA"


def test_function_key_is_a_valid_shortcut_on_its_own():
    capture = shortcut.Capture()
    assert capture.press("F8") == ("commit", ["KEY_F8"])


def test_releasing_a_key_that_is_not_a_modifier_is_ignored():
    capture = shortcut.Capture()
    assert capture.release("a") is None


def test_key_names_map_to_evdev_codes():
    assert shortcut.to_evdev("Control_R") == "KEY_RIGHTCTRL"
    assert shortcut.to_evdev("space") == "KEY_SPACE"
    assert shortcut.to_evdev("Return") == "KEY_ENTER"
    assert shortcut.to_evdev("a") == "KEY_A"
    assert shortcut.to_evdev("7") == "KEY_7"
    assert shortcut.to_evdev("F12") == "KEY_F12"


def test_pretty_labels_read_like_the_real_app():
    assert shortcut.pretty(["KEY_LEFTMETA"]) == "Super"
    assert shortcut.pretty(["KEY_RIGHTCTRL"]) == "Right Ctrl"
    assert shortcut.pretty(["KEY_LEFTCTRL", "KEY_C"]) == "Left Ctrl + C"
    assert shortcut.pretty(["KEY_LEFTCTRL", "KEY_LEFTSHIFT"]) == "Left Ctrl + Left Shift"
    assert shortcut.pretty(["KEY_SPACE"]) == "Space"
