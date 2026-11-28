#!/usr/bin/env python3
"""Regenerate the README screenshots from a throwaway profile.

One command, five pictures:

    python3 scripts/screenshots.py

Every page is the real GTK window on a headless X server, photographed with
ImageMagick's ``import`` and cropped to the window's own size. Nothing here is a
mockup. Everything the pictures show is invented: the demo dictations and the
demo note below were written for this script, and the profile lives in a
temporary XDG home that is deleted afterwards. No real history, note or account
text can end up in ``docs/``.

The Flow Bar strip (``docs/flow-bar.png``) is not regenerated here: the pill is
a gtk4-layer-shell surface, so it only exists inside a real Wayland compositor,
not on a headless X server.

Needs: python3 with GTK4 and libadwaita (the same as the app), Xvfb and
ImageMagick (``import`` and ``magick``).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# page name -> file in docs/. The note page is the summary tab; "transcript" is
# the same note with the Transcript tab active.
PAGES = [
    ("home", "window-home.png"),
    ("notetaker", "window-notetaker.png"),
    ("note", "note.png"),
    ("transcript", "note-transcript.png"),
    ("insights", "insights.png"),
]

WINDOW = (1400, 900)
SCREEN = (1600, 1000)

# Today's dictations: (seconds after midnight, text, app, seconds spoken).
TODAY = [
    (9 * 3600 + 12 * 60, "Move the standup to nine thirty so the Berlin team can join.", "Calendar", 4.2),
    (9 * 3600 + 40 * 60, "Draft a reply: thanks for the quick turnaround, let us review the numbers on Monday.", "Mail", 6.1),
    (10 * 3600 + 5 * 60, "Note the pricing page still feels slow on mobile.", "Firefox", 3.4),
    (10 * 3600 + 33 * 60, "Ship the onboarding checklist on Friday and keep the audit on the same track.", "Slack", 5.8),
    (11 * 3600 + 2 * 60, "Book the dentist for Thursday afternoon and add it to the calendar.", "Calendar", 4.9),
    (11 * 3600 + 41 * 60, "Hey, can you send me the invoice for last month?", "Mail", 3.1),
    (13 * 3600 + 18 * 60, "Remind me to call the landlord about the boiler before six.", "Notes", 4.4),
    (14 * 3600 + 6 * 60, "Summarise the changelog into three lines for the release post.", "Terminal", 4.8),
    (15 * 3600 + 27 * 60, "Reply to Priya: yes to Thursday, and ask her to bring the renewal numbers.", "Slack", 5.2),
]

# Earlier days, as (seconds before now for the day, rows).
EARLIER = [
    (3600 * 26, [
        (9 * 3600 + 20 * 60, "Confirm the venue for the offsite and send the calendar invite.", "Mail", 4.6),
        (9 * 3600 + 55 * 60, "Remind me what we agreed about the renewal discount.", "Notes", 3.6),
        (10 * 3600 + 48 * 60, "The dashboard should lead with the annual price, not the monthly one.", "Slack", 5.4),
        (12 * 3600 + 12 * 60, "Add a note to the ticket: the export needs the new column too.", "Linear", 4.2),
        (13 * 3600 + 27 * 60, "Reply to the agency and ask for the sizes by Wednesday.", "Mail", 4.4),
        (16 * 3600 + 4 * 60, "Book a table for four on Saturday at seven.", "Firefox", 3.3),
    ]),
    (3600 * 50, [
        (8 * 3600 + 51 * 60, "Rewrite the first paragraph so it opens with the customer problem.", "Notes", 4.9),
        (10 * 3600 + 12 * 60, "Ask Hailey if the new copy is in the shared document yet.", "Slack", 4.2),
        (11 * 3600 + 26 * 60, "Tell the team the freeze starts on the twentieth and ends on the fourth.", "Slack", 5.6),
        (12 * 3600 + 44 * 60, "Add the July numbers to the sheet before the call.", "Terminal", 4.0),
        (14 * 3600 + 39 * 60, "Draft the summary of the pricing review and send it to Dave.", "Mail", 4.7),
        (17 * 3600 + 8 * 60, "Check whether the invoice from March was actually paid.", "Firefox", 4.1),
    ]),
    (3600 * 74, [
        (9 * 3600 + 33 * 60, "Move the SOC 2 evidence into the shared folder and rename the files.", "Terminal", 5.1),
        (10 * 3600 + 17 * 60, "Ask Hailey whether the checklist copy is ready for a read-through.", "Slack", 4.4),
        (11 * 3600 + 48 * 60, "Note the two questions from the support call about billing.", "Notes", 4.3),
        (13 * 3600 + 2 * 60, "Note that the mobile build still crashes on the older Android version.", "Linear", 4.8),
        (14 * 3600 + 26 * 60, "Move the design review to Tuesday and tell everyone in the channel.", "Calendar", 4.6),
        (15 * 3600 + 55 * 60, "Reply to the agency: the brief is fine, we just need the sizes.", "Mail", 4.5),
    ]),
    (3600 * 120, [
        (9 * 3600 + 5 * 60, "Summarise what changed in the release for the changelog entry.", "Notes", 4.3),
        (10 * 3600 + 41 * 60, "Book the flights for the conference in March.", "Firefox", 3.2),
        (11 * 3600 + 58 * 60, "Tell Tom the audit evidence is the only thing left before Friday.", "Slack", 4.9),
        (14 * 3600 + 22 * 60, "Draft a short reply to the contract question and keep it friendly.", "Mail", 4.4),
        (16 * 3600 + 30 * 60, "Add the new plan to the comparison table and check the copy.", "Notes", 4.7),
    ]),
    (3600 * 168, [
        (9 * 3600 + 47 * 60, "Ask the team to review the draft before the end of the day.", "Slack", 4.1),
        (12 * 3600 + 15 * 60, "Book the yearly dentist appointment for everyone in the family.", "Calendar", 4.2),
        (15 * 3600 + 36 * 60, "Note the idea about a small status page for the API.", "Notes", 3.9),
    ]),
]

NOTE_TITLE = "Weekly product sync"
NOTE_SUMMARY = (
    "Hailey walked through the new onboarding checklist and Alex agreed to ship it "
    "on Friday.\n\n"
    "### Decisions\n"
    "- The checklist ships on Friday, behind the existing flag.\n"
    "- Pricing stays at three tiers until the renewal data lands.\n\n"
    "### Action items\n"
    "- <@speaker:1> reads the checklist copy by Thursday.\n"
    "- <@speaker:2> chases the audit evidence and posts it in the channel.\n"
    "- <@speaker:3> checks the mobile build before the release."
)
NOTE_TURNS = [
    ("1", "Hailey", "0:04", "The checklist is basically done — I just need someone to read the copy once."),
    ("2", "Alex", "0:09", "Send it over tonight and I'll go through it tomorrow morning."),
    ("2", "Alex", "0:14", "Friday still works for the release?"),
    ("1", "Hailey", "0:16", "Friday works. I'll keep it behind the flag until the audit evidence is in."),
    ("3", "Tom", "0:19", "I'll chase the evidence today and post it in the channel."),
    ("2", "Alex", "0:22", "Good. Then we ship Friday."),
]
NOTE_NAMES = {"1": "Hailey", "2": "Alex", "3": "Tom"}
NOTE_MINUTES = 25.0
OTHER_NOTES = [
    ("Call with Dave", "Dave wants a Slack-ready summary and speaker labels on every call.", 24 * 60, 26 * 3600),
    ("Pricing review", "Cut the plan comparison to three columns and lead with the annual price.", 8 * 60 + 12, 3 * 86400),
]


# --------------------------------------------------------------------------- #
# Seeding
# --------------------------------------------------------------------------- #


def seed_demo(base: Path) -> int:
    """Write the invented profile into the throwaway XDG directories."""
    os.environ["XDG_CONFIG_HOME"] = str(base / "cfg")
    os.environ["XDG_DATA_HOME"] = str(base / "data")
    sys.path.insert(0, str(ROOT))

    import sqlite3
    import time as _time

    from whispr import config as config_mod
    from whispr import history as history_mod
    from whispr import wispr_api

    cfg = config_mod.Config.load()
    cfg.set("ui.theme", "light")
    cfg.save()

    wispr_api.save_auth(
        wispr_api.Auth(
            access_token="demo.token.value",
            email="alex@example.com",
            first_name="Alex",
            plan="Basic",
            expires_at=_time.time() + 30 * 86400,
        )
    )

    store = history_mod.History()
    con = sqlite3.connect(str(store.path))
    con.execute("DELETE FROM transcripts")
    con.execute("DELETE FROM notes")

    now = _time.time()
    midnight = _time.mktime(_time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    rows = [(text, app, midnight + seconds, seconds_spoken) for seconds, text, app, seconds_spoken in TODAY]
    for offset, items in EARLIER:
        day = now - offset
        day_midnight = _time.mktime(_time.localtime(day)[:3] + (0, 0, 0, 0, 0, -1))
        rows.extend((text, app, day_midnight + seconds, spoken) for seconds, text, app, spoken in items)

    for text, app, created, spoken in sorted(rows, key=lambda row: row[2]):
        con.execute(
            "INSERT INTO transcripts (created_at, text, raw_text, app, duration, elapsed,"
            " backend, model, audio_path) VALUES (?,?,?,?,?,?,?,?,?)",
            (created, text, text, app, spoken, spoken * 1.08, "wispr", "", ""),
        )

    turns = [{"key": key, "name": name, "stamp": stamp, "text": text} for key, name, stamp, text in NOTE_TURNS]
    con.execute(
        "INSERT INTO notes (created_at, title, text, duration, meeting_id, summary,"
        " status, speaker_map, turns) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            now - 2 * 3600,
            NOTE_TITLE,
            "\n".join(f"[{turn['name']} {turn['stamp']}] {turn['text']}" for turn in turns),
            NOTE_MINUTES,
            "demo-meeting-1",
            NOTE_SUMMARY,
            "complete",
            json.dumps(NOTE_NAMES),
            json.dumps(turns),
        ),
    )
    for title, summary, duration, ago in OTHER_NOTES:
        con.execute(
            "INSERT INTO notes (created_at, title, text, duration, meeting_id, summary,"
            " status, speaker_map, turns) VALUES (?,?,?,?,?,?,?,?,?)",
            (now - ago, title, "", duration, "", summary, "complete", "{}", "[]"),
        )
    con.commit()
    con.close()
    return len(rows)


# --------------------------------------------------------------------------- #
# Rendering (child process: one GTK app per page)
# --------------------------------------------------------------------------- #


def render_page(page: str) -> int:
    """Open one page, wait for it to settle, photograph the window."""
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk

    sys.path.insert(0, str(ROOT))
    import whispr.app as app_mod
    from whispr import history as history_mod

    shot = Path(os.environ["SHOT"])
    width, height = WINDOW

    store = history_mod.History()
    notes = store.recent_notes(10)
    note = next((item for item in notes if item.title == NOTE_TITLE), notes[0])

    app_mod.APP_ID = "io.github.matrixzockt.WisprFlowRenderScreenshots"
    app_mod._window_size = lambda: ((width, height), (860, 560))
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
    app = app_mod.WisprApp()

    def note_tabs(widget):
        if isinstance(widget, Gtk.ToggleButton):
            yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from note_tabs(child)
            child = child.get_next_sibling()

    def start(*_args):
        win = app.window
        # The demo token is not a real session: silence the pollers whose only
        # effect here would be a "session expired" toast in the picture.
        win._refresh_dictionary = lambda *a, **k: None
        win._sync_notes_from_account = lambda *a, **k: None
        win._toast = lambda *a, **k: None

        if page == "home":
            win._go("home")
            win._update_home_stats(win._local_stats())
            win._refresh_home_history()
        elif page == "notetaker":
            win._go("notetaker")
            win._refresh_notes()
        elif page == "insights":
            win._go("insights")
            win._refresh_insights()
        else:
            win._open_note(note)
            if page == "transcript":
                for button in note_tabs(win.note_view_body):
                    if button.get_label() == "Transcript":
                        button.set_active(True)

        GLib.timeout_add(int(os.environ.get("SETTLE_MS", "7000")), shoot)
        return False

    def shoot():
        win = app.window
        try:
            win.toasts.dismiss_all()
        except Exception:
            pass
        raw = shot.with_suffix(".root.png")
        subprocess.run(
            ["import", "-display", os.environ["DISPLAY"], "-window", "root", str(raw)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["magick", str(raw), "-crop", f"{win.get_width()}x{win.get_height()}+0+0", "+repage", str(shot)],
            check=True,
        )
        raw.unlink(missing_ok=True)
        print(f"{shot.name}  {win.get_width()}x{win.get_height()}", flush=True)
        win.close()
        app.quit()
        return False

    app.connect("activate", start)
    app.run([])
    return 0


# --------------------------------------------------------------------------- #
# Parent process
# --------------------------------------------------------------------------- #


def free_display() -> str:
    for number in range(97, 130):
        if not Path(f"/tmp/.X11-unix/X{number}").exists():
            return f":{number}"
    raise SystemExit("no free X display number between :97 and :129")


def wait_for_socket(display: str, timeout: float = 10.0) -> None:
    path = Path(f"/tmp/.X11-unix/X{display.lstrip(':')}")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            return
        time.sleep(0.1)
    raise SystemExit(f"Xvfb did not come up on {display}")


def missing_tools() -> list[str]:
    return [tool for tool in ("Xvfb", "import", "magick") if shutil.which(tool) is None]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(ROOT / "docs"), help="directory to write the PNGs into")
    parser.add_argument("--keep", action="store_true", help="keep the temporary profile for debugging")
    parser.add_argument("--render", metavar="PAGE", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.render:
        return render_page(args.render)

    missing = missing_tools()
    if missing:
        raise SystemExit("missing: " + ", ".join(missing) + " (Xvfb and ImageMagick are required)")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="whispr-shots-"))
    display = free_display()
    server = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", f"{SCREEN[0]}x{SCREEN[1]}x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_socket(display)
        count = seed_demo(base)
        print(f"demo profile: {count} dictations, {1 + len(OTHER_NOTES)} notes in {base}", flush=True)

        env = dict(os.environ)
        env.update(
            {
                "DISPLAY": display,
                "GDK_BACKEND": "x11",
                "XDG_CONFIG_HOME": str(base / "cfg"),
                "XDG_DATA_HOME": str(base / "data"),
            }
        )
        for page, name in PAGES:
            env["SHOT"] = str(out / name)
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--render", page], env=env)
            if result.returncode != 0:
                raise SystemExit(f"rendering {page} failed with exit code {result.returncode}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
        if args.keep:
            print(f"kept the profile at {base}", flush=True)
        else:
            shutil.rmtree(base, ignore_errors=True)

    print(f"wrote {len(PAGES)} screenshots into {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
