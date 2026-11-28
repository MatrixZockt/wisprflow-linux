#!/usr/bin/env bash
# Wispr Flow for Linux installer.
#
#   ./install.sh                 install the native client
#   ./install.sh --local-whisper  also build whisper.cpp + download the model
#   ./install.sh --cpu           local build without a GPU backend
#   ./install.sh --service       also install a systemd user service (autostart)
#   ./install.sh --no-model      skip the model download
#   ./install.sh --no-build      reuse an existing vendor/whisper.cpp build
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PYTHON_VERSION="${WHISPR_PYTHON:-3.12}"
WITH_SERVICE=0
WITH_MODEL=0
DO_BUILD=0
BUILD_FLAG=""

for arg in "$@"; do
  case "$arg" in
    --service|--systemd) WITH_SERVICE=1 ;;
    --local-whisper|--offline) DO_BUILD=1; WITH_MODEL=1 ;;
    --no-model) WITH_MODEL=0 ;;
    --no-build) DO_BUILD=0 ;;
    --cpu|--vulkan|--cuda) DO_BUILD=1; WITH_MODEL=1; BUILD_FLAG="$arg" ;;
    -h|--help)
      sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }

# --------------------------------------------------------------------------- #
# System dependencies
# --------------------------------------------------------------------------- #
if ! command -v uv >/dev/null 2>&1; then
  warn "uv (Astral) is required to build the environment."
  echo "    Arch/CachyOS: sudo pacman -S uv"
  echo "    everything else: curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

missing=()
for bin in parec pactl; do
  command -v "$bin" >/dev/null 2>&1 || missing+=("$bin")
done
[ "${#missing[@]}" -eq 0 ] || {
  warn "Missing audio tools: ${missing[*]}"
  echo "    Arch/CachyOS: sudo pacman -S pipewire-pulse libpulse"
}

command -v wtype >/dev/null 2>&1 || \
  warn "wtype not found — Wayland text insertion needs it (sudo pacman -S wtype)"
command -v wl-copy >/dev/null 2>&1 || \
  warn "wl-clipboard not found — paste mode needs it (sudo pacman -S wl-clipboard)"

if ! /usr/bin/python3 -c "import gi" >/dev/null 2>&1; then
  warn "PyGObject missing — the on-screen overlay will be disabled."
  echo "    Arch/CachyOS: sudo pacman -S python-gobject gtk4 gtk4-layer-shell pycairo"
fi

# --------------------------------------------------------------------------- #
# Python environment (only the hotkey listener is a Python dependency)
# --------------------------------------------------------------------------- #
say "Creating Python $PYTHON_VERSION environment in .venv"
uv venv --python "$PYTHON_VERSION" --allow-existing .venv
uv pip install --python "$ROOT/.venv/bin/python" -e "$ROOT"

mkdir -p "$HOME/.local/bin"
ln -sf "$ROOT/.venv/bin/whispr" "$HOME/.local/bin/whispr"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) warn "~/.local/bin is not on PATH; add it so \`whispr\` resolves." ;;
esac

# Launcher entry, icon and daemon autostart (skipped quietly on headless hosts)
"$ROOT/.venv/bin/whispr" desktop >/dev/null 2>&1 || true

# --------------------------------------------------------------------------- #
# whisper.cpp — the actual Whisper, compiled for this machine
# --------------------------------------------------------------------------- #
if [ "$DO_BUILD" = "1" ]; then
  say "Building whisper.cpp natively (offline engine)"
  "$ROOT/scripts/build-whisper.sh" ${BUILD_FLAG:+"$BUILD_FLAG"}
else
  say "Skipping whisper.cpp build (--no-build)"
fi

# --------------------------------------------------------------------------- #
# Config + model
# --------------------------------------------------------------------------- #
if [ ! -f "$HOME/.config/whispr/config.toml" ]; then
  say "Writing default config"
  "$ROOT/.venv/bin/whispr" config --reset
fi

if [ "$WITH_MODEL" = "1" ]; then
  say "Downloading the recommended Whisper model (~574 MB, once)"
  "$ROOT/.venv/bin/whispr" model --download
fi

# --------------------------------------------------------------------------- #
# Optional systemd user service
# --------------------------------------------------------------------------- #
if [ "$WITH_SERVICE" = "1" ]; then
  unit_dir="$HOME/.config/systemd/user"
  mkdir -p "$unit_dir"
  say "Installing systemd user service"
  cat > "$unit_dir/whispr.service" <<EOF
[Unit]
Description=Wispr Flow for Linux dictation daemon (cloud + optional local Whisper)
Documentation=file://$ROOT/README.md
After=graphical-session.target pipewire.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=$ROOT/.venv/bin/whispr daemon
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=2
# Optional cloud/LLM features read keys from the environment:
# Environment=WHISPR_API_KEY=sk-...

[Install]
WantedBy=graphical-session.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now whispr.service
  say "Service enabled: systemctl --user status whispr"
fi

# --------------------------------------------------------------------------- #
# Final notes
# --------------------------------------------------------------------------- #
if ! id -nG "$USER" | tr ' ' '\n' | grep -qx input; then
  warn "Not in the 'input' group: the global hotkey cannot read keyboards."
  echo "    sudo usermod -aG input $USER   # then log out and back in"
fi

say "Done."
cat <<EOF

Next steps:
  1. whispr login           # sign in to Wispr Flow (browser device-code flow)
  2. whispr doctor          # hotkey, mic, insertion, account
  3. whispr test            # record 4s and print the transcript
  4. $([ "$WITH_SERVICE" = "1" ] && echo "systemctl --user status whispr" || echo "whispr up                 # start the daemon")
  5. Open "Wispr Flow" from your app launcher (or run: whispr app)
  6. Hold Right Ctrl, speak, release — text lands in the focused app.

Hyprland: exec-once = $HOME/.local/bin/whispr up
Config:   ~/.config/whispr/config.toml
Logs:     whispr logs -f
EOF
