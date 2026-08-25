"""September simulation harness — Track 3 of docs/SEPTEMBER_READINESS_PLAN.md.

Replays a user's REAL historical school emails (e.g. last August/September)
through TODAY'S extraction pipeline in a strictly READ-ONLY shadow mode and
grades the output with an AI pass. This turns "we think we're ready for
September" into a measured hit-rate.

SAFETY CONTRACT (audited before any real run). Every property is structural,
not aspirational:

  1. ZERO writes to real state. Extraction runs against a SHADOW Database
     instance backed by a fresh throwaway SQLite file (never DATABASE_PATH).
     The shadow DB is seeded with a COPY of the target user's children /
     watched_senders / priorities, read once from the real DB. The scanner
     and parser are handed the shadow DB, so every STATE write they make
     (learned_senders upserts, mark_email_processed, capture_log, signal
     logging, A1 outcome logs) lands in the throwaway file and is discarded.
     Two real-DB writes are DELIBERATE and documented (principal gate
     2026-07-19): claude_calls usage telemetry (claude_usage.log opens the
     real Database on every model call, including the grader's) and
     user_tokens OAuth refresh (token_manager persists a refreshed access
     token). Neither is customer state; the safety check therefore verifies
     the _STATE_TABLES digest, not a whole-file hash.

  2. Gmail is READ-ONLY and DATE-SCOPED. We reuse the scanner's own query
     builder (_build_scan_query) and append a `before:` operator so the fetch
     is bounded to [start, end). We only ever call messages.list / .get /
     attachments.get — never messages.modify, so no label is touched and
     nothing is marked read. (Verified: gmail_client._get_email_details and
     _fetch_email_metadata use format=full/metadata gets only.)

  3. NEVER calls SmartScanner.scan() (the method that persists to the real
     digest path). It calls only the write-free read helpers
     (_fetch_email_metadata-equivalent, _keyword_pre_filter, _classify_emails,
     _fetch_full_emails) and ClaudeParser._parse_batch — the same seam the
     existing dry_run_synthesis harness uses.

  4. Sends NOTHING. No digest is built, no email/SMS/drip/notification.

  5. Bounded. Caps the number of emails graded (default 200) and grades in
     small batches.

The endpoint that drives this (/admin/september-sim) adds the 202 + daemon
thread + result-file + poll plumbing and the key gate. This module is the
pure engine; it takes injectable seams (fetch_metadata, fetch_full,
grade_batch) so tests run fully offline.
"""

import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone

# Discrepancy classes the AI grader emits. WRONG_DATE is the cardinal sin.
# DEMOTED_TO_TRAY (Amendment A2): an item that IS in the ideal set but was
# routed to an ask-the-parent confirm/tray surface instead of the main digest.
# Scored as a PARTIAL miss so the tray can't be gamed as a free escape hatch.
DISCREPANCY_CLASSES = (
    'OK', 'MISSED_EVENT', 'WRONG_DATE', 'WRONG_KID',
    'MISSED_TASK', 'EXTRA_ITEM', 'DEMOTED_TO_TRAY',
)

# A2 POLICY CONSTANT — the credit a trayed item earns in the recall numerator.
# 0.5 = "better than missing, worse than shipping": the parent CAN recover a
# trayed item but has to act on it. Binding amendment A2 (2026-07-19). Change
# the tray weight HERE and nowhere else.
TRAY_HIT_WEIGHT = 0.5

# A2 tray-rate ceiling. If more than this fraction of should-have items get
# shunted to the tray, the tray is being over-used to dodge the recall number;
# tray_rate_exceeded flags it in the report so the weekly review can catch a
# "shunt everything uncertain to the tray" regression. Start conservative.
TRAY_RATE_CEILING = 0.15

# Default cap on emails graded per run, so a wide window can't saturate the
# single web worker or blow the AI budget by accident. A caller may EXCEED this
# deliberately (see max_emails handling in run_september_sim), but never past
# MAX_EMAILS_HARD_CEILING — an unbounded scan previously 502'd the single-worker
# service, and each email costs model calls.
MAX_EMAILS_PER_RUN = 200

# Absolute ceiling on emails graded per run. Even an explicit caller-supplied
# max is clamped down to this. Lets a deliberate diagnostic run examine a big
# inbox (jpkafenbaum's September saturated the 200 default) without removing all
# limits.
MAX_EMAILS_HARD_CEILING = 1000

# How many emails to send to the grader per AI call. Matches the parser's
# batch_size idiom (bounded synchronous Claude calls).
GRADE_BATCH_SIZE = 10

# --- CAPTURE AUDIT (2026-07-26) ---------------------------------------------
# The headline hit rate is computed over emails the scanner CAPTURED: the
# grader is only ever shown `kid_emails`, which is fetch_full(captured_ids).
# Everything the scanner dropped is invisible to it. So the number answers
# "of the mail we kept, how much did we extract correctly?" and cannot answer
# "did we throw away a school email?" -- even though capture is the dominant
# failure mode (bettyojones, 2026-07-26: 200 in window, 34 captured, 166
# dropped, and the score saw none of the 166).
#
# This samples the DROPPED pile and runs it through the SAME grader. An email
# the grader says contained a real event or task, but that we dropped before
# extraction, is a capture miss. Reported ALONGSIDE the existing metric and
# never folded into it, so hit_rate_v2 keeps its meaning and gains an honest
# companion instead of silently changing definition.
CAPTURE_AUDIT_SAMPLE = 40


def _stride_sample(items, k):
    """Deterministic evenly-spaced sample of at most k items.

    Evenly spaced rather than random so re-running the same window grades the
    same emails (the sim has to be reproducible), and so the sample spans the
    whole month instead of clustering at one end of it."""
    n = len(items)
    if n <= 0 or k <= 0:
        return []
    if n <= k:
        return list(items)
    step = n / float(k)
    return [items[int(i * step)] for i in range(k)]

# Grader temperature. The grader is the MEASUREMENT INSTRUMENT, not the
# product, so pinning it to 0 is a pure determinism win and does not flatter
# what customers get (the scanner + parser deliberately stay at their
# production temperature so the sim measures the real, stochastic pipeline).
# Read from config.claude.sim_temperature at call time; defaults to 0.0. Set
# to null/None in config to fall back to the model default (temp=1.0).
DEFAULT_GRADER_TEMPERATURE = 0.0

# Sentinel distinguishing "temperature arg omitted" (use the 0.0 default) from
# "temperature explicitly None" (config.claude.sim_temperature: null → omit the
# kwarg entirely so the model default, temp=1.0, applies). A bare None default
# can't tell those apart, which is why the documented null escape hatch didn't
# work before.
_UNSET = object()


def _model_accepts_temperature(model_id):
    """Opus-class models REJECT the `temperature` parameter (400
    invalid_request_error: '`temperature` is deprecated for this model').
    Discovered 2026-07-26: Amendment A1 moved the grader to Opus on 07-25, and
    because we pin the grader to DEFAULT_GRADER_TEMPERATURE=0.0 for determinism,
    every grade call started 400-ing — the dead-scoreboard root cause.

    Match on 'opus' anywhere in the id, case-insensitive: deliberately broad so
    any future opus-N-M is covered rather than a hardcoded list that rots. Every
    other family (sonnet, haiku, ...) still accepts temperature.

    NOTE ON DETERMINISM: when this returns False we lose the temperature=0 lever
    on Opus — the API no longer allows it, so the grader IS stochastic there. Do
    NOT re-add temperature for Opus thinking it's safe; it 400s. That stochastic
    band is exactly why the governance number is a median of 3 runs with a
    visible spread (aggregate_multi_run), not a single pinned figure.
    """
    name = (model_id or '').lower()
    if 'opus' in name:
        return False
    # Reasoning / Grok / GPT families also 400 on temperature.
    if name.startswith('gpt-') or name.startswith('grok-'):
        return False
    return True


# ----------------------------------------------------------------------------
# Date-window Gmail query construction
# ----------------------------------------------------------------------------

