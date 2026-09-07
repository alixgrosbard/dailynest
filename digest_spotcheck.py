"""
digest_spotcheck — the AI review layer of the daily Digest Spot-Check.

Reads one already-sent digest and reports, in plain English, anything that
looks wrong but can't be known in advance. This is a REVIEW, never a gate:
review_digest FAILS OPEN — any error, timeout, or unparseable response returns
no findings and never raises, so the review can never affect a digest send.

Kept separate from digest_qa_checks (the deterministic, no-LLM path) on
purpose. The client is injected so this is testable without the network.
"""

import json
import re

from digest_qa_checks import Finding, classify_finding
# One shared Opus-rejects-temperature guard for every measurement instrument
# (sim grader, class-audit passes, this review) so the rule can't drift.
# sim_september is stdlib-only at module level, so this import is safe here.
from sim_september import _model_accepts_temperature
import llm_client

from models import DEFAULT_MODEL

REVIEW_MODEL = DEFAULT_MODEL

# Determinism (2026-07-30): the nightly review is a MEASUREMENT instrument,
# not the product, so its sampling is pinned to 0 — same reasoning as
# sim_september's grader. Before this it ran at the model default (temp=1.0),
# so re-reviewing the same digest could produce different findings. Omitted
# entirely for Opus-class models, which 400 on any temperature.
REVIEW_TEMPERATURE = 0.0
_VALID_SEVERITY = {"low", "medium", "high", "catastrophic"}


def _create_dropping_rejected_temperature(client, create_kwargs):
    """messages.create, retrying WITHOUT `temperature` when this SDK build
    rejects the kwarg with a TypeError. Prod logs (2026-08-21/22) show the
    nightly spot-check dying every night on 'Messages.create() got an
    unexpected keyword argument temperature' — the same failure the 2.0
    engine already guards (oneshot_digest._messages_create). The model-side
    guard (_model_accepts_temperature) cannot catch an SDK-side rejection."""
    try:
        return client.messages.create(**create_kwargs)
    except TypeError as e:
        if 'temperature' in str(e) and 'temperature' in create_kwargs:
            kw = dict(create_kwargs)
            kw.pop('temperature', None)
            print('[spotcheck] SDK rejected temperature; retrying without it')
            return client.messages.create(**kw)
        raise

# The rubric. Plain-English findings, JSON out. Covers wrong-kid, wrong-section,
# and wrong-balance (added per senior review) plus the unpredictable long tail.
RUBRIC = """You are QA-reading ONE real DailyNest daily digest before the founder sees it.
DailyNest turns a parent's school/activity emails into one tidy daily digest.
Report anything wrong; do NOT fix anything. Look for:
1. Wrong kid - an item tied to the wrong child, or labelled "Family" when it's clearly one kid's.
2. Wrong balance - in a multi-kid household, items piled on one kid while a sibling who should have items is empty.
3. Wrong section / grouping - an item in the wrong bucket (a far-future item under "This Week"), school-wide items mis-grouped, a person's name treated as a school.
4. Garbled output - duplicated, empty, truncated, or scrambled titles; raw template tokens; broken HTML; a sentence cut mid-word.
5. Missing dates - clearly has a date in its text but renders undated, or is stamped in the past.
6. Lost context - camp/school content stripped of which camp/school it's from; logistics (bring / time / place) that vanished; a bare title with no context.
7. Embarrassing leakage - marketing/promo/package-pickup or adult-only content shown as a kid item; an empty digest that shouldn't be empty.
8. Mismatch - a subject line that doesn't match the contents.
9. Voice - a row that doesn't read like a calm, capable human wrote it.
10. Contradicting itself - a date, name, or status stated one way in one place and a different way elsewhere in the SAME item (e.g. a task says a deadline "has already passed" right next to a date that is still in the future). This is different from #5: #5 is about a date going missing; this is about two claims in the same item disagreeing with each other.

NOT A DEFECT - do not flag: an item showing NO child's name at all (blank, no pill) when nothing in that item's own text names which kid it's for. DailyNest deliberately leaves the label blank rather than guess wrong when it can't tell - a decided policy, not a bug. Only flag under #1 (Wrong kid) if the item's OWN text actually names a specific child and that name was dropped or replaced with the wrong one - a genuinely blank, contextless item is correct behavior and reads as "less helpful," not "wrong."

Write each finding for a busy, non-technical parent (the founder) - plain
English, no engineer jargon (no "orphan rows", "null", "render", "DOM", byte
sizes). Say what a reader would notice, e.g. "Jack's camp items show up with no
camp name attached."

Return ONLY JSON, no prose:
{"findings": [{"severity": "low|medium|high", "message": "one plain sentence"}]}
If the digest looks clean, return {"findings": []}."""

