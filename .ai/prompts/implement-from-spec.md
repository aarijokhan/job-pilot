# Prompt: Implement from spec

Use this whenever you're starting work on a new spec.

---

## Template (paste into Claude Code, replace `<SPEC>`)

I want to build `specs/<SPEC>.md`.

Before writing any code:

1. **Read** `specs/<SPEC>.md` carefully. CLAUDE.md and its @imports (project overview, architecture, ADRs) are already loaded — use them.
2. **Enter plan mode** (Shift+Tab twice).
3. **Produce a plan** that includes:
   - A 2–3 sentence restatement of the goal so I can confirm you understood
   - Every file you plan to create or modify, with one line each on what goes in it
   - Your assumptions about anything not explicitly specified
   - Any open questions that should be resolved before code

Wait for my approval before executing.

When I approve:
- Implement the smallest possible diff. Don't refactor unrelated modules.
- Write or update tests for any logic change.
- Run `uv run pytest -m "not e2e"` and `uv run mypy src` yourself before saying done.
- If the spec turns out to be wrong, under-specified, or impossible as written, **stop and tell me** — don't paper over it.

---

## Notes
- The "restate the goal" step catches misunderstandings while they're still cheap to fix.
- The file list lets you sanity-check scope before the AI starts writing — if it lists 14 files for a 4-file spec, the plan is wrong.
- The "stop and tell me" line matters. Without it, the AI will silently invent a workaround and you find out at review time.
