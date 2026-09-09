"""SUBMITTED-EXTRACT — the 2.0 replacement for 1.0's dedicated
user-submitted parse.

Phase 2.1 of the codebase-cleanup plan. `claude_parser.py` (1.0) is
unreachable on the daily digest path — every family's letter comes from
the "2.0" one-brain engine (`oneshot_digest.py` + `llm_client.py`) — and
is scheduled for deletion. But one live customer-facing channel still
depends on it: content a parent texts in (SMS photo/note via Twilio) or
forwards to save@dailynest.io. Both build a synthetic one-email dict and
hand it to `forward_in.ingest_synthetic_email`, which gets its parser
from `forward_in._default_parser` — today that factory returns a
`ClaudeParser(user_submitted=True)`, whose `_build_user_submitted_prompt`
/ `_parse_user_submitted_batch` are the only reason `claude_parser.py`
cannot yet be deleted. Deleting it today would silently kill the
texting/save@ channel.

This module is that channel's own small extractor, built on the 2.0
writer client instead of the 1.0 parser. It reproduces 1.0's
user-submitted POST-EXTRACTION contract, in the same order 1.0 runs it,
not just the model call: (1) the source stitch (gmail_id/source_sender/
source_subject_full/thread_id onto every row), (2) the two content-only
deadline guards, (3) the past-date filter with its end-date clause for
in-progress ranges, (4) urgency recompute from deadline distance. Of
those, the two guards are the one piece still reached BY NAME in
`claude_parser` rather than ported outright (measurement-parity: they
must not drift into a second, divergent copy) — they move here bodily
with the Phase 3 cut of the 1.0 pipeline.

It is deliberately PARSER-SHAPED — a `parse_emails(emails) -> dict`
method returning the same four-bucket shape, plus the
`_last_past_dropped` / `_last_user_submitted_raw` / `_parse_batch`
surface the three real callers (`forward_in.ingest_synthetic_email`,
`sms_inbound._parse_only`, `sms_extraction_bench.run_bench`) already
read off a `ClaudeParser` — so the swap is ONE line in
`forward_in._default_parser`, and the eventual deletion of
`claude_parser.py` removes nothing this module depends on.

Ships behind `SUBMITTED_ONESHOT_EXTRACT`, default OFF. OFF leaves
`forward_in._default_parser` returning the existing `ClaudeParser`,
byte-identical to today. Prove this ON with
`/admin/sms/extraction-bench?key=...&user=EMAIL&prompt=oneshot` before
flipping it for real traffic — see CLAUDE.md for the flag's full
writeup and sunset condition.
"""

import re
import copy
from datetime import datetime

import oneshot_digest
import llm_client
from time_utils import today_iso, local_now
from todo_promotion import event_vs_task_rubric_sms

# The four bucket keys, and which field on a row carries its date. Mirrors
# forward_in.ingest_synthetic_email's own field-per-bucket knowledge (it
# reads event['date'], sc['date'], item['deadline'], br['date_needed']
# separately) so a bucket added there without a matching entry here would
# be a loud KeyError, not a silent no-op.
_BUCKET_KEYS = ('events', 'action_items', 'schedule_changes', 'items_to_bring')
_DATE_FIELD = {
    'events': 'date',
    'action_items': 'deadline',
    'schedule_changes': 'date',
    'items_to_bring': 'date_needed',
}

# First 10 chars must look like YYYY-MM-DD before a past-date test will
# call a row "past". A weekday word, "TBD", or anything else non-ISO is
# treated as NOT past here — which does not change behavior versus 1.0's
# raw string compare (a non-digit-leading string like "Monday" or "TBD"
# sorts ABOVE any "YYYY-..." string, so 1.0's `d[:10] < today_str` already
# keeps it); this guard only makes that intent legible instead of an
# accident of ASCII ordering.
_ISO_PREFIX_RE = re.compile(r'^\d{4}-\d{2}-\d{2}')


def _empty_buckets():
    return {k: [] for k in _BUCKET_KEYS}


def oneshot_submitted_enabled() -> bool:
    """Default-OFF flag (SUBMITTED_ONESHOT_EXTRACT). Read at call time so a
    Render flip takes effect on the next text/forward with no redeploy —
    same idiom as claude_parser._dedicated_user_submitted_prompt_enabled.
    OFF = forward_in._default_parser keeps returning ClaudeParser, today's
    behavior, byte-identical."""
    from user_config import env_flag
    return env_flag('SUBMITTED_ONESHOT_EXTRACT', default_on=False)


