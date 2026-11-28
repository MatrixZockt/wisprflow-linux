# Third-party notices and attribution

This file covers the components the Software builds on and the marks it refers
to. It is part of the distribution: keep it if you fork or redistribute.

## Trademarks

**Wispr**, **Wispr Flow** and the Flow waveform logo are trademarks or registered
trademarks of Wispr AI. They appear in this project only to describe what the
Software interoperates with and which accounts it signs in to. No affiliation,
sponsorship, endorsement or licence is claimed or granted.

**The marks in this repository are Wispr AI's, not ours.** The waveform in
`assets/flow-mark*.svg`, the `Flow` wordmark and the launcher icon
`assets/wisprflow.png` are trademarks or brand assets of Wispr AI. They are
included for visual identification only: this client exists to sign users in to
Flow, so it wears the name and mark of the product on its sign-in screen, the
way any unofficial client does. **They are not covered by this project's
personal-use licence** (which grants no trademark rights at all). If you fork or redistribute this, replace them with your own artwork
(see "If you fork this" below) — a redistributor who keeps them is the one
taking the trademark risk, not the original author.

What *is* this project's own is the application id `io.github.matrixzockt.WisprFlow`,
the desktop entry's WM class and the code. Those do not claim Wispr AI's
namespace.

## Runtime and build dependencies

| Component | Licence | Used for |
|---|---|---|
| [Figtree](https://github.com/erikdkennedy/figtree) | SIL OFL 1.1 | the bundled UI font (`assets/fonts/Figtree-Variable.ttf`); its licence ships alongside it as `assets/fonts/OFL.txt` |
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
and where a dependency's licence conflicts with this project's (the LGPL components), the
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

Everything a user sees of another company is in four places, and all four are
swappable:

- `assets/wisprflow.png` — the launcher icon;
- `assets/flow-mark.svg`, `assets/flow-mark-dark.svg` — the waveform beside the
  wordmark on the sign-in card and in the sidebar;
- the `Flow` wordmark labels in `whispr/app.py` (`auth-wordmark`, `wordmark`);
- the product name in `whispr/cli.py`'s desktop and autostart entries
  (`Name=Wispr Flow`) and the window title in `whispr/app.py`.

Those are the marks the licence does not cover. Swap them for your own artwork
and your own name and nothing in this repository is anybody else's brand.
Whatever you do: don't advertise a fork as official or endorsed, don't take money
for it, and stop the moment Wispr AI asks — those three are what keep the worst
case a takedown instead of a claim.

## Reporting a problem

If you hold rights in something included here and want it changed or removed,
open an issue on the repository — see section 8 of [DISCLAIMER.md](DISCLAIMER.md).
