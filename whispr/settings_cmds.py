"""Small CRUD helpers for the vocabulary and snippet lists (used by the CLI)."""

from __future__ import annotations

from typing import Any

from . import config


def _reload_if_running() -> None:
    from . import ipc

    if ipc.is_running():
        try:
            ipc.send("reload")
        except Exception:
            pass


def vocab_list(cfg: config.Config) -> list[str]:
    return [str(word) for word in (cfg.get("format.dictionary") or [])]


def vocab_add(cfg: config.Config, words: list[str]) -> list[str]:
    current = vocab_list(cfg)
    for word in words:
        word = word.strip()
        if word and word.lower() not in {w.lower() for w in current}:
            current.append(word)
    cfg.set("format.dictionary", current)
    cfg.save()
    _reload_if_running()
    return current


def vocab_remove(cfg: config.Config, words: list[str]) -> list[str]:
    drop = {word.strip().lower() for word in words}
    current = [w for w in vocab_list(cfg) if w.lower() not in drop]
    cfg.set("format.dictionary", current)
    cfg.save()
    _reload_if_running()
    return current


def snippets(cfg: config.Config) -> dict[str, Any]:
    value = cfg.section("snippets")
    return {str(k): str(v) for k, v in value.items()}


def snippet_add(cfg: config.Config, assignment: str) -> dict[str, Any]:
    if "=" not in assignment:
        raise ValueError("expected: 'spoken phrase=text to insert'")
    phrase, _, text = assignment.partition("=")
    phrase, text = phrase.strip(), text.strip()
    if not phrase or not text:
        raise ValueError("both the phrase and the text are required")
    current = snippets(cfg)
    current[phrase] = text
    cfg.set("snippets", current)
    cfg.save()
    _reload_if_running()
    return current


def snippet_remove(cfg: config.Config, phrase: str) -> dict[str, Any]:
    current = snippets(cfg)
    for key in list(current):
        if key.lower() == phrase.strip().lower():
            del current[key]
    cfg.set("snippets", current)
    cfg.save()
    _reload_if_running()
    return current


def merge_dictionary(
    account_words: list[str],
    account_snippets: dict[str, str],
    local_words: list[str],
    local_snippets: dict[str, str],
) -> tuple[list[str], dict[str, str], list[str], dict[str, str]]:
    """Combine what the account knows with what was added only on this machine.

    Dictation formats locally, so `format.dictionary` and `snippets` in the
    config are what actually change the text (see `textfmt.apply_user_rules`).
    They are the union of both sides: everything the account answers with, plus
    additions it has not accepted — which is the whole point of keeping a local
    copy, because a rejected session would otherwise look like an empty
    dictionary and the next successful sync would write that emptiness over the
    user's own words and phrases.

    Anything the account now carries is dropped from the local side so the
    account stays the source of truth for it. Returns the two lists to write
    plus the pruned local record.
    """
    known_words = {word.strip().lower() for word in account_words if str(word).strip()}
    known_snippets = {key.strip().lower() for key in account_snippets if str(key).strip()}
    kept_words = [
        word
        for word in (str(w).strip() for w in local_words)
        if word and word.lower() not in known_words
    ]
    kept_snippets = {
        str(key).strip(): str(value)
        for key, value in local_snippets.items()
        if str(key).strip() and str(key).strip().lower() not in known_snippets
    }

    words = [str(word).strip() for word in account_words if str(word).strip()]
    seen = {word.lower() for word in words}
    for word in kept_words:
        if word.lower() not in seen:
            seen.add(word.lower())
            words.append(word)

    merged = {str(k).strip(): str(v) for k, v in account_snippets.items() if str(k).strip()}
    for key, value in kept_snippets.items():
        if key.lower() not in {k.lower() for k in merged}:
            merged[key] = value
    return words, merged, kept_words, kept_snippets
