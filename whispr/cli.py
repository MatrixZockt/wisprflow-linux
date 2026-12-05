"""Command line interface for Wispr Flow."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import audio, config, doctor, history as history_mod, inject, ipc, stt, textfmt

VERSION = "0.1.3"
BANNER = f"whispr {VERSION}"
ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _load_config() -> config.Config:
    config.ensure_dirs()
    return config.Config.load()


def _daemon_call(command: str, **kwargs):
    try:
        return ipc.send(command, **kwargs)
    except ipc.IPCError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("Start it with: whispr daemon", file=sys.stderr)
        return None



def _human_seconds(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    return f"{minutes}m{int(seconds % 60):02d}s"


def _play_cue(name: str, cfg: config.Config) -> None:
    if bool(cfg.get("ui.sounds", True)):
        audio.play_cue(name, float(cfg.get("ui.volume", 0.35)))


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_daemon(args: argparse.Namespace) -> int:
    from . import daemon as daemon_mod

    config.ensure_dirs()
    cfg = config.Config.load()
    if not config.config_path().exists():
        path = cfg.save()
        print(f"created default config at {path}")
    if args.verbose:
        os.environ["WHISPR_VERBOSE"] = "1"
    return daemon_mod.main()


def cmd_start(args: argparse.Namespace) -> int:
    reply = _daemon_call("start")
    return 0 if reply and reply.get("ok") else 1


def cmd_stop(args: argparse.Namespace) -> int:
    reply = _daemon_call("stop")
    return 0 if reply and reply.get("ok") else 1


def cmd_toggle(args: argparse.Namespace) -> int:
    reply = _daemon_call("toggle")
    if reply is None:
        return 1
    if not reply.get("ok") and reply.get("message"):
        print(reply["message"], file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_cancel(args: argparse.Namespace) -> int:
    reply = _daemon_call("cancel")
    return 0 if reply and reply.get("ok") else 1


def cmd_status(args: argparse.Namespace) -> int:
    reply = _daemon_call("status")
    if reply is None:
        return 1
    if args.json:
        print(json.dumps(reply, indent=2))
        return 0
    stats = reply.get("history") or {}
    engine = reply.get("engine") or {}
    device = engine.get("device") or "?"
    print(f"{BANNER}  state: {reply.get('state')}  uptime: {_human_seconds(reply.get('uptime', 0))}")
    print(f"  hotkey      {reply.get('hotkey')} ({reply.get('mode')})")
    print(f"  speech      {reply.get('backend')}/{reply.get('model')} ({reply.get('language')})")
    print(f"  engine      {engine.get('engine', '?')} on {device}" +
          (f"  {engine['error']}" if engine.get("error") else ""))
    print(f"  session     {reply.get('session')}  insertion={reply.get('inject')}")
    print(f"  overlay     {'on' if reply.get('overlay') else 'off'}")
    if reply.get("error"):
        print(f"  warning     {reply['error']}")
    if stats:
        print(
            f"  history     {int(stats.get('count', 0))} dictations, "
            f"{int(stats.get('words', 0))} words, "
            f"{_human_seconds(stats.get('avg_latency', 0))} avg latency"
        )
    if reply.get("last_text"):
        print(f"  last        {reply['last_text'][:90]}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = _load_config()
    checks = doctor.collect(cfg)
    text, problems = doctor.render(checks)
    print(text)
    print()
    if problems:
        print(f"{problems} blocking issue(s) found.")
        return 1
    print("All good. Hold your hotkey and talk.")
    return 0


def cmd_login(args: argparse.Namespace) -> int:
    """Sign in to Wispr Flow with the app's device-code handshake."""
    from . import wispr_api

    existing = wispr_api.load_auth()
    if existing and not args.force:
        # A stored refresh token mints a new session without the browser, so
        # an old login is renewed here instead of sent through the link again.
        try:
            fresh = wispr_api.ensure_auth()
        except wispr_api.WisprAuthError:
            fresh = None
        if fresh is not None:
            print(f"already signed in as {fresh.email or fresh.name or 'your account'}")
            if fresh.expires_at:
                left = fresh.expires_at - time.time()
                print(f"session valid for {_human_seconds(left)}")
            print(f"session: {wispr_api.auth_path()}")
            print("use --force to sign in again")
            return 0

    print("Signing in to Wispr Flow (this is their real backend, your account).")
    print("No Flow account yet? Create one at https://wisprflow.ai — this client")
    print("cannot register accounts.")

    def on_event(level: str, message: str) -> None:
        if level == "url":
            print("\nOpen this link to approve the sign-in:\n")
            print(f"  {message}\n")
            print("Waiting for approval…")
        elif level == "browser":
            if message == "manual":
                print("Could not launch a browser automatically — open the link above.")
        elif level == "complete":
            print(f"Signed in as {message}")

    try:
        auth = wispr_api.login(on_event=on_event)
    except KeyboardInterrupt:
        print("\ncancelled")
        return 130
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Session saved to {wispr_api.auth_path()} (owner-only permissions).")
    if ipc.is_running():
        try:
            ipc.send("reload")
        except ipc.IPCError:
            pass
    print("Hold your hotkey and talk — Wispr Flow will transcribe it.")
    return 0


