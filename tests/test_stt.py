import io
import time
import wave

import pytest

from whispr import config, stt, wispr_api


def make_wav(samples: int = 1600, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x10\x00" * samples)
    return buf.getvalue()


def test_wav_to_samples_requires_numpy():
    pytest.importorskip("numpy")
    samples = stt.wav_to_samples(make_wav(800))
    assert len(samples) == 800
    assert abs(float(samples[0]) - 16 / 32768) < 1e-6


def test_model_catalog_entries_are_complete():
    for name, entry in stt.MODEL_CATALOG.items():
        assert entry["file"].startswith("ggml-")
        assert entry["file"].endswith(".bin")
        assert entry["size_mb"] > 0
        assert stt.model_path(name).name == entry["file"]


def test_engine_factory_returns_wispr_by_default():
    engine = stt.make_engine(config.Config())
    assert engine.name == "wispr"


def test_engine_factory_local_whispercpp():
    engine = stt.make_engine(config.Config({"stt": {"backend": "whispercpp"}}))
    assert engine.name == "whisper.cpp"


def test_engine_factory_remote():
    engine = stt.make_engine(config.Config({"stt": {"backend": "remote"}}))
    assert engine.name == "remote"


def test_multipart_body_contains_fields():
    body, content_type = stt._multipart({"language": "en"}, "audio.wav", b"RIFF")
    assert b'name="language"' in body
    assert b'filename="audio.wav"' in body
    assert body.startswith(b"--")
    assert "boundary=" in content_type


class _FakeAuth:
    access_token = "token"
    first_name = "Test"
    last_name = "User"
    user_id = "uid"
    email = "test@example.com"

    def expired(self) -> bool:
        return False


def _engine_with_fake_backend(monkeypatch, cfg=None):
    captured = {}

    def fake_dictate(auth, wav, config_, **kwargs):
        captured.update(kwargs)
        return {"asr_text": "new words", "text": "New words."}

    monkeypatch.setattr(wispr_api, "load_auth", lambda: _FakeAuth())
    monkeypatch.setattr(wispr_api, "dictate", fake_dictate)
    monkeypatch.setattr(wispr_api, "result_text", lambda result: result.get("text", ""))

    engine = stt.WisprEngine(cfg or config.Config({"context": {"ocr": False}}))
    engine._prefs = {"privacy_mode": True}
    engine._dictionary = []
    engine._context_at = time.monotonic()
    return engine, captured


def test_wispr_engine_does_not_send_previous_text_by_default(monkeypatch):
    engine, captured = _engine_with_fake_backend(monkeypatch)
    engine.transcribe(
        make_wav(),
        app_name="kitty",
        clipboard_text="",
        previous_text="Old sentence from before.",
        previous_asr="Old sentence from before.",
        previous_language="en",
    )
    assert captured["previous_text"] == ""
    assert captured["prev_asr"] == ""
    assert captured["prev_language"] is None


def test_wispr_engine_can_opt_into_continuation(monkeypatch):
    cfg = config.Config({"context": {"ocr": False, "continue_previous": True}})
    engine, captured = _engine_with_fake_backend(monkeypatch, cfg)
    engine.transcribe(make_wav(), app_name="kitty", previous_text="Old sentence.")
    assert captured["previous_text"] == "Old sentence."
