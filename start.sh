#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv package manager for Python..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

if ! uv run python -m viewer; then
  echo ""
  echo "sCT Validation exited with an error. Check the message above."
  read -r -p "Press Enter to close..." _
  exit 1
fi

