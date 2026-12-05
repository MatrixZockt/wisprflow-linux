"""Speech-to-text engines.

Default: **whisper.cpp** — the actual OpenAI Whisper implementation, compiled
natively (CUDA/Vulkan/CPU) and run as a local server with the model resident in
memory. Nothing is sent anywhere.

Alternatives:
  * faster-whisper (CTranslate2) — same Whisper weights, optional CPU path
  * remote — any OpenAI-compatible /audio/transcriptions endpoint
"""

from __future__ import annotations

import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import audio, config

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_RATE = 16000

# Whisper models published for whisper.cpp (ggml format).
MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "large-v3-turbo-q5_0": {
        "file": "ggml-large-v3-turbo-q5_0.bin",
        "size_mb": 574,
        "note": "recommended: near large-v3 accuracy, GPU-fast, 100+ languages",
    },
    "large-v3-turbo": {
        "file": "ggml-large-v3-turbo.bin",
        "size_mb": 1624,
        "note": "full precision turbo",
    },
    "small.en": {
        "file": "ggml-small.en.bin",
        "size_mb": 466,
        "note": "English only, lighter",
    },
    "base.en": {
        "file": "ggml-base.en.bin",
        "size_mb": 148,
        "note": "fastest English option",
    },
    "medium": {
        "file": "ggml-medium.bin",
        "size_mb": 1536,
        "note": "multilingual, heavier",
    },
}
MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"


class STTError(RuntimeError):
    pass


@dataclass
class Transcript:
    text: str
    language: str = ""
    duration: float = 0.0
    elapsed: float = 0.0
    backend: str = ""
    model: str = ""
    raw: str = ""
    entity_id: str = ""


def _log(message: str) -> None:
    try:
        path = config.cache_dir() / "daemon.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} stt: {message}\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Model + binary discovery
# --------------------------------------------------------------------------- #


def models_dir() -> Path:
    return config.data_dir() / "models"


def model_path(name: str) -> Path:
    entry = MODEL_CATALOG.get(name)
    filename = entry["file"] if entry else name
    if filename.endswith(".bin"):
        return models_dir() / filename
    return models_dir() / f"ggml-{filename}.bin"


def find_model(name: str) -> Path | None:
    candidate = model_path(name)
    if candidate.exists() and candidate.stat().st_size > 1024 * 1024:
        return candidate
    # Allow a direct path in the config.
    if name.endswith(".bin") and Path(name).expanduser().exists():
        return Path(name).expanduser()
    # Any model in the models dir as a last resort.
    directory = models_dir()
    if directory.is_dir():
        for path in sorted(directory.glob("ggml-*.bin")):
            if path.stat().st_size > 1024 * 1024:
                return path
    return None


def _candidate_binaries(name: str) -> list[Path]:
    env = os.environ.get("WHISPR_" + name.upper().replace("-", "_"))
    candidates = []
    if env:
        candidates.append(Path(env).expanduser())
    candidates += [
        PROJECT_ROOT / "vendor" / "whisper.cpp" / "build" / "bin" / name,
        config.data_dir() / "bin" / name,
    ]
    found = shutil.which(name)
    if found:
        candidates.append(Path(found))
    return candidates


def find_binary(name: str) -> Path | None:
    for candidate in _candidate_binaries(name):
        if candidate.exists() and os.access(candidate, os.X_OK):
            return candidate
    return None


def server_binary() -> Path | None:
    return find_binary("whisper-server")


def cli_binary() -> Path | None:
    return find_binary("whisper-cli") or find_binary("main")


def build_info() -> dict[str, Any]:
    server = server_binary()
    cli = cli_binary()
    info: dict[str, Any] = {
        "server": str(server) if server else "",
        "cli": str(cli) if cli else "",
        "built_with": "",
        "models": [],
    }
    if server:
        lib_dir = server.parent.parent / "lib"
        candidates = list(lib_dir.glob("*cuda*")) + list(lib_dir.glob("*vulkan*"))
        names = [p.name.lower() for p in candidates]
        if any("cuda" in n for n in names):
            info["built_with"] = "cuda"
        elif any("vulkan" in n for n in names):
            info["built_with"] = "vulkan"
        else:
            info["built_with"] = "cpu"
    directory = models_dir()
    if directory.is_dir():
        info["models"] = [
            {"name": p.name, "mb": round(p.stat().st_size / 1e6)} for p in directory.glob("*.bin")
        ]
    return info