# Prepended to the rubric when a run date is known, so the reviewer anchors every
# temporal judgment ("far-future", "in the past", "nearly a year away") to the
# real today. Without it the model guessed the current date and mis-flagged near
# dates as distant (2026-07-08: 'balance due by August 1, 2026' — 24 days out —
# flagged as 'nearly a year away'). {date} is ISO YYYY-MM-DD; {weekday} is the
# spelled-out day so the model can also sanity-check weekday claims.
_DATE_ANCHOR = (
    "Today is {weekday}, {date}. Judge every date in the digest RELATIVE to "
    "today: a date within the next few weeks is soon/near, not far-future; only "
    "flag a date as 'in the past' if it is genuinely before today. Do the "
    "arithmetic from today's date, never from a guess.\n\n"
)


# ===================================================== first-digest review
# Founder directive 2026-08-04: "I want an extra layer of AI quality check
# before the first Digest goes out - this will set a good foundation." Then
# expanded the same night: "all the errors in Morgan's first Digest, this AI
# should catch. ... a list of things to look for and fix: no marketing, no
# adult events, no dupes, sibling mix up, wrong kid labeling."
#
# Same machinery as the nightly review (one call, pinned temperature,
# _extract_json, TOTAL fail-open) but a FIRST-IMPRESSION rubric anchored on
# the real errors from that first digest, and each finding carries a proposed
# DISPOSITION (hide / reattribute / flag_only) so
# digest_safety_gate.apply_first_digest_fixes can act on it BEFORE the send.
# Findings come back GATE-READY: layer='pre_send', severity='major' (ALWAYS —
# clamped; an AI opinion alone must never reach 'catastrophic'),
# check_id='first_digest_ai_review' (the 'first_digest_' namespace
# _is_first_digest_hold keys its alert wording on).
#
# THE NEVER-GUESS RULE (revised same night — founder felt Family-or-blank-
# only was too strict): a specific-kid reattribution is allowed ONLY with
# cited evidence, and the evidence is verified MECHANICALLY before applying
# (digest_safety_gate._fd_verify_kid_evidence: the cited string must
# literally appear in the item/source text AND map to exactly ONE kid on the
# roster, who must be the proposed kid). Enforced three times: the prompt
# instructs; the parsing here downgrades an evidence-less specific-kid
# proposal to reattribute-to-Family (the model still concluded the current
# label is wrong); the applier downgrades any proposal whose evidence fails
# verification to Family. A blind guess can never land on a specific kid.
FIRST_DIGEST_RUBRIC = """You are QA-reading a brand-new customer's FIRST-EVER DailyNest digest BEFORE it sends, and you are empowered to fix it.
DailyNest turns a parent's school/activity emails into one tidy daily digest. This email is the family's first impression of the product, so judge it the way the parent will: does this digest know my family?

You are given (1) the kids on file for this household - names, schools, camps, grades; note that schools go by campus abbreviations in email (e.g. "Carroll Middle School" may appear as CMS, "Johnson Elementary School" as JES), (2) an inventory of the digest's items with each item's SOURCE (the sender and subject line it was extracted from), and (3) the digest exactly as it will read. Reason from each item's source plus the kid profiles - comprehension, not keyword matching. A district-wide eblast is not the same thing as a note from the kid's own teacher.

Catch everything in this list - every one of these is a real error that reached a real family's first digest:
1. Wrong-campus items from district-wide newsletters - e.g. a "WGES Spirit Shop" event from a district eblast attributed to one kid, when WGES (Walnut Grove Elementary) is a campus none of the family's kids attend. If no kid attends that campus: hide it. If the item is genuinely district-wide: it belongs to the whole family, not one kid.
2. Wrong-grade items - "PSAT Prep for juniors" attributed to an 8th grader. If it cannot apply to any kid in the family, hide it; if it applies but the labelled kid is wrong, reattribute to Family.
3. Sibling school mix-ups - elementary-school items (PTO meeting, parent ID, lunch account) labelled with the middle-school kid instead of the elementary kid. You may reattribute to the RIGHT sibling ONLY when the item or its source carries direct evidence naming that kid or that kid's school (e.g. the item says "Johnson Elementary" and exactly one kid on file attends Johnson Elementary) - and you must cite that evidence. Without direct evidence, reattribute to Family.
4. District-wide items dumped on one kid - "for each student" announcements, district bus passes - labelled as one child's. Reattribute to Family.
5. Marketing leaks - retail promotions (the Sunglass Hut / Five Below class), store sales, anything commercial presented as a kid item. Hide.
6. Adult-only events - galas, parents' nights out, PTA socials, fundraiser dinners with no kid involvement. Hide.
7. Duplicates - the same event or task appearing twice, even with slightly different wording. Hide the redundant copy, keep the more complete one.
8. Anything else embarrassing or confusing as a first impression - garbled or truncated rows, a digest that says the day is clear when the profiles promise real activity. Dates from the last 30 days on a FIRST digest are intended (the letter looks back); do not hide an item only because its date has passed. Do not hide a sports physical, attendance policy, permission slip, measles/exposure alert, or a form from a school on file. Duplicate copies: hide extras, keep one.

For each problem, return a finding with a proposed disposition:
- action "hide": the item should not appear at all (marketing, adult-only, wrong-campus with no matching kid, the redundant copy of a duplicate). Hidden items are recoverable, never deleted.
- action "reattribute" with "to": "Family" (belongs to the whole family), "to": "" (no attribution - show the item with no kid label), or "to": a specific kid's name - ONLY with evidence, see the hard rule below.
- action "flag_only": something is wrong but neither of the above fixes it.
THE HARD RULE - NEVER GUESS A KID: you may propose reattributing an item to a specific child ONLY when you can cite direct evidence, in the "evidence" field, of exactly the words from the item or its source (title, subject line, or sender) that identify that kid - the kid's own name, or the name of a school that exactly one kid on file attends. The code verifies your evidence mechanically: if the cited words do not literally appear in the item/source, or they do not point to exactly one kid on file, or they point to a different kid than the one you named, your proposal is downgraded to "Family". Inference, vibes, or "probably" are not evidence. When in doubt, use "Family" or "" - a wrong specific kid is far worse than Family.

Only report problems genuinely bad enough to matter; skip nitpicks, tone, and style preferences - a sparse but honest first digest is fine. Do not flag an item showing NO child's name at all (blank, no pill) when nothing in its own text names which kid it's for: DailyNest deliberately leaves the label blank rather than guess wrong - a decided policy, not a bug.

Do NOT propose demoting an item's CURRENT kid label to Family just because the item's own text is silent on which kid it's for. Silence is not evidence of a wrong label - the current label may already be correct for a reason you cannot see in the text alone (matched by the sender, or the kid's own registered activity/camp on file, e.g. a "Tennis" class item on a kid whose profile lists Tennis as an activity). Only propose a change when there is a POSITIVE reason to doubt the current label - direct evidence pointing to a DIFFERENT kid, or the item is clearly district-wide/generic. An existing label with no evidence against it should be left alone.

Write each finding's "message" for a busy, non-technical parent (the founder) - plain English, no engineer jargon (no "orphan rows", "null", "render", "DOM"). Say what a reader would notice, e.g. "Mia's items all mention Johnson Elementary, but they're labelled with her middle-school brother."

The item inventory's title alone does not always identify a unique row - a recurring activity (piano, soccer, a weekly club) can legitimately appear twice under different dates, e.g. once today and once weeks out under "coming up", possibly with different (or no) kid attribution each time. ALWAYS also cite that exact item's date/deadline exactly as shown in the inventory ("date:" or "deadline:") in the "date" field, so your finding can be matched back to the SPECIFIC row you mean, not a same-titled one elsewhere in the digest.

Return ONLY JSON, no prose:
{"findings": [{"message": "one plain sentence",
               "action": "hide|reattribute|flag_only",
               "to": "Family, empty string, or a specific kid's name (evidence required); only meaningful for reattribute",
               "evidence": "for a specific-kid reattribute ONLY: the exact words from the item or its source that identify the kid (e.g. the school name); omit otherwise",
               "kind": "event|action",
               "title": "the item's title exactly as it appears in the item inventory",
               "date": "that exact item's date/deadline exactly as shown in the inventory, to disambiguate from a same-titled item elsewhere",
               "kid": "the kid label currently on the item, if any"}]}
If the digest looks right for this family's first impression, return {"findings": []}."""

