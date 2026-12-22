#!/bin/sh
# Builds Rory from this folder: Python packages, whisper.cpp, the speech models and the Game Mode helper.
# Everything stays inside this folder; nothing needs root. Run it again after a failure: finished steps are skipped.
#
#   ./build.sh             everything that is needed (downloads about 660 MB, plus the Python packages)
#   ./build.sh --llm       also pull the language model with Ollama (3.3 GB)
#   ./build.sh --service   also install the user service, so Rory starts when you log in
set -eu
cd "$(dirname "$0")"
ROOT=$(pwd)
PYTHON=${PYTHON:-python3}
WHISPER_COMMIT=c331e9ca30b539cb5104150cabd654b6d6cd011c   # the version Rory is developed with
LLM=0 SERVICE=0
for arg in "$@"; do
  case "$arg" in
    --llm) LLM=1 ;;
    --service) SERVICE=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (see ./build.sh --help)" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$1"; }
stop() { printf '\nStopped: %s\n' "$1" >&2; exit 1; }

# get URL FILE [SHA256]: download once; a broken or different file is never kept
get() {
  [ -f "$2" ] && return 0
  mkdir -p "$(dirname "$2")"
  curl -fL --retry 3 --progress-bar -o "$2.part" "$1" || stop "could not download $1"
  if [ -n "${3:-}" ] && [ "$(sha256sum "$2.part" | cut -d' ' -f1)" != "$3" ]; then
    rm -f "$2.part"
    stop "$1 is not the file Rory was tested with (wrong checksum)"
  fi
  mv "$2.part" "$2"
}

say "Checking what is needed"
missing=""
for tool in "$PYTHON" git curl cmake gcc g++ make; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
[ -z "$missing" ] || stop "please install these first:$missing"
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || stop "Python 3.12 or newer is needed"
"$PYTHON" -c 'import gi, cairo, dbus' 2>/dev/null || stop "the system packages PyGObject, pycairo and dbus-python are needed.
  Fedora, Nobara:  sudo dnf install python3-gobject python3-cairo python3-dbus
  Debian, Ubuntu:  sudo apt install python3-gi python3-gi-cairo python3-cairo python3-dbus python3-venv
  Arch:            sudo pacman -S python-gobject python-cairo python-dbus"

say "Python packages (in .venv)"
[ -x .venv/bin/python ] || "$PYTHON" -m venv --system-site-packages .venv
extra=""
case "${XDG_CURRENT_DESKTOP:-}" in *KDE*) extra="[desktop]" ;; esac
.venv/bin/python -m pip install --quiet -e ".$extra"

say "Speech to text (whisper.cpp)"
W=vendor/whisper.cpp
if [ ! -f "$W/CMakeLists.txt" ]; then
  mkdir -p "$W"
  git -C "$W" init -q
  git -C "$W" fetch -q --depth 1 https://github.com/ggml-org/whisper.cpp "$WHISPER_COMMIT"
  git -C "$W" checkout -q FETCH_HEAD
fi
if [ ! -x "$W/build/bin/whisper-server" ] || [ ! -x "$W/build/bin/whisper-cli" ]; then
  cmake -S "$W" -B "$W/build" -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build "$W/build" --config Release -j "$(nproc)" --target whisper-cli whisper-server >/dev/null
fi
get https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.en-q5_1.bin \
  models/ggml-small.en-q5_1.bin bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30

say "Wake word and end of speech"
if [ ! -d models/vosk-model-small-en-us-0.15 ]; then
  get https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip models/vosk.zip
  "$PYTHON" -m zipfile -e models/vosk.zip models/
  rm models/vosk.zip
fi
get https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx \
  models/silero/silero_vad.onnx f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31

