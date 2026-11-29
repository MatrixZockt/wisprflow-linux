"""Audio capture and sound cues.

Recording uses `parec` (PipeWire / PulseAudio) which exists on every modern
Linux desktop. Raw PCM is buffered in memory so we never touch the disk for
privacy, and the level meter feeds the overlay.
"""

from __future__ import annotations

import io
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from . import config


# --------------------------------------------------------------------------- #
# Recording
# --------------------------------------------------------------------------- #


@dataclass
class Recording:
    wav: bytes
    duration: float
    peak_rms: float
    voiced_seconds: float
    source: str = ""


@dataclass
class Recorder:
    cfg: config.Config
    # Notetaker records both sides of a call the way Flow does: the microphone
    # and the default sink's monitor source, mixed into one track.
    system_audio: bool = False
    _proc: subprocess.Popen | None = None
    _thread: threading.Thread | None = None
    _chunks: list[bytes] = field(default_factory=list)
    _monitor_proc: subprocess.Popen | None = None
    _monitor_thread: threading.Thread | None = None
    _monitor_chunks: list[bytes] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)
    _on_level: object | None = None
    _started_at: float = 0.0
    _peak_rms: float = 0.0
    _voiced_frames: int = 0
    _frames: int = 0
    _level: float = 0.0
    # Level display adapts to the microphone: the ceiling follows the loudest
    # moment of this recording so a quiet mic still fills the meter.
    _ceiling: float = 0.02
    _floor: float = 0.0015

    @property
    def rate(self) -> int:
        return int(self.cfg.get("audio.sample_rate", 16000))

    @property
    def source(self) -> str:
        return str(self.cfg.get("audio.source") or "")

    def start(self, on_level=None) -> None:
        if self._proc is not None:
            raise RuntimeError("already recording")
        self._chunks = []
        self._stop = threading.Event()
        self._on_level = on_level
        self._started_at = time.monotonic()
        self._peak_rms = 0.0
        self._voiced_frames = 0
        self._frames = 0
        self._level = 0.0
        self._ceiling = 0.02

        cmd = [
            "parec",
            "--raw",
            "--format=s16le",
            f"--rate={self.rate}",
            "--channels=1",
            "--latency-msec=20",
            "--client-name=whispr",
        ]
        if self.source:
            cmd.append(f"--device={self.source}")
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self._thread = threading.Thread(target=self._reader, name="audio-reader", daemon=True)
        self._thread.start()

        self._monitor_proc = None
        self._monitor_thread = None
        self._monitor_chunks = []
        if self.system_audio:
            monitor = default_monitor()
            if monitor:
                sys_cmd = [
                    "parec",
                    "--raw",
                    "--format=s16le",
                    f"--rate={self.rate}",
                    "--channels=1",
                    "--latency-msec=20",
                    "--client-name=whispr-notetaker",
                    f"--device={monitor}",
                ]
                self._monitor_proc = subprocess.Popen(
                    sys_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                )
                self._monitor_thread = threading.Thread(
                    target=self._monitor_reader, name="audio-monitor", daemon=True
                )
                self._monitor_thread.start()

    def _reader(self) -> None:
        assert self._proc is not None
        self._pump(self._proc, self._chunks, measure=True)

    def _monitor_reader(self) -> None:
        if self._monitor_proc is None:
            return
        self._pump(self._monitor_proc, self._monitor_chunks, measure=False)

    def _pump(self, proc: subprocess.Popen, chunks: list[bytes], measure: bool) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        max_seconds = float(self.cfg.get("audio.max_seconds", 180))
        chunk_bytes = int(self.rate * 0.02) * 2  # 20 ms of s16 mono
        while not self._stop.is_set():
            data = stdout.read(chunk_bytes)
            if not data:
                break
            chunks.append(data)
            if not measure:
                if time.monotonic() - self._started_at >= max_seconds:
                    break
                continue
            if len(data) % 2:
                data = data[:-1]
            if data:
                samples = struct.unpack(f"<{len(data) // 2}h", data)
                rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
                self._frames += 1
                self._peak_rms = max(self._peak_rms, rms)
                if rms > 0.006:
                    self._voiced_frames += 1
                # Smoothed level for a pleasant-looking meter.
                self._level = max(self.map_level(rms), self._level * 0.60)
                if callable(self._on_level):
                    try:
                        self._on_level(self.level)
                    except Exception:
                        pass
            if time.monotonic() - self._started_at >= max_seconds:
                break
        if proc.poll() is None:
            proc.terminate()

    def map_level(self, rms: float) -> float:
        """0..1 for display, scaled to how loud this microphone really is.

        Speech at 16 kHz mono is only a few percent RMS, and a quiet mic can sit
        just above the noise floor while still transcribing perfectly. The
        ceiling tracks the loudest moment so far and slowly falls back, which is
        what makes the meter move instead of looking dead.
        """
        self._ceiling = max(self._ceiling * 0.985, rms, 0.008)
        span = max(1e-5, self._ceiling - self._floor)
        value = (rms - self._floor) / span
        return max(0.0, min(1.0, value)) ** 0.65

    @property
    def level(self) -> float:
        """0..1 for display."""
        return min(1.0, self._level)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._started_at

    def stop(self) -> Recording:
        if self._proc is None:
            raise RuntimeError("not recording")
        self._stop.set()
        for proc in (self._proc, self._monitor_proc):
            if proc is None:
                continue
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)
        for thread in (self._thread, self._monitor_thread):
            if thread is not None:
                thread.join(timeout=1.5)
        self._proc = None
        self._thread = None
        self._monitor_proc = None
        self._monitor_thread = None

        pcm = b"".join(self._chunks)
        system_pcm = b"".join(self._monitor_chunks)
        self._monitor_chunks = []
        if system_pcm:
            wav = mix_pcm(pcm, system_pcm, self.rate)
        else:
            wav = pcm_to_wav(pcm, self.rate)
        duration = wav_duration(wav)
        source = self.source or "default"
        if system_pcm:
            source += " + system audio"
        return Recording(
            wav=wav,
            duration=duration,
            peak_rms=self._peak_rms,
            voiced_seconds=(self._voiced_frames * 0.02),
            source=source,
        )

    def cancel(self) -> None:
        try:
            self.stop()
        except RuntimeError:
            pass


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def encode_for_upload(data: bytes, cfg: config.Config) -> tuple[bytes, str]:
    """Compress a recording for the wire, returning ``(bytes, codec)``.

    Dictation is uploaded base64 in a JSON body, so PCM costs about 43 KB per
    second and the upload is what makes a dictation feel slow. Opus at 24 kbps
    is roughly a twentieth of that for speech, and the receiving service decodes
    it. Anything unexpected here falls back to the untouched WAV: a bigger
    upload is always better than a broken one.
    """
    if str(cfg.get("stt.upload_format", "opus")).lower() != "opus":
        return data, "wav"
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return data, "wav"
    bitrate = max(6, int(float(cfg.get("stt.upload_bitrate", 24) or 24)))
    command = [
        ffmpeg,
        "-loglevel",
        "error",
        "-nostdin",
        "-f",
        "wav",
        "-i",
        "pipe:0",
        "-c:a",
        "libopus",
        "-b:a",
        f"{bitrate}k",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "ogg",
        "pipe:1",
    ]
    try:
        result = subprocess.run(command, input=data, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return data, "wav"
    if result.returncode != 0 or not result.stdout:
        return data, "wav"
    return result.stdout, "opus"


def wav_duration(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            return wav.getnframes() / float(wav.getframerate() or 1)
    except Exception:
        return 0.0


def split_wav(data: bytes, max_seconds: float, overlap: float = 0.25, search: float = 3.0) -> list[bytes]:
    """Cut a WAV into pieces no longer than ``max_seconds``.

    Dictation services stop listening after roughly half a minute of audio and
    drop the rest without saying so, so a long take has to be sent in pieces.
    Each cut is placed on the quietest 40 ms inside the last few seconds of the
    window, which lands between words nearly every time; ``overlap`` repeats a
    sliver at the start of the next piece so a word spanning the cut is never
    lost, and the duplicate is removed again when the texts are joined.

    Returns a single-element list when the audio already fits.
    """
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            rate = wav.getframerate() or 16000
            width = wav.getsampwidth()
            channels = wav.getnchannels()
            frames = wav.readframes(wav.getnframes())
    except Exception:
        return [data]
    if width != 2 or channels != 1 or not frames:
        return [data]

    samples = array("h")
    samples.frombytes(frames[: len(frames) // 2 * 2])
    cap = max(1.0, float(max_seconds))
    total = len(samples)
    if total / rate <= cap:
        return [data]

    step = max(1, int(0.01 * rate))
    window = max(1, int(0.04 * rate))
    overlap_samples = max(0, int(overlap * rate))
    spans: list[tuple[int, int]] = []
    pos = 0
    while (total - pos) / rate > cap:
        low = pos + int(max(cap - search, cap * 0.5) * rate)
        high = pos + int(cap * rate)
        cut = high
        best = None
        for start in range(low, max(low + 1, high - window), step):
            piece = samples[start : start + window]
            energy = sum(abs(value) for value in piece) / len(piece)
            if best is None or energy < best:
                best, cut = energy, start
        # Sit in the middle of the quiet stretch, so the samples either side of
        # the cut are in the gap too.
        cut = min(high, cut + window // 2)
        cut = max(cut, pos + int(1.0 * rate))
        spans.append((pos, cut))
        pos = max(cut - overlap_samples, pos + int(0.5 * rate))
    spans.append((pos, total))

    pieces: list[bytes] = []
    for start, end in spans:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(samples[start:end].tobytes())
        pieces.append(buf.getvalue())
    return pieces


# --------------------------------------------------------------------------- #
# Devices
# --------------------------------------------------------------------------- #


def list_sources() -> list[dict[str, str]]:
    """Return capture sources from PulseAudio/PipeWire, skipping monitors."""
    out: list[dict[str, str]] = []
    try:
        text = subprocess.run(
            ["pactl", "list", "short", "sources"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    default = default_source()
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if not name or name.endswith(".monitor"):
            continue
        out.append(
            {
                "name": name,
                "driver": parts[2] if len(parts) > 2 else "",
                "state": parts[4] if len(parts) > 4 else "",
                "default": "yes" if name == default else "",
            }
        )
    return out


def default_monitor() -> str:
    """The monitor source of the default sink (what the speakers play)."""
    try:
        sink = subprocess.run(
            ["pactl", "get-default-sink"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    if not sink:
        return ""
    return f"{sink}.monitor"


def mix_pcm(mic: bytes, system: bytes, rate: int) -> bytes:
    """Mix two s16 mono tracks with ffmpeg, falling back to the microphone."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not system:
        return pcm_to_wav(mic, rate)
    try:
        with tempfile.TemporaryDirectory(prefix="whispr-mix-") as tmp:
            mic_path = Path(tmp) / "mic.wav"
            sys_path = Path(tmp) / "system.wav"
            out_path = Path(tmp) / "mixed.wav"
            mic_path.write_bytes(pcm_to_wav(mic, rate))
            sys_path.write_bytes(pcm_to_wav(system, rate))
            result = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(mic_path),
                    "-i",
                    str(sys_path),
                    "-filter_complex",
                    "amix=inputs=2:duration=longest:dropout_transition=0:normalize=0",
                    "-ac",
                    "1",
                    "-ar",
                    str(rate),
                    str(out_path),
                ],
                capture_output=True,
                timeout=300,
            )
            if result.returncode == 0 and out_path.exists():
                mixed = out_path.read_bytes()
                if mixed:
                    return mixed
    except (OSError, subprocess.SubprocessError):
        pass
    return pcm_to_wav(mic, rate)


CONFERENCE_HINTS = (
    "zoom",
    "teams",
    "webex",
    "meet",
    "jitsi",
    "whereby",
    "discord",
    "slack",
    "skype",
    "gotomeeting",
    "bluejeans",
    "zulip",
    "chrome",
    "chromium",
    "brave",
    "firefox",
    "msedge",
)


def conference_capture() -> str:
    """Name of an app currently capturing the microphone, if it is a call app.

    PipeWire/PulseAudio records every capture client in `source-outputs`; this
    is how Flow's own recorder notices a meeting has started, without any
    calendar or screen access.
    """
    try:
        text = subprocess.run(
            ["pactl", "list", "source-outputs"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    if not text.strip():
        return ""
    name = ""
    binary = ""
    for line in text.splitlines() + [""]:
        stripped = line.strip()
        if stripped.startswith("application.name = "):
            name = stripped.split("=", 1)[1].strip().strip('"')
        elif stripped.startswith("application.process.binary = "):
            binary = stripped.split("=", 1)[1].strip().strip('"')
        elif not stripped:
            haystack = f"{name} {binary}".lower()
            for hint in CONFERENCE_HINTS:
                if hint in haystack:
                    return name or binary
            name = ""
            binary = ""
    return ""


def default_source() -> str:
    try:
        return subprocess.run(
            ["pactl", "get-default-source"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def mic_permission_ok() -> bool:
    return shutil.which("parec") is not None


# --------------------------------------------------------------------------- #
# Sound cues
# --------------------------------------------------------------------------- #


def _tone_wav(frequencies: list[tuple[float, float]], rate: int = 48000, fade: float = 0.012) -> bytes:
    """Build a short WAV from (frequency, duration) pairs with a soft envelope."""
    frames = bytearray()
    for freq, seconds in frequencies:
        count = int(rate * seconds)
        for i in range(count):
            t = i / rate
            env = 1.0
            if t < fade:
                env = t / fade
            remaining = seconds - t
            if remaining < fade:
                env = max(0.0, remaining / fade)
            # Two harmonics keep it from sounding like a test signal.
            value = math.sin(2 * math.pi * freq * t) * 0.7
            value += math.sin(2 * math.pi * freq * 2 * t) * 0.18
            frames += struct.pack("<h", int(max(-1.0, min(1.0, value * env)) * 22000))
    return pcm_to_wav(bytes(frames), rate)


_CUES: dict[str, bytes] | None = None


def _cue_files() -> dict[str, Path]:
    global _CUES
    cache = config.cache_dir() / "cues"
    cache.mkdir(parents=True, exist_ok=True)
    paths = {
        "start": cache / "start.wav",
        "stop": cache / "stop.wav",
        "done": cache / "done.wav",
        "error": cache / "error.wav",
    }
    if _CUES is not None and all(p.exists() for p in paths.values()):
        return paths
    tones = {
        # Rising two-note chirp: "go ahead".
        "start": [(520, 0.055), (780, 0.075)],
        # Soft falling note: "got it".
        "stop": [(680, 0.05), (470, 0.06)],
        "done": [(880, 0.045)],
        "error": [(320, 0.09), (240, 0.11)],
    }
    for name, segments in tones.items():
        path = paths[name]
        if not path.exists():
            path.write_bytes(_tone_wav(segments))
    _CUES = {name: path.read_bytes() for name, path in paths.items()}
    return paths


def play_cue(name: str, volume: float = 0.35) -> None:
    """Play a cue without blocking the caller."""
    try:
        paths = _cue_files()
        path = paths.get(name)
        if not path or not path.exists():
            return
        players = [("paplay", ["paplay", f"--volume={int(max(0.0, min(1.0, volume)) * 65536)}", str(path)])]
        players.append(("pw-play", ["pw-play", "--volume", f"{max(0.0, min(1.0, volume)):.2f}", str(path)]))
        for binary, cmd in players:
            if shutil.which(binary):
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
    except Exception:
        # Audio feedback must never break dictation.
        pass


def play_wav_bytes(data: bytes, volume: float = 0.35) -> None:
    """Play raw WAV bytes (used for the mic test)."""
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            fh.write(data)
            path = fh.name
        for binary, cmd in (
            ("paplay", ["paplay", f"--volume={int(volume * 65536)}", path]),
            ("pw-play", ["pw-play", path]),
        ):
            if shutil.which(binary):
                subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
                )
                return
    except Exception:
        pass
    finally:
        try:
            os.unlink(path)  # type: ignore[possibly-undefined]
        except Exception:
            pass