# The founder's budget for this review ("you'll have hours ... it should be
# as smart as you are"): a richer prompt (item inventory with sources) and
# room to reason, NOT the nightly review's 1024 cap. Raised 4096 -> 8192
# 2026-08-17: prod logs showed daily "could not parse" failures with the
# JSON cut off mid-array (Expecting ',' delimiter at char 5-10k) — a busy
# family's numbered inventory plus per-finding evidence overflows 4096 and
# a truncated reply is an unread verdict. The stop_reason check below makes
# any remaining overflow loud instead of a silent zero-findings pass.
FIRST_DIGEST_MAX_TOKENS = 8192

_FD_BASE_ACTIONS = ("flag_only", "hide", "reattribute")
_FD_LOOK_AND_FIX_ACTIONS = ("hold",)
_FD_ALLOWED_ACTIONS = _FD_BASE_ACTIONS  # OFF default; tests/docs read this
_FD_ALLOWED_REATTRIBUTE_TO = ("Family", "")

# Appended only when AI_REVIEW_REPLACES_HOLD is on, so OFF stays
# byte-identical. Founder 2026-08-16: look AND fix — hide a numbered
# line. Hold ONLY for a serious problem that hide cannot fix; nobody
# is sitting there to release a parked email.
_LOOK_AND_FIX_ADDENDUM = """

LOOK AND FIX. Change the email. Do not just write a note.
Each inventory line has a number like #7. To take a row out, set action "hide" and "line": 7. That is how you remove a duplicate newsletter or a paragraph that is not a real task. Hidden rows are recoverable, never deleted.
- newsletter prose (guidance, not something to do or attend) → hide that line
- a sports physical, attendance policy, permission slip, measles/exposure alert, or a form from a school on file is a real to-do even if it arrived in a weekly update — do not hide it. Duplicate copies: hide extras, keep one
- the same real-world item twice → hide the extra line (cite its #). Never hide every copy of the same real event — leave one.
The opening is not a row. If it says relax / quiet / enjoy the downtime over money due today, do NOT hold. Code will take that sentence out and send.
action "hold": ONLY for a serious problem you cannot fix by hiding a line — something that would be wrong to send even after hides (the briefing is for the wrong family). Nobody is waiting to release a parked email. A hold just waits and sends the same letter.
The JSON "action" field may be: hide|reattribute|hold|flag_only
For hide, always include "line": the inventory number.
"""


