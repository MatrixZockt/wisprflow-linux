#!/usr/bin/python3
"""Wispr Flow desktop app — GTK4.

The layout mirrors the real Wispr Flow desktop Hub: a warm canvas with a
sidebar (wordmark, plan pill, navigation, plan card) and a white content card
holding Home, Insights, Dictionary, Snippets, Style and Settings.

Runs with the system Python (the one that has PyGObject); the package itself is
stdlib-only, so it does not need to be pip-installed into that interpreter.
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Tool shells and XWayland launches can inherit GDK_BACKEND=x11. A layer-shell
# desktop app must stay on Wayland when a Wayland display exists.
if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("WHISPR_GDK_BACKEND"):
    os.environ["GDK_BACKEND"] = "wayland"

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

import cairo  # noqa: E402  (pycairo ships with PyGObject)
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from whispr import (  # noqa: E402
    audio,
    config,
    flow,
    history as history_mod,
    ipc,
    settings_cmds,
    shortcut as shortcut_mod,
    stt,
    textfmt,
    wispr_api,
)

# Our own application id. It deliberately does not sit in Wispr AI's namespace:
# the desktop file, the window's WM class and the launcher icon all derive from
# it, and an app that claims their id is claiming their identity.
APP_ID = "io.github.matrixzockt.WisprFlow"

CSS = """
/* Figtree is the typeface the real Flow desktop app ships (first family in
   its CSS stack). GTK has no @font-face, so the bundled variable file is
   registered with Pango before this stylesheet is installed. */
window {
    font-family: "Figtree", -apple-system, "Segoe UI", sans-serif;
}

/* The desktop's GTK theme may be dark while the window is light: every
   control the toolkit draws itself (dropdowns, window buttons) takes its
   colour from here, so the base colour has to be set explicitly. */
window {
    background-color: #F4F3F1;
    color: #1A1A1A;
}

headerbar {
    background-color: #F4F3F1;
    background-image: none;
    border: none;
    box-shadow: none;
    min-height: 54px;
    padding: 0 14px;
}
headerbar button {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    border-radius: 9px;
    min-height: 30px;
    min-width: 30px;
    color: #1A1A1A;
}
headerbar button:hover { background-color: rgba(23, 18, 13, 0.06); }
headerbar button:checked { background-color: rgba(23, 18, 13, 0.09); }
/* Flat glyph controls, the way Flow's own titlebar draws them. */
/* Current Adwaita draws these as filled circles; Flow's titlebar is flat. The
   `.circular` class outranks a plain `windowcontrols button`, so it is listed. */
