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
    assert calls[0] == ["ydotool", "key", "29:1", "42:1", "47:1", "47:0", "42:0", "29:0"]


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
