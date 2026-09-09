"""Standalone extraction path for content a PARENT sent in herself — a texted
photo/note (SMS to the Twilio number) or a forward to save@dailynest.io.

WHY THIS FILE EXISTS (codebase-cleanup plan, item 2.1, 2026-09-09). Both SMS
and forward-in built a full `claude_parser.ClaudeParser` (a 12,000+ line
class written to scan and curate a whole Gmail inbox) just to run its ONE
`user_submitted=True` code path over a single synthetic email. This module
holds exactly that path, standing alone, so `forward_in.py` and
`sms_inbound.py` no longer need to import or construct the giant
`ClaudeParser` class at all when `SUBMITTED_EMAIL_STANDALONE_EXTRACTOR` is on.

THIS IS A PURE CODE MOVE, NOT A REWRITE. Every function/method body below is
copied verbatim (renamed/de-methodized only where needed to drop `self`) from
`claude_parser.py` on `origin/main` as of this change. Nothing here changes
prompt wording, changes a threshold, adds a feature, or "improves" anything —
see the PR description / commit message for the exact line-number citations
this was moved from. `SubmittedEmailExtractor` and `SubmittedEmailExtractor.
parse_emails()` behave, for a single user_submitted email, exactly like
`ClaudeParser(..., user_submitted=True).parse_emails([email])` does today
when `SMS_DEDICATED_EXTRACTION_PROMPT` is on (both flags must be on for the
new path to run at all — see `forward_in._default_parser`).

SCOPE — what was moved (matches the passes CLAUDE.md's `SMS_DEDICATED_
EXTRACTION_PROMPT` entry + this change's own investigation confirmed run
unconditionally, or are default-ON, on the user_submitted path today):
  - The dedicated extraction prompt + the one model call
    (`_build_user_submitted_prompt`, `_parse_user_submitted_batch`).
  - `parse_emails`'s per-item merge/stitch loop for the 4 kid-bearing keys
    (gmail_id / source_sender / source_subject_full / thread_id stamping,
    `stamp_attribution_provenance`) — this runs even for user_submitted
    content; it is NOT part of `run_post_extraction_pipeline`.
  - `run_post_extraction_pipeline`'s validator steps that are unconditional
    (or default-ON) for user_submitted: title-name / school / school-
    promotion / sender-history / activity routing; user-name guard; promo
    backstop; FAMILY_CATCH_ALL_DEMOTION (step 4a2, default ON, not gated on
    user_submitted in claude_parser.py either — demotes an unsure 'Family'
    label to 'Unknown' so it renders blank instead of asserting every kid);
    TEXT_DATE_AUTHORITY title-date correction (default ON); weekday sanity;
    last-name normalization; AVAILABILITY_DATE_SEMANTICS +
    COMMUNITY_NEWS_DEADLINE_GUARD backstops (both explicitly documented as
    applying to user_submitted too); DEADLINE_VS_OCCURRENCE_RULE's
    `demote_action_events` fail-direction guard (step 4z-bis, default OFF —
    the deterministic backstop behind `event_vs_task_rubric_sms()`'s prompt
    rule, moved so the SMS bench's `force_event_vs_task` A/B seam — a plain
    env-var override read at call time by `event_vs_task_rule_enabled()`,
    not a per-`ClaudeParser`-instance attribute, so no separate seam was
    needed on this class — actually reaches the standalone path too); the
    legal/ToS-boilerplate guard; past-date filtering (+
    `_last_past_dropped`); urgency recompute; the always-on parts of the
    "6c" attribution-rules pass (all-school reroute, camp routing, school
    routing, same-email bring/action twin dedup, S4b dated-to-do-as-event
    promotion, audience-fit veto, PILL_EVIDENCE_BAR stamping — including its
    LEDGER_KID_ATTRIBUTION `ledger_entries` fetch, gated on the same
    `LEDGER_ENABLED` + `LEDGER_KID_ATTRIBUTION` flag pair and fed from the
    same `db.get_ledger_entries_for_user()` call claude_parser.py uses, so a
    ledger-bound sender stamps `ledger_binding` evidence here too instead of
    silently downgrading to `inferred` — and moving marketing-flagged rows
    to the hidden sidecars); the out-of-season guard; structural-clue
    routing (ATTRIBUTION_CLUE_ROUTING, default OFF — moved because
    CLAUDE.md's original citation list named it, so ON must behave the same
    here); final dedup.
  - The undated-mint-invariant call (`UNDATED_ACTION_MINT_INVARIANT`,
    default OFF) — self-gating, so calling it is a harmless no-op OFF.

SCOPE — what was DELIBERATELY NOT moved (see PR description for the full
reasoning; flag this to a human before assuming these are irrelevant):
  - Every individually-flag-gated sub-pass inside "6c" that CLAUDE.md's own
    flag ledger documents as default OFF (shared-camp fan-out, camp-wide-
    kids expansion, collective-kids expansion, explicit-name attribution,
    grade-level attribution veto, source-attribution coherence, multi-date
    ordinal strip, relative-day normalization, content-quality title/body
    mismatch fix, theme-event synthesis, title-kid override, clue
    attribution, conditional-policy demotion, conditional-fineprint
    boilerplate, camp-tier stamp / camp-staff guard / camp-recap fold /
    group-scope / first-day-year-sanity / promotion-gate shadow telemetry).
    A configuration where any of these is flipped ON in prod will NOT be
    matched by this module until it is backported — this is exactly the
    kind of gap `SUBMITTED_EMAIL_STANDALONE_EXTRACTOR`'s sunset condition
    (an A/B on the SMS extraction bench with no output difference) exists
    to catch.
  - The deterministic camp/party recovery producers in
    `run_post_extraction_pipeline` (steps 0 / 0a2 / 0b–0f: party-invite
    event recovery, camp-guide recovery — which itself makes a live model
    call — camp transportation, camp date/deadline backstops, theme-day
    date snapping, first-session marking). These run unconditionally on
    user_submitted content in the current codebase too, but are large
    (well over a thousand lines combined, with their own model call) and
    tuned for a scanned whole-inbox camp guide/newsletter, not a single
    texted photo. Not moved — a real behavior gap if a parent commonly
    texts/forwards a party invite or camp guide. Flagged prominently in the
    PR description as a scope cut, not a discovery this file is hiding.
  - The `QUOTE_STRIP_DATE_GUARD` marker-stamp pass (default OFF). It never
    affects `_build_user_submitted_prompt` (which never strips quotes), and
    without the marker stamp, `_contain_kept_quote_attribution` would
    always no-op anyway, so it was left out entirely rather than moved as
    dead weight. If that flag is ever turned on, this module's user_
    submitted path stays byte-identical to today's OFF behavior while
    ClaudeParser's would change — noted as a known gap.
  - Everything scoped to `entities` / `kid_profile_signals` / `class_life`
    / `media_links` / `notable_announcements` / `recap_magazine_headline` /
    the conversational summary — `_parse_user_submitted_batch` never
    populates these keys, so every merge step for them is a no-op given an
    empty input; confirmed, not assumed.
  - The completeness second-pass, the grade-mismatch guard, per-kid grade
    refinement, camp-staff-content guard, and group-scope — all four are
    explicitly gated `not user_submitted` in `claude_parser.py` (true
    no-ops on this path) and so were not moved.
  - The promotion-gate shadow-read telemetry (step 9) — pure logging with
    no effect on the returned dict; skipped.

Interface contract (unchanged from ClaudeParser): `SubmittedEmailExtractor(
...).parse_emails([email])` returns a dict with exactly `events` /
`action_items` / `schedule_changes` / `items_to_bring` (lists of dicts,
same field names ClaudeParser produces), and after the call
`self._last_past_dropped` holds the count of items the past-date filter
dropped this run (read by `sms_inbound._parse_only`).
"""

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import llm_client
from time_utils import today_iso, local_now

# THE PROMOTION GATE lives in attribution_rules — same alias claude_parser.py
# uses, so the four consumers below read as one shared gate. Not duplicated:
# imported straight from the existing shared module.
import attribution_rules as _promotion_gate
from attribution_rules import (
    apply_attribution_rules,
    apply_audience_fit_veto,
    apply_camp_routing,
    apply_school_routing,
    family_label_is_really_unsure,
    stamp_attribution_evidence,
)
from family_filters import apply_legal_boilerplate_guard
from date_sanity import apply_out_of_season_guard
from todo_promotion import (
    demote_action_events,
    event_vs_task_rubric_sms,
    event_vs_task_rule_enabled,
    mint_undated_actionable,
    promote_dated_todos_to_events,
    strip_action_deadline,
)


# ============================================================================
# Module-level helpers moved verbatim from claude_parser.py. These are
# physically defined inside claude_parser.py itself (not re-exports of an
# external shared module), so per the move plan they are copied here rather
# than imported — claude_parser.py is updated in the same change to import
# `stamp_attribution_provenance` and `_extract_json_from_response` back from
# here, so there are never two diverging copies.
# ============================================================================

KID_BEARING_ITEM_KEYS = ('events', 'action_items', 'schedule_changes',
                         'items_to_bring')


def stamp_attribution_provenance(item):
    """Record, exactly once, what the MODEL itself said about attribution,
    BEFORE any default/normalisation/containment touches `child`.

    Moved verbatim from claude_parser.py:564. See that copy's docstring
    (still present there, now delegating to this function) for the full
    rationale — `_child_model_raw` is the only place the difference between
    "the model abstained" and "the model said nothing" survives.

    Fully fail-open: a non-dict is returned untouched and never raises."""
    if not isinstance(item, dict) or '_child_model_raw' in item:
        return item
    raw = item.get('child', item.get('child_name', None))
    item['_child_model_raw'] = '' if raw is None else str(raw).strip()
    return item