def build_submitted_prompt(body, children, today_iso, today_display) -> str:
    """The dedicated extraction prompt for content she sent us herself (SMS
    text/photo, or a forward to save@). A standalone copy of
    claude_parser._build_user_submitted_prompt's rules, owned here so
    deleting claude_parser.py cannot break this channel.

    This prompt has exactly one job: find every event, to-do, and schedule
    change with a date, and never invent a date that isn't there. Nothing
    about relevance, nothing about curation — she already curated by
    sending it.
    """
    kids = ', '.join(
        c.get('name', '') for c in (children or []) if c.get('name')
    ) or 'unknown — use "Family" when unsure'

    # Rule 6, two shapes behind DEADLINE_VS_OCCURRENCE_RULE (default OFF).
    # Imported from todo_promotion BY NAME so this prompt and the shared
    # inbox prompt cannot drift on the deadline-vs-occurrence rule — one
    # flag flips both. OFF -> the phrase rule verbatim, byte-identical to
    # the 1.0 fork this replaces.
    _evt = event_vs_task_rubric_sms()
    if _evt:
        rule_6_block = f'6. {_evt}\n'
    else:
        rule_6_block = (
            '6. "Save the date for X, [date]" is an EVENT on that date, '
            'never an\n'
            '   action item — "save the date" is not itself the thing to '
            'do. Title it\n'
            '   "X" (strip "save the date" per rule 3).\n')
    return f"""TODAY'S DATE: {today_display} ({today_iso})

A parent sent you this herself (a text, a photo of a flyer, or a
screenshot) because she wants something in it remembered. She already
decided it matters by sending it. Your only job is to find every event,
to-do, and schedule change that has (or implies) a date, and return them
as JSON. Do not decide what is worth keeping. Extract everything dated.

IT DOES NOT HAVE TO BE ABOUT HER KIDS. She texts this number for anything
she needs to remember. "Remind me to pick up my dry cleaning Tuesday" is a
to-do. So is a dentist appointment, a dinner with a friend, a work
deadline, a package to mail, a bill to pay. Her kids are listed below ONLY
so you can attribute an item when it clearly belongs to one of them. An
item about HER, or about nobody in particular, is still an item: use
"Family" for the child field and return it. Dropping something she
explicitly asked to be reminded about is the worst thing you can do here.

Her kids (for attribution only, not a relevance test): {kids}

CONTENT:
{body}

RULES:
1. Extract EVERY dated item. If the content lists four dates, return four
   items. Do not fold, summarize, or drop any of them for being routine,
   informational, or "just" a milestone (a camp Visiting Day, a Color War,
   a last day of camp are each their own item).
2. NEVER invent or guess a date. Resolve a bare weekday word ("Monday",
   "Thursday") to the NEXT occurrence of that weekday strictly after
   TODAY'S DATE. Resolve "tomorrow" relative to TODAY'S DATE. If there is
   truly no date and no weekday anywhere for an item, omit its date field
   rather than guessing — leave it blank.
3. Give each item a SHORT, TEXT-READY title — the bare thing itself
   ("Last Day of Camp", "Return the medication form"), not a restated
   venue or sender name. A text message will say this phrase out loud;
   it should read like a sentence fragment, not a database row.
4. Attribute to a kid ONLY when the content clearly names one. Otherwise
   use "Family". Never use the parent's own name as a child.
5. A schedule change (a time or day moving) goes in schedule_changes with
   the NEW day/time; note what it changed FROM in the "change" text only
   if the content makes it unambiguous.
{rule_6_block}
Return ONLY this JSON shape, no other text:
{{
  "events": [{{"title": "...", "date": "YYYY-MM-DD or blank", "child": "...", "all_day": true}}],
  "action_items": [{{"task": "...", "deadline": "YYYY-MM-DD or blank", "child": "...", "urgency": "high|medium|low"}}],
  "schedule_changes": [{{"change": "...", "date": "YYYY-MM-DD or blank", "new_time": "HH:MM or blank", "child": "..."}}],
  "items_to_bring": [{{"item": "...", "date_needed": "YYYY-MM-DD or blank", "child": "..."}}]
}}"""


