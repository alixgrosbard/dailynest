"""Digest 2.0 prompt variants — Alix's two rules (2026-08-24).

Founder, same night, verbatim intent:
  1. "We don't have to guess every kid, we can leave blank unless we know"
     — BUT "if there are 2 kids with grade x and grade y registered, you
     can deduce which kid it's for by matching age and grade... it
     shouldn't force it."
  2. "That baby class should've never been in at all" — an item whose
     stated age/grade/stage fits NO registered kid does not belong in the
     letter, blank-tagged or otherwise.
  3. "Agree on fewer rules — run some tests on variations with my account
     tonight and see what works best."

Both of her rules already exist inside build_oneshot_prompt's ~60-line
rule block (rule 1 mid-paragraph and rule 3's tail) — buried, and the
live letters prove the model skims past them. These variants test
placement and size, not new policy:

  current      — build_oneshot_prompt untouched (control).
  rules_first  — same prompt, her two rules inserted at the TOP, loud.
  slim         — the rulebook rewritten at roughly half size, her two
                 rules first, same JSON schema byte-for-byte so
                 _normalize_parsed and everything downstream is unmoved.
  kid_week     — current full rulebook + the two rules on top + one job
                 sentence: this letter is for taking care of THESE kids
                 this week. Not a skip-list (no flights / synagogue /
                 hospital). When unsure, leave it out.

Bench: scripts/oneshot_prompt_bench.py. Benched 2026-08-24 on the
founder's real 2-day window (52 emails: 44 must-stay-out incl. a planted
baby-months class and a high-school PSAT canary, 5 must-be-in with known
kids) x 2 runs per variant: all three variants kept junk at ZERO and got
every kid right (2nd-grade -> Jack, Pre-K -> Lucie, all-families ->
Family, camp -> Jack). slim matched the full rulebook at half the size;
the only wobble (a friend's forwarded camp email) flipped run-to-run on
every variant equally — model variance, not a variant property.

LIVE WIRING — `ONESHOT_PROMPT_VARIANT` (default unset = current prompt,
byte-identical): set to `slim`, `rules_first`, or `kid_week` to switch the 2.0
writer's prompt for accounts in PROMPT_VARIANT_ALLOWLIST (founder only).
`ONESHOT_PROMPT_VARIANT_ACCOUNTS` may only NARROW that allowlist. Read
at call time via build_oneshot_prompt's tail (all three call sites: the
daily brief, the memory brief, the May-1 deep-scan chunks). Fail-open to
the current prompt on any error. Rollback = unset. SUNSET: after two
clean founder weeks on `slim`, widen the allowlist to the 2.0 fleet;
once fleet-clean, make slim the only prompt and delete this flag, the
old rule block, and this module's dispatch.
"""

from __future__ import annotations

import os

PROMPT_VARIANT_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

_VALID_VARIANTS = ('rules_first', 'slim', 'kid_week')


def prompt_variant_for(email):
    """Which variant this account gets, or None for the current prompt.

    Unset/unknown env value -> None for everyone. A set value applies only
    to PROMPT_VARIANT_ALLOWLIST members, further narrowed (never widened)
    by ONESHOT_PROMPT_VARIANT_ACCOUNTS.
    """
    raw = (os.environ.get('ONESHOT_PROMPT_VARIANT') or '').strip().lower()
    if raw not in _VALID_VARIANTS:
        return None
    e = (email or '').strip().lower()
    if e not in PROMPT_VARIANT_ALLOWLIST:
        return None
    narrowed = (os.environ.get('ONESHOT_PROMPT_VARIANT_ACCOUNTS') or '').strip()
    if narrowed:
        allowed = {a.strip().lower() for a in narrowed.split(',') if a.strip()}
        if e not in allowed:
            return None
    return raw


def apply_variant(base_prompt, user_profile, children, emails, today_iso,
                  remember_block='', extra_rules=None, variant_override=None):
    """build_oneshot_prompt's tail hook. Returns base_prompt untouched
    unless the env variant is set AND this account is allowlisted.

    `variant_override` is for ADMIN BENCH SURFACES ONLY (no persist, no
    send): it applies the named variant for any account, skipping the env
    and the allowlist, so `/admin/oneshot-preview?...&variant=slim` can
    compare prompts on a friendly's window. Live sends never pass it."""
    if variant_override in _VALID_VARIANTS:
        variant = variant_override
    else:
        email = (user_profile or {}).get('email')
        variant = prompt_variant_for(email)
    if not variant:
        return base_prompt
    if variant == 'slim':
        return build_slim_prompt(
            user_profile, children, emails, today_iso,
            remember_block=remember_block, extra_rules=extra_rules)
    if variant == 'kid_week':
        return _insert_kid_week(base_prompt)
    return _insert_two_rules(base_prompt)


