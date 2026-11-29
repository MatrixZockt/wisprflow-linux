"""Configuration loading, defaults and paths for Wispr Flow."""

from __future__ import annotations

import copy
import os
import re
import tomllib
from pathlib import Path
from typing import Any

APP_NAME = "whispr"


# --------------------------------------------------------------------------- #
# Defaults
# --------------------------------------------------------------------------- #

DEFAULTS: dict[str, Any] = {
    "hotkey": {
        # Push-to-talk chord. Names are Linux key names (see `whispr keys`).
        "keys": ["KEY_RIGHTCTRL"],
        # "hold" = talk while keys are held, "toggle" = tap to start/stop.
        "mode": "hold",
        # Optional explicit input device, e.g. "/dev/input/event4".
        "device": "",
        # Cancel an in-progress recording with Escape.
        "cancel_key": "KEY_ESC",
    },
    "audio": {
        # PipeWire/Pulse source name. Empty = system default microphone.
        "source": "",
        "sample_rate": 16000,
        "max_seconds": 180,
        "silence_rms": 0.0035,
        # Shorter recordings are treated as accidental taps.
        "min_seconds": 0.35,
    },
    "stt": {
        # wispr (default: Wispr Flow's real backend, your account)
        # whispercpp (local offline Whisper) | faster | remote
        "backend": "wispr",
        # Timeout for a Wispr Flow dictation request (seconds).
        "wispr_timeout": 45,
        # The service only transcribes about 30 s of one request and drops the
        # rest, so longer takes are sent in pieces of this length (seconds).
        # 0 disables splitting.
        "chunk_seconds": 20.0,
        # Upload codec: opus (about 1/20th of the bytes, needs ffmpeg) or wav.
        "upload_format": "opus",
        "upload_bitrate": 24,
        "model": "large-v3-turbo-q5_0",
        # auto | cuda | cpu (cpu = --no-gpu for whisper.cpp)
        "device": "auto",
        # auto | int8 | float16 ... (only used by the faster backend)
        "compute_type": "auto",
        # "auto" detects the language; or en, de, fr, es, ... (100+ languages)
        "language": "auto",
        # 0 = pick automatically
        "threads": 0,
        "flash_attn": True,
        "timeout": 90,
        # Words/phrases the recognizer should expect (biases transcription).
        "initial_prompt": "",
        "beam_size": 1,
        "vad_filter": True,
        "remote_url": "https://api.openai.com/v1",
        "remote_model": "whisper-1",
        "remote_api_key_env": "WHISPR_API_KEY",
        "remote_timeout": 60,
    },
    "format": {
        "remove_fillers": True,
        "smart_punctuation": True,
        "fix_contractions": True,
        "collapse_repeats": True,
        "voice_commands": True,
        # default | formal | casual | very_casual
        "style": "default",
        # Per-app overrides: [["kitty", "very_casual"], ["code", "formal"]]
        "per_app": [],
        # Preferred casings, e.g. ["Hyprland", "whispr", "NVIDIA"].
        "dictionary": [],
        # Literal phrase fixes, e.g. [["pipe wire", "PipeWire"]].
        "replacements": [],
        # Optional LLM polish pass (off by default; needs an OpenAI-compatible key).
        "llm_enabled": False,
        "llm_url": "https://api.openai.com/v1",
        "llm_model": "gpt-4o-mini",
        "llm_api_key_env": "WHISPR_API_KEY",
        "llm_timeout": 25,
        "llm_extra_prompt": "",
        "trailing_space": True,
    },
    "inject": {
        # auto | paste | type | ydotool | xdotool
        "method": "auto",
        # Clipboard shortcut for terminals when using paste.
        "terminal_paste_shortcut": "ctrl+shift+v",
        # Extra window classes to treat as terminals. Needed only on desktops
        # that cannot name the focused window (COSMIC): e.g. ["cosmic-term"].
        "terminal_classes": [],
        "paste_shortcut": "ctrl+v",
        "restore_clipboard": True,
        # Wait between key events when typing (ms). wtype ignores this.
        "type_delay_ms": 2,
    },
    "ui": {
        "overlay": True,
        # Flow's Windows client registers itself as a login item on first
        # launch and keeps the same thing behind "Launch app at login".
        "launch_at_login": True,
        "sounds": True,
        "volume": 0.35,
        "notifications": True,
        "overlay_margin": 96,
    },
    "history": {
        "enabled": True,
        "keep_audio": False,
        "max_entries": 5000,
    },
    "context": {
        # Send the words visible in the focused window, like their client does.
        # Needs grim + tesseract; nothing is captured when they are missing.
        "ocr": True,
        # How long the accessibility helper may take before dictation goes on
        # without it. Apps that never answer AT-SPI cost this much per word.
        "ax_timeout": 0.9,
        # Send the previous dictation as continuation context. Their formatter
        # then returns that text plus the new one, so this is off by default.
        "continue_previous": False,
    },
    "notetaker": {
        # Record the call's other side from the sink monitor, mixed with the mic.
        "system_audio": True,
        # Notice a call app capturing the microphone and offer to record.
        "auto_detect": True,
    },
    # Spoken shortcuts: say the key and Whisper expands the value.
    "snippets": {},
    # Words and snippets added on this machine that the account has not
    # accepted yet. Kept apart from `format.dictionary` / `snippets` — those are
    # what dictation reads — so a successful sync can clear the local copy
    # without having to guess which entries were ever accepted server-side.
    "local": {"dictionary": [], "snippets": {}, "adopted": False},
}


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def cache_home() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base)


