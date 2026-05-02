#!/usr/bin/env bash
# Sample invocation for POST /apply. Assumes the API is running locally.
#
#   uv run uvicorn src.api.main:app --reload
#   bash scripts/try.sh
set -euo pipefail

cd "$(dirname "$0")/.."

curl -sS -X POST http://localhost:8000/apply \
  -H 'content-type: application/json' \
  -d @examples/payload.json | (jq . 2>/dev/null || cat)
