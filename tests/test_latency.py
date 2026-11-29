import io
import shutil
import threading
import time
import wave

import pytest

from whispr import audio, config, stt, wispr_api


def make_wav(seconds: float = 2.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x10" * int(seconds * rate))
    return buf.getvalue()


def test_upload_falls_back_to_wav_without_ffmpeg(monkeypatch):
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    payload, codec = audio.encode_for_upload(make_wav(), config.Config())
    assert codec == "wav"
    assert payload == make_wav()


def test_upload_can_be_forced_to_wav():
    cfg = config.Config({"stt": {"upload_format": "wav"}})
    payload, codec = audio.encode_for_upload(make_wav(), cfg)
    assert codec == "wav"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_upload_compresses_to_opus_when_ffmpeg_is_available():
    cfg = config.Config()
    wav = make_wav(6.0)
    payload, codec = audio.encode_for_upload(wav, cfg)
    assert codec == "opus"
    assert payload[:4] == b"OggS"
    assert len(payload) < len(wav) / 4


def test_a_rejected_opus_upload_is_retried_as_wav(monkeypatch):
    attempts = []

    def fake_dictate(auth, blob, cfg, **kwargs):
        attempts.append(blob)
        if len(attempts) == 1:
            raise wispr_api.WisprAPIError("Wispr HTTP 415: unsupported", 415)
        return {"asr_text": "hello there", "llm_text": "Hello there."}

    monkeypatch.setattr(audio, "encode_for_upload", lambda wav, cfg: (b"OggS-opus", "opus"))
    monkeypatch.setattr(wispr_api, "dictate", fake_dictate)

    engine = stt.WisprEngine(config.Config({"context": {"ocr": False}}))
    engine._auth = FakeAuth()
    engine._prefs = {"privacy_mode": True}
    engine._context_at = time.monotonic()

    transcript = engine.transcribe(make_wav(), app_name="kitty")

    assert len(attempts) == 2
    assert attempts[0] == b"OggS-opus"
    assert attempts[1] == make_wav()
    assert transcript.text == "Hello there."


def test_stale_account_context_is_served_before_it_is_refreshed(monkeypatch):
    engine = stt.WisprEngine(config.Config())
    engine._prefs = {"privacy_mode": True}
    engine._dictionary = ["Hyprland"]
    engine._context_at = 0.0  # long expired

    fetched = threading.Event()

    def slow_fetch():
        time.sleep(0.05)
        fetched.set()
        return {"privacy_mode": False}, []

    monkeypatch.setattr(engine, "_fetch_context", slow_fetch)

    started = time.monotonic()
    prefs, dictionary = engine._context()
    elapsed = time.monotonic() - started

    assert prefs == {"privacy_mode": True}
    assert dictionary == ["Hyprland"]
    assert elapsed < 0.05  # the caller did not wait for the network
    assert fetched.wait(1.0)


class FakeAuth:
    access_token = "token"

    def expired(self) -> bool:
        return False


def test_unauthorised_response_still_reads_as_an_auth_error(monkeypatch):
    monkeypatch.setattr(
        wispr_api, "_https_request", lambda *args, **kwargs: (401, b"denied")
    )
    with pytest.raises(wispr_api.WisprAuthError):
        wispr_api.request_json("GET", "/x", auth=wispr_api.Auth(access_token="t"))


def test_server_error_carries_the_status_and_body(monkeypatch):
    monkeypatch.setattr(
        wispr_api, "_https_request", lambda *args, **kwargs: (503, b"overloaded")
    )
    with pytest.raises(wispr_api.WisprAPIError) as caught:
        wispr_api.request_json("GET", "/x")
    assert caught.value.status == 503
    assert "overloaded" in str(caught.value)