say "Rory's voice (Kokoro)"
K=https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231
get "$K/onnx/model.onnx" models/kokoro/model.onnx 8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb
get "$K/tokenizer.json" models/kokoro/tokenizer.json 77a02c8e164413299b4b4c403b14f8e0e1c1b727db4d46a09d6327b861060a34
for voice in \
  af_bella:f69d836209b78eb8c66e75e3cda491e26ea838a3674257e9d4e5703cbaf55c8b \
  af_heart:d583ccff3cdca2f7fae535cb998ac07e9fcb90f09737b9a41fa2734ec44a8f0b \
  af_nicole:cd2191ab31b914ed7b318416b0e4440fdf392ddad9106a060819aa600a64f59a \
  am_fenrir:c27989f741f7ee34d273a39d8a595cc0837d35f5ced9a29b7cc162614616df43 \
  am_michael:1d1f21dd8da39c30705cd4c75d039d265e9bc4a2a93ed09bc9e1b1225eb95ba1 \
  am_puck:fcf73c989033e9233e0b98713eca600c8c74dcc1614b37009d5450ff4a2274a0 \
  bf_emma:669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73 \
  bm_fable:f889083196807b4adb15e9204252165f503b8d33d3982e681c52443c49d798f1 \
  bm_george:c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc; do
  get "$K/voices/${voice%%:*}.bin" "models/kokoro/voices/${voice%%:*}.bin" "${voice#*:}"
done

say "Fallback voice, and the pronunciation Kokoro uses (Piper with espeak-ng)"
case "$(uname -m)" in
  x86_64) arch=x86_64 sum=a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992 ;;
  aarch64) arch=aarch64 sum="" ;;
  *) arch="" ;;
esac
if [ -n "$arch" ]; then
  if [ ! -x models/piper/piper/piper ]; then
    get "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_$arch.tar.gz" models/piper/piper.tar.gz "$sum"
    tar -xzf models/piper/piper.tar.gz -C models/piper
    rm models/piper/piper.tar.gz
    chmod +x models/piper/piper/espeak-ng
  fi
  V=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
  get "$V" models/piper/en_US-lessac-medium.onnx 5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f
  get "$V.json" models/piper/en_US-lessac-medium.onnx.json efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0
else
  echo "No Piper for this processor. Install espeak-ng from your distribution, or Rory answers with text."
fi

say "Mouse and keyboard in Game Mode (optional)"
if [ -f voicepilot/control/libvp_ei.so ]; then
  :
elif command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libei-1.0; then
  # shellcheck disable=SC2046
  gcc -shared -fPIC voicepilot/control/vp_ei.c -o voicepilot/control/libvp_ei.so $(pkg-config --cflags --libs libei-1.0)
else
  echo "Skipped: the libei development files are not installed (Fedora: libei-devel, Debian: libei-dev, Arch: libei)."
  echo "Only needed for Game Mode. Install them and run this script again."
fi

if [ "$LLM" = 1 ]; then
  say "Language model"
  command -v ollama >/dev/null 2>&1 || stop "Ollama is not installed, see https://ollama.com"
  ollama pull qwen3.5:4b
fi

if [ "$SERVICE" = 1 ]; then
  say "User service"
  unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/voice-pilot.service"
  if [ -e "$unit" ]; then
    echo "Kept the one that is already there: $unit"
  else
    mkdir -p "$(dirname "$unit")"
    sed -e "s|^ExecStart=.*|ExecStart=\"$ROOT/.venv/bin/python\" -m voicepilot|" \
        -e "s|^WorkingDirectory=.*|WorkingDirectory=$ROOT|" \
        -e "/^WorkingDirectory=/a Environment=\"PATH=$ROOT/.venv/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin\"" systemd/voice-pilot.service > "$unit"
    systemctl --user daemon-reload
    systemctl --user enable --now voice-pilot
  fi
fi

say "Built"
echo "First, in every new terminal:   . .venv/bin/activate"
echo "Check this PC:   rory doctor"
echo "Start Rory:      rory-service"
[ "$LLM" = 1 ] || echo "Language model:  ollama pull qwen3.5:4b   (or choose a cloud model in the panel)"