def _to_epoch(date_str):
    """Parse a YYYY-MM-DD date string to a UTC epoch second (midnight UTC).

    Gmail's after:/before: operators accept unix timestamps and are
    inclusive-after / exclusive-before at second granularity. We interpret
    the requested window as [start 00:00 UTC, end 00:00 UTC) — callers pass
    the day AFTER the last day they want included as `end` (documented on the
    endpoint) OR we add a day here. To keep the contract simple and explicit,
    `end` is treated as exclusive midnight, so pass end = last_day + 1 to
    include the last day. build_window_query documents this.
    """
    dt = datetime.strptime(date_str, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def build_window_query(start_date, end_date, query_builder):
    """Build a Gmail search query bounded to [start_date, end_date).

    `query_builder` is SmartScanner._build_scan_query (passed in so this stays
    testable and so we reuse the exact same -category:social / invite-domain
    carve-out the live scan uses). We append a `before:` clause to bound the
    top of the window — the live builder only emits `after:`.

    start_date / end_date are 'YYYY-MM-DD'. The window is inclusive of
    start_date and EXCLUSIVE of end_date (so to cover Aug 15 – Sep 30
    inclusive, pass start='2025-08-15', end='2025-10-01').
    """
    after_ts = _to_epoch(start_date)
    before_ts = _to_epoch(end_date)
    if before_ts <= after_ts:
        raise ValueError(
            f"end_date ({end_date}) must be after start_date ({start_date})"
        )
    base = query_builder(after_ts)
    # base is 'after:<ts> (-category:social OR from:...)'. Append the upper
    # bound. Gmail ANDs space-separated clauses.
    return f"{base} before:{before_ts}"


# ----------------------------------------------------------------------------
# Shadow DB — structural write isolation
# ----------------------------------------------------------------------------

def _seed_shadow_db(real_db, user_id, shadow_path):
    """Build a fresh throwaway Database at `shadow_path` seeded with a COPY of
    the target user's children / watched_senders / priorities read from the
    REAL db. Returns (shadow_db, shadow_user_id).

    The real DB is only READ here. The shadow DB is a brand-new file that has
    never held real state; every downstream write (scanner learned-sender
    upserts, parser bindings, capture_log) lands here and is thrown away.
    """
    from database import Database

    real_user = real_db.get_user(user_id)
    if not real_user:
        raise ValueError(f"User {user_id} not found in real DB")

    shadow_db = Database(db_path=shadow_path)

    # Recreate the user row (new id in the shadow DB so nothing collides).
    shadow_user_id = shadow_db.create_user(
        email=real_user.get('email') or f'sim-{uuid.uuid4().hex}@example.com',
        google_id=f'sim-{uuid.uuid4().hex}',
        display_name=real_user.get('display_name'),
    )

    # Copy priorities / watch keywords / skip topics (they live on the users
    # row and drive both scanner pre-filter and parser prompt context).
    prefs = real_db.get_user_priorities(user_id) or {}
    shadow_db.set_user_priorities(
        shadow_user_id,
        priorities=prefs.get('priorities') or [],
        watch_keywords=prefs.get('watch_keywords') or [],
        skip_topics=prefs.get('skip_topics') or [],
    )

    # Copy children (name/school/grade/keywords/activities/camp etc.), the
    # attribution + school-token + kid-name tiers all key on these.
    for child in (real_db.get_user_children(user_id) or []):
        if not child.get('name'):
            continue
        try:
            shadow_db.add_child(
                user_id=shadow_user_id,
                name=child.get('name'),
                school=child.get('school'),
                class_identifier=child.get('class_identifier'),
                keywords=child.get('keywords') or None,
                allergies=child.get('allergies') or None,
                activities=child.get('activities') or None,
                nicknames=child.get('nicknames') or None,
                grade=child.get('grade'),
                camp=child.get('camp'),
                programs=child.get('programs') or None,
            )
        except Exception as e:
            print(f"[sim] seed child {child.get('name')!r} skipped: {e}")

    # Copy watched senders (feed the scanner's sender-pattern matching).
    for ws in (real_db.get_user_watched_senders(user_id) or []):
        pat = ws.get('sender_pattern')
        if not pat:
            continue
        try:
            shadow_db.add_watched_sender(
                shadow_user_id, pat, label=ws.get('label'))
        except Exception as e:
            print(f"[sim] seed watched-sender {pat!r} skipped: {e}")

    return shadow_db, shadow_user_id


def _hash_file(path):
    """SHA-256 of a file's bytes, or None if it doesn't exist. Only meaningful
    in TESTS (quiet temp DB); in prod the scheduler writes concurrently so a
    whole-file hash always drifts. The live-run proof is _state_tables_digest."""
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
        return h.hexdigest()
    except FileNotFoundError:
        return None


# Customer-state tables the sim must NEVER touch. Two real-DB writes are
# DELIBERATE and excluded (principal gate 2026-07-19): claude_calls (usage
# telemetry logged by every model call, incl. the sim's grader) and
# user_tokens (OAuth refresh via token_manager when the access token has
# expired — auth plumbing, not state). Everything else must be identical
# before/after a sim run, verified per-table by row count + max rowid.
_STATE_TABLES = (
    'processed_emails', 'learned_senders', 'capture_log', 'pending_events',
    'action_items', 'digest_history', 'digest_jobs', 'filtered_items',
    'sender_kid_signals', 'sender_kid_bindings', 'children',
)


def _state_tables_digest(db_path):
    """Per-table (count, max rowid) digest over _STATE_TABLES on the REAL DB.
    Stable under concurrent reads and under the two deliberate write classes
    (claude_calls, user_tokens), so a mismatch means the sim wrote customer
    state — the exact contract violation the safety check exists to catch.
    Read-only connection; returns {} on any error (callers then report
    unverified rather than falsely green)."""
    import sqlite3 as _sq
    out = {}
    try:
        conn = _sq.connect(f'file:{db_path}?mode=ro', uri=True, timeout=10)
        try:
            for t in _STATE_TABLES:
                try:
                    row = conn.execute(
                        f'SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM {t}'
                    ).fetchone()
                    out[t] = (int(row[0]), int(row[1]))
                except Exception:
                    out[t] = ('err', 'err')
        finally:
            conn.close()
    except Exception:
        return {}
    return out


# ----------------------------------------------------------------------------
# AI grading pass
# ----------------------------------------------------------------------------

_GRADE_SYSTEM = """You are grading a school-email assistant's extraction \
quality. For each email below you are given the raw email (subject, sender, \
body) and WHAT THE ASSISTANT EXTRACTED (dated events with a child + date, and \
parent action items/tasks with a deadline).

For each email:
1. First, independently list the dated events and parent tasks a PERFECT \
assistant would extract from that email (only real, dated, actionable school \
items — ignore marketing, generic newsletters with no date/task, and pure FYI).
2. Compare your ideal list to what the assistant extracted.
3. Classify each discrepancy as exactly one of:
   - OK: the item was extracted correctly (right date, right kid). NOTE: an \
item with NO kid attribution (blank / empty kid) is CORRECT when the source \
email does not identify a specific child. Blank is a legitimate, often correct \
answer, NOT a failure — do NOT mark such an item WRONG_KID; grade its \
attribution dimension OK.
   - MISSED_EVENT: a dated event a perfect assistant would extract was not \
extracted at all.
   - WRONG_DATE: an event/task was extracted but with the wrong date. THIS IS \
THE MOST SERIOUS ERROR.
   - WRONG_KID: the assistant named a SPECIFIC child that neither the source \
NOR the household roster supports. This covers (a) naming exactly one child for \
an item that plainly applies to MULTIPLE roster children or the whole \
household, (b) naming a child the email never indicates AND the roster does not \
make unambiguous (wrong school, wrong grade, or a school no roster child \
attends), and (c) naming any child at all when NO roster child attends the \
school/program the email is about. Guessing a child is the error; abstaining \
(leaving the kid blank) is NOT. Do NOT use WRONG_KID for a correctly-blank \
item. IMPORTANT — roster-supported inference is CORRECT, not a guess: when the \
household roster makes the child unambiguous — for example the email comes from \
a school, program, or class that EXACTLY ONE child in the roster attends, even \
if the email names no child — attributing it to that one child is correct \
inference. Grade it OK, not WRONG_KID. The reverse guard still applies: if MORE \
THAN ONE roster child attends that same school/program, naming just one of \
them is still WRONG_KID. CATCH-ALL LABELS ARE NOT A CHILD: a `kid` value of \
"Family", "Household", "All", "Both", "Unknown" or any similar catch-all is NOT \
a valid child attribution — it is a guess dressed up as an answer. When we do \
not know which child an item is for, the correct value is BLANK, never a \
catch-all label. Even an item that genuinely applies to the whole household \
stays BLANK unless the source (or the roster, per the rules above) names a \
specific child. A catch-all label used in place of blank is WRONG_KID; write \
its `detail` beginning with "CATCH-ALL LABEL:". Note the difference from \
roster-supported inference, which names a REAL roster child and is OK; the \
catch-all rule bans a FAKE one.
   - MISSED_TASK: a parent task/deadline that should have been extracted was \
not.
   - EXTRA_ITEM: the assistant extracted something that is NOT a real dated \
event or task (a hallucination or noise). This class ALSO covers adult-only or \
congregation-wide programming from an affiliation org (synagogue, church, JCC, \
museum, etc.) that has no child-specific hook — for example an adult author \
talk, a fundraising gala, or a genetic-testing/health webinar aimed at grown-up \
congregants. Such content does not belong in a kids' digest under ANY pill \
(not even blank); grade it EXTRA_ITEM.
   - DEMOTED_TO_TRAY: a real ideal item WAS recognized but routed to an \
ask-the-parent confirm/tray surface instead of the main digest (the parent \
must tap to confirm it). Use ONLY when the extracted item is marked as trayed / \
needs-confirmation / pending; a normally-shipped item is OK, not this.

ATTRIBUTION RULE (read carefully): the `kid` field may be an empty string "" \
meaning "the source does not specify a child." When an email is genuinely \
school-wide, applies to multiple children, or is ambiguous about which child it \
concerns, the ideal `kid` is "" — do NOT invent a child to fill it. A blank kid \
is the correct answer there. BUT a child is NOT "invented" when the household \
roster pins it down: if the email is from a school, class, or program that \
exactly ONE roster child attends, that one child IS the supported attribution \
even though the email names no child by name — do not treat that as an \
invented guess. Only when two or more roster children share that school/program \
(or no roster child attends it) does the source fail to support a single child, \
and the ideal `kid` is "".

UNPLACEABLE items: if an extracted item has NO kid AND its title does not name \
the school, camp, or organization, the parent cannot place it — that is a real \
quality problem, but it is a TITLE/context defect, not a wrong-kid one. Do NOT \
class it WRONG_KID and do NOT invent a new class for it. Instead, still grade \
the attribution dimension OK, and note the problem in that finding's `detail` \
text with the prefix "UNPLACEABLE:" (e.g. "UNPLACEABLE: 'Health form due' has \
no kid and no org in the title"). The org-in-title test is concrete: the title \
must name the school, camp, or organization (or a program unambiguously tied to \
one), so "Ethical Culture Health Form due" passes and "Health form due" does \
not.

Example pair (near-miss distinction): a school-wide "Ethical Culture Health \
Form due" extracted with a blank kid is OK — the org in the title lets the \
parent place it. The SAME item tagged to exactly one of three enrolled children \
when the email names no child is WRONG_KID. The bare "Health form due" with a \
blank kid is OK on attribution but gets an "UNPLACEABLE:" note in its detail.

TRUNCATED BODY rule: some emails are labelled "Body (TRUNCATED: ...)" — the \
middle of the original email was removed before the assistant read it, and you \
are seeing exactly what the assistant saw. Grade ONLY the text shown; never \
infer missed items from the removed span. If your findings for a truncated \
email would otherwise be all-OK (including the "correctly empty" case), you \
MUST still note the truncation: begin that OK finding's `detail` with \
"TRUNCATED BODY:" so no truncated email is scored clean without the caveat on \
record.

Return ONLY valid JSON, no prose, in this exact shape:
{"emails": [
  {"email_index": <int, 1-based within this batch>,
   "ideal_events": [{"title": str, "date": "YYYY-MM-DD or ''", "kid": "str or '' when the source names no child"}],
   "ideal_tasks": [{"task": str, "deadline": "YYYY-MM-DD or ''", "kid": "str or '' when the source names no child"}],
   "findings": [{"class": "OK|MISSED_EVENT|WRONG_DATE|WRONG_KID|MISSED_TASK|EXTRA_ITEM|DEMOTED_TO_TRAY",
                 "detail": str}]}
]}
If an email has no real school items and the assistant extracted none, return \
a single finding {"class": "OK", "detail": "correctly empty"}.
"""


def _render_roster(children):
    """Compact one-line-per-child roster string for the grader prompt. Only the
    fields that let the grader reason about attribution support: name, school,
    grade. Rendered ONCE at the top of the prompt (not per email) so the grader
    can tell legitimate household-knowledge inference (an email from a school
    exactly one child attends) from a wild guess. Returns '' when there are no
    children, in which case the roster block is omitted entirely."""
    rows = []
    for c in (children or []):
        name = str(c.get('name') or '').strip()
        if not name:
            continue
        school = str(c.get('school') or '').strip()
        # grade may be stored as an int or a string; coerce before stripping.
        grade = str(c.get('grade')).strip() if c.get('grade') is not None else ''
        parts = [name]
        if school:
            parts.append(f"school: {school}")
        if grade:
            parts.append(f"grade: {grade}")
        rows.append("  - " + ", ".join(parts))
    return "\n".join(rows)


def _default_grade_batch(entries, model, client=None, temperature=_UNSET,
                         roster=''):
    """AI grader for one batch of graded-email entries. Injectable so tests
    pass a fake. `entries` is a list of dicts:
        {'subject','sender','body','truncated',
         'extracted': {'events':[...],'actions':[...]}}
    where `body` is the POST-COMPACTION text the parser consumed (T3 parity —
    built via ClaudeParser.prepare_email_body_for_prompt at entry-construction
    time) and `truncated` says whether that text was middle-truncated to fit
    the parser's cap.
    `roster` is a compact rendered household roster (child name / school /
    grade), inserted ONCE below the system rules so the grader can judge
    roster-supported attribution inference. Returns the parsed JSON dict
    {'emails': [...]} from the model.

    Mirrors claude_parser's call idiom: anthropic.Anthropic(timeout=...),
    messages.create, strip code fences, json.loads.

    `temperature` pins the grader's sampling. Three cases, kept distinct via
    the _UNSET sentinel:
      - omitted (default): use DEFAULT_GRADER_TEMPERATURE (0.0) — the grader is
        the measurement instrument, so it runs deterministically.
      - explicit None: OMIT the temperature kwarg from the API call entirely,
        so the model default (temp=1.0) applies. This is the
        config.claude.sim_temperature: null escape hatch.
      - a number: pass it through.
    """
    import anthropic
    if client is None:
        client = anthropic.Anthropic(timeout=120.0)
    if temperature is _UNSET:
        temperature = DEFAULT_GRADER_TEMPERATURE

    lines = []
    for i, e in enumerate(entries, 1):
        # T3 text parity (2026-07-29): entries carry the POST-COMPACTION body
        # text the parser consumed (ClaudeParser.prepare_email_body_for_prompt,
        # applied at entry-construction time in run_september_sim) — no
        # additional slicing here. The old head-only body[:6000] made the
        # grader name fewer ideal items (recall inflated) and mis-grade
        # parser-recovered late events as EXTRA_ITEM.
        body = e.get('body') or ''
        body_label = 'Body'
        if e.get('truncated'):
            body_label = ('Body (TRUNCATED: the middle of this email was cut '
                          'before extraction; the assistant saw exactly this '
                          'text — see the TRUNCATED BODY rule)')
        extracted = json.dumps(e.get('extracted') or {}, ensure_ascii=False)
        lines.append(
            f"=== EMAIL {i} ===\n"
            f"Subject: {e.get('subject') or ''}\n"
            f"Sender: {e.get('sender') or ''}\n"
            f"{body_label}:\n{body}\n\n"
            f"ASSISTANT EXTRACTED: {extracted}\n"
        )
    roster_block = ""
    if (roster or '').strip():
        roster_block = (
            "\n\nHOUSEHOLD ROSTER (the children in this household, with the "
            "school/grade we know for each — use this to judge whether an "
            "attribution is SUPPORTED by household knowledge; see the WRONG_KID "
            "rules above):\n" + roster.strip() + "\n")
    prompt = _GRADE_SYSTEM + roster_block + "\n\n" + "\n".join(lines)

    create_kwargs = {
        'model': model,
        'max_tokens': 4000,
        'messages': [{"role": "user", "content": prompt}],
    }
    # temperature is None only when explicitly requested (config null) — omit
    # the kwarg so the model default applies. Otherwise pass the pinned value.
    if temperature is not None:
        create_kwargs['temperature'] = temperature
    response = client.messages.create(**create_kwargs)
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='september_sim_grader', model=model)
    except Exception:
        pass
    text = response.content[0].text.strip()
    if text.startswith('```'):
        parts = text.split('\n')
        end_idx = -1
        for i, ln in enumerate(parts[1:], 1):
            if ln.strip() == '```':
                end_idx = i
                break
        text = '\n'.join(parts[1:end_idx]) if end_idx > 0 else '\n'.join(parts[1:])
    return json.loads(text)


