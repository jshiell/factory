#!/usr/bin/env bash
# PostToolUse gate: lint an edited orchestrator Python file with ruff.
# On findings, block so Claude sees them and fixes them before moving on.
set -u

file=$(jq -r '.tool_response.filePath // .tool_input.file_path // empty')
case "$file" in
  */orchestrator/*.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

if output=$(uv run --quiet --directory "$CLAUDE_PROJECT_DIR/orchestrator" ruff check --quiet "$file" 2>&1); then
  exit 0
fi

jq -n --arg reason "ruff check failed on $file; fix these before continuing:
$output" '{decision: "block", reason: $reason}'
