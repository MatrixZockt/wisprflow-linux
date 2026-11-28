#!/usr/bin/env bash
# Build whisper.cpp (the actual OpenAI Whisper implementation) natively.
#
#   ./scripts/build-whisper.sh            # auto: CUDA -> Vulkan -> CPU
#   ./scripts/build-whisper.sh --cuda     # force CUDA
#   ./scripts/build-whisper.sh --vulkan   # force Vulkan (no CUDA toolkit needed)
#   ./scripts/build-whisper.sh --cpu      # portable fallback
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/vendor/whisper.cpp"
BUILD="$SRC/build"
JOBS="$(nproc 2>/dev/null || echo 4)"
BACKEND="auto"

for arg in "$@"; do
  case "$arg" in
    --cuda) BACKEND="cuda" ;;
    --vulkan) BACKEND="vulkan" ;;
    --cpu) BACKEND="cpu" ;;
    --auto) BACKEND="auto" ;;
    -j*) JOBS="${arg#-j}" ;;
    -h|--help)
      sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }

need() {
  command -v "$1" >/dev/null 2>&1 || { warn "missing build tool: $1"; exit 1; }
}
need cmake
need git
need g++

if [ ! -d "$SRC/.git" ]; then
  say "Cloning whisper.cpp"
  mkdir -p "$ROOT/vendor"
  git clone --depth 1 https://github.com/ggml-org/whisper.cpp "$SRC"
fi

if [ "$BACKEND" = "auto" ]; then
  if command -v nvcc >/dev/null 2>&1; then
    BACKEND="cuda"
  elif command -v vulkaninfo >/dev/null 2>&1 && command -v glslc >/dev/null 2>&1; then
    BACKEND="vulkan"
  else
    BACKEND="cpu"
  fi
  say "Detected backend: $BACKEND"
fi

CMAKE_ARGS=(
  -S "$SRC" -B "$BUILD"
  -DCMAKE_BUILD_TYPE=Release
  -DWHISPER_BUILD_TESTS=OFF
  -DWHISPER_BUILD_EXAMPLES=ON
  -DWHISPER_BUILD_SERVER=ON
)

case "$BACKEND" in
  cuda)
    CMAKE_ARGS+=(-DGGML_CUDA=1)
    # Target the GPU actually installed when CMake understands "native".
    CMAKE_ARGS+=(-DCMAKE_CUDA_ARCHITECTURES=native)
    ;;
  vulkan)
    CMAKE_ARGS+=(-DGGML_VULKAN=1)
    ;;
  cpu)
    ;;
  *)
    warn "unknown backend $BACKEND"; exit 2 ;;
esac

say "Configuring whisper.cpp ($BACKEND)"
cmake "${CMAKE_ARGS[@]}"

say "Building whisper.cpp with $JOBS jobs (first build takes a few minutes)"
cmake --build "$BUILD" --config Release -j "$JOBS"

BIN="$BUILD/bin"
if [ -x "$BIN/whisper-server" ]; then
  say "Built: $BIN/whisper-server"
else
  warn "whisper-server was not produced; check the build log above."
  exit 1
fi

say "Done. Verify with: whispr doctor"
