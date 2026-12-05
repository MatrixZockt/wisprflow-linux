import json
import time

import pytest

from whispr import flow, wispr_api


def make_auth(**overrides):
    token = overrides.pop("access_token", "header.payload.signature")
    return wispr_api.Auth(access_token=token, first_name="Ada", last_name="Lovelace", **overrides)


@pytest.fixture()
def captured(monkeypatch):
    calls = []

    def fake_request(method, path, payload=None, params=None, timeout=30.0, base=None):
        calls.append({"method": method, "path": path, "payload": payload, "params": params})
        return {"numRowsSaved": 1, "transcriptIds": [payload["history"][0]["transcriptEntityId"]]}

    monkeypatch.setattr(flow, "_auth", lambda: make_auth(user_id="user-1"))
    monkeypatch.setattr(flow, "_request", fake_request)
    return calls


def test_history_upload_uses_an_accepted_platform(captured):
    assert flow.upload_history("Hello there, world.", "hello there world") is True
    call = captured[-1]
    assert call["path"] == "/history/upload"
    assert call["params"] == {"platform": "desktop_windows"}
    # Their client sends only the rows; the account comes from the token.
    assert set(call["payload"]) == {"history"}
    row = call["payload"]["history"][0]
    assert row["numWords"] == 3
    assert row["transcriptCommand"] == "ptt"
    assert row["status"] == "formatted"
    assert row["platform"] == "desktop_windows"
    assert isinstance(row["timezoneOffsetMinutes"], int)
    assert row["formattedText"] == "Hello there, world."


def test_share_text_follows_the_account_switch_in_either_spelling():
    assert flow.share_text_enabled({"share_data": True, "privacy_mode": False}) is True
    assert flow.share_text_enabled({"share_data": False, "privacy_mode": True}) is False
    # The explicit flag wins when both disagree, like their client.
    assert flow.share_text_enabled({"share_data": True, "privacy_mode": True}) is True
    assert flow.share_text_enabled({"privacy_mode": True}) is False
    assert flow.share_text_enabled({}) is True


def test_history_upload_raises_when_nothing_was_saved(monkeypatch):
    monkeypatch.setattr(flow, "_auth", lambda: make_auth(user_id="user-1"))
    monkeypatch.setattr(flow, "_request", lambda *a, **k: {"numRowsSaved": 0})
    with pytest.raises(flow.FlowError):
        flow.upload_history("Hello.", "Hello.")


def test_history_upload_rejects_a_missing_receipt(monkeypatch):
    monkeypatch.setattr(flow, "_auth", lambda: make_auth(user_id="user-1"))
    monkeypatch.setattr(flow, "_request", lambda *a, **k: None)
    with pytest.raises(flow.FlowError):
        flow.upload_history("Hello.", "Hello.")


def test_privacy_mode_uploads_metadata_only(captured):
    flow.upload_history("Secret words.", "secret words", share_text=False)
    row = captured[-1]["payload"]["history"][0]
    assert row["shareType"] == "no"
    assert "formattedText" not in row


def test_style_settings_follow_the_account_category():
    prefs = {
        "personalization_styles": {"work": "formal", "email": "casual", "other": "default"},
        "auto_cleanup_level": "high",
    }
    work = flow.style_settings(prefs, "kitty")
    email = flow.style_settings(prefs, "thunderbird")
    chat = flow.style_settings(prefs, "Slack")
    assert work["generalStyle"] == "FORMAL"
    assert email["generalStyle"] == "CASUAL"
    assert chat["generalStyle"] == "DEFAULT"
    assert work["editingStrength"] == "MEDIUM"


def test_refined_transcript_lines_become_readable_text():
    raw = "\n".join(
        [
            json.dumps(
                {
                    "timestamp": "00:00",
                    "text": "And so, my fellow Americans.",
                    "speaker": {"id": 1, "name": None},
                }
            ),
            json.dumps(
                {
                    "timestamp": "00:12",
                    "text": "Ask what you can do for your country.",
                    "speaker": {"id": 2, "name": "Ada"},
                }
            ),
        ]
    )
    text = flow.transcript_text({"refined_transcript": raw})
    # An unnamed voice keeps a stable ordinal, so two strangers never collapse
    # into one "Speaker" line.
    assert "[Speaker 1 00:00] And so, my fellow Americans." in text
    assert "[Ada 00:12] Ask what you can do for your country." in text


