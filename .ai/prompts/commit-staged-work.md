# Prompt: commit staged work

Use when staged or unstaged changes are ready to commit.

---

## Template (paste into Claude Code)

Commit the current working changes per CLAUDE.md's git conventions.

1. Run `git status` and show me the output.
2. If there's more than one logical unit of work in the changes, propose a
   sequence of commits — each with the type/scope/summary line and a
   one-sentence body description. Wait for my approval before staging or
   committing anything.
3. If everything fits in one commit, propose the message and wait.
4. After I approve, stage the right files for each commit and run
   `git commit` with `-m` for the summary and a separate `-m` for the
   body when one is needed.
5. After all commits, run `git log --oneline -10` so I can verify.

Don't push. Don't squash. Don't amend. Just commit.
