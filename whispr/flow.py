"""The Wispr Flow account, as their own desktop client uses it.

Every call here is one their macOS/Windows build makes, with the same paths,
payloads and enums. That is what makes a dictation show up in the account
(``/history/upload``), keeps the dictionary and snippets in sync
(``/api/v1/dictionary/*``), reads the real insights (``/history/stats``,
``/api/v1/insights``) and lets Notetaker upload a meeting for their refine and
summary pipeline (``/api/v1/meetings/*``).

Nothing is proxied through a third-party server: these are Wispr's own
endpoints, reached with the token stored for this machine.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from . import config, wispr_api

# The desktop build these contracts were read from.
CLIENT_VERSION = "1.6.1631"
# /history/upload validates `platform` against its own enum — web, desktop_mac,
# desktop_windows, ios, android. There is no Linux value, so the account sees
# this machine as the desktop client it mirrors.
PLATFORM = "desktop_windows"

# The `app` enum /llm/dictation accepts. Anything else is rejected with
# "input is malformed", which is what silently broke dictation before.
APP_TYPES = ("email", "ai", "messaging", "other")

# Window classes we can classify without an accessibility API.
_APP_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("thunderbird", "evolution", "geary", "mail", "outlook", "spark"), "email"),
    (("chatgpt", "claude", "ollama", "lmstudio", "perplexity", "copilot"), "ai"),
    (
        (
            "slack",
            "discord",
            "whatsapp",
            "telegram",
            "signal",
            "element",
            "teams",
            "messenger",
            "zulip",
            "mattermost",
        ),
        "messaging",
    ),
    (
        ("kitty", "alacritty", "foot", "wezterm", "konsole", "terminal", "tmux", "code", "cursor", "zed"),
        "work",
    ),
)


class FlowError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #


def _auth() -> wispr_api.Auth:
    # ensure_auth renews a session that is about to expire, so a machine that
    # was off for a week still comes back signed in.
    return wispr_api.ensure_auth()


def _request(
    method: str,
    path: str,
    payload: Any = None,
    params: dict[str, str] | None = None,
    timeout: float = 30.0,
    base: str = wispr_api.API_BASE,
) -> Any:
    auth = _auth()
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": wispr_api.USER_AGENT,
        "Authorization": auth.access_token,
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    body = json.dumps(payload).encode("utf-8") if payload is not None else None

    def send(token: str) -> str:
        headers["Authorization"] = token
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")

    try:
        try:
            raw = send(auth.access_token)
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                raise
            # The server rejected a token that had not expired locally: it was
            # signed out or rotated elsewhere. Mint a new one and try again.
            try:
                exc.read()
            except Exception:
                pass
            refreshed = wispr_api.refresh_auth(auth.access_token)
            raw = send(refreshed.access_token)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        if exc.code == 401:
            raise wispr_api.WisprAuthError(
                "Wispr session expired or was rejected — run: whispr login"
            ) from exc
        raise FlowError(f"HTTP {exc.code}: {detail}", ) from exc
    except wispr_api.WisprAuthError:
        raise
    except Exception as exc:
        raise FlowError(f"request failed: {exc}") from exc
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


# --------------------------------------------------------------------------- #
# Account
# --------------------------------------------------------------------------- #


def profile() -> dict[str, Any]:
    data = _request("GET", "/api/v1/user/profile")
    return data if isinstance(data, dict) else {}


def preferences() -> dict[str, Any]:
    data = _request("GET", "/api/v1/user/preferences")
    if isinstance(data, dict) and isinstance(data.get("preferences"), dict):
        return data["preferences"]
    return {}


def update_preferences(patch: dict[str, Any]) -> bool:
    """Merge a patch into the stored preferences and push it.

    The endpoint takes the whole preferences document under ``preferences``,
    not the bare object, and 409s on a stale ``modified_at``.
    """
    raw = _request("GET", "/api/v1/user/preferences")
    document = raw.get("preferences") if isinstance(raw, dict) else None
    current = dict(document) if isinstance(document, dict) else {}
    current.update(patch)
    body = {"preferences": current}
    if isinstance(raw, dict) and raw.get("modified_at"):
        body["modified_at"] = raw["modified_at"]
    result = _request("POST", "/api/v1/user/preferences", body)
    return bool(result)


def stats() -> dict[str, Any]:
    data = _request("GET", "/history/stats")
    return data if isinstance(data, dict) else {}


def insights() -> dict[str, Any]:
    data = _request("GET", "/api/v1/insights")
    return data if isinstance(data, dict) else {}


def insights_heatmap() -> dict[str, Any]:
    data = _request("GET", "/api/v1/insights/heatmap")
    return data if isinstance(data, dict) else {}


def notetaker_quota() -> dict[str, Any]:
    data = _request("GET", "/api/v1/meetings/weekly-quota")
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# Dictionary and snippets (both live in the account dictionary)
# --------------------------------------------------------------------------- #


def dictionary() -> list[dict[str, Any]]:
    data = _request("GET", "/api/v1/dictionary/personal")
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def team_dictionary() -> list[dict[str, Any]]:
    for path in ("/api/v1/dictionary/team", "/api/v1/dictionary/shared"):
        try:
            data = _request("GET", path)
        except FlowError:
            continue
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    return []


def _stamp() -> str:
    # Their client stores `new Date().toISOString()`, i.e. UTC with the Z. A
    # stamp without it parses as local time and loses every conflict check.
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".000Z"


def _word_item(word: str, replacement: str | None = None, snippet: bool = False) -> dict:
    now = _stamp()
    return {
        "id": str(uuid.uuid4()),
        "team_dictionary_id": "00000000-0000-0000-0000-000000000000",
        "word": word,
        "replacement": replacement or None,
        "replacement_html": None,
        "is_manual": True,
        "is_deleted": False,
        "is_snippet": bool(snippet),
        "frequency_used": 0,
        "source": "manual",
        "created_at": now,
        "modified_at": now,
        "last_used": None,
    }


def update_dictionary(items: list[dict[str, Any]]) -> bool:
    return bool(_request("POST", "/api/v1/dictionary/personal", items))


def add_word(word: str, replacement: str | None = None, snippet: bool = False) -> bool:
    """Add or update one word, posting only that item.

    The endpoint takes the changed items, not the whole dictionary (their own
    client sends a delta after merging locally), so posting the full list can
    be rejected and also fights every other machine on `modified_at`.
    """
    word = word.strip()
    if not word:
        return False
    for item in dictionary():
        if str(item.get("word", "")).strip().lower() == word.lower() and not item.get(
            "is_deleted"
        ):
            if item.get("is_snippet") == bool(snippet) and (
                str(item.get("replacement") or "") == (replacement or "")
            ):
                return True
            item = {**item}
            item["replacement"] = replacement
            item["is_snippet"] = bool(snippet)
            item["is_deleted"] = False
            item["modified_at"] = _stamp()
            return update_dictionary([item])
    return update_dictionary([_word_item(word, replacement, snippet)])


def delete_word(item_id: str) -> bool:
    """Mark one entry deleted, without re-posting everything else."""
    if not item_id:
        return False
    for item in dictionary():
        if str(item.get("id")) == item_id:
            item = {**item, "is_deleted": True, "modified_at": _stamp()}
            return update_dictionary([item])
    return False


def words() -> list[str]:
    """Plain dictionary words, starred first, for the dictation context."""
    items = dictionary()
    starred = [i for i in items if i.get("is_starred") or i.get("isStarred")]
    plain = [i for i in items if i not in starred]
    out = []
    for item in starred + plain:
        word = str(item.get("word") or "").strip()
        if word and not item.get("is_snippet") and not item.get("is_deleted"):
            out.append(word)
    return out[:256]


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #

SHARE_TYPE_META = "no"
SHARE_TYPE_FULL = "yes"


def share_text_enabled(prefs: dict[str, Any]) -> bool:
    """Whether the account may receive the words of a dictation.

    Their client treats `privacy_mode` and `share_data` as one switch in two
    spellings, and trusts the explicit `share_data` value when it is present.
    With sharing off the upload carries metadata only, which is why dictations
    then never appear in the account no matter which machine made them.
    """
    value = prefs.get("share_data")
    if isinstance(value, bool):
        return value
    return not bool(prefs.get("privacy_mode"))


def upload_history(
    text: str,
    raw: str,
    *,
    app: str = "",
    url: str = "",
    duration: float = 0.0,
    elapsed: float = 0.0,
    detected_language: str = "",
    language: str = "",
    transcript_id: str = "",
    style_settings: dict[str, Any] | None = None,
    share_text: bool = True,
) -> bool:
    """Push one dictation row the way their HistoryManager does."""
    _auth()  # raises when the session is gone, before any work is done
    words = len(text.split())
    entity = transcript_id or str(uuid.uuid4())
    now = time.time()
    row: dict[str, Any] = {
        "transcriptEntityId": entity[:36],
        "numWords": words,
        "duration": round(float(duration), 3),
        "speechDuration": round(float(duration), 3),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now)),
        "timezoneOffsetMinutes": -int(time.localtime(now).tm_gmtoff / 60),
        "status": "formatted",
        "app": app or "",
        "url": url or "",
        "platform": PLATFORM,
        "appVersion": CLIENT_VERSION,
        "micDevice": "default",
        "language": language or "",
        "detectedLanguage": detected_language or "",
        "averageLogProb": None,
        "e2eLatency": int(max(0.0, float(elapsed)) * 1000),
        "transcriptOrigin": "desktop",
        "transcriptCommand": "ptt",
        "calledExternalAsr": False,
        "numWordsCorrected": 0,
        "numDictionaryReplacements": 0,
        "shareType": SHARE_TYPE_FULL if share_text else SHARE_TYPE_META,
        "needsUploading": False,
        "personalizationStyleSettings": style_settings or None,
    }
    if share_text:
        row["asrText"] = raw
        row["formattedText"] = text
        row["pastedText"] = text
    # Their client sends only the rows; the account comes from the token.
    body: dict[str, Any] = {"history": [row]}
    result = _request("POST", "/history/upload", body, params={"platform": PLATFORM})
    if not isinstance(result, dict):
        raise FlowError("history upload returned no receipt")
    saved = int(result.get("numRowsSaved") or 0)
    ids = result.get("transcriptIds") or []
    if saved < 1:
        raise FlowError(
            "the account did not store the dictation: " + json.dumps(result)[:200]
        )
    if isinstance(ids, list) and ids and ids[0] != entity:
        row["transcriptEntityId"] = str(ids[0])
    return True


# --------------------------------------------------------------------------- #
# Dictation context
# --------------------------------------------------------------------------- #


def app_type_for(app: str) -> str:
    """The `app` value /llm/dictation accepts for this window.

    ``work`` is only a style category — the wire enum has no such value, so it
    travels as ``other``.
    """
    kind = style_category(app)
    return kind if kind in APP_TYPES else "other"


def style_category(app: str) -> str:
    """The personalization bucket this window belongs to (work/email/other)."""
    window = (app or "").lower()
    for hints, kind in _APP_HINTS:
        if any(hint in window for hint in hints):
            return kind
    return "other"


def textbox_context(clipboard_text: str = "", editable: bool = False) -> dict[str, Any]:
    """The shape their client sends for `context.textbox_contents`.

    On Windows/macOS this comes from the accessibility API. Wayland exposes no
    accessibility tree to us, so the request says so plainly instead of passing
    the clipboard off as the field's text: ``accessibilityIsFunctioning`` false
    and ``couldNotGetTextBoxInfo`` true are what their own client sends when it
    cannot read the focused field either.
    """
    return {
        "contents": "",
        "beforeText": "",
        "selectedText": "",
        "afterText": "",
        "accessibilityIsFunctioning": False,
        "couldNotGetTextBoxInfo": True,
        "isEditable": bool(editable),
    }


# Style enums used by their personalization proto. The JSON fallback serializes
# them as these names.
_STYLE_VALUES = {
    "default": "DEFAULT",
    "formal": "FORMAL",
    "casual": "CASUAL",
    "very_casual": "VERY_CASUAL",
    "veryCasual": "VERY_CASUAL",
    "excited": "EXCITED",
    "genz": "GENZ",
    "Formal": "FORMAL",
    "Casual": "CASUAL",
}
_EDITING_STRENGTH = {"high": "MEDIUM", "medium": "LIGHT"}


def style_settings(prefs: dict[str, Any], app: str) -> dict[str, Any]:
    """Reproduce their getStyleConfig() from the account preferences.

    ``generalStyle`` is a single style for this dictation: the account keeps one
    per app category, so we pick the category of the focused window. ``app`` is
    either a window class or one of the wire app types.
    """
    styles = prefs.get("personalization_styles") or {}
    key = app if app in ("email", "ai", "messaging", "other", "work") else style_category(app)
    if key in ("ai", "messaging"):
        key = "other"
    style = "default"
    if isinstance(styles, dict):
        style = str(styles.get(key) or styles.get("other") or "default")
    cleanup = str(prefs.get("auto_cleanup_level") or "light").lower()
    return {
        "generalStyle": _STYLE_VALUES.get(style, "DEFAULT"),
        "overrideStyle": "UNSPECIFIED",
        "tagging": {"slack": False},
        "signature": {"flowSignaturePrefix": "UNSPECIFIED", "signEmails": False},
        "editingStrength": _EDITING_STRENGTH.get(cleanup, "VERBATIM"),
    }


def languages(prefs: dict[str, Any]) -> list[str]:
    values = prefs.get("output_languages") or []
    if isinstance(values, list):
        return [str(v) for v in values if isinstance(v, str) and v]
    return []


# --------------------------------------------------------------------------- #
# Transforms
# --------------------------------------------------------------------------- #


def transform_suggestions(text: str) -> list[dict[str, Any]]:
    data = _request(
        "POST", "/api/v1/transform/suggestions", {"content": text}, timeout=25
    )
    if isinstance(data, dict) and isinstance(data.get("suggestions"), list):
        return [item for item in data["suggestions"] if isinstance(item, dict)]
    return []


def transform(text: str, suggestion: dict[str, Any]) -> str:
    """Run one of their transforms through the same SSE endpoint."""
    body = {
        "content": text,
        "prompt": str(suggestion.get("prompt") or ""),
        "suggestion_id": str(suggestion.get("id") or ""),
    }
    return _transform_stream("/api/v1/transform/apply/stream", body)


def transform_dynamic(text: str, instruction: str) -> str:
    """Free-form instruction, the path behind "Translate to…" and the typed box.

    Their stream endpoint accepts any prompt with an empty suggestion id, so a
    translation runs on the same models as the presets and is not guessed
    locally.
    """
    instruction = instruction.strip()
    if not instruction:
        raise FlowError("write an instruction first")
    return _transform_stream(
        "/api/v1/transform/apply/stream",
        {"content": text, "prompt": instruction, "suggestion_id": ""},
    )


def _transform_stream(path: str, body: dict[str, Any]) -> str:
    auth = _auth()
    request = urllib.request.Request(
        wispr_api.API_BASE + path,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": auth.access_token,
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise FlowError(f"transform HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise FlowError(f"transform failed: {exc}") from exc

    event = ""
    for line in raw.splitlines():
        line = line.rstrip("\r")
        if line.startswith("event:"):
            event = line[6:].strip()
            continue
        if line.startswith("data:"):
            payload = line[5:].lstrip()
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if event == "error":
                raise FlowError(str(data.get("detail") or "transform failed"))
            if event == "result":
                value = data.get("transformed_text")
                if isinstance(value, str):
                    return value.strip()
    raise FlowError("transform stream ended without a result")


# --------------------------------------------------------------------------- #
# Notetaker (their meeting pipeline)
# --------------------------------------------------------------------------- #


def create_meeting(
    started_at: float,
    ended_at: float,
    title: str = "",
    recorded_ms: int = 0,
) -> str:
    """Push a meeting row so the server has one to attach audio and notes to."""
    meeting_id = str(uuid.uuid4())
    now = time.time()
    row = {
        "id": meeting_id,
        "title": title or time.strftime("Meeting %b %-d, %H:%M", time.localtime(started_at)),
        "created_at": str(int(started_at * 1000)),
        "modified_at": str(int(now * 1000)),
        "is_deleted": False,
        "finalized": True,
        "live_transcript_uploaded": False,
        "calendar_external_id": None,
        "calendar_event_id": None,
        "ended_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ended_at)),
        "recorded_ms": int(recorded_ms or max(0, (ended_at - started_at) * 1000)),
        "import_source": None,
        "capture_platform": "desktop",
    }
    data = sync_meetings([row])
    acked = data.get("acked")
    if isinstance(acked, list) and acked and meeting_id not in acked:
        raise FlowError("the server did not accept the meeting")
    return meeting_id


def sync_meetings(
    meetings: list[dict[str, Any]] | None = None,
    last_sync_time: str = "0",
) -> dict[str, Any]:
    """One round of their meetings sync: push rows, take the account's back.

    This is the only door in and out of the account's Notetaker, and it works
    both ways: the body carries the rows this client changed since the
    watermark, and the response carries ``acked`` (our rows the server has) plus
    ``pull`` (the account's rows this client has not seen). A client that only
    pushes therefore records notes nobody else can see and never sees a note
    recorded on the phone, the web hub or the Windows app.
    """
    body = {
        "meetings": meetings or [],
        "last_sync_time": str(last_sync_time),
        "hard_refresh": False,
        "supports_refined_stamp_fetch": True,
    }
    data = _request("POST", "/api/v1/meetings/sync", body, timeout=30)
    return data if isinstance(data, dict) else {}


def pull_meetings(last_sync_time: str = "0") -> tuple[list[dict[str, Any]], str]:
    """Everything the account has that this client has not synced yet.

    Returns the rows plus the new watermark to send next time.
    """
    data = sync_meetings([], last_sync_time=last_sync_time)
    pull = data.get("pull")
    rows = [row for row in pull if isinstance(row, dict)] if isinstance(pull, list) else []
    return rows, str(data.get("sync_time") or last_sync_time)


def _ogg(wav: bytes) -> bytes:
    """Encode WAV to Opus/OGG, which is what their uploader sends."""
    ffmpeg = None
    for candidate in ("ffmpeg", "/usr/bin/ffmpeg"):
        if candidate and (os.path.sep not in candidate or Path(candidate).exists()):
            ffmpeg = candidate
            break
    if not ffmpeg:
        raise FlowError("ffmpeg is required to upload meeting audio")
    source = Path(config.cache_dir()) / f"note-{uuid.uuid4().hex}.wav"
    target = source.with_suffix(".ogg")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(wav)
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-c:a",
                "libopus",
                "-b:a",
                "32k",
                "-ar",
                "48000",
                str(target),
            ],
            capture_output=True,
            timeout=300,
        )
        if result.returncode != 0 or not target.exists():
            raise FlowError(
                "could not encode audio: "
                + result.stderr.decode("utf-8", "replace")[:200]
            )
        return target.read_bytes()
    finally:
        for path in (source, target):
            try:
                path.unlink()
            except OSError:
                pass


def upload_meeting_audio(meeting_id: str, wav: bytes) -> bool:
    """upload-url -> S3 POST, exactly like their uploader."""
    audio = _ogg(wav)
    upload = _request(
        "POST",
        f"/api/v1/meetings/{meeting_id}/upload-url",
        {"content_type": "audio/ogg", "size_bytes": len(audio)},
        timeout=30,
    )
    if not isinstance(upload, dict) or not upload.get("url"):
        raise FlowError("the server did not return an upload URL")
    url = str(upload["url"])
    fields = upload.get("fields") or {}
    boundary = "----whispr" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    content_type = mimetypes.guess_type("audio.ogg")[0] or "audio/ogg"
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="audio.ogg"\r\nContent-Type: {content_type}\r\n\r\n'.encode("utf-8")
    )
    chunks.append(audio)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    request = urllib.request.Request(
        url,
        data=b"".join(chunks),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        raise FlowError(f"audio upload failed: HTTP {exc.code}") from exc
    except Exception as exc:
        raise FlowError(f"audio upload failed: {exc}") from exc


MEETING_STATUSES = (
    "awaiting_audio",
    "transcribing",
    "summarizing",
    "complete",
    "failed",
    "abandoned",
)


def refined_lines(raw: Any) -> list[dict[str, Any]]:
    """Their refined transcript is newline-delimited JSON, one line per turn."""
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if not isinstance(raw, str):
        return []
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


# The mention grammar the desktop renderer uses, read out of their bundle:
# <@speaker:2> marks a refined speaker, <@person3:...> a contact, and
# <@U1234> / <@W1234|legal name> a Slack user. Anything else is literal text.
# The summary and transcript bodies both carry these tokens, which is why a
# note that is not run through this shows "<@speaker:2>" to the reader.
MENTION_RE = re.compile(r"<@(person3:[^<>\s]+|speaker:\d+|[UW][A-Z0-9]{1,31}(?:\|[^<>]*)?)>")


def speaker_names(status: dict[str, Any]) -> dict[str, str]:
    """Refined speaker id -> the name the account has for that person.

    ``speaker_map`` has two shapes in the bundles: a flat ``{id: name}`` map,
    and the current one, ``{assignments: {id: {dom, mic, llm, consensus}},
    people: {key: {name, origin, contactId}}}`` where each speaker points at a
    person in one of several recognition slots. Both are read here, and a
    speaker with no name is simply left out so the caller can fall back to an
    ordinal label -- exactly what their own label resolver does.
    """
    names: dict[str, str] = {}
    raw = status.get("speaker_map")
    if not isinstance(raw, dict):
        raw = {}
    people = raw.get("people")
    if not isinstance(people, dict):
        people = {}

    for key, value in raw.items():
        if key in ("assignments", "people"):
            continue
        if isinstance(value, str) and value.strip():
            names[str(key)] = value.strip()

    assignments = raw.get("assignments")
    if isinstance(assignments, dict):
        for speaker_id, ref in assignments.items():
            if not isinstance(ref, dict):
                continue
            for slot in ("consensus", "llm", "dom", "mic"):
                person = people.get(str(ref.get(slot) or ""))
                name = str(person.get("name") or "").strip() if isinstance(person, dict) else ""
                if name:
                    names[str(speaker_id)] = name
                    break

    for item in refined_lines(status.get("refined_transcript")):
        speaker = item.get("speaker")
        if not isinstance(speaker, dict):
            continue
        speaker_id = speaker.get("id")
        name = str(speaker.get("name") or "").strip()
        if speaker_id is not None and name:
            names.setdefault(str(speaker_id), name)
    return names


def format_mentions(text: str, names: dict[str, str] | None = None) -> str:
    """Resolve their mention tokens into words a reader can read.

    A speaker nobody has named yet becomes "Speaker 2" -- their ordinal, not a
    made-up identity -- and an unnamed contact becomes "Someone", which is the
    same fallback their renderer uses.
    """
    if not text:
        return ""
    labels = names or {}

    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token.startswith("speaker:"):
            speaker_id = token.split(":", 1)[1]
            return labels.get(speaker_id) or f"Speaker {speaker_id}"
        if token.startswith("person3:"):
            contact = token.split(":", 1)[1]
            return labels.get(contact) or "Someone"
        base, _, alternate = token.partition("|")
        return labels.get(base.upper()) or alternate.strip() or base

    return MENTION_RE.sub(replace, text)


def parsed_turns(status: dict[str, Any]) -> list[dict[str, str]]:
    """The refined transcript as turns: who spoke, when, and what they said.

    A turn carries a stable ``key`` (their refined speaker id), the ``name``
    their account has for that voice, the ``stamp`` from the payload and the
    spoken ``text``. An unnamed voice keeps an ordinal label, so the meeting
    view can group consecutive turns by speaker without inventing an identity.
    """
    lines = refined_lines(status.get("refined_transcript"))
    names = speaker_names(status)
    ordinals: dict[str, int] = {}
    turns: list[dict[str, str]] = []

    for item in lines:
        text = format_mentions(str(item.get("text") or "").strip(), names)
        if not text:
            continue
        speaker = item.get("speaker") if isinstance(item.get("speaker"), dict) else {}
        key = str(speaker.get("id") or "")
        if key and key not in ordinals:
            ordinals[key] = len(ordinals) + 1
        # A named speaker shows the name; everyone else keeps a stable ordinal
        # so two unheard-of voices never collapse into one "Speaker".
        label = names.get(key) or (f"Speaker {ordinals[key]}" if key else "Speaker")
        turns.append(
            {
                "key": key,
                "name": label,
                "stamp": str(item.get("timestamp") or "").strip(),
                "text": text,
            }
        )
    return turns


def transcript_text(status: dict[str, Any]) -> str:
    """Render the refined transcript as the plain text that gets stored."""
    turns = parsed_turns(status)
    if not turns:
        if isinstance(status.get("refined_transcript"), str):
            plain = format_mentions(
                str(status["refined_transcript"]).strip(), speaker_names(status)
            )
            return plain.strip()
        return ""
    out: list[str] = []
    for turn in turns:
        prefix = f"{turn['name']} {turn['stamp']}".strip()
        out.append(f"[{prefix}] {turn['text']}" if prefix else turn["text"])
    return "\n".join(out).strip()


def wait_for_note(
    meeting_id: str,
    timeout: float = 600.0,
    progress: Any = None,
    interval: float = 3.0,
) -> dict[str, Any]:
    """Poll their meeting pipeline until the refined notes and summary land."""
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        client_status = "summarizing" if last.get("transcript_ready") else "transcribing"
        try:
            last = meeting_status(meeting_id, client_status)
        except FlowError:
            time.sleep(interval)
            continue
        if progress is not None:
            try:
                progress(last)
            except Exception:
                pass
        if last.get("transcript_ready") and last.get("summary_ready"):
            break
        if str(last.get("refine_status") or "").lower() == "failed":
            raise FlowError("Wispr Flow could not refine this recording")
        time.sleep(interval)
    else:
        raise FlowError("Wispr Flow did not finish this note in time")
    return last


def meeting_status(meeting_id: str, client_status: str = "awaiting_audio") -> dict[str, Any]:
    if client_status not in MEETING_STATUSES:
        client_status = "transcribing"
    data = _request(
        "GET",
        f"/api/v1/meetings/{meeting_id}/status",
        params={"client_status": client_status},
        timeout=30,
    )
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# Other account surfaces
# --------------------------------------------------------------------------- #


def shared_note(slug: str) -> dict[str, Any]:
    data = _request("GET", f"/api/v1/meetings/shared/{urllib.parse.quote(slug)}")
    return data if isinstance(data, dict) else {}


def accept_share(slug: str) -> bool:
    _request("POST", "/api/v1/unread-shares/read", {"slugs": [slug]})
    return True


def base64_audio(wav: bytes) -> str:
    return base64.b64encode(wav).decode("ascii")