TWO_RULES_BLOCK = """THE TWO RULES ABOVE ALL OTHERS:
A. Never force a kid's name. Put a kid's name on a row ONLY when (a) that
   email names the kid, or (b) exactly one registered kid matches a grade,
   age, or school stated in that email — matching a stated grade or age
   band to the roster is good deduction. If several kids could match, or
   none clearly does: 'Unknown'. Never use 'Family' as a stand-in for
   "I don't know." Family only when the email is explicitly for every
   registered kid. A school or organization already in the title is
   enough; leave child Unknown. 'Unknown' is a good answer; a guessed
   name is a wrong answer.
B. If an item is aimed at an age, grade, or stage that fits NONE of the
   registered kids (a baby or toddler class when the youngest registered
   kid is in pre-k; a high-school program when the oldest is in 2nd
   grade), leave it OUT of the briefing entirely — do not include it even
   with a blank name — unless the email says a registered kid is enrolled.

"""

_INSERT_MARKER = 'Read every email below and produce'


def _insert_before_read(base, block):
    """Idempotent insert of `block` just before the read-the-emails line.
    Falls back to the unmodified prompt if the marker ever disappears —
    a silently-current 'variant' is better than a crash."""
    if block in base or _INSERT_MARKER not in base:
        return base
    return base.replace(_INSERT_MARKER, block + _INSERT_MARKER, 1)


def _insert_two_rules(base):
    """Idempotent top-insert of the two rules into the current prompt."""
    return _insert_before_read(base, TWO_RULES_BLOCK)


JOB_BLOCK = """YOUR JOB:
This letter is only for taking care of THESE registered kids this week.
Include what a parent needs to show up, pack, sign, pay, RSVP, or arrange
care for their school, camp, class, team, or a program they attend.
Leave out the parent's own life admin even when a child's name is on the
email. If you are not sure it belongs, leave it out.

"""


def _insert_kid_week(base):
    """Full current rulebook + job sentence + the two rules, loud at top."""
    return _insert_before_read(base, JOB_BLOCK + TWO_RULES_BLOCK)


def build_kid_week_prompt(user_profile, children, emails, today_iso,
                          remember_block='', extra_rules=None):
    """Current prompt + job sentence + two rules. Used by the offline bench."""
    import oneshot_digest
    base = oneshot_digest.build_oneshot_prompt(
        user_profile, children, emails, today_iso,
        remember_block=remember_block, extra_rules=extra_rules)
    return _insert_kid_week(base)


def build_rules_first_prompt(user_profile, children, emails, today_iso,
                             remember_block='', extra_rules=None):
    """The current prompt with the two rules inserted at the top."""
    import oneshot_digest
    base = oneshot_digest.build_oneshot_prompt(
        user_profile, children, emails, today_iso,
        remember_block=remember_block, extra_rules=extra_rules)
    return _insert_two_rules(base)


