#!/usr/bin/env bash
# Run backend unit tests and a production UI build.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> backend tests"
cd "$ROOT/backend"
"$ROOT/.venv/bin/python" -m unittest discover -s tests -v

echo
echo "==> ui build"
cd "$ROOT/ui"
npm run build

echo
echo "All checks passed."
