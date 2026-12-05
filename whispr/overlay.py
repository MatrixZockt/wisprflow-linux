#!/usr/bin/env python3
"""Wispr Flow overlay indicator.

A small always-on-top pill drawn with GTK4 + gtk4-layer-shell. It is a separate
process on purpose: the daemon stays headless, and this can run with the system
Python that owns PyGObject, even when the app itself lives in a venv.

The shape is Flow's own: a black capsule with white bars, resting 12 px above
the bottom edge of the screen. At rest it shows the quiet little waveform; when
dictation starts the capsule grows and the bars follow the microphone; a result
replaces the bars with a mark and the words. It never disappears while the
daemon runs -- the resting pill is the "Flow is on" light.

Protocol: newline-delimited JSON on stdin.
  {"state": "idle"}                     -- resting pill
  {"state": "recording", "level": 0.42} -- live meter follows level
  {"state": "processing"}               -- transcribing animation
  {"state": "done", "label": "Inserted"}
  {"state": "error", "label": "No speech detected"}
  {"state": "hide"}                     -- actually hide (explicit request)
"""

from __future__ import annotations

import glob
import json
import math
import os
import sys
import threading
import time


def _ensure_layer_shell_preload() -> None:
    """gtk4-layer-shell must be linked before libwayland-client.

    PyGObject loads libwayland first, so re-exec once with LD_PRELOAD set.
    Without this the surface silently degrades to a normal window.
    """
    if os.environ.get("LD_PRELOAD") or os.environ.get("WHISPR_NO_PRELOAD"):
        return
    patterns = (
        "/usr/lib/libgtk4-layer-shell.so",
        "/usr/lib64/libgtk4-layer-shell.so",
        "/usr/local/lib/libgtk4-layer-shell.so",
        "/usr/lib/*/libgtk4-layer-shell.so*",
    )
    candidates: list[str] = []
    for pattern in patterns:
        candidates += sorted(glob.glob(pattern))
    library = next((path for path in candidates if ".so" in path), "")
    if not library:
        return
    env = dict(os.environ)
    env["LD_PRELOAD"] = library
    try:
        os.execve(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]], env)
    except OSError:
        return


# A shell launched from a tool or an XWayland app can carry GDK_BACKEND=x11;
# a layer surface only exists on Wayland, or the pill silently becomes a plain
# window (or nothing at all).
if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("WHISPR_GDK_BACKEND"):
    os.environ["GDK_BACKEND"] = "wayland"

_ensure_layer_shell_preload()

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

    HAVE_LAYER_SHELL = True
except Exception:  # pragma: no cover - fallback for compositors without it
    LayerShell = None  # type: ignore[assignment]
    HAVE_LAYER_SHELL = False

import cairo  # noqa: E402  (provided by pycairo, a PyGObject dependency)

# Flow leaves a small empty line on screen while it is on; the line deforms
# into the capsule the moment dictation starts. Measured off their own
# indicator: an almost-opaque dark capsule roughly 5:1 (98x19 in their shot),
# outlined with a fine light hairline -- on a dark desktop the hairline is what
# you see, on a pale one the dark body is. Solid, not a translucent smudge,
# and thin enough to sit above a taskbar without crowding anything.
REST_W, REST_H = 44, 8
LIVE_W, LIVE_H = 100, 28
# The result/error capsule is the live capsule, not a separate wide pill: it
# is only as wide as the message needs, so "Inserted" looks exactly like the
# recording pill it replaces instead of a bar with empty space either side.
LABEL_MAX_W = 220
LABEL_PAD = 12
MARK_W, MARK_GAP = 12.0, 8.0

# Above Gtk.STYLE_PROVIDER_PRIORITY_USER (800), which is where the desktop's
# gtk.css lives: a window background there is what put square corners behind
# the pill after a restart.
_CSS_PRIORITY = 900

PAD = 2  # window slack around the capsule (keeps the surface honest)
# Flow sits just above the Windows taskbar; here the same spot is above the
# shell's desktop indicator, so the pill clears it instead of sitting on it.
BOTTOM_MARGIN = 52  # + PAD = the gap from the screen edge

BLACK = (0.075, 0.075, 0.086)
WHITE = (1.0, 1.0, 1.0)
# Near-opaque in both states. The hairline rim, not see-through fill, is what
# gives the bar its edge on a busy desktop.
REST_ALPHA = 0.94
LIVE_ALPHA = 0.97
RIM_ALPHA_REST = 0.30
RIM_ALPHA_LIVE = 0.12