def build_slim_prompt(user_profile, children, emails, today_iso,
                      remember_block='', extra_rules=None):
    """The rulebook at half size: her two rules first, then only the rules
    that earn their lines. Identical JSON schema, identical email framing,
    so the output plugs into the same normalize/persist/render path."""
    import oneshot_digest as od

    user_profile = user_profile or {}
    parent_name = (user_profile.get('display_name') or '').strip().split()
    parent_first = parent_name[0] if parent_name else 'the parent'

    kid_lines = [od._child_line(c) for c in (children or []) if c.get('name')]
    kid_names = [c.get('name') for c in (children or []) if c.get('name')]
    kids_block = '\n'.join(kid_lines) if kid_lines else '- (no kids registered)'
    child_values = ', '.join(f"'{n}'" for n in kid_names) or '(none registered)'

    emails = list(emails or [])
    try:
        import calendar_alert as _cal_ann
        emails = _cal_ann.annotate_emails(emails, today_iso, children=children)
    except Exception as e:
        print(f'[oneshot] calendar-alert annotate skipped (non-fatal): {e}')

    email_blocks = []
    for i, em in enumerate(emails or [], 1):
        email_blocks.append(
            f"--- EMAIL {i} ---\n"
            f"From: {em.get('sender', '')}\n"
            f"Subject: {em.get('subject', '')}\n"
            f"Date: {em.get('date', '')}\n"
            f"Body:\n{od.trim_body(em.get('body', ''))}"
        )
    emails_block = '\n\n'.join(email_blocks) if email_blocks else '(no emails)'

    email = user_profile.get('email')
    if extra_rules is None:
        extra_rules = od._extra_prompt_rules(email)
    extra_rules = extra_rules or ''

    # Same conflicts schema rider as the current prompt, so the founder's
    # conflict heads-up keeps working under slim.
    schema_extra = ''
    try:
        import conflict_heads_up as _ch_schema
        if _ch_schema.enabled_for(email):
            schema_extra = ''',
  "conflicts": [
    {{"date": "YYYY-MM-DD", "time_window": str, "summary": str,
      "children": [str]}}
  ]'''
    except Exception:
        pass

    today_line, calendar_block = od._calendar_context(today_iso)
    cal_rule = od._calendar_writer_rule()

    return f"""You are a sharp family chief-of-staff reviewing this parent's inbox. \
{today_line} You work for {parent_first}. Kids on file:
{kids_block}
{calendar_block}
Read every email below and produce the daily briefing a capable human \
assistant would hand this parent: what is coming up for the kids, and what \
the parent needs to do. The summary must describe what is actually in the \
lists, not a shorter version of a longer inventory.

Return STRICT JSON, nothing else, exactly this shape:
{{
  "summary": "2-3 warm, concrete sentences about what is in the lists. If any event or action is dated today, name it. Never say the day is quiet, light, or clear, that nothing is on her plate, or that she should relax or enjoy the quiet when any to-do or coming-up row is in the lists",
  "events": [
    {{"title": str, "date": "YYYY-MM-DD or null", "time": "e.g. 3:30 PM or ''",
      "child": str, "location": str,
      "description": "one short bullet or empty",
      "source_subject": str, "source_email_num": 1,
      "source_quote": "5-12 words copied EXACTLY from that email"}}
  ],
  "action_items": [
    {{"task": str, "deadline": "YYYY-MM-DD or null", "child": str,
      "urgency": "low|medium|high", "source_subject": str, "source_email_num": 1,
      "source_quote": "5-12 words copied EXACTLY from that email",
      "description": "one short context bullet or empty"}}
  ]{schema_extra}
}}

{TWO_RULES_BLOCK}The rest of the rules:
1. "child" must be one of the registered names ({child_values}),
   'Family' (whole household only), or 'Unknown' — chosen by the two
   rules above. Unsure = Unknown, never Family. A school or
   organization in the title is enough; leave the kid blank.
2. What belongs: dated events for these kids (today, tomorrow, the next
   few weeks), an enrolled program's first and last day, medical, dental
   and therapy appointments for a registered kid (never a diagnosis,
   medication, or mental-health detail), dated homework (reply, RSVP,
   sign, pay, submit by a date) as an action WITH a deadline, and a short
   undated to-do list (usually 4-5) of real asks. A weekday briefing is
   usually under 15 rows.
3. What never belongs: marketing and promotions, receipts and
   order/shipping notices, social-media and app notifications, newsletter
   recap prose with no date and no ask, adult programming (worship
   services, High Holy Day registration and congregation admin, galas,
   fundraisers, adult education, ceremonies for other families' children),
   and civic/municipal notices — unless it names a registered kid or one
   of these kids' own programs (their religious school class, youth group,
   a class the kid attends, an invitation where the kid is the guest).
   Skip "if interested", optional, donate, and photo-gallery items.
4. Never invent a date. No date in the email = null — do not guess. Read
   every weekday off the CALENDAR strip, never compute one. Do not stamp
   one deadline onto every bullet from the same email. {cal_rule}
5. One entry per real-world event or task, even if several emails mention
   it — prefer the most recent, most complete version. An RSVP is a
   to-do, not a second calendar row. Never nest a to-do inside an event.
6. Titles are short headers that name the school, camp, or program
   ("Camp Birchwood: last day", not "Last day"), with one short context
   bullet in description. Never a bare subject line, never 'Fwd:'/'Re:',
   no trailing dates in titles.
7. Past events (before {today_iso}) are out unless there is still
   something to do.
8. "source_email_num" is the EMAIL number (1, 2, 3...) that item came
   from. "source_subject" is that email's subject line. "source_quote"
   is 5-12 words copied EXACTLY from that email's body -- it proves the
   "See email" link, so copy, never paraphrase.
9. Honor PREFERENCES exactly. Never re-include DISMISSED items. OPEN
   TO-DOS that are still true MUST appear in action_items. FUTURE STORED
   ITEMS are candidate facts — include one only if it is still true,
   still for these kids, and still a real upcoming date.
{extra_rules}
{remember_block}EMAILS ({len(email_blocks)} total, most recent window):

{emails_block}"""


VARIANTS = {
    'current': None,  # bench calls build_oneshot_prompt directly
    'rules_first': build_rules_first_prompt,
    'slim': build_slim_prompt,
    'kid_week': build_kid_week_prompt,
}