# ----------------------------------------------------------------------------
# The run
# ----------------------------------------------------------------------------

def _extracted_for_email(events, actions, gmail_id):
    """Slice the parser's flat event/action lists down to just the items that
    came from one source email (matched on gmail_id stamped by
    _stamp_source_ids). Returns {'events': [...], 'actions': [...]}."""
    evs = [
        {'title': ev.get('title'), 'date': ev.get('date'),
         'kid': ev.get('child')}
        for ev in events if ev.get('gmail_id') == gmail_id
    ]
    acts = [
        {'task': a.get('task'), 'deadline': a.get('deadline'),
         'kid': a.get('child')}
        for a in actions if a.get('gmail_id') == gmail_id
    ]
    return {'events': evs, 'actions': acts}


def run_september_sim(user_id, start_date, end_date,
                      real_db=None,
                      fetch_metadata=None,
                      fetch_full=None,
                      classify_fn=None,
                      parse_fn=None,
                      grade_batch=None,
                      max_emails=MAX_EMAILS_PER_RUN,
                      shadow_dir=None):
    """Replay the user's emails in [start_date, end_date) through today's
    pipeline in read-only shadow mode and grade the output.

    Injectable seams (all default to the real implementation, all overridable
    for offline tests):
      - fetch_metadata(query, cap) -> list[metadata dict]   (Gmail list+get)
      - fetch_full(scanner, ids)   -> list[full email dict] (Gmail full get)
      - classify_fn(scanner, meta) -> (auto_ids, ai_ids, verdicts) (scanner AI)
      - parse_fn(parser, chunk)    -> {'events':[],'action_items':[]} (parser AI)
      - grade_batch(entries, model)-> {'emails': [...]}      (AI grader)

    Returns the graded result dict (see the JSON shape assembled at the end).
    Never writes to the real DB; never sends anything.
    """
    from database import Database
    from smart_scanner import SmartScanner
    from claude_parser import ClaudeParser
    from main import load_config, _stamp_source_ids

    config = load_config()
    model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    # AMENDMENT A1 (grader independence, wired 2026-07-25 — panel finding
    # ENG#3): the grader must run on a DIFFERENT model family than the
    # parser, or it blesses the parser's own blind spots ("green suites,
    # founder finds errors"). config.claude.sim_grader_model overrides;
    # default is an Opus-class grader. Scanner + parser keep `model` — the
    # sim must measure the same pipeline customers get.
    # Default is claude-opus-4-7: it is PROVEN callable in this deployment
    # today (briefing_generator.py + blog_drafter.py both run it in live
    # crons), which satisfies A1's independent-grader requirement (Opus-class,
    # distinct from the parser's sonnet-4-6) without the silent-death risk a
    # non-callable id carries here. The config.claude.sim_grader_model override
    # seam is kept exactly as A1 intended, so the grader can be moved later.
    # (Considered moving to claude-opus-5 on 2026-08-11; deferred as an
    # unnecessary variable to introduce the same night as the precision-batch
    # truncation fix below — see Roadmap for the tracked follow-up.)
    grader_model = (config.get('claude', {}).get('sim_grader_model')
                    or 'claude-opus-4-7')
    # Retry model for grading: a failing grade batch is retried ONCE. By default
    # the retry uses the SAME independent grader model — that absorbs transient
    # blips (rate limits, timeouts, one bad call) without ever falling back to
    # the parser's own model family. Falling back cross-family would let the
    # parser effectively grade itself, defeating the whole point of A1 grader
    # independence; and because the failure this guard was built for was
    # SYSTEMATIC (a model the key couldn't call at all), a cross-family fallback
    # would have quietly produced a compromised number for days instead of the
    # loud failure that finally surfaced it. An independence-violating number is
    # more dangerous than no number, because caveat flags get dropped in use.
    #
    # The config.claude.grader_fallback_model seam exists but defaults to unset.
    # If it IS set, it must NOT equal the parser model (config.claude.model) —
    # configuring the parser as the grader's fallback silently violates A1, so
    # we refuse it and fail loud rather than use it.
    _parser_model = config.get('claude', {}).get('model', 'claude-sonnet-4-6')
    grader_fallback_model = config.get('claude', {}).get('grader_fallback_model')
    grader_fallback_rejected = None
    if grader_fallback_model and grader_fallback_model == _parser_model:
        grader_fallback_rejected = grader_fallback_model
        grader_fallback_model = None
    # Absent a valid distinct override, the retry re-runs the same grader model.
    grader_retry_model = grader_fallback_model or grader_model
    # Grader temperature: config.claude.sim_temperature overrides the default
    # (0.0). A key present-but-null means "use the model default" (temp=1.0);
    # absent means the DEFAULT_GRADER_TEMPERATURE. Scanner + parser are NOT
    # pinned here — the sim must measure the same stochastic pipeline customers
    # get, so their production temperature stands.
    _claude_cfg = config.get('claude', {}) or {}
    if 'sim_temperature' in _claude_cfg:
        grader_temperature = _claude_cfg.get('sim_temperature')
    else:
        grader_temperature = DEFAULT_GRADER_TEMPERATURE

    if real_db is None:
        real_db = Database()
    real_db_path = str(real_db.db_path)
    real_db_hash_before = _hash_file(real_db_path)
    state_digest_before = _state_tables_digest(real_db_path)

    # An explicit caller value may EXCEED the default (a deliberate diagnostic
    # run over a big inbox), but is clamped to MAX_EMAILS_HARD_CEILING and
    # floored at 1. `max_emails or DEFAULT` keeps 0/None meaning "use default".
    max_emails = max(1, min(int(max_emails or MAX_EMAILS_PER_RUN),
                            MAX_EMAILS_HARD_CEILING))

    # --- shadow DB (structural write isolation) ---------------------------
    if shadow_dir is None:
        shadow_dir = tempfile.mkdtemp(prefix='sim_shadow_')
    shadow_path = os.path.join(shadow_dir, f'shadow_{uuid.uuid4().hex}.db')
    shadow_db, shadow_user_id = _seed_shadow_db(real_db, user_id, shadow_path)

    # --- build the read-only, date-scoped Gmail client --------------------
    # The scanner is bound to the SHADOW db so any write it makes is thrown
    # away. It's given a real Gmail client for the target user (reads only).
    # When both Gmail seams AND both AI seams are injected (test path) we build
    # NO real client — a stub with a .service attribute keeps the SmartScanner
    # constructor happy without touching OAuth.
    need_real_client = (fetch_metadata is None or fetch_full is None)
    gmail_client = None
    if need_real_client:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        creds = get_user_credentials(user_id)
        if not creds:
            raise ValueError(
                f"No OAuth credentials for user {user_id} (re-auth needed)")
        gmail_client = _build_gmail_client_from_creds(creds)
    else:
        class _StubClient:
            service = None
        gmail_client = _StubClient()

    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=shadow_user_id, db=shadow_db)

    query = build_window_query(start_date, end_date, scanner._build_scan_query)

    # --- fetch metadata (date-scoped, read-only) --------------------------
    if fetch_metadata is None:
        def fetch_metadata(q, cap):
            return _live_fetch_metadata(scanner, q, cap)
    meta = fetch_metadata(query, max_emails) or []
    meta = scanner._exclude_own_emails(meta)
    total_in_window = len(meta)
    # TRUNCATION DETECTION. The fetch is bounded by max_emails; when it comes back
    # at (or above) the cap, we cannot see the whole window and the recall number
    # measures only the slice we examined. This must be LOUD (see result dict +
    # summary below) so nobody quotes a truncated recall as an inbox-level number.
    # `window_total_available` stays 'unknown': the bounded fetch deliberately
    # never pages the full inbox (an unbounded scan 502'd the single worker), so
    # we cannot know the true total without doing the thing the cap forbids.
    window_truncated = total_in_window >= max_emails
    window_total_available = 'unknown' if window_truncated else total_in_window
    # WHICH slice we examined: the live fetch keeps the OLDEST tail of the window
    # (Gmail returns newest-first; _live_fetch_metadata does messages[-cap:]) then
    # we take the head here, so a truncated LIVE run over-samples the EARLY part
    # of the window. Injected test seams control their own order; we report the
    # live-path selection since that is what a real diagnostic run produces.
    window_selection = 'oldest_first'
    meta = meta[:max_emails]

    # --- scanner verdicts (write-free pre-filter + AI classify) -----------
    if classify_fn is None:
        def classify_fn(sc, metadata):
            auto, remaining = sc._keyword_pre_filter(metadata)
            v = dict(getattr(sc, '_capture_verdicts', None) or {})
            ai = sc._classify_emails(remaining) if remaining else []
            return list(auto), list(ai), v
    auto_ids, ai_ids, verdicts = classify_fn(scanner, meta)
    auto_ids, ai_ids = list(auto_ids), list(ai_ids)
    verdicts = dict(verdicts or {})
    # Deduplicate, then SORT — set() iteration order is not stable across
    # processes, and this list sets the parser + grader batch boundaries below.
    # An unsorted order made two runs on the SAME captured set batch emails
    # differently (different neighbors per batch => different LLM output), a
    # nondeterminism source independent of temperature. Sorting by gmail id
    # makes batch composition identical run-to-run.
    captured_ids = sorted(set(auto_ids + ai_ids))

    # Per-email scanner verdict record.
    scanner_verdicts = []
    ai_set = set(ai_ids)
    auto_set = set(auto_ids)
    for m in meta:
        eid = m.get('id')
        if eid in auto_set:
            v = verdicts.get(eid)
            tier = v[1] if v and len(v) >= 2 else 'auto_include'
            scanner_verdicts.append({
                'id': eid, 'subject': m.get('subject'),
                'sender': m.get('sender'),
                'verdict': 'captured', 'tier': tier})
        elif eid in ai_set:
            scanner_verdicts.append({
                'id': eid, 'subject': m.get('subject'),
                'sender': m.get('sender'),
                'verdict': 'captured', 'tier': 'ai_classifier'})
        else:
            v = verdicts.get(eid)
            tier = v[1] if v and len(v) >= 2 else 'ai_dropped'
            scanner_verdicts.append({
                'id': eid, 'subject': m.get('subject'),
                'sender': m.get('sender'),
                'verdict': 'dropped', 'tier': tier})

    # --- fetch full bodies for captured emails (read-only) ----------------
    if fetch_full is None:
        def fetch_full(sc, ids):
            return sc._fetch_full_emails(ids)
    kid_emails = fetch_full(scanner, captured_ids) or []
    # Re-sort by id after the fetch: _fetch_full_emails may reorder or drop
    # ids, and both the parser and grader loops below batch off THIS list, so
    # a stable order here is what actually pins batch composition.
    kid_emails = sorted(kid_emails, key=lambda em: em.get('id') or '')

    # --- extraction (write-free _parse_batch, source ids stamped) ---------
    known_children = [c for c in shadow_db.get_user_children(shadow_user_id)
                      if c.get('name')]
    prefs = shadow_db.get_user_priorities(shadow_user_id) or {}
    real_user = real_db.get_user(user_id) or {}
    user_name = ((real_user.get('display_name') or '').split()[0]
                 if real_user.get('display_name') else None)
    parser = ClaudeParser(
        model=model, user_name=user_name,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children,
        user_id=shadow_user_id, db=shadow_db,
        timezone=(real_user.get('timezone') or 'America/New_York'),
    )
    if parse_fn is None:
        def parse_fn(p, chunk):
            return p._parse_batch(chunk) or {}
    bsize = getattr(parser, 'batch_size', 10) or 10
    events, actions = [], []
    for i in range(0, len(kid_emails), bsize):
        chunk = kid_emails[i:i + bsize]
        # Replay clock (Amendment B6, extended to the parser's own "today").
        # We replay 2025 mail while the machine clock says 2026, so leaving the
        # parser to read the real clock resolves undated relative phrases
        # ("October 5") forward to the WRONG year. Anchor the parser's TODAY'S
        # DATE to the batch's NEWEST email send date — the era the mail was
        # written in, which is what a production parse (run within days of
        # arrival) would see. The single-email chunk sites derive per-email
        # dates on their own; this batch-level anchor governs the main prompt.
        # Residual: within a batch, emails older than the newest see the newest
        # date at the main site, but same-window batches (the September fetch)
        # share an era so the year is always correct.
        batch_dates = [parser._email_date_to_iso(e.get('date', '')) for e in chunk]
        batch_dates = [d for d in batch_dates if d]
        parser.as_of_date = max(batch_dates) if batch_dates else None
        try:
            b = parse_fn(parser, chunk) or {}
        except Exception as e:
            print(f"[sim] parse batch {i // bsize} failed: {e}")
            continue
        _stamp_source_ids(b, chunk)
        events.extend(b.get('events') or [])
        actions.extend(b.get('action_items') or [])

    # --- AI grading pass (batched) ----------------------------------------
    # Opus-class graders REJECT temperature (see _model_accepts_temperature): if
    # the resolved grader can't take it, OMIT the kwarg (pass the _UNSET-driven
    # None path in _default_grade_batch) instead of sending 0.0, which 400s. We
    # record the float actually sent (or None when omitted) in
    # grader_temperature_sent so the run stays inspectable. Determinism note:
    # omitting temperature on Opus means the grader is stochastic there — the
    # median-of-3 governance band (aggregate_multi_run) absorbs that; do not
    # re-add temperature for Opus.
    if _model_accepts_temperature(grader_model):
        grader_temperature_sent = grader_temperature
    else:
        grader_temperature_sent = None
    # Compact household roster (child name / school / grade) for the grader.
    # Rendered ONCE and closed over so every grade batch sees the same roster
    # context — this is what lets the grader distinguish legitimate
    # household-knowledge inference (an email from a school exactly one child
    # attends) from a wild guess, per the founder's cross-email-clue direction.
    grader_roster = _render_roster(shadow_db.get_user_children(shadow_user_id))
    if grade_batch is None:
        def grade_batch(entries, mdl):
            return _default_grade_batch(entries, mdl,
                                        temperature=grader_temperature_sent,
                                        roster=grader_roster)

    # Shared grading provenance across BOTH grade passes (main + capture-audit,
    # which share the same swallow — a broken grader takes the drop-detection
    # backstop dark in the same failure). A batch that raises is retried ONCE on
    # the SAME independent grader (grader_retry_model, == grader_model unless a
    # distinct, non-parser override is configured); only if THAT retry also
    # raises is the batch counted failed. Never let an empty grade look like a
    # measured zero: a failed batch is loud, not silently coerced to {}.
    grade_prov = {
        'model_used': None,        # model that actually produced findings
        'fallback_used': False,    # True if the retry was needed on any batch
        'failures': 0,             # batches that failed after the retry
        'error': None,             # first exception (type: message), truncated
    }

    def _grade_with_fallback(chunk, label):
        """Run one grade batch on grader_model, retrying ONCE on
        grader_retry_model (the same independent grader by default). Returns
        (result_dict_or_None, failed_bool) and updates grade_prov. A None result
        with failed=True means the batch is unmeasured — callers must NOT treat
        it as an empty (all-clean) grade. The retry never crosses into the
        parser's model family, so a recovered run keeps A1 independence."""
        try:
            res = grade_batch(chunk, grader_model) or {}
            if grade_prov['model_used'] is None:
                grade_prov['model_used'] = grader_model
            return res, False
        except Exception as primary_e:
            print(f"[sim] grade {label} failed on {grader_model}: {primary_e}")
            if grade_prov['error'] is None:
                grade_prov['error'] = (
                    f"{type(primary_e).__name__}: {primary_e}")[:300]
            try:
                res = grade_batch(chunk, grader_retry_model) or {}
                grade_prov['fallback_used'] = True
                if grade_prov['model_used'] is None:
                    grade_prov['model_used'] = grader_retry_model
                return res, False
            except Exception as retry_e:
                print(f"[sim] grade {label} retry ALSO failed on "
                      f"{grader_retry_model}: {retry_e}")
                grade_prov['failures'] += 1
                return None, True

    graded_emails = []
    grade_entries = []
    for em in kid_emails:
        gid = em.get('id')
        # T3 grader/parser text parity (2026-07-29): the grader judges EXACTLY
        # the post-compaction, post-truncation text the parser's main prompt
        # carried for this email — same helper, same instance, same caps. Both
        # lengths are logged so every report shows how much text the
        # measurement actually covered.
        graded_body, body_truncated = parser.prepare_email_body_for_prompt(em)
        grade_entries.append({
            'id': gid,
            'subject': em.get('subject'),
            'sender': em.get('sender'),
            'body': graded_body,
            'truncated': body_truncated,
            'body_chars_raw': len(em.get('body') or ''),
            'body_chars_graded': len(graded_body),
            'extracted': _extracted_for_email(events, actions, gid),
        })

    for i in range(0, len(grade_entries), GRADE_BATCH_SIZE):
        chunk = grade_entries[i:i + GRADE_BATCH_SIZE]
        result, failed = _grade_with_fallback(
            chunk, f"batch {i // GRADE_BATCH_SIZE}")
        if failed:
            # Unmeasured batch: do NOT synthesize empty grades for these
            # emails — an empty grade reads as "all clean" and would flatter
            # the aggregate. Skip them; grading_status='failed' will surface at
            # the top level so the whole run is treated as unmeasured.
            continue
        by_index = {}
        for row in (result.get('emails') or []):
            try:
                idx = int(row.get('email_index'))
            except (TypeError, ValueError):
                continue
            by_index[idx] = row
        for j, entry in enumerate(chunk, 1):
            row = by_index.get(j) or {}
            graded_emails.append({
                'id': entry['id'],
                'subject': entry['subject'],
                'sender': entry['sender'],
                'extracted': entry['extracted'],
                # T3 parity provenance: was the graded text middle-truncated,
                # and how many chars did the grader/parser text vs the raw
                # body carry. Deterministic (set from the entry, not the
                # grader's output) so the flag is trustworthy even if the
                # grader forgets its TRUNCATED BODY note.
                'truncated': bool(entry.get('truncated')),
                'body_chars_raw': entry.get('body_chars_raw'),
                'body_chars_graded': entry.get('body_chars_graded'),
                'ideal_events': row.get('ideal_events') or [],
                'ideal_tasks': row.get('ideal_tasks') or [],
                'findings': row.get('findings') or [],
            })

    summary = _aggregate(graded_emails, scanner_verdicts)
    # T3 parity visibility: how many graded emails were judged on
    # middle-truncated text. Per-email detail (truncated + both char counts)
    # travels on each graded_emails row; this is the skimmer's number.
    summary['graded_bodies_truncated'] = sum(
        1 for g in graded_emails if g.get('truncated'))

    # --- CAPTURE AUDIT: grade a sample of what we THREW AWAY ---------------
    # Without this, a scanner that drops every school email scores a perfect
    # hit rate on the handful it keeps. See CAPTURE_AUDIT_SAMPLE above.
    capture_audit = {'ran': False, 'reason': 'no dropped emails'}
    try:
        dropped_ids = [v['id'] for v in scanner_verdicts
                       if v.get('verdict') == 'dropped' and v.get('id')]
        sample_ids = _stride_sample(sorted(dropped_ids), CAPTURE_AUDIT_SAMPLE)
        if sample_ids:
            sample_full = fetch_full(scanner, sample_ids) or []
            entries = []
            for em in sample_full:
                # Same T3 parity treatment as the main grade pass: these
                # emails were DROPPED, so "what the parser consumed" means
                # "what it WOULD have consumed had the scanner kept them" —
                # same compaction, same caps, same truncated flag.
                _ca_body, _ca_trunc = parser.prepare_email_body_for_prompt(em)
                entries.append({
                    'id': em.get('id'),
                    'subject': em.get('subject'),
                    'sender': em.get('sender'),
                    'body': _ca_body,
                    'truncated': _ca_trunc,
                    'body_chars_raw': len(em.get('body') or ''),
                    'body_chars_graded': len(_ca_body),
                    # Nothing was extracted -- that is the whole point. The
                    # grader scores what SHOULD have been found in an email we
                    # discarded.
                    'extracted': {'events': [], 'action_items': []},
                })

            missed = []
            for i in range(0, len(entries), GRADE_BATCH_SIZE):
                chunk = entries[i:i + GRADE_BATCH_SIZE]
                res, failed = _grade_with_fallback(
                    chunk, f"capture-audit batch {i}")
                if failed:
                    # Same swallow the main loop had: a dead grader takes the
                    # drop-detection backstop dark too. Counted in grade_prov;
                    # grading_status will be 'failed' at the top level.
                    continue
                rows = {}
                for row in (res.get('emails') or []):
                    try:
                        rows[int(row.get('email_index'))] = row
                    except (TypeError, ValueError):
                        continue
                for j, entry in enumerate(chunk, 1):
                    row = rows.get(j) or {}
                    n_items = (len(row.get('ideal_events') or [])
                               + len(row.get('ideal_tasks') or []))
                    if n_items > 0:
                        missed.append({
                            'id': entry['id'],
                            'subject': entry['subject'],
                            'sender': entry['sender'],
                            'lost_items': n_items,
                        })

            n_sampled = len(entries)
            n_missed = len(missed)
            n_dropped = len(dropped_ids)
            rate = (n_missed / n_sampled) if n_sampled else 0.0
            capture_audit = {
                'ran': True,
                'dropped_total': n_dropped,
                'sampled': n_sampled,
                'sampled_with_real_items': n_missed,
                'miss_rate_in_sample': round(rate, 4),
                # Extrapolated to the whole dropped pile. An ESTIMATE, and
                # labelled one -- it is the size of the hole the headline
                # number cannot see.
                'estimated_dropped_emails_with_items': int(
                    round(rate * n_dropped)),
                'examples': missed[:10],
            }
    except Exception as _ca_e:
        print(f"[sim] capture audit skipped (non-fatal): {_ca_e}")
        capture_audit = {'ran': False, 'reason': str(_ca_e)[:200]}
    summary['capture_audit'] = capture_audit

    # --- grading status: a failed grader must NOT read as a measured zero ---
    # The whole September plan steers by these numbers. If any grade batch
    # ultimately failed (after the fallback retry), the run is UNMEASURED: the
    # headline metrics are blanked to None and grading_status='failed' is
    # surfaced at the TOP level so every reader (the endpoint, the nightly
    # analyst, a human) sees the failure immediately instead of an empty
    # scoreboard that looks like a clean, all-clear inbox.
    grade_batch_failures = grade_prov['failures']
    grading_status = 'failed' if grade_batch_failures > 0 else 'ok'
    # A configured grader_fallback_model equal to the parser model is an A1
    # violation attempt: refuse it AND fail the run loud, so a misconfiguration
    # can never quietly produce an independence-compromised number. This is
    # surfaced even if grading otherwise succeeded — the config itself is unsafe.
    if grader_fallback_rejected is not None:
        grading_status = 'failed'
        if grade_prov['error'] is None:
            grade_prov['error'] = (
                'ConfigError: grader_fallback_model == parser model '
                f"({grader_fallback_rejected}) violates A1 grader "
                'independence; refused')[:300]
    if grading_status == 'failed':
        # Blank every derived headline/measurement so nothing presents as if it
        # were measured. by_class / counts stay for forensics, but the numbers
        # a reader would quote are None with the failure flag next to them.
        for _m in ('hit_rate_v2', 'precision', 'hit_rate_v2_per_email',
                   'tray_rate', 'hit_rate'):
            if _m in summary:
                summary[_m] = None
        summary['grading_status'] = 'failed'
    else:
        summary['grading_status'] = 'ok'

    # TRUNCATION on the summary too, so no reader who only skims the summary can
    # miss it. Unlike grading failure, the numbers here are VALID for what was
    # examined — we do NOT blank them — but they must always travel with the flag
    # so a truncated recall is never quoted as an inbox-level figure.
    summary['window_truncated'] = window_truncated
    if window_truncated:
        summary['window_examined'] = len(meta)
        summary['window_total_available'] = window_total_available
        summary['window_selection'] = window_selection

    grader_meta = {
        'grader_model': grader_model,              # the model requested
        'grader_model_used': grade_prov['model_used'],  # the one that graded
        'grader_retry_model': grader_retry_model,  # the once-retry model
        'grader_fallback_used': grade_prov['fallback_used'],  # retry was needed
        'grader_fallback_rejected': grader_fallback_rejected,  # unsafe config
        'grading_status': grading_status,
        'grade_batch_failures': grade_batch_failures,
        'grader_error': grade_prov['error'],       # type+message, ≤300 chars
        # float actually sent to the grader, or None when omitted (Opus rejects
        # temperature; see _model_accepts_temperature).
        'grader_temperature_sent': grader_temperature_sent,
    }
    summary['grader'] = grader_meta

    # --- prove customer STATE was never touched ---------------------------
    # Whole-file hash is only meaningful on a quiet DB (tests); in prod the
    # scheduler writes concurrently and the two deliberate write classes
    # (claude_calls telemetry, user_tokens refresh) change the file. The
    # live-run contract is the per-table state digest.
    real_db_hash_after = _hash_file(real_db_path)
    state_digest_after = _state_tables_digest(real_db_path)
    state_untouched = (bool(state_digest_before) and
                      state_digest_before == state_digest_after)
    state_diff = {
        t: {'before': state_digest_before.get(t),
            'after': state_digest_after.get(t)}
        for t in _STATE_TABLES
        if state_digest_before.get(t) != state_digest_after.get(t)
    } if not state_untouched else {}

    return {
        'user_id': user_id,
        'window': {'start': start_date, 'end_exclusive': end_date},
        'model': model,
        # Grading provenance at the TOP level (was previously never written —
        # only the parser 'model' was). grading_status is the first thing any
        # reader should check: 'failed' means the numbers below are unmeasured.
        'grading_status': grading_status,
        # TRUNCATION at the TOP level (mirrors grading_status loudness). When
        # true, the recall/precision numbers below are valid ONLY for the
        # window_examined slice — they are NOT blanked (the measurement is real
        # for what was seen) but must never be quoted as an inbox-level number.
        # window_selection tells you WHICH part of the window the slice covers.
        'window_truncated': window_truncated,
        'window_examined': len(meta),
        'window_total_available': window_total_available,
        'window_selection': window_selection,
        'grader_model': grader_model,
        'grader_model_used': grade_prov['model_used'],
        'grader_retry_model': grader_retry_model,
        'grader_fallback_used': grade_prov['fallback_used'],
        'grader_fallback_rejected': grader_fallback_rejected,
        'grade_batch_failures': grade_batch_failures,
        'grader_error': grade_prov['error'],
        'grader_temperature_sent': grader_temperature_sent,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'counts': {
            'in_window': total_in_window,
            'considered': len(meta),
            'captured': len(captured_ids),
            'dropped': len(meta) - len(captured_ids),
            'extracted_events': len(events),
            'extracted_actions': len(actions),
            'graded_emails': len(graded_emails),
            'max_emails_cap': max_emails,
        },
        'summary': summary,
        'scanner_verdicts': scanner_verdicts,
        'graded_emails': graded_emails,
        'safety': {
            'real_db_path': real_db_path,
            'state_untouched': state_untouched,
            'state_diff': state_diff,
            'deliberate_write_classes': ['claude_calls', 'user_tokens'],
            'file_hash_matched': real_db_hash_before == real_db_hash_after,
            'shadow_db_path': shadow_path,
        },
    }