def _look_and_fix_enabled():
    """Same flag as the park-skip: look-and-fix is what makes the skip
    honest. Lazy-import so this module does not load digest_safety_gate
    at import time (the gate calls review_first_digest)."""
    try:
        from digest_safety_gate import ai_review_replaces_hold_enabled
        return ai_review_replaces_hold_enabled()
    except Exception:
        import os
        v = (os.environ.get('AI_REVIEW_REPLACES_HOLD') or '').strip().lower()
        return v in ('1', 'true', 'yes', 'on')


def _fd_allowed_actions():
    if _look_and_fix_enabled():
        return _FD_BASE_ACTIONS + _FD_LOOK_AND_FIX_ACTIONS
    return _FD_BASE_ACTIONS


def _kid_profile_lines(children):
    """children rows -> plain-text profile block for the first-digest prompt.
    Defensive: rows are dicts of varying vintage (camp/grade/class_identifier
    are later migrations, so .get everywhere). Never raises."""
    lines = []
    for c in (children or []):
        try:
            name = (c.get("name") or "").strip()
            if not name:
                continue
            bits = []
            for label, key in (("school", "school"), ("camp", "camp"),
                               ("grade", "grade"),
                               ("class", "class_identifier")):
                v = c.get(key)
                v = str(v).strip() if v is not None else ""
                if v:
                    bits.append(f"{label}: {v}")
            # ACTIVITIES (2026-08-05 bench finding): without this, the
            # reviewer has no way to recognize an item as genuinely a kid's
            # own — it saw Harrison's real Tennis class with no name/school
            # in the item text and proposed demoting it to Family, purely
            # because the text was silent. A registered activity is real
            # evidence the CURRENT label may already be right.
            acts = c.get("activities")
            if isinstance(acts, str):
                try:
                    import json as _json
                    acts = _json.loads(acts)
                except Exception:
                    acts = [acts] if acts.strip() else []
            acts = [str(a).strip() for a in (acts or []) if str(a or "").strip()]
            if acts:
                bits.append(f"activities: {', '.join(acts)}")
            lines.append(f"- {name}" + (f" ({'; '.join(bits)})" if bits
                                        else " (nothing else on file)"))
        except Exception:
            continue
    return "\n".join(lines) if lines else "(no kid profiles on file)"