def _extract_json_from_response(text: str) -> dict:
    """Robustly pull a JSON object out of a model response that may not be
    pure JSON. Moved verbatim from claude_parser.py:4674 — see that copy's
    docstring (now delegating here) for the ordered fallback ladder this
    implements and the bench incident that shaped it."""
    text = (text or '').strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fence = re.search(r'```(?:json)?\s*\n?(.*?)```', text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            pass
    start, end = text.find('{'), text.rfind('}')
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    return {}


def _text_date_authority_enabled() -> bool:
    """TEXT_DATE_AUTHORITY. Default ON; 0/false/no/off kills. Moved verbatim
    from claude_parser.py:291 — see that copy for the founder anchor."""
    v = (os.environ.get('TEXT_DATE_AUTHORITY') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _family_catch_all_demotion_enabled() -> bool:
    """FAMILY_CATCH_ALL_DEMOTION. Default ON; set to 0/false/no/off to kill.
    Moved verbatim from claude_parser.py:468 — see that copy for the founder
    anchor (2026-07-26: 'we made a decision to leave the label blank if we
    weren't sure'). Not user_submitted-gated in claude_parser.py, so it is
    not gated here either."""
    v = (os.environ.get('FAMILY_CATCH_ALL_DEMOTION') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _title_date_contradiction(title, assigned_iso):
    """(corrected_iso, cue) when the title names an explicit calendar date
    that differs from assigned_iso, else (None, ''). Moved verbatim from
    claude_parser.py:380. Pure; never raises."""
    try:
        if not title or not assigned_iso:
            return (None, '')
        import date_resolver as _dr
        anchor = (assigned_iso or '')[:10]
        if _dr.names_a_date_range(title):
            return (None, '')
        if _dr.bare_hyphen_pair_without_month(title):
            return (None, '')
        if _dr.names_a_two_date_range(title):
            return (None, '')
        resolved, cue = _dr.resolve_reference(title, anchor)
        if resolved is None or cue not in ('md_name', 'md_num', 'iso'):
            return (None, '')
        if cue != 'iso':
            from datetime import date as _d
            a = _d.fromisoformat(anchor)
            best = None
            for yr in (a.year - 1, a.year, a.year + 1):
                try:
                    cand = _d(yr, resolved.month, resolved.day)
                except ValueError:
                    continue
                gap = abs((cand - a).days)
                if best is None or gap < best[0]:
                    best = (gap, cand)
            if best:
                resolved = best[1]
        if resolved.isoformat() == anchor:
            return (None, '')
        term = _dr.terminal_month_day(title, anchor)
        if term and (resolved.month, resolved.day) == term:
            return (None, '')
        sup = _dr.superseded_month_day(title, anchor)
        if sup and (resolved.month, resolved.day) == sup:
            return (None, '')
        return (resolved.isoformat(), cue)
    except Exception:
        return (None, '')


def _dedup_normalize_title(title: str) -> str:
    """Strategy-1 title normalization for _dedupe_events. Moved verbatim
    from claude_parser.py:315 (itself extracted to module level 2026-07-30
    so september_class_audit can reuse the exact comparator)."""
    t = (title or '').strip().lower()
    t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
    t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


_DEDUP_TITLE_STOPWORDS = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on',
                          'at', 'to', 'for', 'with', 'is'}


def _dedup_titles_similar(a: str, b: str) -> bool:
    """Strategy-1 similarity over titles already normalized by
    _dedup_normalize_title. Moved verbatim from claude_parser.py:333."""
    if a in b or b in a:
        return True
    wa = set(a.split()) - _DEDUP_TITLE_STOPWORDS
    wb = set(b.split()) - _DEDUP_TITLE_STOPWORDS
    if not wa or not wb:
        return False
    shorter = min(len(wa), len(wb))
    overlap = len(wa & wb)
    return overlap >= max(2, shorter * 0.6)


def _dedup_cross_date_guard_enabled() -> bool:
    """DEDUP_CROSS_DATE_GUARD, default OFF. Moved verbatim from
    claude_parser.py:349 — see that copy for the phase-in day-grid anchor."""
    from user_config import env_flag
    return env_flag('DEDUP_CROSS_DATE_GUARD', default_on=False)


def _phase_in_day_collapse_enabled() -> bool:
    """PHASE_IN_DAY_COLLAPSE, default OFF. Moved verbatim from
    claude_parser.py:1726."""
    from user_config import env_flag
    return env_flag('PHASE_IN_DAY_COLLAPSE', default_on=False)


def _sc_split_persistable_hidden(filtered, kept):
    """Cardinal-rule guard for FILTERED schedule changes. Moved verbatim
    from claude_parser.py:1478 — see that copy for the silent-delete class
    this exists to prevent."""
    from datetime import date as _sc_d
    today = _sc_d.today().strftime('%Y-%m-%d')
    to_hide = []
    for it in (filtered or []):
        d = (it.get('date') or '').strip()[:10]
        if d and d >= today:
            it.setdefault('title', (it.get('change') or '').strip())
            to_hide.append(it)
        else:
            it.pop('_filter_reason', None)
            kept.append(it)
    return to_hide


def _sc_marketing_hide_enabled() -> bool:
    """SC_MARKETING_HIDE, default OFF. Moved verbatim from
    claude_parser.py:1504."""
    from user_config import env_flag
    return env_flag('SC_MARKETING_HIDE', default_on=False)


def _sender_match_key(sender_raw: str) -> Dict[str, str]:
    """Break a sender header into matchable parts. Moved verbatim from
    claude_parser.py:4477."""
    s = (sender_raw or '').strip().lower()
    if not s:
        return {}
    email = ''
    m = re.search(r'<([^>]+)>', s)
    if m:
        email = m.group(1).strip()
    elif '@' in s:
        email = s.split()[-1].strip().strip('<>')
    domain = ''
    if email and '@' in email:
        domain = email.rsplit('@', 1)[-1].strip()
    return {'full': s, 'email': email, 'domain': domain}


def _sender_matches(historic_sender_lower: str, key: Dict[str, str]) -> bool:
    """Decide if a historic sender string matches today's sender key. Moved
    verbatim from claude_parser.py:4505."""
    if not historic_sender_lower:
        return False
    full = key.get('full') or ''
    email = key.get('email') or ''
    domain = key.get('domain') or ''
    if full and full == historic_sender_lower:
        return True
    if email and email in historic_sender_lower:
        return True
    if domain and ('@' + domain) in historic_sender_lower:
        return True
    return False


# Activity synonym clusters. Moved verbatim from claude_parser.py:4594.
ACTIVITY_SYNONYMS = {
    'ballet': {'dance', 'tap', 'jazz', 'modern dance', 'lyrical', 'contemporary dance'},
    'dance': {'ballet', 'tap', 'jazz', 'modern dance', 'lyrical', 'tumbling', 'dance class', 'dance recital', 'dance studio'},
    'tap': {'dance', 'ballet'},
    'jazz': {'dance', 'ballet'},
    'football': {'flag football'},
    'flag football': {'football'},
    'swim': {'swimming', 'swim lessons', 'swim team', 'swim meet'},
    'swimming': {'swim', 'swim lessons', 'swim team', 'swim meet'},
    'swim lessons': {'swim', 'swimming'},
    'baseball': {'t-ball', 'tball', 'little league'},
    't-ball': {'baseball', 'tball'},
    'tball': {'baseball', 't-ball'},
    'gymnastics': {'tumble', 'tumbling', 'gym class'},
    'tumbling': {'gymnastics', 'tumble'},
    'basketball': {'hoops'},
    'karate': {'martial arts', 'taekwondo', 'tae kwon do', 'tkd'},
    'taekwondo': {'martial arts', 'karate', 'tkd', 'tae kwon do'},
    'martial arts': {'karate', 'taekwondo', 'jiu jitsu', 'judo'},
    'piano': {'piano lessons'},
    'guitar': {'guitar lessons'},
    'violin': {'violin lessons', 'strings'},
    'lacrosse': {'lax'},
    'hockey': {'ice hockey', 'roller hockey'},
    'tennis': {'tennis lessons'},
    'cheerleading': {'cheer'},
    'cheer': {'cheerleading'},
}


def _sender_domain(sender: str) -> str:
    """Extract the bare email domain from a possibly-decorated sender
    string. Moved verbatim from claude_parser.py:4644."""
    s = (sender or '').lower().strip()
    if '@' in s:
        s = s.rsplit('@', 1)[1]
    s = s.lstrip('<').strip()
    m = re.match(r'[a-z0-9.\-]+', s)
    return m.group(0).rstrip('.') if m else ''


def _domain_in_denylist(sender: str, denylist) -> bool:
    """True iff the sender's domain IS a denylisted domain or a proper
    subdomain of one. Moved verbatim from claude_parser.py:4658."""
    dom = _sender_domain(sender)
    if not dom:
        return False
    for d in (denylist or ()):
        d = (d or '').lower().strip().lstrip('@').strip('.')
        if d and (dom == d or dom.endswith('.' + d)):
            return True
    return False


_STOPWORDS_TWIN = frozenset(
    'a an the for to of in on at with and or your our my his her their child '
    'kid please bring send pack wear dress remember camp school'.split())


def dedup_bring_action_twins(parsed_data) -> int:
    """SAME-EMAIL action/bring twin dedup. Moved verbatim from
    claude_parser.py:1320 — see that copy for the founder anchor
    (jpkafenbaum, 2026-07-18)."""
    try:
        actions = parsed_data.get('action_items') or []
        brings = parsed_data.get('items_to_bring') or []
        if not actions or not brings:
            return 0

        def _tokens(text):
            return {w for w in re.findall(r"[a-z0-9'-]+",
                                          (text or '').lower())
                    if w not in _STOPWORDS_TWIN}

        action_tokens_by_src = {}
        for a in actions:
            if not isinstance(a, dict):
                continue
            src = str(a.get('gmail_id') or a.get('source_email_id') or '')
            if src:
                action_tokens_by_src.setdefault(src, []).append(
                    _tokens(a.get('task')))
        kept, dropped = [], 0
        for b in brings:
            if not isinstance(b, dict):
                kept.append(b)
                continue
            src = str(b.get('gmail_id') or b.get('source_email_id') or '')
            btoks = _tokens(b.get('item'))
            if (src and len(btoks) >= 2
                    and any(btoks <= at
                            for at in action_tokens_by_src.get(src, []))):
                dropped += 1
                print(f"[twin-dedup] dropped bring twin "
                      f"{(b.get('item') or '')[:50]!r} (action carries it)")
                continue
            kept.append(b)
        if dropped:
            parsed_data['items_to_bring'] = kept
        return dropped
    except Exception as _e:
        print(f"[twin-dedup] skipped (non-fatal): {_e}")
        return 0


def _date_render_patterns(d):
    """Regex strings for the common human renderings of a date. Moved
    verbatim from claude_parser.py:2698."""
    mon_full = d.strftime('%B').lower()
    mon_abbr = d.strftime('%b').lower()
    day, mth, yr = d.day, d.month, d.year
    ordl = r'(?:st|nd|rd|th)?'
    return [
        rf'\b{mon_full}\s+0?{day}{ordl}(?!\d)',
        rf'\b{mon_abbr}\s+0?{day}{ordl}(?!\d)',
        rf'(?<!\d){day}{ordl}\s+{mon_full}\b',
        rf'(?<!\d){day}{ordl}\s+{mon_abbr}\b',
        rf'(?<!\d){mth}/{day}(?!\d)',
        rf'(?<!\d)0?{mth}/0?{day}(?:/\d{{2,4}})?(?!\d)',
        rf'(?<!\d){mth}-{day}(?!\d)',
        re.escape(f'{yr:04d}-{mth:02d}-{day:02d}'),
    ]


def _availability_date_semantics_enabled() -> bool:
    """AVAILABILITY_DATE_SEMANTICS, default OFF. Moved verbatim from
    claude_parser.py:768 — see that copy for the PUSD anchor."""
    from user_config import env_flag
    return env_flag('AVAILABILITY_DATE_SEMANTICS', default_on=False)


_AVAIL_FRAME_WINDOW = 80

_AVAILABILITY_FRAME_RE = re.compile(
    r'\b(?:opens?|opening|available|begins?|beginning|goes\s+live|go\s+live|'
    r'start(?:s|ing)?|sign[\s\-]?ups?\s+open|registration\s+opens?|'
    r'window\s+opens?|access(?:ible)?\s+(?:on|starting|from))\b',
    re.IGNORECASE)

_OBLIGATION_FRAME_RE = re.compile(
    r'\b(?:due|deadline|must\s+be\s+(?:submitted|returned|completed|received)|'
    r'submit(?:ted)?\s+by|return(?:ed)?\s+by|complete(?:d)?\s+by|'
    r'turn(?:ed)?\s+in\s+by|no\s+later\s+than|closes?|closing|ends?|'
    r'last\s+day\s+to|final\s+day|expires?|by\s+the\s+end\s+of'
    r'|expected\s+back|returned|return\s+(?:it|them|this|these|the|your|all)'
    r'|need(?:ed)?\s+(?:these|this|them|it)\s+(?:returned|back)'
    r'|bring\s+back|hand(?:ed)?\s+in)\b',
    re.IGNORECASE)

_ANY_DATE_RE = re.compile(
    r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
    r'jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|'
    r'dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?\b'
    r'|(?<!\d)\d{1,2}/\d{1,2}(?:/\d{2,4})?(?!\d)'
    r'|\b\d{4}-\d{2}-\d{2}\b',
    re.IGNORECASE)


def _avail_norm(text):
    """Moved verbatim from claude_parser.py:863."""
    t = (text or '').lower()
    t = re.sub(r'[​‌]', '', t)
    t = re.sub(r'\b(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.',
               r'\1', t)
    t = re.sub(r'\b([ap])\.m\.?', r'\1m', t)
    t = re.sub(r'[.;!?\n]+', '\n', t)
    return re.sub(r'[ \t]+', ' ', t)


def _clause_window(t, s, e):
    """Moved verbatim from claude_parser.py:878."""
    lo = t.rfind('\n', 0, s) + 1
    hi = t.find('\n', e)
    if hi == -1:
        hi = len(t)
    return max(lo, s - _AVAIL_FRAME_WINDOW), min(hi, e + _AVAIL_FRAME_WINDOW)


def _deadline_is_availability_only(deadline_iso, source_text):
    """Moved verbatim from claude_parser.py:888 — see that copy for the
    cross-date proximity bleed guards' rationale."""
    try:
        d = datetime.strptime((deadline_iso or '')[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return (False, '')
    t = _avail_norm(source_text)
    if not t:
        return (False, '')
    dspans = []
    for p in _date_render_patterns(d):
        for m in re.finditer(p, t):
            dspans.append((m.start(), m.end()))
    if not dspans:
        return (False, '')
    for s, e in dspans:
        lo, hi = _clause_window(t, s, e)
        w = t[lo:hi]
        if _OBLIGATION_FRAME_RE.search(w):
            return (False, '')
        if not _AVAILABILITY_FRAME_RE.search(w):
            return (False, '')
        for m in _ANY_DATE_RE.finditer(t, lo, hi):
            if not any(m.start() < de and ds < m.end() for ds, de in dspans):
                return (False, '')
    return (True, f'Available starting {d.strftime("%B")} {d.day}')


def apply_availability_deadline_guard(all_results, emails):
    """Layer-2 backstop for AVAILABILITY_DATE_SEMANTICS. Moved verbatim from
    claude_parser.py:939 — its own docstring notes it "Applies to
    user_submitted parses too — the SMS surface is where the class was
    caught." Fail-open; returns count changed."""
    try:
        by_gid = {e.get('id'): e for e in (emails or [])
                  if isinstance(e, dict) and e.get('id')}
        changed = 0
        for it in (all_results.get('action_items') or []):
            if not isinstance(it, dict):
                continue
            dl = str(it.get('deadline') or '').strip()
            if not dl:
                continue
            src = by_gid.get(it.get('gmail_id') or '')
            if not src:
                continue
            text = ((src.get('subject') or '') + '\n'
                    + (src.get('body') or src.get('snippet') or ''))
            only_avail, note = _deadline_is_availability_only(dl, text)
            if not only_avail:
                continue
            it['_availability_demoted_from'] = dl
            strip_action_deadline(it, reason='availability_window')
            have = (str(it.get('task') or '') + ' '
                    + str(it.get('description') or '')).lower()
            if note.lower() not in have:
                desc = str(it.get('description') or '').strip()
                it['description'] = ((desc.rstrip('.') + '. ') if desc
                                     else '') + note
                task = str(it.get('task') or '').rstrip()
                if task and 'available' not in task.lower():
                    it['task'] = f'{task} ({note[0].lower()}{note[1:]})'
            changed += 1
            print(f"[availability-guard] deadline {dl} is a window-open "
                  f"date, nulled: {str(it.get('task') or '')[:70]!r}")
        return changed
    except Exception as _e:
        print(f"[availability-guard] skipped (non-fatal): {_e}")
        return 0


def _community_news_deadline_guard_enabled() -> bool:
    """COMMUNITY_NEWS_DEADLINE_GUARD, default OFF. Moved verbatim from
    claude_parser.py:999 — see that copy for the Piedmont Exedra anchor."""
    from user_config import env_flag
    return env_flag('COMMUNITY_NEWS_DEADLINE_GUARD', default_on=False)


_SOFT_OPTIONAL_LANGUAGE_RE = re.compile(
    r'\bif\s+(?:\w+\s+){0,3}(?:is|are)\s+interested\b'
    r'|\bif\s+interested\b'
    r'|\bif\s+you\s+have\s+questions\b'
    r'|\bwant(?:s)?\s+to\s+enroll\s+(?:your|their)\s+child\b'
    r'|\bfor\s+(?:families|those|students|parents)\s+(?:who\s+are\s+)?interested\b',
    re.IGNORECASE)


def apply_community_news_deadline_guard(all_results, emails=None):
    """Layer-2 backstop for COMMUNITY_NEWS_DEADLINE_GUARD. Moved verbatim
    from claude_parser.py:1089. Content-only; applies to user_submitted
    parses too (no source-email dependency). Fail-open."""
    try:
        changed = 0
        for it in (all_results.get('action_items') or []):
            if not isinstance(it, dict):
                continue
            dl = str(it.get('deadline') or '').strip()
            if not dl:
                continue
            text = (str(it.get('task') or '') + ' '
                    + str(it.get('description') or ''))
            if not _SOFT_OPTIONAL_LANGUAGE_RE.search(text):
                continue
            it['_community_news_demoted_from'] = dl
            strip_action_deadline(it, reason='community_news_soft_language')
            changed += 1
            print(f"[community-news-guard] deadline {dl} nulled (soft/"
                  f"optional community-news language): "
                  f"{str(it.get('task') or '')[:70]!r}")
        return changed
    except Exception as _e:
        print(f"[community-news-guard] skipped (non-fatal): {_e}")
        return 0


class _BatchOverflow(Exception):
    """Raised when a model response hit max_tokens. Mirrors
    claude_parser._BatchOverflow (same class shape, separate instance —
    this module never imports claude_parser)."""


# ============================================================================
# SubmittedEmailExtractor — the class. Interface contract: `.parse_emails
# (emails)` -> {'events', 'action_items', 'schedule_changes',
# 'items_to_bring'}, and `._last_past_dropped` set after the call.
# ============================================================================

class SubmittedEmailExtractor:
    """Standalone extractor for one parent-submitted email (SMS/save@
    forward). See module docstring for exactly what this does and does not
    replicate from ClaudeParser's user_submitted path."""

    def __init__(self, model: str = "claude-sonnet-4-6", user_name: str = None,
                 priorities: List[str] = None, watch_keywords: List[str] = None,
                 skip_topics: List[str] = None, known_children=None,
                 user_id: str = None, db=None, timezone: str = None,
                 user_email: str = None, user_submitted: bool = True):
        # VENDOR FAILOVER — same client construction ClaudeParser.__init__
        # uses (claude_parser.py:4874-4875), so a live vendor switch
        # (ONESHOT_XAI_ENABLED) or an Anthropic outage affects this path
        # identically.
        self.client = llm_client.make_client(
            timeout=llm_client.client_timeout(120.0))
        self.model = model
        self.user_name = user_name
        self.priorities = priorities or []
        self.watch_keywords = watch_keywords or []
        self.skip_topics = skip_topics or []
        self.known_children = self._normalize_children(known_children or [])
        self.user_id = user_id
        self.user_email = user_email
        # Always True for this class in practice (only reachable via
        # forward_in._default_parser / sms_inbound._parse_only when
        # SUBMITTED_EMAIL_STANDALONE_EXTRACTOR is on, which only ever
        # builds this for user_submitted content); kept as a constructor
        # arg for interface parity with ClaudeParser, never read as a
        # branch here — there is no non-user_submitted code path in this
        # class to gate.
        self.user_submitted = bool(user_submitted)
        self.db = db
        self.timezone = timezone
        # TEST SEAM ONLY (replay clock) — mirrors ClaudeParser.as_of_date.
        # Never set outside a test harness; production is byte-identical.
        self.as_of_date = None
        self.batch_size = 10
        self._dropped_email_ids = []
        self._last_past_dropped = 0

    @staticmethod
    def _normalize_children(children) -> List[Dict]:
        """Moved verbatim from ClaudeParser._normalize_children."""
        normalized = []
        for c in children:
            if isinstance(c, str):
                normalized.append({'name': c})
            elif isinstance(c, dict) and c.get('name'):
                normalized.append(c)
        return normalized

    # -- clock helpers, moved verbatim from ClaudeParser -------------------

    def _prompt_today_iso(self, email_date: str = None) -> str:
        if email_date:
            return email_date
        if self.as_of_date:
            return self.as_of_date
        return today_iso(self.timezone)

    def _prompt_today_display(self) -> str:
        if self.as_of_date:
            try:
                return datetime.strptime(
                    self.as_of_date, '%Y-%m-%d').strftime('%A, %B %d, %Y')
            except (TypeError, ValueError):
                pass
        return local_now(self.timezone).strftime('%A, %B %d, %Y')

    def _pipeline_today(self) -> str:
        if self.as_of_date:
            return str(self.as_of_date)[:10]
        return today_iso(getattr(self, 'timezone', None))

    # -- the dedicated extraction prompt + one model call -------------------

    def _build_user_submitted_prompt(self, email: Dict) -> str:
        """De-methodized, verbatim copy of
        ClaudeParser._build_user_submitted_prompt (claude_parser.py:7495).
        Do not touch prompt wording — see that copy for the architecture
        review this prompt was built from."""
        today_iso_ = self._prompt_today_iso()
        today_display = self._prompt_today_display()
        body = (email.get('body') or email.get('snippet') or '').strip()
        kids = ', '.join(
            c.get('name', '') for c in (self.known_children or [])
            if c.get('name')) or 'unknown — use "Family" when unsure'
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
        return f"""TODAY'S DATE: {today_display} ({today_iso_})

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

    def _parse_user_submitted_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """De-methodized, verbatim copy of
        ClaudeParser._parse_user_submitted_batch (claude_parser.py:7589).
        ALWAYS a single item in practice (SMS and save@ forwards build a
        one-email batch). Uses the NEW caller tag 'submitted_email_
        extractor' (not 'parser_user_submitted') per the move spec, so this
        path's spend is separately visible in the claude_calls ledger
        during the A/B period."""
        email = emails[0] if emails else {}
        prompt = self._build_user_submitted_prompt(email)
        response = self.client.messages.create(
            model=self.model, max_tokens=2000,
            messages=[{"role": "user", "content": prompt}])
        try:
            from claude_usage import log as _log_claude
            _log_claude(response, caller='submitted_email_extractor',
                       model=self.model, user_id=getattr(self, 'user_id', None))
        except Exception:
            pass
        response_text = llm_client.response_text(response).strip()
        # Diagnostic-only side channel, mirrors claude_parser.py — read by
        # the SMS extraction bench, not by production callers.
        self._last_user_submitted_raw = {
            'stop_reason': getattr(response, 'stop_reason', None),
            'text': response_text[:1500],
        }
        if getattr(response, 'stop_reason', None) == 'max_tokens':
            raise _BatchOverflow()
        parsed = _extract_json_from_response(response_text)
        if not parsed:
            print(f"    [submitted-extractor] JSON extraction found "
                  f"nothing in a {len(response_text)}-char response")
            self._last_user_submitted_raw['parse_error'] = (
                'no JSON object found in response')
        return {k: (parsed.get(k) or []) for k in
                ('events', 'action_items', 'schedule_changes',
                 'items_to_bring')}

    def _parse_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """Single-email equivalent of ClaudeParser._parse_batch
        (claude_parser.py:7407), narrowed to what a one-email batch can
        actually hit: the overflow-on-a-single-email floor and the
        timeout-retry-once branch. The multi-email split-and-retry branches
        are unreachable here (this class is only ever called with one
        email) and were not copied. Exists mainly so the SMS extraction
        bench's raw-capture diagnostic (`parser._parse_batch([email])`)
        works the same way against either extractor."""
        try:
            return self._parse_user_submitted_batch(emails)
        except _BatchOverflow:
            ids = [em.get('id', '') for em in emails]
            self._dropped_email_ids.extend(ids)
            print(f"    [submitted-extractor] SINGLE_EMAIL_OVERFLOW "
                  f"max_tokens gmail_ids={ids}")
            return {k: [] for k in KID_BEARING_ITEM_KEYS}
        except Exception as _e:
            if not llm_client.is_timeout_error(_e):
                raise
            print("    [submitted-extractor] BATCH_TIMEOUT on a single "
                  "email — one retry before giving up")
            return self._parse_user_submitted_batch(emails)

    # -- validators moved verbatim from ClaudeParser (self. usages are
    #    unchanged; this class carries the same attributes ClaudeParser
    #    does for the fields these read: known_children, user_id, db,
    #    user_name, timezone, as_of_date) ------------------------------

    def _enforce_school_routing(self, items: List[Dict]) -> List[Dict]:
        if not self.known_children:
            return items
        kid_schools = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip().lower()
            school = (c.get('school') or '').strip().lower()
            if name and school:
                kid_schools[name] = school
        if not kid_schools:
            return items

        def school_tokens(school_name: str) -> set:
            tokens = set()
            words = [w.strip().lower() for w in school_name.replace('-', ' ').split()]
            for w in words:
                if w in ('school', 'academy', 'elementary', 'middle', 'high'):
                    continue
                if len(w) >= 4 or w.isdigit() or (len(w) >= 2 and any(ch.isdigit() for ch in w)):
                    tokens.add(w)
            significant = [w for w in words
                           if w and w not in ('school', 'academy', 'elementary',
                                              'middle', 'high', 'the', 'of', 'and')]
            if len(significant) >= 2:
                acronym = ''.join(w[0] for w in significant if w)
                if len(acronym) >= 2:
                    tokens.add(acronym)
            if not tokens:
                whole = school_name.lower().strip()
                if whole:
                    tokens.add(whole)
            return tokens

        all_kid_school_tokens = set()
        per_kid_tokens = {}
        for kid, school in kid_schools.items():
            toks = school_tokens(school)
            per_kid_tokens[kid] = toks
            all_kid_school_tokens.update(toks)

        same_school_siblings = {
            kid_lower: any(
                per_kid_tokens[kid_lower] & per_kid_tokens[other]
                for other in per_kid_tokens if other != kid_lower
            )
            for kid_lower in per_kid_tokens
        }

        kid_aliases_by_kid: Dict[str, set] = {}
        for child_dict in self.known_children:
            kid_name_lower = (child_dict.get('name') or '').strip().lower()
            if not kid_name_lower:
                continue
            aliases = {kid_name_lower}
            tokens = kid_name_lower.split()
            if tokens and tokens[0] != kid_name_lower:
                aliases.add(tokens[0])
            kws = child_dict.get('keywords') or ''
            if isinstance(kws, list):
                for k in kws:
                    if isinstance(k, str) and k.strip():
                        aliases.add(k.strip().lower())
            elif isinstance(kws, str) and kws:
                for k in kws.split(','):
                    alias = k.strip().lower()
                    if alias:
                        aliases.add(alias)
            kid_aliases_by_kid[kid_name_lower] = aliases

        kid_name_patterns: Dict[str, re.Pattern] = {
            kid_lower: re.compile(
                r'\b(' + '|'.join(re.escape(a) for a in aliases) + r')\b'
            )
            for kid_lower, aliases in kid_aliases_by_kid.items()
            if aliases
        }

        def _haystack_for(item):
            return ' '.join([
                str(item.get('source_subject', '') or ''),
                str(item.get('source_subject_full', '') or ''),
                str(item.get('source_sender', '') or ''),
                str(item.get('title', '') or ''),
                str(item.get('description', '') or ''),
            ]).lower()

        def _matching_kids(haystack):
            matches = []
            for kid, toks in per_kid_tokens.items():
                if any(t in haystack for t in toks):
                    matches.append(kid)
            return matches

        def _learned_school_for(item):
            if not (self.user_id and self.db):
                return None
            sender = item.get('source_sender') or ''
            if not sender:
                return None
            try:
                from sender_utils import extract_domain
                domain = extract_domain(sender)
            except Exception:
                return None
            if not domain:
                return None
            try:
                row = self.db.get_learned_sender(self.user_id, domain)
            except Exception:
                return None
            if not row:
                return None
            cls = row.get('classification') or ''
            if cls.startswith('school:') and (row.get('confidence') or 0) >= 1:
                return cls[len('school:'):].strip()
            return None

        def _maybe_learn_binding(item, school_name):
            if not (self.user_id and self.db and school_name):
                return
            sender = item.get('source_sender') or ''
            if not sender:
                return
            try:
                from sender_utils import extract_domain, is_school_like_domain, is_platform_domain
                domain = extract_domain(sender)
            except Exception:
                return
            if not domain or is_platform_domain(domain) or not is_school_like_domain(domain):
                return
            try:
                self.db.upsert_learned_sender(
                    self.user_id, domain, f'school:{school_name}',
                )
            except Exception as _e:
                print(f"[LearnedSenders] upsert failed: {_e}")

        kid_by_lower = {(c.get('name') or '').strip().lower(): c
                        for c in self.known_children if c.get('name')}

        kids_by_school = {}
        for c in self.known_children:
            sch = (c.get('school') or '').strip().lower()
            if sch:
                kids_by_school.setdefault(sch, []).append(c)

        registered_names_lower = set(kid_by_lower.keys())

        for item in items:
            child_field = 'child' if item.get('child') is not None else 'child_name'
            child = (item.get(child_field) or '').strip()
            child_lower = child.lower()
            if not child or child_lower in ('family', 'both', 'unknown', ''):
                continue

            learned_school = _learned_school_for(item)
            if learned_school:
                lsch = learned_school.strip().lower()
                kids_at_school = kids_by_school.get(lsch, [])
                if len(kids_at_school) == 1:
                    item[child_field] = kids_at_school[0].get('name') or item[child_field]
                elif len(kids_at_school) > 1:
                    item[child_field] = 'Family'
                continue

            if child_lower not in registered_names_lower:
                if _promotion_gate.value_is_fully_registered_kids(
                        child, registered_names_lower):
                    continue
                if not kid_schools:
                    continue
                haystack = _haystack_for(item)
                source_kids = _matching_kids(haystack)
                if len(source_kids) == 1:
                    target_kid_lower = source_kids[0]
                    target_kid = kid_by_lower.get(target_kid_lower, {})
                    target_name = target_kid.get('name') or target_kid_lower.title()
                    target_school = target_kid.get('school') or ''
                    item[child_field] = target_name
                    _maybe_learn_binding(item, target_school)
                elif len(source_kids) > 1:
                    item[child_field] = 'Family'
                continue

            if child_lower not in kid_schools:
                continue

            haystack = ' '.join([
                str(item.get('source_subject', '') or ''),
                str(item.get('source_subject_full', '') or ''),
                str(item.get('source_sender', '') or ''),
                str(item.get('title', '') or ''),
                str(item.get('description', '') or ''),
            ]).lower()

            this_kid_tokens = per_kid_tokens.get(child_lower, set())
            mentions_their_school = any(t in haystack for t in this_kid_tokens)
            if mentions_their_school:
                if same_school_siblings.get(child_lower, False):
                    kid_pattern = kid_name_patterns.get(child_lower)
                    if not (kid_pattern and kid_pattern.search(haystack)):
                        item[child_field] = 'Family'
                        item['_routing_source'] = 'school_ambiguous'
                        print(f"[Parser] school_ambiguous demote: "
                              f"'{(item.get('title') or item.get('task') or '')[:60]}' "
                              f"{child} -> Family (user={self.user_id})")
                        continue
                this_kid_school = kid_by_lower.get(child_lower, {}).get('school') or ''
                _maybe_learn_binding(item, this_kid_school)
                continue

            mentions_other_known_school = any(
                t in haystack for t in (all_kid_school_tokens - this_kid_tokens)
            )
            if mentions_other_known_school:
                item[child_field] = 'Family'
                continue

            sender = str(item.get('source_sender', '') or '').lower()
            sender_looks_school = any(s in sender for s in ('.org', '.edu', '.school', 'school.', 'school@'))
            haystack_school_signal = any(kw in haystack for kw in (
                'school', 'academy', 'elementary', 'newsletter', 'pta ', 'pto ',
                'principal', 'headmaster', 'parent association', 'parent meeting',
                'classroom', 'parent teacher',
            ))
            if (sender_looks_school or haystack_school_signal) and not mentions_their_school:
                item[child_field] = 'Family'

        return items

    def _enforce_weekday_sanity(self, items: List[Dict], date_field: str) -> List[Dict]:
        if not items:
            return items
        from datetime import datetime as _dt, timedelta as _td

        weekday_names = ['monday', 'tuesday', 'wednesday', 'thursday',
                          'friday', 'saturday', 'sunday']
        weekday_idx = {n: i for i, n in enumerate(weekday_names)}
        weekday_pattern = re.compile(
            r'\b(' + '|'.join(weekday_names) + r')\b', re.IGNORECASE
        )

        for it in items:
            d = (it.get(date_field) or '').strip()
            if not d:
                continue
            try:
                parsed_dt = _dt.strptime(d[:10], '%Y-%m-%d')
            except Exception:
                continue
            haystack = ' '.join([
                str(it.get('source_subject', '') or ''),
                str(it.get('source_subject_full', '') or ''),
                str(it.get('title', '') or ''),
                str(it.get('task', '') or ''),
            ])
            mentioned = set()
            for m in weekday_pattern.findall(haystack):
                mentioned.add(m.lower())
            if len(mentioned) != 1:
                continue
            target_name = next(iter(mentioned))
            target_idx = weekday_idx[target_name]
            if parsed_dt.weekday() == target_idx:
                continue

            today_dt = _dt.now().replace(hour=0, minute=0, second=0, microsecond=0)
            delta_back = (parsed_dt.weekday() - target_idx) % 7
            delta_fwd = (target_idx - parsed_dt.weekday()) % 7
            if delta_back <= delta_fwd and delta_back != 0:
                new_date = parsed_dt - _td(days=delta_back)
            elif delta_fwd != 0:
                new_date = parsed_dt + _td(days=delta_fwd)
            else:
                new_date = parsed_dt

            while new_date < today_dt:
                new_date = new_date + _td(days=7)

            time_suffix = ''
            if len(d) > 10 and (' ' in d or 'T' in d):
                time_suffix = d[10:]
            it[date_field] = new_date.strftime('%Y-%m-%d') + time_suffix
            it['_routing_source'] = 'weekday_sanity'
            it['low_confidence'] = True
            print(f"[submitted-extractor] weekday-sanity override: "
                  f"'{(it.get('title') or it.get('task') or '')[:60]}' "
                  f"{d[:10]} ({parsed_dt.strftime('%a')}) -> "
                  f"{it[date_field][:10]} ({target_name})")
        return items

    def _enforce_title_name_routing(self, items: List[Dict]) -> List[Dict]:
        if not self.known_children or not items:
            return items
        kid_names = [c.get('name') for c in self.known_children if c.get('name')]
        if not kid_names:
            return items
        kid_patterns = {
            n: re.compile(r'\b' + re.escape(n.lower()) + r'\b')
            for n in kid_names
        }

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current and current not in ('family', 'unknown', ''):
                continue
            if it.get('_routing_source') == 'school':
                continue
            if it.get('_recovered_from') == 'party_invite':
                continue
            haystack = ' '.join([
                str(it.get('title') or ''),
                str(it.get('task') or ''),
                str(it.get('item') or ''),
                str(it.get('change') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = [n for n, pat in kid_patterns.items() if pat.search(haystack)]
            if len(matches) == 1:
                it['child'] = matches[0]
                it['_routing_source'] = 'title_name'
        return items

    def _normalize_child_to_registered_kid(self, items: List[Dict]) -> List[Dict]:
        if not self.known_children or not items:
            return items

        registered = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            registered[name.lower()] = name
        if not registered:
            return items

        patterns = {
            low: re.compile(r'^' + re.escape(low) + r'\b', re.IGNORECASE)
            for low in registered
        }

        GENERIC = {'family', 'both', 'unknown', ''}

        for it in items:
            current = (it.get('child') or '').strip()
            current_lower = current.lower()
            if current_lower in GENERIC:
                continue
            if current_lower in registered:
                continue
            if _promotion_gate.value_is_fully_registered_kids(
                    current, registered):
                continue
            matches = [low for low, pat in patterns.items() if pat.match(current)]
            if len(matches) == 1:
                target = registered[matches[0]]
                print(f"[submitted-extractor] normalized child_name: "
                      f"{current!r} -> {target!r} (user={self.user_id})")
                it['child'] = target
            elif len(matches) > 1:
                print(f"[submitted-extractor] ambiguous child_name "
                      f"{current!r} matched multiple registered kids "
                      f"{matches} (user={self.user_id}) - leaving as-is")
        return items

    def _enforce_user_name_guard(self, items: List[Dict]) -> List[Dict]:
        if not self.user_name or not items:
            return items
        user_first = (self.user_name or '').strip().split()
        if not user_first:
            return items
        user_first_lower = user_first[0].lower()

        kid_names_lower = {(c.get('name') or '').strip().lower() for c in self.known_children}
        kid_aliases_lower = set()
        for c in self.known_children:
            kws = c.get('keywords') or ''
            if isinstance(kws, list):
                for k in kws:
                    if isinstance(k, str):
                        kid_aliases_lower.add(k.strip().lower())
            elif isinstance(kws, str) and kws:
                for k in kws.split(','):
                    kid_aliases_lower.add(k.strip().lower())

        if user_first_lower in kid_names_lower or user_first_lower in kid_aliases_lower:
            return items

        for it in items:
            child = (it.get('child') or '').strip().lower()
            if child == user_first_lower:
                if it.get('_routing_source') == 'school':
                    continue
                it['child'] = 'Family'
                it['_routing_source'] = 'user_name_guard'
                it['low_confidence'] = True
        return items

    def _enforce_school_promotion(self, items: List[Dict]) -> List[Dict]:
        if not self.known_children or not items:
            return items

        kid_schools = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            school = (c.get('school') or '').strip()
            if name and school:
                kid_schools[name] = school
        if not kid_schools:
            return items

        def school_tokens(school_name: str) -> set:
            tokens = set()
            words = [w.strip().lower() for w in school_name.replace('-', ' ').split()]
            for w in words:
                if w in ('school', 'academy', 'elementary', 'middle', 'high'):
                    continue
                if len(w) >= 4 or w.isdigit() or (len(w) >= 2 and any(ch.isdigit() for ch in w)):
                    tokens.add(w)
            significant = [w for w in words if w and w not in (
                'school', 'academy', 'elementary', 'middle', 'high', 'the', 'of', 'and'
            )]
            if len(significant) >= 2:
                acronym = ''.join(w[0] for w in significant if w)
                if len(acronym) >= 2:
                    tokens.add(acronym)
            if not tokens:
                whole = school_name.lower().strip()
                if whole:
                    tokens.add(whole)
            return tokens

        per_kid_tokens = {kid: school_tokens(s) for kid, s in kid_schools.items()}

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current and current not in ('family', 'unknown', ''):
                continue
            if it.get('_routing_source') in ('school', 'title_name'):
                continue
            haystack = ' '.join([
                str(it.get('source_subject', '') or ''),
                str(it.get('source_subject_full', '') or ''),
                str(it.get('source_sender', '') or ''),
                str(it.get('title', '') or ''),
                str(it.get('description', '') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = []
            for kid, tokens in per_kid_tokens.items():
                if any(t in haystack for t in tokens):
                    matches.append(kid)
            if len(matches) == 1:
                if _promotion_gate.promotion_withheld(it, 'school_promotion'):
                    continue
                it['child'] = matches[0]
                it['_routing_source'] = 'school_promotion'
                _promotion_gate.record_promotion('school_promotion')
            elif len(matches) > 1:
                try:
                    from attribution_rules import (
                        profile_signal_grade_scope_enabled as _psgs_enabled,
                        _grade_scope_token_rank, _grade_scope_pick,
                    )
                    if _psgs_enabled():
                        gs_text = ' '.join([
                            str(it.get('title', '') or ''),
                            str(it.get('description', '') or ''),
                            str(it.get('source_subject', '') or ''),
                            str(it.get('source_subject_full', '') or ''),
                        ])
                        gs_rank = _grade_scope_token_rank(None, gs_text)
                        if gs_rank is not None:
                            gs_pick = _grade_scope_pick(
                                matches, self.known_children, gs_rank)
                            if gs_pick and not _promotion_gate.promotion_withheld(
                                    it, 'school_promotion'):
                                it['child'] = gs_pick
                                it['_routing_source'] = 'school_promotion_grade_scope'
                                _promotion_gate.record_promotion(
                                    'school_promotion')
                except Exception as _gs_e:
                    print(f"[submitted-extractor] school-promotion grade "
                          f"scope failed open: {_gs_e}")
        return items

    def _enforce_sender_history_routing(self, items: List[Dict]) -> List[Dict]:
        if not items or not self.user_id or not self.db:
            return items

        registered_names_lower = {
            (c.get('name') or '').strip().lower()
            for c in (self.known_children or [])
        }
        registered_names_lower.discard('')
        if not registered_names_lower:
            return items

        if not hasattr(self, '_sender_history_rows'):
            try:
                self._sender_history_rows = self.db.get_sender_history_entities(
                    self.user_id, days=180
                ) or []
            except Exception as e:
                print(f"[submitted-extractor] sender history pull failed: {e}")
                self._sender_history_rows = []
            self._sender_history_cache = {}

        rows = self._sender_history_rows
        if not rows:
            return items
        cache = self._sender_history_cache

        from datetime import timedelta
        now = datetime.now()
        cutoff_90 = (now - timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')

        def aggregate(key: Dict, only_recent: bool) -> Dict[str, int]:
            dist: Dict[str, int] = {}
            for r in rows:
                hist_sender = (r.get('sender') or '').strip().lower()
                if not hist_sender:
                    continue
                if not _sender_matches(hist_sender, key):
                    continue
                last_seen = r.get('last_seen') or ''
                if only_recent and last_seen < cutoff_90:
                    continue
                kid = (r.get('child_name') or '').strip()
                if not kid or kid.lower() not in registered_names_lower:
                    continue
                dist[kid] = dist.get(kid, 0) + 1
            return dist

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current not in ('', 'family', 'unknown'):
                continue
            if it.get('_routing_source') in (
                'school', 'title_name', 'school_promotion'
            ):
                continue

            sender_raw = (it.get('source_sender') or '').strip()
            if not sender_raw:
                continue
            key = _sender_match_key(sender_raw)
            if not key:
                continue

            cache_key = (key.get('full'), key.get('email'), key.get('domain'))
            if cache_key in cache:
                distribution = cache[cache_key]
            else:
                distribution = aggregate(key, only_recent=True)
                if not distribution:
                    distribution = aggregate(key, only_recent=False)
                cache[cache_key] = distribution

            if not distribution:
                continue

            kids_with_entities = [k for k, v in distribution.items() if v >= 1]
            if len(kids_with_entities) != 1:
                continue
            kid = kids_with_entities[0]
            if distribution[kid] < 2:
                continue

            if _promotion_gate.promotion_withheld(it, 'sender_history'):
                continue
            it['child'] = kid
            it['_routing_source'] = 'sender_history'
            _promotion_gate.record_promotion('sender_history')
        return items

    def _enforce_activity_routing(self, items: List[Dict]) -> List[Dict]:
        if not self.known_children or not items:
            return items

        kid_activity_tokens = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            tokens = set()
            for field in ('activities', 'keywords'):
                val = c.get(field) or ''
                if isinstance(val, list):
                    for v in val:
                        if isinstance(v, str) and len(v.strip()) >= 3:
                            tokens.add(v.strip().lower())
                elif isinstance(val, str) and val:
                    for v in val.split(','):
                        v = v.strip().lower()
                        if len(v) >= 3:
                            tokens.add(v)
            expanded = set(tokens)
            for t in tokens:
                expanded.update(ACTIVITY_SYNONYMS.get(t, set()))
            tokens = expanded

            try:
                if self.user_id and self.db:
                    for et in ('person', 'place', 'activity'):
                        rows = self.db.list_entities_for_child(
                            self.user_id, name, entity_type=et, limit=10
                        ) or []
                        for r in rows:
                            ent_name = (r.get('name') or '').strip().lower()
                            if ent_name and len(ent_name) >= 3:
                                tokens.add(ent_name)
            except Exception as _e:
                print(f"[submitted-extractor] historical entity tokens "
                      f"fetch failed for {name}: {_e}")

            if tokens:
                kid_activity_tokens[name] = tokens

        if not kid_activity_tokens:
            return items

        registered_names_lower = {n.lower() for n in kid_activity_tokens.keys()}

        for it in items:
            current = (it.get('child') or '').strip()
            current_lower = current.lower()
            already_routed = it.get('_routing_source') in ('school',)
            if already_routed:
                continue
            if current and _promotion_gate.value_is_fully_registered_kids(
                    current, registered_names_lower):
                continue

            haystack = ' '.join([
                str(it.get('title') or ''),
                str(it.get('task') or ''),
                str(it.get('item') or ''),
                str(it.get('change') or ''),
                str(it.get('description') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = []
            for kid_name, tokens in kid_activity_tokens.items():
                if any(t in haystack for t in tokens):
                    matches.append(kid_name)

            if len(matches) == 1:
                if _promotion_gate.promotion_withheld(it, 'activity'):
                    continue
                it['child'] = matches[0]
                it['_routing_source'] = 'activity'
                _promotion_gate.record_promotion('activity')
            elif len(matches) > 1:
                it['child'] = 'Family'
                it['_routing_source'] = 'activity_ambiguous'
                it['low_confidence'] = True
        return items

    def _enforce_promo_backstop(self, items: List[Dict]) -> List[Dict]:
        if not items:
            return items
        try:
            from smart_scanner import SmartScanner
            denylist = set(SmartScanner.EXCLUDE_SENDER_DOMAINS or [])
        except Exception:
            return items
        if not denylist:
            return items

        kept = []
        for it in items:
            sender = (it.get('source_sender') or '').lower()
            if _domain_in_denylist(sender, denylist):
                print(f"[submitted-extractor] promo backstop dropped item "
                      f"from {sender!r}: "
                      f"{it.get('title') or it.get('task') or it.get('item') or it.get('change')!r}")
                continue
            kept.append(it)
        return kept

    @staticmethod
    def _keep_current_or_future(items, today, end_field='end_date'):
        kept = []
        for it in items:
            d = ((it.get('date') or '')[:10]).strip()
            e = ((it.get(end_field) or '')[:10]).strip()
            if (not d) or (d >= today) or (e and e >= today):
                kept.append(it)
        return kept

    def _filter_past_deadlines(self, items: List[Dict], deadline_field: str) -> List[Dict]:
        if not items:
            return items
        today_str = self._pipeline_today()
        kept = []
        for it in items:
            d = (it.get(deadline_field) or '').strip()
            if not d:
                kept.append(it)
                continue
            if d[:10] < today_str:
                continue
            kept.append(it)
        return kept

    def _recompute_urgency_from_deadline(self, items: List[Dict],
                                          deadline_field: str = 'deadline') -> List[Dict]:
        if not items:
            return items
        today_str = self._pipeline_today()
        for it in items:
            d = (it.get(deadline_field) or '').strip()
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

    def _dedupe_events(self, events: List[Dict],
                       emails: Optional[List[Dict]] = None) -> List[Dict]:
        from canonical_assembly import _same_event_title

        normalize = _dedup_normalize_title
        is_similar = _dedup_titles_similar

        today_str = today_iso(self.timezone)

        def days_from_today(date_str: str) -> int:
            d = (date_str or '')[:10]
            if not d:
                return -1
            try:
                a = datetime.strptime(d, '%Y-%m-%d')
                b = datetime.strptime(today_str, '%Y-%m-%d')
                return (a - b).days
            except ValueError:
                return -1

        _series_on = False
        if _phase_in_day_collapse_enabled():
            try:
                from group_scope import detect_day_grid_series
                _series_on = detect_day_grid_series(events) > 0
            except Exception as _ds_err:
                print(f"[submitted-extractor] day-grid series detect "
                      f"failed open: {_ds_err}")

        cross_date_guard_on = _dedup_cross_date_guard_enabled()
        _emails_by_id: Dict[str, Dict] = {}
        if cross_date_guard_on:
            for _em in (emails or []):
                _g = (_em.get('id') or _em.get('gmail_id')
                      or _em.get('source_email_id'))
                if _g:
                    _emails_by_id[_g] = _em

        def both_dates_grounded(src_gid: str, d1: str, d2: str) -> bool:
            try:
                em = _emails_by_id.get(src_gid)
                if not em:
                    return False
                from date_provenance import date_in_source, email_iso
                text = ((em.get('subject') or '') + '\n'
                        + (em.get('body') or em.get('snippet') or ''))
                miso = email_iso(em.get('date') or '')
                return (date_in_source(d1, miso, text)
                        and date_in_source(d2, miso, text))
            except Exception:
                return False

        unique = []
        for event in events:
            date = (event.get('date') or '')[:10]
            norm = normalize(event.get('title', ''))
            gid = event.get('gmail_id') or ''
            is_dup = False

            for i, existing in enumerate(unique):
                existing_date = (existing.get('date') or '')[:10]
                existing_norm = normalize(existing.get('title', ''))
                existing_gid = existing.get('gmail_id') or ''

                if _series_on and date == existing_date:
                    _sa = event.get('_day_grid_series')
                    _sb = existing.get('_day_grid_series')
                    if _sa and _sb and _sa == _sb:
                        try:
                            from group_scope import collapse_same_day_pair
                            _merged = collapse_same_day_pair(event, existing)
                        except Exception:
                            _merged = None
                        if _merged is not None:
                            unique[i] = _merged
                            is_dup = True
                            break
                        continue

                same_email_match = (
                    gid and existing_gid and gid == existing_gid
                    and is_similar(norm, existing_norm)
                )
                if (cross_date_guard_on and same_email_match
                        and date and existing_date
                        and date != existing_date
                        and both_dates_grounded(gid, date, existing_date)):
                    same_email_match = False

                same_date_match = (
                    date == existing_date and _same_event_title(event, existing)
                )

                if same_email_match or same_date_match:
                    keep_existing = days_from_today(existing_date) >= days_from_today(date)
                    if not keep_existing:
                        unique[i] = event
                    elif len(event.get('title', '')) > len(existing.get('title', '')):
                        unique[i] = {**event, 'date': existing.get('date'),
                                     'end_date': existing.get('end_date'),
                                     'all_day': existing.get('all_day')}
                    is_dup = True
                    break

            if not is_dup:
                unique.append(event)
        return unique

    def _dedupe_one_off_events_across_emails(self, events: List[Dict]) -> List[Dict]:
        def normalize(title: str) -> str:
            t = (title or '').strip().lower()
            t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
            t = re.sub(r"['']s\b", '', t)
            t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
            t = re.sub(r'[^\w\s]', ' ', t)
            t = re.sub(r'\s+', ' ', t).strip()
            return t

        def words(s: str) -> set:
            return set(s.split()) - {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}

        one_off_patterns = (
            'birthday party', 'bday party', 'birthday', 'bday',
            'baby shower', 'bridal shower', 'bachelorette', 'bachelor party',
            'wedding', 'engagement party', 'graduation party',
            'recital', 'first communion', 'bar mitzvah', 'bat mitzvah',
            'parent teacher conference', 'parent-teacher conference',
            'parent guardian teacher', 'guardian-teacher',
            'parent teacher conferences', 'parent-teacher conferences',
            'end of year party', 'last day of school',
        )

        def is_one_off(norm_title: str) -> bool:
            return any(p in norm_title for p in one_off_patterns)

        def days_from_today(date_str: str) -> int:
            d = (date_str or '')[:10]
            if not d:
                return -1
            try:
                today = today_iso(self.timezone)
                a = datetime.strptime(d, '%Y-%m-%d')
                b = datetime.strptime(today, '%Y-%m-%d')
                return (a - b).days
            except ValueError:
                return -1

        unique = []
        for event in events:
            norm = normalize(event.get('title', ''))
            if not is_one_off(norm):
                unique.append(event)
                continue

            wa = words(norm)
            replaced = False
            for i, existing in enumerate(unique):
                existing_norm = normalize(existing.get('title', ''))
                if not is_one_off(existing_norm):
                    continue
                wb = words(existing_norm)

                date_match = (
                    (event.get('date') or '')[:10]
                    and (event.get('date') or '')[:10] == (existing.get('date') or '')[:10]
                )
                kid_a = (event.get('child') or '').strip().lower()
                kid_b = (existing.get('child') or '').strip().lower()
                kid_match = (
                    not kid_a or not kid_b or kid_a == kid_b or
                    'family' in (kid_a, kid_b)
                )

                if date_match and kid_match:
                    new_detail = len(event.get('description') or '') * 10 + len(event.get('title') or '')
                    old_detail = len(existing.get('description') or '') * 10 + len(existing.get('title') or '')
                    if new_detail > old_detail:
                        unique[i] = event
                    replaced = True
                    break

                if not wa or not wb:
                    continue
                shorter = min(len(wa), len(wb))
                if len(wa & wb) >= max(2, shorter * 0.75):
                    new_days = days_from_today(event.get('date', ''))
                    old_days = days_from_today(existing.get('date', ''))
                    if new_days > old_days:
                        winner = dict(event)
                        if len(existing.get('title', '')) > len(event.get('title', '')):
                            winner['title'] = existing.get('title')
                        unique[i] = winner
                    replaced = True
                    break

            if not replaced:
                unique.append(event)
        return unique

    def _dedupe_actions_by_full_key(self, items: List[Dict],
                                     text_field: str) -> List[Dict]:
        if not items:
            return items
        try:
            from database import _normalize_event_title
        except Exception:
            return items
        seen = set()
        unique = []
        for it in items:
            text = it.get(text_field) or ''
            norm = _normalize_event_title(text)
            kid = (it.get('child') or 'Family').strip().lower()
            d = (it.get('deadline') or it.get('date_needed') or it.get('date') or '')[:10]
            key = (norm, kid, d)
            if key in seen:
                continue
            seen.add(key)
            unique.append(it)
        return unique

    def _enforce_structural_clue_routing(self, all_results: Dict) -> None:
        """Moved verbatim from ClaudeParser._enforce_structural_clue_routing
        (claude_parser.py:10755). Gated OFF by default (ATTRIBUTION_CLUE_
        ROUTING) at the call site in run_post_extraction_pipeline below."""
        _TEACHER_COMMON_NOUNS = {
            'park', 'field', 'berry', 'snow', 'day', 'hill', 'brook', 'lake',
            'green', 'rose', 'bell', 'reed', 'wood', 'woods', 'rivers', 'sky',
            'class', 'room', 'gold', 'stone', 'flowers', 'winter', 'summer',
        }
        from grade_utils import title_explicit_grade, resolve_grade_to_single_kid
        kids = self.known_children or []
        reg_lower = {(c.get('name') or '').strip().lower()
                     for c in kids if c.get('name')}
        if not reg_lower:
            return
        kid_grades = {}
        for c in kids:
            g = (c.get('current_grade') or '').strip()
            if not g and c.get('grade') not in (None, ''):
                g = str(c.get('grade')).strip()
            nm = (c.get('name') or '').strip()
            if g and nm:
                kid_grades[nm] = g

        t2k: Dict[str, set] = {}

        def _add_teacher(teacher, name):
            t = (teacher or '').strip().lower()
            if not t or not name:
                return
            sur = re.sub(r'^(mr|mrs|ms|mr\.|mrs\.|ms\.|dr|dr\.)\s+', '', t).strip()
            sur = sur.split()[-1] if sur else ''
            if len(sur) < 3 or sur in _TEACHER_COMMON_NOUNS:
                return
            t2k.setdefault(sur, set()).add(name)

        for c in kids:
            nm = (c.get('name') or '').strip()
            _add_teacher(c.get('class_identifier'), nm)
            if self.user_id and self.db:
                try:
                    prof = self.db.get_kid_profile(self.user_id, nm) or {}
                    _add_teacher(prof.get('current_teacher'), nm)
                except Exception:
                    pass
        teacher_pats = {
            sur: re.compile(r'\b(?:mr|mrs|ms|dr)\.?\s+' + re.escape(sur) + r'\b', re.I)
            for sur in t2k
        }

        for _key, _tf in (('events', 'title'), ('action_items', 'task'),
                          ('items_to_bring', 'item'), ('schedule_changes', 'change')):
            for it in (all_results.get(_key) or []):
                if not isinstance(it, dict):
                    continue
                if it.get('_recovered_from') == 'party_invite':
                    continue
                cur = (it.get('child') or '').strip()
                cur_l = cur.lower()
                is_generic = (not cur_l) or cur_l in ('family', 'unknown', 'both')

                if is_generic and teacher_pats:
                    hay = ' '.join([
                        str(it.get('source_subject') or ''),
                        str(it.get('source_subject_full') or ''),
                        str(it.get(_tf) or ''),
                        str(it.get('description') or ''),
                    ]).lower()
                    hit = set()
                    for sur, pat in teacher_pats.items():
                        if pat.search(hay):
                            hit |= t2k[sur]
                    if len(hit) == 1:
                        it['child'] = next(iter(hit))
                        it['_routing_source'] = 'teacher_signature'
                        continue

                if (not is_generic) and cur_l in reg_lower and kid_grades \
                        and it.get('_routing_source') not in ('title_name', 'school', 'teacher_signature'):
                    _title_txt = str(it.get(_tf) or '')
                    name_in_title = bool(re.search(
                        r'\b' + re.escape(cur_l) + r'\b', _title_txt.lower()))
                    if not name_in_title:
                        g = title_explicit_grade(_title_txt)
                        if g:
                            tgt = resolve_grade_to_single_kid(g, kid_grades)
                            if tgt and tgt.lower() != cur_l:
                                it['child'] = tgt
                                it['_routing_source'] = 'grade_proximity'

    # -- the post-extraction pipeline, narrowed to the passes that are
    #    unconditional (or default-ON) for user_submitted -------------------

    def run_post_extraction_pipeline(self, all_results, emails):
        """Narrowed, verbatim-per-step copy of ClaudeParser.
        run_post_extraction_pipeline (claude_parser.py:5420). See the
        module docstring's SCOPE section for exactly which steps are here
        and which were deliberately left out."""
        try:
            _promotion_gate.reset_promotion_gate_stats()
        except Exception as _pg_e:
            print(f"[promotion-gate] stats reset skipped (non-fatal): {_pg_e}")

        # 6b.2. Legal/ToS-boilerplate validator. Unconditional (no
        # user_submitted gate, no flag) in claude_parser.py.
        try:
            for _lb_key, _lb_kind, _lb_sidecar in (
                ('events', 'event', '_hidden_events'),
                ('action_items', 'action', '_hidden_actions'),
                ('items_to_bring', 'action', '_hidden_brings'),
                ('schedule_changes', 'schedule_change', '_hidden_events'),
            ):
                _lb_lst = all_results.get(_lb_key)
                if not (isinstance(_lb_lst, list) and _lb_lst):
                    continue
                _lb_kept, _lb_filtered = apply_legal_boilerplate_guard(
                    _lb_lst, item_kind=_lb_kind)
                if _lb_filtered:
                    if _lb_key == 'schedule_changes':
                        _lb_filtered = _sc_split_persistable_hidden(
                            _lb_filtered, _lb_kept)
                    all_results[_lb_key] = _lb_kept
                    all_results.setdefault(_lb_sidecar, []).extend(_lb_filtered)
                    if _lb_filtered:
                        print(f"[submitted-extractor] legal-boilerplate hid "
                              f"{len(_lb_filtered)} {_lb_key} row(s)")
        except Exception as e:
            print(f"[submitted-extractor] legal-boilerplate guard failed: {e}")

        # 1. School routing.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_school_routing(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] school routing failed for {k}: {e}")

        # 1a. Title-name routing.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_title_name_routing(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] title-name routing failed for {k}: {e}")

        # 1b. School promotion.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_school_promotion(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] school promotion failed for {k}: {e}")

        # 1c. Sender history routing.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_sender_history_routing(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] sender history routing failed for {k}: {e}")

        # 2. Activity routing.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_activity_routing(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] activity routing failed for {k}: {e}")

        # 3. User-name guard.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_user_name_guard(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] user-name guard failed for {k}: {e}")

        # 4. Promo backstop.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_promo_backstop(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] promo backstop failed for {k}: {e}")

        # 4a2. FAMILY-AS-CATCH-ALL demotion. Demotes a 'Family' label that is
        # really the model's uncertainty to 'Unknown', where the existing
        # blank-attribution rule renders it with no pill. Moved verbatim
        # from claude_parser.py:5730 (step 4a2) — not gated on
        # user_submitted there, so not gated here either. Only ever moves a
        # claim toward silence; never invents a kid.
        if _family_catch_all_demotion_enabled():
            try:
                _n_kids = len([c for c in (self.known_children or []) if c])
                for k in ('events', 'action_items', 'schedule_changes',
                          'items_to_bring'):
                    for it in (all_results.get(k) or []):
                        if not isinstance(it, dict):
                            continue
                        fld = ('child' if ('child' in it
                                           and 'child_name' not in it)
                               else 'child_name')
                        if (it.get(fld) or '').strip().lower() != 'family':
                            continue
                        title = (it.get('title') or it.get('task')
                                 or it.get('change') or it.get('item') or '')
                        if family_label_is_really_unsure(
                                title, it.get('description') or '', _n_kids):
                            it[fld] = 'Unknown'
                            it['_routing_source'] = 'family_catch_all_demoted'
            except Exception as e:
                print(f"[submitted-extractor] family catch-all demotion "
                      f"failed: {e}")

        # 4a3. TEXT DATE AUTHORITY. Default ON (not default OFF like most
        # flags here) — see _text_date_authority_enabled.
        if _text_date_authority_enabled():
            try:
                for k, dfield in (('events', 'date'),
                                  ('action_items', 'deadline'),
                                  ('schedule_changes', 'date'),
                                  ('items_to_bring', 'deadline')):
                    for it in (all_results.get(k) or []):
                        if not isinstance(it, dict):
                            continue
                        assigned = (it.get(dfield) or '')[:10]
                        text = (it.get('title') or it.get('task')
                                or it.get('change') or it.get('item') or '')
                        fixed, cue = _title_date_contradiction(text, assigned)
                        if fixed:
                            it[dfield] = fixed
                            it['_date_corrected_from'] = assigned
                            it['_date_authority'] = f'title_{cue}'
                            print(f"[submitted-extractor] title-date "
                                  f"authority: {assigned} -> {fixed} "
                                  f"({cue}) for {text[:60]!r}")
            except Exception as e:
                print(f"[submitted-extractor] title date authority failed: {e}")

        # 4b. Weekday-date sanity check.
        try:
            all_results['events'] = self._enforce_weekday_sanity(all_results['events'], 'date')
            all_results['action_items'] = self._enforce_weekday_sanity(all_results['action_items'], 'deadline')
            all_results['items_to_bring'] = self._enforce_weekday_sanity(all_results['items_to_bring'], 'date_needed')
            all_results['schedule_changes'] = self._enforce_weekday_sanity(all_results['schedule_changes'], 'date')
        except Exception as e:
            print(f"[submitted-extractor] weekday sanity failed: {e}")

        # 4c. Last-name normalization.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._normalize_child_to_registered_kid(all_results[k])
            except Exception as e:
                print(f"[submitted-extractor] child-name normalization failed for {k}: {e}")

        # 4z. AVAILABILITY-DATE backstop. Explicitly documented as applying
        # to user_submitted parses too.
        try:
            if _availability_date_semantics_enabled():
                _av = apply_availability_deadline_guard(all_results, emails)
                if _av:
                    print(f"[submitted-extractor] availability guard "
                          f"nulled {_av} window-open deadline(s)")
        except Exception as _av_e:
            print(f"[submitted-extractor] availability guard skipped "
                  f"(non-fatal): {_av_e}")

        # 4z-bis-news. COMMUNITY-NEWS backstop. Same — applies to
        # user_submitted parses too.
        try:
            if _community_news_deadline_guard_enabled():
                _cn = apply_community_news_deadline_guard(all_results, emails)
                if _cn:
                    print(f"[submitted-extractor] community-news guard "
                          f"nulled {_cn} soft-language deadline(s)")
        except Exception as _cn_e:
            print(f"[submitted-extractor] community-news guard skipped "
                  f"(non-fatal): {_cn_e}")

        # 4z-bis. FAIL-DIRECTION GUARD for the deadline-vs-occurrence rule
        # (DEADLINE_VS_OCCURRENCE_RULE, default OFF -> no-op). Moves any
        # EVENT that plainly carries a parent action (leading imperative
        # verb) back into action_items. ONE-DIRECTIONAL: event -> action
        # item only. Moved verbatim from claude_parser.py:5848 — runs
        # BEFORE the past-date filter and the urgency recompute, same as
        # there, so a demoted row is filtered/graded as the action item it
        # now is. This is the deterministic backstop the dedicated SMS
        # prompt's event_vs_task_rubric_sms() rule text alone cannot
        # guarantee; the bench's force_event_vs_task seam (an env-var
        # override, not a per-instance attribute) reaches this the same
        # way it reaches claude_parser.py. Fail-open.
        try:
            if event_vs_task_rule_enabled():
                _dm = demote_action_events(all_results)
                if _dm:
                    print(f"[submitted-extractor] event/task guard demoted "
                          f"{_dm} event(s) carrying a parent action")
        except Exception as _dm_e:
            print(f"[submitted-extractor] event/task guard skipped "
                  f"(non-fatal): {_dm_e}")

        # 5. Filter past deadlines/dates (today and future only).
        today = self._pipeline_today()
        _before_past_filter = sum(
            len(all_results.get(k) or [])
            for k in ('events', 'schedule_changes', 'action_items',
                      'items_to_bring'))
        all_results['events'] = self._keep_current_or_future(
            all_results['events'], today
        )
        all_results['schedule_changes'] = self._keep_current_or_future(
            all_results['schedule_changes'], today
        )
        all_results['action_items'] = self._filter_past_deadlines(
            all_results['action_items'], 'deadline'
        )
        all_results['items_to_bring'] = self._filter_past_deadlines(
            all_results['items_to_bring'], 'date_needed'
        )
        # _last_past_dropped: read by sms_inbound._parse_only via
        # getattr(parser, '_last_past_dropped', 0).
        self._last_past_dropped = max(
            0,
            _before_past_filter - sum(
                len(all_results.get(k) or [])
                for k in ('events', 'schedule_changes', 'action_items',
                          'items_to_bring')))

        # 6. Recompute urgency from deadline distance.
        try:
            all_results['action_items'] = self._recompute_urgency_from_deadline(
                all_results['action_items'], deadline_field='deadline'
            )
            all_results['items_to_bring'] = self._recompute_urgency_from_deadline(
                all_results['items_to_bring'], deadline_field='date_needed'
            )
        except Exception as e:
            print(f"[submitted-extractor] urgency recompute failed: {e}")

        # 6c (narrowed). All-school routing + camp/school routing +
        # audience-fit veto + same-email twin dedup + S4b to-do promotion +
        # pill-evidence-bar stamping + marketing-flagged sidecar move — the
        # parts of ClaudeParser's much larger 6c block that are NOT gated
        # behind their own default-OFF flag. See module docstring SCOPE.
        try:
            _KID_KEEP_ALL_USERS = True  # matches claude_parser.py's ramp

            def _ev_sender(it):
                return it.get('source_sender') or it.get('source_email_sender')

            ev_rerouted, ev_marketing = apply_attribution_rules(
                all_results['events'], 'event',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_KID_KEEP_ALL_USERS,
            )
            ac_rerouted, ac_marketing = apply_attribution_rules(
                all_results['action_items'], 'action',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_KID_KEEP_ALL_USERS,
            )
            br_rerouted, br_marketing = apply_attribution_rules(
                all_results['items_to_bring'], 'bring',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_KID_KEEP_ALL_USERS,
            )
            sc_rerouted, _sc_marketing = apply_attribution_rules(
                all_results.get('schedule_changes') or [], 'schedule_change',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                apply_marketing=_sc_marketing_hide_enabled(),
                single_kid_school_keep=_KID_KEEP_ALL_USERS,
            )
            if ev_rerouted or ac_rerouted or br_rerouted or sc_rerouted or ev_marketing or ac_marketing or br_marketing:
                print(
                    f"[submitted-extractor] attribution rules: "
                    f"all_school rerouted={ev_rerouted + ac_rerouted + br_rerouted + sc_rerouted}, "
                    f"marketing flagged={ev_marketing + ac_marketing + br_marketing}"
                )

            try:
                camp_routed = (
                    apply_camp_routing(all_results.get('events') or [], self.known_children or [])
                    + apply_camp_routing(all_results.get('action_items') or [], self.known_children or [])
                    + apply_camp_routing(all_results.get('schedule_changes') or [], self.known_children or [])
                )
                if camp_routed:
                    print(f"[submitted-extractor] camp routing: "
                          f"{camp_routed} item(s) routed to a kid by Camp field")
            except Exception as _camp_e:
                print(f"[submitted-extractor] camp routing skipped "
                      f"(non-fatal): {_camp_e}")

            try:
                school_routed = (
                    apply_school_routing(all_results.get('events') or [], self.known_children or [])
                    + apply_school_routing(all_results.get('action_items') or [], self.known_children or [])
                    + apply_school_routing(all_results.get('schedule_changes') or [], self.known_children or [])
                )
                if school_routed:
                    print(f"[submitted-extractor] school routing: "
                          f"{school_routed} item(s) routed to a kid by school name")
            except Exception as _school_e:
                print(f"[submitted-extractor] school routing skipped "
                      f"(non-fatal): {_school_e}")

            try:
                _af_lookup = {}
                for _e in (emails or []):
                    _gid = str(_e.get('id') or '')
                    if _gid:
                        _af_lookup[_gid] = {
                            'subject': _e.get('subject') or '',
                            'body': (_e.get('body') or _e.get('snippet') or ''),
                        }
                _af_blanked, _af_details = apply_audience_fit_veto(
                    all_results, self.known_children or [],
                    source_lookup=_af_lookup,
                    user_label=(self.user_email or self.user_id or ''))
                if _af_blanked:
                    print(f"[audience-fit] {_af_blanked} unevidenced kid "
                          f"pill(s) blanked (audience contradiction)")
            except Exception as _af_e:
                print(f"[audience-fit] veto skipped (non-fatal): {_af_e}")

            try:
                _tw = dedup_bring_action_twins(all_results)
                if _tw:
                    print(f"[submitted-extractor] twin-dedup: {_tw} "
                          f"bring twin(s) dropped")
            except Exception as _tw_e:
                print(f"[submitted-extractor] twin-dedup skipped "
                      f"(non-fatal): {_tw_e}")

            try:
                promoted = promote_dated_todos_to_events(
                    all_results, user_email=self.user_email)
                if promoted:
                    print(f"[submitted-extractor] to-do promotion: "
                          f"{promoted} dated to-do(s) surfaced as events")
            except Exception as _promo_e:
                print(f"[submitted-extractor] to-do promotion skipped "
                      f"(non-fatal): {_promo_e}")

            try:
                _ev_lookup = {}
                for _e in (emails or []):
                    _gid = str(_e.get('id') or '')
                    if _gid:
                        _ev_lookup[_gid] = {
                            'subject': _e.get('subject') or '',
                            'body': (_e.get('body') or _e.get('snippet') or ''),
                        }
                _ev_bindings = {}
                try:
                    if self.db and self.user_id and hasattr(
                            self.db, 'get_user_corrected_bindings'):
                        _ev_bindings = self.db.get_user_corrected_bindings(
                            self.user_id) or {}
                except Exception as _bind_e:
                    print(f"[evidence-bar] binding fetch skipped "
                          f"(non-fatal): {_bind_e}")
                # RELATIONSHIP LEDGER consumer 2 (LEDGER_KID_ATTRIBUTION,
                # default OFF): pass the household's ledger entries so a
                # kid bound to this email's org in family_ledger stamps
                # 'ledger_binding' (above 'inferred') instead of reading
                # as a sender-prior guess. No entries passed = byte-
                # identical classification. Moved verbatim from
                # claude_parser.py:6637 — same flag pair, same fetch, same
                # fail-open. LEDGER_KID_ATTRIBUTION is active-development
                # territory (Letter Ledger feature); keep this in sync with
                # the claude_parser.py copy rather than letting it drift.
                _ev_ledger = None
                try:
                    def _lk_on(name):
                        return (os.environ.get(name) or '').strip().lower() \
                            in ('1', 'true', 'yes', 'on')
                    if (_lk_on('LEDGER_ENABLED')
                            and _lk_on('LEDGER_KID_ATTRIBUTION')
                            and self.db and self.user_id and hasattr(
                                self.db, 'get_ledger_entries_for_user')):
                        _ev_ledger = self.db.get_ledger_entries_for_user(
                            self.user_id) or None
                except Exception as _fl_e:
                    print(f"[evidence-bar] ledger fetch skipped "
                          f"(non-fatal): {_fl_e}")
                _ev_tally = stamp_attribution_evidence(
                    all_results, self.known_children or [],
                    source_lookup=_ev_lookup, user_bindings=_ev_bindings,
                    ledger_entries=_ev_ledger)
                if _ev_tally:
                    print(f"[evidence-bar] stamped: {_ev_tally}")
            except Exception as _ev_e:
                print(f"[evidence-bar] stamping skipped (non-fatal): {_ev_e}")

            # Marketing-flagged items move to the hidden sidecars.
            for key, dst in (
                ('events', '_hidden_events'),
                ('action_items', '_hidden_actions'),
                ('items_to_bring', '_hidden_brings'),
                ('schedule_changes', '_hidden_events'),
            ):
                kept = []
                hidden = []
                for it in (all_results.get(key) or []):
                    if it.get('_filter_reason') == 'marketing_sender':
                        hidden.append(it)
                    else:
                        kept.append(it)
                if key == 'schedule_changes' and hidden:
                    hidden = _sc_split_persistable_hidden(hidden, kept)
                if hidden:
                    all_results.setdefault(dst, []).extend(hidden)
                all_results[key] = kept
        except Exception as e:
            print(f"[submitted-extractor] attribution rules pass failed: {e}")

        # 6f. Structural-clue routing. Gated OFF by default
        # (ATTRIBUTION_CLUE_ROUTING); read at call time.
        try:
            if os.environ.get('ATTRIBUTION_CLUE_ROUTING', '').strip().lower() in ('1', 'true', 'yes', 'on'):
                self._enforce_structural_clue_routing(all_results)
        except Exception as e:
            print(f"[submitted-extractor] structural-clue routing (6f) "
                  f"failed: {e}")

        # 6e. Out-of-season guard. Unconditional (no flag) in
        # claude_parser.py.
        try:
            from date_sanity import apply_out_of_season_guard as _oos_guard
            _kept_ev, _oos = _oos_guard(
                all_results.get('events'), date_field='date', item_kind='event')
            all_results['events'] = _kept_ev
            if _oos:
                all_results.setdefault('_hidden_events', []).extend(_oos)
        except Exception as e:
            print(f"[submitted-extractor] out-of-season guard (6e) failed: {e}")

        # 7. Dedup AFTER routing.
        all_results['events'] = self._dedupe_events(all_results['events'], emails)
        all_results['events'] = self._dedupe_one_off_events_across_emails(all_results['events'])
        all_results['action_items'] = self._dedupe_actions_by_full_key(all_results['action_items'], 'task')
        all_results['schedule_changes'] = self._dedupe_actions_by_full_key(all_results['schedule_changes'], 'change')
        all_results['items_to_bring'] = self._dedupe_actions_by_full_key(all_results['items_to_bring'], 'item')

        # 8. THE UNDATED-MINT INVARIANT. Self-gating (mint_undated_actionable
        # reads its own flag internally), default OFF -> calling it here is
        # a harmless no-op OFF, matching claude_parser.py exactly.
        try:
            _stamped = 0
            for _it in (all_results.get('action_items') or []):
                if mint_undated_actionable(_it):
                    _stamped += 1
            if _stamped:
                print(f"[submitted-extractor] undated-mint invariant (8): "
                      f"stamped parent_actionable=1 on {_stamped} undated "
                      f"to-do(s) that carried no decision")
        except Exception as e:
            print(f"[submitted-extractor] undated-mint invariant (8) "
                  f"skipped: {e}")

        return all_results

    # -- top-level entry point ----------------------------------------------

    def parse_emails(self, emails: List[Dict]) -> Dict[str, Any]:
        """Interface-contract entry point. Mirrors ClaudeParser.parse_emails
        for the user_submitted path: builds the batch (always one email in
        practice), stitches source metadata onto the 4 kid-bearing keys
        exactly like the shared merge loop in claude_parser.py's
        parse_emails does, then runs the narrowed post-extraction pipeline.
        Returns exactly {'events', 'action_items', 'schedule_changes',
        'items_to_bring'}."""
        empty = {k: [] for k in KID_BEARING_ITEM_KEYS}
        if not emails:
            self._last_past_dropped = 0
            return empty

        self._dropped_email_ids = []
        all_results = {k: [] for k in KID_BEARING_ITEM_KEYS}

        # Always a single batch in practice — both callers hand this
        # exactly one email. Looping mirrors parse_emails' shape for
        # interface parity, in case a caller ever hands more than one.
        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            try:
                batch_result = self._parse_batch(batch)
                for key in KID_BEARING_ITEM_KEYS:
                    for item in batch_result.get(key, []):
                        stamp_attribution_provenance(item)
                        email_num = item.get('source_email_num')
                        try:
                            email_num = int(email_num)
                        except (TypeError, ValueError):
                            email_num = None

                        source_email = None
                        if email_num and 1 <= email_num <= len(batch):
                            source_email = batch[email_num - 1]
                        elif len(batch) == 1:
                            source_email = batch[0]
                        else:
                            subject = (item.get('source_subject', '') or '').lower()
                            if subject:
                                for email in batch:
                                    if subject in (email.get('subject', '') or '').lower():
                                        source_email = email
                                        break
                        if not source_email and batch:
                            hint_sender = (item.get('source_sender', '') or '').lower()
                            hint_domain = ''
                            if '@' in hint_sender:
                                hint_domain = hint_sender.split('@', 1)[1].rstrip('>').strip().split()[0] if '@' in hint_sender else ''
                            if hint_domain:
                                for email in batch:
                                    sender = (email.get('sender', '') or '').lower()
                                    if hint_domain in sender:
                                        source_email = email
                                        break
                            if not source_email:
                                try:
                                    source_email = max(
                                        batch,
                                        key=lambda e: (e.get('date') or e.get('internal_date') or ''),
                                    )
                                except Exception:
                                    source_email = batch[0]

                        if source_email:
                            item['gmail_id'] = source_email.get('id', '')
                            item['source_sender'] = source_email.get('sender', '')
                            item['source_subject_full'] = source_email.get('subject', '')
                            item['thread_id'] = source_email.get('threadId', '')
                        else:
                            item['gmail_id'] = ''
                            item['source_sender'] = ''
                            item['source_subject_full'] = ''
                            item['thread_id'] = ''

                all_results['events'].extend(batch_result.get('events', []))
                all_results['action_items'].extend(batch_result.get('action_items', []))
                all_results['schedule_changes'].extend(batch_result.get('schedule_changes', []))
                all_results['items_to_bring'].extend(batch_result.get('items_to_bring', []))
            except Exception as e:
                ids = [em.get('id', '') for em in batch]
                self._dropped_email_ids.extend(ids)
                print(f"  [submitted-extractor] ERROR DROPPED_BATCH "
                      f"({len(batch)} emails) gmail_ids={ids} "
                      f"exc={type(e).__name__}: {e}")
                continue

        all_results = self.run_post_extraction_pipeline(all_results, emails)
        return {k: (all_results.get(k) or []) for k in KID_BEARING_ITEM_KEYS}