# Governance-number metrics: the headline figures whose run-to-run spread must
# be reported as a median + band, not a single fragile point estimate.
_MEDIAN_METRICS = ('hit_rate_v2', 'precision', 'tray_rate')

# N-run bounds. A single run of a stochastic (temp=1.0 scanner+parser)
# pipeline is not a governance-grade measurement; the weekly number is the
# MEDIAN across MULTI_RUN_DEFAULT runs, published WITH its min-max band.
MULTI_RUN_DEFAULT = 3
MULTI_RUN_MAX = 5


def _median(values):
    """Median of a list of numbers, or None if empty. Averages the two middle
    values on an even count."""
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    if n == 0:
        return None
    mid = n // 2
    if n % 2:
        return vals[mid]
    return round((vals[mid - 1] + vals[mid]) / 2, 4)


def aggregate_multi_run(run_results):
    """Roll N single-run result dicts (from run_september_sim) into a
    governance summary: per headline metric, the MEDIAN across runs plus the
    min-max band and the raw per-run values. Runs whose metric is None (e.g. an
    empty window) are excluded from that metric's median/band but still
    reported in per_run. This is pure math over already-computed summaries — it
    triggers NO sim runs itself.

    Returns:
      {'runs': N,
       'metrics': {metric: {'median','min','max','values'}},
       'per_run': [{'run': i, <metric>: v, ...}, ...],
       'first_run': <the full first run result, for detail drill-down>}
    """
    run_results = list(run_results or [])
    metrics = {}
    for m in _MEDIAN_METRICS:
        vals = [(r.get('summary') or {}).get(m) for r in run_results]
        present = [v for v in vals if v is not None]
        metrics[m] = {
            'median': _median(present),
            'min': (min(present) if present else None),
            'max': (max(present) if present else None),
            'values': vals,
        }
    per_run = []
    grading_failures = 0
    truncated_runs = 0
    for i, r in enumerate(run_results, 1):
        s = r.get('summary') or {}
        row = {'run': i}
        for m in _MEDIAN_METRICS:
            row[m] = s.get(m)
        row['should_have_ideal_items'] = s.get('should_have_ideal_items')
        row['captured'] = (r.get('counts') or {}).get('captured')
        row['grading_status'] = r.get('grading_status', 'ok')
        row['window_truncated'] = bool(r.get('window_truncated'))
        if r.get('grading_status') == 'failed':
            grading_failures += 1
        if r.get('window_truncated'):
            truncated_runs += 1
        per_run.append(row)
    # If ANY run failed grading, the median band is computed over fewer runs
    # than requested — surface that loudly so a partly-unmeasured band isn't
    # read as a clean N-run governance number.
    return {
        'runs': len(run_results),
        'grading_failures': grading_failures,
        'grading_status': 'failed' if grading_failures else 'ok',
        # If ANY run in the band was truncated, the band itself is a truncated
        # measurement — surface it at the top of the aggregate so a partly- or
        # wholly-truncated median is never read as an inbox-level number.
        'window_truncated': truncated_runs > 0,
        'truncated_runs': truncated_runs,
        'metrics': metrics,
        'per_run': per_run,
        'first_run': (run_results[0] if run_results else None),
    }


