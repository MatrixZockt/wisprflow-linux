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
