# Third-party notices and attribution

This file covers the components the Software builds on and the marks it refers
to. It is part of the distribution: keep it if you fork or redistribute.

## Trademarks

**Wispr**, **Wispr Flow** and the Flow waveform logo are trademarks or registered
trademarks of Wispr AI. They appear in this project only to describe what the
Software interoperates with and which accounts it signs in to. No affiliation,
sponsorship, endorsement or licence is claimed or granted.

**This project ships none of Wispr AI's brand assets.** The launcher icon
(`assets/whispr.png`, drawn from `assets/whispr-icon.svg`) and the wordmark
(`assets/whispr-mark*.svg`) are original artwork owned by this project and
covered by the MIT licence. The application id `io.github.matrixzockt.Whispr`,
the desktop entry and the window title are the project's own; they do not claim
Wispr AI's namespace, and they were deliberately changed away from it. Wispr's
name appears in the code and the UI only where the software has to say which
service it signs in to or where a transcript came from — never as this
product's name.

## Runtime and build dependencies

| Component | Licence | Used for |
|---|---|---|
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | MIT | optional local speech engine (built from source, not vendored) |
| [OpenAI Whisper model weights](https://huggingface.co/ggerganov/whisper.cpp) | MIT (weights) | optional local models, downloaded by the installer |
| [PyGObject](https://pygobject.gnome.org/) | LGPL-2.1-or-later | GTK bindings |
| [GTK 4](https://gtk.org/) | LGPL-2.1-or-later | desktop UI |
| [libadwaita](https://gnome.pages.gitlab.gnome.org/libadwaita/) | LGPL-2.1-or-later | window chrome, widgets |
| [gtk4-layer-shell](https://github.com/wmww/gtk4-layer-shell) | MIT | the on-screen Flow Bar |
| [pycairo](https://pycairo.readthedocs.io/) | LGPL-2.1 / MPL-1.1 | drawing the Flow Bar |
| [evdev](https://python-evdev.readthedocs.io/) | BSD-3-Clause | global hotkey listener |
| [Inter](https://rsms.me/inter/) (if installed) | SIL Open Font License 1.1 | UI typeface |
| `parec` / `pactl` (PipeWire, PulseAudio) | MIT / LGPL | audio capture |
| `wl-clipboard`, `ydotool`, `wtype`, `xdotool`, `grim`, `tesseract` | GPL-2.0/3.0, MIT, BSD | clipboard, insertion, screen context — invoked as separate programs, not linked |

None of these are modified by this project. Nothing here changes their licences,
and where a dependency's licence conflicts with MIT (the LGPL components), the
LGPL terms govern that component.

## No Wispr AI material

This repository contains no Wispr AI source code, no compiled Wispr binaries, no
proprietary models, fonts, icons or other assets. It speaks to their public API over
HTTPS with the account holder's own credentials. Endpoint names, request shapes
and enum values are reproduced as facts of interoperability, not as copied code.

## If you fork this

Nothing here needs to be stripped of another company's branding — that has
already been done, and the two places a user sees an identity (the launcher entry
and the icon) are the project's own:

- `assets/whispr-icon.svg` → `assets/whispr.png` — the launcher icon;
- `assets/whispr-mark.svg`, `assets/whispr-mark-dark.svg` — the in-app wordmark;
- the product name in `whispr/cli.py`'s desktop entries (`Name=Whispr`), the
  application id in `whispr/app.py` and the window title.

If you fork, keep it that way: use your own name and icon, and refer to Wispr Flow
only descriptively ("signs in to your Wispr Flow account"). Don't rename your fork
to theirs, don't reuse their marks, and don't advertise it as an official or
endorsed client — those are the things that turn a takedown into a claim.

## Reporting a problem

If you hold rights in something included here and want it changed or removed,
open an issue on the repository — see section 8 of [DISCLAIMER.md](DISCLAIMER.md).