def run_september_sim_multi(user_id, start_date, end_date, runs=MULTI_RUN_DEFAULT,
                            **kwargs):
    """Run the full sim `runs` times and aggregate into a median+band
    governance summary (aggregate_multi_run). `runs` is clamped to
    [1, MULTI_RUN_MAX]. All other kwargs pass through to run_september_sim
    (injectable seams included, so this is testable offline). Each run is a
    fresh shadow DB; nothing accumulates across runs."""
    runs = max(1, min(int(runs or MULTI_RUN_DEFAULT), MULTI_RUN_MAX))
    results = []
    for _ in range(runs):
        results.append(run_september_sim(user_id, start_date, end_date, **kwargs))
    agg = aggregate_multi_run(results)
    agg['user_id'] = user_id
    agg['window'] = {'start': start_date, 'end_exclusive': end_date}
    agg['generated_at'] = datetime.now(timezone.utc).isoformat()
    return agg


def _live_fetch_metadata(scanner, query, cap):
    """Read-only, date-scoped metadata fetch mirroring
    SmartScanner._fetch_email_metadata but with OUR window query (which
    carries both after: and before:). List + per-message metadata get only —
    no modify, nothing marked read. Bounded by `cap`."""
    messages = []
    page_token = None
    # Honor a raised cap up to the hard ceiling (the caller may have asked for a
    # deliberate big-inbox run); the +50 headroom lets the oldest-tail trim below
    # still land on a full `cap` after own-email exclusion.
    fetch_limit = min(int(cap), MAX_EMAILS_HARD_CEILING) + 50
    while len(messages) < fetch_limit:
        resp = scanner.service.users().messages().list(
            userId='me', q=query, maxResults=200, pageToken=page_token,
        ).execute()
        messages.extend(resp.get('messages', []) or [])
        page_token = resp.get('nextPageToken')
        if not page_token:
            break
    # Oldest-first: the September window's earliest mail is exactly what we
    # care about, and Gmail returns newest-first, so keep the oldest tail.
    if len(messages) > cap:
        messages = messages[-cap:]

    metadata = []
    for msg in messages:
        try:
            message = scanner.service.users().messages().get(
                userId='me', id=msg['id'], format='metadata',
                metadataHeaders=['From', 'Subject', 'Date'],
            ).execute()
            headers = message.get('payload', {}).get('headers', [])
            sender = subject = date = ''
            for header in headers:
                name = header.get('name', '').lower()
                if name == 'from':
                    sender = header.get('value', '')
                elif name == 'subject':
                    subject = header.get('value', '')
                elif name == 'date':
                    date = header.get('value', '')
            metadata.append({
                'id': msg['id'], 'sender': sender, 'subject': subject,
                'date': date,
                'snippet': message.get('snippet', '')[:200],
                'labelIds': message.get('labelIds') or [],
            })
        except Exception:
            continue
    return metadata