def test_turns_keep_the_speaker_the_time_and_the_words():
    raw = "\n".join(
        [
            json.dumps(
                {
                    "timestamp": "00:00",
                    "text": "Hi Alex, can you look at the shop page?",
                    "speaker": {"id": 2, "name": None},
                }
            ),
            json.dumps(
                {
                    "timestamp": "00:06",
                    "text": "Sure, send me the link.",
                    "speaker": {"id": 1, "name": "Alex"},
                }
            ),
        ]
    )
    turns = flow.parsed_turns(
        {"refined_transcript": raw, "speaker_map": {"2": "Hailey"}}
    )
    assert [turn["name"] for turn in turns] == ["Hailey", "Alex"]
    assert [turn["stamp"] for turn in turns] == ["00:00", "00:06"]
    assert turns[0]["text"] == "Hi Alex, can you look at the shop page?"
    # The key is what the meeting view groups consecutive turns by; two named
    # voices must never share one.
    assert turns[0]["key"] != turns[1]["key"]


def test_speaker_tokens_resolve_to_the_names_on_the_account():
    """Their summary carries <@speaker:N>; the account's speaker_map names it.

    The map ships in two shapes -- a flat {id: name} and the current
    {assignments, people} form -- and both have to resolve, or the reader is
    shown "<@speaker:2>" instead of a person.
    """
    flat = flow.speaker_names({"speaker_map": {"1": "Ada", "2": "Grace"}})
    assert flat == {"1": "Ada", "2": "Grace"}
    assert flow.format_mentions("<@speaker:2> agreed", flat) == "Grace agreed"

    current = flow.speaker_names(
        {
            "speaker_map": {
                "assignments": {"1": {"consensus": "self"}, "2": {"llm": "c-9"}},
                "people": {
                    "self": {"name": "Alex", "origin": "self"},
                    "c-9": {"name": "Hailey", "origin": "contact"},
                },
            }
        }
    )
    assert current == {"1": "Alex", "2": "Hailey"}
    assert flow.format_mentions("<@speaker:1> and <@speaker:2>", current) == "Alex and Hailey"


def test_unnamed_mentions_fall_back_instead_of_leaking_tokens():
    assert flow.format_mentions("<@speaker:3> spoke", {}) == "Speaker 3 spoke"
    assert flow.format_mentions("<@person3:abc> spoke", {}) == "Someone spoke"
    assert flow.format_mentions("<@U123|ada> spoke", {}) == "ada spoke"
    # No token, no change -- and a plain "a < b" is left alone.
    assert flow.format_mentions("a < b and c > d", {}) == "a < b and c > d"


def test_meeting_status_never_sends_an_invalid_client_status(monkeypatch):
    seen = []

    def fake_request(method, path, payload=None, params=None, timeout=30.0, base=None):
        seen.append(params)
        return {}

    monkeypatch.setattr(flow, "_auth", lambda: make_auth())
    monkeypatch.setattr(flow, "_request", fake_request)
    flow.meeting_status("meeting-1", "audio_uploaded")
    flow.meeting_status("meeting-1")
    assert seen[0]["client_status"] == "transcribing"
    assert seen[1]["client_status"] == "awaiting_audio"


def test_dictionary_posts_only_the_changed_item(monkeypatch):
    """The endpoint takes a delta; re-posting the whole dictionary fights the
    other machines and can be rejected outright."""
    posted = []
    existing = {
        "id": "word-1",
        "word": "Hyprland",
        "replacement": None,
        "is_snippet": False,
        "is_deleted": False,
        "modified_at": "2026-01-01T00:00:00.000Z",
    }

    def fake_request(method, path, payload=None, params=None, timeout=30.0, base=None):
        if method.upper() == "GET":
            return [existing]
        posted.append(payload)
        return True

    monkeypatch.setattr(flow, "_auth", lambda: make_auth())
    monkeypatch.setattr(flow, "_request", fake_request)

    assert flow.add_word("PipeWire") is True
    assert len(posted[-1]) == 1
    assert posted[-1][0]["word"] == "PipeWire"
    assert posted[-1][0]["is_deleted"] is False
    assert posted[-1][0]["modified_at"].endswith("Z")

    assert flow.delete_word("word-1") is True
    assert len(posted[-1]) == 1
    assert posted[-1][0]["id"] == "word-1"
    assert posted[-1][0]["is_deleted"] is True