def _item_source_lines(parsed_data, number_lines=False):
    """One line per digest item: kind, title, current kid label, date, and
    the SOURCE (sender + subject) it was extracted from — so the reviewer
    reasons from provenance (a district eblast vs the kid's own teacher),
    not just the rendered words. Titles here are what the applier matches
    verdicts back against. When number_lines is True (look-and-fix), each
    line is prefixed #N and the item is stamped `_fd_line=N` so hide can
    point at one twin. Defensive throughout; never raises."""
    lines = []
    pd = parsed_data or {}
    n = [0]

    def _line(kind, title, it, date_key):
        src = (it.get("source_sender") or "?")
        subj = (it.get("source_subject") or it.get("source_subject_full")
                or "?")
        # coming_up rows come straight from db.get_week_ahead_events() and
        # carry the date as 'start_time', not 'date' (dn-redteam, 2026-08-05
        # — confirmed against digest_sender.py's own `it.get('date') or
        # it.get('start_time')` fallback, used everywhere this same row
        # shape is rendered). Without this fallback the model's inventory
        # showed "date: ?" for every coming_up item, so its own
        # disambiguation instruction had nothing real to cite.
        date_val = it.get(date_key) or it.get("start_time") or "?"
        prefix = "- "
        if number_lines:
            n[0] += 1
            try:
                it["_fd_line"] = n[0]
            except Exception:
                pass
            prefix = f"#{n[0]} "
        return (f'{prefix}{kind} "{title}" | kid label: {it.get("child") or "(none)"}'
                f' | date: {date_val}'
                f' | from: {src} | subject: {subj}')

    try:
        for key in ("events", "coming_up"):
            for it in (pd.get(key) or []):
                if not isinstance(it, dict):
                    continue
                title = (it.get("title") or "").strip()
                if title:
                    lines.append(_line("EVENT", title, it, "date"))
        for it in (pd.get("action_items") or []):
            if not isinstance(it, dict):
                continue
            task = (it.get("task") or "").strip()
            if task:
                lines.append(_line("ACTION", task, it, "deadline"))
        for it in (pd.get("items_to_bring") or []):
            if not isinstance(it, dict):
                continue
            txt = (it.get("item") or "").strip()
            if txt:
                lines.append(_line("ACTION", txt, it, "date_needed"))
    except Exception:
        pass
    return "\n".join(lines) if lines else "(no item inventory available)"


