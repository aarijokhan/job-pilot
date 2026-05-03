# JobPilot Stealth Agent

## What this is

A headless micro-agent that fills Greenhouse-hosted job applications, exposed locally as a single REST endpoint (`POST /apply`). The agent treats faithful relay of payload data as a hard architectural constraint — it routes applicant-supplied values into form widgets but never infers facts the payload doesn't carry, fabricates open-ended answers, or auto-consents on the applicant's behalf. The default mode stops one click before "Submit" so a misconfigured payload against a real posting cannot create a real application. Greenhouse is the verified ATS today; the layering (per-ATS adapter, ATS-agnostic orchestrator) is built so future Lever / Workday / Ashby adapters slot in without changes to the orchestrator or API.

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                    # install dependencies
uv run playwright install chromium         # one-time browser install
cp .env.example .env                       # paste your Anthropic or OpenAI key
```

The Chromium install is required for the unit suite as well as the live e2es — fixture-driven tests load synthetic HTML into a real Playwright `Page` so they exercise the same DOM API as production code, rather than mocking the browser surface.

## Run

```bash
uv run uvicorn src.api.main:app --reload   # API on :8000
bash scripts/try.sh                        # send a sample POST /apply
```

A successful run returns JSON of the shape `{"status": "success", "run_id": "...", "stopped_at": "pre_submit", "fields_filled": N, "questions_answered": N, "duration_ms": N, "screenshot_path": "artifacts/{run_id}/final.png"}`.

Per-step structured logs stream to stdout, JSON-formatted via `structlog` and bound to the `run_id`. Each step reports outcome and timing — for example, the actual log line that surfaced spec 007's gate-6 ambiguity: `{event: "custom_answer_ambiguous", step: "fill_custom_answers", key_preview: "Country", matched_count: 2, matched_labels: ["Country*", "Phone*"]}`. The caller used those `matched_labels` to fix the payload key in seconds, no agent code change needed. Combined with per-run artifacts at `artifacts/{run_id}/`, every success or failure has visual confirmation and a structured trace.

## Example request and response

Minimal payload (only required fields):

```json
{
  "job_url": "https://job-boards.greenhouse.io/modernhealth/jobs/8465250002",
  "applicant": {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane@example.com",
    "phone": "+15551234567"
  },
  "resume_path": "./examples/sample_resume.pdf"
}
```

Full payload (the verified gate-6 working set against Modern Health):

```json
{
  "job_url": "https://job-boards.greenhouse.io/modernhealth/jobs/8465250002",
  "applicant": {
    "first_name": "Jane",
    "last_name": "Doe",
    "preferred_first_name": "Janie",
    "email": "jane@example.com",
    "phone": "+15551234567",
    "location_city": "San Francisco",
    "work_authorization": "I am authorized",
    "linkedin_url": "https://www.linkedin.com/in/jane-doe",
    "custom_answers": {
      "Country*": "United States",
      "5 years of professional Product Marketing experience": "Yes",
      "3 years working in the healthcare industry": "Yes",
      "Product Marketing Certification programs": "Yes — completed Pragmatic Institute PMM in 2022."
    }
  },
  "resume_path": "./examples/sample_resume.pdf",
  "dry_run": true
}
```

Success response (verbatim from gate-6 run `01KQPGQA6SWG0FCTE61G1JC502`):

```json
{
  "status": "success",
  "run_id": "01KQPGQA6SWG0FCTE61G1JC502",
  "stopped_at": "pre_submit",
  "fields_filled": 14,
  "questions_answered": 0,
  "duration_ms": 14193,
  "screenshot_path": "artifacts/01KQPGQA6SWG0FCTE61G1JC502/final.png"
}
```

Failure response — non-Greenhouse `job_url` rejected at request validation:

```json
{
  "error": "bad_request",
  "reason": "url_not_greenhouse"
}
```

## Status codes

Each failure mode returns a structured body with `error`, `reason`, and (where applicable) `signal` fields, so root cause is machine-readable from the response alone. LLM failures on individual open-ended questions soft-fail at the orchestrator (logged as warnings, the run continues to pre-submit) — partial completion is more useful than a 5xx.

| Code | Body shape                                                  | When |
|------|-------------------------------------------------------------|------|
| 200  | `{status, run_id, stopped_at, fields_filled, …}`            | Filled to pre-submit, or submitted when `dry_run=false`. |
| 400  | `{error: "bad_request", reason}`                            | URL not on Greenhouse allowlist, or `http://` URL, or other request-shape rejection. |
| 422  | `{error: "field_not_found", reason}` or Pydantic envelope   | Form field couldn't be resolved from payload, or generic schema validation failure. |
| 503  | `{error: "bot_blocked", signal, reason}`                    | Cloudflare / Turnstile / honeypot detection (exception class wired; live-detection probes deferred). |
| 500  | `{error: "internal", reason}`                               | Uncaught agent error — `run_id` lets the reviewer inspect `artifacts/{run_id}/`. |