def cmd_logout(args: argparse.Namespace) -> int:
    from . import wispr_api

    wispr_api.clear_auth()
    print("signed out; the local session file was removed")
    if ipc.is_running():
        try:
            ipc.send("reload")
        except ipc.IPCError:
            pass
    return 0


def cmd_account(args: argparse.Namespace) -> int:
    from . import wispr_api

    auth = wispr_api.load_auth()
    if auth is None:
        print("not signed in — run: whispr login")
        return 1
    print(f"account:  {auth.email or auth.name or '(unknown)'}")
    print(f"user id:  {auth.user_id or '(unknown)'}")
    print(f"plan:     {auth.plan or '(unknown)'}")
    if auth.expires_at:
        left = auth.expires_at - time.time()
        state = "expired" if left <= 0 else f"valid for {_human_seconds(left)}"
        if left <= 0 and auth.refresh_token:
            state += " (renews automatically)"
        print(f"token:    {state}")
    else:
        print("token:    stored")
    print(f"renewal:  {'refresh token stored' if auth.refresh_token else 'none'}")
    print(f"backend:  {config.Config.load().get('stt.backend')}")
    print(f"session:  {wispr_api.auth_path()}")
    return 0


def _app_python() -> str | None:
    """A Python interpreter with GTK4 + libadwaita (the venv usually has none)."""
    candidates = [
        os.environ.get("WHISPR_GTK_PYTHON", ""),
        "/usr/bin/python3",
        shutil.which("python3") or "",
    ]
    probe = (
        "import gi; gi.require_version('Gtk','4.0'); "
        "gi.require_version('Adw','1'); import gi.repository.Adw"
    )
    for candidate in candidates:
        if not candidate or not Path(candidate).exists():
            continue
        try:
            check = subprocess.run([candidate, "-c", probe], capture_output=True, timeout=8)
            if check.returncode == 0:
                return candidate
        except Exception:
            continue
    return None


def cmd_app(args: argparse.Namespace) -> int:
    """Launch the GTK desktop app (using a Python that has PyGObject)."""
    python = _app_python()
    if not python:
        print(
            "error: GTK4 + libadwaita Python bindings not found.\n"
            "  Arch/CachyOS: sudo pacman -S python-gobject gtk4 libadwaita",
            file=sys.stderr,
        )
        return 1
    script = Path(__file__).with_name("app.py")
    env = os.environ.copy()
    if env.get("WAYLAND_DISPLAY") and not env.get("WHISPR_GDK_BACKEND"):
        env["GDK_BACKEND"] = "wayland"
    os.execve(python, [python, str(script)], env)
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    """Entry point for `x-scheme-handler/wispr-flow`, the app's own deep links.

    A link like `wispr-flow://open` means one thing: show the window. The URI
    must not reach the app's GApplication -- an unhandled argument there is
    rejected as a file to open ("This application can not open files"), and
    the app declares no HANDLES_OPEN. So the URL is accepted and dropped, and
    the normal window launch runs instead. The desktop entry points here
    (`Exec=wispr-flow open %u`); without that entry no app is registered for
    the scheme at all, and clicking such a link lands on the desktop's "no
    apps installed" dialog instead of the app.
    """
    return cmd_app(args)


