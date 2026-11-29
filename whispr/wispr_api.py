"""Wispr Flow backend client — the real service, on your own account.

Wispr Flow ships no Linux app, so this speaks to their production backend the
same way their desktop client does:

  1. generate a device code (a UUID)
  2. open https://wisprflow.ai/login?device_code=... in your browser
  3. poll https://api.wisprflow.ai/device/poll until the login completes
  4. POST audio to https://api.wisprflow.ai/llm/dictation

Everything here runs natively on Linux. No Wine, no bundled Windows binary.
The tokens belong to your account and never leave this machine.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import shutil
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import config

API_BASE = "https://api.wisprflow.ai"
WEB_BASE = "https://wisprflow.ai"
DEVICE_POLL = API_BASE + "/device/poll"
PROFILE_PATH = "/api/v1/user/profile"
DICTATION_PATH = "/llm/dictation"

USER_AGENT = "whispr-linux/0.1"


class WisprAuthError(RuntimeError):
    """Not signed in, or the session is no longer valid."""


class WisprAPIError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Stored account
# --------------------------------------------------------------------------- #


def auth_path() -> Path:
    return config.config_dir() / "auth.json"


def _jwt_expiry(token: str) -> float:
    """Read the `exp` claim so we can warn before a token goes stale."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        exp = claims.get("exp")
        return float(exp) if exp else 0.0
    except Exception:
        return 0.0


@dataclass
class Auth:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    user_id: str = ""
    plan: str = ""
    saved_at: float = field(default_factory=time.time)

    @property
    def name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p).strip()

    def expired(self, skew: float = 30.0) -> bool:
        return bool(self.expires_at) and self.expires_at <= time.time() + skew

    @classmethod
    def from_poll(cls, payload: dict[str, Any]) -> "Auth":
        token = str(payload.get("access_token") or "")
        if not token:
            raise WisprAuthError("login completed without an access token")
        return cls(
            access_token=token,
            refresh_token=str(payload.get("refresh_token") or ""),
            expires_at=_jwt_expiry(token),
            first_name=str(payload.get("first_name") or ""),
            last_name=str(payload.get("last_name") or ""),
            email=str(payload.get("email") or ""),
            user_id=str(payload.get("user_id") or payload.get("uuid") or ""),
        )


def load_auth() -> Auth | None:
    path = auth_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    token = str(data.get("access_token") or "")
    if not token:
        return None
    known = {f for f in Auth.__dataclass_fields__}  # type: ignore[attr-defined]
    return Auth(**{k: v for k, v in data.items() if k in known})


def save_auth(auth: Auth) -> Path:
    path = auth_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(auth), indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def clear_auth() -> None:
    try:
        auth_path().unlink()
    except FileNotFoundError:
        pass


# --------------------------------------------------------------------------- #
# Device-code login
# --------------------------------------------------------------------------- #


def login_url(device_code: str) -> str:
    # Same handshake as the desktop app. Trial/bonus flags are deliberately
    # omitted: signing in is all a third-party client should ask for.
    query = urllib.parse.urlencode({"device_code": device_code, "auto_signin": "true"})
    return f"{WEB_BASE}/login?{query}"


