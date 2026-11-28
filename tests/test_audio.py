"""The microphone meter: a quiet mic must still move the waveform."""

from whispr import audio, config


def meter() -> audio.Recorder:
    return audio.Recorder(config.Config())


def test_silence_stays_near_the_bottom():
    recorder = meter()
    for _ in range(40):
        level = recorder.map_level(0.0003)
    assert level < 0.05


def test_quiet_speech_fills_the_meter():
    # 0.004 RMS is a quiet microphone that still transcribes fine; the old
    # fixed gain drew this as a two-pixel bar and looked dead.
    recorder = meter()
    level = 0.0
    for _ in range(40):
        level = recorder.map_level(0.004)
    assert level > 0.4


def test_loud_speech_reaches_the_top_without_overflowing():
    recorder = meter()
    level = 0.0
    for _ in range(40):
        level = recorder.map_level(0.09)
    assert 0.9 <= level <= 1.0


def test_meter_adapts_back_down_after_a_loud_moment():
    recorder = meter()
    for _ in range(20):
        recorder.map_level(0.08)
    # One second of quiet (50 frames of 20 ms) should mostly close the ceiling.
    for _ in range(50):
        level = recorder.map_level(0.004)
    assert level < 0.9
