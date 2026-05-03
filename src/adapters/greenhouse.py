import re
from dataclasses import dataclass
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

# Per-employer custom-question comboboxes have dynamic input ids
# (`question_35724340002` etc.) but stable label wording. We resolve their
# trigger via `get_by_label(<pattern>)` rather than a CSS id selector.
# Patterns are case-insensitive substrings; broaden if a sample form uses
# different phrasing rather than narrowing per-employer.
COMBOBOX_FIELDS: dict[str, str] = {
    "location_city": r"city|location",
    "work_authorization": r"authoriz",
}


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


async def fill_standard_fields(root: FormRoot, applicant: Applicant) -> int:
    """Fill the standard payload fields, dispatching per widget shape.

    Text fields use the Modern strategy uniformly (per-char typing + Tab) — it
    fires the events React listens for so state commits and onBlur validation
    runs, and works on real Classic pages too at a small per-char cost.

    Combobox fields (`location_city`, `work_authorization`) branch on
    `detect_platform`: Modern → react-select via `select_combobox`; Classic →
    native `select_option(label=...)`. The Classic branch is unverified live
    (no Classic sample in the verified set has these fields wired) — spec 003
    documents this as a known limitation.

    All optional fields follow the fill-conditionally rule: skip silently when
    either the payload omits the value or the form lacks the input.
    `fields_filled` only counts what was actually written.
    """
    platform = await detect_platform(root)
    filled = 0

    for field in ("first_name", "last_name", "email", "phone"):
        await _type_into(root, SELECTORS[field], getattr(applicant, field))
        filled += 1

    if applicant.preferred_first_name:
        sel = SELECTORS["preferred_first_name"]
        if await root.locator(sel).count() > 0:
            await _type_into(root, sel, applicant.preferred_first_name)
            filled += 1

    for field, label_pattern in COMBOBOX_FIELDS.items():
        value: str | None = getattr(applicant, field)
        if not value:
            continue
        trigger = root.get_by_label(re.compile(label_pattern, re.IGNORECASE)).first
        if await trigger.count() == 0:
            continue
        if platform == "modern":
            await select_combobox(root, trigger, value)
        else:
            await trigger.select_option(label=value)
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
    for el in candidates:
        if await el.evaluate(_EXCLUSION_CHECK_JS, exclusions):
            continue
        label_raw = await el.evaluate(_LABEL_RESOLVER_JS)
        if not isinstance(label_raw, str) or not label_raw:
            continue
        required_raw = await el.evaluate(
            "el => el.required || el.getAttribute('aria-required') === 'true'"
        )
        if not _is_question_shaped(label_raw, bool(required_raw)):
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
