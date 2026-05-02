# ADR 0002: `dry_run` defaults to `true`

**Status:** Accepted
**Date:** 2026-05-02

## Context
The take-home asks the agent to "reach the final state immediately prior to the Submit Application click, *or* successfully submit if you point it at a verified dummy/test posting." The sample URL list contains live, real job postings at real companies (Playlist, Instacart, Thumbtack, Geotab, etc.). Submitting against any of those would create a real application visible to a real recruiter at a real company — including, plausibly, the company evaluating this take-home. That's a one-way door with reputational and legal consequences.

## Decision
The `ApplyRequest` schema accepts an optional `dry_run: bool` field. It **defaults to `true`**. When `true`, the agent fills the form completely and stops one click before "Submit Application", returning a screenshot of the filled state.

To actually submit, the caller must explicitly pass `dry_run: false`. The README, `scripts/try.sh`, and the demo video all default to the safe path.

## Alternatives considered

- **Default to `false`, require dry-run as opt-in.** Faster to demo, matches the spec's submission language more directly. Rejected: one accidental run against a sample URL creates a real application. The downside risk is asymmetric — there is no upside that justifies it.
- **No flag at all, always stop pre-submit.** Cleaner API surface. Rejected because it doesn't satisfy the spec's "successfully submit if you point at a dummy posting" clause.
- **Stop pre-submit only for a hardcoded denylist of company domains.** Brittle. The denylist drifts. Rejected.

## Consequences
- **Positive:** Safe by default. Reviewers can inspect the filled state without consequences. The README's "Non-goals" section explicitly notes this. A reviewer reading the code recognizes the judgment.
- **Negative:** The reviewer must opt in to see a real submission, which adds one sentence to the README's testing instructions.
- **Operational note:** For testing the submit path, use a personal Greenhouse trial board with a dummy posting. Never set `dry_run=false` against any URL in `examples/sample_jobs.txt`.