def review_first_digest(client, digest_text, children, parsed_data=None,
                        user="", model=REVIEW_MODEL, today=None):
    """Review a brand-new customer's FIRST digest before it sends.
    Returns (findings, verdicts, usage) — findings and verdicts are
    index-aligned (verdicts[i] is the proposed disposition for findings[i]).

    findings: list[Finding], GATE-READY: layer='pre_send',
    severity='major' (always — clamped so an AI opinion can never hard-hold
    beyond what majors already do), check_id='first_digest_ai_review'.
    verdicts: list[dict] {'message','action','to','evidence','kind',
    'title','date','kid','line'} — action in ('flag_only','hide',
    'reattribute') plus 'hold' when AI_REVIEW_REPLACES_HOLD is on.
    'date' disambiguates a same-titled item elsewhere in the digest (a
    recurring activity legitimately appearing twice under different
    dates) — see digest_safety_gate._fd_find_item, which fails safe (no
    match at all) rather than guessing between two real rows when title
    alone is ambiguous and date/kid can't narrow it further. The
    NEVER-GUESS enforcement here: a reattribute to a specific kid WITHOUT a
    cited evidence string is downgraded to 'Family' at parse time (the
    model still concluded the current label is wrong; Family is the safe
    landing). A specific-kid proposal WITH evidence is carried through —
    digest_safety_gate._fd_verify_kid_evidence verifies it mechanically
    before it can be applied, and downgrades to Family on any failure.
    usage:    {'input_tokens': int, 'output_tokens': int}.

    ONE model call, no in-line retries (the gate builds the client with
    max_retries=0). FAILS OPEN: any error (network, timeout, bad JSON)
    returns ([], [], zero usage) — the review must never block or break a
    customer's first digest.
    """
    zero = {"input_tokens": 0, "output_tokens": 0}
    anchor = _date_anchor_prefix(today)
    try:
        look = _look_and_fix_enabled()
        kid_block = _kid_profile_lines(children)
        item_block = _item_source_lines(parsed_data, number_lines=look)
        rubric = FIRST_DIGEST_RUBRIC
        if look:
            rubric = FIRST_DIGEST_RUBRIC + _LOOK_AND_FIX_ADDENDUM
        create_kwargs = {
            "model": model,
            "max_tokens": FIRST_DIGEST_MAX_TOKENS,
            "messages": [{
                "role": "user",
                "content": (f"{anchor}{rubric}"
                            f"\n\n--- KIDS ON FILE ---\n{kid_block}"
                            f"\n\n--- ITEM INVENTORY (with sources) ---\n{item_block}"
                            f"\n\n--- DIGEST (rendered text) ---\n{digest_text}"),
            }],
        }
        # Measurement-style call: pinned for reproducible findings, same
        # rule as the nightly review. Opus-class models reject the kwarg.
        if _model_accepts_temperature(model):
            create_kwargs["temperature"] = REVIEW_TEMPERATURE
        resp = _create_dropping_rejected_temperature(client, create_kwargs)
    except Exception as e:
        print(f"[first-digest-review] call failed open for {user or '?'}: {e}")
        # BROWNOUT MARKER (2026-08-14 spend-cap incident): callers must be
        # able to tell "review ran clean, 0 findings" from "review COULD NOT
        # RUN" — during the outage this fail-open was counted as PASS and
        # embarrassing first digests shipped. Both call sites
        # (digest_safety_gate.check_first_digest_ai_review and
        # run_first_digest_review_with_autofix) read usage with .get(), so
        # the extra key is safe; record_claude_call is skipped anyway on
        # zero tokens.
        zero["call_failed"] = True
        return [], [], zero

    usage = {
        "input_tokens": int(getattr(getattr(resp, "usage", None), "input_tokens", 0) or 0),
        "output_tokens": int(getattr(getattr(resp, "usage", None), "output_tokens", 0) or 0),
    }

    # TRUNCATION = UNREADABLE (2026-08-17). A reply cut off at max_tokens is
    # JSON sliced mid-array: usually it fails the parse below, but a cut that
    # happens to land after a complete finding parses CLEAN with the tail
    # findings silently gone — a verdict we only partially read, counted as
    # the whole. stop_reason is checked FIRST so both shapes are one loud
    # path. Same parse_failed marker; callers already treat it as
    # "not reviewed" and (brownout-style) apply the deterministic floor.
    if getattr(resp, "stop_reason", None) == "max_tokens":
        print(f"[first-digest-review] reply truncated at max_tokens "
              f"({FIRST_DIGEST_MAX_TOKENS}) for {user or '?'} — treating as "
              "unreadable")
        usage["parse_failed"] = True
        return [], [], usage

    try:
        text = llm_client.response_text(resp)
        data = _extract_json(text)
    except Exception as e:
        print(f"[first-digest-review] could not parse for {user or '?'}: {e}")
        # PARSE-FAILURE MARKER (2026-08-16, AI_REVIEW_REPLACES_HOLD): the
        # model DID look at the digest but we could not read its verdict —
        # callers that treat "reviewed" as permission to skip the manual-
        # review park must not count this as a completed review. Same
        # brownout lesson as call_failed: an unreadable reply is not a
        # clean pass. Both call sites read usage with .get(), so the extra
        # key is safe everywhere else.
        usage["parse_failed"] = True
        return [], [], usage
    # WRONG-SHAPE = UNREADABLE (Claude review of PR 39, blocker): valid
    # JSON that is not {"findings": [...]} used to fall through as ZERO
    # findings — harmless while the manual park still protected the
    # customer, but a send authorization under AI_REVIEW_REPLACES_HOLD.
    # The killer class: the model returns a bare LIST containing a real
    # wrong-kid finding; the old `isinstance(data, dict) else []` arm
    # discarded the finding and read as "ran clean". A reply whose shape
    # we did not expect is a verdict we did not read.
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        print(f"[first-digest-review] unexpected reply shape for "
              f"{user or '?'}: {type(data).__name__} — treating as unreadable")
        usage["parse_failed"] = True
        return [], [], usage
    raw = data.get("findings", [])

    findings, verdicts = [], []
    for item in raw:
        if not isinstance(item, dict):
            continue
        msg = (item.get("message") or "").strip()
        if not msg:
            continue
        action = (item.get("action") or "flag_only").strip().lower()
        if action not in _fd_allowed_actions():
            action = "flag_only"
        to = (item.get("to") or "").strip()
        evidence = (item.get("evidence") or "").strip()
        kind = (item.get("kind") or "").strip().lower()
        if kind not in ("event", "action"):
            kind = ""
        # NEVER-GUESS ENFORCEMENT, first mechanical layer (founder, hard
        # rule as revised): a specific-kid reattribution is allowed ONLY
        # with a cited evidence string. Without one it is downgraded to
        # 'Family' right here — the model still concluded the current label
        # is wrong, and Family is the safe landing. WITH evidence it is
        # carried through for _fd_verify_kid_evidence to verify against the
        # item text and the roster before it can be applied.
        if (action == "reattribute" and to not in _FD_ALLOWED_REATTRIBUTE_TO
                and not evidence):
            print(f"[first-digest-review] never-guess: specific-kid "
                  f"reattribution ({to!r}) with NO cited evidence "
                  f"downgraded to Family for {user or '?'}")
            to = "Family"
        if action != "reattribute":
            to, evidence = "", ""
        bucket, _issue = classify_finding(msg)
        findings.append(Finding(
            check_id="first_digest_ai_review",
            layer="pre_send",
            # Clamped by construction: whatever severity the model volunteers
            # (the rubric doesn't even ask for one), these map to the gate's
            # existing MAJOR tier — hold under strict mode, send+alert
            # otherwise — and NEVER 'catastrophic'.
            severity="major",
            message=msg,
            user=user,
            bucket=bucket,
            can_pre_send=True,
        ))
        line = None
        raw_line = item.get("line")
        if raw_line is not None and raw_line != "":
            try:
                line = int(raw_line)
            except (TypeError, ValueError):
                line = None
        verdicts.append({
            "message": msg, "action": action, "to": to,
            "evidence": evidence, "kind": kind,
            "title": (item.get("title") or "").strip(),
            # date DISAMBIGUATES a same-titled item elsewhere in the digest
            # (dn-redteam, 2026-08-05) — see _fd_find_item's ambiguity-fails
            # design in digest_safety_gate.py. Best-effort; absence just
            # means the applier can't narrow beyond title/kid.
            "date": (item.get("date") or "").strip(),
            "kid": (item.get("kid") or "").strip(),
            "line": line,
        })
    return findings, verdicts, usage