windowcontrols button,
windowcontrols button.circular,
windowcontrols button.image-button,
windowcontrols button.close {
    background-color: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    border-radius: 8px;
    min-width: 32px;
    min-height: 32px;
    padding: 0;
    color: #1A1A1A;
    opacity: 1;
}
windowcontrols button:hover,
windowcontrols button.circular:hover { background-color: rgba(23, 18, 13, 0.07); }
windowcontrols button:active { background-color: rgba(23, 18, 13, 0.12); }
windowcontrols button.close:hover,
windowcontrols button.close.circular:hover { background-color: #C63B36; color: #FFFFFF; }
/* Adwaita draws these with the theme's foreground; pin both the colour and
   the size so they read the same on a light window over a dark desktop. */
windowcontrols image {
    -gtk-icon-size: 14px;
    color: #1A1A1A;
    -gtk-icon-shadow: none;
}
windowcontrols button.close:hover image { color: #FFFFFF; }

/* The same three controls, drawn by the app so both windows match. */
headerbar .window-btn {
    min-width: 30px;
    min-height: 30px;
    padding: 0;
    border-radius: 8px;
    color: #1A1A1A;
}
headerbar .window-btn image { -gtk-icon-size: 13px; color: #1A1A1A; }
headerbar .window-btn:hover { background-color: rgba(23, 18, 13, 0.07); }
headerbar .window-btn:active { background-color: rgba(23, 18, 13, 0.12); }
headerbar .window-btn.window-close:hover { background-color: #C63B36; }
headerbar .window-btn.window-close:hover image { color: #FFFFFF; }

/* The sidebar sits on the window colour; the main pane is the lighter sheet. */
.pane {
    background-color: #FCFCFA;
    border-radius: 14px 0 0 0;
}
.sidebar { background-color: transparent; }
.sidebar-scroll, .sidebar-scroll > viewport { background-color: transparent; }
.sidebar-scroll scrollbar { opacity: 0.5; }
.wordmark {
    font-size: 28px;
    font-weight: 800;
    letter-spacing: -1.3px;
    color: #1A1A1A;
}
.plan-pill {
    background-color: #F1D9FE;
    border: none;
    border-radius: 9px;
    padding: 4px 9px;
    font-size: 12px;
    font-weight: 700;
    color: #1A1A1A;
}
.notif-badge {
    background-color: #E5484D;
    color: #FFFFFF;
    border-radius: 999px;
    font-size: 8px;
    font-weight: 700;
    min-width: 13px;
    min-height: 13px;
    padding: 0 2px;
    margin: 1px;
}
.event-row { padding: 9px 4px; }
.event-time { font-size: 11px; color: #8C8B86; }
.event-text { font-size: 13px; color: #262624; }

/* The bell's popover is its own surface, so `window.dark …` never matches it.
   It carries its own `.dark` class instead, set by the theme toggle. */
.events-popover > contents {
    background-color: #FCFCFB;
    border: 1px solid rgba(23, 18, 13, 0.08);
    border-radius: 16px;
    box-shadow: 0 12px 32px rgba(23, 18, 13, 0.16);
    padding: 4px;
}
.events-popover > arrow { background-color: #FCFCFB; border: 1px solid rgba(23, 18, 13, 0.08); }
.events-popover .list-title,
.events-popover .event-text { color: #1A1A1A; }
.events-popover .list-sub,
.events-popover .event-time { color: #6A6A69; }
.events-popover .sep { background-color: rgba(23, 18, 13, 0.08); }
.events-popover.dark > contents {
    background-color: #232321;
    border-color: rgba(255, 255, 255, 0.10);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
}
.events-popover.dark > arrow { background-color: #232321; border-color: rgba(255, 255, 255, 0.10); }
.events-popover.dark .list-title,
.events-popover.dark .event-text { color: #F1EFEA; }
.events-popover.dark .list-sub,
.events-popover.dark .event-time { color: #A5A39C; }
.events-popover.dark .sep { background-color: rgba(255, 255, 255, 0.08); }

.nav-item {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    border-radius: 11px;
    padding: 0;
    min-height: 43px;
    color: #1A1A1A;
}
.nav-item:hover { background-color: rgba(23, 18, 13, 0.05); }
.nav-item.active { background-color: #EEEBE2; }
.nav-label { font-size: 15px; font-weight: 500; color: #1A1A1A; }
.nav-item.active .nav-label { font-weight: 600; }

.promo {
    background-color: #F9F1FC;
    border: 1px solid #EFE1F7;
    border-radius: 14px;
    padding: 16px;
}
.promo-link {
    font-size: 12px;
    font-weight: 600;
    color: #4A4A46;
}

.promo-title { font-size: 13.5px; font-weight: 700; color: #1A1A1A; }
.promo-body { font-size: 12px; color: #57535C; }

.btn-dark {
    background-color: #1A1A1A;
    background-image: none;
    color: #FCFCFB;
    border: none;
    border-radius: 12px;
    padding: 9px 16px;
    font-size: 14px;
    font-weight: 600;
    box-shadow: none;
}
.btn-dark:hover { background-color: #2E2E2C; }
.btn-soft {
    background-color: #EEEBE3;
    background-image: none;
    color: #1A1A1A;
    border: none;
    border-radius: 12px;
    padding: 9px 16px;
    font-size: 14px;
    font-weight: 600;
    box-shadow: none;
}
.btn-soft:hover { background-color: #E6E2D8; }
.btn-ghost {
    background: transparent;
    background-image: none;
    border: none;
    border-radius: 9px;
    padding: 4px;
    box-shadow: none;
    color: #6A6A69;
}
.btn-ghost:hover { background-color: rgba(23, 18, 13, 0.07); color: #1A1A1A; }

.content-card {
    background-color: #FCFCFB;
    border-radius: 20px;
}
.settings-rail {
    background-color: #F7F6F2;
    border-radius: 16px;
}
.settings-rail .nav-item { min-height: 40px; }
.page-scroll, .page-scroll > viewport { background-color: transparent; }

.page-title {
    font-size: 29px;
    font-weight: 600;
    letter-spacing: -0.7px;
    color: #1A1A1A;
}
.page-sub { font-size: 14px; color: #6A6A69; }
.section-label {
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.2px;
    color: #8C8B86;
}

.state-pill {
    background-color: #EEEBE3;
    background-image: none;
    border: none;
    border-radius: 999px;
    padding: 7px 14px;
    box-shadow: none;
    color: #1A1A1A;
}
.state-pill:hover { background-color: #E4E0D6; }
.state-text { font-size: 13px; font-weight: 500; color: #1A1A1A; }
.state-hint { font-size: 12px; color: #8C8B86; }
.dot { border-radius: 4px; min-width: 8px; min-height: 8px; background-color: #1A5C5C; }
.dot.live { background-color: #C0392B; }
.dot.busy { background-color: #C77C1E; }

/* Locked-Insights card, rebuilt from the Flow bundle's own component and CSS
   module: 24/24/32 padding, 16px radius, a 40px bordered circle holding a
   20px chart-column-big glyph, a 16/24 semibold title, a 14/20 muted line,
   and a blurred three-stat teaser strip clipped by the card. */
/* Token values are inlined: GTK CSS has no custom properties, and declaring
   them invalidated the rest of the stylesheet. #fcfcfb / #f5f4f0 / #eeebe3 /
   #1a1a1a / #71716e are sand-50, sand-500, sand-600, vast-950, vast-600. */
.insights-card {
    background-color: #fcfcfb;
    border: 1px solid #eeebe3;
    border-radius: 16px;
    padding: 24px 24px 32px;
}
/* 38 + the 1px border is the real card's 40px circle: the bundle sets
   box-sizing:border-box, so its width already includes the border. */
.insights-icon {
    background-color: #f5f4f0;
    border: 1px solid #eeebe3;
    border-radius: 999px;
    min-width: 38px;
    min-height: 38px;
}
.insights-title {
    font-size: 16px;
    line-height: 24px;
    font-weight: 600;
    color: #1a1a1a;
}
.insights-sub {
    font-size: 14px;
    line-height: 20px;
    font-weight: 400;
    color: #71716e;
}
/* The teaser is blurred rather than hidden while there is nothing to show, so
   it reads as a preview. Once the history has dictations the same strip is the
   real thing, so the blur comes off with the class. */
.insights-card.insights-locked .insights-stat {
    filter: blur(3.85px);
    opacity: 0.9;
}
.insights-value,
.insights-label {
    font-size: 20px;
    line-height: 28px;
    font-weight: 600;
}
.insights-value { color: #1a1a1a; }
.insights-card.insights-locked .insights-value { opacity: 0.5; }
.insights-label { color: #71716e; }

.tile {
    background-color: #FBFBF9;
    border: 1px solid rgba(26, 26, 26, 0.07);
    border-radius: 14px;
    padding: 20px;
}
.settings-card {
    background-color: #FCFCFB;
    border: 1px solid rgba(26, 26, 26, 0.09);
    border-radius: 18px;
}
.icon-circle {
    background-color: #F1F0EB;
    border-radius: 999px;
    min-width: 52px;
    min-height: 52px;
}

.notetaker-card {
    background-color: #F4F3EF;
    background-image: none;
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 20px;
    box-shadow: none;
}
.notetaker-card:hover { background-color: #EFEEE9; }

/* Miniature Notetaker preview shown in the Home sidebar card. */
.mini {
    background-color: #FFFFFF;
    border: 1px solid rgba(26, 26, 26, 0.10);
    border-radius: 9px;
    padding: 8px 9px;
}
.mini-title { font-size: 9px; font-weight: 700; color: #1A1A1A; }
.mini-text { font-size: 7.5px; color: #6A6A69; }
.mini-chip {
    background-color: #F1F0EB;
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 6.5px;
    font-weight: 600;
    color: #57535C;
}
.mini-avatar {
    background-color: #DCD8CF;
    border-radius: 999px;
    min-width: 22px;
    min-height: 22px;
    border: 1px solid #FFFFFF;
}
.try-button {
    background-color: #FCFCFB;
    background-image: none;
    border: 1px solid rgba(26, 26, 26, 0.14);
    border-radius: 10px;
    padding: 9px 18px;
    font-size: 14px;
    font-weight: 500;
    color: #1A1A1A;
    box-shadow: none;
}
.try-button:hover { background-color: #F5F4F0; }
.tile-value {
    font-size: 38px;
    font-weight: 600;
    letter-spacing: -1px;
    color: #1A1A1A;
}
.tile-label {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.3px;
    color: #8C8B86;
}
.tile-sub { font-size: 12px; color: #6A6A69; }

entry, entry.search {
    background-color: #F5F4F0;
    background-image: none;
    border: 1px solid rgba(23, 18, 13, 0.10);
    border-radius: 12px;
    padding: 8px 12px;
    color: #1A1A1A;
    box-shadow: none;
}
entry:focus-within { border-color: #1A5C5C; background-color: #FCFCFB; }

.shortcut-field {
    background-color: #F5F4F0;
    background-image: none;
    border: 1px solid rgba(23, 18, 13, 0.10);
    border-radius: 11px;
    padding: 7px 14px;
    min-height: 28px;
    min-width: 190px;
    box-shadow: none;
    color: #1A1A1A;
}
.shortcut-field:hover { border-color: rgba(23, 18, 13, 0.24); }
.shortcut-field.capturing { border-color: #1A5C5C; background-color: #EAF2F1; }
.shortcut-value { font-size: 14px; font-weight: 600; color: #1A1A1A; }
.shortcut-field.capturing .shortcut-value { color: #1A5C5C; font-weight: 500; }

/* `dropdown` is the widget's CSS name, not a class: select it by element as
   well, or the button falls back to the desktop theme (white text on white). */
dropdown > button,
.dropdown > button {
    background-color: #F5F4F0;
    background-image: none;
    border: 1px solid rgba(23, 18, 13, 0.10);
    border-radius: 11px;
    padding: 4px 10px 4px 12px;
    min-height: 32px;
    box-shadow: none;
    color: #1A1A1A;
    font-size: 14px;
    font-weight: 600;
}
dropdown > button:hover { background-color: #EFEDE6; }
dropdown > button:focus { box-shadow: none; outline: none; }
dropdown > button label { font-size: 14px; font-weight: 600; color: #1A1A1A; }
dropdown > button > box > image { -gtk-icon-size: 12px; opacity: 0.6; color: #1A1A1A; }
dropdown popover > contents {
    background-color: #FCFCFB;
    border: 1px solid rgba(23, 18, 13, 0.10);
    border-radius: 12px;
    box-shadow: 0 10px 28px rgba(23, 18, 13, 0.16);
    padding: 4px;
}
dropdown popover row { padding: 5px 9px; border-radius: 8px; color: #1A1A1A; }
dropdown popover row:hover { background-color: rgba(23, 18, 13, 0.06); }
dropdown popover row:selected { background-color: rgba(26, 92, 92, 0.12); }

/* Style page category pills. */
.chip {
    background-color: #F1EFE8;
    background-image: none;
    border: 1px solid rgba(23, 18, 13, 0.08);
    border-radius: 999px;
    padding: 6px 15px;
    min-height: 30px;
    box-shadow: none;
    font-size: 13px;
    font-weight: 600;
    color: #1A1A1A;
}
.chip:hover { background-color: #EAE7DE; }
.chip:checked { background-color: #1A1A1A; border-color: #1A1A1A; color: #FCFCFB; }

switch { background-color: rgba(23, 18, 13, 0.22); border-radius: 999px; }
switch:hover { background-color: rgba(23, 18, 13, 0.28); }
switch:checked { background-color: #1A5C5C; }
switch > slider { background-color: #FFFFFF; border-radius: 999px; }

.hist-row {
    border-radius: 10px;
    padding: 12px 10px;
    background-color: transparent;
}
.hist-row:hover { background-color: #F5F4F0; }
.hist-text { font-size: 14px; color: #262624; }

/* A note row is the whole row as a button, so clicking the title opens it. */
.note-row {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    border-radius: 10px;
    padding: 0;
}
.note-row:hover { background-color: #F5F4F0; }
.note-row:active { background-color: #EFEDE7; }
.note-heading {
    font-size: 19px;
    font-weight: 650;
    letter-spacing: -0.2px;
    color: #1A1A1A;
}
.note-back {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    padding: 0;
    min-height: 22px;
    font-size: 13px;
    font-weight: 500;
    color: #6A6A69;
}
.note-back:hover { color: #1A1A1A; }
.nt-tabs {
    background-color: #EFEDE7;
    border-radius: 11px;
    padding: 3px;
}
.nt-tab {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    border-radius: 9px;
    min-height: 28px;
    padding: 4px 16px;
    font-size: 13.5px;
    font-weight: 550;
    color: #71716E;
}
.nt-tab:hover { color: #1A1A1A; }
.nt-tab.active { background-color: #FCFCFB; color: #1A1A1A; }
.nt-pages { margin-top: 2px; }

/* A note, laid out the way the hub opens a meeting: the title, the people on
   the call, then Summary and Transcript as two separate surfaces -- the
   summary is never mixed into the conversation. Colours are the bundle's own
   speaker slots (glow-300, flare-400, pulse-700, chord-500, fathom-500,
   signal-700). */
.note-title {
    font-size: 27px;
    font-weight: 600;
    letter-spacing: -0.6px;
    color: #1A1A1A;
}
.note-meta { font-size: 13px; color: #71716E; }
.nt-person {
    background-color: #FCFCFB;
    border: 1px solid #EEEEE7;
    border-radius: 999px;
    padding: 3px 12px 3px 4px;
}
.nt-avatar {
    border-radius: 999px;
    min-width: 24px;
    min-height: 24px;
}
.nt-avatar label {
    font-size: 10.5px;
    font-weight: 700;
    color: #FFFFFF;
}
.spk-1 { background-color: #FFA946; }
.spk-2 { background-color: #FF6C4C; }
.spk-3 { background-color: #7F1C34; }
.spk-4 { background-color: #965ACE; }
.spk-5 { background-color: #68BDB0; }
.spk-6 { background-color: #C56CB4; }
.nt-person-name { font-size: 13px; font-weight: 550; color: #1A1A1A; }
.nt-surface {
    background-color: #FCFCFB;
    border: 1px solid #EEEEE7;
    border-radius: 16px;
    padding: 22px 26px 26px;
}
.nt-h {
    font-size: 15px;
    font-weight: 650;
    letter-spacing: -0.1px;
    color: #1A1A1A;
}
.nt-p { font-size: 14px; color: #262624; }
.nt-bullet { font-size: 14px; color: #9D9C98; }
.nt-speaker { font-size: 13px; font-weight: 650; color: #1A1A1A; }
.nt-stamp { font-size: 12px; color: #9D9C98; }
.nt-tab-body { padding: 2px 0 0; }
.hist-meta { font-size: 12px; color: #8C8B86; }
.hist-time { font-size: 13px; color: #6A6A69; }

.panel {
    background-color: #FBFBF9;
    border: 1px solid rgba(26, 26, 26, 0.07);
    border-radius: 14px;
    padding: 4px;
}
.greeting { font-size: 20px; font-weight: 600; color: #1A1A1A; letter-spacing: -0.3px; }
.keycap {
    background-color: #FFA946;
    border-radius: 7px;
    padding: 2px 9px;
    font-size: 15px;
    font-weight: 600;
    color: #1A1A1A;
}
.stat-number { font-size: 25px; font-weight: 600; color: #1A1A1A; letter-spacing: -0.6px; }
.stat-unit { font-size: 14px; color: #6A6A69; }
.scratchpad { background-color: transparent; }
.scratchpad text { background-color: transparent; font-size: 15px; color: #262624; }

.sep { background-color: rgba(23, 18, 13, 0.08); min-height: 1px; }

.option {
    background-color: #FCFCFB;
    border: 1px solid rgba(26, 26, 26, 0.09);
    border-radius: 14px;
    padding: 13px 16px;
}
.option:hover { border-color: rgba(23, 18, 13, 0.14); }
.option.active { border-color: #1A5C5C; background-color: #F2F8F7; }
.check {
    border: 1.5px solid rgba(23, 18, 13, 0.34);
    border-radius: 999px;
    min-width: 18px;
    min-height: 18px;
}
.option:hover .check { border-color: rgba(23, 18, 13, 0.5); }
.option.active .check { background-color: #1A5C5C; border-color: #1A5C5C; }

.list-row { padding: 11px 4px; }
.list-title { font-size: 14px; font-weight: 600; color: #1A1A1A; }
.list-sub { font-size: 12px; color: #8C8B86; }

progressbar { min-height: 8px; }
/* Adwaita gives every progress bar a 150px minimum, which kept the Insights
   page — and with it the whole window — from shrinking past ~1100px. */
progressbar.usage-bar, progressbar.usage-bar > trough { min-width: 40px; }
progressbar > trough {
    background-color: #E2DFD6;
    border-radius: 999px;
    min-height: 8px;
}
progressbar > trough > progress {
    background-color: #1A5C5C;
    border-radius: 999px;
    min-height: 8px;
}

levelbar > trough { background-color: #EBEAE4; border-radius: 6px; min-height: 8px; padding: 0; }
levelbar > trough > block.filled { background-color: #1A5C5C; border-radius: 6px; min-height: 8px; }
levelbar > trough > block.empty { background-color: transparent; min-height: 8px; }

.cell { border-radius: 3px; min-width: 13px; min-height: 13px; background-color: #E7E6E0; }
.cell.l1 { background-color: #CBE0DE; }
.cell.l2 { background-color: #7FB8B6; }
.cell.l3 { background-color: #3F8A8A; }
.cell.l4 { background-color: #1A5C5C; }

.empty-title { font-size: 15px; font-weight: 600; color: #2E2E2C; }
.empty-sub { font-size: 13px; color: #8C8B86; }
.empty-hint { font-size: 11px; color: #A3A29C; }

.toast {
    background-color: #1A1A1A;
    color: #FCFCFB;
    border-radius: 12px;
}

/* Sign-in canvas: the whole window before an account is connected. */
.auth-canvas { background-color: #F4F3F1; }
.auth-card {
    background-color: #FCFCFB;
    border: 1px solid rgba(26, 26, 26, 0.06);
    border-radius: 24px;
    padding: 40px 40px 32px 40px;
    box-shadow: 0 18px 40px rgba(23, 18, 13, 0.08), 0 2px 6px rgba(23, 18, 13, 0.04);
}
.auth-wordmark { font-size: 26px; font-weight: 800; letter-spacing: -1.1px; color: #1A1A1A; }
.auth-title { font-size: 27px; font-weight: 600; letter-spacing: -0.7px; color: #1A1A1A; }
.auth-sub { font-size: 14px; color: #6A6A69; }
.auth-status { font-size: 13px; color: #57535C; }
.auth-hint { font-size: 11.5px; color: #8C8B86; }
.auth-primary { min-height: 26px; padding: 12px 18px; font-size: 14.5px; }
.auth-primary.waiting { background-color: #4A4A46; color: #FCFCFB; }
.auth-primary.waiting:hover { background-color: #4A4A46; }
.auth-spinner { color: #8C8B86; }
.auth-link {
    background: transparent;
    background-image: none;
    border: none;
    box-shadow: none;
    padding: 4px 6px;
    font-size: 12px;
    color: #57535C;
}
.auth-link:hover { color: #1A1A1A; background-color: transparent; }
.auth-note { border-top: 1px solid rgba(23, 18, 13, 0.08); padding-top: 24px; }

/* Adwaita draws a floating pill when a scroller hits its end. Nothing else in
   this window bounces, so it reads as a stray chip hovering over the page. */
overshoot, undershoot { background: none; box-shadow: none; }

scrollbar { background: transparent; }
scrollbar slider {
    background-color: rgba(23, 18, 13, 0.16);
    border-radius: 6px;
    min-width: 6px;
    min-height: 24px;
}
scrollbar slider:hover { background-color: rgba(23, 18, 13, 0.26); }

/* ---------------------------------------------------------------- feedback */
/* One language for every control. A control fades its surface over 120ms, one
   step on hover and a second, deeper step while held; nothing jumps between
   states the way a bare theme does. Flow's own controls behave this way, and
   mixing instant and animated ones is what made the window feel piecemeal. */
button {
    transition: background-color 120ms ease-out,
                color 120ms ease-out,
                box-shadow 120ms ease-out,
                opacity 120ms ease-out;
}
button:disabled { opacity: 0.45; }
button:focus-visible { box-shadow: 0 0 0 3px rgba(23, 18, 13, 0.13); }

.btn-dark:active { background-color: #3A3A36; }
.btn-soft:active { background-color: #DBD6C9; }
.btn-ghost:active { background-color: rgba(23, 18, 13, 0.12); }
headerbar button:active { background-color: rgba(23, 18, 13, 0.10); }
.nav-item:active { background-color: rgba(23, 18, 13, 0.09); }
.chip:active { background-color: #E2DED4; }
.state-pill:active { background-color: #DCD7CB; }
.try-button:active { background-color: #EDEBE4; }
.hist-row:active { background-color: #EFEDE7; }
.notetaker-card:active { background-color: #E9E8E2; }
.option:active { border-color: rgba(23, 18, 13, 0.22); }
dropdown > button:active,
dropdown popover row:active { background-color: #E9E6DE; }
.auth-link:active { background-color: rgba(23, 18, 13, 0.05); }
"""

# Applied on top of the light palette when the moon button is used. Every
# surface and text colour that the light sheet sets is overridden here, so the
# window stays a single coherent theme instead of a light app with dark cards.
DARK_CSS = """
window.dark { background-color: #171715; color: #F1EFEA; }
/* The bundle's [data-theme=dark] values: vast-950 background, vast-925 icon
   tile, vast-900 border, vast-50 foreground, vast-400 muted. */
window.dark .insights-card { background-color: #1a1a1a; border-color: #30302f; }
window.dark .insights-icon { background-color: #202020; border-color: #30302f; }
window.dark .insights-title,
window.dark .insights-value { color: #e9e8e1; }
window.dark .insights-sub,
window.dark .insights-label { color: #9d9c98; }
window.dark headerbar { background-color: #171715; }
window.dark headerbar button { color: #F0EEEA; }
window.dark headerbar button:hover { background-color: rgba(255, 255, 255, 0.08); }
window.dark .pane { background-color: #1F1F1D; }
window.dark .wordmark,
window.dark .nav-label,
window.dark .page-title,
window.dark .list-title,
window.dark .empty-title,
window.dark .stat-number,
window.dark .hist-text,
window.dark .tile-value,
window.dark .mini-title,
window.dark .promo-title,
window.dark .event-text,
window.dark .state-text,
window.dark .shortcut-value { color: #F1EFEA; }
window.dark .page-sub,
window.dark .list-sub,
window.dark .empty-sub,
window.dark .empty-hint,
window.dark .hist-meta,
window.dark .hist-time,
window.dark .stat-unit,
window.dark .tile-sub,
window.dark .promo-body,
window.dark .event-time,
window.dark .section-label,
window.dark .mini-text { color: #A5A39C; }
window.dark .sidebar,
window.dark .pane { color: #F1EFEA; }
window.dark .nav-item { color: #F1EFEA; }
window.dark .nav-item:hover { background-color: rgba(255, 255, 255, 0.06); }
window.dark .nav-item.active { background-color: #2E2E2A; }
window.dark .plan-pill { background-color: #3A2C4A; color: #F1EFEA; }
window.dark .promo { background-color: #26212E; border-color: #382C46; }
window.dark .promo-link { color: #C9BFD6; }
/* The two big cards of the Home screen. Their backgrounds were never flipped,
   so dark mode drew white panels and then painted light text on them. */
window.dark .panel,
window.dark .tile {
    background-color: #232321;
    border-color: rgba(255, 255, 255, 0.09);
}
window.dark .option:hover { border-color: rgba(255, 255, 255, 0.20); }
window.dark .option:active { border-color: rgba(255, 255, 255, 0.34); }
window.dark .option,
window.dark .settings-card { background-color: #232321; border-color: rgba(255, 255, 255, 0.09); }
window.dark .option.active { background-color: #1E2C2B; border-color: #7FC7C4; }
window.dark .notetaker-card { background-color: #262624; }
window.dark .notetaker-card:hover { background-color: #2C2C29; }
window.dark .icon-circle,
window.dark .mini-chip,
window.dark .btn-soft { background-color: #2B2B28; color: #F1EFEA; }
window.dark .btn-dark { background-color: #F1EFEA; color: #171715; }
window.dark .try-button { background-color: #232321; border-color: rgba(255, 255, 255, 0.14); color: #F1EFEA; }
window.dark entry { background-color: #232321; border-color: rgba(255, 255, 255, 0.10); color: #F1EFEA; }
window.dark .settings-rail { background-color: #232321; }
window.dark .mini { background-color: #2A2A27; border-color: rgba(255, 255, 255, 0.12); }
window.dark .sep { background-color: rgba(255, 255, 255, 0.08); }
window.dark .state-pill { background-color: #2E2E2A; color: #F1EFEA; }
window.dark .shortcut-field { background-color: #232321; border-color: rgba(255, 255, 255, 0.10); color: #F1EFEA; }
window.dark .dropdown > button,
window.dark dropdown > button {
    background-color: #232321;
    border-color: rgba(255, 255, 255, 0.10);
    color: #F1EFEA;
}
window.dark dropdown > button label { color: #F1EFEA; }
window.dark dropdown > button > box > image { color: #F1EFEA; }
window.dark .dropdown > button label { color: #F1EFEA; }
window.dark .dropdown > button:hover { background-color: #2B2B28; }
window.dark dropdown > button:hover { background-color: #2B2B28; }
window.dark dropdown popover > contents {
    background-color: #232321;
    border-color: rgba(255, 255, 255, 0.10);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5);
}
window.dark dropdown popover row { color: #F1EFEA; }
window.dark dropdown popover row:hover { background-color: rgba(255, 255, 255, 0.06); }
window.dark windowcontrols image { color: #F0EEEA; }
window.dark .chip { background-color: #2B2B28; border-color: rgba(255, 255, 255, 0.10); color: #F1EFEA; }
window.dark .chip:hover { background-color: #333330; }
window.dark .chip:checked { background-color: #F1EFEA; border-color: #F1EFEA; color: #171715; }
window.dark dropdown popover > contents { background-color: #232321; }
window.dark dropdown popover row { color: #F1EFEA; }
window.dark scrollbar slider { background-color: rgba(255, 255, 255, 0.18); }
/* The level colours are more specific than the base cell, so they win here. */
window.dark progressbar > trough { background-color: #2E2E2A; }
window.dark levelbar > trough { background-color: #2E2E2A; }
window.dark .cell { background-color: #2A2A27; }
window.dark .cell.l1 { background-color: #1E3B39; }
window.dark .cell.l2 { background-color: #2F6462; }
window.dark .cell.l3 { background-color: #4E9B98; }
window.dark .cell.l4 { background-color: #7FC7C4; }
window.dark progressbar > trough { background-color: rgba(255, 255, 255, 0.10); }
window.dark progressbar > trough > progress { background-color: #7FC7C4; }
window.dark windowcontrols button,
window.dark windowcontrols button.circular {
    background-color: transparent;
    color: #F0EEEA;
}
window.dark windowcontrols button:hover,
window.dark windowcontrols button.circular:hover { background-color: rgba(255, 255, 255, 0.10); }
window.dark windowcontrols button.close:hover,
window.dark windowcontrols button.close.circular:hover { background-color: #C63B36; color: #FFFFFF; }
window.dark headerbar .window-btn { color: #F0EEEA; }
window.dark headerbar .window-btn image { color: #F0EEEA; }
window.dark headerbar .window-btn:hover { background-color: rgba(255, 255, 255, 0.10); }
window.dark headerbar .window-btn.window-close:hover image { color: #FFFFFF; }
window.dark .events-popover > contents {
    background-color: #232321;
    border-color: rgba(255, 255, 255, 0.10);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
}
window.dark .events-popover > arrow { background-color: #232321; border-color: rgba(255, 255, 255, 0.10); }
window.dark switch { background-color: rgba(255, 255, 255, 0.18); }
window.dark switch:hover { background-color: rgba(255, 255, 255, 0.24); }
window.dark switch:checked { background-color: #3F8A8A; }
window.dark .dot { background-color: #7FC7C4; }
window.dark .dot.live { background-color: #FF6F61; }
window.dark .dot.busy { background-color: #E0A34A; }
window.dark .hist-row:hover { background-color: rgba(255, 255, 255, 0.05); }
window.dark .note-row:hover { background-color: rgba(255, 255, 255, 0.05); }
window.dark .note-row:active { background-color: rgba(255, 255, 255, 0.09); }
window.dark .note-heading { color: #F1EFEA; }
window.dark .note-back { color: #A5A39C; }
window.dark .note-back:hover { color: #F1EFEA; }
window.dark .nt-tabs { background-color: #2A2A27; }
window.dark .nt-tab { color: #A5A39C; }
window.dark .nt-tab:hover { color: #F1EFEA; }
window.dark .nt-tab.active { background-color: #3A3A36; color: #F1EFEA; }
window.dark .note-title { color: #F1EFEA; }
window.dark .note-meta { color: #A5A39C; }
window.dark .nt-person { background-color: #262624; border-color: rgba(255, 255, 255, 0.10); }
window.dark .nt-person-name { color: #F1EFEA; }
window.dark .nt-surface { background-color: #232321; border-color: rgba(255, 255, 255, 0.08); }
window.dark .nt-h,
window.dark .nt-speaker { color: #F1EFEA; }
window.dark .nt-p { color: #D8D6D0; }
window.dark .nt-bullet,
window.dark .nt-stamp { color: #8E8C85; }
window.dark .spk-1 { background-color: #FFC172; }
window.dark .spk-2 { background-color: #FF9380; }
window.dark .spk-3 { background-color: #C4687F; }
window.dark .spk-4 { background-color: #B79AE6; }
window.dark .spk-5 { background-color: #8FD6CA; }
window.dark .spk-6 { background-color: #E093CB; }
window.dark .scratchpad text { color: #EDEBE6; }
window.dark .mini-avatar { background-color: #3A3833; border-color: #2A2A27; }
window.dark .auth-canvas { background-color: #171715; }
window.dark .auth-card {
    background-color: #1F1F1D;
    border-color: rgba(255, 255, 255, 0.09);
    box-shadow: 0 20px 46px rgba(0, 0, 0, 0.45);
}
window.dark .auth-wordmark,
window.dark .auth-title { color: #F1EFEA; }
window.dark .auth-sub,
window.dark .auth-status,
window.dark .auth-link { color: #A5A39C; }
window.dark .auth-hint { color: #8E8C85; }
window.dark .auth-link:hover { color: #F1EFEA; }
window.dark .auth-spinner { color: #A5A39C; }
window.dark .auth-note { border-color: rgba(255, 255, 255, 0.09); }

/* The same feedback, on the dark palette. */
window.dark button:focus-visible { box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.16); }
window.dark .btn-dark:hover { background-color: #FBF9F4; }
window.dark .btn-dark:active { background-color: #E2DFD6; }
window.dark .btn-soft:hover { background-color: #343431; }
window.dark .btn-soft:active { background-color: #3D3D39; }
window.dark .btn-ghost:active { background-color: rgba(255, 255, 255, 0.12); }
window.dark headerbar button:active { background-color: rgba(255, 255, 255, 0.12); }
window.dark .nav-item:active { background-color: rgba(255, 255, 255, 0.10); }
window.dark .chip:active { background-color: #3A3A36; }
window.dark .state-pill:active { background-color: #3A3A36; }
window.dark .try-button:active { background-color: #343431; }
window.dark .hist-row:active { background-color: rgba(255, 255, 255, 0.09); }
window.dark .notetaker-card:active { background-color: #333330; }
window.dark dropdown > button:active,
window.dark dropdown popover row:active { background-color: #343431; }
window.dark .auth-link:active { background-color: rgba(255, 255, 255, 0.08); }
"""


# --------------------------------------------------------------------------- #
# Small widget helpers
# --------------------------------------------------------------------------- #


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


def _emphasis(value: str) -> str:
    """Escape a summary line for Pango and map **bold** / *italic* onto it.

    Flow's summaries are markdown, and arriving as plain text they read as
    literal hashes and stars. Every line is escaped first, so a stray ``<`` in
    a transcript can never be read as markup.
    """
    escaped = html.escape(value)
    escaped = _MD_BOLD.sub(r"<b>\1</b>", escaped)
    return _MD_ITALIC.sub(r"<i>\1</i>", escaped)


def _note_speaker_names(note: "history_mod.Note") -> dict[str, str]:
    """The refined-speaker names stored alongside a note, or an empty map."""
    try:
        data = json.loads(note.speaker_map or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items() if isinstance(value, str)}


# One stored turn: [Name 00:12] what was said -- the shape older notes kept.
_NOTE_LINE = re.compile(r"^\[(?P<prefix>[^\]]*)\]\s*(?P<body>.*)$")
_NOTE_STAMP = re.compile(r"^(?P<name>.*?)(?:\s+(?P<stamp>\d{1,2}:\d{2}(?::\d{2})?))?$")


def _note_turns(note: "history_mod.Note") -> list[dict[str, str]]:
    """A note's transcript as turns, so it can be grouped by speaker.

    New notes store the turns directly. Notes saved before that kept one
    ``[Name 0:12] text`` line per turn, which is read back here instead of
    flattening the conversation into unlabelled paragraphs.
    """
    try:
        data = json.loads(getattr(note, "turns", "[]") or "[]")
    except (TypeError, ValueError):
        data = []
    turns: list[dict[str, str]] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            turns.append(
                {
                    "key": str(item.get("key") or ""),
                    "name": str(item.get("name") or "").strip(),
                    "stamp": str(item.get("stamp") or "").strip(),
                    "text": text,
                }
            )
    if turns:
        return turns

    for raw in str(note.text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _NOTE_LINE.match(line)
        if match is None:
            turns.append({"key": "", "name": "", "stamp": "", "text": line})
            continue
        stamp = _NOTE_STAMP.match(match.group("prefix").strip())
        turns.append(
            {
                "key": "",
                "name": (stamp.group("name") or "").strip() if stamp else "",
                "stamp": (stamp.group("stamp") or "") if stamp else "",
                "text": match.group("body").strip(),
            }
        )
    return turns


def _note_preview(note: "history_mod.Note") -> str:
    """The one-line preview a note row shows: no tokens, no markdown marks.

    The summary is markdown with ``###`` headings and speaker tokens in it, so
    the raw string reads as ``### Test - <@speaker:2> ...`` in the list. This
    resolves the names and turns the marks into plain words.
    """
    raw = (note.summary or note.text).strip()
    if not raw:
        return ""
    text = flow.format_mentions(raw, _note_speaker_names(note))
    parts: list[str] = []
    for raw_line in text.replace("\r\n", "\n").splitlines():
        line = raw_line.strip()
        heading = _MD_HEADING.match(line)
        if heading:
            parts.append(heading.group(2))
            continue
        bullet = _MD_BULLET.match(line)
        if bullet:
            parts.append("\u2022 " + bullet.group(1))
            continue
        if line:
            parts.append(line)
    return "  ".join(parts).strip()


def _initials(name: str) -> str:
    """One glyph per speaker: their initial, or a dot for an unnamed voice."""
    for char in name.strip():
        if char.isalnum():
            return char.upper()
    return "\u2022"


def _speaker_avatar(name: str, slot: int) -> Gtk.Widget:
    circle = _box(Gtk.Orientation.VERTICAL, 0, f"nt-avatar spk-{slot}")
    circle.set_valign(Gtk.Align.CENTER)
    circle.set_halign(Gtk.Align.CENTER)
    label = _label(_initials(name))
    label.set_xalign(0.5)
    label.set_halign(Gtk.Align.CENTER)
    label.set_valign(Gtk.Align.CENTER)
    circle.append(label)
    return circle


def _label(text: str = "", css: str = "", wrap: bool = False, lines: int = 0) -> Gtk.Label:
    widget = Gtk.Label(label=text)
    widget.set_xalign(0.0)
    if css:
        for name in css.split():
            widget.add_css_class(name)
    if wrap:
        widget.set_wrap(True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if lines:
        widget.set_lines(lines)
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    return widget


# File-backed icons cannot follow the CSS colour, so each one has a dark twin
# (name-dark.svg). The list lets the theme toggle repaint them in place.
_SVG_ICONS: list[tuple[Gtk.Image, str]] = []

_FONT_REGISTERED = False


def _register_bundled_font() -> None:
    """Register the bundled Figtree with Pango.

    GTK4 CSS has no @font-face, and the user's font directory is not ours to
    write to, so the variable file the Flow desktop app ships is loaded at
    runtime instead (PangoFc can read a font file directly). Without it the
    stylesheet falls back to the system sans, which is what happened before.
    """
    global _FONT_REGISTERED
    if _FONT_REGISTERED:
        return
    path = ROOT / "assets" / "fonts" / "Figtree-Variable.ttf"
    if not path.exists():
        return
    try:
        gi.require_version("PangoCairo", "1.0")
        from gi.repository import PangoCairo  # noqa: PLC0415  (optional module)

        PangoCairo.FontMap.get_default().add_font_file(str(path))
        _FONT_REGISTERED = True
    except Exception:
        # Pango older than 1.46 cannot load a font file at runtime.
        pass


def _icon(name: str, size: int = 18) -> Gtk.Image:
    if name.endswith(".svg"):
        image = Gtk.Image.new_from_file(str(ROOT / "assets" / name))
        _SVG_ICONS.append((image, name))
    else:
        image = Gtk.Image.new_from_icon_name(name)
    image.set_pixel_size(size)
    return image


def _repaint_icons(dark: bool) -> None:
    for image, name in _SVG_ICONS:
        stem = name[:-4]
        path = ROOT / "assets" / f"{stem}-dark.svg" if dark else ROOT / "assets" / name
        if dark and not path.exists():
            path = ROOT / "assets" / name
        image.set_from_file(str(path))

def _icon_slot(name: str, size: int = 19, box: int = 20) -> Gtk.Box:
    """An icon in a fixed square, so every row's glyph shares one left edge.

    File-backed SVGs keep their own aspect ratio and internal padding (the bar
    chart sits inside an 18px canvas); without a fixed slot the labels of the
    sidebar rows start at slightly different x positions.
    """
    slot = Gtk.Box()
    slot.set_size_request(box, box)
    slot.set_halign(Gtk.Align.CENTER)
    slot.set_valign(Gtk.Align.CENTER)
    image = _icon(name, size)
    # Centred by alignment alone. Marking the image as expanding made the slot
    # claim the leftover width of whatever row held it, which pushed every
    # sidebar label to the right edge.
    image.set_halign(Gtk.Align.CENTER)
    image.set_valign(Gtk.Align.CENTER)
    slot.append(image)
    return slot


def _icon_button(name: str, tooltip: str = "", css: str = "btn-ghost") -> Gtk.Button:
    button = Gtk.Button()
    if css:
        button.add_css_class(css)
    button.set_child(_icon(name, 16))
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def _box(orientation: Gtk.Orientation, spacing: int = 0, css: str = "") -> Gtk.Box:
    box = Gtk.Box(orientation=orientation, spacing=spacing)
    if css:
        for name in css.split():
            box.add_css_class(name)
    return box


def _dot(css: str = "dot") -> Gtk.Box:
    dot = Gtk.Box()
    dot.add_css_class("dot")
    dot.set_valign(Gtk.Align.CENTER)
    for name in css.split():
        if name != "dot":
            dot.add_css_class(name)
    return dot


class ClassicSpinner(Gtk.DrawingArea):
    """loading-ui's "Classic" wheel, drawn inline while a request runs.

    Classic's fade, with eight spokes instead of twelve: at this size the full
    set turns into a starburst. Each spoke fades from full to 15% over a turn,
    so the bright head steps clockwise a spoke at a time. The component runs a
    turn in 1.2 s; this is deliberately a little slower.
    """

    SPIN_SECONDS = 1.5
    SPOKES = 8

    def __init__(self, size: int = 15):
        super().__init__()
        self.set_content_width(size)
        self.set_content_height(size)
        self._phase = 0.0
        self._spinning = False
        self._last = 0.0
        self.set_draw_func(self._draw)
        self.add_tick_callback(self._tick)

    def start(self) -> None:
        self._spinning = True
        self.queue_draw()

    def stop(self) -> None:
        self._spinning = False
        self._last = 0.0
        self.queue_draw()

    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time() / 1_000_000.0
        delta = now - self._last if self._last else 0.0
        self._last = now
        if self._spinning:
            self._phase = (self._phase + delta / self.SPIN_SECONDS) % 1.0
            self.queue_draw()
        return True

    def _draw(self, _area, cr, width: float, height: float) -> None:
        try:
            color = self.get_color()
            rgb = (color.red, color.green, color.blue)
        except Exception:  # noqa: BLE001 - GTK before 4.6 has no get_color
            rgb = (0.55, 0.54, 0.52)
        cx, cy = width / 2.0, height / 2.0
        outer = max(1.0, min(width, height) / 2.0 - 0.5)
        inner = outer * 0.46
        cr.set_line_width(max(1.3, outer * 0.34))
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for i in range(self.SPOKES):
            angle = i * (2 * math.pi / self.SPOKES) - math.pi / 2.0
            fade = (self._phase - i / self.SPOKES) % 1.0
            cr.set_source_rgba(rgb[0], rgb[1], rgb[2], 1.0 - 0.85 * fade)
            cr.move_to(cx + math.cos(angle) * inner, cy + math.sin(angle) * inner)
            cr.line_to(cx + math.cos(angle) * outer, cy + math.sin(angle) * outer)
            cr.stroke()


# --------------------------------------------------------------------------- #
# Window
# --------------------------------------------------------------------------- #


def _window_size() -> tuple[tuple[int, int], tuple[int, int]]:
    """The Hub's default and minimum size, clamped to this monitor.

    A 1400x880 window only fits a 1080p screen at scale 1. On a HiDPI desktop
    the logical workarea is smaller than that, so the window opened wider than
    the screen: its centred sign-in card and the window buttons sat off-screen
    and the layout looked broken as soon as the window was resized.
    """
    default = (1160, 780)
    # The pages themselves now shrink to roughly 830px, so the window should
    # not hold a larger floor than the content needs.
    minimum = (860, 560)
    try:
        display = Gdk.Display.get_default()
        monitor = display.get_monitors().get_item(0) if display is not None else None
        if monitor is None:
            return default, minimum
        area = monitor.get_geometry()
        limit_w = max(720, int(area.width * 0.94))
        limit_h = max(560, int(area.height * 0.90))
        default = (min(default[0], limit_w), min(default[1], limit_h))
        minimum = (min(minimum[0], limit_w), min(minimum[1], limit_h))
    except Exception:
        pass
    return default, minimum


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Wispr Flow")
        size, minimum = _window_size()
        self.set_default_size(*size)
        self.set_size_request(*minimum)

        self._dark = False
        self._dark_provider: Gtk.CssProvider | None = None
        self._events: list[tuple[float, str]] = []
        self._unread = 0
        self._daemon_started = False
        self._status_misses = 0
        self._last_state = ""
        self._quitting = False
        self._history_signature = None
        self._login_busy = False
        self._login_cancel = threading.Event()
        self._login_url = ""
        self._renewing = False
        # A failed renewal waits a minute before another attempt, so a server
        # that is down does not get one request per UI refresh.
        self._renew_next_at = 0.0
        self._toast_text = ""
        self._toast_at = 0.0
        self._loading_settings = False
        self._nav_buttons: dict[str, Gtk.Button] = {}
        self._style_buttons: dict[str, Gtk.Button] = {}
        self._search_text = ""
        self.shortcut_keys = ["KEY_RIGHTCTRL"]
        self._capturing = False
        self._capture_ctrl = None
        self._capture = shortcut_mod.Capture()
        self._note_recorder: audio.Recorder | None = None
        self._note_started = 0.0
        self._note_poll: str = ""
        self._transform_running = False
        self._transform_output = ""
        self._server_lock = threading.Lock()
        self._server_cache: dict[str, object] = {}
        self._server_cache_at = 0.0
        self._server_loading = False
        self._dictionary_items: list[dict] = []
        self._snippet_items: list[dict] = []
        self._seed_local_items()
        self._dict_dirty = False
        self._transform_options: list[dict] = []
        self._transform_suggestions: list[dict] = []
        self._transform_text = ""
        self._style_choice = "default"
        self._cleanup_choice = "light"

        self.toasts = Adw.ToastOverlay()

        body = _box(Gtk.Orientation.HORIZONTAL, 0)
        body.set_vexpand(True)
        body.append(self._build_sidebar())
        body.append(self._build_content())

        self.app_view = Adw.ToolbarView()
        self.app_view.add_top_bar(self._build_titlebar())
        self.app_view.set_content(body)

        self.auth_view = self._build_auth()

        # Signed out, the window is the sign-in canvas and nothing else — the
        # same first screen the Flow desktop app shows.
        self.root = Gtk.Stack()
        self.root.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.root.set_transition_duration(180)
        # Without this the hidden app page sets the window's minimum width while
        # signed out, so the sign-in card floated in a 1000px-wide window.
        self.root.set_hhomogeneous(False)
        self.root.set_vhomogeneous(False)
        self.root.add_named(self.auth_view, "auth")
        self.root.add_named(self.app_view, "app")
        self.toasts.set_child(self.root)
        self.set_content(self.toasts)

        _register_bundled_font()
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        dark = Gtk.CssProvider()
        dark.load_from_data(DARK_CSS.encode())
        self._dark_provider = dark

        self._install_actions(app)
        self._go("home")
        self._load_settings()
        self._refresh_account()
        self._refresh_home_history()
        self._refresh_insights()
        self._refresh_account_data()
        self._ensure_daemon()
        self._sync_gate()
        start_page = os.environ.get("WHISPR_START_PAGE")
        if start_page:
            self._go(start_page)
        try:
            theme = str(config.Config.load().get("ui.theme", "light"))
            if theme == "dark":
                self._toggle_theme()
            elif theme == "system":
                settings = Gtk.Settings.get_default()
                if settings and settings.get_property("gtk-application-prefer-dark-theme"):
                    self._toggle_theme()
        except Exception:
            pass
        GLib.timeout_add(700, self._poll)
        if os.environ.get("WHISPR_DEBUG_LAYOUT"):
            GLib.timeout_add(1500, self._debug_layout)

    # -- chrome ------------------------------------------------------------ #

    def _build_titlebar(self) -> Adw.HeaderBar:
        header = Adw.HeaderBar()
        # The wordmark lives in the sidebar, exactly like the desktop app.
        header.set_title_widget(Gtk.Box())

        # One glyph slot for every titlebar control: the bell carries a 26px
        # badge slot, so the others match it instead of sitting 10px closer.
        toggle = self._header_button("sidebar-show-symbolic", "Toggle sidebar")
        toggle.connect("clicked", self._toggle_sidebar)
        header.pack_start(toggle)

        account = self._header_button("avatar-default-symbolic", "Account")
        account.connect("clicked", lambda *_: self._go("settings"))
        header.pack_start(account)

        self.theme_button = self._header_button(
            "weather-clear-night-symbolic", "Switch to dark mode"
        )
        self.theme_button.connect("clicked", self._toggle_theme)

        self.notif_button = Gtk.Button()
        self.notif_button.set_tooltip_text("Notifications")
        # The badge is anchored to a fixed 26px slot so it always sits on the
        # bell's top-right corner, whatever width the header gives the button.
        bell = Gtk.Box()
        bell.set_size_request(26, 26)
        bell.set_halign(Gtk.Align.CENTER)
        bell.set_valign(Gtk.Align.CENTER)
        bell_image = _icon("preferences-system-notifications-symbolic", 16)
        bell_image.set_halign(Gtk.Align.CENTER)
        bell_image.set_valign(Gtk.Align.CENTER)
        bell.append(bell_image)
        badge_anchor = Gtk.Overlay()
        badge_anchor.set_size_request(26, 26)
        badge_anchor.set_halign(Gtk.Align.CENTER)
        badge_anchor.set_valign(Gtk.Align.CENTER)
        badge_anchor.set_child(bell)
        self.notif_badge = _label("1", "notif-badge")
        self.notif_badge.set_halign(Gtk.Align.END)
        self.notif_badge.set_valign(Gtk.Align.START)
        self.notif_badge.set_margin_top(1)
        self.notif_badge.set_margin_end(1)
        self.notif_badge.set_visible(False)
        badge_anchor.add_overlay(self.notif_badge)
        self.notif_button.set_child(badge_anchor)
        self.notif_button.connect("clicked", self._show_events)

        self.event_popover = Gtk.Popover()
        self.event_popover.add_css_class("events-popover")
        self.event_popover.set_has_arrow(True)
        self.event_popover.set_position(Gtk.PositionType.BOTTOM)
        self.event_popover.set_parent(self.notif_button)
        self.event_list = _box(Gtk.Orientation.VERTICAL, 0)
        self.event_list.set_margin_top(10)
        self.event_list.set_margin_bottom(10)
        self.event_list.set_margin_start(14)
        self.event_list.set_margin_end(14)
        self.event_list.set_size_request(268, -1)
        self.event_popover.set_child(self.event_list)
        self._paint_events()
        header.pack_end(self.notif_button)
        header.pack_end(self.theme_button)
        # Adwaita 1.6 paints its own controls as filled circles. Flow's titlebar
        # is three flat glyphs, so the window buttons are drawn here instead.
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        header.pack_end(self._window_controls())
        return header

    @staticmethod
    def _header_button(icon: str, tooltip: str) -> Gtk.Button:
        button = Gtk.Button()
        button.set_tooltip_text(tooltip)
        button.set_child(_icon_slot(icon, 16, 26))
        return button

    def _window_controls(self) -> Gtk.Box:
        controls = _box(Gtk.Orientation.HORIZONTAL, 2)
        controls.set_margin_start(6)
        minimize = _icon_button("window-minimize-symbolic", "Minimize", "window-btn")
        minimize.connect("clicked", lambda *_: self.minimize())
        maximize = _icon_button("window-maximize-symbolic", "Maximize", "window-btn")
        maximize.connect("clicked", lambda *_: self._toggle_maximize())
        close = _icon_button("window-close-symbolic", "Close", "window-btn window-close")
        close.connect("clicked", lambda *_: self.close())
        controls.append(minimize)
        controls.append(maximize)
        controls.append(close)
        # The signed-out window draws the same three controls, so the glyph is
        # flipped on every copy rather than on one remembered button.
        if not getattr(self, "_max_buttons", None):
            self._max_buttons = []
            self.connect("notify::maximized", self._paint_maximize_button)
        self._max_buttons.append(maximize)
        self.maximize_button = maximize
        return controls

    def _toggle_maximize(self) -> None:
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def _paint_maximize_button(self, *_args) -> None:
        maximized = self.is_maximized()
        for button in getattr(self, "_max_buttons", []):
            child = button.get_child()
            if isinstance(child, Gtk.Image):
                child.set_from_icon_name(
                    "window-restore-symbolic" if maximized else "window-maximize-symbolic"
                )
                button.set_tooltip_text("Restore" if maximized else "Maximize")

    # -- sign in ------------------------------------------------------------ #

    def _build_auth(self) -> Gtk.Widget:
        """The signed-out window: Flow's own login, with no local sign-up.

        There is deliberately no registration form here. The only account that
        works is a real Wispr Flow one, and the handshake is theirs: a device
        code opened on wisprflow.ai and approved in the browser.
        """
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Box())
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        header.pack_end(self._window_controls())
        toolbar.add_top_bar(header)

        canvas = _box(Gtk.Orientation.VERTICAL, 0, "auth-canvas")
        canvas.set_hexpand(True)
        canvas.set_vexpand(True)

        card = _box(Gtk.Orientation.VERTICAL, 0, "auth-card")
        card.set_valign(Gtk.Align.CENTER)

        mark = _box(Gtk.Orientation.HORIZONTAL, 10)
        mark.set_halign(Gtk.Align.CENTER)
        mark.set_margin_bottom(30)
        mark.append(_icon("flow-mark.svg", 28))
        mark.append(_label("Flow", "auth-wordmark"))
        card.append(mark)

        title = _label("Sign in to Flow", "auth-title")
        title.set_halign(Gtk.Align.CENTER)
        card.append(title)

        sub = _label(
            "Use the Wispr Flow account you already dictate with. Your words are "
            "transcribed by your own plan.",
            "auth-sub",
            wrap=True,
        )
        sub.set_halign(Gtk.Align.CENTER)
        sub.set_justify(Gtk.Justification.CENTER)
        sub.set_max_width_chars(46)
        sub.set_margin_top(12)
        sub.set_margin_bottom(30)
        card.append(sub)

        self.auth_button = Gtk.Button(label="Continue in browser")
        self.auth_button.add_css_class("btn-dark")
        self.auth_button.add_css_class("auth-primary")
        self.auth_button.connect("clicked", self._start_login)
        card.append(self.auth_button)

        self.auth_status_box = _box(Gtk.Orientation.HORIZONTAL, 9)
        self.auth_status_box.set_halign(Gtk.Align.CENTER)
        self.auth_status_box.set_margin_top(16)
        self.auth_status_box.set_visible(False)
        self.auth_spinner = ClassicSpinner(15)
        self.auth_spinner.add_css_class("auth-spinner")
        self.auth_spinner.set_valign(Gtk.Align.START)
        self.auth_status_box.append(self.auth_spinner)
        self.auth_status = _label("", "auth-status", wrap=True)
        self.auth_status.set_max_width_chars(38)
        self.auth_status.set_xalign(0.5)
        self.auth_status.set_justify(Gtk.Justification.CENTER)
        self.auth_status_box.append(self.auth_status)
        card.append(self.auth_status_box)

        self.auth_copy = Gtk.Button(label="Copy sign-in link")
        self.auth_copy.add_css_class("btn-soft")
        self.auth_copy.set_halign(Gtk.Align.CENTER)
        self.auth_copy.set_margin_top(10)
        self.auth_copy.set_visible(False)
        self.auth_copy.connect("clicked", self._copy_login_url)
        card.append(self.auth_copy)

        self.auth_cancel = Gtk.Button(label="Cancel")
        self.auth_cancel.add_css_class("auth-link")
        self.auth_cancel.set_halign(Gtk.Align.CENTER)
        self.auth_cancel.set_margin_top(6)
        self.auth_cancel.set_visible(False)
        self.auth_cancel.connect("clicked", self._cancel_login)
        card.append(self.auth_cancel)

        note = _box(Gtk.Orientation.VERTICAL, 8, "auth-note")
        note.set_margin_top(30)
        note.set_margin_start(2)
        note.set_margin_end(2)
        disclaimer = _label(
            "Unofficial Linux client — not affiliated with Wispr AI.",
            "auth-hint",
            wrap=True,
        )
        disclaimer.set_halign(Gtk.Align.CENTER)
        disclaimer.set_justify(Gtk.Justification.CENTER)
        note.append(disclaimer)
        signup = Gtk.Button()
        signup.add_css_class("auth-link")
        signup.set_halign(Gtk.Align.CENTER)
        signup_text = Gtk.Label()
        # Markup only so the destination reads as a link; the whole line is the
        # button, and it opens the official site rather than a local sign-up.
        signup_text.set_markup("No account? Create one at <u>wisprflow.ai</u>")
        signup.set_child(signup_text)
        signup.connect("clicked", lambda *_: self._open_url(wispr_api.WEB_BASE))
        note.append(signup)
        card.append(note)

        # The card fills the sign-in window (Flow's login is a compact window
        # with the card nearly edge to edge) and stops growing on a wide one.
        clamp = Adw.Clamp()
        clamp.set_maximum_size(520)
        clamp.set_tightening_threshold(440)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(20)
        clamp.set_margin_start(20)
        clamp.set_margin_end(20)
        clamp.set_vexpand(True)
        clamp.set_valign(Gtk.Align.CENTER)
        clamp.set_child(card)
        canvas.append(clamp)
        toolbar.set_content(canvas)
        return toolbar

    @staticmethod
    def _needs_account() -> bool:
        """Only the cloud engine dictates through a Flow account."""
        try:
            return str(config.Config.load().get("stt.backend", "wispr")) == "wispr"
        except Exception:
            return True

    def _sync_gate(self) -> None:
        """Show the sign-in canvas unless a usable session is stored."""
        if not self._needs_account():
            self.root.set_visible_child_name("app")
            self._size_for_state(True)
            return
        auth = wispr_api.load_auth()
        if auth is not None and not auth.expired():
            self.root.set_visible_child_name("app")
            self._size_for_state(True)
            return
        if (
            auth is not None
            and auth.refresh_token
            and time.monotonic() >= self._renew_next_at
        ):
            # A stored refresh token renews the session without the browser;
            # keep the app open while that happens instead of showing the
            # sign-in canvas on every start.
            self.root.set_visible_child_name("app")
            self._size_for_state(True)
            self._renew_session_async()
            return
        if auth is not None:
            self._set_auth_status(
                "Your session expired. Sign in again to keep dictating."
            )
        self.root.set_visible_child_name("auth")
        self._size_for_state(False)

    def _renew_session_async(self) -> None:
        """Renew an expired session in the background, like their client does."""
        if self._renewing:
            return
        self._renewing = True

        def run() -> None:
            try:
                wispr_api.ensure_auth()
                error = ""
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            GLib.idle_add(self._renew_session_done, error)

        threading.Thread(target=run, name="wispr-renew", daemon=True).start()

    def _renew_session_done(self, error: str) -> bool:
        self._renewing = False
        if error:
            self._renew_next_at = time.monotonic() + 60.0
        self._refresh_account()
        self._sync_gate()
        if error:
            self._set_auth_status("Your session expired. Sign in again to keep dictating.")
        return False

    def _size_for_state(self, signed_in: bool) -> None:
        """Flow's login is a small window around the card; the hub is not.

        The window floor followed the hub even while signed out, so the card sat
        in the middle of a 1000px-wide window. Size the window to the state,
        once per state, so a size the user picked afterwards is left alone.
        """
        if self.is_maximized() or self.is_fullscreen():
            return
        if getattr(self, "_sized_for", None) == signed_in:
            return
        self._sized_for = signed_in
        size, minimum = _window_size()
        if signed_in:
            self.set_size_request(*minimum)
            self.set_default_size(*size)
        else:
            self.set_size_request(400, 500)
            self.set_default_size(560, 540)

    def _show_auth(self, message: str = "") -> None:
        self.root.set_visible_child_name("auth")
        self._size_for_state(False)
        if not self._login_busy:
            self._set_auth_status(message)

    def _set_auth_status(self, text: str, busy: bool = False) -> None:
        self.auth_status.set_text(text)
        self.auth_status_box.set_visible(bool(text))
        if busy:
            self.auth_spinner.start()
        else:
            self.auth_spinner.stop()

    # -- theme and events --------------------------------------------------- #

    def _toggle_theme(self, _button=None) -> None:
        self._dark = not self._dark
        if self._dark:
            self.add_css_class("dark")
            if self._dark_provider is not None:
                Gtk.StyleContext.add_provider_for_display(
                    Gdk.Display.get_default(),
                    self._dark_provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
                )
            self.theme_button.set_icon_name("weather-clear-symbolic")
            self.theme_button.set_tooltip_text("Switch to light mode")
            _repaint_icons(True)
            self._theme_event_popover(True)
        else:
            self.remove_css_class("dark")
            if self._dark_provider is not None:
                Gtk.StyleContext.remove_provider_for_display(
                    Gdk.Display.get_default(), self._dark_provider
                )
            self.theme_button.set_icon_name("weather-clear-night-symbolic")
            self.theme_button.set_tooltip_text("Switch to dark mode")
            _repaint_icons(False)
            self._theme_event_popover(False)
        try:
            cfg = config.Config.load()
            cfg.set("ui.theme", "dark" if self._dark else "light")
            cfg.save()
        except Exception:
            pass

    def _theme_event_popover(self, dark: bool) -> None:
        """The popover is its own CSS surface, so it can't inherit .dark."""
        popover = getattr(self, "event_popover", None)
        if popover is None:
            return
        if dark:
            popover.add_css_class("dark")
        else:
            popover.remove_css_class("dark")

    def _note_event(self, text: str) -> None:
        self._events.insert(0, (time.time(), str(text)[:120]))
        del self._events[12:]
        self._unread += 1
        self._paint_events()

    def _paint_events(self) -> None:
        if not hasattr(self, "event_list"):
            return
        while (child := self.event_list.get_first_child()) is not None:
            self.event_list.remove(child)
        heading = _label("Notifications", "list-title")
        heading.set_margin_bottom(6)
        self.event_list.append(heading)
        if not self._events:
            empty = _label("Nothing yet. Dictations and errors show up here.", "list-sub", wrap=True)
            empty.set_max_width_chars(32)
            self.event_list.append(empty)
        for stamp, text in self._events[:8]:
            row = _box(Gtk.Orientation.VERTICAL, 2, "event-row")
            # Capped and wrapping: an unwrapped long error made the popover
            # wider than the window, so the message ran off the right edge.
            message = _label(text, "event-text", wrap=True, lines=4)
            message.set_max_width_chars(34)
            row.append(message)
            row.append(
                _label(time.strftime("%H:%M", time.localtime(stamp)), "event-time")
            )
            self.event_list.append(row)
            self.event_list.append(self._separator())
        self.notif_badge.set_visible(self._unread > 0)
        if self._unread:
            self.notif_badge.set_text(str(min(self._unread, 9)))

    def _show_events(self, _button=None) -> None:
        self._unread = 0
        self._paint_events()
        self.event_popover.popup()

    def _toggle_sidebar(self, _button=None) -> None:
        # A manual toggle always wins: stop folding the sidebar on resize, so
        # the next poll does not hide a sidebar the user just asked for.
        self._sidebar_auto = False
        self.sidebar.set_visible(not self.sidebar.get_visible())

    def _build_sidebar(self) -> Gtk.Box:
        self._sidebar_auto = True
        sidebar = _box(Gtk.Orientation.VERTICAL, 0, "sidebar")
        sidebar.set_size_request(262, -1)
        sidebar.set_hexpand(False)
        sidebar.set_halign(Gtk.Align.FILL)
        sidebar.set_margin_start(20)
        sidebar.set_margin_end(16)
        sidebar.set_margin_top(2)
        sidebar.set_margin_bottom(14)
        self.sidebar = sidebar

        brand = _box(Gtk.Orientation.HORIZONTAL, 9)
        brand.set_margin_bottom(30)
        brand.set_margin_start(1)
        brand.append(_icon("flow-mark.svg", 25))
        brand.append(_label("Flow", "wordmark"))
        self.plan_pill = _label("Basic", "plan-pill")
        self.plan_pill.set_valign(Gtk.Align.CENTER)
        self.plan_pill.set_margin_start(4)
        self.plan_pill.set_wrap(True)
        self.plan_pill.set_justify(Gtk.Justification.CENTER)
        self.plan_pill.set_max_width_chars(9)
        brand.append(self.plan_pill)
        sidebar.append(brand)

        nav = _box(Gtk.Orientation.VERTICAL, 2)
        entries = [
            ("home", "view-grid-symbolic", "Home"),
            ("notetaker", "icon-notetaker.svg", "Notetaker"),
            ("insights", "icon-insights.svg", "Insights"),
            ("dictionary", "accessories-dictionary-symbolic", "Dictionary"),
            ("snippets", "insert-text-symbolic", "Snippets"),
            ("style", "icon-style.svg", "Style"),
            ("transforms", "icon-transforms.svg", "Transforms"),
            ("scratchpad", "icon-note.svg", "Scratchpad"),
        ]
        for name, icon, label in entries:
            nav.append(self._make_nav(name, icon, label))
        sidebar.append(nav)

        self.promo_card = self._build_promo()
        sidebar.append(self.promo_card)

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        sidebar.append(spacer)

        footer = _box(Gtk.Orientation.VERTICAL, 2)
        footer.set_margin_top(12)
        invite_team = self._make_link(
            "system-users-symbolic",
            "Invite your team",
            "https://wisprflow.ai",
        )
        invite_friend = self._make_link(
            "package-x-generic-symbolic",
            "Invite a friend",
            "https://wisprflow.ai",
        )
        self.invite_links = [invite_team, invite_friend]
        footer.append(invite_team)
        footer.append(invite_friend)
        footer.append(self._make_nav("settings", "preferences-system-symbolic", "Settings"))
        footer.append(self._make_nav("help", "help-about-symbolic", "Help"))
        sidebar.append(footer)

        # The column is taller than a short window, so scroll it instead of
        # clipping the last rows (Help used to fall off the bottom edge).
        column = Gtk.ScrolledWindow()
        column.add_css_class("sidebar-scroll")
        column.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        column.set_size_request(262, -1)
        column.set_hexpand(False)
        column.set_vexpand(True)
        column.set_child(sidebar)
        self.sidebar = column
        return column

    def _make_link(self, icon: str, label: str, url: str) -> Gtk.Button:
        button = self._nav_row(icon, label)
        button.connect("clicked", lambda *_: self._open_url(url))
        return button

    def _nav_row(self, icon: str, label: str) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("nav-item")
        inner = _box(Gtk.Orientation.HORIZONTAL, 13)
        inner.set_margin_start(14)
        inner.set_margin_end(12)
        inner.append(_icon_slot(icon, 19))
        inner.append(_label(label, "nav-label"))
        button.set_child(inner)
        return button

    def _make_nav(self, name: str, icon: str, label: str) -> Gtk.Button:
        button = self._nav_row(icon, label)
        button.connect("clicked", lambda *_: self._go(name))
        self._nav_buttons[name] = button
        return button

    def _build_promo(self) -> Gtk.Box:
        card = _box(Gtk.Orientation.VERTICAL, 9, "promo")
        self.promo_title = _label("0 words this week", "promo-title", wrap=True)
        self.promo_title.set_max_width_chars(23)
        self.promo_body = _label(
            "Every word you speak, cleaned up and typed wherever you are.",
            "promo-body",
            wrap=True,
        )
        # Caps the sidebar's natural width, otherwise this line stretches it.
        self.promo_body.set_max_width_chars(26)
        self.promo_button = Gtk.Button(label="View insights")
        self.promo_button.add_css_class("btn-dark")
        self.promo_button.set_halign(Gtk.Align.FILL)
        self.promo_button.set_hexpand(True)
        self.promo_button.set_margin_top(4)
        label = self.promo_button.get_child()
        if isinstance(label, Gtk.Label):
            label.set_wrap(True)
            label.set_justify(Gtk.Justification.CENTER)
        self.promo_button.connect("clicked", lambda *_: self._go("insights"))
        self.promo_link = _label("View insights  →", "promo-link")
        self.promo_link.set_visible(False)
        card.append(self.promo_title)
        card.append(self.promo_body)
        card.append(self.promo_link)
        card.append(self.promo_button)
        # In a short window the card collapses to its headline; the whole card
        # then opens Insights, so the shortcut does not disappear with it.
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a: self._go("insights"))
        card.add_controller(click)
        card.set_tooltip_text("Open Insights")
        return card

    def _build_content(self) -> Gtk.Box:
        card = _box(Gtk.Orientation.VERTICAL, 0, "pane")
        card.set_hexpand(True)
        card.set_vexpand(True)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(140)
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        self.stack.add_named(self._build_home(), "home")
        self.stack.add_named(self._build_notetaker(), "notetaker")
        self.stack.add_named(self._build_note_view(), "note")
        self.stack.add_named(self._build_insights(), "insights")
        self.stack.add_named(self._build_dictionary(), "dictionary")
        self.stack.add_named(self._build_snippets(), "snippets")
        self.stack.add_named(self._build_transforms(), "transforms")
        self.stack.add_named(self._build_scratchpad(), "scratchpad")
        self.stack.add_named(self._build_style(), "style")
        self.stack.add_named(self._build_settings(), "settings")
        self.stack.add_named(self._build_help(), "help")
        self.stack.connect("notify::visible-child-name", lambda *_: self._page_changed())

        card.append(self.stack)
        return card

    # -- notetaker ---------------------------------------------------------- #

    def _build_notetaker(self) -> Gtk.Widget:
        """The hub, laid out the way Flow's Notetaker tab is: a recorder, the next
        meetings, then your notes as a list you open a note from.

        """
        scroller, body, header = self._page(
            "Notetaker",
            "Record a meeting or a thought. Wispr Flow transcribes, refines and summarizes it.",
        )
        new_note = Gtk.Button(label="New note")
        new_note.add_css_class("btn-dark")
        new_note.set_valign(Gtk.Align.CENTER)
        new_note.set_tooltip_text("Start a note for an unscheduled meeting")
        new_note.connect("clicked", lambda *_: self._toggle_note())
        header.append(new_note)

        recorder = _box(Gtk.Orientation.VERTICAL, 10, "tile")
        state = _box(Gtk.Orientation.HORIZONTAL, 10)
        self.note_dot = _dot()
        self.note_dot.set_size_request(8, 8)
        self.note_title = _label("Ready to record", "list-title")
        self.note_title.set_hexpand(True)
        self.note_timer = _label("", "stat-unit")
        state.append(self.note_dot)
        state.append(self.note_title)
        state.append(self.note_timer)

        self.note_level = Gtk.LevelBar()
        self.note_level.set_min_value(0.0)
        self.note_level.set_max_value(1.0)
        self.note_level.set_value(0.0)
        self.note_level.set_mode(Gtk.LevelBarMode.CONTINUOUS)
        self.note_level.set_size_request(140, 6)
        self.note_level.set_valign(Gtk.Align.CENTER)
        self.note_level.set_visible(False)
        state.append(self.note_level)

        self.note_button = Gtk.Button(label="Start a note")
        self.note_button.add_css_class("btn-dark")
        self.note_button.set_valign(Gtk.Align.CENTER)
        self.note_button.connect("clicked", lambda *_: self._toggle_note())
        state.append(self.note_button)
        recorder.append(state)

        self.note_detect = _label("", "hist-meta", wrap=True)
        self.note_detect.set_visible(False)
        recorder.append(self.note_detect)

        hint = _label(
            "Audio is uploaded to your Wispr Flow account, where their meeting "
            "pipeline writes the speaker-labelled transcript and the summary.",
            "list-sub",
            wrap=True,
        )
        hint.set_max_width_chars(78)
        recorder.append(hint)
        body.append(recorder)

        body.append(self._section("Upcoming"))
        upcoming = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        empty_row = _box(Gtk.Orientation.HORIZONTAL, 12, "list-row")
        empty_text = _box(Gtk.Orientation.VERTICAL, 3)
        empty_text.set_hexpand(True)
        empty_text.append(_label("No meetings found", "list-title"))
        empty_text.append(
            _label(
                "Connect a calendar and Flow offers to record your scheduled "
                "meetings, with the attendees already on the note.",
                "hist-meta",
                wrap=True,
            )
        )
        empty_row.append(empty_text)
        connect = Gtk.Button(label="Connect calendar")
        connect.add_css_class("btn-soft")
        connect.set_valign(Gtk.Align.CENTER)
        connect.set_tooltip_text("Connecting a calendar happens on your Wispr Flow account")
        connect.connect(
            "clicked",
            lambda *_: self._open_url(
                "https://docs.wisprflow.ai/articles/"
                "9247277218-the-notetaker-hub-your-meetings-in-one-place-beta"
            ),
        )
        empty_row.append(connect)
        upcoming.append(empty_row)
        body.append(upcoming)

        body.append(self._section("Notes"))
        self.notes_box = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        body.append(self.notes_box)
        GLib.timeout_add_seconds(20, self._note_detect_tick)
        return scroller

    def _note_detect_tick(self) -> bool:
        if not hasattr(self, "note_detect"):
            return False
        cfg = config.Config.load()
        if not bool(cfg.get("notetaker.auto_detect", True)):
            self.note_detect.set_visible(False)
            return True
        if self._note_recorder is not None:
            self.note_detect.set_visible(False)
            return True

        def work() -> None:
            app_name = audio.conference_capture()
            GLib.idle_add(self._note_detect_apply, app_name)

        threading.Thread(target=work, name="note-detect", daemon=True).start()
        return True

    def _note_detect_apply(self, app_name: str) -> bool:
        if not hasattr(self, "note_detect"):
            return False
        if app_name and self._note_recorder is None:
            self.note_detect.set_text(
                f"{app_name} is using your microphone — start a note to record the call."
            )
            self.note_detect.set_visible(True)
        else:
            self.note_detect.set_visible(False)
        return False

    def _refresh_notes(self) -> None:
        """The notes list: one row per note, titled and dated the way Flow does."""
        if not hasattr(self, "notes_box"):
            return
        while (child := self.notes_box.get_first_child()) is not None:
            self.notes_box.remove(child)
        try:
            notes = history_mod.History().recent_notes(40)
        except Exception:
            notes = []
        if not notes:
            empty = _label(
                "No notes yet. Start one and speak — Flow writes down what you say.",
                "hist-meta",
                wrap=True,
            )
            empty.set_margin_top(14)
            empty.set_margin_bottom(14)
            empty.set_margin_start(12)
            self.notes_box.append(empty)
            return
        for index, note in enumerate(notes):
            row = Gtk.Button()
            row.add_css_class("note-row")
            inner = _box(Gtk.Orientation.HORIZONTAL, 12, "list-row")
            text = _box(Gtk.Orientation.VERTICAL, 3)
            text.set_hexpand(True)
            text.append(
                _label(
                    note.title or time.strftime("Note %b %-d, %H:%M", time.localtime(note.created_at)),
                    "list-title",
                    lines=1,
                )
            )
            preview = _note_preview(note)
            if preview:
                line = _label(preview, "list-sub", wrap=True, lines=2)
                line.set_max_width_chars(86)
                text.append(line)
            inner.append(text)
            meta = _label(f"{note.when} · {note.duration_label}", "hist-meta")
            meta.set_valign(Gtk.Align.START)
            inner.append(meta)
            row.set_child(inner)
            row.connect("clicked", lambda _b, value=note: self._open_note(value))
            self.notes_box.append(row)
            if index < len(notes) - 1:
                self.notes_box.append(self._separator())
        # Every look at the list is also a chance to pick up notes recorded on
        # another device; the sync itself is rate-limited.
        self._sync_notes_from_account()

    NOTES_SYNC_SECONDS = 120

    def _sync_notes_from_account(self) -> None:
        """Import the account's Notetaker into the local list.

        Recording pushes a meeting up (see `_start_note`), but the account is
        also where notes from the Mac, Windows and web clients live. Their own
        clients read both through `/meetings/sync`; this is the pull half, so a
        note recorded anywhere else shows up here with its summary, speakers
        and turns instead of only in the app that recorded it.
        """
        if not hasattr(self, "notes_box"):
            return
        if wispr_api.load_auth() is None:
            return
        if getattr(self, "_notes_sync_busy", False):
            return
        if time.monotonic() - getattr(self, "_notes_sync_at", 0.0) < self.NOTES_SYNC_SECONDS:
            return
        self._notes_sync_busy = True
        self._notes_sync_at = time.monotonic()

        def work() -> None:
            imported = 0
            try:
                from whispr import flow

                cfg = config.Config.load()
                watermark = str(cfg.get("notetaker.last_sync_time", "0") or "0")
                rows, sync_time = flow.pull_meetings(watermark)
                store = history_mod.History()
                known = {n.meeting_id for n in store.recent_notes(200) if n.meeting_id}
                for row in rows[:25]:
                    meeting_id = str(row.get("id") or "")
                    if not meeting_id:
                        continue
                    if bool(row.get("is_deleted")):
                        store.delete_note_by_meeting(meeting_id)
                        continue
                    if meeting_id in known:
                        continue
                    try:
                        status = flow.meeting_status(meeting_id, "complete")
                    except Exception:  # noqa: BLE001
                        continue
                    text = flow.transcript_text(status)
                    summary = str(status.get("summary") or "").strip()
                    if not text and not summary:
                        continue
                    try:
                        created = float(row.get("created_at") or 0) / 1000.0
                    except (TypeError, ValueError):
                        created = 0.0
                    store.add_note(
                        text,
                        title=str(row.get("title") or ""),
                        duration=float(row.get("recorded_ms") or 0) / 1000.0,
                        meeting_id=meeting_id,
                        summary=summary,
                        status="complete",
                        speaker_map=json.dumps(flow.speaker_names(status)),
                        turns=json.dumps(flow.parsed_turns(status)),
                        created_at=created or None,
                    )
                    imported += 1
                if sync_time and sync_time != watermark:
                    cfg.set("notetaker.last_sync_time", sync_time)
                    cfg.save()
            except Exception:  # noqa: BLE001
                imported = 0
            GLib.idle_add(self._notes_synced, imported)

        threading.Thread(target=work, name="notes-sync", daemon=True).start()

    def _notes_synced(self, imported: int) -> bool:
        self._notes_sync_busy = False
        if imported:
            self._refresh_notes()
            self._toast(f"{imported} note{'s' if imported != 1 else ''} from your account")
        return False

    def _build_note_view(self) -> Gtk.Widget:
        """The page a note opens on: its own surface, not a card in the list."""
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("page-scroll")
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        wrap = _box(Gtk.Orientation.VERTICAL, 0)
        wrap.set_margin_top(28)
        wrap.set_margin_bottom(36)
        wrap.set_margin_start(40)
        wrap.set_margin_end(40)

        body = _box(Gtk.Orientation.VERTICAL, 16)
        body.set_hexpand(True)
        self.note_view_body = body
        # A readable measure rather than the full window width: the hub's note
        # pane is a column, and a 1400px line of 14px text is unreadable. The
        # clamp also keeps this page's minimum width small, so the sidebar is
        # never squeezed to make room for it.
        clamp = Adw.Clamp()
        clamp.set_maximum_size(880)
        clamp.set_tightening_threshold(760)
        clamp.set_hexpand(True)
        clamp.set_halign(Gtk.Align.FILL)
        clamp.set_child(body)
        wrap.append(clamp)
        scroller.set_child(wrap)
        return scroller

    def _open_note(self, note: "history_mod.Note") -> None:
        """A note, laid out the way the hub opens one: title, people, then the
        summary and the conversation as two separate surfaces."""
        body = getattr(self, "note_view_body", None)
        if body is None:
            return
        while (child := body.get_first_child()) is not None:
            body.remove(child)

        # The account's summary carries speaker tokens (<@speaker:2>); resolve
        # them against the names stored with the note before anything renders.
        names = _note_speaker_names(note)
        turns = _note_turns(note)
        summary = flow.format_mentions(note.summary.strip(), names)
        transcript = flow.format_mentions(note.text.strip(), names)
        if not transcript and turns:
            transcript = "\n".join(turn["text"] for turn in turns)
        people: list[str] = []
        for turn in turns:
            if turn["name"] and turn["name"] not in people:
                people.append(turn["name"])
        for value in names.values():
            if value and value not in people:
                people.append(value)

        bar = _box(Gtk.Orientation.HORIZONTAL, 2)
        back = Gtk.Button(label="All notes")
        back.add_css_class("note-back")
        back.set_valign(Gtk.Align.CENTER)
        back.connect("clicked", lambda *_: self._go("notetaker"))
        bar.append(back)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)
        combined = "\n\n".join(part for part in (summary, transcript) if part)
        copy = _icon_button("edit-copy-symbolic", "Copy note")
        copy.connect("clicked", lambda _b, value=combined: self._copy_text(value))
        bar.append(copy)
        remove = _icon_button("user-trash-symbolic", "Delete note")
        remove.connect("clicked", lambda _b, value=note.id: self._delete_note(value))
        bar.append(remove)
        body.append(bar)

        heading = _box(Gtk.Orientation.VERTICAL, 5)
        heading.append(_label(note.title or "Untitled note", "note-title", wrap=True))
        meta = [note.when, note.duration_label]
        if people:
            meta.append(f"{len(people)} speaker" if len(people) == 1 else f"{len(people)} speakers")
        heading.append(_label("  ·  ".join(bit for bit in meta if bit), "note-meta"))
        body.append(heading)

        if people:
            chips = _box(Gtk.Orientation.HORIZONTAL, 8)
            for index, name in enumerate(people):
                chips.append(self._person_chip(name, index % 6 + 1))
            body.append(chips)

        pages = Gtk.Stack()
        pages.add_css_class("nt-pages")
        pages.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        pages.set_transition_duration(120)
        tabs = _box(Gtk.Orientation.HORIZONTAL, 2, "nt-tabs")
        tabs.set_halign(Gtk.Align.START)

        has_summary = bool(summary.strip())
        entries = (
            ("summary", "Summary", self._summary_view(summary)),
            ("transcript", "Transcript", self._transcript_view(turns, transcript)),
        )
        buttons: dict[str, Gtk.ToggleButton] = {}
        for name, label, content in entries:
            button = Gtk.ToggleButton(label=label)
            button.add_css_class("nt-tab")
            button.set_active(False)
            pages.add_named(content, name)
            tabs.append(button)
            buttons[name] = button
        for name, button in buttons.items():
            button.connect("toggled", self._note_tab_changed, name, buttons, pages)
        pick = "summary" if has_summary else "transcript"
        pages.set_visible_child_name(pick)
        body.append(tabs)
        body.append(pages)
        buttons[pick].set_active(True)
        self._go("note")

    def _person_chip(self, name: str, slot: int) -> Gtk.Widget:
        chip = _box(Gtk.Orientation.HORIZONTAL, 8, "nt-person")
        chip.set_valign(Gtk.Align.CENTER)
        chip.append(_speaker_avatar(name, slot))
        chip.append(_label(name, "nt-person-name"))
        return chip

    def _summary_view(self, summary: str) -> Gtk.Widget:
        """The summary on its own card: headings, bullets and paragraphs."""
        card = _box(Gtk.Orientation.VERTICAL, 0, "nt-surface")
        card.set_hexpand(True)
        if not summary.strip():
            card.append(_label("Flow is still writing the summary.", "hist-meta", wrap=True))
            return card
        first = True
        for raw in summary.replace("\r\n", "\n").splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            heading = _MD_HEADING.match(line)
            if heading:
                row = _label("", "nt-h", wrap=True)
                row.set_markup(_emphasis(heading.group(2)))
                if not first:
                    row.set_margin_top(20)
                card.append(row)
                first = False
                continue
            bullet = _MD_BULLET.match(line)
            if bullet:
                card.append(self._bullet(bullet.group(1)))
                first = False
                continue
            para = _label("", "nt-p", wrap=True)
            para.set_markup(_emphasis(line))
            para.set_margin_top(0 if first else 9)
            para.set_halign(Gtk.Align.START)
            para.set_max_width_chars(96)
            para.set_selectable(True)
            card.append(para)
            first = False
        return card

    def _bullet(self, text: str) -> Gtk.Widget:
        row = _box(Gtk.Orientation.HORIZONTAL, 8)
        row.set_margin_top(6)
        dot = _label("\u2022", "nt-bullet")
        dot.set_valign(Gtk.Align.START)
        row.append(dot)
        body = _label("", "nt-p", wrap=True)
        body.set_markup(_emphasis(text))
        body.set_hexpand(True)
        body.set_max_width_chars(94)
        body.set_selectable(True)
        row.append(body)
        return row

    def _transcript_view(
        self, turns: list[dict[str, str]], transcript: str
    ) -> Gtk.Widget:
        """The conversation on its own card: a coloured initial, a name, the
        time, then what was said. Consecutive turns by one voice stay grouped."""
        card = _box(Gtk.Orientation.VERTICAL, 0, "nt-surface")
        card.set_hexpand(True)
        if not turns:
            if not transcript.strip():
                card.append(
                    _label(
                        "The transcript lands here when the meeting finishes.",
                        "hist-meta",
                        wrap=True,
                    )
                )
                return card
            plain = _label(transcript.strip(), "nt-p", wrap=True)
            plain.set_selectable(True)
            card.append(plain)
            return card

        slots: dict[str, int] = {}
        last_key = None
        for index, turn in enumerate(turns):
            key = turn["key"] or turn["name"] or f"line-{index}"
            if key not in slots:
                slots[key] = len(slots) % 6 + 1
            starts = key != last_key
            row = _box(Gtk.Orientation.VERTICAL, 3)
            row.set_margin_top(0 if index == 0 else (16 if starts else 4))
            if starts:
                head = _box(Gtk.Orientation.HORIZONTAL, 9)
                head.append(_speaker_avatar(turn["name"], slots[key]))
                head.append(_label(turn["name"] or "Speaker", "nt-speaker"))
                spacer = Gtk.Box()
                spacer.set_hexpand(True)
                head.append(spacer)
                if turn["stamp"]:
                    stamp = _label(turn["stamp"], "nt-stamp")
                    stamp.set_valign(Gtk.Align.CENTER)
                    head.append(stamp)
                row.append(head)
            line = _label(turn["text"], "nt-p", wrap=True)
            line.set_margin_start(33)
            line.set_halign(Gtk.Align.START)
            line.set_max_width_chars(92)
            line.set_selectable(True)
            row.append(line)
            card.append(row)
            last_key = key
        return card

    @staticmethod
    def _note_tab_changed(
        button: Gtk.ToggleButton,
        name: str,
        buttons: dict,
        pages: Gtk.Stack,
    ) -> None:
        """Two tabs that behave like a segmented control, not two checkboxes."""
        if button.get_active():
            for other, other_button in buttons.items():
                if other != name:
                    other_button.set_active(False)
            pages.set_visible_child_name(name)
        elif not any(b.get_active() for b in buttons.values()):
            button.set_active(True)

    def _toggle_note(self) -> None:
        if self._note_recorder is not None:
            self._stop_note()
        else:
            self._start_note()

    def _start_note(self) -> None:
        try:
            cfg = config.Config.load()
            recorder = audio.Recorder(
                cfg, system_audio=bool(cfg.get("notetaker.system_audio", True))
            )
            recorder.start(on_level=self._note_level_changed)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not start recording: {exc}")
            return
        self._note_recorder = recorder
        self._note_started = time.monotonic()
        self._note_started_wall = time.time()
        self.note_dot.set_css_classes(["dot", "live"])
        self.note_title.set_text("Recording")
        self.note_level.set_visible(True)
        self.note_button.set_label("Stop recording")
        self.note_detect.set_visible(False)
        self._note_tick()
        GLib.timeout_add(1000, self._note_tick)

    def _stop_note(self) -> None:
        recorder = self._note_recorder
        if recorder is None:
            return
        self._note_recorder = None
        self.note_dot.set_css_classes(["dot", "busy"])
        self.note_title.set_text("Uploading to Wispr Flow")
        self.note_button.set_sensitive(False)
        self.note_level.set_value(0.0)
        self.note_level.set_visible(False)
        self.note_timer.set_text("")
        started = getattr(self, "_note_started_wall", time.time())

        def work() -> None:
            try:
                # Absolute on purpose: the app runs as a script (whispr app),
                # so a relative import has no package to resolve against.
                from whispr import flow

                recording = recorder.stop()
                if recording.duration < 1.0:
                    GLib.idle_add(self._note_failed, "That note was too short.")
                    return
                ended = time.time()
                title = time.strftime("Note %b %-d, %H:%M", time.localtime(started))
                meeting_id = flow.create_meeting(
                    started,
                    ended,
                    title=title,
                    recorded_ms=int(recording.duration * 1000),
                )
                GLib.idle_add(self._note_stage, "Transcribing on Wispr Flow")
                flow.upload_meeting_audio(meeting_id, recording.wav)

                def progress(status: dict) -> None:
                    label = (
                        "Summarizing on Wispr Flow"
                        if status.get("transcript_ready")
                        else "Transcribing on Wispr Flow"
                    )
                    GLib.idle_add(self._note_stage, label)

                status = flow.wait_for_note(meeting_id, progress=progress)
                names = flow.speaker_names(status)
                text = flow.transcript_text(status)
                summary = str(status.get("summary") or "").strip()
                if not text and not summary:
                    GLib.idle_add(self._note_failed, "Wispr Flow returned an empty note.")
                    return
                history_mod.History().add_note(
                    text,
                    title=title,
                    duration=recording.duration,
                    meeting_id=meeting_id,
                    summary=summary,
                    status="complete",
                    speaker_map=json.dumps(names),
                    turns=json.dumps(flow.parsed_turns(status)),
                )
                GLib.idle_add(self._note_done, title)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._note_failed, str(exc))

        threading.Thread(target=work, name="notetaker", daemon=True).start()

    def _note_stage(self, text: str) -> bool:
        self.note_title.set_text(str(text))
        return False

    def _note_level_changed(self, level: float) -> None:
        GLib.idle_add(self._note_level_apply, float(level))

    def _note_level_apply(self, level: float) -> bool:
        self.note_level.set_value(max(0.0, min(1.0, level)))
        return False

    def _note_tick(self) -> bool:
        if self._note_recorder is None:
            return False
        elapsed = int(time.monotonic() - self._note_started)
        self.note_timer.set_text(f"{elapsed // 60}:{elapsed % 60:02d}")
        return True

    def _note_done(self, title: str) -> bool:
        self.note_dot.set_css_classes(["dot"])
        self.note_title.set_text("Saved")
        self.note_button.set_label("Start a note")
        self.note_button.set_sensitive(True)
        self._refresh_notes()
        self._note_event(f"Note saved: {title}")
        self._toast("Note saved")
        return False

    def _note_failed(self, message: str) -> bool:
        self.note_dot.set_css_classes(["dot", "busy"])
        self.note_title.set_text("Could not transcribe")
        self.note_button.set_label("Start a note")
        self.note_button.set_sensitive(True)
        self._note_event(f"Notetaker: {message}")
        self._toast(message[:120])
        return False

    def _delete_note(self, note_id: int) -> None:
        try:
            history_mod.History().delete_note(note_id)
        except Exception as exc:  # noqa: BLE001
            self._toast(str(exc))
            return
        self._go("notetaker")
        self._refresh_notes()
        self._toast("Note deleted")

    # -- page scaffolding -------------------------------------------------- #

    def _page(self, title: str, subtitle: str = "") -> tuple[Gtk.Widget, Gtk.Box, Gtk.Box]:
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("page-scroll")
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        wrap = _box(Gtk.Orientation.VERTICAL, 20)
        wrap.set_margin_top(34)
        wrap.set_margin_bottom(36)
        wrap.set_margin_start(40)
        wrap.set_margin_end(40)

        header = _box(Gtk.Orientation.HORIZONTAL, 12)
        titles = _box(Gtk.Orientation.VERTICAL, 4)
        titles.set_hexpand(True)
        titles.append(_label(title, "page-title"))
        if subtitle:
            titles.append(_label(subtitle, "page-sub", wrap=True))
        header.append(titles)

        body = _box(Gtk.Orientation.VERTICAL, 16)
        wrap.append(header)
        wrap.append(body)
        scroller.set_child(wrap)
        return scroller, body, header

    def _page_title(self, text: str, subtitle: str = "") -> Gtk.Box:
        titles = _box(Gtk.Orientation.VERTICAL, 4)
        titles.append(_label(text, "page-title"))
        if subtitle:
            titles.append(_label(subtitle, "page-sub", wrap=True))
        return titles

    def _tile(self, value: str, label: str) -> Gtk.Box:
        tile = _box(Gtk.Orientation.VERTICAL, 7, "tile")
        tile.set_hexpand(True)
        tile.append(_label(value, "tile-value"))
        tile.append(_label(label.upper(), "tile-label"))
        return tile

    def _section(self, text: str) -> Gtk.Label:
        label = _label(text.upper(), "section-label")
        label.set_margin_bottom(2)
        return label

    # -- home -------------------------------------------------------------- #

    def _build_home(self) -> Gtk.Widget:
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("page-scroll")
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        wrap = _box(Gtk.Orientation.VERTICAL, 30)
        wrap.set_margin_top(46)
        wrap.set_margin_bottom(30)
        wrap.set_margin_start(44)
        wrap.set_margin_end(44)

        top = _box(Gtk.Orientation.HORIZONTAL, 12)
        self.greeting = _label("Welcome", "page-title")
        self.greeting.set_hexpand(True)
        top.append(self.greeting)
        self.keycap_box = _box(Gtk.Orientation.HORIZONTAL, 6)
        self.keycap_box.set_valign(Gtk.Align.CENTER)
        self.keycap_box.set_visible(False)
        top.append(self.keycap_box)

        self.state_button = Gtk.Button()
        self.state_button.add_css_class("state-pill")
        self.state_button.set_valign(Gtk.Align.CENTER)
        pill = _box(Gtk.Orientation.HORIZONTAL, 9)
        self.state_dot = _dot()
        self.state_dot.set_size_request(8, 8)
        self.state_label = _label("Ready", "state-text")
        self.state_hint = _label("", "state-hint")
        pill.append(self.state_dot)
        pill.append(self.state_label)
        pill.append(self.state_hint)
        self.state_button.set_child(pill)
        self.state_button.set_tooltip_text("Start or stop dictation")
        self.state_button.connect("clicked", self._toggle)
        # The real window has no idle chrome; only show it while dictating.
        self.state_button.set_visible(False)
        top.append(self.state_button)
        wrap.append(top)

        columns = _box(Gtk.Orientation.HORIZONTAL, 30)
        columns.set_vexpand(True)
        self.home_columns = columns

        left = _box(Gtk.Orientation.VERTICAL, 0)
        left.set_hexpand(True)
        left.set_vexpand(True)
        self.home_left = left
        self.history_box = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        self.history_box.set_vexpand(True)
        left.append(self.history_box)
        columns.append(left)

        right = _box(Gtk.Orientation.VERTICAL, 22)
        right.set_size_request(280, -1)
        right.set_hexpand(False)
        right.set_halign(Gtk.Align.FILL)

        # Mirrors the real locked card: 40px bordered circle, centred copy, then
        # a blurred teaser strip of three stats. The card clips the strip, which
        # is what makes it read as a preview rather than as real data.
        insights = _box(Gtk.Orientation.VERTICAL, 16, "insights-card")
        insights.add_css_class("insights-locked")
        self.insights_card = insights
        # Natural height, not the whole column: the real card is content-sized.
        insights.set_valign(Gtk.Align.START)
        # The teaser strip is wider than the rail; the real card clips it.
        insights.set_overflow(Gtk.Overflow.HIDDEN)
        circle = _box(Gtk.Orientation.VERTICAL, 0, "insights-icon")
        circle.set_halign(Gtk.Align.CENTER)
        circle.set_valign(Gtk.Align.CENTER)
        # The glyph goes in directly rather than through _icon_slot. It has to
        # expand to claim the tile's spare space: a vertical Gtk.Box packs its
        # children along the main axis and ignores valign, so without vexpand
        # the 20px glyph sat flush against the top of the circle.
        glyph = _icon("icon-insights.svg", 20)
        glyph.set_hexpand(True)
        glyph.set_vexpand(True)
        glyph.set_halign(Gtk.Align.CENTER)
        glyph.set_valign(Gtk.Align.CENTER)
        circle.append(glyph)
        insights.append(circle)

        copy = _box(Gtk.Orientation.VERTICAL, 0, "insights-copy")
        title = _label("Your Insights", "insights-title")
        title.set_halign(Gtk.Align.CENTER)
        self.insights_title = title
        copy.append(title)
        sub = _label("Try dictation to unlock", "insights-sub")
        sub.set_halign(Gtk.Align.CENTER)
        self.insights_sub = sub
        copy.append(sub)
        insights.append(copy)

        # An outer clip sized to the content column, so the wider strip is cut
        # at the card's padding edge instead of spilling past it.
        preview_clip = _box(Gtk.Orientation.HORIZONTAL, 0, "insights-preview")
        preview_clip.set_size_request(-1, 28)
        preview_clip.set_overflow(Gtk.Overflow.HIDDEN)
        self.insights_clip = preview_clip
        preview = _box(Gtk.Orientation.HORIZONTAL, 12)
        self.insights_preview = preview
        preview.set_halign(Gtk.Align.START)
        preview.set_valign(Gtk.Align.START)
        self.home_words = self._teaser_stat("134", "total words")
        self.home_count = self._teaser_stat("234", "wpm")
        self.home_pace = self._teaser_stat("234", "day streak")
        self.home_streak = None
        for line in (self.home_words, self.home_count, self.home_pace):
            preview.append(line)
        preview_clip.append(preview)
        insights.append(preview_clip)
        right.append(insights)

        # The real locked card stops at the teaser; the signed-in account is
        # shown by the hub elsewhere, so it sits under the card here.
        account = _box(Gtk.Orientation.VERTICAL, 2)
        self.home_account = _label("Wispr Flow", "empty-hint", wrap=True)
        self.home_account.set_max_width_chars(30)
        self.home_account.set_halign(Gtk.Align.CENTER)
        account.append(self.home_account)
        right.append(account)

        notetaker = Gtk.Button()
        notetaker.add_css_class("notetaker-card")
        ntk = _box(Gtk.Orientation.VERTICAL, 11)
        ntk.set_hexpand(True)
        mini = _box(Gtk.Orientation.VERTICAL, 5, "mini")
        head = _box(Gtk.Orientation.HORIZONTAL, 6)
        head.append(_label("Product Meeting", "mini-title"))
        clock = _label("9:41", "mini-text")
        clock.set_hexpand(True)
        clock.set_xalign(1.0)
        head.append(clock)
        mini.append(head)
        chips = _box(Gtk.Orientation.HORIZONTAL, 4)
        for chip in ("Transcript", "Summary"):
            chips.append(_label(chip, "mini-chip"))
        mini.append(chips)
        for line in (
            "Notes from the weekly product sync.",
            "Decisions and action items, captured.",
        ):
            mini.append(_label(line, "mini-text", wrap=True, lines=1))
        avatars = _box(Gtk.Orientation.HORIZONTAL, 2)
        avatars.set_halign(Gtk.Align.END)
        avatars.set_margin_top(2)
        for _ in range(2):
            avatar = Gtk.Box()
            avatar.add_css_class("mini-avatar")
            avatar.set_size_request(22, 22)
            avatars.append(avatar)
        mini.append(avatars)
        ntk.append(mini)
        ntk_title = _label("Try Notetaker", "list-title")
        ntk_title.set_margin_top(4)
        ntk.append(ntk_title)
        ntk_body = _label(
            "Never miss a detail — accurate transcripts and summaries for every meeting.",
            "list-sub",
            wrap=True,
        )
        ntk_body.set_max_width_chars(30)
        ntk.append(ntk_body)
        notetaker.set_child(ntk)
        notetaker.connect("clicked", lambda *_: self._go("notetaker"))
        right.append(notetaker)

        self.home_right = right
        columns.append(right)
        wrap.append(columns)
        scroller.set_child(wrap)
        self.home_scroll = scroller
        return scroller

    HOME_COLUMNS_MIN = 720

    def _fit_home_columns(self) -> None:
        """Stack the insights rail under the transcript list when it won't fit.

        Side by side the two columns need roughly 620px; a tiled or narrow
        window has less, and GTK then allocates past the window edge and clips
        the rail instead of reflowing it. The window's width is not a property,
        so there is no resize signal to hook: this rides on the poll tick.
        """
        scroller = getattr(self, "home_scroll", None)
        columns = getattr(self, "home_columns", None)
        if scroller is None or columns is None:
            return
        width = scroller.get_width()
        if width <= 0:
            return
        stacked = width < self.HOME_COLUMNS_MIN
        if stacked == (columns.get_orientation() == Gtk.Orientation.VERTICAL):
            return
        if stacked:
            columns.set_spacing(22)
            columns.set_orientation(Gtk.Orientation.VERTICAL)
            columns.set_vexpand(False)
            self.home_left.set_vexpand(False)
            self.history_box.set_vexpand(False)
            self.home_right.set_size_request(-1, -1)
            self.home_right.set_valign(Gtk.Align.START)
        else:
            columns.set_spacing(30)
            columns.set_orientation(Gtk.Orientation.HORIZONTAL)
            columns.set_vexpand(True)
            self.home_left.set_vexpand(True)
            self.history_box.set_vexpand(True)
            self.home_right.set_size_request(280, -1)
            self.home_right.set_valign(Gtk.Align.FILL)

    def _stat_line(self, value: str, unit: str) -> Gtk.Box:
        row = _box(Gtk.Orientation.HORIZONTAL, 7)
        number = _label(value, "stat-number")
        row.append(number)
        word = _label(unit, "stat-unit")
        word.set_valign(Gtk.Align.END)
        word.set_margin_bottom(3)
        row.append(word)
        return row

    def _teaser_stat(self, value: str, unit: str) -> Gtk.Box:
        """One blurred stat of the locked-Insights preview strip.

        The first child is the number so the refresh path can update it the
        same way it updates the readable rows.
        """
        row = _box(Gtk.Orientation.HORIZONTAL, 8, "insights-stat")
        row.append(_label(value, "insights-value"))
        label = _label(unit, "insights-label")
        label.set_valign(Gtk.Align.END)
        row.append(label)
        return row

    def _paint_keycaps(self) -> None:
        if not hasattr(self, "keycap_box"):
            return
        while (child := self.keycap_box.get_first_child()) is not None:
            self.keycap_box.remove(child)
        for part in shortcut_mod.pretty(self.shortcut_keys).split(" + "):
            if part:
                self.keycap_box.append(_label(part, "keycap"))

    def _search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text().strip()
        self._history_signature = None
        self._refresh_home_history()

    def _refresh_home_history(self) -> None:
        try:
            store = history_mod.History()
            entries = store.recent(160)
            stats = store.stats()
        except Exception:
            entries, stats = [], {"count": 0, "seconds": 0, "words": 0}
        self._update_home_stats(stats)

        signature = tuple((e.id, e.text) for e in entries)
        if signature == self._history_signature:
            return
        self._history_signature = signature

        while (child := self.history_box.get_first_child()) is not None:
            self.history_box.remove(child)

        if not entries:
            self.history_box.append(self._empty_state())
            return

        current_day = None
        for entry in entries:
            day = time.strftime("%Y-%m-%d", time.localtime(entry.created_at))
            if day != current_day:
                current_day = day
                header = _box(Gtk.Orientation.HORIZONTAL, 0)
                header.set_margin_start(12)
                header.set_margin_top(10)
                header.set_margin_bottom(4)
                header.append(_label(self._day_label(day).upper(), "section-label"))
                self.history_box.append(header)
            else:
                self.history_box.append(self._separator())
            self.history_box.append(self._history_row(entry))

    def _day_label(self, day: str) -> str:
        today = time.strftime("%Y-%m-%d")
        yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        if day == today:
            return "Today"
        if day == yesterday:
            return "Yesterday"
        try:
            return time.strftime("%A, %b %-d", time.strptime(day, "%Y-%m-%d"))
        except ValueError:
            return day

    def _history_row(self, entry: history_mod.Entry) -> Gtk.Box:
        row = _box(Gtk.Orientation.HORIZONTAL, 12, "hist-row")

        stamp = _label(time.strftime("%H:%M", time.localtime(entry.created_at)), "hist-time")
        stamp.set_size_request(52, -1)
        stamp.set_valign(Gtk.Align.START)
        row.append(stamp)

        text = _label(entry.text, "hist-text", wrap=True, lines=3)
        text.set_hexpand(True)
        text.set_max_width_chars(20)
        row.append(text)

        copy = _icon_button("edit-copy-symbolic", "Copy")
        copy.set_valign(Gtk.Align.CENTER)
        copy.set_visible(False)
        copy.connect("clicked", lambda _b, value=entry.text: self._copy_text(value))
        row.append(copy)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: copy.set_visible(True))
        motion.connect("leave", lambda *_: copy.set_visible(False))
        row.add_controller(motion)

        click = Gtk.GestureClick()
        click.connect(
            "released",
            lambda _g, _n, _x, _y, value=entry.text: self._copy_text(value),
        )
        row.add_controller(click)
        return row

    def _empty_state(self) -> Gtk.Box:
        wrap = _box(Gtk.Orientation.VERTICAL, 10)
        wrap.set_valign(Gtk.Align.CENTER)
        wrap.set_halign(Gtk.Align.CENTER)
        wrap.set_vexpand(True)
        wrap.set_margin_top(40)
        wrap.set_margin_bottom(40)

        icon = _icon("audio-input-microphone-symbolic", 22)
        icon.set_halign(Gtk.Align.CENTER)
        wrap.append(icon)

        title = _label("No dictations yet", "empty-title")
        title.set_halign(Gtk.Align.CENTER)
        wrap.append(title)

        sub = _label(
            "Tap to get started — just speak, your words appear where the cursor is.",
            "empty-sub",
            wrap=True,
        )
        sub.set_halign(Gtk.Align.CENTER)
        sub.set_justify(Gtk.Justification.CENTER)
        sub.set_max_width_chars(52)
        wrap.append(sub)

        button = Gtk.Button(label="Try dictating")
        button.add_css_class("try-button")
        button.set_halign(Gtk.Align.CENTER)
        button.set_margin_top(6)
        button.connect("clicked", self._toggle)
        wrap.append(button)
        return wrap

    def _update_home_stats(self, stats: dict, daily: dict | None = None) -> None:
        ins = self._server_insights()
        if ins:
            words = int(ins.get("desktop_total_words") or ins.get("total_words") or 0)
            usage = ins.get("desktop_usage") or []
            count = sum(
                int(item.get("dictation_count") or 0)
                for item in usage
                if isinstance(item, dict)
            )
            pace = int(round(float(ins.get("words_per_minute") or 0)))
            streak = int(ins.get("current_streak") or 0)
        else:
            words = int(stats.get("words") or 0)
            count = int(stats.get("count") or 0)
            seconds = float(stats.get("seconds") or 0)
            pace = int(round(words / (seconds / 60.0))) if seconds > 5 else 0
            try:
                streak = history_mod.History().streak()
            except Exception:
                streak = 0
        # The strip carries three numbers: total words, average wpm and day
        # streak. With any dictation behind it they are real, so the card stops
        # pretending to be a locked preview and drops the "unlock" line.
        self._set_insights_locked(count <= 0)
        self.home_words.get_first_child().set_text(f"{words:,}")
        self.home_count.get_first_child().set_text(f"{pace:,}" if pace else "—")
        self.home_pace.get_first_child().set_text(f"{streak:,}")
        self._refresh_promo()
        self._paint_keycaps()
        auth = wispr_api.load_auth()
        if auth is not None:
            plan = (auth.plan or "Basic").strip()
            self.home_account.set_text(f"{auth.email or 'signed in'} · {plan}")
        else:
            self.home_account.set_text("Not signed in yet.")
        name = (auth.name if auth is not None else "") or ""
        first = name.split()[0] if name.split() else ""
        self.greeting.set_text(f"Welcome, {first}" if first else "Welcome")
        self._refresh_account()

    def _set_insights_locked(self, locked: bool) -> None:
        """Locked is a clipped, blurred strip; unlocked is the same three stats
        stacked and readable, so nothing is cut off at the card's edge."""
        if locked:
            self.insights_card.add_css_class("insights-locked")
            self.insights_clip.set_size_request(-1, 28)
            self.insights_clip.set_overflow(Gtk.Overflow.HIDDEN)
            self.insights_preview.set_orientation(Gtk.Orientation.HORIZONTAL)
            self.insights_preview.set_spacing(12)
        else:
            self.insights_card.remove_css_class("insights-locked")
            self.insights_clip.set_size_request(-1, -1)
            self.insights_clip.set_overflow(Gtk.Overflow.VISIBLE)
            self.insights_preview.set_orientation(Gtk.Orientation.VERTICAL)
            self.insights_preview.set_spacing(6)
        # The locked card is centred copy over a clipped strip. Once the stats
        # are real they read better as a left-handed column under the icon.
        self.insights_title.set_halign(Gtk.Align.CENTER if locked else Gtk.Align.START)
        self.insights_sub.set_visible(locked)

    def _refresh_promo(self) -> None:
        server = self._server_stats()
        if server:
            words = int(server.get("words_this_week") or 0)
            usage = self._server_insights().get("desktop_usage") or []
            count = sum(
                int(item.get("dictation_count") or 0)
                for item in usage
                if isinstance(item, dict)
            )
        else:
            try:
                store = history_mod.History()
                monday = time.time() - (time.localtime().tm_wday * 86400)
                start = time.mktime(time.localtime(monday)[:3] + (0, 0, 0, 0, 0, -1))
                words = store.words_since(start)
                count = store.count_since(start)
            except Exception:
                words, count = 0, 0
        self.promo_title.set_text(f"{words:,} words this week")
        self.promo_body.set_text(
            f"Across {count:,} dictation{'s' if count != 1 else ''}. "
            "Flow types them into whatever app is focused."
            if count
            else "Hold your shortcut and speak — Flow types it into whatever app is focused."
        )

    # -- insights ---------------------------------------------------------- #

    def _build_insights(self) -> Gtk.Widget:
        scroller, body, header = self._page(
            "Insights", "How much you have dictated, and when."
        )

        tiles = _box(Gtk.Orientation.HORIZONTAL, 12)
        # Equal thirds: their minimum widths differ ("Words per minute" is the
        # longest label), so without this the three cards came out unequal.
        tiles.set_homogeneous(True)
        self.insight_pace = self._tile("—", "Words per minute")
        self.insight_count = self._tile("0", "Dictations")
        self.insight_words = self._tile("0", "Total words")
        for tile in (self.insight_pace, self.insight_count, self.insight_words):
            tiles.append(tile)
        body.append(tiles)

        lower = _box(Gtk.Orientation.HORIZONTAL, 12)
        lower.set_homogeneous(True)

        usage = _box(Gtk.Orientation.VERTICAL, 14, "tile")
        # Title over meta: side by side, the meta line ran out of room and was
        # ellipsized even in a full-size window.
        head = _box(Gtk.Orientation.VERTICAL, 4)
        usage_title = _label("Where you dictate", "tile-value")
        usage_title.set_css_classes(["list-title"])
        usage_title.set_hexpand(True)
        head.append(usage_title)
        self.usage_total = _label("", "section-label")
        head.append(self.usage_total)
        usage.append(head)
        self.usage_box = _box(Gtk.Orientation.VERTICAL, 12)
        usage.append(self.usage_box)
        lower.append(usage)

        streak = _box(Gtk.Orientation.VERTICAL, 14, "tile")
        streak_head = _box(Gtk.Orientation.VERTICAL, 4)
        streak_title = _label("Your streak", "list-title")
        streak_title.set_hexpand(True)
        streak_head.append(streak_title)
        self.streak_value = _label("", "section-label")
        streak_head.append(self.streak_value)
        streak.append(streak_head)
        self.heatmap = Gtk.Grid()
        self.heatmap.set_row_spacing(3)
        self.heatmap.set_column_spacing(3)
        self.heatmap.set_halign(Gtk.Align.START)
        streak.append(self.heatmap)
        legend = _box(Gtk.Orientation.HORIZONTAL, 5)
        legend.set_margin_top(4)
        legend.append(_label("Less", "hist-meta"))
        for level in ("", "l1", "l2", "l3", "l4"):
            cell = Gtk.Box()
            cell.add_css_class("cell")
            if level:
                cell.add_css_class(level)
            legend.append(cell)
        legend.append(_label("More", "hist-meta"))
        streak.append(legend)
        lower.append(streak)

        body.append(lower)
        return scroller

    def _refresh_insights(self) -> None:
        try:
            store = history_mod.History()
            stats = store.stats()
            daily = store.daily_counts(400)
            apps = store.by_app(5)
        except Exception:
            stats, daily, apps = {"count": 0, "words": 0, "seconds": 0}, {}, []

        ins = self._server_insights()
        usage_categories = ins.get("desktop_usage") if ins else None
        streak = 0
        if ins:
            words = int(ins.get("desktop_total_words") or ins.get("total_words") or 0)
            count = sum(
                int(item.get("dictation_count") or 0)
                for item in usage_categories or []
                if isinstance(item, dict)
            )
            pace = int(round(float(ins.get("words_per_minute") or 0)))
            streak = int(ins.get("current_streak") or 0)
            heat = self._account().get("heatmap") or {}
            days = heat.get("days") if isinstance(heat, dict) else None
            if isinstance(days, list) and days:
                daily = {
                    str(day.get("date")): int(day.get("desktop_words") or 0)
                    for day in days
                    if isinstance(day, dict) and day.get("date")
                }
                self._heat_unit = "word"
        else:
            words = int(stats.get("words") or 0)
            count = int(stats.get("count") or 0)
            seconds = float(stats.get("seconds") or 0)
            pace = int(round(words / (seconds / 60.0))) if seconds > 5 else 0
            try:
                streak = store.streak()
            except Exception:
                streak = 0

        self.insight_pace.get_first_child().set_text(f"{pace:,}" if pace else "—")
        self.insight_count.get_first_child().set_text(f"{count:,}")
        self.insight_words.get_first_child().set_text(f"{words:,}")

        while (child := self.usage_box.get_first_child()) is not None:
            self.usage_box.remove(child)

        if isinstance(usage_categories, list) and usage_categories:
            apps = [
                (
                    str(item.get("category") or self._pretty_app(str(item.get("key") or ""))),
                    int(item.get("dictation_count") or 0),
                )
                for item in usage_categories
                if isinstance(item, dict) and int(item.get("dictation_count") or 0) > 0
            ]

        # The categories the account reports are exhaustive; the local rows are
        # a top-five cut, so the honest total there is every dictation.
        if isinstance(usage_categories, list) and usage_categories:
            total = sum(n for _name, n in apps)
        else:
            total = max(sum(n for _name, n in apps), count)
        self.usage_total.set_text(f"TOTAL DICTATIONS  |  {total:,}")

        if apps:
            for name, n in apps:
                row = _box(Gtk.Orientation.HORIZONTAL, 12)
                label = _label(self._pretty_app(name), "list-sub")
                label.set_size_request(96, -1)
                label.set_ellipsize(Pango.EllipsizeMode.END)
                row.append(label)
                bar = Gtk.ProgressBar()
                bar.add_css_class("usage-bar")
                bar.set_fraction(n / total if total else 0)
                bar.set_valign(Gtk.Align.CENTER)
                bar.set_hexpand(True)
                row.append(bar)
                value = _label(f"{n:,}", "hist-meta")
                value.set_size_request(34, -1)
                value.set_xalign(1.0)
                row.append(value)
                self.usage_box.append(row)
        else:
            hint = _label("Dictate once and your apps show up here.", "hist-meta", wrap=True)
            self.usage_box.append(hint)

        self._paint_heatmap(daily, streak=streak)

    @staticmethod
    def _pretty_app(name: str) -> str:
        base = Path(name).name
        # Both ids are ours: the original, and the one a current build uses.
        if base.lower().startswith(("ai.whispr", "io.github.matrixzockt")):
            return "Wispr Flow"
        if "." in base:
            base = base.split(".")[-1]
        mapping = {
            "freebuff-desktop": "Freebuff",
            "code": "VS Code",
            "kitty": "Terminal",
            "alacritty": "Terminal",
            "firefox": "Browser",
            "chrome": "Browser",
            "chromium": "Browser",
        }
        return mapping.get(base, base.replace("-", " ").title())

    def _paint_heatmap(self, daily: dict[str, int], streak: int = -1) -> None:
        while (child := self.heatmap.get_first_child()) is not None:
            self.heatmap.remove(child)

        today = time.localtime()
        # Last cell is today; the grid starts on the Sunday 11 weeks back.
        days_since_sunday = (today.tm_wday + 1) % 7
        end = time.time()
        start = end - (days_since_sunday + 11 * 7) * 86400

        peak = max(daily.values()) if daily else 0
        if streak < 0:
            streak = 0
            probe = time.time()
            while True:
                key = time.strftime("%Y-%m-%d", time.localtime(probe))
                if daily.get(key):
                    streak += 1
                    probe -= 86400
                elif streak == 0 and key == time.strftime("%Y-%m-%d"):
                    probe -= 86400
                else:
                    break

        self.streak_value.set_text(
            f"{streak} DAY STREAK  |  BEST {max(streak, self._best_streak(daily))}"
        )

        for index in range(84):
            stamp = start + index * 86400
            if stamp > end + 43200:
                break
            key = time.strftime("%Y-%m-%d", time.localtime(stamp))
            n = daily.get(key, 0)
            cell = Gtk.Box()
            cell.add_css_class("cell")
            if n:
                ratio = n / peak if peak else 1
                level = 1 if ratio <= 0.25 else 2 if ratio <= 0.5 else 3 if ratio <= 0.8 else 4
                cell.add_css_class(f"l{level}")
            unit = getattr(self, "_heat_unit", "dictation")
            noun = unit + ("s" if n != 1 else "")
            cell.set_tooltip_text(f"{key} · {n} {noun}")
            self.heatmap.attach(cell, index // 7, index % 7, 1, 1)

    @staticmethod
    def _best_streak(daily: dict[str, int]) -> int:
        best = run = 0
        previous = None
        for key in sorted(daily):
            if previous is not None:
                gap = time.mktime(time.strptime(key, "%Y-%m-%d")) - time.mktime(
                    time.strptime(previous, "%Y-%m-%d")
                )
                run = run + 1 if gap <= 86400 else 1
            else:
                run = 1
            best = max(best, run)
            previous = key
        return best

    # -- dictionary -------------------------------------------------------- #

    def _build_dictionary(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Dictionary",
            "Words and names Flow should always spell your way.",
        )

        add_row = _box(Gtk.Orientation.HORIZONTAL, 10)
        self.dict_entry = Gtk.Entry()
        self.dict_entry.set_placeholder_text("Add a word or name")
        self.dict_entry.set_hexpand(True)
        self.dict_entry.connect("activate", lambda _e: self._add_dictionary())
        add_button = Gtk.Button(label="Add")
        add_button.add_css_class("btn-dark")
        add_button.connect("clicked", lambda *_: self._add_dictionary())
        add_row.append(self.dict_entry)
        add_row.append(add_button)
        body.append(add_row)

        self.dict_list = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        body.append(self.dict_list)
        return scroller

    def _refresh_dictionary(self) -> None:
        """The account's own personal and team dictionary."""
        if wispr_api.load_auth() is None:
            return
        if getattr(self, "_dict_busy", False):
            # A save that lands mid-fetch would otherwise be invisible: mark the
            # list stale and fetch again as soon as the current one paints.
            self._dict_dirty = True
            return

        self._dict_busy = True

        def work() -> None:
            ok = True
            try:
                personal = flow.dictionary()
            except Exception as exc:  # noqa: BLE001
                personal = []
                ok = False
                GLib.idle_add(self._toast, f"Dictionary: {exc}"[:120])
            try:
                team = flow.team_dictionary()
            except Exception:
                team = []
            GLib.idle_add(self._paint_dictionary, personal, team, ok)

        threading.Thread(target=work, name="dictionary", daemon=True).start()

    def _merge_local_items(self, incoming: list) -> list[dict]:
        """Keep words added while the account could not be reached.

        A word the server already knows arrives in `incoming`; the local copy is
        then dropped so the account stays the source of truth. Everything else
        stays until the next successful sync carries it over.
        """
        items = [i for i in incoming if isinstance(i, dict)]
        seen = {str(i.get("word") or "").strip().lower() for i in items}
        for item in self._dictionary_items:
            if not item.get("local"):
                continue
            if str(item.get("word") or "").strip().lower() in seen:
                continue
            items.append(item)
        return items

    def _paint_dictionary(self, personal: list, team: list, ok: bool = True) -> bool:
        self._dict_busy = False
        self._dict_ok = ok
        self._dictionary_items = self._merge_local_items(personal)
        self._snippet_items = [i for i in self._dictionary_items if i.get("is_snippet")]
        self._team_items = [i for i in team if isinstance(i, dict)] if isinstance(team, list) else []
        # The account is the source of truth, but dictation formats locally, so
        # mirror it into the config the daemon reads. Skipped on a failed fetch
        # so a network blip can't wipe the words that already work.
        if ok:
            self._sync_local_dictionary()
        if not hasattr(self, "dict_list"):
            return False
        words = [
            item
            for item in self._dictionary_items
            if not item.get("is_snippet") and not item.get("is_deleted")
        ]
        while (child := self.dict_list.get_first_child()) is not None:
            self.dict_list.remove(child)
        if not words and not ok:
            self.dict_list.append(self._offline_panel_note())
        elif not words:
            self.dict_list.append(
                self._empty_panel_note(
                    "No words yet. Add a name, product or technical term."
                    if wispr_api.load_auth() is not None
                    else "Sign in to Flow to sync your dictionary across machines."
                )
            )
        for item in words:
            word = str(item.get("word") or "")
            row = _box(Gtk.Orientation.HORIZONTAL, 8, "list-row")
            label = _label(word, "list-title")
            label.set_hexpand(True)
            row.append(label)
            if item.get("local"):
                row.append(_label("ON THIS MACHINE", "section-label"))
            remove = _icon_button("user-trash-symbolic", f"Remove {word}")
            remove.connect(
                "clicked",
                lambda _b, value=self._item_key(item, word): self._remove_dictionary(value),
            )
            row.append(remove)
            self.dict_list.append(row)
            self.dict_list.append(self._separator())
        if self._team_items:
            self.dict_list.append(self._separator())
            self.dict_list.append(_label("TEAM", "section-label"))
            for item in self._team_items:
                name = str(item.get("word") or "")
                if name:
                    row = _box(Gtk.Orientation.HORIZONTAL, 8, "list-row")
                    row.append(_label(name, "list-sub"))
                    self.dict_list.append(row)
        self._paint_snippets(self._snippet_items)
        if self._dict_dirty:
            self._dict_dirty = False
            self._refresh_dictionary()
        return False

    @staticmethod
    def _item_key(item: dict, text: str) -> str:
        """Account ids are UUIDs; a word made here has none, so it gets a key."""
        item_id = str(item.get("id") or "")
        return item_id or f"local:{text}"

    def _offline_panel_note(self) -> Gtk.Widget:
        """Say the account was unreachable instead of "no words yet".

        An empty list used to be shown for a failed request too, which reads as
        "you have no dictionary" and made Add look like it did nothing.
        """
        row = _box(Gtk.Orientation.HORIZONTAL, 12, "list-row")
        text = _box(Gtk.Orientation.VERTICAL, 3)
        text.set_hexpand(True)
        text.append(_label("Flow dictionary is offline right now", "list-title", wrap=True))
        text.append(
            _label(
                "Words and snippets you add still work on this machine, and sync "
                "when the account answers.",
                "hist-meta",
                wrap=True,
            )
        )
        row.append(text)
        retry = Gtk.Button(label="Retry")
        retry.add_css_class("btn-soft")
        retry.set_valign(Gtk.Align.CENTER)
        retry.connect("clicked", lambda *_: self._refresh_dictionary())
        row.append(retry)
        return row

    def _empty_panel_note(self, text: str) -> Gtk.Label:
        """An empty list inside a bordered panel needs its own breathing room."""
        note = _label(text, "hist-meta", wrap=True)
        note.set_margin_top(14)
        note.set_margin_bottom(14)
        note.set_margin_start(12)
        note.set_margin_end(12)
        return note

    def _sync_local_dictionary(self) -> None:
        """Copy the dictionary into the config the formatter reads.

        Dictation formats locally (`textfmt.clean`), so a word only changes what
        gets typed once it lives here too; snippets expand the same way.

        Two sets are involved: what the account knows, and what was added here
        and never accepted. The second one is recorded separately because the
        account cannot be trusted to still have it — without that record the
        first successful refresh wrote an empty list over every word and
        snippet this machine had added while the session was rejected.
        """
        account_words: list[str] = []
        account_snippets: dict[str, str] = {}
        for item in self._dictionary_items:
            if item.get("is_deleted") or item.get("local"):
                continue
            word = str(item.get("word") or "").strip()
            if not word:
                continue
            replacement = str(item.get("replacement") or "").strip()
            if item.get("is_snippet"):
                if replacement:
                    account_snippets[word] = replacement
            else:
                account_words.append(word)
        try:
            cfg = config.Config.load()
            # Level-triggered on purpose: the config is the record of what this
            # machine has, so it is re-read on every sync. A one-shot "adopted"
            # flag lost every word and snippet the first time a sync ever saw an
            # empty config (a fresh or partly written file).
            local_words, local_snippets = self._adopt_local_items(cfg)

            words, snippets, local_words, local_snippets = settings_cmds.merge_dictionary(
                account_words, account_snippets, local_words, local_snippets
            )

            current_words = [str(w) for w in (cfg.get("format.dictionary") or [])]
            current_snippets = {
                str(k): str(v) for k, v in (cfg.section("snippets") or {}).items()
            }
            if (
                current_words == words
                and current_snippets == snippets
                and local_words == self._local_words(cfg)
                and local_snippets == self._local_snippets(cfg)
            ):
                return
            cfg.set("format.dictionary", words)
            cfg.set("snippets", snippets)
            cfg.set("local.dictionary", local_words)
            cfg.set("local.snippets", local_snippets)
            cfg.save()
            # The daemon caches its config; without a reload a word added in the
            # Hub would not change a dictation until the next restart.
            threading.Thread(target=self._reload_daemon, daemon=True).start()
        except Exception:
            pass

    @classmethod
    def _adopt_local_items(
        cls, cfg: "config.Config"
    ) -> tuple[list[str], dict[str, str]]:
        """Union what this machine has in the formatter's config with `local`.

        `format.dictionary` and `[snippets]` are what dictation actually reads,
        so they are the source of truth for anything the account never accepted.
        Re-running this is idempotent; deletion prunes both records together, so
        nothing comes back from the dead.
        """
        words = cls._local_words(cfg)
        snippets = cls._local_snippets(cfg)
        for word in cfg.get("format.dictionary") or []:
            word = str(word).strip()
            if word and word.lower() not in {w.lower() for w in words}:
                words.append(word)
        section = cfg.section("snippets") or {}
        if isinstance(section, dict):
            for key, value in section.items():
                key = str(key).strip()
                if key and not any(k.lower() == key.lower() for k in snippets):
                    snippets[key] = str(value)
        return words, snippets

    @staticmethod
    def _local_words(cfg: "config.Config") -> list[str]:
        return [
            str(word).strip()
            for word in (cfg.get("local.dictionary") or [])
            if str(word).strip()
        ]

    @staticmethod
    def _local_snippets(cfg: "config.Config") -> dict[str, str]:
        value = cfg.get("local.snippets") or {}
        if not isinstance(value, dict):
            return {}
        return {
            str(key).strip(): str(expands)
            for key, expands in value.items()
            if str(key).strip()
        }

    def _seed_local_items(self) -> None:
        """Show the words and snippets this machine added, after a restart.

        The config is the only record of an addition the account never
        accepted, so the list has to be filled from it again at startup —
        otherwise the page looked empty until a sync happened to fail.
        """
        try:
            cfg = config.Config.load()
            words, snippets = self._adopt_local_items(cfg)
            if (
                words != self._local_words(cfg)
                or snippets != self._local_snippets(cfg)
            ):
                cfg.set("local.dictionary", words)
                cfg.set("local.snippets", snippets)
                cfg.save()
        except Exception:
            return
        for word in words:
            self._dictionary_items.append(
                {
                    "id": "",
                    "word": word,
                    "replacement": "",
                    "is_snippet": False,
                    "is_deleted": False,
                    "local": True,
                }
            )
        for key, expands in snippets.items():
            self._dictionary_items.append(
                {
                    "id": "",
                    "word": key,
                    "replacement": expands,
                    "is_snippet": True,
                    "is_deleted": False,
                    "local": True,
                }
            )

    def _remember_word(self, word: str, replacement: str | None, snippet: bool) -> None:
        """Make a word work immediately, before the account round-trip.

        Dictation formats on this machine, so writing the config first is what
        actually changes what gets typed. The account is synced afterwards; if
        that fails the row stays marked as local instead of vanishing.
        """
        try:
            cfg = config.Config.load()
            if snippet:
                phrases = {
                    str(k): str(v) for k, v in (cfg.section("snippets") or {}).items()
                }
                phrases[word] = replacement or ""
                cfg.set("snippets", phrases)
                local = self._local_snippets(cfg)
                local[word] = replacement or ""
                cfg.set("local.snippets", local)
            else:
                words = [str(w) for w in (cfg.get("format.dictionary") or [])]
                if word.lower() not in {w.strip().lower() for w in words}:
                    words.append(word)
                    cfg.set("format.dictionary", words)
                    local_words = self._local_words(cfg)
                    if word.lower() not in {w.lower() for w in local_words}:
                        local_words.append(word)
                        cfg.set("local.dictionary", local_words)
            cfg.save()
            threading.Thread(target=self._reload_daemon, daemon=True).start()
        except Exception:
            pass
        self._dictionary_items = [
            item
            for item in self._dictionary_items
            if str(item.get("word") or "").strip().lower() != word.lower()
        ]
        self._dictionary_items.append(
            {
                "id": "",
                "word": word,
                "replacement": replacement or "",
                "is_snippet": bool(snippet),
                "is_deleted": False,
                "local": True,
            }
        )
        self._paint_dictionary(self._dictionary_items, getattr(self, "_team_items", []))

    def _forget_word(self, text: str, snippet: bool) -> None:
        """Remove a word that only ever lived on this machine."""
        try:
            cfg = config.Config.load()
            if snippet:
                phrases = {
                    str(k): str(v) for k, v in (cfg.section("snippets") or {}).items()
                }
                phrases.pop(text, None)
                cfg.set("snippets", phrases)
                local = self._local_snippets(cfg)
                local.pop(text, None)
                cfg.set("local.snippets", local)
            else:
                words = [
                    str(w)
                    for w in (cfg.get("format.dictionary") or [])
                    if str(w).strip().lower() != text.strip().lower()
                ]
                cfg.set("format.dictionary", words)
                cfg.set(
                    "local.dictionary",
                    [
                        w
                        for w in self._local_words(cfg)
                        if w.lower() != text.strip().lower()
                    ],
                )
            cfg.save()
            threading.Thread(target=self._reload_daemon, daemon=True).start()
        except Exception:
            pass
        self._dictionary_items = [
            item
            for item in self._dictionary_items
            if str(item.get("word") or "").strip().lower() != text.strip().lower()
        ]
        self._paint_dictionary(self._dictionary_items, getattr(self, "_team_items", []))
        self._toast(f"Removed “{text}” from this machine")

    def _add_dictionary(self) -> None:
        text = self.dict_entry.get_text().strip()
        if not text:
            return
        self.dict_entry.set_text("")
        self._remember_word(text, None, snippet=False)
        self._toast(f"Adding “{text}” to your Flow dictionary")

        def work() -> None:
            try:
                added = flow.add_word(text)
                if not added:
                    GLib.idle_add(
                        self._toast,
                        f"“{text}” works here — your Flow account did not accept it",
                    )
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(
                    self._toast,
                    f"“{text}” works on this machine only: {exc}"[:140],
                )
            GLib.idle_add(self._refresh_dictionary)

        threading.Thread(target=work, name="dict-add", daemon=True).start()

    def _remove_dictionary(self, item_id: str) -> None:
        if not item_id:
            return
        if item_id.startswith("local:"):
            text = item_id[len("local:") :]
            snippet = any(
                str(i.get("word") or "").strip().lower() == text.strip().lower()
                and i.get("is_snippet")
                for i in self._dictionary_items
            )
            self._forget_word(text, snippet)
            return

        def work() -> None:
            try:
                flow.delete_word(item_id)
                GLib.idle_add(self._toast, "Removed from your Flow dictionary")
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._toast, f"Could not remove: {exc}"[:120])
            GLib.idle_add(self._refresh_dictionary)

        threading.Thread(target=work, name="dict-remove", daemon=True).start()

    # -- snippets ---------------------------------------------------------- #

    def _build_snippets(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Snippets",
            "Say a short phrase and Flow types the whole thing.",
        )

        add_row = _box(Gtk.Orientation.HORIZONTAL, 10)
        self.snippet_key = Gtk.Entry()
        self.snippet_key.set_placeholder_text("Phrase you say")
        self.snippet_key.set_hexpand(True)
        self.snippet_value = Gtk.Entry()
        self.snippet_value.set_placeholder_text("Expands to")
        self.snippet_value.set_hexpand(True)
        self.snippet_value.connect("activate", lambda _e: self._add_snippet())
        add_button = Gtk.Button(label="Add")
        add_button.add_css_class("btn-dark")
        add_button.connect("clicked", lambda *_: self._add_snippet())
        add_row.append(self.snippet_key)
        add_row.append(self.snippet_value)
        add_row.append(add_button)
        body.append(add_row)

        self.snippet_list = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        body.append(self.snippet_list)
        return scroller

    def _refresh_snippets(self) -> None:
        # Snippets live in the same personal dictionary as the words, so one
        # fetch keeps both lists — and the local copy used to type them — fresh.
        self._refresh_dictionary()

    def _paint_snippets(self, items: list) -> bool:
        if not hasattr(self, "snippet_list"):
            return False
        snippets = [i for i in items if isinstance(i, dict) and not i.get("is_deleted")]
        while (child := self.snippet_list.get_first_child()) is not None:
            self.snippet_list.remove(child)
        if not snippets and not getattr(self, "_dict_ok", True):
            self.snippet_list.append(self._offline_panel_note())
            return False
        if not snippets:
            self.snippet_list.append(
                self._empty_panel_note(
                    "No snippets yet. Try “my email” → your address."
                    if wispr_api.load_auth() is not None
                    else "Sign in to Flow to sync your snippets across machines."
                )
            )
            return False
        for item in snippets:
            phrase = str(item.get("word") or "")
            replacement = str(item.get("replacement") or "")
            row = _box(Gtk.Orientation.HORIZONTAL, 8, "list-row")
            text = _box(Gtk.Orientation.VERTICAL, 3)
            text.set_hexpand(True)
            text.append(_label(phrase, "list-title"))
            text.append(_label(replacement, "hist-meta", wrap=True, lines=2))
            row.append(text)
            if item.get("local"):
                row.append(_label("ON THIS MACHINE", "section-label"))
            remove = _icon_button("user-trash-symbolic", f"Remove {phrase}")
            remove.connect(
                "clicked",
                lambda _b, value=self._item_key(item, phrase): self._remove_dictionary(value),
            )
            row.append(remove)
            self.snippet_list.append(row)
            self.snippet_list.append(self._separator())
        return False

    def _add_snippet(self) -> None:
        key = self.snippet_key.get_text().strip()
        value = self.snippet_value.get_text().strip()
        if not key or not value:
            return
        self.snippet_key.set_text("")
        self.snippet_value.set_text("")
        self._remember_word(key, value, snippet=True)
        self._toast(f"Adding “{key}” to your Flow snippets")

        def work() -> None:
            try:
                added = flow.add_word(key, value, snippet=True)
                if not added:
                    GLib.idle_add(
                        self._toast,
                        f"“{key}” expands here — your Flow account did not accept it",
                    )
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(
                    self._toast,
                    f"“{key}” expands on this machine only: {exc}"[:140],
                )
            GLib.idle_add(self._refresh_dictionary)

        threading.Thread(target=work, name="snippet-add", daemon=True).start()

    # -- transforms -------------------------------------------------------- #

    TRANSFORM_GROUPS = {
        "tone": "Tone",
        "structural": "Structure",
        "structure": "Structure",
        "length": "Length",
        "format": "Format",
        "language": "Language",
    }

    def _build_transforms(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Transforms", "Wispr Flow suggests the rewrites for the text you have copied."
        )

        intro = _box(Gtk.Orientation.VERTICAL, 6, "tile")
        intro.append(_label("How it works", "list-title"))
        intro.append(
            _label(
                "Copy text in any app, ask Flow for suggestions, and run one. The "
                "rewrite comes back from your own account and is put on the clipboard.",
                "list-sub",
                wrap=True,
            )
        )
        refresh = Gtk.Button(label="Get suggestions")
        refresh.add_css_class("btn-dark")
        refresh.set_halign(Gtk.Align.START)
        refresh.connect("clicked", lambda *_: self._request_suggestions())
        intro.append(refresh)
        body.append(intro)

        custom = _box(Gtk.Orientation.VERTICAL, 8, "tile")
        custom.append(_label("Translate or rewrite", "list-title"))
        custom.append(
            _label(
                "Type an instruction the way the transform box in their app works, "
                "for example “Translate to German” or “Turn it into a list”.",
                "list-sub",
                wrap=True,
            )
        )
        row = _box(Gtk.Orientation.HORIZONTAL, 8)
        self.transform_instruction = Gtk.Entry()
        self.transform_instruction.set_placeholder_text("Translate to German")
        self.transform_instruction.set_hexpand(True)
        self.transform_instruction.connect("activate", lambda *_: self._run_instruction())
        row.append(self.transform_instruction)
        run_instruction = Gtk.Button(label="Run")
        run_instruction.add_css_class("btn-dark")
        run_instruction.set_valign(Gtk.Align.CENTER)
        run_instruction.connect("clicked", lambda *_: self._run_instruction())
        row.append(run_instruction)
        custom.append(row)
        body.append(custom)

        self.transform_source = _label("Nothing loaded yet.", "hist-meta", wrap=True, lines=4)
        self.transform_source.set_max_width_chars(90)
        body.append(self.transform_source)

        self.transform_list = _box(Gtk.Orientation.VERTICAL, 8)
        body.append(self.transform_list)

        body.append(self._section("Last result"))
        panel = _box(Gtk.Orientation.VERTICAL, 10, "panel")
        panel.set_margin_top(2)
        wrap_box = _box(Gtk.Orientation.VERTICAL, 10)
        wrap_box.set_margin_start(12)
        wrap_box.set_margin_end(12)
        wrap_box.set_margin_top(12)
        wrap_box.set_margin_bottom(12)
        self.transform_result = _label("Nothing yet.", "hist-meta", wrap=True)
        self.transform_result.set_max_width_chars(90)
        wrap_box.append(self.transform_result)
        self.transform_copy = Gtk.Button(label="Copy again")
        self.transform_copy.add_css_class("btn-soft")
        self.transform_copy.set_halign(Gtk.Align.START)
        self.transform_copy.set_visible(False)
        self.transform_copy.connect("clicked", lambda *_: self._copy_text(self._transform_output))
        wrap_box.append(self.transform_copy)
        panel.append(wrap_box)
        body.append(panel)
        return scroller

    def _request_suggestions(self) -> None:
        if self._transform_running:
            self._toast("A transform is already running")
            return
        self._transform_running = True
        self.transform_source.set_text("Reading the clipboard…")
        self._read_clipboard(self._fetch_suggestions)

    def _read_clipboard(self, then) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            self._transform_running = False
            return

        def done(clipboard, result) -> None:
            try:
                text = clipboard.read_text_finish(result) or ""
            except Exception:  # noqa: BLE001
                text = ""
            if not text.strip():
                self._transform_running = False
                self.transform_source.set_text("Copy some text first.")
                self._toast("Copy some text first")
                return
            self._transform_text = text
            self.transform_source.set_text(text[:400])
            then()

        display.get_clipboard().read_text_async(None, done)

    def _fetch_suggestions(self) -> None:
        text = self._transform_text

        def work() -> None:
            try:
                suggestions = flow.transform_suggestions(text)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._suggestions_done, [], str(exc))
                return
            GLib.idle_add(self._suggestions_done, suggestions, "")

        threading.Thread(target=work, name="transform-suggest", daemon=True).start()

    def _run_instruction(self) -> None:
        if self._transform_running:
            self._toast("A transform is already running")
            return
        instruction = self.transform_instruction.get_text().strip()
        if not instruction:
            self._toast("Type an instruction first")
            return
        if not self._transform_text.strip():
            self._transform_running = True
            self.transform_source.set_text("Reading the clipboard…")
            self._read_clipboard(lambda: self._run_instruction())
            return
        self._transform_running = True
        self.transform_result.set_text("Running your Flow transform…")
        self.transform_copy.set_visible(False)
        text = self._transform_text

        def work() -> None:
            try:
                value = flow.transform_dynamic(text, instruction)
                GLib.idle_add(self._transform_done, True, value)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._transform_done, False, str(exc))

        threading.Thread(target=work, name="transform-custom", daemon=True).start()

    def _suggestions_done(self, suggestions: list, error: str) -> bool:
        self._transform_running = False
        self._transform_suggestions = [s for s in suggestions if isinstance(s, dict)]
        while (child := self.transform_list.get_first_child()) is not None:
            self.transform_list.remove(child)
        if error:
            self.transform_list.append(_label(error[:200], "hist-meta", wrap=True))
            return False
        if not self._transform_suggestions:
            self.transform_list.append(
                _label("Flow had no suggestions for that text.", "hist-meta", wrap=True)
            )
            return False
        group = ""
        for suggestion in self._transform_suggestions:
            name = str(
                suggestion.get("label")
                or suggestion.get("title")
                or suggestion.get("name")
                or suggestion.get("prompt")
                or "Transform"
            )
            section = str(
                suggestion.get("section_title") or suggestion.get("category") or ""
            ).strip()
            if section and section != group:
                group = section
                heading = _label(self.TRANSFORM_GROUPS.get(section.lower(), section.title()), "section-label")
                heading.set_margin_top(6)
                self.transform_list.append(heading)
            card = _box(Gtk.Orientation.HORIZONTAL, 12, "option")
            text = _box(Gtk.Orientation.VERTICAL, 3)
            text.set_hexpand(True)
            text.append(_label(name, "list-title"))
            prompt = str(suggestion.get("prompt") or "")
            if prompt:
                text.append(_label(prompt[:160], "list-sub", wrap=True))
            card.append(text)
            run = Gtk.Button(label="Run")
            run.add_css_class("btn-soft")
            run.set_valign(Gtk.Align.CENTER)
            run.connect("clicked", lambda _b, value=suggestion: self._run_transform(value))
            card.append(run)
            self.transform_list.append(card)
        return False

    def _run_transform(self, suggestion: dict) -> None:
        if self._transform_running:
            self._toast("A transform is already running")
            return
        if not self._transform_text.strip():
            self._toast("Load some text first")
            return
        self._transform_running = True
        self.transform_result.set_text("Running your Flow transform…")
        self.transform_copy.set_visible(False)
        text = self._transform_text

        def work() -> None:
            try:
                value = flow.transform(text, suggestion)
                GLib.idle_add(self._transform_done, True, value)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._transform_done, False, str(exc))

        threading.Thread(target=work, name="transform", daemon=True).start()

    def _transform_done(self, ok: bool, value: str) -> bool:
        self._transform_running = False
        if ok:
            self._transform_output = value
            self.transform_result.set_text(value)
            self.transform_copy.set_visible(True)
            self._copy_text(value)
            self._note_event("Transform applied and copied")
            self._toast("Rewrite copied to the clipboard")
        else:
            self.transform_result.set_text(value)
            self._toast(value[:120])
        return False

    # -- scratchpad -------------------------------------------------------- #

    def _scratchpad_path(self) -> Path:
        return config.data_dir() / "scratchpad.txt"

    def _build_scratchpad(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Scratchpad", "A quiet place to write, or paste what you dictated."
        )

        panel = _box(Gtk.Orientation.VERTICAL, 0, "panel")
        self.scratch_view = Gtk.TextView()
        self.scratch_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.scratch_view.set_top_margin(14)
        self.scratch_view.set_bottom_margin(14)
        self.scratch_view.set_left_margin(14)
        self.scratch_view.set_right_margin(14)
        self.scratch_view.add_css_class("scratchpad")

        view_scroll = Gtk.ScrolledWindow()
        view_scroll.add_css_class("scratchpad")
        view_scroll.set_min_content_height(340)
        view_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        view_scroll.set_child(self.scratch_view)
        panel.append(view_scroll)
        body.append(panel)

        try:
            text = self._scratchpad_path().read_text()
            self.scratch_view.get_buffer().set_text(text)
        except OSError:
            pass
        self.scratch_view.get_buffer().connect("changed", self._save_scratchpad)
        return scroller

    def _save_scratchpad(self, buffer: Gtk.TextBuffer) -> None:
        start, end = buffer.get_bounds()
        try:
            self._scratchpad_path().parent.mkdir(parents=True, exist_ok=True)
            self._scratchpad_path().write_text(buffer.get_text(start, end, False))
        except OSError:
            pass

    # -- style ------------------------------------------------------------- #

    STYLE_CATEGORIES = (
        ("personal", "Personal messages"),
        ("work", "Work messages"),
        ("email", "Email"),
        ("other", "Other"),
    )

    STYLES = (
        ("formal", "Formal", "Caps + punctuation."),
        ("casual", "Casual", "Relaxed but tidy."),
        ("veryCasual", "Very casual", "No caps, less punctuation."),
        ("excited", "Excited!", "More exclamations."),
    )

    # Their style picker offers very casual for personal, and Excited! for work,
    # email and other; the other two are not shown in those categories.
    STYLES_BY_CATEGORY = {
        "personal": ("formal", "casual", "veryCasual"),
        "work": ("formal", "casual", "excited"),
        "email": ("formal", "casual", "excited"),
        "other": ("formal", "casual", "excited"),
    }

    CLEANUP = (
        ("none", "None", "Keep exactly what you said."),
        ("light", "Light", "Fillers and punctuation only."),
        ("medium", "Medium", "Also smooth false starts."),
        ("high", "High", "Rewrite for clarity."),
        ("full", "Full", "Maximum cleanup."),
    )

    def _build_style(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Style",
            "Per-app styles on your Wispr Flow account.",
        )

        tabs = _box(Gtk.Orientation.HORIZONTAL, 6)
        self._style_category = "personal"
        for key, title in self.STYLE_CATEGORIES:
            chip = Gtk.ToggleButton(label=title)
            chip.add_css_class("chip")
            chip.connect("clicked", lambda _b, value=key: self._select_style_category(value))
            self._style_buttons[f"cat:{key}"] = chip
            tabs.append(chip)
        body.append(tabs)

        self.style_options = _box(Gtk.Orientation.VERTICAL, 8)
        body.append(self.style_options)
        self._paint_style_options()

        body.append(self._section("Auto cleanup"))
        self.cleanup_options = _box(Gtk.Orientation.VERTICAL, 8)
        body.append(self.cleanup_options)
        self._paint_cleanup_options()
        return scroller

    def _account_styles(self) -> dict:
        prefs = self._account().get("prefs") or {}
        styles = prefs.get("personalization_styles") if isinstance(prefs, dict) else None
        return dict(styles) if isinstance(styles, dict) else {}

    def _paint_style_options(self) -> None:
        if not hasattr(self, "style_options"):
            return
        styles = self._account_styles()
        current = str(styles.get(self._style_category) or "formal")
        while (child := self.style_options.get_first_child()) is not None:
            self.style_options.remove(child)
        allowed = self.STYLES_BY_CATEGORY.get(self._style_category) or ()
        for key, title, description in self.STYLES:
            if allowed and key not in allowed:
                continue
            button = Gtk.Button()
            button.add_css_class("option")
            if key == current:
                button.add_css_class("active")
            inner = _box(Gtk.Orientation.HORIZONTAL, 14)
            copy = _box(Gtk.Orientation.VERTICAL, 3)
            copy.set_hexpand(True)
            copy.append(_label(title, "list-title"))
            copy.append(_label(description, "list-sub", wrap=True))
            inner.append(copy)
            check = Gtk.Box()
            check.add_css_class("check")
            check.set_valign(Gtk.Align.CENTER)
            inner.append(check)
            button.set_child(inner)
            button.connect("clicked", lambda _b, value=key: self._set_style(value))
            self.style_options.append(button)
        for key, _title in self.STYLE_CATEGORIES:
            chip = self._style_buttons.get(f"cat:{key}")
            if isinstance(chip, Gtk.ToggleButton):
                chip.set_active(key == self._style_category)

    def _paint_cleanup_options(self) -> None:
        if not hasattr(self, "cleanup_options"):
            return
        prefs = self._account().get("prefs") or {}
        current = str(prefs.get("auto_cleanup_level") or "light") if isinstance(prefs, dict) else "light"
        while (child := self.cleanup_options.get_first_child()) is not None:
            self.cleanup_options.remove(child)
        for key, title, description in self.CLEANUP:
            button = Gtk.Button()
            button.add_css_class("option")
            if key == current:
                button.add_css_class("active")
            inner = _box(Gtk.Orientation.HORIZONTAL, 14)
            copy = _box(Gtk.Orientation.VERTICAL, 3)
            copy.set_hexpand(True)
            copy.append(_label(title, "list-title"))
            copy.append(_label(description, "list-sub", wrap=True))
            inner.append(copy)
            button.set_child(inner)
            button.connect("clicked", lambda _b, value=key: self._set_cleanup(value))
            self.cleanup_options.append(button)

    def _select_style_category(self, key: str) -> None:
        self._style_category = key
        self._paint_style_options()

    def _set_style(self, key: str) -> None:
        styles = self._account_styles()
        styles[self._style_category] = key
        self._save_account_prefs(
            {"personalization_styles": styles}, "Style saved to your Flow account"
        )
        cached = self._account().get("prefs")
        if isinstance(cached, dict):
            cached["personalization_styles"] = styles
        self._paint_style_options()

    def _set_cleanup(self, key: str) -> None:
        self._save_account_prefs(
            {"auto_cleanup_level": key}, "Auto cleanup saved"
        )
        cached = self._account().get("prefs")
        if isinstance(cached, dict):
            cached["auto_cleanup_level"] = key
        self._paint_cleanup_options()

    def _paint_style(self, key: str) -> None:
        self._paint_style_options()
        self._paint_cleanup_options()

    # -- settings ---------------------------------------------------------- #

    def _separator(self) -> Gtk.Box:
        line = Gtk.Box()
        line.add_css_class("sep")
        line.set_margin_top(2)
        line.set_margin_bottom(2)
        return line

    def _setting_row(self, title: str, subtitle: str, control: Gtk.Widget) -> Gtk.Box:
        row = _box(Gtk.Orientation.HORIZONTAL, 14, "list-row")
        text = _box(Gtk.Orientation.VERTICAL, 3)
        text.set_hexpand(True)
        # Without a floor, a wide dropdown squeezed the description into a
        # four-line sliver once the window was resized down.
        text.set_size_request(134, -1)
        text.append(_label(title, "list-title"))
        if subtitle:
            text.append(_label(subtitle, "list-sub", wrap=True))
        row.append(text)
        control.set_valign(Gtk.Align.CENTER)
        row.append(control)
        return row

    def _build_settings(self) -> Gtk.Widget:
        shell = _box(Gtk.Orientation.VERTICAL, 0)
        shell.set_margin_top(24)
        shell.set_margin_bottom(24)
        shell.set_margin_start(26)
        shell.set_margin_end(26)
        outer = _box(Gtk.Orientation.HORIZONTAL, 0, "settings-card")
        outer.set_vexpand(True)
        outer.set_hexpand(True)

        rail = _box(Gtk.Orientation.VERTICAL, 2, "settings-rail")
        rail.set_size_request(196, -1)
        rail.set_margin_start(12)
        rail.set_margin_top(12)
        rail.set_margin_end(6)
        rail.set_margin_bottom(12)

        heading = _label("SETTINGS", "section-label")
        heading.set_margin_start(14)
        heading.set_margin_top(12)
        heading.set_margin_bottom(8)
        rail.append(heading)

        self._settings_buttons: dict[str, Gtk.Button] = {}
        sections = [
            ("general", "emblem-system-symbolic", "General"),
            ("notetaker", "icon-notetaker.svg", "Notetaker"),
            ("system", "preferences-system-symbolic", "System"),
            ("data", "security-high-symbolic", "Data & Privacy"),
            ("account", "avatar-default-symbolic", "Account"),
            ("about", "help-about-symbolic", "About"),
        ]
        for name, icon, label in sections:
            rail.append(self._settings_nav(name, icon, label))

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        rail.append(spacer)
        version = _label(f"Flow v{__import__('whispr').__version__}", "hist-meta")
        version.set_margin_start(14)
        rail.append(version)
        outer.append(rail)

        self.settings_stack = Gtk.Stack()
        self.settings_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.settings_stack.set_transition_duration(120)
        self.settings_stack.set_hexpand(True)
        self.settings_stack.set_vexpand(True)
        self.settings_stack.add_named(self._settings_general(), "general")
        self.settings_stack.add_named(self._settings_notetaker(), "notetaker")
        self.settings_stack.add_named(self._settings_system(), "system")
        self.settings_stack.add_named(self._settings_data(), "data")
        self.settings_stack.add_named(self._settings_account(), "account")
        self.settings_stack.add_named(self._settings_about(), "about")
        outer.append(self.settings_stack)

        self._settings_page("general")
        shell.append(outer)
        return shell

    def _settings_nav(self, name: str, icon: str, label: str) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("nav-item")
        inner = _box(Gtk.Orientation.HORIZONTAL, 12)
        inner.set_margin_start(14)
        inner.set_margin_end(10)
        inner.append(_icon(icon, 18))
        inner.append(_label(label, "nav-label"))
        button.set_child(inner)
        button.connect("clicked", lambda *_: self._settings_page(name))
        self._settings_buttons[name] = button
        return button

    def _settings_page(self, name: str) -> None:
        self.settings_stack.set_visible_child_name(name)
        for key, button in self._settings_buttons.items():
            if key == name:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")

    def _settings_shell(self, title: str, subtitle: str = "") -> tuple[Gtk.Widget, Gtk.Box]:
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("page-scroll")
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        wrap = _box(Gtk.Orientation.VERTICAL, 18)
        wrap.set_margin_top(30)
        wrap.set_margin_bottom(30)
        wrap.set_margin_start(32)
        wrap.set_margin_end(32)
        wrap.append(self._page_title(title, subtitle))
        body = _box(Gtk.Orientation.VERTICAL, 14)
        wrap.append(body)
        scroller.set_child(wrap)
        return scroller, body

    def _settings_general(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "General", "The shortcut, the engine and the languages you speak."
        )

        body.append(self._section("Dictation"))
        rows = _box(Gtk.Orientation.VERTICAL, 0)

        self.shortcut_button = Gtk.Button()
        self.shortcut_button.add_css_class("shortcut-field")
        self.shortcut_button.set_tooltip_text(
            "Click, then press the keys you want — Super and Super + a key work too"
        )
        self.shortcut_value = _label("Right Ctrl", "shortcut-value")
        self.shortcut_button.set_child(self.shortcut_value)
        self.shortcut_button.connect("clicked", self._toggle_shortcut_capture)
        rows.append(
            self._setting_row(
                "Shortcut",
                "Click, then press the keys you want to dictate with.",
                self.shortcut_button,
            )
        )
        rows.append(self._separator())

        self.mode_switch = Gtk.Switch()
        self.mode_switch.set_valign(Gtk.Align.CENTER)
        self.mode_switch.connect("notify::active", self._mode_toggled)
        rows.append(
            self._setting_row(
                "Hands-free",
                "Tap the shortcut to start and again to stop, instead of holding it.",
                self.mode_switch,
            )
        )
        rows.append(self._separator())

        self.mic_row = Gtk.DropDown.new_from_strings(["System default"])
        self.mic_row.connect("notify::selected", self._mic_selected)
        rows.append(
            self._setting_row(
                "Microphone",
                "The input Flow listens to. System default follows PipeWire.",
                self.mic_row,
            )
        )
        body.append(rows)

        body.append(self._section("Language"))
        lang = _box(Gtk.Orientation.VERTICAL, 0)
        self.language_row = Gtk.DropDown.new_from_strings([label for _code, label in self.LANGUAGES])
        self.language_row.connect("notify::selected", self._language_selected)
        lang.append(
            self._setting_row(
                "Dictation languages",
                "What you speak. Auto detect picks one per dictation.",
                self.language_row,
            )
        )
        lang.append(self._separator())
        self.theme_row = Gtk.DropDown.new_from_strings(["System", "Light", "Dark"])
        self.theme_row.connect("notify::selected", self._theme_selected)
        lang.append(
            self._setting_row(
                "Theme",
                "Follow your desktop, or pin Flow to light or dark.",
                self.theme_row,
            )
        )
        body.append(lang)
        return scroller

    LANGUAGES = (
        ("auto", "Auto detect"),
        ("en", "English"),
        ("de", "German"),
        ("fr", "French"),
        ("es", "Spanish"),
        ("it", "Italian"),
        ("pt", "Portuguese"),
        ("nl", "Dutch"),
        ("pl", "Polish"),
        ("sv", "Swedish"),
        ("da", "Danish"),
        ("fi", "Finnish"),
        ("cs", "Czech"),
        ("ro", "Romanian"),
        ("el", "Greek"),
        ("tr", "Turkish"),
        ("ru", "Russian"),
        ("uk", "Ukrainian"),
        ("hi", "Hindi"),
        ("ar", "Arabic"),
        ("he", "Hebrew"),
        ("ja", "Japanese"),
        ("ko", "Korean"),
        ("zh", "Chinese"),
        ("id", "Indonesian"),
        ("vi", "Vietnamese"),
        ("th", "Thai"),
        ("ms", "Malay"),
    )

    def _settings_notetaker(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "Notetaker", "Recordings go through your Wispr Flow meeting pipeline."
        )
        body.append(self._section("Recordings"))
        rows = _box(Gtk.Orientation.VERTICAL, 0)
        self.quota_label = _label("Checking this week's allowance…", "list-sub")
        self.quota_label.set_hexpand(True)
        rows.append(
            self._setting_row(
                "This week",
                "Meetings and notes included in your plan.",
                self.quota_label,
            )
        )
        rows.append(self._separator())
        self.call_audio_switch = Gtk.Switch()
        self.call_audio_switch.connect("notify::active", self._call_audio_toggled)
        rows.append(
            self._setting_row(
                "Call audio",
                "Mix what the speakers play with the microphone, so the other "
                "side of the call is in the recording too.",
                self.call_audio_switch,
            )
        )
        rows.append(self._separator())
        self.detect_switch = Gtk.Switch()
        self.detect_switch.connect("notify::active", self._detect_toggled)
        rows.append(
            self._setting_row(
                "Detect calls",
                "Offer to record when a call app starts using the microphone.",
                self.detect_switch,
            )
        )
        rows.append(self._separator())
        open_note = Gtk.Button(label="Open Notetaker")
        open_note.add_css_class("btn-soft")
        open_note.connect("clicked", lambda *_: self._go("notetaker"))
        rows.append(
            self._setting_row(
                "Record a note",
                "Transcript, speakers and summary are written by Wispr Flow.",
                open_note,
            )
        )
        body.append(rows)
        body.append(
            _label(
                "Notetaker uploads the recording to your account, refines the "
                "transcript with speaker labels, then summarizes it. Nothing is "
                "written locally until the server returns the note.",
                "list-sub",
                wrap=True,
            )
        )
        GLib.timeout_add(50, self._refresh_quota)
        return scroller

    def _refresh_quota(self) -> bool:
        if not hasattr(self, "quota_label"):
            return False

        def work() -> None:
            try:
                quota = flow.notetaker_quota()
                remaining = int(quota.get("remaining") or 0)
                limit = int(quota.get("limit") or 0)
                text = f"{remaining} of {limit} recordings left" if limit else "No limit reported"
            except Exception:
                text = "Could not read your allowance"
            GLib.idle_add(self.quota_label.set_text, text)

        threading.Thread(target=work, name="quota", daemon=True).start()
        return False

    def _settings_data(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "Data & Privacy", "What leaves this machine, and what stays on it."
        )
        body.append(self._section("Your account"))
        rows = _box(Gtk.Orientation.VERTICAL, 0)

        self.cloud_switch = Gtk.Switch()
        self.cloud_switch.connect("notify::active", self._cloud_toggled)
        rows.append(
            self._setting_row(
                "Cloud sync",
                "Upload each dictation to your Flow account after it is inserted.",
                self.cloud_switch,
            )
        )
        rows.append(self._separator())

        self.privacy_switch = Gtk.Switch()
        self.privacy_switch.connect("notify::active", self._privacy_toggled)
        rows.append(
            self._setting_row(
                "Privacy mode",
                "Keep every word on this machine; the account only gets metadata.\n"
                "Same switch as Data sharing, the way their client stores it.",
                self.privacy_switch,
            )
        )
        rows.append(self._separator())

        self.share_switch = Gtk.Switch()
        self.share_switch.connect("notify::active", self._share_toggled)
        rows.append(
            self._setting_row(
                "Data sharing",
                "Share dictation text with your account so History follows you across\n"
                "machines. Off means metadata only, on every device.",
                self.share_switch,
            )
        )
        rows.append(self._separator())

        self.retention_row = Gtk.DropDown.new_from_strings(
            [label for _value, label, _days in self.RETENTION]
        )
        self.retention_row.connect("notify::selected", self._retention_selected)
        rows.append(
            self._setting_row(
                "Transcript retention",
                "How long Wispr keeps your account history.",
                self.retention_row,
            )
        )
        body.append(rows)

        body.append(self._section("This machine"))
        local = _box(Gtk.Orientation.VERTICAL, 0)
        erase = Gtk.Button(label="Erase local history")
        erase.add_css_class("btn-soft")
        erase.connect("clicked", self._erase_local)
        local.append(
            self._setting_row(
                "Local history",
                "Transcripts stored in this computer's SQLite file.",
                erase,
            )
        )
        body.append(local)
        return scroller

    RETENTION = (
        ("never_delete", "Never", 0),
        ("1_day", "1 day", 1),
        ("7_days", "7 days", 7),
        ("30_days", "30 days", 30),
        ("90_days", "90 days", 90),
        ("180_days", "180 days", 180),
        ("365_days", "365 days", 365),
    )

    def _settings_system(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "System", "How Flow behaves on this desktop."
        )
        body.append(self._section("Interface"))
        rows = _box(Gtk.Orientation.VERTICAL, 0)

        self.overlay_switch = Gtk.Switch()
        self.overlay_switch.connect("notify::active", self._auto_save)
        rows.append(
            self._setting_row(
                "Flow Bar",
                "The listening pill at the bottom of the screen.",
                self.overlay_switch,
            )
        )
        rows.append(self._separator())

        self.sounds_switch = Gtk.Switch()
        self.sounds_switch.connect("notify::active", self._auto_save)
        rows.append(
            self._setting_row(
                "Sound cues",
                "A short tone when dictation starts and stops.",
                self.sounds_switch,
            )
        )

        self.launch_switch = Gtk.Switch()
        self.launch_switch.connect("notify::active", self._launch_toggled)
        rows.append(self._separator())
        rows.append(
            self._setting_row(
                "Launch app at login",
                "Flow starts with your session and its Flow Bar is waiting.\n"
                "On by default, the way their client registers a new machine.",
                self.launch_switch,
            )
        )
        body.append(rows)

        body.append(self._section("Data"))
        data = _box(Gtk.Orientation.VERTICAL, 0)
        logs_button = Gtk.Button(label="Open logs")
        logs_button.add_css_class("btn-soft")
        logs_button.connect("clicked", lambda *_: self._open_logs())
        data.append(
            self._setting_row(
                "Local storage",
                "History lives in a SQLite file in your home directory.",
                logs_button,
            )
        )
        body.append(data)
        return scroller

    def _settings_account(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "Account", "The Wispr Flow account this app dictates with."
        )
        body.append(self._section("Profile"))
        rows = _box(Gtk.Orientation.VERTICAL, 0)

        self.account_email = _label("Not signed in", "list-title")
        self.account_plan = _label("", "list-sub")
        account_text = _box(Gtk.Orientation.VERTICAL, 3)
        account_text.set_hexpand(True)
        account_text.append(self.account_email)
        account_text.append(self.account_plan)
        account_row = _box(Gtk.Orientation.HORIZONTAL, 12, "list-row")
        account_row.append(account_text)

        self.signin_button = Gtk.Button(label="Sign in")
        self.signin_button.add_css_class("btn-dark")
        self.signin_button.connect("clicked", self._login)
        self.signout_button = Gtk.Button(label="Sign out")
        self.signout_button.add_css_class("btn-soft")
        self.signout_button.connect("clicked", self._logout)
        account_row.append(self.signin_button)
        account_row.append(self.signout_button)
        rows.append(account_row)
        body.append(rows)

        body.append(self._section("Plan"))
        plan = _box(Gtk.Orientation.VERTICAL, 0, "tile")
        plan_text = _box(Gtk.Orientation.VERTICAL, 4)
        plan_text.append(_label("Your plan", "list-title"))
        self.plan_detail = _label(
            "Words you dictate count against your own Wispr Flow plan.",
            "list-sub",
            wrap=True,
        )
        plan_text.append(self.plan_detail)
        plan.append(plan_text)
        body.append(plan)

        note = _box(Gtk.Orientation.HORIZONTAL, 5)
        note.append(_label("New to Flow? Create an account at", "list-sub"))
        create = Gtk.Button(label="wisprflow.ai")
        create.add_css_class("auth-link")
        create.connect("clicked", lambda *_: self._open_url(wispr_api.WEB_BASE))
        note.append(create)
        body.append(note)
        return scroller

    def _settings_about(self) -> Gtk.Widget:
        scroller, body = self._settings_shell(
            "About", "An unofficial Linux client for Wispr Flow."
        )
        body.append(self._section("Version"))
        card = _box(Gtk.Orientation.VERTICAL, 0, "tile")
        text = _box(Gtk.Orientation.VERTICAL, 4)
        text.append(_label("Wispr Flow for Linux", "list-title"))
        text.append(
            _label(
                "Dictation through your own Flow account. Not affiliated with Wispr AI.",
                "list-sub",
                wrap=True,
            )
        )
        card.append(text)
        body.append(card)

        links = _box(Gtk.Orientation.HORIZONTAL, 10)
        docs = Gtk.Button(label="Help center")
        docs.add_css_class("btn-soft")
        docs.connect("clicked", lambda *_: self._open_url("https://docs.wisprflow.ai"))
        checks = Gtk.Button(label="Run setup checks")
        checks.add_css_class("btn-soft")
        checks.connect("clicked", lambda *_: self._open_tests())
        links.append(docs)
        links.append(checks)
        body.append(links)
        return scroller

    def _launch_toggled(self, switch: Gtk.Switch, _param) -> None:
        """Write or remove the login item, then store the switch's state."""
        if self._loading_settings:
            return
        from whispr import cli as cli_mod

        try:
            cli_mod.set_autostart(bool(switch.get_active()))
        except OSError as exc:
            self._toast(f"Could not update login item: {exc}"[:140])
            return
        self._auto_save()

    @staticmethod
    def _whispr_exe() -> str | None:
        exe = shutil.which("whispr") or str(ROOT / ".venv" / "bin" / "whispr")
        return exe if Path(exe).exists() else None

    def _mode_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        self._save_settings()

    # -- account-backed settings -------------------------------------------- #

    def _save_account_prefs(self, patch: dict, done: str = "Saved to your Flow account") -> None:
        def work() -> None:
            try:
                flow.update_preferences(patch)
                GLib.idle_add(self._toast, done)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._toast, f"Could not save: {exc}"[:140])

        threading.Thread(target=work, name="prefs-save", daemon=True).start()

    def _paint_mics(self) -> None:
        if not hasattr(self, "mic_row"):
            return
        sources = audio.list_sources()
        labels = ["System default"]
        names = [""]
        for source in sources:
            name = str(source.get("name") or "")
            if not name:
                continue
            label = name.split(".")[0].replace("alsa_input.", "").replace("_", " ")
            if source.get("default"):
                label += " (default)"
            labels.append(label)
            names.append(name)
        cfg = config.Config.load()
        current = str(cfg.get("audio.source") or "")
        self._mic_names = names
        self._loading_settings = True
        self.mic_row.set_model(Gtk.StringList.new(labels))
        self.mic_row.set_selected(names.index(current) if current in names else 0)
        self._loading_settings = False

    def _mic_selected(self, row: Gtk.DropDown, _param) -> None:
        if self._loading_settings or not hasattr(self, "_mic_names"):
            return
        index = int(row.get_selected())
        if index < 0 or index >= len(self._mic_names):
            return
        cfg = config.Config.load()
        cfg.set("audio.source", self._mic_names[index])
        cfg.save()
        self._reload_daemon()
        self._toast("Microphone updated")

    def _language_selected(self, row: Gtk.DropDown, _param) -> None:
        if self._loading_settings:
            return
        index = int(row.get_selected())
        if index < 0 or index >= len(self.LANGUAGES):
            return
        code = self.LANGUAGES[index][0]
        cfg = config.Config.load()
        cfg.set("stt.language", code)
        cfg.save()
        self._reload_daemon()
        self._save_account_prefs(
            {"output_languages": [] if code == "auto" else [code]},
            "Dictation language saved",
        )

    def _paint_language(self, code: str) -> None:
        if not hasattr(self, "language_row"):
            return
        codes = [value for value, _label in self.LANGUAGES]
        self._loading_settings = True
        self.language_row.set_selected(codes.index(code) if code in codes else 0)
        self._loading_settings = False

    def _theme_selected(self, row: Gtk.DropDown, _param) -> None:
        if self._loading_settings:
            return
        choice = ["system", "light", "dark"][int(row.get_selected())]
        self._apply_theme_choice(choice)

    def _apply_theme_choice(self, choice: str) -> None:
        if choice == "system":
            settings = Gtk.Settings.get_default()
            dark = bool(settings.get_property("gtk-application-prefer-dark-theme")) if settings else False
        else:
            dark = choice == "dark"
        if dark != self._dark:
            self._toggle_theme()
        cfg = config.Config.load()
        cfg.set("ui.theme", choice)
        cfg.save()

    def _call_audio_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        cfg = config.Config.load()
        cfg.set("notetaker.system_audio", bool(switch.get_active()))
        cfg.save()

    def _detect_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        cfg = config.Config.load()
        cfg.set("notetaker.auto_detect", bool(switch.get_active()))
        cfg.save()

    def _cloud_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        on = bool(switch.get_active())
        self._save_account_prefs({"cloud_sync": on}, "Cloud sync " + ("on" if on else "off"))

    def _privacy_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        # Their client keeps these two as one setting: privacy is the inverse of
        # data sharing. Writing only one of them is what left the account
        # receiving metadata and no words.
        on = bool(switch.get_active())
        self._save_account_prefs(
            {"privacy_mode": on, "share_data": not on},
            "Privacy mode " + ("on" if on else "off"),
        )

    def _share_toggled(self, switch: Gtk.Switch, _param) -> None:
        if self._loading_settings:
            return
        on = bool(switch.get_active())
        self._save_account_prefs(
            {"share_data": on, "privacy_mode": not on},
            "Data sharing " + ("on" if on else "off"),
        )

    def _retention_selected(self, row: Gtk.DropDown, _param) -> None:
        if self._loading_settings:
            return
        index = int(row.get_selected())
        if index < 0 or index >= len(self.RETENTION):
            return
        value = self.RETENTION[index][0]
        self._save_account_prefs(
            {"notetaker_transcript_retention": value}, "Transcript retention saved"
        )

    def _erase_local(self, _button=None) -> None:
        try:
            store = history_mod.History()
            store.clear()
            self._history_signature = None
            self._refresh_home_history()
            self._refresh_insights()
            self._toast("Local history erased")
        except Exception as exc:  # noqa: BLE001
            self._toast(str(exc))

    # -- shortcut recorder ------------------------------------------------- #

    def _toggle_shortcut_capture(self, _button=None) -> None:
        if self._capturing:
            self._stop_shortcut_capture(cancelled=True)
            return
        self._capturing = True
        self._capture_token = getattr(self, "_capture_token", 0) + 1
        self._capture = shortcut_mod.Capture()
        self.shortcut_value.set_text("Input your shortcut")
        self.shortcut_button.add_css_class("capturing")
        self._toast("Press the keys you want, or Esc to cancel")
        self._ensure_daemon()
        # The daemon reads the keyboards directly. Reading inside the window
        # loses to the desktop when Super opens its own menu.
        threading.Thread(
            target=self._daemon_capture,
            args=(self._capture_token,),
            name="shortcut-capture",
            daemon=True,
        ).start()

    def _daemon_capture(self, token: int) -> None:
        keys: list[str] = []
        message = ""
        reply: dict | None = None
        for attempt in range(3):
            try:
                reply = ipc.request({"cmd": "capture_shortcut", "timeout": 12}, timeout=14)
                break
            except Exception:  # noqa: BLE001
                # A daemon that is still starting gets another moment.
                if attempt < 2:
                    time.sleep(0.8)
        if reply is None:
            # No daemon to ask: read the keyboards from here. Same evdev path,
            # so Super still records after its menu opens.
            try:
                from whispr.hotkey import capture_chord

                found = capture_chord(timeout=15.0)
                keys = [str(key) for key in (found or [])]
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
        else:
            if reply.get("ok"):
                keys = [str(key) for key in reply.get("keys") or []]
            else:
                message = str(reply.get("message") or "cancelled")
        GLib.idle_add(self._capture_result, token, keys, message)

    def _capture_fallback(self, token: int, _message: str) -> bool:
        """No keyboard access at all: read keys inside the window instead."""
        if token != getattr(self, "_capture_token", 0) or not self._capturing:
            return False
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._capture_pressed)
        controller.connect("key-released", self._capture_released)
        self.add_controller(controller)
        self._capture_ctrl = controller
        # Tapping Super can hand focus to the desktop's own launcher before the
        # release arrives; keep the modifier that was already held.
        self._capture_focus_id = self.connect("notify::is-active", self._capture_focus_lost)
        return False

    def _capture_result(self, token: int, keys: list[str], message: str) -> bool:
        if token != getattr(self, "_capture_token", 0) or not self._capturing:
            return False
        if keys:
            self._commit_shortcut(keys)
        elif message and message != "cancelled":
            # The keyboards could not be read, so fall back to the window.
            self._capture_fallback(token, message)
        else:
            self._stop_shortcut_capture(cancelled=True)
        return False

    def _capture_focus_lost(self, window: Gtk.Window, _param) -> None:
        if not self._capturing or window.is_active():
            return
        mods = list(self._capture.mods)
        if mods:
            self._commit_shortcut(shortcut_mod.order(mods))
        else:
            self._stop_shortcut_capture(cancelled=True)

    def _stop_shortcut_capture(self, cancelled: bool = False) -> None:
        self._capture_token = getattr(self, "_capture_token", 0) + 1
        if self._capture_ctrl is not None:
            self.remove_controller(self._capture_ctrl)
            self._capture_ctrl = None
        focus_id = getattr(self, "_capture_focus_id", None)
        if focus_id:
            try:
                self.disconnect(focus_id)
            except (TypeError, ValueError):
                pass
            self._capture_focus_id = None
        self._capturing = False
        self._capture = shortcut_mod.Capture()
        self.shortcut_button.remove_css_class("capturing")
        self._paint_shortcut()
        if cancelled:
            self._toast("Shortcut unchanged")

    def _capture_pressed(self, _ctrl, keyval, _keycode, _state) -> bool:
        if not self._capturing:
            return False
        action, keys = self._capture.press(Gdk.keyval_name(keyval) or "")
        if action == "cancel":
            self._stop_shortcut_capture(cancelled=True)
        elif action == "preview":
            if keys:
                self.shortcut_value.set_text(f"{shortcut_mod.pretty(keys)} + …")
        elif action == "commit":
            self._commit_shortcut(keys)
        return True

    def _capture_released(self, _ctrl, keyval, _keycode, _state) -> bool:
        if not self._capturing:
            return False
        result = self._capture.release(Gdk.keyval_name(keyval) or "")
        if result is not None:
            action, keys = result
            if action == "commit":
                self._commit_shortcut(keys)
            elif action == "preview" and keys:
                self.shortcut_value.set_text(f"{shortcut_mod.pretty(keys)} + …")
        return True

    def _commit_shortcut(self, combo: list[str]) -> None:
        self.shortcut_keys = combo
        self._stop_shortcut_capture()
        self._save_settings(quiet=True)
        label = shortcut_mod.pretty(combo)
        if any("META" in key for key in combo):
            self._toast(f"Shortcut set to {label} — your desktop may react to it too")
        else:
            self._toast(f"Shortcut set to {label}")

    def _paint_shortcut(self) -> None:
        if not hasattr(self, "shortcut_value"):
            return
        self.shortcut_value.set_text(shortcut_mod.pretty(self.shortcut_keys) or "Right Ctrl")

    # -- help -------------------------------------------------------------- #

    def _build_help(self) -> Gtk.Widget:
        scroller, body, _header = self._page(
            "Help", "Everything is one shortcut away."
        )
        rows = [
            ("Hold the shortcut", "Right Ctrl by default. While it is held, Flow listens."),
            ("Release to insert", "The cleaned-up text lands at your cursor in any app."),
            ("Esc cancels", "Drop the current dictation without typing anything."),
            ("The Flow Bar", "A pill near the bottom of the screen shows what Flow is doing."),
            ("Dictionary", "Add names and technical terms so they are always spelled right."),
            ("Snippets", "A short spoken phrase expands into a full block of text."),
        ]
        card = _box(Gtk.Orientation.VERTICAL, 0, "tile")
        for index, (title, description) in enumerate(rows):
            text = _box(Gtk.Orientation.VERTICAL, 4)
            text.append(_label(title, "list-title"))
            text.append(_label(description, "list-sub", wrap=True))
            card.append(text)
            if index < len(rows) - 1:
                card.append(self._separator())
        body.append(card)

        links = _box(Gtk.Orientation.HORIZONTAL, 10)
        docs = Gtk.Button(label="Open Wispr Flow help")
        docs.add_css_class("btn-soft")
        docs.connect("clicked", lambda *_: self._open_url("https://docs.wisprflow.ai"))
        shortcuts = Gtk.Button(label="Check setup")
        shortcuts.add_css_class("btn-soft")
        shortcuts.connect("clicked", lambda *_: self._open_tests())
        links.append(docs)
        links.append(shortcuts)
        body.append(links)
        return scroller

    def _open_url(self, url: str) -> None:
        try:
            Gtk.show_uri(self, url, 0)
        except Exception:
            self._toast(url)

    def _open_tests(self) -> None:
        exe = self._whispr_exe()
        terminal = shutil.which("kitty") or shutil.which("ghostty") or shutil.which("alacritty")
        if exe is None or terminal is None:
            self._toast("Run `whispr doctor` in a terminal")
            return
        try:
            subprocess.Popen(
                [terminal, exe, "doctor"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not run checks: {exc}")

    # -- settings load/save ------------------------------------------------ #

    def _auto_save(self, *_args) -> None:
        if self._loading_settings:
            return
        self._save_settings(quiet=True)

    def _load_settings(self) -> None:
        self._loading_settings = True
        cfg = config.Config.load()
        keys = cfg.get("hotkey.keys") or ["KEY_RIGHTCTRL"]
        self.shortcut_keys = [str(k) for k in keys]
        self._paint_shortcut()
        self._paint_keycaps()
        self.mode_switch.set_active(str(cfg.get("hotkey.mode")) == "toggle")
        self.overlay_switch.set_active(bool(cfg.get("ui.overlay", True)))
        self.launch_switch.set_active(bool(cfg.get("ui.launch_at_login", True)))
        self.sounds_switch.set_active(bool(cfg.get("ui.sounds", True)))
        if hasattr(self, "call_audio_switch"):
            self.call_audio_switch.set_active(bool(cfg.get("notetaker.system_audio", True)))
        if hasattr(self, "detect_switch"):
            self.detect_switch.set_active(bool(cfg.get("notetaker.auto_detect", True)))
        self._paint_mics()
        self._paint_language(str(cfg.get("stt.language", "auto")))
        theme = str(cfg.get("ui.theme", "light"))
        if hasattr(self, "theme_row"):
            choices = ["system", "light", "dark"]
            self._loading_settings = True
            self.theme_row.set_selected(choices.index(theme) if theme in choices else 1)
            self._loading_settings = False
        self._paint_data()
        self._paint_style_options()
        self._paint_cleanup_options()
        self._loading_settings = False
        self._refresh_dictionary()
        self._refresh_snippets()

    def _save_settings(self, _button=None, quiet: bool = False) -> None:
        cfg = config.Config.load()
        if self.shortcut_keys:
            cfg.set("hotkey.keys", list(self.shortcut_keys))
        cfg.set("hotkey.mode", "toggle" if self.mode_switch.get_active() else "hold")
        cfg.set("stt.backend", "wispr")
        languages = self._account().get("prefs") or {}
        codes = languages.get("output_languages") if isinstance(languages, dict) else None
        if isinstance(codes, list) and codes:
            cfg.set("stt.language", str(codes[0]))
        cfg.set("ui.overlay", bool(self.overlay_switch.get_active()))
        cfg.set("ui.launch_at_login", bool(self.launch_switch.get_active()))
        cfg.set("ui.sounds", bool(self.sounds_switch.get_active()))
        cfg.save()
        self._reload_daemon()
        if not quiet:
            self._toast("Saved")

    def _reload_daemon(self) -> None:
        try:
            ipc.request({"cmd": "reload"}, timeout=15)
        except ipc.IPCError:
            pass

    def _stop_daemon(self, quitting: bool = False) -> None:
        # On quit the poll timer can still fire once and spawn a fresh daemon,
        # which would leave a Flow Bar on screen after the app is gone.
        self._quitting = self._quitting or quitting
        try:
            ipc.request({"cmd": "shutdown"}, timeout=3)
        except Exception:  # noqa: BLE001
            pass
        self._daemon_started = False

    # -- account ----------------------------------------------------------- #

    def _refresh_account(self) -> None:
        auth = wispr_api.load_auth()
        if auth is None:
            self.account_email.set_text("Not signed in")
            self.account_plan.set_text("Sign in with your Wispr Flow account.")
            self.signin_button.set_visible(True)
            self.signout_button.set_visible(False)
            self.plan_pill.set_text("Offline")
            return

        email = auth.email or auth.name or "signed in"
        plan = (auth.plan or "Basic").strip()
        self.plan_pill.set_text(plan[:14])
        self.account_email.set_text(email)
        if auth.expired():
            if auth.refresh_token and time.monotonic() >= self._renew_next_at:
                self.account_plan.set_text("Renewing your session…")
                self.signin_button.set_visible(False)
            else:
                self.account_plan.set_text("Session expired — sign in again.")
                self.signin_button.set_label("Sign in again")
                self.signin_button.set_visible(True)
        else:
            self.account_plan.set_text(f"{plan} plan · session valid")
            self.signin_button.set_visible(False)
        self.signout_button.set_visible(True)

    def _login(self, _button=None) -> None:
        """Signing in always goes through the Flow sign-in canvas."""
        self._show_auth()
        self._start_login()

    def _start_login(self, _button=None) -> None:
        if self._login_busy:
            return
        self._login_busy = True
        self._login_url = ""
        self._login_cancel.clear()
        # Stays clickable but inert, so the waiting row keeps readable contrast.
        self.auth_button.add_css_class("waiting")
        self.auth_button.set_label("Waiting for your browser…")
        self.auth_copy.set_visible(False)
        self.auth_cancel.set_visible(True)
        self.signin_button.set_sensitive(False)
        self._set_auth_status("Opening wisprflow.ai…", busy=True)

        def event(level: str, message: str) -> None:
            GLib.idle_add(self._login_event, level, message)

        def run() -> None:
            try:
                auth = wispr_api.login(
                    on_event=event, cancelled=self._login_cancel.is_set
                )
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._login_done, None, str(exc))
                return
            GLib.idle_add(self._login_done, auth, None)

        threading.Thread(target=run, name="wispr-login", daemon=True).start()

    def _login_event(self, level: str, message: str) -> bool:
        if level == "url":
            self._login_url = message
            clipboard = Gdk.Display.get_default().get_clipboard()
            clipboard.set(message)
            self.auth_copy.set_visible(True)
            self._set_auth_status(
                "Approve the sign-in in your browser. The link is on your clipboard.",
                busy=True,
            )
        elif level == "browser":
            if message == "manual":
                self._set_auth_status(
                    "Open the sign-in link to approve this device.", busy=True
                )
        return False

    def _copy_login_url(self, _button=None) -> None:
        if not self._login_url:
            return
        Gdk.Display.get_default().get_clipboard().set(self._login_url)
        self._toast("Sign-in link copied")

    def _cancel_login(self, _button=None) -> None:
        if not self._login_busy:
            return
        self._login_cancel.set()
        self._set_auth_status("Cancelling…", busy=True)

    def _login_done(self, auth, error) -> bool:
        self._login_busy = False
        self._login_cancel.clear()
        self.auth_button.remove_css_class("waiting")
        self.auth_button.set_sensitive(True)
        self.auth_button.set_label("Continue in browser")
        self.auth_copy.set_visible(False)
        self.auth_cancel.set_visible(False)
        self.signin_button.set_sensitive(True)
        self.signin_button.set_label("Sign in")
        if error:
            self.account_plan.set_text("Sign-in failed")
            cancelled = "cancel" in error.lower()
            self._set_auth_status(
                "Sign-in cancelled." if cancelled else f"Could not sign in — {error}"[:180]
            )
            return False
        self._set_auth_status("Signed in.", busy=False)
        self._renew_next_at = 0.0
        self.auth_status_box.set_visible(False)
        self._reload_daemon()
        self._ensure_daemon()
        self._refresh_account()
        self._refresh_account_data(force=True)
        self._sync_gate()
        self._toast(f"Signed in as {getattr(auth, 'email', '') or 'your account'}")
        return False

    def _logout(self, _button=None) -> None:
        if self._login_busy:
            self._login_cancel.set()
        wispr_api.clear_auth()
        with self._server_lock:
            self._server_cache = {}
            self._server_cache_at = 0.0
        # Signed out there is nothing to dictate with, so the shortcut daemon
        # and its listening ribbon go away instead of failing on every press.
        self._stop_daemon()
        self._refresh_account()
        self._show_auth("You are signed out. Sign in to dictate again.")
        self._toast("Signed out")

    # -- daemon / status --------------------------------------------------- #

    def _ensure_daemon(self) -> None:
        if self._quitting or ipc.is_running() or self._daemon_started:
            return
        # The cloud engine needs an account; a signed-out app stays a sign-in
        # window. The local whisper backend keeps working without one.
        if self._needs_account() and wispr_api.load_auth() is None:
            return
        exe = self._whispr_exe()
        if exe is None:
            self._toast("whispr is not installed; run ./install.sh")
            return
        try:
            subprocess.Popen(
                [exe, "up"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._daemon_started = True
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not start daemon: {exc}")

    def _adapt_chrome(self) -> None:
        """Keep the sidebar's footer reachable in a short window.

        The promo card is the only part of the column that is not navigation;
        below ~760px tall the nav, footer and card no longer fit together, and
        the sidebar scrolled mid-row — Settings and Help looked cut off. Drop
        the card instead of clipping a row.
        """
        card = getattr(self, "promo_card", None)
        if card is None:
            return
        height = self.get_height()
        if height <= 0:
            return
        # Three steps, measured against the column's real needs: full 773px,
        # compact ~625px, navigation only ~590px.
        full = height >= 850
        compact = 720 <= height < 850
        if card.get_visible() != (full or compact):
            card.set_visible(full or compact)
        for part in (getattr(self, "promo_body", None), getattr(self, "promo_button", None)):
            if part is not None and part.get_visible() != full:
                part.set_visible(full)
        link = getattr(self, "promo_link", None)
        if link is not None and link.get_visible() != (compact and not full):
            link.set_visible(compact and not full)
        # Even without the card, a very short window has no room for the invite
        # links and still clipped Settings/Help. Navigation wins.
        show_invites = height >= 800
        for link in getattr(self, "invite_links", []):
            if link.get_visible() != show_invites:
                link.set_visible(show_invites)

    def _fit_sidebar(self) -> None:
        """Drop the sidebar when the window is too narrow to hold it and a page.

        The sidebar is 298px of the window, and the widest page (Settings) needs
        708px of its own, so below roughly 1010px the stack is allocated wider
        than the window and GTK clips the right edge of every page. The header
        keeps a toggle, so the navigation is one click away instead.
        """
        if not getattr(self, "_sidebar_auto", False):
            return
        sidebar = getattr(self, "sidebar", None)
        if sidebar is None:
            return
        width = self.get_width()
        if width <= 0:
            return
        want = width >= self.SIDEBAR_MIN_WINDOW
        if sidebar.get_visible() != want:
            sidebar.set_visible(want)

    SIDEBAR_MIN_WINDOW = 1010

    def _poll(self) -> bool:
        self._fit_sidebar()
        self._fit_home_columns()
        self._adapt_chrome()
        try:
            status = ipc.request({"cmd": "status"}, timeout=2.0)
        except Exception:
            status = None
        if status is None:
            self._daemon_started = False
            self._ensure_daemon()
            self._apply_status(None)
        else:
            self._apply_status(status)
        return True

    def _apply_status(self, status: dict | None) -> None:
        if not status:
            # With no daemon there is no dictation state to report, and the
            # Windows client shows nothing at rest. A permanent "Starting"
            # pill in the corner was just noise; the app keeps retrying and
            # mentions it once in the notifications list instead.
            self.state_button.set_visible(False)
            self._status_misses += 1
            if self._status_misses == 6 and not self._quitting:
                self._note_event(
                    "The Flow Bar is not running. Press your shortcut to start it."
                )
            return
        self._status_misses = 0

        state = str(status.get("state", "idle"))
        raw_keys = str(status.get("hotkey") or "KEY_RIGHTCTRL")
        pretty = shortcut_mod.pretty(raw_keys.split("+"))

        self.state_button.set_visible(state != "idle")
        if state == "recording":
            self.state_dot.set_css_classes(["dot", "live"])
            self.state_label.set_text("Listening")
            self.state_hint.set_text("Esc to cancel")
        elif state == "processing":
            self.state_dot.set_css_classes(["dot", "busy"])
            self.state_label.set_text("Cleaning up")
            self.state_hint.set_text("")
        else:
            self.state_dot.set_css_classes(["dot"])
            self.state_label.set_text("Ready")
            if status.get("error"):
                self.state_hint.set_text("Check setup")
                self.state_label.set_text("Needs attention")
            else:
                self.state_hint.set_text("")
                self.state_button.set_tooltip_text(f"Dictate with {pretty}")

        if self._last_state != "idle" and state == "idle":
            self._refresh_home_history()
            self._refresh_insights()
        self._last_state = state

    # -- actions ----------------------------------------------------------- #

    def _install_actions(self, app: Adw.Application) -> None:
        logs = Gio.SimpleAction.new("logs", None)
        logs.connect("activate", lambda *_: self._open_logs())
        app.add_action(logs)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: app.quit())
        app.add_action(quit_action)

    def _open_logs(self, *_args) -> None:
        folder = config.cache_dir()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            Gtk.show_uri(self, "file://" + str(folder), 0)
        except Exception:
            self._toast(f"Logs: {folder}")

    def _toggle(self, _button=None) -> None:
        try:
            reply = ipc.request({"cmd": "toggle"}, timeout=5)
        except ipc.IPCError as exc:
            self._toast(str(exc))
            self._ensure_daemon()
            return
        if not reply.get("ok") and reply.get("message"):
            self._toast(str(reply["message"]))

    def _copy_last(self, _button=None) -> None:
        try:
            status = ipc.request({"cmd": "status"}, timeout=2)
        except ipc.IPCError:
            return
        text = str(status.get("last_text") or "")
        if text:
            self._copy_text(text)

    def _insert_last(self, _button=None) -> None:
        try:
            status = ipc.request({"cmd": "status"}, timeout=2)
        except ipc.IPCError:
            return
        text = str(status.get("last_text") or "")
        if not text:
            return
        try:
            ipc.request({"cmd": "inject", "text": text}, timeout=10)
            self._toast("Inserted into the focused window")
        except ipc.IPCError as exc:
            self._toast(str(exc))

    def _copy_text(self, text: str) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            self._toast("Copied")

    def _go(self, name: str) -> None:
        if name == "help":
            self.stack.set_visible_child_name("help")
        else:
            self.stack.set_visible_child_name(name)
        # A note lives under Notetaker, so the nav keeps that item lit while a
        # note is open instead of clearing the selection.
        highlight = "notetaker" if name == "note" else name
        for key, button in self._nav_buttons.items():
            if key == highlight:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")
        if not self.sidebar.get_visible():
            self.sidebar.set_visible(True)

    def _page_changed(self) -> None:
        name = self.stack.get_visible_child_name()
        self._adapt_chrome()
        self._refresh_account_data()
        if name == "home":
            self._history_signature = None
            self._refresh_home_history()
        elif name == "insights":
            self._refresh_insights()
        elif name == "dictionary":
            self._refresh_dictionary()
        elif name == "snippets":
            self._refresh_snippets()
        elif name == "notetaker":
            self._refresh_notes()
        elif name == "style":
            cfg = config.Config.load()
            self._paint_style(str(cfg.get("format.style", "default")))

    # -- account data ------------------------------------------------------ #

    def _refresh_account_data(self, force: bool = False) -> None:
        """Pull insights, preferences and the dictionary from the account."""
        if wispr_api.load_auth() is None:
            return
        with self._server_lock:
            fresh = self._server_cache and time.time() - self._server_cache_at < 20
            if self._server_loading or (fresh and not force):
                return
            self._server_loading = True

        def work() -> None:
            calls = {
                "insights": flow.insights,
                "heatmap": flow.insights_heatmap,
                "stats": flow.stats,
                "prefs": flow.preferences,
                "dictionary": flow.dictionary,
            }
            data: dict[str, object] = {}
            empty: dict[str, object] = {"dictionary": []}
            with ThreadPoolExecutor(max_workers=len(calls)) as pool:
                futures = {name: pool.submit(fn) for name, fn in calls.items()}
                for name, future in futures.items():
                    try:
                        data[name] = future.result(timeout=30)
                    except Exception:
                        data[name] = empty.get(name, {})
            GLib.idle_add(self._apply_account_data, data)

        threading.Thread(target=work, name="account-data", daemon=True).start()

    def _apply_account_data(self, data: dict) -> bool:
        with self._server_lock:
            self._server_cache = data
            self._server_cache_at = time.time()
            self._server_loading = False
        items = data.get("dictionary") or []
        if isinstance(items, list):
            self._dictionary_items = self._merge_local_items(items)
            self._snippet_items = [
                i for i in self._dictionary_items if i.get("is_snippet")
            ]
        prefs = data.get("prefs") or {}
        if isinstance(prefs, dict) and prefs:
            self._apply_preferences(prefs)
        self._update_home_stats(self._local_stats())
        self._refresh_insights()
        self._paint_data()
        name = self.stack.get_visible_child_name()
        if name == "dictionary":
            self._refresh_dictionary()
        elif name == "snippets":
            self._refresh_snippets()
        return False

    def _account(self) -> dict:
        with self._server_lock:
            return dict(self._server_cache)

    def _paint_data(self) -> None:
        prefs = self._account().get("prefs") or {}
        if not isinstance(prefs, dict) or not hasattr(self, "cloud_switch"):
            return
        self._loading_settings = True
        self.cloud_switch.set_active(bool(prefs.get("cloud_sync", True)))
        # One setting in two spellings, exactly as their client derives it.
        shared = flow.share_text_enabled(prefs)
        self.privacy_switch.set_active(not shared)
        self.share_switch.set_active(shared)
        retention = str(prefs.get("notetaker_transcript_retention") or "never_delete")
        values = [value for value, _label, _days in self.RETENTION]
        if retention in values:
            self.retention_row.set_selected(values.index(retention))
        self._loading_settings = False
        languages = prefs.get("output_languages") or []
        code = "auto"
        if isinstance(languages, list) and languages:
            code = str(languages[0])
        self._paint_language(code)

    def _apply_preferences(self, prefs: dict) -> None:
        styles = prefs.get("personalization_styles") or {}
        if isinstance(styles, dict):
            self._style_choice = str(styles.get("other") or "default")
        self._cleanup_choice = str(prefs.get("auto_cleanup_level") or "light")
        self._paint_style_options()
        self._paint_cleanup_options()
        self._loading_settings = False

    @staticmethod
    def _local_stats() -> dict:
        try:
            store = history_mod.History()
            return store.stats()
        except Exception:
            return {"count": 0, "seconds": 0, "words": 0}

    def _server_insights(self) -> dict:
        data = self._account().get("insights") or {}
        return data if isinstance(data, dict) else {}

    def _server_stats(self) -> dict:
        data = self._account().get("stats") or {}
        return data if isinstance(data, dict) else {}

    def _toast(self, message: str) -> None:
        """Show one short-lived message, replacing whatever was on screen.

        Slider and option saves fire per click, so identical repeats within a
        couple of seconds are dropped; a genuinely new message dismisses the
        previous toast instead of stacking on top of it, and it always times
        out on its own rather than asking to be closed.
        """
        text = str(message)[:160]
        now = time.monotonic()
        if text == self._toast_text and now - self._toast_at < 2.5:
            return
        self._toast_text, self._toast_at = text, now
        toast = Adw.Toast.new(text)
        toast.set_timeout(3)
        self.toasts.dismiss_all()
        self.toasts.add_toast(toast)

    # -- debug ------------------------------------------------------------- #

    def _debug_layout(self) -> bool:
        surface = self.get_surface()
        print(
            "layout window=%sx%s surface=%sx%s card=%sx%s sidebar=%sx%s page=%s visible=%s"
            % (
                self.get_width(),
                self.get_height(),
                surface.get_width() if surface else -1,
                surface.get_height() if surface else -1,
                self.stack.get_width(),
                self.stack.get_height(),
                self.sidebar.get_width(),
                self.sidebar.get_height(),
                self.stack.get_visible_child_name(),
                self.state_label.get_text(),
            ),
            file=sys.stderr,
            flush=True,
        )
        try:
            ok, rect = self.shortcut_button.compute_bounds(self)
            if ok:
                print(
                    "shortcut-field x=%s y=%s w=%s h=%s"
                    % (rect.get_x(), rect.get_y(), rect.get_width(), rect.get_height()),
                    file=sys.stderr,
                    flush=True,
                )
        except Exception:
            pass
        return False


class WisprApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: MainWindow | None = None
        self.connect("activate", self._activate)
        self.connect("shutdown", self._shutdown)

    def _activate(self, *_args) -> None:
        if self.window is None:
            self.window = MainWindow(self)
        self.window.present()

    def _shutdown(self, *_args) -> None:
        """Quitting Flow takes the Flow Bar with it, like quitting on Windows.

        The pill lives in the daemon, so the daemon goes too; launch at login
        brings both back with the next session.
        """
        if self.window is not None:
            self.window._stop_daemon(quitting=True)


def _apply_autostart() -> None:
    """Keep the login item in step with ui.launch_at_login."""
    from whispr import cli as cli_mod

    want = bool(config.Config.load().get("ui.launch_at_login", True))
    try:
        if cli_mod.autostart_enabled() != want:
            cli_mod.set_autostart(want)
    except OSError:
        pass


def main() -> int:
    config.ensure_dirs()
    _apply_autostart()
    GLib.set_prgname("wispr-flow")
    GLib.set_application_name("Wispr Flow")
    try:
        # The real app is light-only; the window palette is its cream canvas.
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
    except Exception:
        pass
    try:
        Gtk.Window.set_default_icon_name("wisprflow")
        # Windows/macOS show minimise, maximise and close together.
        Gtk.Settings.get_default().set_property(
            "gtk-decoration-layout", ":minimize,maximize,close"
        )
    except Exception:
        pass
    app = WisprApp()
    return int(app.run(sys.argv))


if __name__ == "__main__":
    sys.exit(main())
