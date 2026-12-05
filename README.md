# Wispr Flow for Linux

**An unofficial Linux desktop client for Wispr Flow.** Hold a key, talk
naturally, and text appears in whatever app has focus — using your own Wispr
Flow account, their real dictation backend, and a native GTK4 window. No Wine,
no Windows VM, no re-implementation of the model.

> Searching for _Wispr Flow Linux_, _wisprflow for Linux_, a Linux dictation app,
speech-to-text with a global hotkey, or an offline Whisper typing tool? That is
what this is. It is a third-party client — not Wispr AI's product.

|  |  |
|---|---|
| **What it is** | A GTK4 / Libadwaita desktop app plus a background daemon |
| **Works on** | Wayland and X11, any desktop (GNOME, KDE, Hyprland, Sway, …) |
| **Types into** | Any window with a text cursor, via `wtype`, `xdotool` or the clipboard |
| **Uses** | Your own Wispr Flow plan through their `/llm/dictation` endpoint |
| **Also** | Snippets, a personal dictionary, Notetaker, per-app styles, transforms |
| **Fully offline mode** | `stt.backend = "whispercpp"` — local Whisper, nothing leaves the machine |
| **License** | Source-available, personal use only, no resale — see [LICENSE](LICENSE) |

![The Wispr Flow window on Linux: dictation history on the left, the Your Insights card on the right](docs/window-home.png)

## Screenshots

Everything here is this client running on Linux, rendered from a test profile
with sample dictations — no mockups, no borrowed Mac screenshots. The window
above is **Home**: a greeting, history grouped by day in one outlined card, and
your total words, pace and streak in the Insights card on the right.

**Notetaker** — one recorder bar, the next meetings pulled from your calendar,
and every note whose transcript and summary the account has already written.

![The Notetaker page](docs/window-notetaker.png)

**A note** — opened full-width the way the hub opens a meeting: the people on
the call, then **Summary** and **Transcript** as two separate surfaces, so the
summary never runs into the conversation. The summary keeps its own headings
and bullets, and the transcript groups consecutive turns by speaker, each with
a colour and the timestamp it started at.

