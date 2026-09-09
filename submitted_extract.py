"""SUBMITTED-EXTRACT — the 2.0 extraction call for content a parent texted
in or forwarded, swapping ONLY the model call inside 1.0's dedicated
user-submitted parse.

Phase 2.1 of the codebase-cleanup plan (first half). `claude_parser.py`
(1.0) is unreachable on the daily digest path — every family's letter
comes from the "2.0" one-brain engine (`oneshot_digest.py` +
`llm_client.py`) — but one live customer-facing channel still calls it:
content a parent texts in (SMS photo/note via Twilio) or forwards to
save@dailynest.io, via `claude_parser.ClaudeParser._parse_user_submitted_
batch` / `_build_user_submitted_prompt`.

A full audit of that path found it does far more than a model call: with
`SMS_DEDICATED_EXTRACTION_PROMPT` on, a one-email `user_submitted` batch
still runs the entire post-extraction contract unconditionally — school/
title/sender-history/activity routing, the user-name and promo-backstop
guards, FAMILY_CATCH_ALL_DEMOTION and TEXT_DATE_AUTHORITY (both default
ON), weekday-sanity repair, child-name normalization, the legal-
boilerplate and out-of-season guards, the always-on attribution/camp/
school-routing/audience-veto/dedup-bring-twins/todo-surface/attribution-
provenance/marketing-sidecar block, camp recovery, theme-day date snap,
cross-email dedup, and the conversational summary. Several of those are
customer-visible for a texted flyer or a forwarded school email.
Reimplementing them here would mean porting most of `claude_parser.py`,
which defeats the point of a small extractor.

So this module does exactly one thing: it is the model call, and nothing
else. `claude_parser._parse_batch_single` is the one seam that decides
whether a `user_submitted` batch's extraction happens here (this module,
the 2.0 writer client) or in `_parse_user_submitted_batch` (1.0, the
dedicated prompt) — either way, every post-extraction step in
`claude_parser.py` (routing, promoters, audience veto, dedup, the past-
date filter, urgency recompute, the summary) still runs on the result,
unchanged, because that chain is customer-visible and not yet portable.
Moving it to a shared module — so `claude_parser.py` can actually be
deleted — is Phase 2.1's second half, tracked separately.

Ships behind `SUBMITTED_ONESHOT_EXTRACT`, default OFF. OFF leaves
`claude_parser._parse_batch_single` taking its existing dedicated-prompt
branch, byte-identical to today. Prove this ON with
`/admin/sms/extraction-bench?key=...&user=EMAIL&prompt=oneshot` (a true
A/B against `&prompt=dedicated`, since the rest of the pipeline is held
constant either way) before flipping it for real traffic — see
CLAUDE.md for the flag's full writeup and sunset condition. Rollback is
unset.
"""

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


def oneshot_submitted_enabled() -> bool:
    """Default-OFF flag (SUBMITTED_ONESHOT_EXTRACT). Read at call time so a
    Render flip takes effect on the next text/forward with no redeploy —
    same idiom as claude_parser._dedicated_user_submitted_prompt_enabled.
    OFF = claude_parser._parse_batch_single keeps taking its existing
    dedicated-prompt branch, today's behavior, byte-identical."""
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