def _launcher_wrapper(exe: Path) -> Path:
    """Install a space-free `wispr-flow` command in ~/.local/bin.

    App launchers probe a desktop entry by taking the first
    whitespace-separated token of its Exec line (Quickshell's SUPER menu does
    exactly that) and hide the entry when that token is not an executable.
    A checkout can easily sit under a path with a space in it, so an Exec line
    pointing straight at the venv console script can probe as a truncated first
    token, look missing, and never appear in the menu. A wrapper on PATH has no
    spaces and resolves everywhere.
    """
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "wispr-flow"
    wrapper.write_text(
        "#!/bin/sh\n"
        "# Wispr Flow - launcher wrapper (generated by `whispr desktop`).\n"
        f'exec "{exe}" "${{@:-app}}"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


AUTOSTART_NAME = "wispr-flow-daemon.desktop"
LEGACY_AUTOSTART = ("whispr-daemon.desktop",)


def autostart_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / AUTOSTART_NAME


def autostart_enabled() -> bool:
    return autostart_path().exists()


def set_autostart(enabled: bool) -> Path | None:
    """Write or remove the XDG autostart entry, like Flow's login item.

    Windows registers Flow as a login item on the first launch and keeps the
    same thing behind its "Launch app at login" switch; this is that entry.
    """
    path = autostart_path()
    for stale in LEGACY_AUTOSTART:
        try:
            (path.parent / stale).unlink()
        except FileNotFoundError:
            pass
    if not enabled:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Wispr Flow\n"
        "Comment=Global push-to-talk listener\n"
        "Exec=wispr-flow up\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "NoDisplay=true\n",
        encoding="utf-8",
    )
    return path


