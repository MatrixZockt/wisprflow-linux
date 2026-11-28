"""Transcript post-processing.

Everything here is deterministic and offline by default: filler removal,
punctuation, personal dictionary, replacements and voice commands. An optional
LLM polish pass is available but never required.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from . import config

FILLERS = ("um", "uh", "umm", "uhh", "erm", "hmm")

CONTRACTIONS = {
    "im": "I'm",
    "ive": "I've",
    "dont": "don't",
    "cant": "can't",
    "wont": "won't",
    "isnt": "isn't",
    "arent": "aren't",
    "didnt": "didn't",
    "doesnt": "doesn't",
    "couldnt": "couldn't",
    "shouldnt": "shouldn't",
    "wouldnt": "wouldn't",
    "thats": "that's",
    "whats": "what's",
    "theres": "there's",
    "youre": "you're",
    "theyre": "they're",
    "weve": "we've",
    "youve": "you've",
    "lets": "let's",
}

# Whisper occasionally emits these from noise or silence. Only unambiguous
# boilerplate is dropped -- "thank you" is a real thing people dictate.
HALLUCINATIONS = (
    "thanks for watching",
    "thank you for watching",
    "subscribe to my channel",
    "subtitles by the amaraorg community",
    "",
    ".",
)


URL_PATTERN = re.compile(r"(?:https?://|www\.)\S+|\b[\w.+-]+@[\w-]+\.[\w.]+\b")


def _protect(text: str) -> tuple[str, list[str]]:
    """Swap URLs and emails for inert tokens so punctuation passes can't mangle them."""
    saved: list[str] = []

    def swap(match: re.Match[str]) -> str:
        saved.append(match.group(0))
        # Private-use characters: not word characters, not punctuation.
        return f"\ue000{len(saved) - 1}\ue001"

    return URL_PATTERN.sub(swap, text), saved


def _restore(text: str, saved: list[str]) -> str:
    for index, value in enumerate(saved):
        text = text.replace(f"\ue000{index}\ue001", value)
    return text


def clean(
    text: str,
    cfg: config.Config,
    previous: str = "",
    app: str = "",
) -> str:
    """Apply the full offline formatting pipeline."""
    if not text:
        return ""
    text = text.strip()

    if bool(cfg.get("format.voice_commands", True)):
        text = apply_voice_commands(text)

    text = apply_snippets(text, cfg.section("snippets"))
    text, protected = _protect(text)

    if bool(cfg.get("format.remove_fillers", True)):
        text = remove_fillers(text)

    if bool(cfg.get("format.collapse_repeats", True)):
        text = collapse_repeats(text)

    # Normalise spacing around punctuation, but never touch line breaks.
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,.;:!?])(?=[^\s\d])", r"\1 ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    for pattern, replacement in cfg.get("format.replacements") or []:
        if not pattern:
            continue
        text = re.sub(
            r"(?<!\w)" + re.escape(str(pattern)) + r"(?!\w)",
            str(replacement),
            text,
            flags=re.IGNORECASE,
        )

    if bool(cfg.get("format.fix_contractions", True)):
        text = fix_contractions(text)

    if bool(cfg.get("format.smart_punctuation", True)):
        text = fix_punctuation(text, previous=previous)

    text = apply_dictionary(text, cfg.get("format.dictionary") or [])
    text = apply_style(text, style_for_app(cfg, app))
    return _restore(text.strip(), protected)


def apply_user_rules(text: str, cfg: config.Config) -> str:
    """Apply the two rules only this machine knows about.

    The account's formatter never sees this installation's snippets or its copy
    of the dictionary, so when a dictation is answered by the service these two
    passes have to run here: without them a snippet did nothing and a
    dictionary word was left in whatever casing the model chose.
    """
    if not text:
        return ""
    text = apply_snippets(text, cfg.section("snippets"))
    return apply_dictionary(text, cfg.get("format.dictionary") or [])


