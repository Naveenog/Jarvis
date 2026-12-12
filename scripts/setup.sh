#!/usr/bin/env bash
# One-time setup: Python 3.12 venv, backend deps, UI deps, Piper voices.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v uv >/dev/null; then
  echo "uv is required. Install it with: sudo pacman -S uv   (or https://docs.astral.sh/uv/)"
  exit 1
fi

echo "==> Python 3.12 environment"
uv python install 3.12
[[ -d .venv ]] || uv venv --python 3.12 .venv
uv pip install --python .venv -r backend/pyproject.toml

echo "==> Frontend dependencies"
cd ui
pnpm install
pnpm build
cd "$ROOT"

echo "==> Piper voices"
bash scripts/setup_voices.sh

echo
echo "Setup complete. Start with:  bash scripts/dev.sh"
echo "Then open http://127.0.0.1:5173 (dev) or http://127.0.0.1:8765 (built UI)."
