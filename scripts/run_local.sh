#!/usr/bin/env bash
# Start the agent with the settings in .env (real GitHub, LLM and MongoDB).
# Variables that a hosting shell may set for its own tools are removed, so the app
# only ever uses the credentials in .env.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "No .env: copy .env.example to .env and fill it in." >&2; exit 1; }
PY=.venv/bin/uvicorn; [ -x "$PY" ] || PY=uvicorn
exec env -u GITHUB_TOKEN -u ANTHROPIC_BASE_URL -u ANTHROPIC_API_KEY -u OPENAI_API_KEY -u OPENAI_BASE_URL \
  "$PY" app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