## Design choices

### Verification-driven discipline

Each spec ran through six to eight named verification gates with explicit human eyeball pause points before any e2e assertion landed. Nine findings surfaced across the build that fixture-only testing would not have caught — six implementation bugs, one spec assumption error, one design-working-as-intended, and one silent-regression-in-gated-test-infrastructure.

**Six were implementation bugs** caught against live forms before they shipped: `page.fill` setting React's DOM `value` without committing component state so the form would not submit; `set_input_files` racing the resume-chip render so the screenshot captured an in-progress UI; `press(ch, delay=N)` interpreted as keystroke-hold rather than inter-key gap and rejecting multi-byte chars; `select_combobox`'s `.first` picking an invisible option when multiple comboboxes shared an option phrase, latent until the `:visible` filter was added; the EEO multi-attempt retry loop corrupting react-select state across attempts and pushing one form to 142s of wall-clock failure before being refactored to ~600ms with open-once-scan.

**One was a spec assumption error.** Valtech's "Are you eligible to work in Singapore?" cannot be authoritatively answered from a US-flavored `work_authorization` payload value. Rather than fictionalize a fill, the finding was recorded and the field stays empty pending a schema split.

**One was design-working-as-intended.** A `Country` `custom_answers` key matched both Modern Health's intended `Country*` combobox and the `intl-tel-input` phone widget's hidden country-code combo. The ambiguous-match warning surfaced both labels in the structured log; the caller-side fix to `Country*` resolved it in under a minute, with no adapter change.

**One was a silent regression in e2e infrastructure.** The Tucows URL allowlist was tightened to `boards.tucows.com` — a hostname that does not resolve in DNS — while the e2e test correctly pointed at the brief's actual URL (`tucows.com/careers/jobs?gh_jid=...`). Because the e2e suite is gated behind `pytest -m e2e` (skipped by `pytest -m "not e2e"`, which is what runs in the dev loop and what the regression-suite invocations have used), the broken allowlist went uncaught between the tightening commit and a manual `curl` against the live API surfaced `ERR_NAME_NOT_RESOLVED`. Fix landed with both variants (`tucows.com` and `www.tucows.com`) plus a regression-guard test asserting the old hostname is now rejected. Live Tucows e2e re-verified at 83s wall-clock (`fields_filled=11`, `questions_answered=3`) — nothing else regressed during the broken interval.

The last two categories are the strongest argument for the gate discipline. The third surfaces *both* my mistakes *and* reality being weirder than expected, with the design's surfacing protocol making the weird cases trivially fixable from the caller's side. The fourth is a reminder that pytest-marker gating cuts both ways: it keeps the dev loop fast, but the gated path needs its own re-run cadence (and ideally a CI matrix) — without one, regressions in infrastructure that only the gated tests exercise can sit silently. The README's verification-driven framing is itself the mitigation here: walking through the live `try.sh` against each verified URL during README work surfaced this within minutes.

### Honest under-detection over fabricated coverage

The agent declines to fill several categories rather than guessing. Open-ended question detection is narrowed to `<textarea>` only because Greenhouse's no-code builder lets employers render factual prompts ("How did you hear about us?", "What is your salary expectation?") as either text inputs or textareas — narrowing the DOM signal closes the trap that an early version hit when an LLM correctly refused to invent a referral source. EEO sections are actively *declined* via "Decline to self-identify" rather than autofilled — protected-class data is not payload-driven, ever. GDPR and consent labels are excluded from `custom_answers` matching as hard policy — legal acknowledgments are caller-driven. Per-region work eligibility (the Valtech case) is not auto-inferred from US-flavored payload data; it surfaces as a known schema gap, deferred deliberately.

### Faithful relayer, not inference engine

The agent's contract is to route payload data to form widgets safely; it does not compute, infer, or fabricate applicant facts. `custom_answers` is the executor-side contract — in production, an upstream system (resume parsing, structured profile, LLM-driven question matching) generates the per-form answers, and the agent routes them. Computing what to answer is upstream concern.

Relatedly, `work_authorization` is intentionally an open string rather than an enum. The agent substring-matches the value against the form's actual combobox options at fill time, which keeps the schema decoupled from per-employer phrasing variation.

### Spec-then-code rhythm

