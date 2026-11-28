from whispr import config, textfmt


def cfg(**overrides):
    return config.Config(overrides)


def test_removes_fillers_and_collapses_repeats():
    out = textfmt.clean("um so the the launch is uh going to slip", cfg())
    assert out == "So the launch is going to slip."


def test_keeps_paragraph_breaks_from_voice_commands():
    out = textfmt.clean("first idea new paragraph second idea", cfg())
    assert out == "First idea\n\nSecond idea."


def test_new_line_command():
    out = textfmt.clean("one new line two", cfg())
    assert out == "One\nTwo."


def test_snippet_expansion_protects_urls():
    c = cfg(snippets={"my calendar link": "https://cal.com/me"})
    out = textfmt.clean("send my calendar link to sarah", c)
    assert out == "Send https://cal.com/me to sarah."


def test_email_is_not_mangled():
    c = cfg(snippets={"my email": "me@example.com"})
    out = textfmt.clean("it is my email ok", c)
    assert "me@example.com" in out


def test_dictionary_casing():
    c = cfg(format={"dictionary": ["Hyprland", "PipeWire"]})
    out = textfmt.clean("i use hyprland and pipewire daily", c)
    assert "Hyprland" in out
    assert "PipeWire" in out


def test_replacements():
    c = cfg(format={"replacements": [["pipe wire", "PipeWire"]]})
    out = textfmt.clean("the pipe wire server", c)
    assert "PipeWire" in out


def test_style_casual_drops_trailing_period():
    out = textfmt.clean("Hey there. This is a test.", cfg(format={"style": "casual"}))
    assert out == "Hey there. This is a test"


def test_style_very_casual_lowercases():
    out = textfmt.clean("Hey there. This is a test.", cfg(format={"style": "very_casual"}))
    assert out == "hey there. this is a test"


def test_style_formal_capitalises():
    out = textfmt.clean("hey there. this is a test", cfg(format={"style": "formal"}))
    assert out == "Hey there. This is a test."


def test_per_app_style_override():
    c = cfg(format={"style": "formal", "per_app": [["kitty", "very_casual"]]})
    assert textfmt.style_for_app(c, "kitty") == "very_casual"
    assert textfmt.style_for_app(c, "code") == "formal"


def test_hallucination_filtered():
    assert textfmt.clean("Thanks for watching.", cfg()) == ""
    # A real "thank you" must survive.
    assert textfmt.clean("Thank you.", cfg()) == "Thank you."


def test_finish_adds_trailing_space_once():
    c = cfg()
    assert textfmt.finish("hello", c) == "hello "
    assert textfmt.finish("hello\n", c) == "hello "


def test_voice_commands_can_be_disabled():
    out = textfmt.clean("first new paragraph second", cfg(format={"voice_commands": False}))
    assert "new paragraph" in out


def test_drop_echo_removes_the_previous_dictation():
    previous = "Send the invoice to accounting before Friday."
    echoed = previous + " He hoped there would be stew for dinner."
    assert textfmt.drop_echo(echoed, previous) == "He hoped there would be stew for dinner."


def test_drop_echo_is_case_and_punctuation_insensitive():
    previous = "send the invoice to accounting before friday"
    echoed = "Send the invoice to accounting before Friday! He hoped there would be stew."
    assert textfmt.drop_echo(echoed, previous) == "He hoped there would be stew."


def test_drop_echo_keeps_unrelated_text():
    previous = "Send the invoice to accounting before Friday."
    fresh = "He hoped there would be stew for dinner."
    assert textfmt.drop_echo(fresh, previous) == fresh


def test_drop_echo_never_returns_nothing_from_a_pure_echo():
    previous = "Send the invoice to accounting before Friday."
    assert textfmt.drop_echo(previous, previous) == previous


def test_user_rules_apply_without_the_local_cleaner():
    """The account's formatter never sees this machine's snippets or words."""
    c = cfg(
        snippets={"my calendar link": "https://cal.com/me"},
        format={"dictionary": ["Hyprland"]},
    )
    out = textfmt.apply_user_rules("Send my calendar link, I use hyprland daily", c)
    assert "https://cal.com/me" in out
    assert "Hyprland" in out
    # Only the user's own rules: no filler stripping, no full stop added.
    assert out.startswith("Send ")
    assert not out.endswith(".")


def test_service_text_still_expands_snippets():
    """A dictation answered by the service used to skip both rules entirely."""
    from whispr import daemon

    class Transcript:
        backend = "wispr-flow"
        text = "here is my email for you"

    out = daemon.text_for_insert(Transcript(), cfg(snippets={"my email": "ada@example.com"}))
    assert "ada@example.com" in out


def test_service_text_keeps_its_own_formatting():
    from whispr import daemon

    class Transcript:
        backend = "wispr-flow"
        text = "Hello there, this is fine."

    out = daemon.text_for_insert(Transcript(), cfg())
    assert out.strip() == "Hello there, this is fine."
