import base64
import json
import time

from whispr import config, wispr_api


def make_auth(**overrides):
    token = overrides.pop("access_token", "header.payload.signature")
    return wispr_api.Auth(access_token=token, first_name="Ada", last_name="Lovelace", **overrides)


def test_login_url_uses_device_code_handshake():
    url = wispr_api.login_url("abc-123")
    assert url.startswith("https://wisprflow.ai/login?")
    assert "device_code=abc-123" in url
    assert "auto_signin=true" in url
    # A third-party client must not claim trial bonuses.
    assert "grant_weekly_bonus" not in url


def test_login_stops_when_the_ui_cancels(monkeypatch):
    monkeypatch.setattr(wispr_api, "open_browser", lambda url: True)
    events = []
    try:
        wispr_api.login(
            on_event=lambda level, message: events.append((level, message)),
            interval=0,
            timeout=5,
            cancelled=lambda: True,
        )
    except wispr_api.WisprAuthError as exc:
        assert "cancel" in str(exc)
    else:
        raise AssertionError("a cancelled login must not wait for the browser")
    # The link is still emitted first, so the UI can offer it as a fallback.
    assert any(level == "url" for level, _message in events)


def test_jwt_expiry_is_read_from_claims():
    claims = {"exp": 1893456000}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    assert wispr_api._jwt_expiry(f"x.{payload}.y") == 1893456000.0
    assert wispr_api._jwt_expiry("not-a-jwt") == 0.0


def test_auth_from_poll_requires_token():
    auth = wispr_api.Auth.from_poll(
        {"status": "complete", "access_token": "tok", "refresh_token": "ref"}
    )
    assert auth.access_token == "tok"
    assert auth.refresh_token == "ref"