def _is_correctly_empty(ge):
    """True when the grader judged this email as having no real school items
    AND the assistant extracted none — i.e. a true negative. Signalled by the
    grader emitting a single OK finding with no ideal events/tasks (see the
    _GRADE_SYSTEM 'correctly empty' contract). We detect it structurally (no
    ideal items + all findings OK) rather than string-matching the detail, so
    a grader that omits the exact phrase still lands in the right bucket."""
    if (ge.get('ideal_events') or []) or (ge.get('ideal_tasks') or []):
        return False
    findings = ge.get('findings') or []
    if not findings:
        return False
    return all((f.get('class') == 'OK') for f in findings)


# Outcome ranking for window-level rollup: when the SAME ideal item appears in
# multiple emails (a reply quoting the original announcement), the window takes
# its BEST outcome. Higher rank wins. 'hit' > 'tray' > everything wrong/missed.
_OUTCOME_RANK = {
    'hit': 4,          # extracted correctly somewhere (OK)
    'tray': 3,         # trayed somewhere, shipped nowhere (DEMOTED_TO_TRAY)
    'wrong_date': 2,   # surfaced but wrong date somewhere
    'wrong_kid': 2,    # surfaced but wrong kid somewhere
    'miss': 1,         # missed everywhere
}

# Finding class -> the per-item outcome it represents. EXTRA_ITEM is absent on
# purpose: it has no ideal item behind it (it's a hallucination), so it never
# participates in the item-outcome pairing — it stays a precision-only signal.
_CLASS_TO_OUTCOME = {
    'OK': 'hit',
    'DEMOTED_TO_TRAY': 'tray',
    'WRONG_DATE': 'wrong_date',
    'WRONG_KID': 'wrong_kid',
    'MISSED_EVENT': 'miss',
    'MISSED_TASK': 'miss',
}