def open_browser(url: str) -> bool:
    try:
        if webbrowser.open(url):
            return True
    except Exception:
        pass
    opener = shutil.which("xdg-open")
    if opener:
        try:
            subprocess.Popen(
                [opener, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except Exception:
            pass
    return False


def poll_device_code(device_code: str, timeout: float = 8.0) -> dict[str, Any]:
    query = urllib.parse.urlencode({"device_code": device_code})
    request = urllib.request.Request(
        f"{DEVICE_POLL}?{query}",
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise WisprAPIError(f"device poll HTTP {exc.code}: {detail}", exc.code) from exc
    except Exception as exc:
        raise WisprAPIError(f"device poll failed: {exc}") from exc


def login(
    on_event: Callable[[str, str], None] | None = None,
    timeout: float = 300.0,
    interval: float = 2.0,
    open_browser_window: bool = True,
    cancelled: Callable[[], bool] | None = None,
) -> Auth:
    """Run the device-code handshake and store the resulting session.

    ``cancelled`` is polled between device-code polls so a UI can offer a
    Cancel button; the loop then raises WisprAuthError("login cancelled").
    """
    emit = on_event or (lambda level, message: None)
    code = str(uuid.uuid4())
    url = login_url(code)

    emit("url", url)
    if open_browser_window:
        emit("browser", "opened" if open_browser(url) else "manual")

    started = time.time()
    last_error = ""
    while time.time() - started < timeout:
        if cancelled is not None and cancelled():
            raise WisprAuthError("login cancelled")
        time.sleep(interval)
        if cancelled is not None and cancelled():
            raise WisprAuthError("login cancelled")
        try:
            payload = poll_device_code(code)
        except WisprAPIError as exc:
            last_error = str(exc)
            continue
        status = str(payload.get("status") or "")
        if status == "complete":
            auth = Auth.from_poll(payload)
            auth = enrich_profile(auth)
            save_auth(auth)
            emit("complete", auth.email or auth.name or "signed in")
            return auth
        if status in ("timeout", "expired", "denied"):
            raise WisprAuthError(f"login {status}")
        emit("pending", status or "pending")

    detail = f" ({last_error})" if last_error else ""
    raise WisprAuthError(f"login timed out after {int(timeout)}s{detail}")


def enrich_profile(auth: Auth) -> Auth:
    """Pull the account id/email the dictation request expects. Best effort."""
    try:
        profile = request_json("GET", PROFILE_PATH, auth=auth)
    except Exception:
        return auth
    if not isinstance(profile, dict):
        return auth
    user = profile.get("user") if isinstance(profile.get("user"), dict) else profile
    auth.user_id = str(
        user.get("user_id") or user.get("uuid") or user.get("id") or auth.user_id
    )
    auth.email = str(user.get("email") or auth.email)
    auth.first_name = str(user.get("first_name") or auth.first_name)
    auth.last_name = str(user.get("last_name") or auth.last_name)
    plan = user.get("plan") or user.get("subscription") or ""
    if isinstance(plan, dict):
        plan = plan.get("plan") or plan.get("name") or ""
    auth.plan = str(plan or auth.plan)
    return auth


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #


# A dictation opens a TLS connection that costs about half a second, so the
# connection is kept for the next request instead of being rebuilt each time.
# An idle connection may have been closed by the server; that shows up as a
# failed request and is retried once on a fresh connection, which is never
# slower than not reusing at all.
_CONNECTIONS: dict[str, list] = {}  # netloc -> [connection, timeout, lock]
_CONN_GUARD = threading.Lock()


def _connection(
    netloc: str, timeout: float
) -> tuple[http.client.HTTPSConnection, threading.Lock]:
    with _CONN_GUARD:
        entry = _CONNECTIONS.get(netloc)
        if entry is None or entry[1] != timeout:
            if entry is not None:
                try:
                    entry[0].close()
                except Exception:
                    pass
            connection = http.client.HTTPSConnection(
                netloc, timeout=timeout, context=ssl.create_default_context()
            )
            entry = [connection, timeout, threading.Lock()]
            _CONNECTIONS[netloc] = entry
        return entry[0], entry[2]


def _drop_connection(netloc: str, connection: http.client.HTTPSConnection) -> None:
    with _CONN_GUARD:
        entry = _CONNECTIONS.get(netloc)
        if entry is not None and entry[0] is connection:
            _CONNECTIONS.pop(netloc, None)
    try:
        connection.close()
    except Exception:
        pass


def _https_request(
    method: str, url: str, body: bytes | None, headers: dict[str, str], timeout: float
) -> tuple[int, bytes]:
    parts = urllib.parse.urlsplit(url)
    target = parts.path + (("?" + parts.query) if parts.query else "")
    failure: Exception | None = None
    for _attempt in (1, 2):
        connection, lock = _connection(parts.netloc, timeout)
        try:
            # http.client connections are not safe for concurrent requests; the
            # daemon may sync history while a dictation is in flight.
            with lock:
                connection.request(method, target, body=body, headers=headers)
                response = connection.getresponse()
                return response.status, response.read()
        except (http.client.HTTPException, OSError) as exc:
            failure = exc
            _drop_connection(parts.netloc, connection)
    raise WisprAPIError(f"Wispr request failed: {failure}") from failure


def request_json(
    method: str,
    path: str,
    auth: Auth | None = None,
    payload: Any = None,
    timeout: float = 30.0,
    base: str = API_BASE,
) -> Any:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    if auth is not None:
        # Their client sends the bare token, not a Bearer prefix.
        headers["Authorization"] = auth.access_token
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
    try:
        status, raw_bytes = _https_request(method, base + path, body, headers, timeout)
    except WisprAPIError:
        raise
    except Exception as exc:
        raise WisprAPIError(f"Wispr request failed: {exc}") from exc
    raw = raw_bytes.decode("utf-8", "replace")
    if status >= 400:
        if status == 401:
            raise WisprAuthError(
                "Wispr session expired or was rejected — run: whispr login"
            )
        raise WisprAPIError(f"Wispr HTTP {status}: {raw[:300]}", status)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WisprAPIError(f"unexpected response: {raw[:200]}") from exc


# --------------------------------------------------------------------------- #
# Dictation
# --------------------------------------------------------------------------- #


# The JSON dictation parser only accepts the legacy app enum. The newer
# work / personal_messaging / document values belong to their gRPC path and
# are rejected here, so they collapse to "other".
APP_TYPES = {"email", "ai", "messaging", "other"}
_APP_TYPE_ALIASES = {
    "work": "other",
    "personal_messaging": "other",
    "document": "other",
    "browser": "other",
}


def _app_type(value: str) -> str:
    value = _APP_TYPE_ALIASES.get(value, value)
    return value if value in APP_TYPES else "other"


PIPELINE = ["transcribe", "align", "format"]


def build_dictation_request(
    auth: Auth,
    wav: bytes,
    language: str = "",
    dictionary: list[str] | None = None,
    app_name: str = "",
    app_type: str = "",
    previous_text: str = "",
    style: str = "",
    session_id: str = "",
    prefs: dict[str, Any] | None = None,
    textbox: dict[str, Any] | None = None,
    entity_id: str = "",
    prev_asr: str = "",
    prev_language: str | None = None,
    ocr_context: list[str] | None = None,
) -> dict[str, Any]:
    """Reproduce the request body their desktop client posts to /llm/dictation.

    Mirrors ``serializeFlowRequest`` in their main bundle: the same keys, the
    same nested context object, the same style-settings message and the same
    metadata block. Their formatter reads the context to keep surrounding
    text, the account dictionary and the per-app style in mind.
    """
    from . import flow

    prefs = prefs if prefs is not None else {}
    kind = _app_type(app_type or flow.app_type_for(app_name))
    languages = flow.languages(prefs)
    if not languages:
        languages = [] if language in ("", "auto") else [language]
    settings = flow.style_settings(prefs, app_name or kind)
    if style and not prefs.get("personalization_styles"):
        mapped = {
            "default": "DEFAULT",
            "formal": "FORMAL",
            "casual": "CASUAL",
            "very_casual": "VERY_CASUAL",
            "excited": "EXCITED",
            "genz": "GENZ",
        }.get(style, "DEFAULT")
        settings["generalStyle"] = mapped
    textbox_contents = textbox if textbox is not None else {
        "contents": "",
        "beforeText": "",
        "selectedText": "",
        "afterText": "",
        "accessibilityIsFunctioning": False,
        "couldNotGetTextBoxInfo": True,
        "isEditable": False,
    }
    return {
        "access_token": auth.access_token,
        "audio": base64.b64encode(wav).decode("ascii"),
        "audio_packets": None,
        "pipeline": list(PIPELINE),
        "context": {
            "app": {"name": app_name, "bundle_id": app_name, "type": kind, "url": ""},
            "ax_context": [],
            "ocr_context": [str(word) for word in (ocr_context or [])][:200],
            "variable_names": [],
            "file_names": [],
            "dictionary_context": list(dictionary or [])[:256],
            "user_first_name": auth.first_name,
            "user_last_name": auth.last_name,
            "textbox_contents": textbox_contents,
            "content_text": None,
        },
        "personalization_style_settings": settings,
        "language": languages,
        "app": kind,
        "user": {"uuid": auth.user_id or ""},
        "metadata": {
            "session_id": session_id or str(uuid.uuid4()),
            "environment": "production",
            "client_platform": flow.PLATFORM,
            "client_version": flow.CLIENT_VERSION,
            "transcript_entity_uuid": entity_id or str(uuid.uuid4()),
        },
        "prev_asr_text": prev_asr or "",
        "prev_llm_text": previous_text or "",
        "prev_detected_language": prev_language or None,
        "last_nonempty_status": "formatted" if previous_text else None,
        "debug_mode": False,
        "test_mode": False,
    }


def dictate(
    auth: Auth,
    wav: bytes,
    cfg: config.Config,
    language: str = "",
    app_name: str = "",
    previous_text: str = "",
    app_type: str = "",
    clipboard_text: str = "",
    prefs: dict[str, Any] | None = None,
    dictionary: list[str] | None = None,
    entity_id: str = "",    prev_asr: str = "",
    prev_language: str | None = None,
    textbox: dict[str, Any] | None = None,
    ocr_context: list[str] | None = None,
) -> dict[str, Any]:
    from . import flow

    if prefs is None:
        try:
            prefs = flow.preferences()
        except Exception:
            prefs = {}
    if dictionary is None:
        try:
            dictionary = flow.words()
        except Exception:
            dictionary = [str(w) for w in (cfg.get("format.dictionary") or [])]
    if not app_type:
        app_type = flow.app_type_for(app_name)
    request = build_dictation_request(
        auth,
        wav,
        language=language or str(cfg.get("stt.language", "") or ""),
        dictionary=dictionary,
        app_name=app_name,
        app_type=app_type,
        previous_text=previous_text,
        style=str(cfg.get("format.style", "") or ""),
        prefs=prefs,
        textbox=textbox if textbox is not None else flow.textbox_context(clipboard_text),
        entity_id=entity_id,
        prev_asr=prev_asr,
        prev_language=prev_language,
        ocr_context=ocr_context,
    )
    timeout = float(cfg.get("stt.wispr_timeout", 45) or 45)
    result = request_json(
        "POST", DICTATION_PATH, auth=auth, payload={"request": request}, timeout=timeout
    )
    if not isinstance(result, dict):
        raise WisprAPIError("empty dictation response")
    result.setdefault("transcript_entity_uuid", request["metadata"]["transcript_entity_uuid"])
    return result


def result_text(result: dict[str, Any]) -> str:
    """Pick the best transcript the server returned."""
    status = str(result.get("status") or "")
    if status == "error":
        detail = result.get("llm_text") or result.get("asr_text") or "transcription error"
        raise WisprAPIError(str(detail))
    for key in ("llm_text", "pipeline_text", "pasted_text", "asr_text"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""
