"""Digest 2.0 extraction for content a parent texts or forwards.

The parent already chose the content, so this path extracts every dated
fact without running inbox-relevance filters. It owns its small amount of
shape validation, roster validation, past-date filtering, and urgency
normalization. No customer-submitted content passes through the 1.0
``ClaudeParser`` pipeline.
"""

from datetime import datetime

import oneshot_digest
import llm_client
from todo_promotion import event_vs_task_rubric_sms

# The four bucket keys. Mirrors forward_in.ingest_synthetic_email's own
# field-per-bucket knowledge (it reads event['date'], sc['date'],
# item['deadline'], br['date_needed'] separately) so a bucket added there
# without a matching entry here would be a loud KeyError, not a silent
# no-op.
_BUCKET_KEYS = ('events', 'action_items', 'schedule_changes', 'items_to_bring')


def _empty_buckets():
    return {k: [] for k in _BUCKET_KEYS}


def build_submitted_prompt(body, children, today_iso, today_display) -> str:
    """The dedicated extraction prompt for content she sent us herself (SMS
    text/photo, or a forward to save@). It is owned here so retiring the
    1.0 parser cannot break this channel.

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


def extract_submitted_buckets(email, children, today_iso, today_display,
                               user_id=None, model=None, client=None,
                               caller='submitted_extract'):
    """The extraction call ONLY — everything claude_parser._parse_batch_
    single's new branch needs to hand back to the 1.0 post-extraction
    chain. Returns (buckets, raw): `buckets` is the four coerced bucket
    lists (nothing else from the model's JSON survives past this
    function), `raw` is the `_last_user_submitted_raw` diagnostic dict the
    bench reads off the parser.

    `model` / `client` are test seams only — production passes neither,
    and both are resolved lazily so a call with no API traffic in scope
    (an empty body) never touches the network or needs a key.
    """
    body = (email.get('body') or email.get('snippet') or '').strip()
    if not body:
        return _empty_buckets(), None

    resolved_model = oneshot_digest._oneshot_model(model)
    resolved_client = client or oneshot_digest._oneshot_client(resolved_model)

    prompt = build_submitted_prompt(body, children, today_iso, today_display)

    kw = oneshot_digest._oneshot_create_kwargs(
        resolved_model, prompt, max_tokens=2000)
    resp = oneshot_digest._messages_create(resolved_client, **kw)
    text = llm_client.response_text(resp)
    oneshot_digest._log_oneshot_call(
        resp, caller=caller, model=resolved_model, user_id=user_id)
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
            resolved_model, prompt, max_tokens=4000)
        resp = oneshot_digest._messages_create(resolved_client, **kw2)
        text = llm_client.response_text(resp)
        oneshot_digest._log_oneshot_call(
            resp, caller=caller, model=resolved_model, user_id=user_id)
        raw = {
            'stop_reason': getattr(resp, 'stop_reason', None),
            'text': text[:1500],
        }
        if getattr(resp, 'stop_reason', None) == 'max_tokens':
            raw['overflow'] = True

    try:
        parsed = oneshot_digest._extract_json(text)
    except Exception:
        parsed = None

    if not parsed:
        print(
            f"[submitted] JSON extraction found nothing in a "
            f"{len(text)}-char response"
        )
        raw['parse_error'] = 'no JSON object found in response'
        return _empty_buckets(), raw

    # Coerce to exactly the four buckets. Nothing else from the model's
    # JSON survives -- a stray top-level key or a non-list/non-dict
    # bucket member is dropped here rather than reaching persistence.
    coerced = {}
    for key in _BUCKET_KEYS:
        val = parsed.get(key)
        coerced[key] = ([item for item in val if isinstance(item, dict)]
                       if isinstance(val, list) else [])

    return coerced, raw


def _clean_text(value):
    return str(value or '').strip()


def normalize_submitted_buckets(buckets, children, today):
    """Validate the four persisted bucket shapes and apply date rules.

    This intentionally stays small. A deliberate submission is already
    relevant, and ``forward_in.ingest_synthetic_email`` owns provenance,
    date grounding, deduplication, and persistence.
    """
    normalize_child = oneshot_digest._normalize_child_one_brain
    parsed = _empty_buckets()

    for raw in buckets.get('events') or []:
        title = _clean_text(raw.get('title'))
        if not title:
            continue
        row = dict(raw)
        row['title'] = title
        row['date'] = _clean_text(raw.get('date'))
        row['child'] = normalize_child(raw.get('child'), children)
        row['all_day'] = bool(raw.get('all_day', True))
        parsed['events'].append(row)

    for raw in buckets.get('action_items') or []:
        task = _clean_text(raw.get('task') or raw.get('title'))
        if not task:
            continue
        row = dict(raw)
        row['task'] = task
        row['deadline'] = _clean_text(raw.get('deadline'))
        row['child'] = normalize_child(raw.get('child'), children)
        urgency = _clean_text(raw.get('urgency')).lower()
        row['urgency'] = urgency if urgency in ('high', 'medium', 'low') else 'medium'
        row['parent_actionable'] = 1
        parsed['action_items'].append(row)

    for raw in buckets.get('schedule_changes') or []:
        change = _clean_text(raw.get('change') or raw.get('title'))
        if not change:
            continue
        row = dict(raw)
        row['change'] = change
        row['date'] = _clean_text(raw.get('date'))
        row['new_time'] = _clean_text(raw.get('new_time'))
        row['child'] = normalize_child(raw.get('child'), children)
        parsed['schedule_changes'].append(row)

    for raw in buckets.get('items_to_bring') or []:
        item = _clean_text(raw.get('item') or raw.get('task'))
        if not item:
            continue
        row = dict(raw)
        row['item'] = item
        row['date_needed'] = _clean_text(
            raw.get('date_needed') or raw.get('deadline'))
        row['child'] = normalize_child(raw.get('child'), children)
        urgency = _clean_text(raw.get('urgency')).lower()
        row['urgency'] = urgency if urgency in ('high', 'medium', 'low') else 'medium'
        row['parent_actionable'] = 1
        parsed['items_to_bring'].append(row)

    before = sum(len(parsed[key]) for key in _BUCKET_KEYS)

    # Keep an in-progress range even when its start date has passed.
    parsed['events'] = [
        row for row in parsed['events']
        if (not row['date'] or row['date'][:10] >= today
            or (_clean_text(row.get('end_date'))[:10] >= today))
    ]
    parsed['schedule_changes'] = [
        row for row in parsed['schedule_changes']
        if not row['date'] or row['date'][:10] >= today
    ]
    for key, date_field in (
            ('action_items', 'deadline'),
            ('items_to_bring', 'date_needed')):
        parsed[key] = [
            row for row in parsed[key]
            if not row[date_field] or row[date_field][:10] >= today
        ]

        for row in parsed[key]:
            deadline = row[date_field]
            if not deadline:
                if row['urgency'] == 'high':
                    row['urgency'] = 'medium'
                continue
            try:
                delta = (datetime.strptime(deadline[:10], '%Y-%m-%d')
                         - datetime.strptime(today, '%Y-%m-%d')).days
            except (TypeError, ValueError):
                continue
            if delta <= 1:
                row['urgency'] = 'high'
            elif delta <= 7:
                row['urgency'] = 'medium'
            elif row['urgency'] == 'high':
                row['urgency'] = 'low'

    parsed['summary'] = ''
    past_dropped = before - sum(len(parsed[key]) for key in _BUCKET_KEYS)
    return parsed, past_dropped


def parse_submitted_email(db, user, email, *, model=None, client=None,
                          today=None, caller='submitted_extract'):
    """Extract and normalize one submitted email entirely on Digest 2.0.

    Returns ``(parsed, diagnostics)``. The diagnostics keep the SMS reply's
    distinction between "nothing found" and "the date already passed."
    """
    from time_utils import local_now, today_iso

    user_id = user['id']
    timezone = user.get('timezone') or 'America/New_York'
    today = str(today or today_iso(timezone))[:10]
    try:
        today_display = datetime.strptime(today, '%Y-%m-%d').strftime(
            '%A, %B %d, %Y')
    except (TypeError, ValueError):
        today = today_iso(timezone)
        today_display = local_now(timezone).strftime('%A, %B %d, %Y')
    children = [
        child for child in (db.get_user_children(user_id) or [])
        if isinstance(child, dict) and child.get('name')
    ]
    buckets, raw = extract_submitted_buckets(
        email, children, today, today_display, user_id=user_id,
        model=model, client=client, caller=caller)
    parsed, past_dropped = normalize_submitted_buckets(
        buckets, children, today)
    diagnostics = dict(raw or {})
    diagnostics['past_dropped'] = past_dropped
    return parsed, diagnostics