def _extract_json(text):
    """Pull the JSON object out of a model reply, tolerating ```json fences
    and leading/trailing prose. Raises on no parseable object."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```$", "", t).strip()
    try:
        return json.loads(t)
    except Exception:
        # Last resort: grab the outermost {...}.
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if not m:
            raise
        return json.loads(m.group(0))


def _date_anchor_prefix(today):
    """Render the today-anchor preamble from an ISO date string (or a
    date/datetime). Returns '' when no usable date is given, so the prompt is
    byte-identical to before for callers that pass nothing. Never raises."""
    if not today:
        return ""
    try:
        from datetime import datetime, date as _date
        if isinstance(today, str):
            dt = datetime.strptime(today[:10], "%Y-%m-%d")
        elif isinstance(today, datetime):
            dt = today
        elif isinstance(today, _date):
            dt = datetime(today.year, today.month, today.day)
        else:
            return ""
        return _DATE_ANCHOR.format(
            weekday=dt.strftime("%A"), date=dt.strftime("%Y-%m-%d"))
    except Exception:
        return ""


def review_digest(client, digest_text, user="", model=REVIEW_MODEL, today=None):
    """Review one digest with the model. Returns (findings, usage).

    findings: list[Finding] (layer='review', each tagged known/novel).
    usage:    {'input_tokens': int, 'output_tokens': int}.

    ``today`` (ISO 'YYYY-MM-DD' or a date/datetime) anchors the reviewer's
    temporal judgments. When omitted the prompt is unchanged (the model has no
    date anchor — the pre-2026-07-08 behavior).

    FAILS OPEN: on any error (network, timeout, bad JSON) returns ([], zero
    usage). The review must never be able to break or block a send.
    """
    zero = {"input_tokens": 0, "output_tokens": 0}
    anchor = _date_anchor_prefix(today)
    try:
        create_kwargs = {
            "model": model,
            "max_tokens": 1024,
            "messages": [{
                "role": "user",
                "content": f"{anchor}{RUBRIC}\n\n--- DIGEST (rendered text) ---\n{digest_text}",
            }],
        }
        # Measurement call: pinned for reproducible findings (see
        # REVIEW_TEMPERATURE). Opus-class models reject the kwarg — omit it.
        if _model_accepts_temperature(model):
            create_kwargs["temperature"] = REVIEW_TEMPERATURE
        resp = _create_dropping_rejected_temperature(client, create_kwargs)
    except Exception as e:
        print(f"[spotcheck] review call failed for {user or '?'}: {e}")
        return [], zero

    usage = {
        "input_tokens": int(getattr(getattr(resp, "usage", None), "input_tokens", 0) or 0),
        "output_tokens": int(getattr(getattr(resp, "usage", None), "output_tokens", 0) or 0),
    }

    try:
        text = llm_client.response_text(resp)
        data = _extract_json(text)
        raw = data.get("findings", []) if isinstance(data, dict) else []
    except Exception as e:
        print(f"[spotcheck] could not parse review for {user or '?'}: {e}")
        return [], usage

    findings = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        msg = (item.get("message") or "").strip()
        if not msg:
            continue
        sev = (item.get("severity") or "").strip().lower()
        if sev not in _VALID_SEVERITY:
            sev = "medium"
        bucket, _issue = classify_finding(msg)
        findings.append(Finding(
            check_id="ai_review",
            layer="review",
            severity=sev,
            message=msg,
            user=user,
            bucket=bucket,
            can_pre_send=False,
        ))
    return findings, usage
