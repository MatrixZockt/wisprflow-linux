from whispr import ax, axhelper


def test_clip_context_splits_around_the_caret():
    out = axhelper.clip_context("hello brave new world", 12)
    assert out["beforeText"] == "hello brave "
    assert out["afterText"] == "new world"
    assert out["contents"] == "hello brave new world"
    assert out["caretOffset"] == 12


def test_clip_context_keeps_selection_and_clamps_bounds():
    out = axhelper.clip_context("selected words here", 8, (9, 14))
    assert out["selectedText"] == "words"
    out = axhelper.clip_context("short", 999, (2, 999))
    assert out["caretOffset"] == 5
    assert out["selectedText"] == "ort"


def test_clip_context_limits_long_fields():
    text = "a" * 2000 + "b" * 2000
    out = axhelper.clip_context(text, 2000)
    assert len(out["beforeText"]) == axhelper.CONTENTS_LIMIT
    assert len(out["afterText"]) == axhelper.AFTER_LIMIT


def test_app_matching_handles_class_and_app_names():
    assert axhelper._matches("Thunderbird", "org.mozilla.Thunderbird")
    assert axhelper._matches("python3", "python3")
    assert not axhelper._matches("Thunderbird", "kitty")


def test_textbox_shape_only_exists_for_a_read_field():
    assert ax.to_textbox(None) is None
    assert ax.to_textbox({"ok": False}) is None
    box = ax.to_textbox(
        {
            "ok": True,
            "contents": "hi",
            "beforeText": "hi",
            "afterText": "",
            "selectedText": "",
            "editable": True,
        }
    )
    assert box["accessibilityIsFunctioning"] is True
    assert box["couldNotGetTextBoxInfo"] is False
    assert box["contents"] == "hi"
