"""Environment diagnostics: `whispr doctor`."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

from . import audio, config, inject, ipc, stt


OK = "ok"
WARN = "warn"
FAIL = "fail"


@dataclass
class Check:
    status: str
    title: str
    detail: str = ""
    hint: str = ""


def _in_group(group: str) -> bool:
    try:
        import grp
        import pwd

        user = pwd.getpwuid(os.getuid())
        gids = set(os.getgroups()) | {user.pw_gid}
        target = grp.getgrnam(group)
        return target.gr_gid in gids
    except Exception:
        return False


def collect(cfg: config.Config | None = None) -> list[Check]:
    cfg = cfg or config.Config.load()
    checks: list[Check] = []

    # Session -------------------------------------------------------------- #
    kind = inject.session_kind()
    desktop = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "?"
    checks.append(
        Check(OK if kind != "unknown" else FAIL, f"Session: {kind}",
              f"desktop={desktop}", "" if kind != "unknown" else "No WAYLAND_DISPLAY or DISPLAY found.")
    )

    # Input devices / hotkey ----------------------------------------------- #
    devices = 0
    readable = 0
    try:
        import glob

        import evdev

        for path in sorted(glob.glob("/dev/input/event*")):
            devices += 1
            try:
                dev = evdev.InputDevice(path)
                caps = dev.capabilities().get(evdev.ecodes.EV_KEY, [])
                if len(caps) >= 20:
                    readable += 1
                dev.close()
            except (PermissionError, OSError):
                continue
    except Exception as exc:
        checks.append(Check(WARN, "evdev", f"python-evdev unavailable: {exc}",
                            "pip install evdev inside the whispr environment"))
    if readable:
        checks.append(Check(OK, "Hotkey input", f"{readable} keyboard device(s) readable"))
    else:
        checks.append(
            Check(
                FAIL,
                "Hotkey input",
                f"{devices} event devices found, none readable",
                "sudo usermod -aG input $USER && log out/in (or reboot).",
            )
        )
    if _in_group("input"):
        checks.append(Check(OK, "Groups", "user is in the 'input' group"))
    else:
        checks.append(Check(WARN, "Groups", "user is not in the 'input' group",
                            "sudo usermod -aG input $USER"))

    # Microphone ----------------------------------------------------------- #
    if shutil.which("parec") and shutil.which("pactl"):
        sources = audio.list_sources()
        default = audio.default_source()
        checks.append(
            Check(OK if sources else WARN, "Microphone",
                  f"{len(sources)} capture source(s); default={default or 'none'}",
                  "" if sources else "Connect a microphone; check `pactl list short sources`.")
        )
        configured = str(cfg.get("audio.source") or "")
        if configured and configured not in {s["name"] for s in sources}:
            checks.append(Check(WARN, "Configured source", f"{configured} not found",
                                "Run `whispr devices` and pick a valid source."))
    else:
        checks.append(Check(FAIL, "Microphone", "parec/pactl not found",
                            "Install pipewire-pulse (Arch) or pulseaudio-utils."))

    # Injection ------------------------------------------------------------ #
    methods = inject.available_methods()
    try:
        chosen = inject.resolve_method(cfg)
        checks.append(Check(OK, "Text insertion", f"method={chosen}", ""))
    except Exception as exc:
        checks.append(Check(FAIL, "Text insertion", str(exc),
                            "Install wtype (wlroots Wayland), ydotool (GNOME/KDE "
                            "Wayland) or xdotool (X11)."))
    detail = ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in methods.items())
    checks.append(Check(OK if any(methods.values()) else FAIL, "Inject backends", detail))

    # ydotool's daemon is what makes the paste chord layout- and
    # compositor-proof; without it the chord falls back to wtype, which on
    # some compositors (COSMIC) loses the modifier and pastes a bare "v".
    if methods["ydotool"]:
        socket = inject.ydotool_socket_path()
        if inject.ydotool_daemon_running():
            checks.append(Check(OK, "ydotool daemon", f"listening on {socket}"))
        elif shutil.which("ydotoold"):
            checks.append(
                Check(
                    WARN,
                    "ydotool daemon",
                    f"not running ({socket} missing) — starts on the next dictation",
                    "If paste keeps failing: systemctl --user enable --now ydotoold.service",
                )
            )
        else:
            checks.append(
                Check(
                    WARN,
                    "ydotool daemon",
                    "ydotoold not installed, chords go through the compositor",
                    "Optional: install the ydotool package so the chord works on "
                    "compositors where wtype drops the modifier (e.g. COSMIC).",
                )
            )

    # Focused window ------------------------------------------------------- #
    # This is what decides between ctrl+v and ctrl+shift+v, and it is the one
    # piece of information some compositors (COSMIC) will not give out.
    try:
        focused = inject.active_window_class()
    except Exception:  # noqa: BLE001
        focused = ""
    extra = cfg.get("inject.terminal_classes", []) or []
    if focused:
        terminal = inject.is_terminal(focused, extra if isinstance(extra, (list, tuple)) else [])
        checks.append(
            Check(
                OK,
                "Focused window",
                f"{focused} → "
                + (
                    str(cfg.get("inject.terminal_paste_shortcut", "ctrl+shift+v"))
                    + " (terminal)"
                    if terminal
                    else str(cfg.get("inject.paste_shortcut", "ctrl+v"))
                ),
            )
        )
    else:
        checks.append(
            Check(
                WARN,
                "Focused window",
                "this desktop does not name the focused app",
                "Without it a terminal gets ctrl+v, which a shell reads as a literal "
                "'v'. Add it to inject.terminal_classes (e.g. [\"cosmic-term\"]), or "
                "install cosmic-ext-window-helper so whispr can ask COSMIC.",
            )
        )

    # Overlay -------------------------------------------------------------- #
    try:
        from .daemon import _gtk_python

        gtk_python = _gtk_python()
    except Exception:
        gtk_python = None
    if gtk_python:
        checks.append(Check(OK, "Overlay", f"GTK4 layer-shell via {gtk_python}"))
    else:
        checks.append(
            Check(
                WARN,
                "Overlay",
                "GTK4 + gtk4-layer-shell not available for a Python interpreter",
                "Arch: sudo pacman -S python-gobject gtk4-layer-shell pycairo",
            )
        )

    # Speech recognition --------------------------------------------------- #
    backend = str(cfg.get("stt.backend", "wispr"))
    ready, detail = stt.engine_ready(cfg)
    checks.append(Check(OK if ready else FAIL, f"Speech engine ({backend})", detail))

    info = stt.build_info()
    if backend in ("wispr", "wisprflow", "flow", "cloud"):
        from . import wispr_api

        auth = wispr_api.load_auth()
        if auth is None:
            checks.append(
                Check(
                    FAIL,
                    "Wispr Flow account",
                    "not signed in",
                    "Run: whispr login (opens wisprflow.ai in your browser)",
                )
            )
        else:
            checks.append(
                Check(
                    OK,
                    "Wispr Flow account",
                    f"{auth.email or auth.name or 'signed in'}"
                    + (" (token expired)" if auth.expired() else ""),
                    "" if not auth.expired() else "Run: whispr login",
                )
            )
        checks.append(Check(OK, "Wispr Flow endpoint", wispr_api.API_BASE + wispr_api.DICTATION_PATH))
    elif backend == "whispercpp":
        if info["server"]:
            label = info["built_with"].upper() or "unknown"
            checks.append(Check(OK, "whisper.cpp server", f"{info['server']} [{label}]"))
            if info["built_with"] == "cpu" and shutil.which("nvidia-smi"):
                checks.append(
                    Check(WARN, "GPU offload", "this whisper.cpp build has no CUDA/Vulkan backend",
                          "Rebuild: ./scripts/build-whisper.sh --cuda")
                )
        elif info["cli"]:
            checks.append(Check(WARN, "whisper.cpp server",
                                f"server missing, CLI fallback: {info['cli']}",
                                "Rebuild with WHISPER_BUILD_SERVER=ON"))
        else:
            checks.append(Check(FAIL, "whisper.cpp", "not built", "Run ./scripts/build-whisper.sh"))
        model = str(cfg.get("stt.model", ""))
        found = stt.find_model(model)
        checks.append(
            Check(OK if found else FAIL, "Whisper model",
                  f"{found.name if found else model + ' missing'}",
                  "" if found else "Download: whispr model --download")
        )
    elif backend in ("faster", "faster-whisper", "ctranslate2"):
        try:
            import faster_whisper
            import ctranslate2

            checks.append(Check(OK, "faster-whisper", f"CTranslate2 {ctranslate2.__version__}"))
            if str(cfg.get("stt.device")) == "cuda":
                checks.append(Check(WARN, "CUDA 12 runtime",
                                    "CTranslate2 needs libcublas.so.12, which your system may not have"))
        except Exception as exc:
            checks.append(Check(FAIL, "faster-whisper", str(exc)))
    else:
        env = str(cfg.get("stt.remote_api_key_env", "WHISPR_API_KEY"))
        checks.append(Check(OK if os.environ.get(env) else WARN, "Remote STT",
                            f"{cfg.get('stt.remote_url')} ({env} {'set' if os.environ.get(env) else 'missing'})"))

    checks.append(Check(OK, "Language", str(cfg.get("stt.language", "auto")) +
                        (" (auto-detect)" if str(cfg.get("stt.language")) == "auto" else "")))

    # Audio feedback -------------------------------------------------------- #
    players = [p for p in ("paplay", "pw-play") if shutil.which(p)]
    checks.append(Check(OK if players else WARN, "Sound cues", ", ".join(players) or "none found"))

    # Clipboard ------------------------------------------------------------ #
    clips = [p for p in ("wl-copy", "wl-paste", "xclip", "xsel") if shutil.which(p)]
    checks.append(Check(OK if clips else WARN, "Clipboard", ", ".join(clips) or "none found"))

    # Daemon --------------------------------------------------------------- #
    if ipc.is_running():
        status = ipc.send("status")
        checks.append(Check(OK, "Daemon", f"running, state={status.get('state')}, pid={status.get('pid')}"))
    else:
        checks.append(Check(WARN, "Daemon", "not running", "Start with: whispr daemon (or systemctl --user start whispr)"))

    # Paths ---------------------------------------------------------------- #
    checks.append(Check(OK, "Config", str(config.config_path())))
    checks.append(Check(OK, "History", str(config.db_path())))
    checks.append(Check(OK, "Python", sys.version.split()[0] + f" ({sys.executable})"))
    return checks


def render(checks: list[Check]) -> tuple[str, int]:
    symbols = {OK: "✓", WARN: "!", FAIL: "✗"}
    colors = {OK: "\033[32m", WARN: "\033[33m", FAIL: "\033[31m"}
    reset = "\033[0m"
    use_color = sys.stdout.isatty()
    lines = []
    problems = 0
    for check in checks:
        color = colors[check.status] if use_color else ""
        symbol = symbols[check.status]
        line = f"{color}{symbol}{reset} {check.title}"
        if check.detail:
            line += f": {check.detail}"
        lines.append(line)
        if check.hint and check.status in (WARN, FAIL):
            lines.append(f"    → {check.hint}")
        if check.status == FAIL:
            problems += 1
    return "\n".join(lines), problems
