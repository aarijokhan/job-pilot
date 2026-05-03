import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import Literal, TypeAlias

from playwright.async_api import Frame, Locator, Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from src.agent import human
from src.api.schemas import Applicant
from src.exceptions import AgentError, FieldNotFound

UPLOAD_CONFIRM_TIMEOUT_MS = 30_000
COMBOBOX_OPTION_TIMEOUT_MS = 5_000

FormRoot: TypeAlias = Page | Frame

SELECTORS: dict[str, str] = {
    "first_name": "#first_name",
    "last_name": "#last_name",
    "email": "#email",
    "phone": "#phone",
    "preferred_first_name": "#preferred_name",
    "resume_input": 'input[type="file"]',
    "submit": 'button[type="submit"]',
}

# Per-employer custom-question fields have dynamic input ids
# (`question_35724340002` etc.) but stable label wording. We resolve their
# trigger via `get_by_label(<pattern>)` rather than a CSS id selector.
# Patterns are case-insensitive substrings; broaden if a sample form uses
# different phrasing rather than narrowing per-employer.
#
# Spec 005 rename — these fields are no longer assumed to be comboboxes.
# Greenhouse's no-code form builder lets employers pick the widget type
# independently of the question phrasing, so the same `work_authorization`
# label can resolve to a react-select combobox (Modern Health, Tucows,
# Transcarent) or a plain text input (Valtech). `fill_standard_fields`
# inspects the resolved element via `detect_widget_shape` and dispatches
# accordingly.
#
# `eligible to work` joins the work_authorization regex to catch Valtech's
# "Are you eligible to work in Singapore?" — the "to work" disambiguator
# preserves the work-status intent without admitting general-eligibility
# false positives ("eligible for stock options", "relocation eligibility").
LABELED_QUESTION_FIELDS: dict[str, str] = {
    "location_city": r"city|location",
    "work_authorization": r"authoriz|eligible to work",
    # Spec 006: closes the brief's standard-fields contract. All four
    # verified Greenhouse forms render LinkedIn as a plain <input type="text">
    # with a dynamic id (`question_NNN`) and the label phrasing "LinkedIn
    # Profile" (Modern Health adds the required `*`). The `r"linkedin"`
    # case-insensitive substring catches all of them via get_by_label;
    # detect_widget_shape returns text_input; fill_standard_fields routes
    # through the text_input branch added in spec 005.
    "linkedin_url": r"linkedin",
}

# EEO / demographic field detection. Two-stage:
#   1. `#demographic-section [role="combobox"]` — Greenhouse's canonical wrapper.
#   2. label-pattern fallback for forms whose demographic section uses a
#      different ID or no wrapping section.
# Both stages are unioned and deduped by element identity.
EEO_LABEL_PATTERNS: tuple[str, ...] = (
    r"gender",
    r"\brace\b|ethnicit",
    r"hispanic|latin",
    r"veteran",
    r"disab",
)

# Decline phrasing varies per Greenhouse template. Order matters: the most
# common phrasings on Greenhouse today are "Decline To Self Identify" (note
# capitalization, no hyphen — race/ethnicity sections) and "I don't wish to
# answer" (veteran/disability sections), so they lead the tuple. Every entry
# is a FULL standalone decline phrase — never a partial-phrase fragment.
# Substring fragments would falsely match e.g. "No, I do not have a disability"
# on the disability section, which is an active negative health declaration,
# not a decline. Discipline: append full phrases, never widen with fragments.
EEO_DECLINE_VALUES: tuple[str, ...] = (
    "Decline To Self Identify",
    "I don't wish to answer",
    "I do not wish to answer",  # Modern Health pronouns (expanded form, no contraction)
    "I prefer not to disclose",
    "Prefer not to answer",
    "Decline to self-identify",
    "Decline to disclose",  # Tucows (all 5 combos)
    "I do not want to answer",  # Transcarent disability ("want" vs "wish")
)


async def detect_platform(root: FormRoot) -> Literal["classic", "modern"]:
    """Detect Greenhouse render platform via ADR-0003 signals.

    Defaults to "modern" when neither signal is present: the Modern strategy
    (per-char typing + Tab) works on real Classic pages too at a small per-char
    cost, while defaulting to "classic" would silently wrong-strategy any
    future GH variant we don't yet have a signal for. See spec 002 edge cases.
    """
    if await root.locator('form[data-discover="true"]').count() > 0:
        return "modern"
    if await root.locator('[class*="remix-css-"]').count() > 0:
        return "modern"
    return "modern"