def _stamp_source_fields(buckets, email):
    """Port of claude_parser's stitch loop's `len(batch) == 1` branch — the
    ONLY branch that loop can ever reach here, since a submitted item is
    always a single-email batch. None of 1.0's multi-email resolution
    (source_email_num, subject match, sender-domain match, most-recent-
    in-batch) applies with exactly one email in hand, so this module owns
    nothing but the one-email case; the eventual deletion of the stitch
    loop costs this path nothing.

    Without this, forward_in.ingest_synthetic_email's write of
    source_subject / source_sender / thread_id from these very fields
    stores an empty string for each — source_email_id alone survives,
    via ingest_synthetic_email's own source_id fallback."""
    gmail_id = email.get('id') or ''
    source_sender = email.get('sender') or ''
    source_subject_full = email.get('subject') or ''
    thread_id = email.get('threadId') or ''
    for key in _BUCKET_KEYS:
        for row in (buckets.get(key) or []):
            row['gmail_id'] = gmail_id
            row['source_sender'] = source_sender
            row['source_subject_full'] = source_subject_full
            row['thread_id'] = thread_id


def _run_deadline_guards(buckets, email):
    """Port of the two content-only deadline-guard call sites in
    claude_parser.py (steps 4z / 4z-bis-news of the 1.0 pipeline), same
    order, both run BEFORE the past-date filter and the urgency recompute
    so a nulled deadline never drives either. Both guards carry an
    explicit "applies to user_submitted parses too" comment at their 1.0
    call sites — the availability class was CAUGHT on the SMS channel —
    so skipping them here would be a live regression, not a scope cut.

    Imported BY NAME from claude_parser on every call rather than cached
    at module import (measurement-parity: this can never become a second
    copy of the guards that drifts from claude_parser's). The import
    itself is wrapped separately from each guard's own call because
    claude_parser.py is slated for deletion in Phase 3 of the cleanup
    plan — these two functions move to their own module in that cut, and
    until then a missing import must never break a text/forward, only
    skip the guards for that one item."""
    try:
        import claude_parser as _cp
    except ImportError as e:
        print(f"[submitted] claude_parser import failed, deadline guards "
              f"skipped: {type(e).__name__}: {e}")
        return

    try:
        if _cp._availability_date_semantics_enabled():
            n = _cp.apply_availability_deadline_guard(buckets, [email])
            if n:
                print(f"[submitted] availability guard nulled {n} "
                      f"window-open deadline(s)")
    except Exception as e:
        print(f"[submitted] availability guard skipped (non-fatal): "
              f"{type(e).__name__}: {e}")

    try:
        if _cp._community_news_deadline_guard_enabled():
            n = _cp.apply_community_news_deadline_guard(buckets)
            if n:
                print(f"[submitted] community-news guard nulled {n} "
                      f"soft-language deadline(s)")
    except Exception as e:
        print(f"[submitted] community-news guard skipped (non-fatal): "
              f"{type(e).__name__}: {e}")


def _keep_current_or_future(items, today_str, end_field):
    """Port of claude_parser.ClaudeParser._keep_current_or_future. Keeps a
    row if it's undated, starts today/later, OR its end date is still
    today/future (an in-progress multi-day range) — without the end-date
    clause a "June 25 - Aug 14" camp session (extracted as ONE event with
    an end_date) would be dropped the morning after it starts, even
    though camp is in session. A parent forwarding a camp flyer
    mid-session is exactly this path.

    The ISO-shape guard on `d` is explicit here where 1.0 relied on raw
    string comparison; see _ISO_PREFIX_RE for why the two are equivalent
    (a non-ISO date already sorts as "future" in a plain string compare,
    so this guard doesn't change which rows survive — only why)."""
    kept = []
    dropped = 0
    for row in items:
        d = (row.get('date') or '')[:10].strip()
        is_past = bool(d) and bool(_ISO_PREFIX_RE.match(d)) and d < today_str
        if not is_past:
            kept.append(row)
            continue
        e = (row.get(end_field) or '')[:10].strip()
        if e and _ISO_PREFIX_RE.match(e) and e >= today_str:
            kept.append(row)
            continue
        dropped += 1
    return kept, dropped