![A note's summary: title, speakers, and the summary as headings and bullets](docs/note.png)

![The same note's transcript, grouped by speaker with timestamps](docs/note-transcript.png)

**Insights** — words per minute, dictations and total words, where you dictate,
and the streak heatmap, read from your own history.

![The Insights page](docs/insights.png)

**The Flow Bar** — the pill the daemon draws over the desktop with GTK4
layer-shell: a quiet line at rest, a live meter while you speak, a spinner while
it transcribes, then the result.

![The Flow Bar in four states: resting, recording, transcribing, inserted](docs/flow-bar.png)

```
 hold Right Ctrl ──▶ mic (PipeWire) ──▶ api.wisprflow.ai /llm/dictation ──▶ paste into any window
      ▲                                                                            │
      └────── overlay: resting line ▶ black capsule, live bars · Inserted ────────┘
```

Also included: a fully offline mode using **whisper.cpp** (the actual OpenAI
Whisper weights, compiled for your GPU) for when you want nothing to leave the
machine.

> **Unofficial client — read [DISCLAIMER.md](DISCLAIMER.md) before you install.**
> This project is not affiliated with, endorsed by, or supported by Wispr AI.
> It signs in with your own account through their own device-code flow and calls
> the same private endpoints their desktop app calls, identifying itself as their
> Windows build because the API has no Linux value. Those endpoints are private,
> so they can change without notice, and **using a third-party client may breach
> their terms of service and put your account at risk** — up to suspension. If you
> need a guaranteed-blessed setup, use their official Windows/Mac app. Set
> `stt.backend = "whispercpp"` for a fully independent, fully open-source path
> that never touches their servers.
>
> "Wispr" and "Wispr Flow" are trademarks of Wispr AI; they are used here only to
> describe compatibility. No licence to their marks, logos or code is granted —
> see [NOTICE.md](NOTICE.md).

## What it does (and how it compares)

| Wispr Flow on macOS/Windows | this client on Linux |
|---|---|
| Hold-to-talk in every app | ✅ global push-to-talk via `evdev` — terminals, browsers, games, Electron, anything with a cursor |
| Their server-side model and formatting | ✅ the same `api.wisprflow.ai` dictation endpoint, with your login |
| Removes fillers, adds punctuation | ✅ server-side, exactly as on Mac/Windows |
| Personal vocabulary | ✅ `whispr vocab add` — sent as `dictionary_context`; also biases the local engine |
| Snippets | ✅ `whispr snippet add "my calendar link=https://cal.com/me"` |
| Tone per app (formal / casual) | ✅ `format.style` → `personalization_style_settings` (default, formal, casual, veryCasual) |
| 100+ languages | ✅ their language detection, or pin one with `stt.language` |
| Works with no plugins | ✅ raw input events + clipboard/key injection |
| Login | ✅ browser device-code flow (`whispr login`), stored owner-only |
| Local/offline operation | ✅ `stt.backend = "whispercpp"` runs real Whisper on your GPU |
| Mobile apps, team sync, AI notetaker, meeting recording | ❌ out of scope — this is the dictation workflow |

The default engine is **Wispr Flow's production backend**: audio is encoded as
16 kHz mono WAV, signed with your access token, and posted to
`https://api.wisprflow.ai/llm/dictation`. The response carries `asr_text`,
`llm_text`, the detected language and per-stage timings, and the cleaned
`llm_text` is what gets inserted. A ten-second clip typically comes back in
roughly 3 seconds.

For offline use, **whisper.cpp** — the reference C/C++ implementation of
OpenAI's Whisper — is built locally with CUDA, Vulkan or CPU and keeps the model
resident in memory.

## Requirements

| Component | Notes |
|---|---|
| Linux | Wayland (Hyprland, Sway, KDE, GNOME) or X11 |
| Audio | PipeWire or PulseAudio (`parec`, `pactl`) |
| Build (offline mode only) | `cmake`, `g++`, `git`; `nvcc` for CUDA or `glslc` for Vulkan |
| Hotkey | your user in the `input` group |
| Insertion | clipboard + `ydotool` paste chord (instant, layout-proof); `wtype`/`xdotool` fallbacks |
| Clipboard | `wl-clipboard` or `xclip` |
| Speed (optional) | `ffmpeg` — uploads dictation as Opus instead of WAV, about a twentieth of the bytes; without it the WAV is sent |
| Overlay | `python-gobject`, `gtk4`, `gtk4-layer-shell`, `pycairo` |
| Python | 3.10+ (installer builds a 3.12 venv with `uv`) |

Arch / CachyOS:

```bash
sudo pacman -S --needed base-devel cmake git cuda pipewire-pulse libpulse \
  wtype wl-clipboard python-gobject gtk4 gtk4-layer-shell pycairo uv
sudo usermod -aG input "$USER"    # log out and back in
```

No NVIDIA? The same commands work with `vulkan-icd-loader` + `shaderc`
(`glslc`) or with `./install.sh --cpu`.

## Install

```bash
git clone https://github.com/MatrixZockt/wisprflow-linux.git whispr && cd whispr
./install.sh                 # venv + `whispr` on PATH (add --local-whisper for offline)
whispr login                 # opens wisprflow.ai, approve, done
whispr doctor                # hotkey, mic, insertion, account
whispr test                  # record 4 seconds and print the transcript
whispr up                    # start the daemon (or ./install.sh --service)
```

`whispr login` uses the same device-code handshake as the desktop app: it opens
`https://wisprflow.ai/login?device_code=…` in your browser, waits for approval,
and writes the session to `~/.config/whispr/auth.json` with mode `0600`. Nothing
else is stored, and no password ever touches this app.

The desktop app (`wispr-flow`) opens on the same sign-in screen and stays there
until an account is connected; **Sign out** in Settings → Account returns to it
and stops the dictation daemon. There is no registration in the app — it is an
unofficial client, so accounts are created on [wisprflow.ai](https://wisprflow.ai).

Want the offline engine too? `./install.sh --local-whisper` builds whisper.cpp
(native CUDA/Vulkan/CPU) and fetches `large-v3-turbo`. `--no-model` skips the
574 MB download and `--cpu` forces a CPU-only build for that engine.

`./install.sh --service` installs a systemd user unit so dictation starts with
your session.

## Use

Hold **Right Ctrl**, speak, release. Text lands at the cursor.

| Command | What it does |
|---|---|
| `wispr-flow` | open the desktop app (the **Wispr Flow** entry in your app launcher) |
| `whispr desktop` | reinstall the launcher entry, icon and daemon autostart (`--remove`) |
| `whispr login` | sign in to Wispr Flow (`--force` to re-auth) |
| `whispr account` | show the signed-in account, token lifetime and backend |
| `whispr logout` | delete the stored session |
| `whispr toggle` | start/stop without the hotkey (bind it in your compositor) |
| `whispr status` | daemon state, engine, device, latency, history stats |
| `whispr history` | recent dictations (`-n 50`, `-s word`, `-c <id>` copies) |
| `whispr last --inject` | re-insert the previous dictation |
| `whispr cancel` | discard the recording (or press `Esc` while talking) |
| `whispr test` | mic + model round-trip, prints raw and cleaned text |
| `whispr doctor` | every dependency, permission and backend, with fixes |
| `whispr model --list` | available Whisper models and what is on disk |
| `whispr vocab add Hyprland NVIDIA` | teach names and jargon |
| `whispr snippet add "my email=me@example.com"` | spoken shortcuts |
| `whispr config --set format.style=casual` | change a setting (hot-reloads) |
| `whispr logs -f` | follow daemon logs |

### Desktop app

`whispr desktop` (run by the installer) adds a **Wispr Flow** entry to your app
launcher with the Flow icon, plus an XDG autostart entry that starts the
dictation daemon at login. The entry is named after the GTK application id
(`io.github.matrixzockt.WisprFlow.desktop`) so Wayland panels match the running
window to it,
and it launches through `~/.local/bin/wispr-flow` — a path without spaces, which
is what app menus that probe `Exec` need. The icon is installed as both a
256 px image and a scalable SVG, so docks stay sharp when they scale it up.

The window and the Flow Bar both announce themselves as **Wispr Flow**: the
window carries the application id above, so panels match it to the launcher
entry and show the Flow icon and name, and the pill — a separate `python3`
process drawing a layer surface — sets its program name to `wispr-flow` and its
title to `Wispr Flow`. A bare `Gtk.Window` reports neither, and a taskbar then
falls back to the process name, which is how such a window ends up labelled
**Python 3** instead of the app it belongs to.

That login item is on by default, the way Flow registers a new Windows machine,
and **Settings → System → Launch app at login** (`ui.launch_at_login`) writes or
removes it. Quitting the app takes the Flow Bar with it: closing the window stops
the daemon, and the next sign-in brings both back.

The window follows the desktop Hub as it ships on macOS and Windows: the `Flow`
wordmark with your plan pill, the sidebar (Home, Notetaker, Insights, Dictionary,
Snippets, Style, Transforms, Scratchpad), the usage card, and a near-white content
pane with outlined cards. The top bar holds the account button, a light/dark
toggle and a notification bell. Pages:

- **Home** — a greeting, history grouped by day in one outlined card with a time
  column, and your totals on the right (words, dictations, wpm, streak) plus a
  Notetaker card; hover a row for copy, click it to copy the text
- **Notetaker** — record a meeting or a thought; the microphone and the call's
  other side are mixed into one track and uploaded through your Flow meeting
  pipeline (`/api/v1/meetings/*`), and the refined transcript with speaker
  labels plus the server's summary come back into Notes. When a call app starts
  using the microphone, the page offers to record
- **Insights** — words per minute, totals, where you dictate and a streak
  heatmap read from your account (`/history/stats`, `/api/v1/insights`)
- **Dictionary** and **Snippets** — the account dictionary
  (`/api/v1/dictionary/personal`), used by the formatter on the next dictation
- **Transforms** — copy text in any app, then run one of the presets Flow itself
  suggests (`/api/v1/transform/suggestions`) or type an instruction such as
  "Translate to German" into the transform box; both run on their stream
  endpoint and the rewrite is put back on the clipboard
- **Scratchpad** — a local notes page that saves as you type
- **Style** — per-category style and auto cleanup level on your account
  (`personalization_styles`, `auto_cleanup_level`)
- **Settings** — a two-pane dialog: General, Notetaker, System, Data & Privacy,
  Account, About, all writing the same preference fields their client writes

The moon button swaps the whole window to a dark palette and remembers the
choice (`ui.theme`). The bell keeps a short list of dictation and Notetaker
events, with an unread badge until you open it.

Clicking the **Shortcut** field turns it into a recorder: it shows *Input your
shortcut*, you press the keys you want (a modifier released on its own, like
Right Ctrl, is a valid shortcut), Escape cancels. **Super** is recorded too —
Super on its own or a chord such as Super + D. Changes save immediately and
reload the daemon. The app starts the daemon itself if it is not already
running, so `whispr daemon` is never required.

While the recorder is open it reads the keyboards directly (`/dev/input`)
instead of relying on its window, so tapping Super still records even though
that tap opens your desktop's own menu and takes focus away from Flow. If the
daemon is not running, the app reads the keyboards itself the same way, and
only falls back to the window when the devices cannot be read at all.

Flow listens to the keyboard rather than owning it, so a Super chord also
reaches your desktop: Super alone can open the launcher and Super + a key can
trigger the binding your compositor already has.

### Hyprland

```conf
exec-once = whispr up
# Optional second shortcut if you don't want to hold Right Ctrl:
bind = SUPER, D, exec, whispr toggle
```

Sway: `exec whispr up`. GNOME/KDE: install with `--service`.

## Configuration

`~/.config/whispr/config.toml` (created on first run).

```toml
[hotkey]
keys = ["KEY_RIGHTCTRL"]   # any chord: ["KEY_LEFTMETA", "KEY_SPACE"]
mode = "hold"              # or "toggle"

[audio]
source = ""                # empty = system default; see `whispr devices`

[stt]
backend = "wispr"          # wispr (their servers) | whispercpp | faster | remote
wispr_timeout = 45         # seconds per dictation request
chunk_seconds = 20.0       # long takes are sent in pieces this long (0 = never)
upload_format = "opus"     # opus (small, fast, needs ffmpeg) or wav
upload_bitrate = 24        # kbps for the Opus upload
language = "auto"          # or en, de, fr, es, ... (100+)

# Only used by the offline whisper.cpp engine:
model = "large-v3-turbo-q5_0"
device = "auto"            # auto | cuda | cpu
initial_prompt = ""        # extra context for names and acronyms

[format]
remove_fillers = true
collapse_repeats = true
smart_punctuation = true
voice_commands = true      # "new paragraph", "new line", "bullet point"
style = "default"          # default | formal | casual | very_casual
per_app = [["kitty", "very_casual"], ["code", "formal"]]
dictionary = ["Hyprland", "PipeWire"]
replacements = [["pipe wire", "PipeWire"]]

[inject]
method = "auto"            # auto | paste | type | ydotool | xdotool
terminal_paste_shortcut = "ctrl+shift+v"
# Terminals this desktop cannot name for us (COSMIC Terminal is built in):
terminal_classes = ["com.system76.CosmicTerm"]

[ui]
overlay = true
sounds = true
volume = 0.35

[snippets]
"my calendar link" = "https://cal.com/me"
"my address" = "1 Main Street, Springfield"
```

### The Wispr Flow backend

The default path sends audio to Wispr Flow and gets their formatted transcript
back. Audio is only held in memory; the local SQLite history stores text only
unless `history.keep_audio` is enabled. If you would rather not send audio to
their servers, switch to the local engine and nothing leaves the machine:

```bash
whispr config --set stt.backend=whispercpp
whispr model --download
```

Session lifetimes are read from the JWT: `whispr account` shows the remaining
validity. When the access token nears its end (roughly a week) the client
renews it in the background with the stored refresh token — no browser, no
`whispr login`. A restart or a powered-off machine comes back signed in; only
a session revoked elsewhere (signed out, password changed) needs the login
link again.

**History in your account.** A dictation only carries its words to the account
when the account allows sharing. Flow stores that as one switch in two
spellings — `share_data: true` / `privacy_mode: false` — and with it off every
client, Windows and Mac included, uploads usage metadata and no text. The
Settings switches "Data sharing" and "Privacy mode" here now write both keys
together, so they can never drift apart. Local history, `whispr history` and
Insights from `/history/stats` still work with sharing off.

### Offline GPU / model choice

`./install.sh --local-whisper` builds whisper.cpp with CUDA when `nvcc` is present, otherwise
Vulkan, otherwise CPU. `whispr doctor` reports the active backend; the daemon log
shows `CUDA0` when the GPU is in use. Switch backends without rebuilding:

```bash
whispr config --set stt.device=cpu      # force CPU
whispr model --list                     # small.en, medium, large-v3-turbo, ...
whispr config --set stt.model=small.en  # English-only, lighter
```

### Snippets and vocabulary

Snippets expand when you say the phrase (or "insert <phrase>"):

```bash
whispr snippet add "my calendar link=https://cal.com/me"
whispr snippet add "signature=Best regards, Alex"
whispr snippet list
```

Vocabulary additions are passed to Whisper as context, which makes names and
jargon much more likely to come out right:

```bash
whispr vocab add Grafizum Hyprland PipeWire
```

### Do more with an LLM (offline engines only)

Dictation through your Flow account already comes back formatted by their
service, and nothing local touches it. The optional polish pass below only
applies when `stt.backend` is one of the local engines (whisper.cpp,
faster-whisper, remote Whisper), where no formatter runs:

Deterministic cleanup is the default there. To rewrite self corrections
("meet at 5… actually 6pm"), enable the polish pass against any
OpenAI-compatible chat endpoint:

```toml
[format]
llm_enabled = true
llm_url = "https://api.openai.com/v1"
llm_model = "gpt-4o-mini"
llm_api_key_env = "WHISPR_API_KEY"
```

The prompt forbids inventing content and the result is discarded if it grows
wildly. Put the key in the daemon's environment (systemd `Environment=`) — never
in the config file.

### Other OpenAI-compatible STT (optional)

```toml
[stt]
backend = "remote"
remote_url = "https://api.openai.com/v1"
remote_model = "whisper-1"
remote_api_key_env = "WHISPR_API_KEY"
```

Useful if you have a Groq/OpenAI key and no Wispr account.

## How it works

| File | Responsibility |
|---|---|
| [`whispr/hotkey.py`](whispr/hotkey.py) | evdev chord listener, hot-plug rescan, `Esc` cancel |
| [`whispr/audio.py`](whispr/audio.py) | `parec` capture, in-memory PCM, level meter, cue tones |
| [`whispr/wispr_api.py`](whispr/wispr_api.py) | device-code login, token store, `/llm/dictation` client |
| [`whispr/stt.py`](whispr/stt.py) | engine factory: Wispr Flow (default), whisper.cpp server, faster-whisper, remote |
| [`whispr/flow.py`](whispr/flow.py) | the account surfaces their client uses: preferences, dictionary, history upload, stats, transforms, meetings |
| [`whispr/ax.py`](whispr/ax.py) · [`axhelper.py`](whispr/axhelper.py) | focused-field text, caret and selection over AT-SPI, plus password-field detection |
| [`whispr/screen.py`](whispr/screen.py) | focused-window words for `ocr_context` through grim + tesseract, when installed |
| [`whispr/textfmt.py`](whispr/textfmt.py) | offline-only cleanup for local engines; server text is never re-cleaned |
| [`whispr/inject.py`](whispr/inject.py) | wtype/xdotool/ydotool, clipboard paste, terminal detection |
| [`whispr/daemon.py`](whispr/daemon.py) | state machine, IPC socket, history, overlay lifecycle |
| [`whispr/overlay.py`](whispr/overlay.py) | GTK4 + layer-shell pill (separate process) |
| [`whispr/app.py`](whispr/app.py) | GTK4/libadwaita desktop app (dictate, history, settings) |
| [`whispr/cli.py`](whispr/cli.py) | the `whispr` command, including `app` and `desktop` |
| [`whispr/doctor.py`](whispr/doctor.py) | diagnostics |
| [`scripts/build-whisper.sh`](scripts/build-whisper.sh) | native whisper.cpp build (CUDA/Vulkan/CPU) |

Pipeline: hotkey press starts `parec` → release stops it → the recording is
encoded to Opus (ffmpeg, falling back to WAV) and posted to
`api.wisprflow.ai/llm/dictation` over a kept-alive connection, with the same
context their client sends (window app + type, account preferences, dictionary,
language, previous turn) → the
formatted text comes back and is pasted into the focused window unchanged → the
row is uploaded to `/history/upload` so it appears in your account → a copy stays
in SQLite (text only, no audio).

## What this Linux client cannot do

Everything that has a matching contract or an operating-system equivalent is
wired up. What remains below has no usable path on this platform.

| Not available | Why |
|---|---|
| Words appearing in the pill while you speak | Their live dictation streams audio as protobuf `flow_api.v1.Payload` packets over a streaming transport, not the JSON `/llm/dictation` call used here, which returns one finished transcript per recording. |
| Live meeting transcript and live translation during a recording | Same story: their recorder sends each segment to a streaming meeting session with a `translationTarget` and epoch bookkeeping. Notetaker here uploads the finished audio and collects the refined, speaker-labelled transcript and summary; translating a finished transcript works through the transform box. |
| Text in browsers and Electron apps | Slack, Discord, Chrome and similar do not publish their text over AT-SPI. Focused GTK, Qt and LibreOffice fields are read (see below); those apps fall back to "could not read the field". |
| Windows-specific plumbing | Global hotkey (evdev vs. Windows hooks), text insertion (wtype/xdotool/clipboard vs. SendInput/UIA), microphone (PipeWire vs. WASAPI), tray, auto-update, code signing. Same behaviour, different mechanism — not a workaround, just the platform. |

What does work natively now:

- **Focused field context.** GTK, Qt and LibreOffice expose the focused field over
  AT-SPI; `context.textbox_contents` is filled with the text, caret and selection,
  and a password field is refused before anything is recorded or sent.
- **Both sides of a call.** Notetaker records the microphone and the default
  sink's monitor source and mixes them, so the other participants are included
  (Settings → Notetaker → Call audio).
- **Call detection.** When a call app starts capturing the microphone, PipeWire
  reports it and Notetaker offers to record (Settings → Notetaker → Detect calls).
- **Screen words (`ocr_context`).** When `grim` and `tesseract` are installed, the
  focused window is read and its words are sent with the dictation, the same
  context their client sends. Privacy mode turns it off, and a machine without
  those tools simply sends an empty list.

## Troubleshooting

**Hotkey does nothing** — `whispr listen` shows press/release edges. If devices
are unreadable: `sudo usermod -aG input $USER`, then log out.

**Text does not appear** — `whispr doctor` shows the insertion method and an
`ydotool daemon` line; `echo hello | whispr inject` tests it. Wayland pastes
with `wl-copy` plus a `ydotool` chord; X11 uses `xdotool`. `wtype` is only tried
on US-style layouts — elsewhere it types the wrong characters.

**The chord went through the compositor instead of ydotool** — the paste chord
needs `ydotoold` listening on `$XDG_RUNTIME_DIR/.ydotool_socket`. The client uses
the `ydotool` that is already installed on the machine and **never installs or
downloads it**: if the package is there but its daemon is dormant, it starts
that daemon itself at launch (or on the first chord) and points it at the same
socket. `whispr doctor` says which of the two happened. If `ydotool` is not
installed at all, the chord falls back to `wtype`, and the daemon log names the
backend it used (`via paste/ydotool` or `via paste/wtype`), so a silent fallback
is no longer silent. You can also enable the distro unit yourself:
`systemctl --user enable --now ydotoold.service` (Arch ships it; nothing in
the client does this for you).

**A bare `v` appears instead of the text** — the paste chord lost its modifier,
so the app received a plain `v` instead of Ctrl+V. The modifier is now held
for 45 ms before the key, in its own write: a single zero-delay burst is
applied in one go, and some compositors hand the key to the focused app before
the modifier is in effect for it. In a terminal the same `v` means something
else: an unrecognised terminal gets Ctrl+V, a shell reads that as "insert the
next key literally", and the chord's own `v` is what lands. Terminals are now
recognised from the compositor, from KDE's `kdotool`, from X11's `WM_CLASS`, and
otherwise from the accessibility app name. If it still happens, `whispr logs -f`
names the backend that sent the chord, and `inject.method = "ydotool"` or
`"xdotool"` pins it to one. On compositors that cannot name the focused window
(COSMIC), ydotool is the only path whose modifier is guaranteed to arrive —
the `ydotool daemon` line in `whispr doctor` is the one to check first.

**On COSMIC, dictating into a terminal leaves a `v`** — COSMIC names no focused
window: `cosmic-comp` does not implement the wlr foreign-toplevel manager, its
ext list protocol carries no activated state, and `cosmic-term` does not enable
accessibility, so nothing can tell the client that the target is a terminal. It
sends Ctrl+V, and the shell reads that as "insert the next key literally" —
the chord's own `v`. Two ways to give the client the name, either is enough:

- `cosmic-ext-window-helper` (pipx/uv), which asks COSMIC's own toplevel
  protocol: `pipx install cosmic-ext-window-helper`. The client uses it when
  it is on `PATH` and logs the app it named.
- name the terminal yourself in `~/.config/whispr/config.toml` —
  `[inject] terminal_classes = ["com.system76.CosmicTerm"]` — then restart the
  daemon. `whispr doctor` shows the focused app and which chord it will use,
  so you can confirm it says `ctrl+shift+v` before dictating.

COSMIC Terminal is already in the client's built-in list, so only an unusual
terminal needs the config line. The client does not install either of these.

**Nothing recorded** — `whispr devices`, then set `audio.source`.

**"Wispr Flow: not signed in" / HTTP 401** — run `whispr login`. If the token
expired, `whispr account` shows it; `whispr login --force` re-authorises.

**HTTP 400 input malformed** — their API rejected a request field. Update the
client; `whispr logs -f` keeps the last daemon error.

**GPU not used** — `whispr doctor` shows the whisper.cpp backend. Rebuild with
`./scripts/build-whisper.sh --cuda` (needs `nvcc`). CPU still works; `small.en`
is a good CPU model.

**First dictation is slow** — the model loads into memory once. `whispr up` warms
it at login; check `whispr logs -f` for `whisper-server ready`.

**Overlay missing** — needs GTK4 + layer-shell for `/usr/bin/python3`
(`python-gobject gtk4 gtk4-layer-shell pycairo`). Dictation works without it;
errors appear in the log.

**Wrong names** — `whispr vocab add <name>`; also add them to `initial_prompt`.

## Development

```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q      # unit tests, no microphone needed
whispr daemon -v                   # foreground with verbose logs
python3 scripts/screenshots.py     # regenerate the README shots (Xvfb + ImageMagick)
```

Only `evdev` is a Python dependency for the default path; the Wispr backend is
plain HTTPS, and the offline path is compiled C++ with system GTK for the UI.

## FAQ

**Is there an official Wispr Flow app for Linux?**
No. Wispr AI ships macOS, Windows and iPhone builds only. This is an
independent Linux client that signs in to *your* account through their own
device-code flow and calls the same endpoint their desktop app calls.

**Does it work on Wayland, or only X11?**
Both. The app uses `wtype` on Wayland and `xdotool` on X11, with the clipboard
as a fallback; the global hold-to-talk shortcut comes from `evdev`, so it does
not depend on the compositor.

**Do I need a paid Wispr Flow account?**
You need an account, and what you dictate counts against your own plan. Plan
tiers, word limits and billing stay entirely with Wispr AI.

**Can it run with no network at all?**
Yes — set `stt.backend = "whispercpp"`. That path builds whisper.cpp locally
(CUDA, Vulkan or CPU) and never contacts their servers; snippets, the
dictionary and per-app styles still work, because formatting happens here.

**What about snippets and the dictionary?**
Both are applied on every path — including dictations that come back already
formatted from your account — and both survive a restart; the Hub pages list
what actually works on this machine.

**Does it replace their Mac app?**
For dictation, largely. Live in-pill transcription and live meeting
translation need their streaming protocol, which is not reproduced here; see
[What this Linux client cannot do](#what-this-linux-client-cannot-do).

## Legal, privacy and account risk

This is an independent, unofficial client. The short version:

- **Not affiliated.** No connection to Wispr AI. "Wispr" and "Wispr Flow" are
their trademarks, used only to say what this interoperates with.
- **Their branding, by design.** The window wears Flow's own name, waveform and
  icon because that is the product it signs in to and the screen users recognise.
  The application id (`io.github.matrixzockt.WisprFlow`) is this project's own, not
  theirs, and the marks are  theirs, not ours — see [NOTICE.md](NOTICE.md) if you
  redistribute, because the licence grants no trademark rights. Shipping a client
  under another company's name is the single biggest legal exposure here; it is a
  deliberate trade for fidelity, and the one-commit fix is to rename.
- **Your account, your risk.** The client talks to their private API as their
Windows build. That may violate their terms of service, and they can change the
API or suspend an account at any time. Use your own account, never someone
else's.
- **Your data.** With the default engine, audio goes to Wispr Flow's servers the
same way their app sends it, and dictation history is stored in your account when
sharing is on. Local history is text-only unless you enable `history.keep_audio`.
Switch to `stt.backend = "whispercpp"` and nothing leaves the machine.
- **No warranty.** Provided "as is" under the personal-use licence, with no
support, SLA or fitness guarantee; you are responsible for how you use it and
for complying with the law and with any agreement you have with Wispr AI.

Read [DISCLAIMER.md](DISCLAIMER.md) for the full text, including the
reverse-engineering statement, takedown policy and limitation of liability, and
[NOTICE.md](NOTICE.md) for third-party components and trademark attribution.

## License

The project is **source-available under the Wispr Flow Personal-Use Licence
1.0** — see [LICENSE](LICENSE). In short: use it yourself, free of charge, on
your own machines; modify it for yourself; share an unmodified copy for free
with the licence and notices intact. You may **not** sell it, resell it, charge
for it, host it as a service, publish a modified build, or use Wispr AI's name
or marks to promote a copy, and you get it with **no warranty**. It is not an
open-source licence, so it is not intended for distribution packaging.

The authors stop distributing the project on request from Wispr AI or any other
rights holder — see section 6 of the licence and [DISCLAIMER.md](DISCLAIMER.md).

Whisper model weights are downloaded from Hugging Face under their own licences;
third-party components keep their own, listed in [NOTICE.md](NOTICE.md). The
licence, disclaimer and notice files are part of the distribution: keep them if
you fork or redistribute.

This is a licence, not legal advice, and it cannot grant rights this project
does not hold.