IFRAME_ATTACH_TIMEOUT_MS = 5_000

# Match the Greenhouse iframe by host prefix on `src`, not by substring.
# Substring (`[src*="greenhouse.io"]`) false-positives on third-party iframes
# whose src includes a URL-encoded `parent=…greenhouse.io…` fragment — Modern
# Health embeds a Google API proxy iframe of exactly that shape, which would
# otherwise be picked as the form root. Comma-list the three known hosts.
GREENHOUSE_IFRAME_SELECTOR = (
    'iframe[src^="https://job-boards.greenhouse.io/"], '
    'iframe[src^="https://boards.greenhouse.io/"], '
    'iframe[src^="https://job-boards.eu.greenhouse.io/"]'
)


async def resolve_form_root(page: Page) -> FormRoot:
    """Return the Greenhouse iframe's content frame if present, else the page.

    Detection is by DOM (`GREENHOUSE_IFRAME_SELECTOR`), not URL pattern, so a
    future host that embeds GH the same way works without a code change.
    The iframe is often injected by parent-page JS after `domcontentloaded`,
    so we wait briefly for it to attach before falling back to `page`. The
    wait resolves immediately if the iframe is already attached, so direct
    URLs pay the full timeout only when there is no iframe at all.
    """
    iframe = page.locator(GREENHOUSE_IFRAME_SELECTOR).first
    try:
        await iframe.wait_for(state="attached", timeout=IFRAME_ATTACH_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        return page
    handle = await iframe.element_handle()
    if handle is None:
        return page
    frame = await handle.content_frame()
    if frame is None:
        return page
    await frame.wait_for_load_state("domcontentloaded")
    return frame


WidgetShape: TypeAlias = Literal[
    "combobox", "native_select", "textarea", "text_input", "unsupported"
]


async def detect_widget_shape(locator: Locator) -> WidgetShape:
    """Inspect a label-resolved element and classify its widget shape.

    Returns one of `combobox` (react-select), `native_select` (Classic
    `<select>`), `textarea` (`<textarea>`), `unsupported` (checkbox / radio
    / file / date-time inputs), or `text_input` (plain `<input>` of any
    typeable type). Single round-trip JS evaluator that reads `role` and
    `tagName` plus `type` for `<input>` elements.

    `unsupported` is explicit (spec 007) rather than collapsed into the
    default-safe-branch: typing characters into a checkbox would be a
    worse failure than the visible-miss behavior the text_input fallback
    produces for genuinely-unknown shapes.

    Default-safe-branch: any shape that doesn't match the recognised set
    returns `text_input` — the loud-failing tolerant fallback. `_type_into`
    either lands the value visibly in the screenshot or misses visibly;
    `select_combobox` against a non-listbox times out silently for ~5s
    and produces no diagnostic. Per the user's dispatch-defaults rule
    (memory: feedback_default_safe_branch).
    """
    raw: str = await locator.evaluate(
        """el => {
            const role = (el.getAttribute && el.getAttribute('role')) || '';
            if (role.toLowerCase() === 'combobox') return 'combobox';
            if (el.tagName === 'SELECT') return 'native_select';
            if (el.tagName === 'TEXTAREA') return 'textarea';
            if (el.tagName === 'INPUT') {
                const t = (el.getAttribute('type') || 'text').toLowerCase();
                const blocked = [
                    'checkbox','radio','file',
                    'date','datetime-local','time','week','month'
                ];
                if (blocked.includes(t)) return 'unsupported';
            }
            return 'text_input';
        }"""
    )
    if raw == "combobox":
        return "combobox"
    if raw == "native_select":
        return "native_select"
    if raw == "textarea":
        return "textarea"
    if raw == "unsupported":
        return "unsupported"
    return "text_input"


async def fill_standard_fields(root: FormRoot, applicant: Applicant) -> int:
    """Fill the standard payload fields, dispatching per widget shape.

    Text fields use the Modern strategy uniformly (per-char typing + Tab) — it
    fires the events React listens for so state commits and onBlur validation
    runs, and works on real Classic pages too at a small per-char cost.

    Labeled-question fields (`location_city`, `work_authorization`) branch on
    `detect_widget_shape`: react-select combobox → `select_combobox`; native
    `<select>` → `select_option(label=...)`; plain text input → `_type_into`.
    Greenhouse's no-code form builder lets employers pick widget type per-form,
    so the same label can land on different DOM shapes — Valtech renders
    "Are you eligible to work in Singapore?" as a plain text input where
    Modern Health/Tucows/Transcarent render the equivalent question as a
    react-select combobox. Spec 005 unfreezes this by inspecting at runtime.

    All optional fields follow the fill-conditionally rule: skip silently when
    either the payload omits the value or the form lacks the input.
    `fields_filled` only counts what was actually written.
    """
    filled = 0

    for field in ("first_name", "last_name", "email", "phone"):
        await _type_into(root, SELECTORS[field], getattr(applicant, field))
        filled += 1

    if applicant.preferred_first_name:
        sel = SELECTORS["preferred_first_name"]
        if await root.locator(sel).count() > 0:
            await _type_into(root, sel, applicant.preferred_first_name)
            filled += 1

    for field, label_pattern in LABELED_QUESTION_FIELDS.items():
        # Spec 006: linkedin_url is HttpUrl (not str), so the value can be
        # str | HttpUrl | None across the dispatch dict's keys. Stringify
        # at the type-into site — str(HttpUrl(...)) returns the URL string.
        raw_value = getattr(applicant, field)
        if not raw_value:
            continue
        value = str(raw_value)
        trigger = root.get_by_label(re.compile(label_pattern, re.IGNORECASE)).first
        if await trigger.count() == 0:
            continue
        shape = await detect_widget_shape(trigger)
        if shape == "combobox":
            await select_combobox(root, trigger, value)
        elif shape == "native_select":
            await trigger.select_option(label=value)
        else:
            # text_input — type directly into the resolved element rather than
            # via SELECTORS, since labeled-question inputs have dynamic ids.
            await human.scroll_into_view_then_click(trigger)
            await human.type_with_jitter(trigger, value)
            await trigger.press("Tab")
        filled += 1

    return filled


async def _type_into(root: FormRoot, selector: str, value: str) -> None:
    locator = root.locator(selector)
    await human.scroll_into_view_then_click(locator)
    await human.type_with_jitter(locator, value)
    await locator.press("Tab")


async def select_combobox(root: FormRoot, trigger: Locator, value: str) -> None:
    """Drive a react-select-style combobox: open, type to filter, click option.

    `trigger` is the typeable element — either an `<input role="combobox">`
    (Modern Greenhouse with `get_by_label` resolution) or an outer wrapper
    that contains such an input (the unit-test fixture). The helper detects
    which and types into the right place.

    Works for both autocomplete-list (server-filtered, e.g. location_city) and
    static-options (client-filtered, e.g. work_authorization) shapes — both
    surface the same DOM contract: clicking the trigger exposes one or more
    `role="option"` items, then `value` substring-matches (case-insensitive)
    against their rendered text.

    Callers should pass a value specific enough to disambiguate options that
    share a prefix (e.g. "I am authorized" rather than "Yes" when both
    "Yes, I am authorized" and "Yes, I require sponsorship" exist).

    Raises `FieldNotFound` if the trigger can't be opened or no option matches.
    """
    try:
        await human.scroll_into_view_then_click(trigger)
    except PlaywrightTimeoutError as err:
        raise FieldNotFound("combobox trigger could not be clicked") from err

    is_input = await trigger.evaluate("el => el.tagName === 'INPUT'")
    typeable = trigger if is_input else trigger.locator("input").first
    await human.type_with_jitter(typeable, value)

    # `:visible` filter is load-bearing when multiple comboboxes on the page
    # share option text (e.g. EEO gender + race both expose "Decline To Self
    # Identify"). Without it, `.first` picks the first DOM match — typically
    # in a closed listbox — and `wait_for(visible)` then times out forever.
    option = root.locator('[role="option"]:visible').filter(
        has_text=re.compile(re.escape(value), re.IGNORECASE)
    ).first
    try:
        await option.wait_for(state="visible", timeout=COMBOBOX_OPTION_TIMEOUT_MS)
        await human.scroll_into_view_then_click(option)
    except PlaywrightTimeoutError as err:
        raise FieldNotFound(f"no combobox option matched {value!r}") from err


async def _element_key(locator: Locator) -> str:
    """Stable identifier for cross-stage dedup in `select_eeo_decline`.

    Playwright `ElementHandle` objects don't compare by identity even when they
    reference the same DOM node, so a `set[ElementHandle]` won't dedup as
    expected. We use `id` when present (the common case on Greenhouse — every
    react-select input gets a stable id), falling back to a truncated outerHTML
    when not.
    """
    raw = await locator.evaluate(
        "el => el.id ? `id:${el.id}` : `html:${el.outerHTML.slice(0, 200)}`"
    )
    return str(raw)


async def _select_decline_from_combobox(
    root: FormRoot, trigger: Locator, decline_phrases: tuple[str, ...]
) -> bool:
    """Open `trigger`'s listbox, scan visible options, click the first option
    whose text matches any phrase in `decline_phrases`. Return True on click.

    Pivoted away from the spec's `select_combobox(root, trigger, value)` retry
    loop because that loop was state-corrupting in practice: between attempts,
    the typed text accumulated in the input and the second click on the
    trigger toggled the listbox closed instead of reopening it. Gate-5 live
    Tucows showed 5 EEO combos × 5 phrases × 5s timeout each = ~125s of
    failed-retry overhead, with `declined == 0`.

    Open-once-scan is cheaper (one round-trip per combo) and matches whichever
    decline phrase the form happens to use without depending on tuple order.
    Substring match on full standalone phrases is what keeps the disability
    section safe — "I don't wish to answer" doesn't match
    "No, I do not have a disability" because no decline phrase is a substring
    of the negative-answer phrasing.
    """
    try:
        await human.scroll_into_view_then_click(trigger)
    except PlaywrightTimeoutError:
        return False

    pattern = re.compile(
        "|".join(re.escape(p) for p in decline_phrases),
        re.IGNORECASE,
    )
    options = root.locator('[role="option"]:visible')
    try:
        await options.first.wait_for(
            state="visible", timeout=COMBOBOX_OPTION_TIMEOUT_MS
        )
    except PlaywrightTimeoutError:
        return False

    count = await options.count()
    for i in range(count):
        opt = options.nth(i)
        text = (await opt.text_content() or "").strip()
        if pattern.search(text):
            try:
                await human.scroll_into_view_then_click(opt)
                return True
            except PlaywrightTimeoutError:
                continue

    # No decline phrase among visible options. Close the listbox so the next
    # combobox in the outer loop can open cleanly — react-select listens for
    # Escape on the focused element.
    try:
        await root.locator(":focus").first.press("Escape", timeout=2_000)
    except PlaywrightTimeoutError:
        pass
    return False


async def select_eeo_decline(root: FormRoot) -> int:
    """Select 'Decline to self-identify' on every EEO combobox the form exposes.

    Detection is two-stage:
      1. `#demographic-section [role="combobox"]` — Greenhouse's canonical
         wrapper. Fast, deterministic, covers most forms.
      2. Label-pattern fallback (`EEO_LABEL_PATTERNS`) — catches forms whose
         demographic section uses a different ID or no wrapping section.

    The two stages are unioned and deduped by element identity (`_element_key`).
    For each trigger we open the listbox once and scan visible options for any
    `EEO_DECLINE_VALUES` substring; the first match wins.

    Per the user's default-safe-branch rule: skip-and-log when no decline
    phrase matches, never type a substituted value into a demographic field.
    Hidden triggers (honeypots) are skipped via `is_visible()`.

    Returns the count of successfully declined combos.
    """
    triggers: list[Locator] = []
    seen_keys: set[str] = set()

    section_combos = root.locator('#demographic-section [role="combobox"]')
    section_count = await section_combos.count()
    for i in range(section_count):
        candidate = section_combos.nth(i)
        key = await _element_key(candidate)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        triggers.append(candidate)

    for pattern in EEO_LABEL_PATTERNS:
        candidate = root.get_by_label(re.compile(pattern, re.IGNORECASE)).first
        if await candidate.count() == 0:
            continue
        key = await _element_key(candidate)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        triggers.append(candidate)

    declined = 0
    for trigger in triggers:
        if not await trigger.is_visible():
            continue  # honeypot or hidden field — skip
        if await _select_decline_from_combobox(root, trigger, EEO_DECLINE_VALUES):
            declined += 1
    return declined


async def upload_resume(root: FormRoot, path: str) -> None:
    """Upload the resume and wait for the filename chip — same on both platforms.

    Greenhouse runs an async parse after upload; the chip only renders once
    parse succeeds. Without this wait, a screenshot taken immediately after
    `set_input_files()` captures the in-progress UI rather than the final state.
    """
    await root.locator(SELECTORS["resume_input"]).first.set_input_files(path)
    filename = Path(path).name
    try:
        await root.get_by_text(filename, exact=True).first.wait_for(
            state="visible", timeout=UPLOAD_CONFIRM_TIMEOUT_MS
        )
    except PlaywrightTimeoutError as err:
        raise AgentError(
            f"resume upload did not confirm within "
            f"{UPLOAD_CONFIRM_TIMEOUT_MS // 1000}s — "
            f"Greenhouse parse step may have failed"
        ) from err


async def click_submit(root: FormRoot) -> None:
    await human.scroll_into_view_then_click(root.locator(SELECTORS["submit"]).first)


# Open-ended question pipeline ────────────────────────────────────────────────
#
# Selectors that disqualify a textarea or text input from the LLM pipeline.
# Self-matching selectors check the candidate directly; selectors ending in
# " *" check ancestors via `closest()`. Designed for spec 004 to extend
# (additional EEO patterns) rather than rewrite.
OPEN_QUESTION_EXCLUSIONS: tuple[str, ...] = (
    "#first_name",
    "#last_name",
    "#email",
    "#phone",
    "#preferred_name",
    '[name*="cover_letter"]',
    "#demographic-section *",  # spec 004 territory; matches descendants
    '[role="combobox"]',
    '[id*="linkedin"]',
    '[name*="linkedin"]',
    '[name="g-recaptcha-response"]',  # invisible reCAPTCHA, never type
)

# Spec 005: defense-in-depth against future factual-question fabrication traps.
#
# Spec 003 gate-6 caught the LLM refusing to invent a "How did you hear about
# this job?" answer. The fix was to narrow `enumerate_open_questions` to
# textareas only — Greenhouse's no-code form builder lets employers pick the
# DOM widget independently of the prompt phrasing, so factual questions ("What
# is your salary expectation?", "How did you hear?", "What is your notice
# period?") can render as either short text inputs OR long textareas. The
# textareas-only narrowing closes the trap for every verified-set form today,
# but a future Greenhouse template that renders a salary or how-did-you-hear
# prompt as a textarea would re-open it.
#
# `OPEN_QUESTION_LABEL_EXCLUSIONS` is the second filter: even after the DOM
# narrowing accepts a candidate, the resolved label must NOT match any of these
# factual-question patterns. Three groups, grounded in spec 003 gate-5
# inventories:
#
#   - salary/compensation: Tucows + Valtech both ask, both render as text-input
#     in the verified set; defense against a future textarea variant.
#   - how-did-you-hear: Modern Health asks, renders as text-input today.
#   - current employer / dates: catches Valtech's "availability and notice
#     period" textarea that's currently filter-rejected by coincidence (no `?`,
#     no question word). This makes the under-detection structural.
#
# Discipline (per spec 003's `OPEN_QUESTION_EXCLUSIONS`): future specs APPEND
# to this tuple, never rewrite. Safer to under-detect than over-detect.
OPEN_QUESTION_LABEL_EXCLUSIONS: tuple[str, ...] = (
    r"salary|compensation|pay (range|expectation)",
    r"how did you hear|where did you hear|how (did|do) you (find|learn about)",
    r"current (employer|company|role)|end date|start date|notice period",
)
_OPEN_QUESTION_LABEL_EXCLUSION_RE = re.compile(
    "|".join(OPEN_QUESTION_LABEL_EXCLUSIONS),
    re.IGNORECASE,
)

_QUESTION_FIRST_WORD = re.compile(
    r"^\s*(why|what|how|describe|tell|explain)\b",
    re.IGNORECASE,
)
_TECHNICAL_LABEL = re.compile(
    r"technical|engineering|experience with|project",
    re.IGNORECASE,
)
_PROSE_LABEL_MIN_LENGTH = 50

_LABEL_RESOLVER_JS = """el => {
  // Spec order: <label for="id"> → aria-labelledby → closest preceding <label>.
  if (el.id) {
    const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    if (lbl) {
      const t = lbl.textContent.trim();
      if (t) return t;
    }
  }
  const labelledBy = el.getAttribute('aria-labelledby');
  if (labelledBy) {
    const target = document.getElementById(labelledBy);
    if (target) {
      const t = target.textContent.trim();
      if (t) return t;
    }
  }
  let cur = el;
  for (let i = 0; i < 8 && cur; i++) {
    if (cur.parentElement) {
      const lbl = cur.parentElement.querySelector('label');
      if (lbl) {
        const t = lbl.textContent.trim();
        if (t) return t;
      }
    }
    cur = cur.parentElement;
  }
  return '';
}"""

_EXCLUSION_CHECK_JS = """(el, exclusions) => {
  for (const sel of exclusions) {
    if (sel.endsWith(' *')) {
      if (el.closest(sel.slice(0, -2))) return true;
    } else {
      if (el.matches(sel)) return true;
    }
  }
  return false;
}"""


@dataclass
class OpenQuestion:
    """A textarea or text input whose label looks like an open-ended question.

    Holds the live `Locator` rather than a CSS selector — the orchestrator
    fills via `fill_open_question(question, answer)` while still on the same
    page, so the locator is valid for the lifetime of the request.
    """

    locator: Locator
    label: str
    max_words: int


def _is_question_shaped(label: str, required: bool) -> bool:
    if label.rstrip().endswith("?"):
        return True
    if _QUESTION_FIRST_WORD.match(label):
        return True
    if required and len(label) > _PROSE_LABEL_MIN_LENGTH:
        return True
    return False


def _max_words_for(label: str) -> int:
    return 200 if _TECHNICAL_LABEL.search(label) else 120


async def enumerate_open_questions(root: FormRoot) -> list[OpenQuestion]:
    """Find textareas whose labels look like open-ended questions.

    Two-step: first drop any candidate matching `OPEN_QUESTION_EXCLUSIONS`
    (cover-letter, demographic section, comboboxes, LinkedIn, invisible
    reCAPTCHA), then keep only those whose label passes the shape filter
    (ends with `?`, starts with a question word, or is required AND
    prose-shaped >50 chars).

    Candidates are textareas only. Single-line text inputs were tried initially
    but produced a fabrication trap on Modern Health's "How did you hear about
    this job?" — the LLM correctly refused to invent a source. The DOM signal
    is doing real work: textareas mean "expect substantive narrative", text
    inputs mean "expect short factual answer". Routing factual questions to
    the LLM leads to hallucination or refusal; honoring the DOM signal avoids
    both. See spec 003 Implementation findings (gate 6).

    Per the implementation note: errs on the side of under-detection — better
    to skip a real question than to LLM-fill a field that shouldn't be touched.
    """
    candidates = await root.locator("textarea").all()
    questions: list[OpenQuestion] = []
    exclusions = list(OPEN_QUESTION_EXCLUSIONS)
    eeo_pattern = re.compile("|".join(EEO_LABEL_PATTERNS), re.IGNORECASE)
    for el in candidates:
        if await el.evaluate(_EXCLUSION_CHECK_JS, exclusions):
            continue
        label_raw = await el.evaluate(_LABEL_RESOLVER_JS)
        if not isinstance(label_raw, str) or not label_raw:
            continue
        # Drop EEO-shaped textareas even when no `#demographic-section` wrapper
        # exists. The selector-based exclusion above only catches the wrapped
        # case; this catches forms whose demographic prompts are bare.
        if eeo_pattern.search(label_raw):
            continue
        # Spec 005: drop factual-question labels (salary, how-did-you-hear,
        # current employer / dates). Defense in depth on top of the textareas-
        # only narrowing — catches future Greenhouse templates that render a
        # factual prompt as a textarea.
        if _OPEN_QUESTION_LABEL_EXCLUSION_RE.search(label_raw):
            continue
        required_raw = await el.evaluate(
            "el => el.required || el.getAttribute('aria-required') === 'true'"
        )
        if not _is_question_shaped(label_raw, bool(required_raw)):
            continue
        # Spec 007 — pre-fill guard. fill_custom_answers runs before this
        # loop and may have written a caller-supplied answer into a
        # screening-question textarea (e.g. a Tucows free-form prompt).
        # Without this check, the LLM would overwrite the applicant's
        # authored answer — silent correctness bug.
        existing = await el.input_value()
        if existing.strip():
            continue
        questions.append(
            OpenQuestion(
                locator=el,
                label=label_raw,
                max_words=_max_words_for(label_raw),
            )
        )
    return questions


OPEN_QUESTION_FILL_TIMEOUT_MS = 60_000


async def fill_open_question(question: OpenQuestion, answer: str) -> None:
    """Type the answer into the question's textarea via the human pattern.

    The 60s `timeout_ms` is forwarded to `type_with_jitter`'s disabled-mode
    `press_sequentially` call. A 200-word answer at 20ms/char is ~24s of
    typing, past Playwright's 15s default. The jitter-on path doesn't need
    the timeout (per-char presses are short) but the plumbing is symmetric.
    """
    await human.scroll_into_view_then_click(question.locator)
    await human.type_with_jitter(
        question.locator, answer, timeout_ms=OPEN_QUESTION_FILL_TIMEOUT_MS
    )
    await question.locator.press("Tab")


# Spec 007 — custom_answers payload extension ────────────────────────────────

# Hard-policy exclusion: GDPR / consent opt-in is legally caller-driven and
# the agent does not fill checkboxes regardless. The pattern matches typical
# consent-clause phrasings rather than every conceivable variant; the spec's
# non-goals make this scope explicit.
_GDPR_LABEL_RE = re.compile(
    r"\b(gdpr|consent|terms|privacy policy|agree to)\b", re.IGNORECASE
)

# Labels that belong to fill_standard_fields or select_eeo_decline. Built
# once at import time from the existing pattern tuples — never duplicated
# inline, so widening LABELED_QUESTION_FIELDS or EEO_LABEL_PATTERNS in a
# future spec automatically tightens the custom_answers exclusion too.
_CUSTOM_ANSWER_LABEL_EXCLUSION_RE = re.compile(
    "|".join(
        list(LABELED_QUESTION_FIELDS.values())
        + list(EEO_LABEL_PATTERNS)
        + [_GDPR_LABEL_RE.pattern]
    ),
    re.IGNORECASE,
)

_STANDARD_FIELD_IDS: frozenset[str] = frozenset(
    sel.lstrip("#") for sel in SELECTORS.values() if sel.startswith("#")
)

# Per-element classifier — single JS round-trip returns everything the
# Python-side filter needs. Avoids enumerating every excluded element on the
# page (which would scale O(form size) per key) in favor of O(candidates) work.
_CUSTOM_ANSWER_META_JS = """el => ({
  id: el.id || '',
  tag: el.tagName,
  type: (el.getAttribute('type') || '').toLowerCase(),
  in_demographic: !!el.closest('#demographic-section'),
  is_resume_input: el.tagName === 'INPUT'
    && (el.getAttribute('type') || '').toLowerCase() === 'file',
  is_submit: el.tagName === 'BUTTON'
    && (el.getAttribute('type') || '').toLowerCase() === 'submit',
  // React-select renders a hidden inner <input> alongside the visible
  // role=combobox wrapper; both share the same <label>. Mark inner inputs
  // so the candidate dedup drops them — otherwise every combobox key would
  // be reported as ambiguous-with-its-own-shadow.
  is_react_select_inner: el.tagName === 'INPUT' &&
    !el.id &&
    (el.getAttribute('role') || '') !== 'combobox' &&
    !!el.closest('[class*="select"]'),
})"""


CustomAnswerStatus: TypeAlias = Literal[
    "filled", "no_match", "ambiguous", "unsupported_shape"
]


@dataclass
class CustomAnswerOutcome:
    """Per-key result of `fill_custom_answers`. The orchestrator iterates
    these to drive its structured logging and `fields_filled` accounting,
    keeping the adapter log-silent and the orchestrator the single owner
    of `run_id`-bound logging context.
    """

    key: str
    status: CustomAnswerStatus
    shape: WidgetShape | None = None
    matched_labels: list[str] = dc_field(default_factory=list)


async def fill_custom_answers(
    root: FormRoot, custom_answers: dict[str, str]
) -> list[CustomAnswerOutcome]:
    """Fill arbitrary form fields by substring-matching `custom_answers` keys
    against form labels and dispatching by widget shape.

    Per-key behavior:
      - 0 unfiltered candidates → `no_match`. Either the key didn't match any
        label, or the only matches were in the exclusion set (standard /
        EEO / resume / GDPR / submit). Visible incompleteness > silent
        overlap with the standard-field path. If a caller supplies
        `custom_answers["work_authorization"]` intending to override, the
        standard-field path runs first; the resolved element is dropped here
        and the key surfaces as `no_match` — by design (one source of truth
        per field).
      - 2+ candidates → `ambiguous`. Skip; surface up to 5 matched labels so
        the caller can pick a more specific substring.
      - 1 candidate, shape=`unsupported` → `unsupported_shape`. Skip; the
        spec's non-goals exclude checkbox / radio / file / date inputs.
      - 1 candidate, shape ∈ {`combobox`, `native_select`, `textarea`,
        `text_input`} → dispatch and mark `filled`.

    The adapter returns structured outcomes; the orchestrator owns the
    structured-logging side. Combobox/native_select dispatch errors raise
    (caller-supplied option text not in the form's option list is a payload
    bug worth surfacing as 422/500, not silently skipping) — see spec edge
    cases.
    """
    outcomes: list[CustomAnswerOutcome] = []
    for key, value in custom_answers.items():
        pattern = re.compile(re.escape(key), re.IGNORECASE)
        raw_candidates = await root.get_by_label(pattern).all()

        kept: list[tuple[Locator, str]] = []
        seen_keys: set[str] = set()
        for el in raw_candidates:
            try:
                meta = await el.evaluate(_CUSTOM_ANSWER_META_JS)
            except Exception:  # noqa: BLE001
                continue
            if meta["id"] in _STANDARD_FIELD_IDS:
                continue
            if meta["is_resume_input"] or meta["is_submit"]:
                continue
            if meta["in_demographic"]:
                continue
            if meta["is_react_select_inner"]:
                continue
            label_raw = await el.evaluate(_LABEL_RESOLVER_JS)
            label = label_raw if isinstance(label_raw, str) else ""
            if label and _CUSTOM_ANSWER_LABEL_EXCLUSION_RE.search(label):
                continue
            # Dedup elements that resolve to the same DOM node (Playwright's
            # get_by_label can return the same target twice via different
            # label-resolution paths).
            element_key = await _element_key(el)
            if element_key in seen_keys:
                continue
            seen_keys.add(element_key)
            kept.append((el, label))

        if len(kept) == 0:
            outcomes.append(CustomAnswerOutcome(key=key, status="no_match"))
            continue
        if len(kept) > 1:
            outcomes.append(
                CustomAnswerOutcome(
                    key=key,
                    status="ambiguous",
                    matched_labels=[lbl for _, lbl in kept[:5]],
                )
            )
            continue

        target, _ = kept[0]
        shape = await detect_widget_shape(target)
        if shape == "unsupported":
            outcomes.append(
                CustomAnswerOutcome(
                    key=key, status="unsupported_shape", shape=shape
                )
            )
            continue

        if shape == "combobox":
            await select_combobox(root, target, value)
        elif shape == "native_select":
            await target.select_option(label=value)
        elif shape == "textarea":
            await human.scroll_into_view_then_click(target)
            await human.type_with_jitter(
                target, value, timeout_ms=OPEN_QUESTION_FILL_TIMEOUT_MS
            )
            await target.press("Tab")
        else:  # text_input — default-safe-branch, same path as fill_standard_fields
            await human.scroll_into_view_then_click(target)
            await human.type_with_jitter(target, value)
            await target.press("Tab")

        outcomes.append(
            CustomAnswerOutcome(key=key, status="filled", shape=shape)
        )

    return outcomes