def _filter_past_deadlines(items, field, today_str):
    """Port of claude_parser.ClaudeParser._filter_past_deadlines. No
    end-date clause on purpose — action_items/items_to_bring don't carry
    multi-day ranges the way events/schedule_changes can."""
    kept = []
    dropped = 0
    for row in items:
        d = (row.get(field) or '').strip()
        if d and _ISO_PREFIX_RE.match(d[:10]) and d[:10] < today_str:
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def _apply_past_filters(buckets, today_str):
    """1.0's step 5: events/schedule_changes keep an in-progress range via
    _keep_current_or_future; action_items/items_to_bring use the
    deadline-only _filter_past_deadlines. Returns (filtered_buckets,
    total_dropped) — total_dropped feeds _last_past_dropped, the SMS
    path's "we found your date, it already passed" honesty signal."""
    out = {}
    total_dropped = 0
    for key in ('events', 'schedule_changes'):
        kept, dropped = _keep_current_or_future(
            buckets.get(key) or [], today_str, 'end_date')
        out[key] = kept
        total_dropped += dropped
    for key, field in (('action_items', 'deadline'),
                        ('items_to_bring', 'date_needed')):
        kept, dropped = _filter_past_deadlines(
            buckets.get(key) or [], field, today_str)
        out[key] = kept
        total_dropped += dropped
    return out, total_dropped


def _recompute_urgency_from_deadline(items, field, today_str):
    """Port of claude_parser.ClaudeParser._recompute_urgency_from_deadline
    — becomes the surviving copy when 1.0 is deleted. Overrides the
    model's tone-based urgency guess with a distance-from-today one so an
    "URGENT — please read" marketing tone can't outrank a real deadline.
    Two asymmetric branches, both ported verbatim: no deadline + existing
    'high' downgrades to 'medium' (nothing dated backs up "urgent"); more
    than 7 days out + existing 'high' downgrades to 'low' (never
    upgrades — a 'low'/'medium' the model chose stands). An unparseable
    deadline leaves urgency untouched, same as 1.0."""
    if not items:
        return items
    for it in items:
        d = (it.get(field) or '').strip()
        if not d:
            if (it.get('urgency') or '').lower() == 'high':
                it['urgency'] = 'medium'
            continue
        try:
            dt = datetime.strptime(d[:10], '%Y-%m-%d')
            delta_days = (dt - datetime.strptime(today_str, '%Y-%m-%d')).days
        except Exception:
            continue
        if delta_days <= 1:
            it['urgency'] = 'high'
        elif delta_days <= 7:
            it['urgency'] = 'medium'
        else:
            if (it.get('urgency') or '').lower() == 'high':
                it['urgency'] = 'low'
    return items


