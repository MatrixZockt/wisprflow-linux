import subprocess

from whispr import config, inject


def _ok(cmd, **_kwargs):
    return subprocess.CompletedProcess(cmd, 0, b"", b"")


def test_ydotool_chord_uses_physical_keycodes(monkeypatch):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return _ok(cmd)

    monkeypatch.setattr(inject, "_run", fake_run)
    inject._ydotool_key("ctrl+shift+v")
    flat = [event for cmd in calls for event in cmd[2:]]
    assert flat[0] == "29:1"
    assert "47:1" in flat and "47:0" in flat
    assert flat[-1] == "29:0"
    assert set(flat) == {"29:1", "42:1", "47:1", "47:0", "42:0", "29:0"}


def test_ydotool_holds_the_modifier_before_pressing_the_key(monkeypatch):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return _ok(cmd)

    monkeypatch.setattr(inject, "_run", fake_run)
    inject._ydotool_key("ctrl+v")
    # The modifier must be its own write, or a batching compositor delivers the
    # key before ctrl is down and the field gets a bare "v".
    assert calls[0] == ["ydotool", "key", "29:1"]
    assert calls[1] == ["ydotool", "key", "47:1", "47:0"]
    assert calls[2] == ["ydotool", "key", "29:0"]


def test_ydotool_releases_the_modifier_when_the_key_fails(monkeypatch):
    calls = []
    state = {"fail": True}

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if state["fail"] and cmd[-2:] == ["47:1", "47:0"]:
            return subprocess.CompletedProcess(cmd, 1, b"", b"no uinput")
        return _ok(cmd)

    monkeypatch.setattr(inject, "_run", fake_run)
    try:
        inject._ydotool_key("ctrl+v")
    except inject.InjectError:
        pass
    # A latched ctrl would corrupt every later keystroke in the session.
    assert calls[-1] == ["ydotool", "key", "29:0"]


def test_wtype_chord_sleeps_after_pressing_the_modifier(monkeypatch):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return _ok(cmd)

    monkeypatch.setattr(inject, "_run", fake_run)
    inject._wtype_key("ctrl+v")
    cmd = calls[0]
    assert cmd.index("-M") < cmd.index("-s") < cmd.index("-k")
    assert cmd[cmd.index("-s") + 1] == str(inject.CHORD_HOLD_MS)


def test_a_shortcut_without_a_modifier_is_refused(monkeypatch):
    monkeypatch.setattr(inject.shutil, "which", lambda name: f"/usr/bin/{name}")
    try:
        inject._send_shortcut("v")
    except inject.InjectError as exc:
        assert "modifier" in str(exc)
    else:  # pragma: no cover - the bug this guards against
        raise AssertionError("a bare key would have typed a literal v")


def test_terminal_detection_survives_dotted_app_ids():
    # Fedora's default terminal and GNOME's are dotted app ids, and a terminal
    # that is not recognised gets ctrl+v -- in a shell that pastes a bare "v".
    assert inject.is_terminal("org.gnome.Ptyxis") is True
    assert inject.is_terminal("io.elementary.Terminal") is True
    assert inject.is_terminal("gnome-terminal-server") is True
    assert inject.is_terminal("kitty") is True
    assert inject.is_terminal("brave-browser") is False
    assert inject.is_terminal("") is False


def test_inject_uses_a_window_class_the_caller_already_knows(monkeypatch):
    seen = {}
    monkeypatch.setattr(inject, "resolve_method", lambda cfg: "paste")
    monkeypatch.setattr(inject, "active_window_class", lambda: "")

    def fake_paste(text, cfg, window_class):
        seen["class"] = window_class

    monkeypatch.setattr(inject, "_paste_via_clipboard", fake_paste)
    inject.inject("hello", config.Config(), window_class="org.gnome.Ptyxis")
    assert seen["class"] == "org.gnome.Ptyxis"


def test_paste_falls_back_to_typing_when_the_shortcut_is_unusable(monkeypatch):
    typed = []
    monkeypatch.setattr(inject, "resolve_method", lambda cfg: "paste")
    monkeypatch.setattr(inject, "active_window_class", lambda: "kitty")
    monkeypatch.setattr(inject, "_paste_via_clipboard", lambda *a: (_ for _ in ()).throw(inject.InjectError("nope")))
    monkeypatch.setattr(inject, "_type_with_best_backend", lambda text, delay: typed.append(text))

    assert inject.inject("keep these words", config.Config()) == "type"
    assert typed == ["keep these words"]


def test_wtype_is_distrusted_on_non_us_layout(monkeypatch):
    monkeypatch.setattr(inject, "_hyprctl_layout", lambda: "de")
    assert inject._wtype_is_trustworthy() is False


def test_wtype_is_trusted_on_us_layout(monkeypatch):
    monkeypatch.setattr(inject, "_hyprctl_layout", lambda: "us")
    assert inject._wtype_is_trustworthy() is True


def test_clipboard_write_detaches_wl_copy(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return _ok(cmd)

    monkeypatch.setattr(inject.subprocess, "run", fake_run)
    monkeypatch.setattr(inject.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "wl-copy" else None)

    assert inject.clipboard_write("hello") is True
    # The forked owner must not keep our pipes open, or the call blocks.
    assert seen["kwargs"]["stdout"] is subprocess.DEVNULL
    assert seen["kwargs"]["start_new_session"] is True


def test_paste_waits_for_the_clipboard_and_uses_terminal_shortcut(monkeypatch):
    order = []
    clipboard = {"text": ""}

    def write(text):
        order.append("write")
        clipboard["text"] = text
        return True

    def read():
        order.append("read")
        return clipboard["text"]

    monkeypatch.setattr(inject, "clipboard_write", write)
    monkeypatch.setattr(inject, "clipboard_read", read)
    monkeypatch.setattr(inject, "_send_shortcut", lambda shortcut: order.append(shortcut))

    cfg = config.Config({"inject": {"restore_clipboard": False}})
    inject._paste_via_clipboard("hello there", cfg, "kitty")

    assert order[0] == "write"
    assert "read" in order
    assert order[-1] == "ctrl+shift+v"


def test_type_prefers_ydotool_over_wtype(monkeypatch):
    used = []
    monkeypatch.setattr(inject, "_ydotool_available", lambda: True)
    monkeypatch.setattr(inject, "_ydotool_type", lambda text, delay: used.append("ydotool"))
    monkeypatch.setattr(inject, "_wtype_type", lambda text: used.append("wtype"))
    monkeypatch.setattr(inject, "session_kind", lambda: "wayland")
    monkeypatch.setattr(inject.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(inject, "_wtype_is_trustworthy", lambda: False)

    inject._type_with_best_backend("hello", 2)
    assert used == ["ydotool"]
