#!/usr/bin/env bash
# Download the Piper voices Jarvis uses.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VOICES="$ROOT/voices"
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main"
mkdir -p "$VOICES"

fetch() {
  local rel="$1" name="$2"
  if [[ -s "$VOICES/$name" ]]; then
    echo "✓ $name"
    return
  fi
  echo "↓ $name"
  curl -fL --retry 3 --progress-bar "$BASE/$rel" -o "$VOICES/$name"
}

fetch "en/en_US/ryan/high/en_US-ryan-high.onnx" "en_US-ryan-high.onnx"
fetch "en/en_US/ryan/high/en_US-ryan-high.onnx.json" "en_US-ryan-high.onnx.json"
fetch "ta/ta_IN/google/medium/ta_IN-google-medium.onnx" "ta_IN-google-medium.onnx"
fetch "ta/ta_IN/google/medium/ta_IN-google-medium.onnx.json" "ta_IN-google-medium.onnx.json"

echo
echo "Voices ready in $VOICES"