def _canonical_item_key(title_or_task, when, kid):
    """Stable identity for an ideal item across the window, so the same item
    quoted in a reply ('Re: ...') collapses to ONE key. Reuses the codebase's
    existing event-title normalization (database._normalize_event_title:
    strips 'word --' prefixes, leading articles, trailing 'start date',
    classroom/grade tokens, possessives, punctuation, and case) rather than
    inventing a new scheme. Key = (normalized title/task, date/deadline, kid)."""
    from database import _normalize_event_title
    norm = _normalize_event_title(title_or_task or '')
    when = (when or '').strip()
    kid = (kid or '').strip().lower()
    return (norm, when, kid)


def _ideal_items_with_keys(ge):
    """Canonical keys for every ideal item on one graded email (events keyed on
    date, tasks on deadline). Order preserved (events then tasks) so it can be
    zipped against the email's item-outcome findings."""
    keys = []
    for ev in (ge.get('ideal_events') or []):
        keys.append(_canonical_item_key(
            ev.get('title'), ev.get('date'), ev.get('kid')))
    for tk in (ge.get('ideal_tasks') or []):
        keys.append(_canonical_item_key(
            tk.get('task'), tk.get('deadline'), tk.get('kid')))
    return keys


def _window_item_outcomes(graded_emails):
    """Collapse per-email findings into ONE outcome per window-unique ideal
    item (Amendment: thread-level double-count fix). Returns {key: outcome}.

    Per email, pair its ideal items (in order) with its item-outcome findings
    (findings whose class maps to an item outcome, in order; EXTRA_ITEM and any
    stray 'correctly empty' OK are skipped). The i-th ideal item takes the i-th
    such finding's outcome. Across the window, each canonical key keeps its BEST
    outcome (_OUTCOME_RANK). This is why an item caught in the ORIGINAL but
    'missed' in a quoted reply scores as a single HIT, not a hit plus a miss.

    Robustness: if an email's item-outcome finding count doesn't match its ideal
    item count (a grader that emitted, say, only the discrepancies), the extra
    ideal items with no paired finding are treated as 'miss' — the conservative
    reading — and extra findings past the ideal-item count are ignored."""
    best = {}
    for ge in graded_emails:
        if _is_correctly_empty(ge):
            continue
        item_keys = _ideal_items_with_keys(ge)
        outcomes = [
            _CLASS_TO_OUTCOME[f.get('class')]
            for f in (ge.get('findings') or [])
            if f.get('class') in _CLASS_TO_OUTCOME
        ]
        for i, key in enumerate(item_keys):
            outcome = outcomes[i] if i < len(outcomes) else 'miss'
            prev = best.get(key)
            if prev is None or _OUTCOME_RANK[outcome] > _OUTCOME_RANK[prev]:
                best[key] = outcome
    return best


