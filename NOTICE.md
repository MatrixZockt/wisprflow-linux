# Third-party notices and attribution

This file covers the components the Software builds on and the marks it refers
to. It is part of the distribution: keep it if you fork or redistribute.

## Trademarks

**Wispr**, **Wispr Flow** and the Flow waveform logo are trademarks or registered
trademarks of Wispr AI. They appear in this project only to describe what the
Software interoperates with and which accounts it signs in to. No affiliation,
sponsorship, endorsement or licence is claimed or granted.

The waveform mark drawn in `assets/flow-mark*.svg` and the launcher icon derived
from `assets/wisprflow.png` are included for visual identification only. They are
not covered by this project's MIT licence, and a redistributor who wants to avoid
using another company's brand should replace them (see "Replacing the brand
assets" below).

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
proprietary models, fonts or other assets. It speaks to their public API over
HTTPS with the account holder's own credentials. Endpoint names, request shapes
and enum values are reproduced as facts of interoperability, not as copied code.

## Replacing the brand assets

To ship this without another company's marks, replace:

- `assets/flow-mark.svg`, `assets/flow-mark-dark.svg` — the waveform in the sign-in
  card and the sidebar wordmark;
- `assets/wisprflow.png` — the launcher icon;
- the product name in `whispr/cli.py`'s desktop entries (`Name=Wispr Flow`) and
  the wordmark label in `whispr/app.py`.

The desktop entry name and the icon are the two places a user most directly sees
another company's brand, so they matter most.

## Reporting a problem

If you hold rights in something included here and want it changed or removed,
open an issue on the repository — see section 8 of [DISCLAIMER.md](DISCLAIMER.md).