def test_dictionary_keeps_a_snippet_and_its_expansion(monkeypatch):
    posted = []

    def fake_request(method, path, payload=None, params=None, timeout=30.0, base=None):
        if method.upper() == "GET":
            return []
        posted.append(payload)
        return True

    monkeypatch.setattr(flow, "_auth", lambda: make_auth())
    monkeypatch.setattr(flow, "_request", fake_request)
    flow.add_word("my email", "ada@example.com", snippet=True)
    item = posted[-1][0]
    assert item["is_snippet"] is True
    assert item["replacement"] == "ada@example.com"


def test_wait_for_note_stops_when_summary_is_ready(monkeypatch):
    responses = [
        {"transcript_ready": False, "summary_ready": False},
        {"transcript_ready": True, "summary_ready": False},
        {"transcript_ready": True, "summary_ready": True, "summary": "Done"},
    ]
    statuses = []

    def fake_status(meeting_id, client_status="awaiting_audio"):
        statuses.append(client_status)
        return responses.pop(0)

    monkeypatch.setattr(flow, "meeting_status", fake_status)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    result = flow.wait_for_note("meeting-1", timeout=5, interval=0)
    assert result["summary"] == "Done"
    assert statuses == ["transcribing", "transcribing", "summarizing"]


def test_pull_meetings_takes_the_account_rows_and_the_watermark(monkeypatch):
    calls = []

    def fake_request(method, path, payload=None, params=None, timeout=30.0, base=None):
        calls.append({"path": path, "payload": payload})
        return {
            "acked": [],
            "pull": [{"id": "meeting-1", "title": "Weekly sync"}, "junk"],
            "sync_time": "1234",
        }

    monkeypatch.setattr(flow, "_auth", lambda: make_auth())
    monkeypatch.setattr(flow, "_request", fake_request)
    rows, watermark = flow.pull_meetings("99")
    # A pull is the same endpoint with no local rows, so their server answers
    # with everything this client has not seen instead of only an ack.
    assert calls[-1]["path"] == "/api/v1/meetings/sync"
    assert calls[-1]["payload"]["meetings"] == []
    assert calls[-1]["payload"]["last_sync_time"] == "99"
    assert [row["id"] for row in rows] == ["meeting-1"]
    assert watermark == "1234"


def test_a_rejected_session_is_renewed_and_the_call_retried(tmp_path, monkeypatch):
    import io
    import urllib.error

    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    wispr_api.save_auth(
        make_auth(
            access_token="retired-token",
            refresh_token="ref-1",
            # Locally valid: only the server's 401 can trigger the renewal.
            expires_at=time.time() + 604800,
        )
    )
    fresh = _jwt(int(time.time()) + 604800)
    monkeypatch.setattr(
        wispr_api,
        "_https_request",
        lambda *a, **k: (
            200,
            json.dumps({"access_token": fresh, "refresh_token": "ref-2"}).encode(),
        ),
    )
    tokens = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self):
            return b'{"preferences": {}}'

    def fake_urlopen(request, timeout=30.0):
        tokens.append(request.get_header("Authorization"))
        if tokens[-1] == "retired-token":
            raise urllib.error.HTTPError(
                request.full_url, 401, "rejected", {}, io.BytesIO(b"denied")
            )
        return Response()

    monkeypatch.setattr(flow.urllib.request, "urlopen", fake_urlopen)
    assert flow.preferences() == {}
    # The retired token once, then the renewed one — and never a third try.
    assert tokens == ["retired-token", fresh]


def _jwt(exp: int) -> str:
    import base64

    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"head.{payload}.sig"
