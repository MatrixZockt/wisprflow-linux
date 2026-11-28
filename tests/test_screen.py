from whispr import screen


def test_ocr_is_off_when_the_tools_are_missing(monkeypatch):
    monkeypatch.setattr(screen.shutil, "which", lambda name: None)
    assert screen.available() is False
    assert screen.ocr_words() == []


def test_ocr_is_off_without_a_window_geometry(monkeypatch):
    monkeypatch.setattr(screen.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(screen, "_active_geometry", lambda: "")
    assert screen.available() is True
    assert screen.ocr_words() == []