def config_dir() -> Path:
    return config_home() / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.toml"


def data_dir() -> Path:
    return data_home() / APP_NAME


def cache_dir() -> Path:
    return cache_home() / APP_NAME


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base) / APP_NAME
    return Path(f"/tmp/{APP_NAME}-{os.getuid()}")


def socket_path() -> Path:
    return runtime_dir() / "daemon.sock"


def lock_path() -> Path:
    return runtime_dir() / "daemon.lock"


def log_path() -> Path:
    return cache_dir() / "daemon.log"


def db_path() -> Path:
    return data_dir() / "history.db"


def audio_dir() -> Path:
    return data_dir() / "audio"


def ensure_dirs() -> None:
    for path in (config_dir(), data_dir(), cache_dir(), runtime_dir()):
        path.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# Load / save
# --------------------------------------------------------------------------- #


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """Dict-backed config with dotted access: cfg.get("stt.model")."""

    def __init__(self, data: dict[str, Any] | None = None):
        self.data = _merge(DEFAULTS, data or {})

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or config_path()
        if not path.exists():
            return cls()
        try:
            with open(path, "rb") as fh:
                raw = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"Could not read {path}: {exc}") from exc
        return cls(raw)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def section(self, name: str) -> dict[str, Any]:
        value = self.data.get(name, {})
        return value if isinstance(value, dict) else {}

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value

    def save(self, path: Path | None = None) -> Path:
        path = path or config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        header = (
            "# Wispr Flow configuration\n"
            "# Regenerate defaults with: whispr config --reset\n"
            "# Full reference: config.example.toml\n\n"
        )
        path.write_text(header + dump_toml(self.data), encoding="utf-8")
        return path


class ConfigError(RuntimeError):
    pass


def _fmt_key(key: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", key):
        return key
    escaped = key.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _fmt_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    if isinstance(value, list):
        # Lists of pairs are written as inline arrays of arrays.
        return "[" + ", ".join(_fmt_value(item) for item in value) + "]"
    if isinstance(value, dict):
        inner = ", ".join(f"{_fmt_key(str(k))} = {_fmt_value(v)}" for k, v in value.items())
        return "{ " + inner + " }"
    return _fmt_value(str(value))


def dump_toml(data: dict[str, Any]) -> str:
    """Small TOML writer for the plain types this client uses."""
    lines: list[str] = []
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    for key, value in scalars.items():
        lines.append(f"{_fmt_key(key)} = {_fmt_value(value)}")
    if scalars:
        lines.append("")
    for section, values in data.items():
        if not isinstance(values, dict):
            continue
        lines.append(f"[{_fmt_key(section)}]")
        for key, value in values.items():
            lines.append(f"{_fmt_key(str(key))} = {_fmt_value(value)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_scalar(text: str) -> Any:
    """Turn a CLI --set value into a TOML-ish Python value."""
    low = text.strip().lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if text.strip() == "":
        return ""
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    if text.startswith("[") and text.endswith("]"):
        body = text[1:-1].strip()
        if not body:
            return []
        return [item.strip().strip("'\"") for item in body.split(",")]
    return text
