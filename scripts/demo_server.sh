#!/usr/bin/env bash
# Start the API in offline demo mode: no GitHub token, LLM key or MongoDB needed.
# Open http://localhost:8000/docs, click "Authorize" and enter the token: demo-token
set -euo pipefail
cd "$(dirname "$0")/.."

export DEMO_MODE=true
export API_AUTH_TOKEN="${API_AUTH_TOKEN:-demo-token}"
export GITHUB_WEBHOOK_SECRET="${GITHUB_WEBHOOK_SECRET:-demo-webhook-secret}"
export REQUIRE_HUMAN_APPROVAL="${REQUIRE_HUMAN_APPROVAL:-false}"

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