def apply_snippets(text: str, snippets: dict) -> str:
    """Expand spoken shortcuts: "my email" -> the saved text."""
    for key, value in (snippets or {}).items():
        phrase = str(key).strip()
        if not phrase:
            continue
        replacement = str(value)
        # Both "my email" and "insert my email" trigger it.
        text = re.sub(
            r"\b(?:insert\s+)?" + re.escape(phrase) + r"\b",
            replacement,
            text,
            flags=re.IGNORECASE,
        )
    return text


def collapse_repeats(text: str) -> str:
    """Remove stutters and accidental word repetitions.

    "the the launch" -> "the launch", "I think I think" -> "I think".
    Deliberate repetition in speech is rare in dictation and reads as a typo.
    """
    previous = None
    current = text
    for _ in range(3):
        if previous == current:
            break
        previous = current
        current = re.sub(r"\b([A-Za-z']+)\s+\1\b", r"\1", current, flags=re.IGNORECASE)
        current = re.sub(
            r"\b([A-Za-z']+\s+[A-Za-z']+)\s+\1\b", r"\1", current, flags=re.IGNORECASE
        )
    return current


STYLE_PRESETS = ("default", "formal", "casual", "very_casual", "very casual")


def style_for_app(cfg: config.Config, app: str) -> str:
    app = (app or "").lower()
    for entry in cfg.get("format.per_app") or []:
        try:
            match, style = entry
        except (TypeError, ValueError):
            continue
        if app and str(match).lower() in app:
            return str(style).lower().replace(" ", "_")
    return str(cfg.get("format.style", "default") or "default").lower().replace(" ", "_")


def apply_style(text: str, style: str) -> str:
    """Match the tone Wispr adapts per app, with plain deterministic rules."""
    if not text or style in ("default", "", "auto"):
        return text
    if style == "formal":
        text = re.sub(r"(^|[.!?]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
        text = re.sub(r"\bi\b", "I", text)
        return text
    if style in ("casual", "very_casual"):
        # Sentence case, no trailing period: fits chats and messages.
        text = re.sub(r"[.\s]+$", "", text)
        if style == "very_casual":
            text = re.sub(
                r"(^|[.!?]\s+|\n)([A-Z])",
                lambda m: m.group(1) + (m.group(2).lower() if m.group(2) != "I" else "I"),
                text,
            )
        return text
    return text


def apply_voice_commands(text: str) -> str:
    text = re.sub(r"\b(?:insert\s+)?new\s+paragraph\b", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:insert\s+)?new\s+line\b", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:^|(?<=[.!?\n])\s*)bullet\s+point\b", "- ", text, flags=re.IGNORECASE)
    return text


def remove_fillers(text: str) -> str:
    # Only standalone fillers between spaces/punctuation, never inside words.
    pattern = r"(?<![\w'])(?:" + "|".join(FILLERS) + r")(?![\w'])[,.]?[ \t]*"
    result = re.sub(pattern, "", text, flags=re.IGNORECASE)
    result = re.sub(r"[ \t]{2,}", " ", result)
    # Never return nothing if the only thing said was a filler.
    return result if result.strip(" .,\n") else text


def fix_contractions(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        word = match.group(0)
        return CONTRACTIONS.get(word.lower(), word)

    return re.sub(r"\b[A-Za-z']+\b", repl, text)


def fix_punctuation(text: str, previous: str = "") -> str:
    if text.lower().strip(" .!?…") in HALLUCINATIONS:
        return ""
    # Capitalise sentence starts.
    def capitalise(match: re.Match[str]) -> str:
        return match.group(1) + match.group(2).upper()

    text = re.sub(r"(^|[.!?]\s+|\n)([a-z])", capitalise, text)
    # Lone "i" -> "I".
    text = re.sub(r"\bi\b", "I", text)
    text = re.sub(r"\bi'", "I'", text)

    stripped = text.rstrip()
    if stripped and stripped[-1] not in ".!?…:;,\"')]}\n" and len(stripped) > 2:
        stripped += "."
    # Do not start a fresh sentence with a lowercase letter unless we are
    # continuing text that had no terminal punctuation.
    if previous and previous.rstrip()[-1:] in ".!?":
        stripped = stripped[:1].upper() + stripped[1:] if stripped else stripped
    return stripped


def apply_dictionary(text: str, dictionary: list[str]) -> str:
    for entry in dictionary:
        entry = str(entry).strip()
        if not entry:
            continue
        text = re.sub(
            r"(?<!\w)" + re.escape(entry) + r"(?!\w)",
            entry,
            text,
            flags=re.IGNORECASE,
        )
    return text


def normalize_echo(text: str) -> str:
    """Lower-case, punctuation-free form used to compare two transcripts."""
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).strip()


