"""Wispr Flow for Linux daemon: hotkey -> microphone -> Whisper -> focused window."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import audio, ax, config, history, inject, ipc, stt, textfmt

VERSION = "0.1.3"


def log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    try:
        config.cache_dir().mkdir(parents=True, exist_ok=True)
        with open(config.log_path(), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    if os.environ.get("WHISPR_VERBOSE"):
        print(line, file=sys.stderr, flush=True)


def text_for_insert(transcript, cfg, previous: str = "", app: str = "") -> str:
    """The exact text that will be typed for one dictation.

    A dictation answered by the service comes back already formatted, and
    re-cleaning it locally is what made earlier builds read worse than Windows.
    Snippets and the dictionary are different: they only exist on this machine,
    so they are applied on top of the service's text too.
    """
    backend = str(getattr(transcript, "backend", "") or "")
    served = backend.startswith("wispr")
    text = str(getattr(transcript, "text", "") or "").strip()
    if served:
        text = textfmt.apply_user_rules(text, cfg)
    else:
        text = textfmt.clean(text, cfg, previous=previous, app=app)
        if bool(cfg.get("format.llm_enabled", False)) and text:
            polished = textfmt.polish(text, cfg, app=app)
            if polished:
                text = textfmt.clean(polished, cfg, previous=previous, app=app)
    # Never paste last dictation's words again: their formatter echoes
    # whatever previous transcript it was given.
    text = textfmt.drop_echo(text, previous)
    return textfmt.finish(text, cfg, app=app, styled_by_service=served)


# --------------------------------------------------------------------------- #
# Overlay process
# --------------------------------------------------------------------------- #


def _gtk_python() -> str | None:
    candidates = [
        os.environ.get("WHISPR_GTK_PYTHON", ""),
        "/usr/bin/python3",
        shutil.which("python3") or "",
    ]
    for candidate in candidates:
        if not candidate or not Path(candidate).exists():
            continue
        try:
            check = subprocess.run(
                [
                    candidate,
                    "-c",
                    "import gi; gi.require_version('Gtk','4.0');"
                    "gi.require_version('Gtk4LayerShell','1.0')",
                ],
                capture_output=True,
                timeout=8,
            )
            if check.returncode == 0:
                return candidate
        except Exception:
            continue
    return None


class Overlay:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.available = False
        self._last_level = 0.0
        self._last_sent = 0.0
        self._lock = threading.Lock()
        if bool(cfg.get("ui.overlay", True)):
            self.spawn()

    def spawn(self) -> None:
        python = _gtk_python()
        if not python:
            log("overlay disabled: no GTK4 + gtk4-layer-shell Python found")
            return
        script = Path(__file__).with_name("overlay.py")
        env = os.environ.copy()
        # Layer-shell only exists on Wayland. Environments that inherit
        # GDK_BACKEND=x11 (tool shells, XWayland launches) must not drag the
        # overlay onto X11.
        if env.get("WAYLAND_DISPLAY") and not env.get("WHISPR_GDK_BACKEND"):
            env["GDK_BACKEND"] = "wayland"
        try:
            self.proc = subprocess.Popen(
                [python, str(script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            self.available = True
            # The resting pill is the "Flow is on" light: it stays on screen
            # for as long as the daemon runs, like Flow on Windows and macOS.
            self.send("idle")
            log(f"overlay started with {python}")
        except Exception as exc:
            log(f"overlay failed to start: {exc}")
            self.proc = None
            self.available = False

    def send(self, state: str, **payload: Any) -> None:
        if not self.available or self.proc is None or self.proc.poll() is not None:
            return
        message = {"state": state, **payload}
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write((json.dumps(message) + "\n").encode())
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            self.available = False

    def level(self, value: float) -> None:
        now = time.monotonic()
        if now - self._last_sent < 0.045:
            return
        self._last_sent = now
        self.send("recording", level=round(value, 3))

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None
        self.available = False

    def sync(self) -> None:
        """Match the running pill to ui.overlay after a config reload."""
        want = bool(self.cfg.get("ui.overlay", True))
        if want and not self.available:
            self.spawn()
        elif not want and self.available:
            self.close()
            log("overlay stopped: Flow Bar turned off")


def notify(message: str, urgency: str = "normal") -> None:
    """Best-effort desktop notification for errors."""
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        try:
            subprocess.Popen(
                ["hyprctl", "notify", "-1", "2500", "rgb(f2557a)", f"whispr: {message}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "whispr", "-u", urgency, "Wispr Flow", message],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# Daemon
# --------------------------------------------------------------------------- #


class Daemon:
    def __init__(self, cfg: config.Config | None = None):
        config.ensure_dirs()
        self.cfg = cfg or config.Config.load()
        self.state = "idle"
        self.error = ""
        self.recorder = audio.Recorder(self.cfg)
        self.engine = stt.make_engine(self.cfg)
        # Reads the focused text field through AT-SPI, like their desktop client.
        self.ax = ax.Context()
        self.history = history.History() if bool(self.cfg.get("history.enabled", True)) else None
        self.overlay = Overlay(self.cfg)
        self.listener: Any = None
        self.started_at = time.time()
        self.last_text = ""
        self.last_raw = ""
        self.last_language = ""
        self._level = 0.0
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._server: socket.socket | None = None
        self._lockfile = None
        self._processing_thread: threading.Thread | None = None
        self._capturing_shortcut = False

    # -- lifecycle --------------------------------------------------------- #

    def run(self) -> int:
        if not self._acquire_lock():
            print("whispr daemon is already running (socket in use)", file=sys.stderr)
            return 1
        self._bind_socket()
        threading.Thread(target=self._serve, name="ipc", daemon=True).start()

        log(f"daemon {VERSION} started ({inject.session_kind()}, inject={self._inject_method()})")
        # The paste chord is only reliable through uinput on compositors that
        # drop a virtual-keyboard modifier (COSMIC): make sure the ydotool
        # daemon this machine already has is up, before the first dictation.
        threading.Thread(target=self._ensure_ydotoold, name="ydotoold", daemon=True).start()
        self.engine.warm_async()
        threading.Thread(target=self.sync_pending, name="history-resync", daemon=True).start()

        self._start_hotkey()
        signal.signal(signal.SIGTERM, lambda *_: self.shutdown())
        signal.signal(signal.SIGINT, lambda *_: self.shutdown())

        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            self.cleanup()
        return 0

    def cleanup(self) -> None:
        log("daemon shutting down")
        try:
            if self.listener is not None:
                self.listener.close()
        except Exception:
            pass
        try:
            self.recorder.cancel()
        except Exception:
            pass
        try:
            self.engine.close()
        except Exception:
            pass
        self.overlay.close()
        try:
            if self._server is not None:
                self._server.close()
        except Exception:
            pass
        try:
            config.socket_path().unlink(missing_ok=True)
        except Exception:
            pass
        try:
            if self._lockfile is not None:
                fcntl.flock(self._lockfile, fcntl.LOCK_UN)
                self._lockfile.close()
        except Exception:
            pass

    def shutdown(self) -> None:
        self._stop_event.set()

    def _acquire_lock(self) -> bool:
        path = config.lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lockfile = open(path, "w")
        try:
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        self._lockfile.write(str(os.getpid()))
        self._lockfile.flush()
        return True

    def _bind_socket(self) -> None:
        path = config.socket_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        os.chmod(path, 0o600)
        server.listen(8)
        self._server = server

    # -- hotkey ------------------------------------------------------------ #

    def _start_hotkey(self) -> None:
        from .hotkey import HotkeyListener

        def on_press() -> None:
            if self._capturing_shortcut:
                return
            mode = str(self.cfg.get("hotkey.mode", "hold"))
            if mode == "toggle":
                self.toggle()
            else:
                self.start_recording()

        def on_release() -> None:
            if self._capturing_shortcut:
                return
            if str(self.cfg.get("hotkey.mode", "hold")) == "hold":
                self.stop_recording()

        def on_state(ok: bool, detail: str) -> None:
            if not ok:
                log(f"hotkey unavailable: {detail}")
                self.error = detail
                notify("Hotkey unavailable — see `whispr doctor`")

        self.listener = HotkeyListener(
            self.cfg,
            on_press=lambda: self._safe(on_press),
            on_release=lambda: self._safe(on_release),
            on_cancel=lambda: self._safe(self.cancel),
            on_state=on_state,
        )
        self.listener.start()

    @staticmethod
    def _safe(fn) -> None:
        try:
            fn()
        except Exception:
            log("callback error: " + traceback.format_exc())

    # -- recording --------------------------------------------------------- #

    def _set_state(self, state: str, error: str = "") -> None:
        self.state = state
        self.error = error
        if state != "recording":
            self._level = 0.0
        if self.listener is not None:
            self.listener.armed = state == "recording"

    def _level_cb(self, value: float) -> None:
        self._level = max(0.0, min(1.0, float(value)))
        self.overlay.level(self._level)

    def start_recording(self) -> dict[str, Any]:
        with self._lock:
            if self.state == "recording":
                return {"ok": True, "state": self.state}
            if self.state == "processing":
                return {"ok": False, "state": self.state, "message": "still transcribing"}
            try:
                self.recorder.start(on_level=self._level_cb)
            except Exception as exc:
                log(f"could not start recording: {exc}")
                self._set_state("idle", str(exc))
                notify(f"microphone error: {exc}")
                self.overlay.send("error", label="Microphone unavailable")
                return {"ok": False, "state": "idle", "message": str(exc)}
            self._set_state("recording")
            if bool(self.cfg.get("ui.sounds", True)):
                audio.play_cue("start", float(self.cfg.get("ui.volume", 0.35)))
            self.overlay.send("recording", level=0.0)
            log("recording started")
            return {"ok": True, "state": "recording"}

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                return {"ok": False, "state": self.state, "message": "not recording"}
            try:
                recording = self.recorder.stop()
            except Exception as exc:
                self._set_state("idle", str(exc))
                return {"ok": False, "state": "idle", "message": str(exc)}

            if bool(self.cfg.get("ui.sounds", True)):
                audio.play_cue("stop", float(self.cfg.get("ui.volume", 0.35)))

            min_seconds = float(self.cfg.get("audio.min_seconds", 0.35))
            silence = float(self.cfg.get("audio.silence_rms", 0.0035))
            if recording.duration < min_seconds:
                self._set_state("idle")
                self.overlay.send("error", label="Too short")
                log(f"discarded short recording ({recording.duration:.2f}s)")
                return {"ok": False, "state": "idle", "message": "recording too short"}
            if recording.peak_rms < silence or recording.voiced_seconds < 0.12:
                self._set_state("idle")
                self.overlay.send("error", label="No speech detected")
                log(f"discarded silent recording (peak rms {recording.peak_rms:.5f})")
                return {"ok": False, "state": "idle", "message": "no speech detected"}

            self._set_state("processing")
            # No label here: the pill keeps its waveform, like Flow's own bar.
            self.overlay.send("processing")
            log(f"recording stopped ({recording.duration:.2f}s) -> transcribing")
            self._processing_thread = threading.Thread(
                target=self._process,
                args=(recording,),
                name="transcribe",
                daemon=True,
            )
            self._processing_thread.start()
            return {"ok": True, "state": "processing"}

    def toggle(self) -> dict[str, Any]:
        if self.state == "recording":
            return self.stop_recording()
        return self.start_recording()

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if self.state == "recording":
                self.recorder.cancel()
                self._set_state("idle")
                self.overlay.send("idle")
                log("recording cancelled")
                return {"ok": True, "state": "idle"}
            if self.state == "processing":
                return {"ok": False, "state": self.state, "message": "already transcribing"}
            return {"ok": True, "state": self.state}

    # -- processing -------------------------------------------------------- #

    def _process(self, recording: audio.Recording) -> None:
        started = time.monotonic()
        app = ""
        try:
            app = inject.active_window_class()
        except Exception:
            pass
        clipboard = ""
        try:
            clipboard = inject.clipboard_read()
        except Exception:
            pass
        try:
            # Accessibility is a nice-to-have for the formatter; when the
            # focused app does not answer, waiting the full timeout on every
            # dictation is pure latency.
            ax_budget = float(self.cfg.get("context.ax_timeout", 0.9))
            ax_context = self.ax.context(app, timeout=ax_budget)
        except Exception:  # noqa: BLE001
            ax_context = None
        if ax_context and ax_context.get("secure"):
            self._set_state("idle")
            self.overlay.send("error", label="Not in a password field")
            audio.play_cue("error", float(self.cfg.get("ui.volume", 0.35)))
            notify("Flow does not dictate into password fields.")
            log("dictation refused: focused field is secure")
            return
        try:
            transcript = self.engine.transcribe(
                recording.wav,
                previous_text=self.last_text,
                app_name=app,
                clipboard_text=clipboard,
                previous_asr=self.last_raw,
                previous_language=self.last_language,
                textbox=ax.to_textbox(ax_context),
            )
        except Exception as exc:
            log(f"transcription error: {exc}")
            self._set_state("idle", str(exc))
            self.overlay.send("error", label="Transcription failed")
            audio.play_cue("error", float(self.cfg.get("ui.volume", 0.35)))
            notify(str(exc))
            return

        raw = (transcript.raw or transcript.text).strip()
        text = text_for_insert(transcript, self.cfg, previous=self.last_text, app=app)

        if not text.strip():
            self._set_state("idle")
            self.overlay.send("error", label="No speech detected")
            log(f"empty transcript (raw={raw!r})")
            return

        injected_with = ""
        insertion_error = ""
        inject_started = time.monotonic()
        # On GNOME the compositor cannot name the focused window; AT-SPI can, and
        # without it a terminal is not recognised as one (see inject.is_terminal).
        # A terminal reports no text field, only its role -- and that role is
        # the only thing that gets it ctrl+shift+v instead of a bare "v".
        target = app or str((ax_context or {}).get("app") or "")
        if str((ax_context or {}).get("role") or "") == "terminal":
            target = "terminal"
        try:
            injected_with = inject.inject(text, self.cfg, window_class=target)
        except Exception as exc:
            insertion_error = str(exc)
            log(f"injection failed: {exc}")
        insert_seconds = time.monotonic() - inject_started

        elapsed = time.monotonic() - started

        # The pill must leave as soon as the words are in the field: the
        # account upload below is a network call and used to keep it there.
        with self._lock:
            self._set_state("idle")
        if insertion_error:
            self.overlay.send("error", label="Insert failed")
            audio.play_cue("error", float(self.cfg.get("ui.volume", 0.35)))
            notify("Could not insert text — see `whispr doctor`")
        else:
            self.overlay.send("done", label="Inserted")
            if bool(self.cfg.get("ui.sounds", True)):
                audio.play_cue("done", float(self.cfg.get("ui.volume", 0.35)) * 0.7)

        self.last_text = text.strip()
        self.last_raw = raw
        self.last_language = transcript.language
        entry_id = 0
        if self.history is not None:
            try:
                entry_id = self.history.add(
                    text=text.strip(),
                    raw_text=raw,
                    app=app,
                    duration=recording.duration,
                    elapsed=elapsed,
                    backend=transcript.backend,
                    model=transcript.model,
                    remote_id=transcript.entity_id,
                )
                self.history.prune(int(self.cfg.get("history.max_entries", 5000)))
            except Exception:
                log("history write failed")

        if transcript.backend.startswith("wispr"):
            self._share(entry_id, text.strip(), raw, app, recording.duration, elapsed, transcript)
            threading.Thread(target=self.sync_pending, name="history-resync", daemon=True).start()

        log(
            f"transcribed in {elapsed:.2f}s ({transcript.backend}/{transcript.model}, "
            f"cloud {transcript.elapsed:.2f}s) via {injected_with or 'none'} "
            f"in {insert_seconds * 1000:.0f}ms: {text.strip()[:80]!r}"
        )

    def _share(
        self,
        entry_id: int,
        text: str,
        raw: str,
        app: str,
        duration: float,
        elapsed: float,
        transcript: Any,
    ) -> None:
        """Sync this dictation into the account, like their HistoryManager."""

        def run() -> None:
            try:
                from . import flow

                prefs = flow.preferences()
                settings = flow.style_settings(prefs, app)
                # With sharing off the words stay local; usage metadata still
                # goes up, exactly like their client.
                share_text = bool(prefs.get("cloud_sync", True)) and flow.share_text_enabled(prefs)
                flow.upload_history(
                    text,
                    raw,
                    app=app,
                    duration=duration,
                    elapsed=elapsed,
                    detected_language=transcript.language,
                    language=str(self.cfg.get("stt.language") or "").replace("auto", ""),
                    transcript_id=transcript.entity_id,
                    style_settings=settings,
                    share_text=share_text,
                )
                if self.history is not None and entry_id:
                    self.history.mark_shared(entry_id, transcript.entity_id)
                log("history synced to the account")
            except Exception as exc:  # noqa: BLE001
                log(f"history sync failed: {exc}")

        threading.Thread(target=run, name="history-sync", daemon=True).start()

    def sync_pending(self) -> int:
        """Upload dictations the account never received, like their retry loop.

        A failed upload used to be dropped; their client keeps the row dirty and
        sends it again. Rows live in the local history table with shared = 0.
        """
        if self.history is None:
            return 0
        try:
            pending = self.history.unsynced(20)
        except Exception:
            return 0
        if not pending:
            return 0
        from . import flow

        sent = 0
        try:
            prefs = flow.preferences()
        except Exception as exc:  # noqa: BLE001
            log(f"history sync failed (preferences): {exc}")
            return 0
        settings_for = prefs
        share_text = bool(prefs.get("cloud_sync", True)) and flow.share_text_enabled(prefs)
        for entry in pending:
            try:
                flow.upload_history(
                    entry.text,
                    entry.raw_text or entry.text,
                    app=entry.app,
                    duration=entry.duration,
                    elapsed=entry.elapsed,
                    language=str(self.cfg.get("stt.language") or "").replace("auto", ""),
                    transcript_id=entry.remote_id,
                    style_settings=flow.style_settings(settings_for, entry.app),
                    share_text=share_text,
                )
                self.history.mark_shared(entry.id, entry.remote_id)
                sent += 1
            except Exception as exc:  # noqa: BLE001
                log(f"history sync failed for {entry.id}: {exc}")
                break
        if sent:
            log(f"history synced to the account ({sent} pending)")
        return sent

    # -- IPC --------------------------------------------------------------- #

    def _serve(self) -> None:
        assert self._server is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server.accept()
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            try:
                data = b""
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    data += chunk
                payload = json.loads(data.decode("utf-8", "replace"))
                reply = self.handle_command(payload)
            except Exception as exc:
                reply = {"ok": False, "message": f"bad request: {exc}"}
            try:
                conn.sendall((json.dumps(reply) + "\n").encode())
            except OSError:
                pass

    def handle_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        cmd = str(payload.get("cmd", "")).lower()
        if cmd == "ping":
            return {"ok": True, "state": self.state, "version": VERSION}
        if cmd == "status":
            return self.status()
        if cmd == "start":
            return self.start_recording()
        if cmd == "stop":
            return self.stop_recording()
        if cmd == "toggle":
            return self.toggle()
        if cmd == "cancel":
            return self.cancel()
        if cmd == "inject":
            text = str(payload.get("text", ""))
            method = inject.inject(text, self.cfg)
            return {"ok": True, "method": method}
        if cmd == "hide":
            self.overlay.send("hide")
            return {"ok": True}
        if cmd == "capture_shortcut":
            from .hotkey import capture_chord

            self._capturing_shortcut = True
            try:
                keys = capture_chord(
                    timeout=float(payload.get("timeout") or 12.0),
                    device=str(self.cfg.get("hotkey.device") or ""),
                )
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": str(exc)}
            finally:
                self._capturing_shortcut = False
            if keys:
                return {"ok": True, "keys": keys}
            return {"ok": False, "message": "cancelled"}
        if cmd == "reload":
            self.cfg = config.Config.load()
            if self.listener is not None:
                self.listener.cfg = self.cfg
                self.listener.reload()
            try:
                self.engine.close()
            except Exception:
                pass
            self.engine = stt.make_engine(self.cfg)
            self.engine.warm_async()
            self.overlay.sync()
            log("configuration reloaded")
            return {"ok": True, "state": self.state}
        if cmd == "shutdown":
            self.shutdown()
            return {"ok": True}
        return {"ok": False, "message": f"unknown command: {cmd}"}

    def _engine_info(self) -> dict[str, Any]:
        try:
            info = self.engine.info()
            info["model_downloaded"] = bool(getattr(self.engine, "model_file", None))
            return info
        except Exception as exc:
            return {"error": str(exc)}

    def _inject_method(self) -> str:
        try:
            return inject.resolve_method(self.cfg)
        except Exception as exc:
            return f"none ({exc})"

    def _ensure_ydotoold(self) -> None:
        """Start the installed `ydotoold` if it is dormant; never install it."""
        try:
            socket = inject.ydotool_socket_path()
            if inject.ydotool_daemon_running():
                log(f"ydotool: daemon listening on {socket}")
            elif inject.ensure_ydotool():
                log(f"ydotool: started the installed ydotoold on {socket}")
            elif inject._ydotool_available():
                log("ydotool: daemon unavailable, paste chords go through the compositor")
        except Exception as exc:  # noqa: BLE001
            log(f"ydotool: {exc}")

    def status(self) -> dict[str, Any]:
        engine_info = self._engine_info()
        backend = str(self.cfg.get("stt.backend"))
        info: dict[str, Any] = {
            "ok": True,
            "state": self.state,
            "error": self.error,
            "version": VERSION,
            "uptime": round(time.time() - self.started_at, 1),
            "session": inject.session_kind(),
            "inject": self._inject_method(),
            "backend": backend,
            "model": str(engine_info.get("model") or self.cfg.get("stt.model")),
            "language": str(self.cfg.get("stt.language")),
            "level": round(self._level, 3),
            "engine": engine_info,
            "hotkey": "+".join(self.cfg.get("hotkey.keys") or []),
            "mode": str(self.cfg.get("hotkey.mode")),
            "overlay": bool(self.overlay.available),
            "last_text": self.last_text,
            "pid": os.getpid(),
        }
        if self.history is not None:
            try:
                info["history"] = self.history.stats()
            except Exception:
                pass
        return info


def main() -> int:
    config.ensure_dirs()
    cfg = config.Config.load()
    if not config.config_path().exists():
        cfg.save()
    daemon = Daemon(cfg)
    try:
        return daemon.run()
    except Exception:
        log("fatal: " + traceback.format_exc())
        daemon.cleanup()
        raise