class SubmittedExtractor:
    """Parser-shaped drop-in for ClaudeParser at the forward_in._default_parser
    seam. `client` / `model` are test seams only — production passes
    neither, and both are resolved lazily on first use so constructing one
    never touches the network or needs an API key."""

    def __init__(self, children=None, user_id=None,
                 timezone='America/New_York', model=None, client=None,
                 caller='submitted_extract'):
        self.children = children or []
        self.user_id = user_id
        self.timezone = timezone
        self.caller = caller
        self._model_arg = model
        self._client_arg = client
        self._model = None
        self._client = None
        self._last_past_dropped = 0
        self._last_user_submitted_raw = None
        # Keyed by email id so _parse_batch can reuse the same model roll
        # _parse_only just spent, rather than the 1.0 bench's two-call
        # raw-vs-final diagnosis (see _parse_batch below for why that
        # matters).
        self._last_raw_buckets = {}

    def _ensure_model_and_client(self):
        if self._model is None:
            self._model = oneshot_digest._oneshot_model(self._model_arg)
        if self._client is None:
            self._client = (self._client_arg
                            or oneshot_digest._oneshot_client(self._model))

    def parse_emails(self, emails) -> dict:
        email = emails[0] if emails else {}
        email_id = email.get('id') or email.get('gmail_id') or ''
        body = (email.get('body') or email.get('snippet') or '').strip()
        if not body:
            self._last_past_dropped = 0
            self._last_raw_buckets[email_id] = _empty_buckets()
            return _empty_buckets()

        self._ensure_model_and_client()
        today_str = today_iso(self.timezone)
        today_display = local_now(self.timezone).strftime('%A, %B %d, %Y')
        prompt = build_submitted_prompt(
            body, self.children, today_str, today_display)

        kw = oneshot_digest._oneshot_create_kwargs(
            self._model, prompt, max_tokens=2000)
        resp = oneshot_digest._messages_create(self._client, **kw)
        text = llm_client.response_text(resp)
        oneshot_digest._log_oneshot_call(
            resp, caller=self.caller, model=self._model, user_id=self.user_id)
        raw = {
            'stop_reason': getattr(resp, 'stop_reason', None),
            'text': text[:1500],
        }

        # One retry at a bigger budget on overflow. Never raise: this fork
        # exists so a single text/forward never comes back to "I couldn't
        # read it" -- claude_parser._BatchOverflow's split-and-retry is
        # meaningless for a one-email batch, and re-raising here would make
        # the SMS/forward caller's honest-miss reply fire on a real item.
        if getattr(resp, 'stop_reason', None) == 'max_tokens':
            kw2 = oneshot_digest._oneshot_create_kwargs(
                self._model, prompt, max_tokens=4000)
            resp = oneshot_digest._messages_create(self._client, **kw2)
            text = llm_client.response_text(resp)
            oneshot_digest._log_oneshot_call(
                resp, caller=self.caller, model=self._model,
                user_id=self.user_id)
            raw = {
                'stop_reason': getattr(resp, 'stop_reason', None),
                'text': text[:1500],
            }
            if getattr(resp, 'stop_reason', None) == 'max_tokens':
                raw['overflow'] = True

        self._last_user_submitted_raw = raw

        try:
            parsed = oneshot_digest._extract_json(text)
        except Exception:
            parsed = None

        if not parsed:
            print(
                f"[submitted] JSON extraction found nothing in a "
                f"{len(text)}-char response"
            )
            self._last_user_submitted_raw['parse_error'] = (
                'no JSON object found in response')
            self._last_raw_buckets[email_id] = _empty_buckets()
            self._last_past_dropped = 0
            return _empty_buckets()

        # Coerce to exactly the four buckets. Nothing else from the model's
        # JSON survives -- a stray top-level key or a non-list/non-dict
        # bucket member is dropped here rather than reaching persistence.
        coerced = {}
        for key in _BUCKET_KEYS:
            val = parsed.get(key)
            coerced[key] = ([item for item in val if isinstance(item, dict)]
                           if isinstance(val, list) else [])

        # Finding A: the 1.0 stitch loop's single-email branch. Must run
        # before the raw stash below so the bench's "pre-guard" capture
        # also carries real source fields, matching what a caller would
        # actually persist off that same copy.
        _stamp_source_fields(coerced, email)

        # Stash a DEEP COPY before the guards / past filter / urgency
        # recompute mutate anything below -- _parse_batch's whole point is
        # a pre-guard read, and every step below mutates rows in place, so
        # a shared reference here would let those mutations leak back into
        # what's supposed to be "raw".
        self._last_raw_buckets[email_id] = copy.deepcopy(coerced)

        # Finding B: the two content-only deadline guards, same order and
        # same "before past-filter and urgency" position as claude_parser's
        # steps 4z / 4z-bis-news. Fail-open per guard; see
        # _run_deadline_guards for why the import itself is separately
        # guarded.
        _run_deadline_guards(coerced, email)

        # Finding D: past-date filter with the end-date clause for
        # in-progress multi-day ranges (events/schedule_changes only).
        filtered, dropped = _apply_past_filters(coerced, today_str)

        # Finding E: urgency recompute from deadline distance, same step
        # (6) and same position -- immediately after the past filter --
        # as claude_parser, so whatever deadline the guards left behind
        # drives urgency, not the model's tone-based guess.
        filtered['action_items'] = _recompute_urgency_from_deadline(
            filtered['action_items'], 'deadline', today_str)
        filtered['items_to_bring'] = _recompute_urgency_from_deadline(
            filtered['items_to_bring'], 'date_needed', today_str)

        self._last_past_dropped = dropped
        if dropped:
            print(f"[submitted] dropped {dropped} already-passed item(s)")

        return filtered

    def _parse_batch(self, emails) -> dict:
        """The bench's raw-before-guards capture. 1.0 made a SECOND model
        call for this, so its raw-vs-final diagnosis compared two different
        samples and could lie about whether a guard dropped a date, not
        just the model. Reusing the roll parse_emails already spent for
        this same email id makes the diagnosis true instead of merely
        plausible."""
        email = emails[0] if emails else {}
        email_id = email.get('id') or email.get('gmail_id') or ''
        if email_id in self._last_raw_buckets:
            return self._last_raw_buckets[email_id]
        self.parse_emails(emails)
        return self._last_raw_buckets.get(email_id, _empty_buckets())