def drop_echo(text: str, previous: str) -> str:
    """Remove the previous transcript when the formatter echoes it back.

    Flow's own backend prepends the previous dictation whenever it is sent
    along as continuation context, which pasted ``old + new`` into the field.
    We no longer send it, but an echo must never reach the user's text box.
    """
    current = (text or "").strip()
    past = (previous or "").strip()
    if not current or len(past) < 8:
        return current
    # Compare without case or punctuation so a reformatted echo still matches.
    flat_current = normalize_echo(current)
    flat_past = normalize_echo(past)
    if not flat_past or not flat_current.startswith(flat_past):
        return current
    words = current.split()
    past_words = len(past.split())
    rest = " ".join(words[past_words:]).lstrip(" \t\n,.;:—-")
    return rest if len(normalize_echo(rest)) >= 2 else current


def finish(
    text: str,
    cfg: config.Config,
    app: str = "",
    styled_by_service: bool = False,
) -> str:
    """Final touch-ups right before insertion.

    Wispr Flow's own formatter already applied the account style, so
    ``styled_by_service`` skips the local style pass and only keeps the
    insertion separator.
    """
    if not text:
        return ""
    text = text.strip()
    if not styled_by_service:
        text = apply_style(text, style_for_app(cfg, app))
    if bool(cfg.get("format.trailing_space", True)) and text:
        text += " "
    return text


# --------------------------------------------------------------------------- #
# Optional LLM polish
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = (
    "You are a dictation post-processor. Clean up the following speech-to-text "
    "output: add correct punctuation, capitalization and paragraph breaks, "
    "remove filler words, and fix obvious transcription slips using context. "
    "Never add new facts, never answer questions, never summarise, never change "
    "the speaker's meaning, tone or language. Keep it in first person. "
    "Return only the cleaned text with no quotes or commentary."
)


def polish(text: str, cfg: config.Config, app: str = "") -> str:
    """Improve text with an OpenAI-compatible chat endpoint.

    Failures are silent by design: dictation must keep working without a
    network or an API key.
    """
    if not text.strip():
        return text
    env = str(cfg.get("format.llm_api_key_env", "WHISPR_API_KEY"))
    key = os.environ.get(env, "").strip()
    if not key:
        return text
    base = str(cfg.get("format.llm_url", "")).rstrip("/")
    if not base:
        return text
    extra = str(cfg.get("format.llm_extra_prompt", "") or "").strip()
    style = style_for_app(cfg, app)
    style_hint = {
        "formal": "Use a formal, polished register.",
        "casual": "Use a casual, conversational register without a trailing period.",
        "very_casual": "Use a very casual lowercase chat register, no trailing period.",
    }.get(style, "")
    system = SYSTEM_PROMPT + (("\n" + style_hint) if style_hint else "")
    system += ("\n\n" + extra) if extra else ""
    payload = {
        "model": str(cfg.get("format.llm_model", "gpt-4o-mini")),
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
    }
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "whispr/0.1",
        },
    )
    try:
        with urllib.request.urlopen(
            request, timeout=float(cfg.get("format.llm_timeout", 25))
        ) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        result = data["choices"][0]["message"]["content"].strip()
    except (urllib.error.URLError, KeyError, IndexError, ValueError, OSError):
        return text
    # Guard rails: reject runaway or empty rewrites.
    if not result:
        return text
    if len(result) > max(80, len(text) * 4):
        return text
    return result
