import io
import time
import wave

from whispr import audio, config, stt, wispr_api


def speech_like(seconds: float, rate: int = 16000, gap: float = 0.35) -> bytes:
    """A loud burst followed by a short gap, repeated: enough to have quiet spots."""
    samples = b""
    tone = b"\x40\x10" * int(0.9 * rate)
    silence = b"\x00\x00" * int(gap * rate)
    while len(samples) < int(seconds * rate) * 2:
        samples += tone + silence
    return _wav(samples, rate)


def _wav(frames: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(frames)
    return buf.getvalue()


def test_short_audio_is_not_split():
    wav = speech_like(12)
    assert audio.split_wav(wav, 20) == [wav]


def test_long_audio_is_split_into_bounded_pieces():
    wav = speech_like(95)
    pieces = audio.split_wav(wav, 20)
    assert len(pieces) >= 5
    for piece in pieces:
        assert audio.wav_duration(piece) <= 20.01


def test_split_keeps_every_second_of_speech():
    """Pieces overlap slightly, so nothing may fall between the cuts."""
    wav = speech_like(95)
    pieces = audio.split_wav(wav, 20, overlap=0.25)
    covered = sum(audio.wav_duration(piece) for piece in pieces)
    # 4 overlaps of 0.25 s plus the last piece's tail.
    assert covered >= 95 - 1.0


def test_split_falls_on_a_gap_not_mid_word():
    wav = speech_like(60)
    pieces = audio.split_wav(wav, 20, overlap=0.0)
    with wave.open(io.BytesIO(pieces[0])) as handle:
        frames = handle.readframes(handle.getnframes())
    tail = frames[-int(0.02 * 16000) * 2 :]
    # The cut lands in silence, so the last 20 ms are near-silent.
    assert max(abs(int.from_bytes(tail[i : i + 2], "little", signed=True)) for i in range(0, len(tail), 2)) == 0


def test_stitch_removes_the_words_two_pieces_share():
    joined = stt.stitch_chunk_texts(
        [
            "For the statuses, instead of showing committed.",
            "showing committed. I want the design next to the label.",
        ]
    )
    assert joined == "For the statuses, instead of showing committed. I want the design next to the label."


def test_stitch_keeps_words_that_only_look_similar():
    joined = stt.stitch_chunk_texts(["The task can be done.", "Done tasks can be hidden."])
    assert joined == "The task can be done. Done tasks can be hidden."


class _FakeAuth:
    access_token = "token"
    first_name = "Test"
    last_name = "User"
    user_id = "uid"
    email = "test@example.com"

    def expired(self) -> bool:
        return False


def test_long_dictation_is_sent_in_pieces_and_joined(monkeypatch):
    calls = []

    def fake_dictate(auth, wav, cfg, **kwargs):
        calls.append((audio.wav_duration(wav), kwargs))
        return {
            "asr_text": f"piece {len(calls)}",
            "llm_text": f"Piece {len(calls)}.",
            "detected_language": "en",
        }

    monkeypatch.setattr(wispr_api, "dictate", fake_dictate)
    engine = stt.WisprEngine(config.Config({"context": {"ocr": False}}))
    engine._auth = _FakeAuth()
    engine._prefs = {"privacy_mode": True}
    engine._dictionary = []
    engine._context_at = time.monotonic()

    transcript = engine.transcribe(speech_like(50), app_name="kitty", previous_text="Older words.")

    assert len(calls) == 3
    for _, kwargs in calls:
        assert kwargs["previous_text"] == ""
        assert kwargs["prev_asr"] == ""
    assert transcript.text == "Piece 1. Piece 2. Piece 3."
    assert transcript.raw == "piece 1 piece 2 piece 3"