def _aggregate(graded_emails, scanner_verdicts):
    """Roll per-email findings into two headline metrics + per-class counts.

    Amendment C4a (founder-approved 2026-07-19) fixed two scoring holes:

      1. Correctly-empty inflation. An email the grader marks 'correctly
         empty' emits an OK finding but has zero ideal items. The old code
         folded that OK into both the numerator AND the denominator of the
         hit rate, so a window heavy on true negatives read as high accuracy
         even if every real item was missed. Correctly-empty emails are now
         counted separately (true_negatives) and excluded from the hit rate.

      2. EXTRA_ITEM (a hallucination / noise item) charged NOTHING before —
         it was omitted from the miss set. It now drives a separate
         precision-style metric reported alongside the hit rate, per the
         convergence plan's two-metric direction.

    The headline hit rate's denominator is now `should_have` (the count of
    ideal items the grader named across all NON-empty emails), matching what
    the convergence plan means by 'did we catch what mattered'.

    Amendment A2 (binding, 2026-07-19) adds ask-the-parent tray accounting: an
    item demoted to the confirm/tray surface (DEMOTED_TO_TRAY) counts as a
    PARTIAL hit (TRAY_HIT_WEIGHT) in the recall numerator, full weight in
    should_have, and charges precision NOT AT ALL — so the tray can't be gamed
    as a free escape hatch. tray_rate + tray_rate_exceeded surface over-use.

    Thread-level double-count fix (2026-07-20, first supervised run): recall is
    now WINDOW-level. Parents reply to announcements quoting the whole thing, so
    the same ideal item is graded once as OK on the original and once as MISSED
    on each 'Re:' copy — the per-email view charged those re-quotes as misses of
    items we caught. hit_rate_v2 is now computed over window-UNIQUE ideal items
    (collapsed on a canonical key), each scored by its BEST outcome anywhere in
    the window. The per-email numbers are retained (hit_rate_v2_per_email,
    should_have_per_email) for locating WHICH email a failure came from.
    Precision is unchanged — still per-surfaced-item.
    """
    class_counts = {c: 0 for c in DISCREPANCY_CLASSES}
    wrong_date_emails = []
    # Unplaceable items: a blank-kid item whose title carries no school/org, so
    # the parent can't place it. The grader keeps grading such items OK on
    # attribution (blank is not WRONG_KID) but flags them by prefixing the
    # finding detail with "UNPLACEABLE:". This is a derived count off that
    # convention — no new class, no change to the scoring math (founder decision
    # 2026-07-27: attribution correctness and title placeability are separate
    # defects and must stay separately visible).
    unplaceable_items = 0
    unplaceable_titles = []
    true_negatives = 0
    for ge in graded_emails:
        if _is_correctly_empty(ge):
            true_negatives += 1
        for f in (ge.get('findings') or []):
            cls = f.get('class')
            if cls in class_counts:
                class_counts[cls] += 1
            if cls == 'WRONG_DATE':
                wrong_date_emails.append({
                    'id': ge.get('id'),
                    'subject': ge.get('subject'),
                    'detail': f.get('detail'),
                })
            detail = (f.get('detail') or '').strip()
            if detail.startswith('UNPLACEABLE:'):
                unplaceable_items += 1
                if len(unplaceable_titles) < 10:
                    unplaceable_titles.append({
                        'id': ge.get('id'),
                        'subject': ge.get('subject'),
                        'detail': detail,
                    })

    # --- Per-email recall (kept for locating failures, NOT the headline) ----
    # should_have_per_email = every ideal event + task the grader named, summed
    # across emails WITHOUT deduping the same item quoted in a reply. This view
    # over-counts thread-quoted items on both sides of the ratio; it stays
    # useful for pinpointing WHICH email a failure came from, but the window
    # view below is the honest headline.
    should_have_per_email = sum(
        len(ge.get('ideal_events') or []) + len(ge.get('ideal_tasks') or [])
        for ge in graded_emails)
    correctly_empty_ok = sum(
        len(ge.get('findings') or [])
        for ge in graded_emails if _is_correctly_empty(ge))
    # OK findings that represent a real item hit (total OK minus the
    # true-negative OKs). Full-credit part of the per-email recall numerator.
    item_hits = class_counts['OK'] - correctly_empty_ok
    trayed_items = class_counts['DEMOTED_TO_TRAY']
    # A2: a trayed item earns PARTIAL credit (TRAY_HIT_WEIGHT, 0.5) in the
    # recall numerator — better than a miss (parent can recover it), worse than
    # a shipped item (parent has to act). Without this, the ask-the-parent tray
    # is a free escape hatch: shunt every uncertain item to the tray and the
    # recall number looks perfect while the digest is useless. The weight is a
    # single-source policy constant (TRAY_HIT_WEIGHT); change it there only.
    numerator_per_email = item_hits + TRAY_HIT_WEIGHT * trayed_items
    misses = (class_counts['MISSED_EVENT'] + class_counts['WRONG_DATE']
              + class_counts['WRONG_KID'] + class_counts['MISSED_TASK'])
    hit_rate_v2_per_email = (round(numerator_per_email / should_have_per_email, 4)
                             if should_have_per_email else None)

    # --- Window-level recall (HEADLINE) -------------------------------------
    # Thread-level double-count fix: parents reply to announcements quoting the
    # whole thing, so the SAME ideal item is graded once as OK on the original
    # and once as MISSED on each 'Re:' copy. Counting per-email charges those
    # re-quotes as misses of items we actually caught. Here every ideal item is
    # collapsed to ONE canonical key across the window, counted ONCE in
    # should_have, and scored by its BEST outcome anywhere in the window: a HIT
    # if shipped from any email, TRAY (0.5) if trayed somewhere but shipped
    # nowhere, a MISS only if caught nowhere. A wrong_date/wrong_kid-only item
    # scores 0 for recall (the true item was still missed), consistent with the
    # per-email rule.
    window_outcomes = _window_item_outcomes(graded_emails)
    should_have = len(window_outcomes)
    window_hits = sum(1 for o in window_outcomes.values() if o == 'hit')
    window_trayed = sum(1 for o in window_outcomes.values() if o == 'tray')
    window_numerator = window_hits + TRAY_HIT_WEIGHT * window_trayed
    hit_rate_v2 = (round(window_numerator / should_have, 4)
                   if should_have else None)

    # A2 tray_rate uses the window view too (unique trayed items / unique owed).
    tray_rate = (round(window_trayed / should_have, 4)
                 if should_have else None)
    tray_rate_exceeded = bool(tray_rate is not None
                              and tray_rate > TRAY_RATE_CEILING)

    # --- Precision ----------------------------------------------------------
    # Of the items the assistant SHOWED a parent, what share was fully right?
    # surfaced = everything shown: real hits + wrong-dated + wrong-kid +
    # hallucinated extras. MISSED_* are never shown, so they don't belong in a
    # precision denom. A DEMOTED_TO_TRAY item is NOT charged to precision (A2):
    # nothing wrong was shown on the main digest — the item was correctly held
    # back for confirmation, so it's a recall concern, not a precision one.
    # The numerator is item_hits ONLY: a wrong-dated or wrong-kid item shown to
    # a parent is a shown WRONG item, so it docks precision too (founder
    # decision 2026-07-19). WRONG_DATE is the cardinal failure class in this
    # product; giving it precision credit would flatter exactly the failure this
    # scoreboard exists to expose. A WRONG_DATE thus charges BOTH metrics — a
    # recall miss of the true item and a precision error on the shown one —
    # which is correct and intentional.
    extra_items = class_counts['EXTRA_ITEM']
    surfaced = (item_hits + class_counts['WRONG_DATE']
                + class_counts['WRONG_KID'] + extra_items)
    precision = (round(item_hits / surfaced, 4)
                 if surfaced else None)

    # --- Deprecated legacy hit_rate -----------------------------------------
    # Kept for JSON backward-compat only. DEPRECATED (Amendment C4a): its
    # denominator was correct+misses, which (a) folded correctly-empty OKs
    # into both sides, inflating windows heavy on true negatives, and (b)
    # ignored should_have and EXTRA_ITEM entirely. Use hit_rate_v2 (recall)
    # and precision instead. Do NOT reintroduce this as a headline number.
    correct = class_counts['OK']
    legacy_denom = correct + misses
    hit_rate = round(correct / legacy_denom, 4) if legacy_denom else None

    captured = sum(1 for v in scanner_verdicts if v['verdict'] == 'captured')
    dropped = sum(1 for v in scanner_verdicts if v['verdict'] == 'dropped')

    return {
        # Headline metrics (report BOTH — convergence plan two-metric rule).
        # hit_rate_v2 is now the WINDOW-level recall (unique items, thread
        # re-quotes collapsed) — the honest number. should_have_ideal_items is
        # its denominator (count of window-unique owed items).
        'hit_rate_v2': hit_rate_v2,       # window recall: window_num/should_have
        'precision': precision,           # per-surfaced-item (unchanged)
        'item_hits': item_hits,           # per-email OK count (for locating)
        'should_have_ideal_items': should_have,   # window-unique owed items
        'window_hits': window_hits,
        'window_trayed': window_trayed,
        'misses': misses,
        'extra_items': extra_items,
        'true_negatives': true_negatives,  # correctly-empty emails, reported
        'surfaced_items': surfaced,
        # Per-email recall view — kept to locate which email a failure is in.
        # Over-counts thread-quoted items; NOT the headline. See the window
        # view above for the honest recall.
        'hit_rate_v2_per_email': hit_rate_v2_per_email,
        'should_have_per_email': should_have_per_email,
        # A2 ask-the-parent tray accounting (window-level: unique trayed items).
        'trayed_items': trayed_items,      # per-email DEMOTED_TO_TRAY count
        'tray_rate': tray_rate,            # window_trayed / should_have
        'tray_rate_ceiling': TRAY_RATE_CEILING,
        'tray_rate_exceeded': tray_rate_exceeded,
        # Deprecated — see comment above. Kept for JSON backward-compat.
        'hit_rate': hit_rate,
        'correct': correct,
        # Per-class detail is the actionable signal.
        'by_class': class_counts,
        'wrong_date_count': class_counts['WRONG_DATE'],
        'wrong_date_emails': wrong_date_emails,
        # Title-placeability defect (blank kid + no org in title). Separate from
        # attribution correctness — those items still grade OK on the kid
        # dimension. Titles capped at 10 for readability.
        'unplaceable_items': unplaceable_items,
        'unplaceable_titles': unplaceable_titles,
        'scanner_captured': captured,
        'scanner_dropped': dropped,
    }