Eight specs (000–007) each shipped as a coherent commit cluster: spec doc → implementation commits → e2e updates → implementation findings appended back to the spec. The sequence is visible end-to-end in `git log`. The discipline is not ritual — each spec captures the non-obvious decisions before code, so review (and self-review) has a written contract to compare against, and every gate finding lands in the same document as the assumptions it tested.

### Structured observability

Every step in the `apply` flow emits a JSON log line bound to the request's `run_id`, naming the step (`fill_standard_fields`, `select_eeo_decline`, `fill_custom_answers`, `answer_question`, `upload_resume`, `click_submit`) and its outcome (`filled`, `eeo_declined`, `custom_answer_filled`, `custom_answer_ambiguous`, `custom_answer_no_match`, `custom_answer_unsupported_shape`, `answered`, `llm_failed`, `uploaded`, `submitted`). The API response carries machine-readable `error` and `reason` fields per failure mode; per-run screenshots land in `artifacts/{run_id}/` for visual confirmation. The principle: root cause should be answerable from the response and logs alone. Spec 007 gate 6 demonstrated this in production — the Country/Phone collision surfaced as a structured warning naming both colliding labels, the caller adjusted the payload key, no agent code touched.

## What's been tested

83 unit tests cover the layered architecture — schema validation, URL allowlist, EEO matching, widget-shape dispatch, open-question enumeration, label-pattern exclusions, and the `custom_answers` exclusion set with its three skip paths. Browser-dependent code is fixture-driven: synthetic HTML loaded into real Playwright pages, so the unit suite exercises the same DOM API as production rather than mocking the browser surface.

Four live e2es cover the four URL families surfaced in the Greenhouse verified set: direct host (Modern Health), EU subdomain (Valtech), iframe-embedded via `?gh_jid=` (Tucows), and the legacy `boards.greenhouse.io` (Transcarent). Each spec landed through manual eyeball verification at its load-bearing live gate before the e2e assertions were updated — no asserted count was committed without first being seen rendered in `artifacts/{run_id}/final.png`.

## Non-goals

- **Multi-ATS support.** Greenhouse only by design; the per-ATS adapter is the pluggable seam for Lever / Workday / Ashby.
- **Captcha solving.** A Cloudflare or hCaptcha wall returns 503 with `bot_blocked` and stops; the agent doesn't try to defeat interactive challenges.
- **Auto-submit by default.** `dry_run=true` is the default; a misconfigured payload against a real posting cannot create a real application.
- **Inferring applicant facts.** The agent does not derive work history, eligibility, or demographic answers from non-explicit payload data.
- **Auto-consenting on legal acknowledgments.** GDPR, terms, and privacy-policy checkboxes are never auto-clicked.

## What I'd do with more time

- **Resume PDF parsing.** Today the resume is uploaded as a file and the recruiter reads it. Structured extraction of years-of-experience and prior employers would let the agent answer screening combos like "Do you have 5+ years of PM experience?" deterministically from CV data — closing the screening-question gap without `custom_answers` requiring upstream to pre-supply every answer.
- **OpenAI-compatible base URL.** The LLM client currently hard-codes Anthropic + OpenAI fallback. Exposing `OPENAI_API_BASE` would let the agent run against DeepSeek / Together / Groq for cost-driven deployments without code changes.
- **`home_address` payload extension.** Transcarent's home-address text input is currently unfilled because the schema has no field for it; gate-1 inspection in spec 007 confirmed it as a `custom_answers` candidate, but a structured field is the right long-term shape.
- **Live BotBlocked detection.** Bot mitigation in the outbound direction is shipped: `playwright-stealth`, human-like keystroke jitter with per-character delays, scroll-then-click motions, configurable human pauses. What's deferred is the reactive path — when stealth fails and the form returns a Cloudflare interstitial or Turnstile challenge, the agent should detect it and raise `BotBlocked`. The exception class and 503 mapping are wired; the detection probes (Cloudflare body markers, Turnstile script tags, honeypot field presence) are the next iteration. Today, a Cloudflare interstitial would surface as a generic Playwright timeout rather than a specific 503.
- **Schema split for `work_authorization`.** Today's single field cleanly fills US-style descriptive authorization questions ("I am authorized to work for any employer") on Modern Health, Tucows, and Transcarent. It deliberately does not fill Valtech's "Are you eligible to work in Singapore?" — that's a per-region binary question the US-flavored payload value cannot authoritatively answer, and during spec 005 gate-4 verification I declined to fictionalize a fill. The right structural fix is a separate `role_eligibility` field; until then, the gap is honest rather than disguised.