def test_auth_roundtrip_is_owner_only(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    auth = make_auth(expires_at=time.time() + 3600, email="a@example.com")
    path = wispr_api.save_auth(auth)
    assert path.exists()
    assert (path.stat().st_mode & 0o777) == 0o600
    loaded = wispr_api.load_auth()
    assert loaded is not None
    assert loaded.email == "a@example.com"
    assert not loaded.expired()
    wispr_api.clear_auth()
    assert wispr_api.load_auth() is None


def test_dictation_request_matches_desktop_schema():
    auth = make_auth(user_id="user-1")
    request = wispr_api.build_dictation_request(
        auth,
        b"RIFFxxxx",
        language="de",
        dictionary=["Hyprland"],
        app_name="kitty",
        style="casual",
    )
    assert request["access_token"] == auth.access_token
    assert base64.b64decode(request["audio"]) == b"RIFFxxxx"
    assert request["pipeline"] == ["transcribe", "align", "format"]
    assert request["language"] == ["de"]
    assert request["context"]["dictionary_context"] == ["Hyprland"]
    assert request["context"]["app"]["name"] == "kitty"
    assert request["context"]["app"]["type"] == "other"
    assert request["app"] == "other"
    assert request["context"]["content_text"] is None
    assert request["user"]["uuid"] == "user-1"
    # /llm/dictation validates this against its own platform enum, which has
    # no Linux value.
    assert request["metadata"]["client_platform"] == "desktop_windows"
    style = request["personalization_style_settings"]
    assert style["generalStyle"] == "CASUAL"
    assert style["editingStrength"] == "VERBATIM"


def test_app_type_only_uses_values_the_server_accepts():
    from whispr import flow

    assert flow.app_type_for("kitty") == "other"
    assert flow.app_type_for("Slack") == "messaging"
    assert flow.app_type_for("thunderbird") == "email"
    assert flow.app_type_for("chatgpt") == "ai"
    assert flow.style_category("kitty") == "work"
    request = wispr_api.build_dictation_request(make_auth(), b"x", app_name="Slack")
    assert request["app"] == "messaging"
    assert request["context"]["app"]["type"] == "messaging"


def test_auto_language_sends_empty_language_list():
    request = wispr_api.build_dictation_request(make_auth(), b"x", language="auto")
    assert request["language"] == []


def test_result_text_prefers_formatted_transcript():
    assert wispr_api.result_text({"status": "formatted", "llm_text": "Hello."}) == "Hello."
    assert wispr_api.result_text({"status": "raw_transcript", "asr_text": "hello"}) == "hello"
    assert wispr_api.result_text({"status": "empty"}) == ""


def test_result_text_raises_on_error_status():
    try:
        wispr_api.result_text({"status": "error", "asr_text": "boom"})
    except wispr_api.WisprAPIError as exc:
        assert "boom" in str(exc)
    else:
        raise AssertionError("expected WisprAPIError")


def test_engine_is_ready_only_when_signed_in(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    cfg = config.Config({"stt": {"backend": "wispr"}})
    ready, detail = __import__("whispr.stt", fromlist=["stt"]).engine_ready(cfg)
    assert not ready
    assert "login" in detail


def _jwt(exp: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"head.{payload}.sig"


def test_refresh_auth_rotates_the_session_file(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    stale = make_auth(access_token=_jwt(int(time.time()) + 60), refresh_token="old-ref")
    wispr_api.save_auth(stale)
    seen = {}

    def fake_request(method, url, body, headers, timeout):
        seen["url"] = url
        seen["body"] = json.loads(body)
        seen["api_key"] = bool(headers.get("apikey"))
        fresh = _jwt(int(time.time()) + 604800)
        return 200, json.dumps(
            {"access_token": fresh, "refresh_token": "new-ref", "expires_in": 604800}
        ).encode()

    monkeypatch.setattr(wispr_api, "_https_request", fake_request)
    auth = wispr_api.refresh_auth(stale.access_token)

    assert "grant_type=refresh_token" in seen["url"]
    assert seen["body"] == {"refresh_token": "old-ref"}
    assert seen["api_key"]
    assert auth.access_token != stale.access_token
    stored = wispr_api.load_auth()
    assert stored is not None
    assert stored.access_token == auth.access_token
    assert stored.refresh_token == "new-ref"
    assert not stored.expired()
    assert (tmp_path / "auth.json").stat().st_mode & 0o777 == 0o600


def test_refresh_auth_surfaces_a_revoked_session(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    wispr_api.save_auth(make_auth(refresh_token="dead-ref"))
    monkeypatch.setattr(
        wispr_api, "_https_request", lambda *a, **k: (400, b'{"error":"invalid_grant"}')
    )
    try:
        wispr_api.refresh_auth()
    except wispr_api.WisprAuthError as exc:
        assert "login" in str(exc)
    else:
        raise AssertionError("a revoked refresh token must ask for a sign-in")


def test_refresh_auth_keeps_a_token_another_process_renewed(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    live = make_auth(access_token=_jwt(int(time.time()) + 604800), refresh_token="live-ref")
    wispr_api.save_auth(live)

    def no_request(*_args, **_kwargs):
        raise AssertionError("a live token on disk must not be refreshed again")

    monkeypatch.setattr(wispr_api, "_https_request", no_request)
    auth = wispr_api.refresh_auth("the-old-token")
    assert auth.access_token == live.access_token


def test_ensure_auth_leaves_a_fresh_session_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    live = make_auth(access_token=_jwt(int(time.time()) + 604800), refresh_token="ref")
    wispr_api.save_auth(live)

    def no_request(*_args, **_kwargs):
        raise AssertionError("a week-old token is not refreshed on every call")

    monkeypatch.setattr(wispr_api, "_https_request", no_request)
    assert wispr_api.ensure_auth().access_token == live.access_token


def test_ensure_auth_renews_a_session_that_expired_while_the_machine_was_off(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    expired_at = int(time.time()) - 3600
    wispr_api.save_auth(
        make_auth(
            access_token=_jwt(expired_at),
            refresh_token="ref",
            expires_at=float(expired_at),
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
    auth = wispr_api.ensure_auth()
    assert auth.access_token == fresh
    assert not auth.expired()


def test_ensure_auth_without_a_refresh_token_asks_for_login(tmp_path, monkeypatch):
    monkeypatch.setattr(wispr_api.config, "config_dir", lambda: tmp_path)
    expired_at = int(time.time()) - 60
    wispr_api.save_auth(
        make_auth(access_token=_jwt(expired_at), expires_at=float(expired_at))
    )
    try:
        wispr_api.ensure_auth()
    except wispr_api.WisprAuthError as exc:
        assert "login" in str(exc)
    else:
        raise AssertionError("an expired token with nothing to renew it must not pass")