def download_model(name: str = "", progress=print) -> Path:
    name = name or str(config.Config.load().get("stt.model", "large-v3-turbo-q5_0"))
    entry = MODEL_CATALOG.get(name)
    if not entry:
        raise STTError(f"unknown model {name!r}; choose from {', '.join(MODEL_CATALOG)}")
    target = model_path(name)
    if target.exists() and target.stat().st_size > 1024 * 1024:
        progress(f"{target.name} already present ({target.stat().st_size / 1e6:.0f} MB)")
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"{MODEL_BASE_URL}/{entry['file']}"
    tmp = target.with_suffix(".part")
    progress(f"downloading {entry['file']} (~{entry['size_mb']} MB) from {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "whispr/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, open(tmp, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            last = 0.0
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if now - last > 1.0:
                    last = now
                    if total:
                        progress(f"  {done / 1e6:7.1f} / {total / 1e6:.0f} MB ({done * 100 // total}%)")
                    else:
                        progress(f"  {done / 1e6:7.1f} MB")
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise STTError(f"download failed: {exc}") from exc
    tmp.replace(target)
    progress(f"saved {target}")
    return target


# --------------------------------------------------------------------------- #
# WAV helpers
# --------------------------------------------------------------------------- #


def wav_to_samples(wav: bytes):
    """Decode 16-bit PCM WAV bytes into float32 mono samples."""
    import numpy as np

    with wave.open(io.BytesIO(wav), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    if width == 2:
        audio = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        audio = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        audio = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise STTError(f"unsupported sample width: {width * 8} bit")
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        ratio = SAMPLE_RATE / float(rate)
        target_len = int(round(len(audio) * ratio))
        if target_len > 0:
            indices = np.linspace(0, len(audio) - 1, target_len)
            audio = np.interp(indices, np.arange(len(audio)), audio).astype(np.float32)
    return np.ascontiguousarray(audio, dtype=np.float32)


def _multipart(fields: dict[str, str], filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----whispr" + uuid.uuid4().hex
    body = bytearray()
    for name, value in fields.items():
        body += f"--{boundary}\r\n".encode()
        body += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        body += str(value).encode() + b"\r\n"
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode()
    body += b"Content-Type: audio/wav\r\n\r\n"
    body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:  # pragma: no cover - network path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


# --------------------------------------------------------------------------- #
# whisper.cpp
# --------------------------------------------------------------------------- #


class WhisperCppEngine:
    name = "whisper.cpp"

    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.model_name = str(cfg.get("stt.model", "large-v3-turbo-q5_0"))
        self.model_file = find_model(self.model_name)
        self.server = server_binary()
        self.cli = cli_binary()
        self.proc: subprocess.Popen | None = None
        self.socket_path = config.runtime_dir() / "whisper.sock"
        self.log_path = config.cache_dir() / "whisper-server.log"
        self.backend = "unknown"
        self.device = "auto"
        self._lock = threading.RLock()
        self._warm_error = ""
        self._last_used = 0.0

    # -- lifecycle --------------------------------------------------------- #

    def info(self) -> dict[str, Any]:
        return {
            "engine": "whisper.cpp",
            "model": self.model_name,
            "model_path": str(self.model_file or ""),
            "device": self.backend,
            "server": str(self.server or ""),
            "error": self._warm_error,
        }

    def warm_async(self) -> None:
        threading.Thread(target=self._warm, name="whisper-warm", daemon=True).start()

    def _warm(self) -> None:
        try:
            self.ensure_server()
        except Exception as exc:
            self._warm_error = str(exc)
            _log(f"warm-up failed: {exc}")

    def ensure_server(self) -> None:
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                return
            if self.server is None:
                if self.cli is None:
                    raise STTError(
                        "whisper.cpp is not built. Run ./install.sh (or ./scripts/build-whisper.sh)."
                    )
                return
            self._start()

    def _start(self) -> None:
        assert self.server is not None
        if self.model_file is None:
            raise STTError(
                f"model {self.model_name!r} not found. Run: whispr model --download"
            )
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass

        language = str(self.cfg.get("stt.language", "auto") or "auto")
        threads = int(self.cfg.get("stt.threads", 0) or 0) or min(8, os.cpu_count() or 4)
        cmd = [
            str(self.server),
            "--model", str(self.model_file),
            "--host", str(self.socket_path),
            "--language", language,
            "--threads", str(threads),
            # Each dictation is independent: never carry text over from the
            # previous request (the server default is already no-context).
            "--suppress-nst",
        ]
        if not bool(self.cfg.get("stt.flash_attn", True)):
            cmd.append("--no-flash-attn")
        device = str(self.cfg.get("stt.device", "auto") or "auto")
        if device == "cpu":
            cmd.append("--no-gpu")
        prompt = self._prompt()
        if prompt:
            cmd += ["--prompt", prompt]

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.log_path, "ab", buffering=0)
        _log(f"starting whisper-server: {' '.join(cmd)}")
        self.proc = subprocess.Popen(
            cmd,
            stdout=handle,
            stderr=handle,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._await_ready()
        self.backend = self._detect_backend()

    def _await_ready(self, timeout: float = 90.0) -> None:
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            if self.proc is None or self.proc.poll() is not None:
                tail = self._log_tail()
                raise STTError(f"whisper-server exited during startup: {tail}")
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.5)
                    sock.connect(str(self.socket_path))
                _log(f"whisper-server ready in {time.monotonic() - started:.1f}s")
                return
            except (FileNotFoundError, ConnectionRefusedError, OSError):
                time.sleep(0.15)
        raise STTError("whisper-server did not become ready")

    def _log_tail(self, limit: int = 600) -> str:
        try:
            data = self.log_path.read_bytes()[-limit:]
            return data.decode("utf-8", "replace").strip().splitlines()[-1] if data else ""
        except Exception:
            return ""

    def _detect_backend(self) -> str:
        try:
            text = self.log_path.read_bytes()[-8000:].decode("utf-8", "replace")
        except Exception:
            return "unknown"
        for marker, label in (
            ("CUDA", "cuda"),
            ("Vulkan", "vulkan"),
            ("Metal", "metal"),
            ("BLAS", "blas"),
        ):
            if marker in text:
                return label
        return "cpu"

    def close(self) -> None:
        with self._lock:
            proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass

    # -- transcription ----------------------------------------------------- #

    def transcribe(self, wav: bytes, previous_text: str = "") -> Transcript:
        self.ensure_server()
        started = time.monotonic()
        if self.server is not None and self.proc is not None:
            try:
                text = self._http_transcribe(wav)
            except Exception as exc:
                _log(f"server request failed ({exc}); retrying once")
                self.close()
                self._warm_error = str(exc)
                self.ensure_server()
                text = self._http_transcribe(wav)
        else:
            text = self._cli_transcribe(wav)
        elapsed = time.monotonic() - started
        self._last_used = time.monotonic()
        return Transcript(
            text=text,
            language=str(self.cfg.get("stt.language", "auto")),
            elapsed=elapsed,
            backend="whisper.cpp/" + self.backend,
            model=self.model_name,
        )

    def _http_transcribe(self, wav: bytes) -> str:
        fields = {
            "temperature": "0.0",
            "temperature_inc": "0.0",
            "response_format": "json",
            "language": str(self.cfg.get("stt.language", "auto") or "auto"),
        }
        prompt = self._prompt()
        if prompt:
            fields["prompt"] = prompt
        body, content_type = _multipart(fields, "audio.wav", wav)
        conn = _UnixHTTPConnection(str(self.socket_path), timeout=float(self.cfg.get("stt.timeout", 90)))
        try:
            conn.request(
                "POST",
                "/inference",
                body=body,
                headers={"Content-Type": content_type, "Content-Length": str(len(body))},
            )
            response = conn.getresponse()
            raw = response.read().decode("utf-8", "replace")
            if response.status != 200:
                raise STTError(f"whisper-server HTTP {response.status}: {raw[:200]}")
        finally:
            conn.close()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise STTError(f"unexpected response: {raw[:200]}") from exc
        return str(payload.get("text", "")).strip()

    def _cli_transcribe(self, wav: bytes) -> str:
        if self.cli is None or self.model_file is None:
            raise STTError("no whisper binary available; run ./install.sh")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            handle.write(wav)
            path = handle.name
        prefix = path + ".out"
        try:
            cmd = [
                str(self.cli),
                "--model", str(self.model_file),
                "--file", path,
                "--output-json",
                "--output-file", prefix,
                "--no-timestamps",
                "--language", str(self.cfg.get("stt.language", "auto") or "auto"),
            ]
            if str(self.cfg.get("stt.device", "auto")) == "cpu":
                cmd.append("--no-gpu")
            prompt = self._prompt()
            if prompt:
                cmd += ["--prompt", prompt]
            result = subprocess.run(cmd, capture_output=True, timeout=180)
            if result.returncode != 0:
                raise STTError(result.stderr.decode("utf-8", "replace")[-300:])
            with open(prefix + ".json", encoding="utf-8") as fh:
                payload = json.load(fh)
            parts = [seg.get("text", "") for seg in payload.get("transcription", [])]
            return " ".join(p.strip() for p in parts if p.strip()).strip()
        finally:
            try:
                os.unlink(path)
                os.unlink(prefix + ".json")
            except OSError:
                pass

    def _prompt(self) -> str:
        parts = [str(self.cfg.get("stt.initial_prompt") or "").strip()]
        dictionary = self.cfg.get("format.dictionary") or []
        if dictionary:
            parts.append("Vocabulary: " + ", ".join(str(w) for w in dictionary) + ".")
        return " ".join(p for p in parts if p).strip()


# --------------------------------------------------------------------------- #
# faster-whisper (optional alternative runner)
# --------------------------------------------------------------------------- #


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.model = None
        self.device = "cpu"
        self.compute_type = "int8"
        self._lock = threading.Lock()
        self._warm_error = ""

    def info(self) -> dict[str, Any]:
        return {
            "engine": "faster-whisper",
            "model": str(self.cfg.get("stt.model")),
            "device": self.device,
            "error": self._warm_error,
        }

    def _pick(self) -> tuple[str, str]:
        want_device = str(self.cfg.get("stt.device", "auto"))
        want_compute = str(self.cfg.get("stt.compute_type", "auto"))
        if want_device == "cpu":
            return "cpu", ("int8" if want_compute == "auto" else want_compute)
        device = "cuda" if want_device in ("auto", "cuda") else want_device
        compute = "float16" if want_compute == "auto" and device == "cuda" else want_compute
        return device, ("int8" if compute == "auto" else compute)

    def load(self) -> None:
        if self.model is not None:
            return
        with self._lock:
            if self.model is not None:
                return
            try:
                from faster_whisper import WhisperModel
            except Exception as exc:
                raise STTError(f"faster-whisper not installed: {exc}") from exc
            name = str(self.cfg.get("stt.model", "small.en"))
            device, compute = self._pick()
            attempts = [(device, compute)]
            if device == "cuda":
                attempts.append(("cpu", "int8"))
            last: Exception | None = None
            for dev, ct in attempts:
                try:
                    self.model = WhisperModel(name, device=dev, compute_type=ct)
                    self.device = dev
                    self.compute_type = ct
                    _log(f"faster-whisper {name} ready on {dev}/{ct}")
                    return
                except Exception as exc:
                    last = exc
            raise STTError(f"could not load model: {last}")

    def warm_async(self) -> None:
        def run() -> None:
            try:
                self.load()
                import numpy as np

                list(self.model.transcribe(np.zeros(16000, dtype=np.float32), beam_size=1)[0])  # type: ignore[union-attr]
            except Exception as exc:
                self._warm_error = str(exc)
                _log(str(exc))

        threading.Thread(target=run, name="faster-warm", daemon=True).start()

    def transcribe(self, wav: bytes, previous_text: str = "") -> Transcript:
        self.load()
        assert self.model is not None
        samples = wav_to_samples(wav)
        started = time.monotonic()
        language = str(self.cfg.get("stt.language", "auto") or "")
        try:
            segments, info = self.model.transcribe(
                samples,
                language=None if language in ("", "auto") else language,
                beam_size=int(self.cfg.get("stt.beam_size", 1)),
                vad_filter=bool(self.cfg.get("stt.vad_filter", True)),
                vad_parameters={"min_silence_duration_ms": 300},
                condition_on_previous_text=False,
                initial_prompt=self._prompt() or None,
            )
            parts = [segment.text for segment in segments]
        except Exception as exc:
            raise STTError(f"transcription failed: {exc}") from exc
        return Transcript(
            text=" ".join(p.strip() for p in parts if p.strip()).strip(),
            language=getattr(info, "language", language) or language,
            duration=getattr(info, "duration", 0.0) or 0.0,
            elapsed=time.monotonic() - started,
            backend="faster-whisper/" + self.device,
            model=str(self.cfg.get("stt.model", "")),
        )

    def close(self) -> None:
        self.model = None

    def _prompt(self) -> str:
        parts = [str(self.cfg.get("stt.initial_prompt") or "").strip()]
        dictionary = self.cfg.get("format.dictionary") or []
        if dictionary:
            parts.append("Vocabulary: " + ", ".join(str(w) for w in dictionary) + ".")
        return " ".join(p for p in parts if p).strip()


# --------------------------------------------------------------------------- #
# Remote
# --------------------------------------------------------------------------- #


class RemoteEngine:
    name = "remote"

    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    def info(self) -> dict[str, Any]:
        return {
            "engine": "remote",
            "model": str(self.cfg.get("stt.remote_model")),
            "device": "network",
        }

    def warm_async(self) -> None:
        return

    def close(self) -> None:
        return

    def transcribe(self, wav: bytes, previous_text: str = "") -> Transcript:
        key = os.environ.get(str(self.cfg.get("stt.remote_api_key_env", "WHISPR_API_KEY")), "").strip()
        if not key:
            env = self.cfg.get("stt.remote_api_key_env", "WHISPR_API_KEY")
            raise STTError(f"missing API key: export {env}=... or set stt.backend=whispercpp")
        base = str(self.cfg.get("stt.remote_url", "")).rstrip("/")
        model = str(self.cfg.get("stt.remote_model", "whisper-1"))
        fields = {"model": model, "response_format": "json"}
        language = str(self.cfg.get("stt.language", "") or "")
        if language and language != "auto":
            fields["language"] = language
        body, content_type = _multipart(fields, "audio.wav", wav)
        request = urllib.request.Request(
            base + "/audio/transcriptions",
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": content_type,
                "User-Agent": "whispr/0.1",
            },
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(
                request, timeout=float(self.cfg.get("stt.remote_timeout", 60))
            ) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise STTError(f"remote STT HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise STTError(f"remote STT failed: {exc}") from exc
        return Transcript(
            text=str(payload.get("text", "")).strip(),
            language=str(payload.get("language", "") or ""),
            elapsed=time.monotonic() - started,
            backend="remote",
            model=model,
        )


# --------------------------------------------------------------------------- #
# Wispr Flow (their production backend, your account)
# --------------------------------------------------------------------------- #


def stitch_chunk_texts(parts: list[str]) -> str:
    """Join per-chunk transcripts, dropping the words they share.

    Chunks overlap by a fraction of a second so no word falls between them, so
    the last words of one chunk and the first words of the next can be the same
    words. Punctuation and casing are ignored while comparing, because the
    formatter capitalises each piece on its own.
    """
    def normalise(word: str) -> str:
        return "".join(ch for ch in word.lower() if ch.isalnum() or ch in "'")

    joined = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not joined:
            joined = part
            continue
        left = joined.split()
        right = part.split()
        # Two words or more: a single repeated word is far more often a real
        # word that happens to end one piece and start the next ("...done."
        # / "Done tasks...") than the same word spoken twice across the cut.
        shared = 0
        for size in range(min(8, len(left), len(right)), 1, -1):
            if [normalise(w) for w in left[-size:]] == [normalise(w) for w in right[:size]]:
                shared = size
                break
        rest = right[shared:]
        if rest:
            joined += " " + " ".join(rest)
    return joined.strip()


class WisprEngine:
    """The real Wispr Flow service, reached natively over HTTPS.

    Audio goes to https://api.wisprflow.ai/llm/dictation exactly as their
    desktop client sends it; the transcript comes back already formatted.

    The service transcribes only about half a minute of a single request and
    silently ignores whatever follows, so longer takes are sent in overlapping
    pieces and stitched back together.
    """

    name = "wispr"

    # Preferences and dictionary change rarely; their client keeps them in
    # memory. Re-fetching both on every dictation cost about three seconds
    # before the audio even left the machine.
    CONTEXT_TTL = 120.0
    # The cut-off is around 30 s of audio; staying well under it keeps each
    # piece comfortably inside what the service actually listens to.
    CHUNK_SECONDS = 20.0

    EMPTY_TEXTBOX = {
        "contents": "",
        "beforeText": "",
        "selectedText": "",
        "afterText": "",
        "accessibilityIsFunctioning": False,
        "couldNotGetTextBoxInfo": True,
        "isEditable": False,
    }

    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self._auth = None
        self._warm_error = ""
        self._prefs: dict[str, Any] | None = None
        self._dictionary: list[str] = []
        self._context_at = 0.0
        self._context_lock = threading.Lock()
        self._refreshing = False

    def _load(self):
        from . import wispr_api

        # Read the stored session each time: the app, the CLI or another
        # process may have renewed it since this engine started, and holding
        # a cached copy would keep using the token the server just retired.
        try:
            self._auth = wispr_api.ensure_auth()
            self._warm_error = ""
        except wispr_api.WisprAuthError as exc:
            self._auth = None
            self._warm_error = str(exc)
        return self._auth

    def info(self) -> dict[str, Any]:
        from . import wispr_api

        auth = self._load()
        return {
            "engine": "wispr",
            "model": "wispr-canto",
            "device": "cloud",
            "account": (auth.email or auth.name) if auth else "",
            "error": self._warm_error,
            "auth_path": str(wispr_api.auth_path()),
        }

    def warm_async(self) -> None:
        def run() -> None:
            auth = self._load()
            if auth is None:
                _log(self._warm_error or "not signed in (run: whispr login)")
                return
            # Preload what the first dictation needs, so the shortcut answers
            # instead of waiting on the account.
            try:
                self._context()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, name="wispr-warm", daemon=True).start()

    def _context(self) -> tuple[dict[str, Any], list[str]]:
        """Account preferences and dictionary, cached and fetched together.

        Refreshing them costs about a second. Once they are known, an expired
        copy is handed back as-is and refreshed behind the dictation, so the
        fetch never sits between the user releasing the key and their words
        landing in the field.
        """
        fresh = self._prefs is not None and time.monotonic() - self._context_at < self.CONTEXT_TTL
        if fresh:
            return dict(self._prefs or {}), list(self._dictionary)
        if self._prefs is not None:
            self._refresh_async()
            return dict(self._prefs), list(self._dictionary)
        return self._fetch_context()

    def _refresh_async(self) -> None:
        with self._context_lock:
            if self._refreshing:
                return
            self._refreshing = True

        def run() -> None:
            try:
                self._fetch_context()
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._context_lock:
                    self._refreshing = False

        threading.Thread(target=run, name="wispr-context", daemon=True).start()

    def _fetch_context(self) -> tuple[dict[str, Any], list[str]]:
        from . import flow

        prefs: dict[str, Any] = {}
        dictionary: list[str] = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            prefs_call = pool.submit(flow.preferences)
            words_call = pool.submit(flow.words)
            try:
                value = prefs_call.result(timeout=10)
                prefs = value if isinstance(value, dict) else {}
            except Exception:  # noqa: BLE001
                prefs = {}
            try:
                dictionary = [str(word) for word in (words_call.result(timeout=10) or [])]
            except Exception:  # noqa: BLE001
                dictionary = [str(w) for w in (self.cfg.get("format.dictionary") or [])]
        if prefs:
            self._prefs = prefs
            self._dictionary = dictionary
            self._context_at = time.monotonic()
        return prefs, dictionary

    def close(self) -> None:
        return

    def transcribe(
        self,
        wav: bytes,
        previous_text: str = "",
        app_name: str = "",
        clipboard_text: str = "",
        app_type: str = "",
        previous_asr: str = "",
        previous_language: str = "",
        textbox: dict | None = None,
        ocr_context: list[str] | None = None,
    ) -> Transcript:
        from . import flow, inject, wispr_api

        auth = self._load()
        if auth is None:
            detail = self._warm_error or "not signed in — run: whispr login"
            raise STTError(f"Wispr Flow: {detail}")

        if not app_name:
            try:
                app_name = inject.active_window_class()
            except Exception:
                app_name = ""
        if clipboard_text == "":
            try:
                clipboard_text = inject.clipboard_read()
            except Exception:
                clipboard_text = ""

        prefs, dictionary = self._context()

        if ocr_context is None and bool(self.cfg.get("context.ocr", True)):
            # Their client screenshots the focused window; here that is grim +
            # tesseract, and privacy mode keeps the screen off the wire.
            if not prefs.get("privacy_mode"):
                try:
                    from . import screen

                    ocr_context = screen.ocr_words()
                except Exception:  # noqa: BLE001
                    ocr_context = None

        # Their formatter treats a previous transcript as a continuation and
        # returns old + new text; only send it when the user asks for that.
        if not bool(self.cfg.get("context.continue_previous", False)):
            previous_text = ""
            previous_asr = ""
            previous_language = ""

        started = time.monotonic()
        limit = float(self.cfg.get("stt.chunk_seconds", self.CHUNK_SECONDS) or 0)
        pieces = audio.split_wav(wav, limit) if limit > 0 else [wav]
        texts: list[str] = []
        raws: list[str] = []
        languages: list[str] = []
        model = "wispr-canto"
        entity_id = ""
        for index, piece in enumerate(pieces):
            options = dict(
                app_name=app_name,
                # A piece is its own sentence: handing the service the previous
                # text makes it return old + new, which would double the words.
                previous_text=previous_text if index == 0 else "",
                app_type=app_type or flow.app_type_for(app_name),
                clipboard_text=clipboard_text,
                prefs=prefs,
                dictionary=dictionary,
                prev_asr=previous_asr if index == 0 else "",
                prev_language=(previous_language or None) if index == 0 else None,
                # Only the first piece sits at the real caret; the others start
                # where the previous piece ended.
                textbox=textbox if index == 0 else dict(self.EMPTY_TEXTBOX),
                ocr_context=ocr_context,
            )
            wire, codec = audio.encode_for_upload(piece, self.cfg)
            try:
                result = wispr_api.dictate(auth, wire, self.cfg, **options)
            except wispr_api.WisprAuthError:
                raise
            except wispr_api.WisprAPIError as exc:
                if codec == "wav":
                    raise
                # An upload the service will not take is not worth a lost
                # dictation: send the same audio as plain WAV once.
                _log(f"{codec} upload refused ({exc}); retrying as wav")
                result = wispr_api.dictate(auth, piece, self.cfg, **options)
            texts.append(wispr_api.result_text(result))
            raws.append(str(result.get("asr_text") or ""))
            languages.append(str(result.get("detected_language") or ""))
            model = str(result.get("model") or model)
            entity_id = entity_id or str(result.get("transcript_entity_uuid") or "")
        if len(pieces) > 1:
            _log(f"dictation sent in {len(pieces)} pieces ({limit:.0f}s limit)")
        text = stitch_chunk_texts(texts)
        self._warm_error = ""
        return Transcript(
            text=text,
            language=next((lang for lang in languages if lang), ""),
            elapsed=time.monotonic() - started,
            backend="wispr/cloud",
            model=model,
            raw=stitch_chunk_texts(raws),
            entity_id=entity_id,
        )


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #


def make_engine(cfg: config.Config):
    backend = str(cfg.get("stt.backend", "wispr")).lower()
    if backend in ("wispr", "wisprflow", "flow", "cloud"):
        return WisprEngine(cfg)
    if backend in ("remote", "api"):
        return RemoteEngine(cfg)
    if backend in ("faster", "faster-whisper", "ctranslate2"):
        return FasterWhisperEngine(cfg)
    return WhisperCppEngine(cfg)


def engine_ready(cfg: config.Config) -> tuple[bool, str]:
    backend = str(cfg.get("stt.backend", "wispr")).lower()
    if backend in ("wispr", "wisprflow", "flow", "cloud"):
        from . import wispr_api

        try:
            auth = wispr_api.ensure_auth()
        except wispr_api.WisprAuthError as exc:
            return False, str(exc)
        return True, f"signed in as {auth.email or auth.name or 'account'}"
    if backend in ("remote", "api"):
        env = str(cfg.get("stt.remote_api_key_env", "WHISPR_API_KEY"))
        return bool(os.environ.get(env)), f"key {env} {'set' if os.environ.get(env) else 'missing'}"
    if backend in ("faster", "faster-whisper", "ctranslate2"):
        try:
            import faster_whisper  # noqa: F401

            return True, "faster-whisper importable"
        except Exception as exc:
            return False, str(exc)
    binary = server_binary() or cli_binary()
    if binary is None:
        return False, "whisper.cpp binary missing (run ./install.sh)"
    found = find_model(str(cfg.get("stt.model", "")))
    if found is None:
        return False, "model missing (run: whispr model --download)"
    return True, f"{binary.name} + {found.name}"
