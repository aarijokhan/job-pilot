#!/usr/bin/env bash
# JobPilot Stealth Agent — repo scaffold
# Run from the (empty) repo root.
set -euo pipefail

# Source tree
mkdir -p src/{api,agent,adapters} \
         tests/{unit,integration,e2e,fixtures} \
         docs/decisions \
         specs \
         .ai/prompts \
         scripts \
         artifacts \
         examples

# Python package markers
touch src/__init__.py src/api/__init__.py src/agent/__init__.py src/adapters/__init__.py
touch tests/__init__.py

# .gitignore
cat > .gitignore <<'EOF'
# secrets
.env
.env.local

# python
__pycache__/
*.pyc
.venv/
.pytest_cache/
.mypy_cache/
.ruff_cache/

# run artifacts (screenshots, html dumps, logs per run)
artifacts/*
!artifacts/.gitkeep

# editor
.vscode/
.idea/
EOF
touch artifacts/.gitkeep

# .env.example — reviewers paste their own keys here
cat > .env.example <<'EOF'
# LLM provider config
LLM_PROVIDER=anthropic            # anthropic | openai
LLM_MODEL=claude-haiku-4-5-20251001
ANTHROPIC_API_KEY=
OPENAI_API_KEY=

# Browser config
HEADLESS=true                     # set false to watch the agent work
DEFAULT_TIMEOUT_MS=15000

# Logging
LOG_LEVEL=INFO
EOF

echo "✓ Repo scaffolded."
echo ""
echo "Next:"
echo "  1. Drop CLAUDE.md, specs/000-project-overview.md, specs/001-api-skeleton.md,"
echo "     docs/architecture.md, docs/decisions/0001-tech-stack.md,"
echo "     docs/decisions/0002-dry-run-default.md, and .ai/prompts/implement-from-spec.md"
echo "     into place."
echo "  2. git init && git add -A && git commit -m 'docs: initial structure'"
echo "  3. Open Claude Code: claude"
echo "  4. Use the prompt in .ai/prompts/implement-from-spec.md to start spec 001."