BARS = 14
BAR_W_REST, BAR_W_LIVE = 1.7, 2.0
BAR_GAP_REST, BAR_GAP_LIVE = 1.7, 2.7
BAR_MAX_REST, BAR_MAX_LIVE = 7.0, 16.0
DOT = 1.4  # a silent bar is this tall: Flow's row of dots
INNER_SHARE = 0.72  # how much of the bar row is visible while resting
SPIN_SECONDS = 1.5  # one turn of the loading wheel (Classic ships 1.2 s)
SPOKES = 8  # Classic draws twelve; fewer read better at pill size


def rounded_rect(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def live_envelope(index: int, count: int) -> float:
    """Gentler than the logo shape: the whole row answers your voice, not
    just the middle three bars."""
    center = (count - 1) / 2
    if center <= 0:
        return 1.0
    distance = abs(index - center) / center
    return 0.45 + 0.55 * (1.0 - distance)


class Overlay:
    def __init__(self) -> None:
        self.state = "idle"
        self.label = ""
        self.level = 0.0
        self.levels: list[float] = [0.0] * 48
        self.phase = 0.0
        self.grow = 0.0  # 0 = resting pill, 1 = live/result pill
        self.visible_since = time.monotonic()
        self.result_until: float | None = None
        self._win_size = (0, 0)

        self.win = Gtk.Window()
        self.win.set_title("Wispr Flow")
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_can_focus(False)
        self.win.add_css_class("whispr-overlay")

        # The transparent surface has to win against the desktop's own GTK
        # stylesheet, which paints every window (``window { background-color:
        # ... }``) at the USER priority (800). The application priority (600)
        # loses to that, and the surface then shows an opaque rectangle behind
        # the rounded capsule -- square corners around a pill. Register above
        # 800 so the pill stays transparent whatever the desktop theme does.
        css = Gtk.CssProvider()
        css.load_from_data(
            b"window.whispr-overlay, window.whispr-overlay.background,"
            b" window.whispr-overlay > * { background: transparent;"
            b" background-image: none; box-shadow: none; border: none; }"
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, _CSS_PRIORITY
        )

        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self._draw)
        self.win.set_child(self.area)

        # Offscreen context used only to measure a result label so the capsule
        # can be sized to it.
        self._measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4))
        self._measure.select_font_face("Inter", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        self._measure.set_font_size(11.0)

        if HAVE_LAYER_SHELL:
            LayerShell.init_for_window(self.win)  # type: ignore[union-attr]
            LayerShell.set_namespace(self.win, "whispr")  # type: ignore[union-attr]
            LayerShell.set_layer(self.win, LayerShell.Layer.OVERLAY)  # type: ignore[union-attr]
            # Anchoring only the bottom edge keeps the pill horizontally
            # centred on both wlroots and KWin layer-shell implementations.
            LayerShell.set_anchor(self.win, LayerShell.Edge.BOTTOM, True)  # type: ignore[union-attr]
            LayerShell.set_margin(  # type: ignore[union-attr]
                self.win, LayerShell.Edge.BOTTOM, BOTTOM_MARGIN
            )
            LayerShell.set_keyboard_mode(  # type: ignore[union-attr]
                self.win, LayerShell.KeyboardMode.NONE
            )

        self._set_window(REST_W, REST_H)
        self.win.set_visible(True)

        GLib.timeout_add(16, self._tick)
        self.loop = GLib.MainLoop()
        threading.Thread(target=self._read_stdin, daemon=True).start()

    # -- sizing ------------------------------------------------------------ #

    def _set_window(self, body_w: float, body_h: float) -> None:
        size = (int(round(body_w)) + PAD * 2, int(round(body_h)) + PAD * 2)
        if size == self._win_size:
            return
        self._win_size = size
        self.area.set_content_width(size[0])
        self.area.set_content_height(size[1])
        self.win.set_default_size(size[0], size[1])
        self.win.queue_resize()

    def _label_width(self) -> float:
        """Capsule width for the current label: the live size unless the words
        need more, and never a fixed pill with slack on both sides."""
        if not self.label:
            return LIVE_W
        text_w = self._measure.text_extents(self.label).width
        wanted = math.ceil(text_w + MARK_W + MARK_GAP + LABEL_PAD * 2)
        return float(max(LIVE_W, min(LABEL_MAX_W, wanted)))

    def _body_size(self) -> tuple[float, float]:
        """Size of the capsule itself, which animates with the voice."""
        if self.label:
            return self._label_width(), LIVE_H
        if self.state in ("recording", "processing", "done", "error"):
            return LIVE_W, LIVE_H
        return REST_W, REST_H

    def _window_size(self) -> tuple[float, float]:
        """The surface is sized for the whole dictation, not per state.

        Resizing a layer surface while it has content on screen leaves the old
        frame behind on some compositors (a ghost "Inserted" trailing the
        pill), so the capsule grows inside one fixed surface instead.
        """
        if self.label:
            return self._label_width(), LIVE_H
        if self.state in ("recording", "processing", "done", "error"):
            return LIVE_W, LIVE_H
        return REST_W, REST_H

    # -- input ------------------------------------------------------------- #

    def _read_stdin(self) -> None:
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                GLib.idle_add(self._apply, message)
        finally:
            GLib.idle_add(self.loop.quit)

    def _apply(self, message: dict) -> bool:
        state = str(message.get("state", "idle"))
        if state == "hide":
            self.win.set_visible(False)
            self.state = "hidden"
            self.label = ""
            return False

        self.state = state
        self.label = str(message.get("label", "") or "")
        self.level = max(0.0, min(1.0, float(message.get("level", 0.0) or 0.0)))
        self.visible_since = time.monotonic()
        self.result_until = (
            time.monotonic() + 2.1 if state in ("done", "error") and self.label else None
        )
        self.win.set_visible(True)
        # Grow the surface up front: the capsule then animates inside it, so
        # the compositor sees one resize instead of one per frame.
        self._set_window(*self._window_size())
        self.area.queue_draw()
        return False

    # -- animation --------------------------------------------------------- #

    def _tick(self) -> bool:
        if not self.win.get_visible():
            return True
        self.phase += 0.16

        live = self.state in ("recording", "processing", "done", "error")
        target = 1.0 if live else 0.0
        self.grow += (target - self.grow) * 0.30
        if abs(target - self.grow) < 0.004:
            self.grow = target

        if self.state == "recording":
            self.levels.append(self.level)
            self.levels = self.levels[-48:]
        else:
            self.levels = [v * 0.86 for v in self.levels[1:]] + [0.0]

        if self.result_until is not None and time.monotonic() >= self.result_until:
            # Back to the resting pill; the overlay itself stays on screen.
            self.state = "idle"
            self.label = ""
            self.result_until = None

        if self.state == "idle" and self.grow < 0.01:
            self._set_window(*self._window_size())

        # The drawing area is what repaints; queueing the window alone left the
        # pill frozen on its first frame.
        self.area.queue_draw()
        return True

    # -- drawing ----------------------------------------------------------- #

    def _bars(self, cr, cx, cy, w, h, alpha) -> None:
        t = self.grow
        bar_w = lerp(BAR_W_REST, BAR_W_LIVE, t)
        gap = lerp(BAR_GAP_REST, BAR_GAP_LIVE, t)
        max_h = lerp(BAR_MAX_REST, BAR_MAX_LIVE, t)
        total = BARS * bar_w + (BARS - 1) * gap
        left = cx - total / 2
        count = len(self.levels)
        center = (BARS - 1) / 2

        for i in range(BARS):
            distance = abs(i - center) / center if center else 0.0
            # The outer bars belong to the live pill only, so the resting pill
            # keeps Flow's ten solid bars instead of a dimmed fourteen.
            if distance > INNER_SHARE:
                if t <= 0.02:
                    continue
                bar_alpha = alpha * t
            else:
                bar_alpha = alpha
            if bar_alpha <= 0.01:
                continue

            if self.state == "recording":
                # Each bar shows an older sample than its right neighbour, so
                # the row is a scrolling waveform instead of one block that
                # rises and falls together.
                index = count - 1 - (BARS - 1 - i) * 2
                sample = self.levels[max(0, min(count - 1, index))]
                # Speech sits in the low half of the range; the curve is what
                # makes the meter answer a normal voice.
                value = live_envelope(i, BARS) * (0.10 + 0.90 * sample**0.72)
                bar_h = max(DOT, value * max_h)
            elif self.state == "processing":
                wave = 0.22 + 0.34 * abs(math.sin(self.phase * 0.9 + i * 0.42))
                bar_h = max(DOT, live_envelope(i, BARS) * wave * max_h)
            else:
                bar_h = DOT

            rounded_rect(
                cr,
                left + i * (bar_w + gap),
                cy - bar_h / 2,
                bar_w,
                bar_h,
                bar_w / 2,
            )
            cr.set_source_rgba(WHITE[0], WHITE[1], WHITE[2], bar_alpha)
            cr.fill()

    def _loading(self, cr, x, cy, w, alpha) -> None:
        """Transcribing: the dot row plus their rotating segmented spinner."""
        # Dots sit left of centre, the spinner right of it, like Flow's own.
        dots = 12
        dot_d = 1.5
        dot_gap = 2.1
        span = dots * dot_d + (dots - 1) * dot_gap
        outer = min(6.6, w * 0.062)
        gap = max(7.0, w * 0.075)
        # The dots and the spinner read as one centred group, like Flow's.
        left = x + (w - (span + gap + outer * 2)) / 2
        cr.set_source_rgba(WHITE[0], WHITE[1], WHITE[2], 0.30 * alpha)
        for i in range(dots):
            rounded_rect(cr, left + i * (dot_d + dot_gap), cy - dot_d / 2, dot_d, dot_d, dot_d / 2)
            cr.fill()

        # Classic's wheel, thinned to eight spokes so it reads as a wheel rather
        # than a starburst at this size. Each spoke fades from full to 15% over
        # a turn, so the bright head steps clockwise one spoke at a time.
        sx = left + span + gap + outer
        inner = outer * 0.46
        cr.set_line_width(max(1.3, outer * 0.31))
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        turn = (self.phase / 10.0) / SPIN_SECONDS
        for i in range(SPOKES):
            angle = i * (2 * math.pi / SPOKES) - math.pi / 2
            fade = (turn - i / SPOKES) % 1.0
            strength = 0.60 * (1.0 - 0.85 * fade)
            cr.set_source_rgba(WHITE[0], WHITE[1], WHITE[2], strength * alpha)
            cr.move_to(sx + math.cos(angle) * inner, cy + math.sin(angle) * inner)
            cr.line_to(sx + math.cos(angle) * outer, cy + math.sin(angle) * outer)
            cr.stroke()

    def _text(self, cr, cx, cy, alpha, body_w) -> None:
        label = self.label
        good = self.state == "done"
        cr.select_font_face("Inter", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(11.0)
        limit = body_w - LABEL_PAD * 2 - MARK_W - MARK_GAP
        while label and cr.text_extents(label).width > limit:
            label = label[:-1]
        if label != self.label:
            label = label.rstrip() + "…"
        text_w = cr.text_extents(label).width
        gap = MARK_GAP
        mark_w = MARK_W
        start = cx - (mark_w + gap + text_w) / 2

        cr.set_source_rgba(WHITE[0], WHITE[1], WHITE[2], alpha)
        cr.set_line_width(1.7)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        mx = start + mark_w / 2
        if good:
            cr.move_to(mx - 4, cy)
            cr.line_to(mx - 1, cy + 4)
            cr.line_to(mx + 5, cy - 4)
            cr.stroke()
        else:
            cr.move_to(mx, cy - 5)
            cr.line_to(mx, cy + 2)
            cr.stroke()
            cr.arc(mx, cy + 6.5, 1.2, 0, 2 * math.pi)
            cr.fill()

        cr.move_to(start + mark_w + gap, cy + 3.8)
        cr.show_text(label)

    def _draw(self, area, cr, width, height):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        target_w, target_h = self._body_size()
        t = self.grow
        body_w = lerp(REST_W, target_w, t)
        body_h = lerp(REST_H, target_h, t)
        x = (width - body_w) / 2
        y = height - PAD - body_h

        rounded_rect(cr, x, y, body_w, body_h, body_h / 2)
        cr.set_source_rgba(BLACK[0], BLACK[1], BLACK[2], lerp(REST_ALPHA, LIVE_ALPHA, t))
        cr.fill_preserve()
        # One hairline just inside the edge: their outline, which is the only
        # thing visible on a black desktop and disappears on a white one.
        cr.set_line_width(1.0)
        cr.set_source_rgba(WHITE[0], WHITE[1], WHITE[2], lerp(RIM_ALPHA_REST, RIM_ALPHA_LIVE, t))
        cr.stroke()

        cx, cy = width / 2, y + body_h / 2
        text_alpha = min(1.0, max(0.0, (t - 0.55) / 0.45))
        if self.label and text_alpha > 0.02:
            self._text(cr, cx, cy, text_alpha, body_w)
        elif self.state == "processing" and t > 0.55:
            self._loading(cr, x, cy, body_w, t)
        else:
            # Bars fade in with the deformation, so the resting line is empty.
            self._bars(cr, cx, cy, body_w, body_h, t)


def main() -> int:
    if not HAVE_LAYER_SHELL:
        sys.stderr.write("gtk4-layer-shell unavailable\n")
        return 3
    # Identity. This process is `python3 whispr/overlay.py`, and a bare
    # Gtk.Window has neither a title nor a program name, so anything that asks
    # the client what it is -- a panel matching a surface, a GLib log line --
    # gets the interpreter's name back, which is how the pill could read
    # "Python 3". It is part of Wispr Flow, so it says so. It cannot take the
    # real application id: a second GApplication with that id would activate
    # the running window instead of drawing the pill.
    GLib.set_prgname("wispr-flow")
    GLib.set_application_name("Wispr Flow")
    overlay = Overlay()
    try:
        overlay.loop.run()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