def _write_desktop_entries(remove: bool, autostart: bool) -> int:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    apps_dir = data_home / "applications"
    icons_root = data_home / "icons" / "hicolor"
    # On Wayland the compositor resolves a window's icon through its app id, so
    # the desktop file has to be named after the GTK application id.
    entry = apps_dir / f"{_desktop_wm_class()}.desktop"
    icon = icons_root / "256x256" / "apps" / "wisprflow.png"
    pixmap_icon = data_home / "pixmaps" / "wisprflow.png"
    # The raster icon covers the common 256 px slot; the scalable one is what
    # docks scale up for HiDPI and hover previews without going soft.
    scalable_icon = icons_root / "scalable" / "apps" / "wisprflow.svg"
    # Entries left behind by installs that used an older identity.
    legacy = [
        apps_dir / "whispr.desktop",
        apps_dir / "ai.whispr.Whispr.desktop",
        apps_dir / "io.github.matrixzockt.Whispr.desktop",
        icons_root / "scalable" / "apps" / "whispr.svg",
        icons_root / "256x256" / "apps" / "whispr.png",
        data_home / "pixmaps" / "whispr.png",
    ]
    wrapper = Path.home() / ".local" / "bin" / "wispr-flow"

    if remove:
        set_autostart(False)
        for path in (entry, icon, pixmap_icon, scalable_icon, wrapper, *legacy):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        print("removed launcher entry, icon and autostart")
        return 0

    exe = ROOT / ".venv" / "bin" / "whispr"
    if not exe.exists():
        exe = Path(shutil.which("whispr") or "whispr")
    wrapper = _launcher_wrapper(exe)

    # The Flow icon, installed under the hicolor theme and pixmaps so both GTK
    # and Qt-based launchers find it.
    source_icon = ROOT / "assets" / "wisprflow.png"
    if source_icon.exists():
        icon.parent.mkdir(parents=True, exist_ok=True)
        icon.write_bytes(source_icon.read_bytes())
        pixmap_icon.parent.mkdir(parents=True, exist_ok=True)
        pixmap_icon.write_bytes(source_icon.read_bytes())
    source_svg = ROOT / "assets" / "wisprflow.svg"
    if source_svg.exists():
        scalable_icon.parent.mkdir(parents=True, exist_ok=True)
        scalable_icon.write_bytes(source_svg.read_bytes())
    for stale in legacy:
        try:
            stale.unlink()
        except FileNotFoundError:
            pass

    apps_dir.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.5\n"
        "Name=Wispr Flow\n"
        "GenericName=AI voice dictation\n"
        "Comment=Speak naturally and your words appear in any app\n"
        "Exec=wispr-flow open %u\n"
        "TryExec=wispr-flow\n"
        "Icon=wisprflow\n"
        "Terminal=false\n"
        "Categories=Utility;Accessibility;\n"
        # Claiming the scheme is what makes `wispr-flow://...` links launch
        # the app. Without this line the entry is advertised as an application
        # that opens nothing, so the browser/portal treats the link as
        # unhandled and offers the "find an app in Software" fallback.
        "MimeType=x-scheme-handler/wispr-flow;\n"
        "Keywords=wispr;flow;ai;dictation;speech;voice;transcription;typing;\n"
        "StartupNotify=true\n"
        f'StartupWMClass={_desktop_wm_class()}\n',
        encoding="utf-8",
    )

    auto = set_autostart(True) if autostart else set_autostart(False)

    try:
        subprocess.run(["update-desktop-database", str(apps_dir)], capture_output=True, timeout=10)
    except Exception:
        pass
    # Make this entry the default for its scheme, not merely a candidate: a
    # scheme with no default makes `gio open`/the portal guess, and the guess
    # ends in the app chooser.
    try:
        subprocess.run(
            ["xdg-mime", "default", entry.name, "x-scheme-handler/wispr-flow"],
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass
    try:
        subprocess.run(["gtk-update-icon-cache", "-f", "-t", str(icons_root)], capture_output=True, timeout=10)
    except Exception:
        pass

    print(f"launcher: {entry}")
    print(f"command:  {wrapper}")
    print(f"icon:     {icon}")
    if scalable_icon.exists():
        print(f"icon:     {scalable_icon}")
    if autostart:
        print(f"autostart:{auto}")
    print("Open it from your app launcher, or run: wispr-flow")
    return 0


def _desktop_wm_class() -> str:
    """The GTK application id, which is also the desktop file's name."""
    return "io.github.matrixzockt.WisprFlow"


def cmd_desktop(args: argparse.Namespace) -> int:
    return _write_desktop_entries(remove=bool(args.remove), autostart=not bool(args.no_autostart))


def cmd_devices(args: argparse.Namespace) -> int:
    cfg = _load_config()
    sources = audio.list_sources()
    if args.json:
        print(json.dumps({"sources": sources, "default": audio.default_source()}, indent=2))
        return 0
    print(f"Default source: {audio.default_source() or 'none'}")
    for source in sources:
        marker = "*" if source["default"] else " "
        state = source.get("state", "")
        print(f"{marker} {source['name']}  [{state}]")
    print()
    print("Set one with: whispr config --set audio.source=<name>")
    print(f"Currently configured: {cfg.get('audio.source') or '(system default)'}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    """Record from the microphone, transcribe, and print the result."""
    cfg = _load_config()
    seconds = float(args.seconds)
    print(f"Recording {seconds:.0f}s from the microphone… speak now.")
    _play_cue("start", cfg)
    recorder = audio.Recorder(cfg)
    try:
        recorder.start()
    except Exception as exc:
        print(f"error: could not start recording: {exc}", file=sys.stderr)
        return 1

    start = time.monotonic()
    try:
        while time.monotonic() - start < seconds:
            level = recorder.level
            bars = "▁▂▃▄▅▆▇█"
            width = 28
            index = min(len(bars) - 1, int(level * (len(bars) - 1) * 3))
            sys.stdout.write("\r" + bars[index] * width + f"  {recorder.elapsed:4.1f}s")
            sys.stdout.flush()
            time.sleep(0.06)
    except KeyboardInterrupt:
        pass
    print()
    recording = recorder.stop()
    _play_cue("stop", cfg)

    if recording.peak_rms < float(cfg.get("audio.silence_rms", 0.0035)):
        print("Nothing was captured — check your microphone with `whispr devices`.")
        return 1
    print(
        f"Captured {recording.duration:.2f}s (peak level {recording.peak_rms:.4f}). "
        "Transcribing…"
    )
    engine = stt.make_engine(cfg)
    app_name = ""
    try:
        app_name = inject.active_window_class()
    except Exception:  # noqa: BLE001
        app_name = ""
    clipboard_text = ""
    try:
        clipboard_text = inject.clipboard_read()
    except Exception:  # noqa: BLE001
        clipboard_text = ""
    from . import ax as ax_mod

    reader = ax_mod.Context()
    ax_context = reader.context(app_name)
    reader.close()
    if ax_context and ax_context.get("secure"):
        print("error: Flow does not dictate into password fields.", file=sys.stderr)
        return 1
    try:
        started = time.monotonic()
        transcript = engine.transcribe(
            recording.wav,
            app_name=app_name,
            clipboard_text=clipboard_text,
            textbox=ax_mod.to_textbox(ax_context),
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    total = time.monotonic() - started
    from_service = transcript.backend.startswith("wispr")
    text = transcript.text if from_service else textfmt.clean(transcript.text, cfg)
    if args.inject:
        text = textfmt.finish(text, cfg, app=app_name, styled_by_service=from_service)
    print(f"\nRaw      {transcript.text!r}")
    print(f"Cleaned  {text.strip()!r}")
    print(f"Took     {total:.2f}s ({transcript.backend}/{transcript.model})")
    if args.inject:
        try:
            method = inject.inject(text, cfg)
            print(f"Injected via {method} — focus a text field before running this next time.")
        except Exception as exc:
            print(f"error: injection failed: {exc}", file=sys.stderr)
            return 1
    return 0


def cmd_inject(args: argparse.Namespace) -> int:
    cfg = _load_config()
    text = " ".join(args.text) if args.text else ""
    if not text:
        text = sys.stdin.read()
    if not text:
        print("nothing to inject", file=sys.stderr)
        return 1
    if not text.endswith(" ") and args.trailing_space:
        text += " "
    try:
        method = inject.inject(text, cfg)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"injected {len(text)} chars via {method}")
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    store = history_mod.History()
    if args.clear:
        store.clear()
        print("history cleared")
        return 0
    entries = store.search(args.search) if args.search else store.recent(args.limit)
    if not entries:
        print("no dictations yet")
        return 0
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "id": e.id,
                        "when": e.when,
                        "app": e.app,
                        "duration": e.duration,
                        "elapsed": e.elapsed,
                        "text": e.text,
                    }
                    for e in entries
                ],
                indent=2,
            )
        )
        return 0
    for entry in entries:
        print(f"[{entry.id}] {entry.when}  {entry.app or '-'}  {entry.duration:.1f}s  {entry.latency_label}")
        print(f"     {entry.text}")
    if args.copy:
        target = store.get(args.copy)
        if not target:
            print(f"no entry {args.copy}", file=sys.stderr)
            return 1
        if inject.clipboard_write(target.text):
            print(f"copied entry {target.id} to the clipboard")
        else:
            print(target.text)
    return 0


def cmd_last(args: argparse.Namespace) -> int:
    store = history_mod.History()
    entries = store.recent(1)
    if not entries:
        print("no dictations yet", file=sys.stderr)
        return 1
    text = entries[0].text
    if args.copy:
        inject.clipboard_write(text + " ")
        print("copied to clipboard")
    elif args.inject:
        cfg = _load_config()
        print(f"injected via {inject.inject(text + ' ', cfg)}")
    else:
        print(text)
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    cfg = _load_config()
    path = config.config_path()
    if args.path:
        print(path)
        return 0
    if args.edit:
        editor = os.environ.get("EDITOR") or shutil.which("nano") or shutil.which("vi")
        if not editor:
            print(f"no editor found; edit {path} manually", file=sys.stderr)
            return 1
        if not path.exists():
            cfg.save()
        subprocess.call([editor, str(path)])
        return 0
    if args.reset:
        cfg = config.Config()
        cfg.save()
        print(f"wrote defaults to {path}")
        return 0
    if args.set:
        saved = 0
        for assignment in args.set:
            if "=" not in assignment:
                print(f"ignoring {assignment!r} (expected key=value)", file=sys.stderr)
                continue
            key, _, raw = assignment.partition("=")
            cfg.set(key.strip(), config.parse_scalar(raw))
            saved += 1
        path = cfg.save()
        print(f"updated {saved} setting(s) in {path}")
        if ipc.is_running():
            ipc.send("reload")
            print("daemon reloaded")
        return 0
    if not path.exists():
        cfg.save()
    print(f"# {path}\n")
    print(path.read_text())
    return 0


def cmd_model(args: argparse.Namespace) -> int:
    cfg = _load_config()
    name = str(args.name or cfg.get("stt.model"))
    if args.list:
        print(f"{'name':<22} {'size':>8}  note")
        for key, entry in stt.MODEL_CATALOG.items():
            mark = "*" if key == cfg.get("stt.model") else " "
            present = "(downloaded)" if stt.model_path(key).exists() else ""
            print(f"{mark}{key:<21} {entry['size_mb']:>6} MB  {entry['note']} {present}")
        print("\nSelect with: whispr config --set stt.model=<name>")
        return 0
    if args.download:
        backend = str(cfg.get("stt.backend"))
        if backend in ("remote", "api"):
            print(f"stt.backend is {backend!r}; nothing to download")
            return 0
        try:
            path = stt.download_model(name)
            if name != cfg.get("stt.model"):
                cfg.set("stt.model", name)
                cfg.save()
                print(f"stt.model set to {name}")
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Model ready: {path}")
        return 0

    info = stt.build_info()
    found = stt.find_model(name)
    print(f"backend:  {cfg.get('stt.backend')}")
    print(f"model:    {name}")
    print(f"file:     {found or '(not downloaded)'}")
    print(f"language: {cfg.get('stt.language')}")
    print(f"server:   {info['server'] or '(not built)'}")
    print(f"build:    {info['built_with'] or 'n/a'}")
    print(f"cli:      {info['cli'] or '(not built)'}")
    if info["models"]:
        print("on disk:")
        for entry in info["models"]:
            print(f"  {entry['name']}  {entry['mb']} MB")
    print("\nDownload with: whispr model --download [--name MODEL]  (see --list)")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    path = config.log_path()
    if not path.exists():
        print("no log yet")
        return 0
    if args.follow:
        try:
            subprocess.call(["tail", "-f", "-n", "40", str(path)])
        except KeyboardInterrupt:
            pass
        return 0
    lines = path.read_text(errors="replace").splitlines()
    for line in lines[-args.lines :]:
        print(line)
    return 0


def cmd_up(args: argparse.Namespace) -> int:
    if ipc.is_running():
        print("daemon already running")
        return 0
    config.ensure_dirs()
    exe = shutil.which("whispr") or sys.argv[0]
    log = open(config.log_path(), "a")
    subprocess.Popen(
        [exe, "daemon"],
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(60):
        time.sleep(0.25)
        if ipc.is_running():
            status = ipc.send("status")
            print(f"daemon up (pid {status.get('pid')}, {status.get('backend')}/{status.get('model')})")
            return 0
    print("daemon did not come up; check `whispr logs`", file=sys.stderr)
    return 1


def cmd_down(args: argparse.Namespace) -> int:
    try:
        ipc.send("shutdown")
    except ipc.IPCError:
        print("daemon is not running")
        return 0
    print("daemon stopped")
    return 0


def cmd_vocab(args: argparse.Namespace) -> int:
    from . import settings_cmds

    cfg = _load_config()
    words = args.words or []
    if args.action == "add":
        if not words:
            print("usage: whispr vocab add Word [More words...]", file=sys.stderr)
            return 1
        settings_cmds.vocab_add(cfg, words)
    elif args.action == "remove":
        if not words:
            print("usage: whispr vocab remove Word", file=sys.stderr)
            return 1
        settings_cmds.vocab_remove(cfg, words)
    elif args.action == "list":
        pass
    else:
        print(f"unknown action {args.action}", file=sys.stderr)
        return 1

    current = settings_cmds.vocab_list(cfg)
    if not current:
        print("vocabulary is empty. Add names and jargon: whispr vocab add Hyprland PipeWire")
    else:
        for word in current:
            print(word)
    return 0


def cmd_snippet(args: argparse.Namespace) -> int:
    from . import settings_cmds

    cfg = _load_config()
    try:
        if args.action == "add":
            if not args.value:
                print('usage: whispr snippet add "my calendar link=https://cal.com/me"', file=sys.stderr)
                return 1
            settings_cmds.snippet_add(cfg, "=".join(args.value))
        elif args.action == "remove":
            if not args.value:
                print("usage: whispr snippet remove \"my calendar link\"", file=sys.stderr)
                return 1
            settings_cmds.snippet_remove(cfg, "=".join(args.value))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    current = settings_cmds.snippets(cfg)
    if not current:
        print('no snippets yet. Try: whispr snippet add "my calendar link=https://cal.com/me"')
    else:
        width = max(len(k) for k in current)
        for phrase, text in current.items():
            print(f"{phrase:<{width}}  ->  {text}")
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    from .hotkey import key_names

    names = key_names()
    if args.pattern:
        needle = args.pattern.upper()
        names = [n for n in names if needle in n]
    print("\n".join(names))
    return 0


def cmd_listen(args: argparse.Namespace) -> int:
    """Debug helper: print hotkey events without touching audio."""
    from .hotkey import HotkeyListener

    cfg = _load_config()
    print("Watching the hotkey (Ctrl+C to stop). Press and release it…")

    def press():
        print("  press")

    def release():
        print("  release")

    listener = HotkeyListener(
        cfg,
        on_press=press,
        on_release=release,
        on_cancel=lambda: print("  cancel"),
        on_state=lambda ok, detail: print(f"  devices: {detail}" if ok else f"  ! {detail}"),
    )
    listener.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        listener.close()
    return 0


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whispr",
        description="Open-source Wispr Flow for Linux: hold a key, speak, and your words appear.",
    )
    parser.add_argument("--version", action="version", version=BANNER)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("daemon", help="run the background daemon (foreground)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_daemon)

    for name, func, help_text in (
        ("start", cmd_start, "start dictating (same as holding the hotkey)"),
        ("stop", cmd_stop, "stop dictating and transcribe"),
        ("toggle", cmd_toggle, "start/stop dictation"),
        ("cancel", cmd_cancel, "discard the current recording"),
        ("up", cmd_up, "start the daemon in the background"),
        ("down", cmd_down, "stop the running daemon"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=func)

    p = sub.add_parser("status", help="show daemon and model status")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("doctor", help="check the system for problems")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("app", help="open the desktop app")
    p.set_defaults(func=cmd_app)

    p = sub.add_parser("open", help="show the app (the wispr-flow:// link handler)")
    p.add_argument("uri", nargs="?", default="", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("desktop", help="install the launcher entry, icon and autostart")
    p.add_argument("--remove", action="store_true", help="remove them again")
    p.add_argument("--no-autostart", action="store_true", help="don't start the daemon at login")
    p.set_defaults(func=cmd_desktop)

    p = sub.add_parser("login", help="sign in to Wispr Flow (browser device-code flow)")
    p.add_argument("--force", action="store_true", help="sign in again even if a session exists")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("logout", help="remove the stored Wispr Flow session")
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser("account", help="show the signed-in Wispr Flow account")
    p.set_defaults(func=cmd_account)

    p = sub.add_parser("devices", help="list microphones")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("test", help="record, transcribe and print a test dictation")
    p.add_argument("-s", "--seconds", type=float, default=4.0)
    p.add_argument("--inject", action="store_true", help="also type the result into the focused window")
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("inject", help="insert text into the focused window (debug)")
    p.add_argument("text", nargs="*")
    p.add_argument("--trailing-space", action="store_true", default=True)
    p.set_defaults(func=cmd_inject)

    p = sub.add_parser("history", help="show recent dictations")
    p.add_argument("-n", "--limit", type=int, default=10)
    p.add_argument("-s", "--search", default="")
    p.add_argument("-c", "--copy", type=int, default=0, metavar="ID")
    p.add_argument("--clear", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("last", help="print, copy or re-insert the last dictation")
    p.add_argument("--copy", action="store_true")
    p.add_argument("--inject", action="store_true")
    p.set_defaults(func=cmd_last)

    p = sub.add_parser("config", help="show or change configuration")
    p.add_argument("--path", action="store_true")
    p.add_argument("--edit", action="store_true")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--set", action="append", metavar="KEY=VALUE")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("model", help="show, list or download Whisper models")
    p.add_argument("--download", action="store_true")
    p.add_argument("--list", action="store_true")
    p.add_argument("--name", default="")
    p.set_defaults(func=cmd_model)

    p = sub.add_parser("logs", help="show daemon logs")
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("-n", "--lines", type=int, default=40)
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("vocab", help="teach the recognizer your names and jargon")
    p.add_argument("action", choices=["add", "remove", "list"])
    p.add_argument("words", nargs="*")
    p.set_defaults(func=cmd_vocab)

    p = sub.add_parser("snippet", help="spoken shortcuts that expand to saved text")
    p.add_argument("action", choices=["add", "remove", "list"])
    p.add_argument("value", nargs="*")
    p.set_defaults(func=cmd_snippet)

    p = sub.add_parser("keys", help="list valid key names for hotkey.keys")
    p.add_argument("pattern", nargs="?")
    p.set_defaults(func=cmd_keys)

    p = sub.add_parser("listen", help="debug the hotkey without recording")
    p.set_defaults(func=cmd_listen)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
