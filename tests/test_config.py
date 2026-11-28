import tomllib

from whispr import config


def test_defaults_are_sane():
    cfg = config.Config()
    assert cfg.get("stt.backend") == "wispr"
    assert cfg.get("stt.language") == "auto"
    assert cfg.get("hotkey.mode") == "hold"
    assert cfg.get("inject.method") == "auto"


def test_nested_override_merges_without_losing_defaults():
    cfg = config.Config({"stt": {"model": "base.en"}})
    assert cfg.get("stt.model") == "base.en"
    assert cfg.get("stt.device") == "auto"


def test_roundtrip_snippets_with_spaces(tmp_path):
    cfg = config.Config(
        {
            "snippets": {"my calendar link": "https://cal.com/me", "my address": "1 Main St"},
            "format": {"dictionary": ["Hyprland"], "per_app": [["kitty", "very_casual"]]},
        }
    )
    path = tmp_path / "config.toml"
    cfg.save(path)
    raw = tomllib.loads(path.read_text())
    assert raw["snippets"]["my calendar link"] == "https://cal.com/me"
    assert raw["format"]["per_app"] == [["kitty", "very_casual"]]

    loaded = config.Config.load(path)
    assert loaded.get("snippets")["my address"] == "1 Main St"


def test_parse_scalar_variants():
    assert config.parse_scalar("true") is True
    assert config.parse_scalar("off") is False
    assert config.parse_scalar("42") == 42
    assert config.parse_scalar("0.5") == 0.5
    assert config.parse_scalar("a,b") == "a,b"
    assert config.parse_scalar("[Hyprland, NVIDIA]") == ["Hyprland", "NVIDIA"]


def test_set_dotted_creates_sections():
    cfg = config.Config()
    cfg.set("stt.language", "de")
    assert cfg.get("stt.language") == "de"


def test_sync_keeps_words_the_account_does_not_know():
    """A rejected session must not cost the user the words added meanwhile."""
    from whispr import settings_cmds

    words, snippets, local_words, local_snippets = settings_cmds.merge_dictionary(
        account_words=["Hyprland"],
        account_snippets={},
        local_words=["Hyprland", "PipeWire"],
        local_snippets={"my email": "me@example.com"},
    )

    assert words == ["Hyprland", "PipeWire"]
    # The account answered for Hyprland, so the local copy of it is done.
    assert local_words == ["PipeWire"]
    assert snippets == {"my email": "me@example.com"}
    assert local_snippets == {"my email": "me@example.com"}


def test_sync_drops_the_local_copy_once_the_account_has_it():
    from whispr import settings_cmds

    words, snippets, local_words, local_snippets = settings_cmds.merge_dictionary(
        account_words=[],
        account_snippets={"my email": "me@example.com"},
        local_words=[],
        local_snippets={"my email": "me@example.com", "my address": "1 Main St"},
    )

    assert words == []
    assert snippets == {"my email": "me@example.com", "my address": "1 Main St"}
    assert local_words == []
    assert local_snippets == {"my address": "1 Main St"}
