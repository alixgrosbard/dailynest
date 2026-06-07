"""Learned marketing-sender suppression — the automatic, base-wide replacement
for the hand-edited attribution_rules._MARKETING_DOMAINS list.

Pipeline (run nightly by /admin/marketing-learn/run):
  aggregate per-sender stats across ALL users
    -> INTERLOCK   (never a sender any user has a kid/school/camp tie to)
    -> candidate pre-filter (Family-only + a cheap noise corroborator)   [approach A]
    -> AI double-check (per candidate; "clearly marketing? bias to KEEP")
    -> write confirmed -> learned_marketing_senders (status='active')

This module holds the PURE, testable pieces: candidate computation and the AI
double-check (with an injectable client). Aggregation (DB) and orchestration live
in web_server.py; storage in database.py. See
docs/superpowers/specs/2026-06-05-learned-marketing-senders-design.md.
"""
from typing import List, Dict, Optional, Callable

from attribution_rules import _CAMP_PLATFORM_ROOTS, _MARKETING_DOMAINS

_MODEL = 'claude-sonnet-4-20250514'   # CLAUDE.md convention; classification only

# Candidate thresholds. Conservative — the AI is the final gate, but we keep the
# pre-filter tight so the AI only ever sees genuine suspects.
DEFAULT_MIN_FAMILY = 3        # at least this many Family-attributed events base-wide
DEFAULT_MIN_SKIP_USERS = 2    # 'skip'-classified by this many users (a corroborator)
DEFAULT_MIN_EVENTS_PER_EMAIL = 3   # one email -> >=N events (the newsletter signature)

# Shared bulk-ESP / school-CMS registrable roots: a SINGLE send-domain that mails
# for MANY different orgs — including real schools/camps. Flagging the BARE root
# would suppress every org on the platform base-wide (the Saltaire-on-Finalsite
# near-miss that would have eaten every school's snow-day alert on
# finalsiteconnect.com). A SPECIFIC subdomain (ccmnh.ccsend.com) is one org and may
# still be flagged. Mirrors _CAMP_PLATFORM_ROOTS but guards the bare root itself.
#   ccsend.com          Constant Contact
#   finalsiteconnect.com Finalsite Connect (K-12 school mass-notify; noreply@…)
#   myenotice.com       eNotice (school alerts)
_SHARED_PLATFORM_ROOTS = frozenset({
    'ccsend.com', 'finalsiteconnect.com', 'myenotice.com',
})


def _root(domain: str) -> str:
    return '.'.join((domain or '').split('.')[-2:])


def route_status(candidate: Dict, verdict: str,
                 current_active=frozenset()) -> str:
    """Where an AI-confirmed candidate should be written. Pure policy.

    keep  -> 'cleared'.
    drop  -> 'active'  when a HUMAN corroborated it (users skip/dismiss — proven,
             enforce now, same as before) OR the sender is already active (never
             downgrade / un-suppress a sender we're already enforcing).
          -> 'shadow'  otherwise: a NEW structure-only suspect. Logged + reviewable
             but NOT consumed (only 'active' suppresses), so the predictive net
             widens without risking a silent real-camp drop until it's reviewed.
    """
    dom = (candidate.get('domain') or '').lower().strip()
    active = {(d or '').lower().strip() for d in (current_active or set())}
    if verdict != 'drop':
        # keep = exonerate -> 'cleared', EXCEPT never auto-un-suppress a sender
        # we're already enforcing on one non-deterministic AI keep; leave it
        # active (manual /clear is the explicit exoneration path).
        return 'active' if dom in active else 'cleared'
    if candidate.get('corroborator') == 'human' or dom in active:
        return 'active'
    return 'shadow'


def compute_marketing_candidates(
    domain_stats: List[Dict],
    *,
    min_family: int = DEFAULT_MIN_FAMILY,
    min_skip_users: int = DEFAULT_MIN_SKIP_USERS,
    min_events_per_email: int = DEFAULT_MIN_EVENTS_PER_EMAIL,
    already_listed=frozenset(),
    cleared=frozenset(),
) -> List[Dict]:
    """Given aggregated per-domain stats, return the senders that should go to the
    AI double-check. Pure. Each stat dict carries:
        domain, family_events, named_kid_events, user_count,
        has_school_binding, has_enrolled_tie, skip_user_count, dismiss_count,
        max_events_per_email

    INTERLOCK (hard, the primary safety): never a candidate if the sender has ANY
    kid tie anywhere — a named-kid event, a 'school:' binding, or an enrolled
    camp/activity match. This is the general form of "Guggenheim runs a day camp
    -> never drop it."

    CANDIDATE pre-filter: Family-only volume >= min_family AND at least one cheap
    noise corroborator (skip-classified by enough users, dismissed at least once,
    or a newsletter-style multi-listing email). Camp-platform roots, already-listed
    and already-cleared domains are excluded.
    """
    listed = {d.lower() for d in already_listed}
    cleared_l = {d.lower() for d in cleared}
    out = []
    for s in (domain_stats or []):
        dom = (s.get('domain') or '').lower().strip()
        if not dom:
            continue
        if dom in listed or dom in cleared_l:
            continue
        if _root(dom) in _CAMP_PLATFORM_ROOTS:
            continue
        # SHARED-PLATFORM GUARD — never flag the BARE shared ESP/CMS root (it mails
        # for many orgs incl. real schools/camps). A specific subdomain is one org
        # and falls through to the normal checks.
        if dom in _SHARED_PLATFORM_ROOTS:
            continue
        # INTERLOCK — any kid tie disqualifies the sender entirely.
        if (s.get('named_kid_events', 0) > 0
                or s.get('has_school_binding')
                or s.get('has_enrolled_tie')):
            continue
        if s.get('family_events', 0) < min_family:
            continue
        corroborated = (
            s.get('skip_user_count', 0) >= min_skip_users
            or s.get('dismiss_count', 0) >= 1
            or s.get('max_events_per_email', 1) >= min_events_per_email
        )
        if not corroborated:
            continue
        score = (s.get('skip_user_count', 0) * 2
                 + s.get('dismiss_count', 0)
                 + max(0, s.get('max_events_per_email', 1) - 1)
                 + s.get('user_count', 1))
        # Corroborator KIND drives routing (route_status): a HUMAN signal is
        # proven -> enforce; a STRUCTURE-only signal (newsletter multi-listing) is
        # a predictive suspect -> shadow first. "Human" requires >= min_skip_users
        # DISTINCT users (skip OR dismiss) — one person dismissing one email must
        # never auto-enforce base-wide. (dismiss_count is distinct users; see
        # aggregate_sender_stats.)
        human = (s.get('skip_user_count', 0) >= min_skip_users
                 or s.get('dismiss_count', 0) >= min_skip_users)
        out.append({
            'domain': dom,
            'family_events': s.get('family_events', 0),
            'user_count': s.get('user_count', 1),
            'score': score,
            'sample_subjects': s.get('sample_subjects', []),
            'max_events_per_email': s.get('max_events_per_email', 1),
            'corroborator': 'human' if human else 'structure',
        })
    out.sort(key=lambda c: c['score'], reverse=True)
    return out


def aggregate_sender_stats(db, window_days: int = 60) -> List[Dict]:
    """Build per-sender-domain stats across ALL users for the candidate filter.
    DB-backed (raw SQL). Marketing leaks as EVENTS, so domains come from
    pending_events.source_sender. Enriched with the interlock signals:
      - named_kid_events  (a kid tie -> never a candidate)
      - has_school_binding (learned_senders 'school:%' -> a school)
      - has_enrolled_tie   (a kid's camp/activity token matches the domain)
      - skip_user_count / dismiss_count / max_events_per_email (corroborators)
    """
    import re
    from collections import defaultdict
    from datetime import datetime, timedelta
    from attribution_rules import _domain_of

    cutoff = (datetime.now() - timedelta(days=window_days)).strftime('%Y-%m-%d %H:%M:%S')

    def _compress(s):
        return re.sub(r'[^a-z0-9]', '', (s or '').lower())

    stats = {}

    def _slot(dom):
        return stats.setdefault(dom, {
            'family_events': 0, 'named_kid_events': 0, 'users': set(),
            'has_school_binding': False, 'has_enrolled_tie': False,
            'skip_user_count': 0, 'dismiss_count': 0,
            'emails': defaultdict(int), 'subjects': [],
        })

    import sqlite3 as _sq
    with db._connection() as conn:
        conn.row_factory = _sq.Row
        # 1. Events -> per-domain Family/named split + samples + per-email counts.
        for r in conn.execute(
            """SELECT source_sender, child_name, source_email_id, title, source_subject, user_id
               FROM pending_events
               WHERE dismissed_at IS NULL AND created_at >= ?""", (cutoff,)):
            dom = _domain_of(r['source_sender'])
            if not dom:
                continue
            s = _slot(dom)
            kid = (r['child_name'] or '').strip().lower()
            if kid in ('', 'family', 'both', 'unknown'):
                s['family_events'] += 1
            else:
                s['named_kid_events'] += 1
            if r['user_id']:
                s['users'].add(r['user_id'])
            if r['source_email_id']:
                s['emails'][r['source_email_id']] += 1
            t = (r['title'] or r['source_subject'] or '').strip()
            if t and len(s['subjects']) < 12 and t not in s['subjects']:
                s['subjects'].append(t[:60])

        # 2. learned_senders -> school binding + 'skip' corroborator.
        for r in conn.execute("SELECT domain, classification FROM learned_senders"):
            dom = (r['domain'] or '').lower()
            if dom not in stats:
                continue
            cls = (r['classification'] or '')
            if cls.startswith('school:'):
                stats[dom]['has_school_binding'] = True
            elif cls == 'skip':
                stats[dom]['skip_user_count'] += 1

        # 3. dismiss_signals -> dismiss corroborator. Count DISTINCT USERS, not
        #    rows: one parent dismissing the same sender 5x is one corroborating
        #    user, not five — otherwise a lone dismisser fakes multi-user consensus
        #    and a structure-only suspect auto-enforces base-wide.
        for r in conn.execute(
            "SELECT sender_domain, COUNT(DISTINCT user_id) c "
            "FROM dismiss_signals GROUP BY sender_domain"):
            dom = (r['sender_domain'] or '').lower()
            if dom in stats:
                stats[dom]['dismiss_count'] = r['c']

        # 4. enrolled tie via camp/activity tokens (safe direction: over-marking a
        #    tie just keeps a sender out of suppression). A registered token that
        #    is a substring of the compressed domain => the family is enrolled there.
        tokens = set()
        for r in conn.execute("SELECT camp FROM children WHERE camp IS NOT NULL AND camp != ''"):
            c = _compress(r['camp'])
            if len(c) >= 5:
                tokens.add(c)
        if tokens:
            for dom, s in stats.items():
                cdom = _compress(dom)
                if any(tok in cdom for tok in tokens):
                    s['has_enrolled_tie'] = True

    out = []
    for dom, s in stats.items():
        out.append({
            'domain': dom,
            'family_events': s['family_events'],
            'named_kid_events': s['named_kid_events'],
            'user_count': len(s['users']),
            'has_school_binding': s['has_school_binding'],
            'has_enrolled_tie': s['has_enrolled_tie'],
            'skip_user_count': s['skip_user_count'],
            'dismiss_count': s['dismiss_count'],
            'max_events_per_email': max(s['emails'].values()) if s['emails'] else 1,
            'sample_subjects': s['subjects'],
        })
    return out


_AI_PROMPT = (
    "You are auditing an email SENDER for a kids'/school digest. Decide if this "
    "sender is a MARKETING / public-programming / editorial newsletter blast "
    "(a museum, cultural venue, retailer, library, municipality, or 'what's on for "
    "families' roundup) — as opposed to a SCHOOL, CAMP, sports CLUB, studio, or any "
    "program a child is actually ENROLLED in.\n\n"
    "Sender: {name} <{domain}>\n"
    "Base-wide it produced {fam} events, ALL un-attributed to any specific child, "
    "with up to {mpe} events from a SINGLE email. Sample subjects/titles:\n{samples}\n\n"
    "Tells of a REAL ENROLLED program (=> keep): one program's recurring named "
    "sessions/classes, rosters, 'your camper'/'your child', dismissal/pickup or "
    "start/end-of-session logistics, registration for a specific class a family "
    "signed up for.\n"
    "Tells of MARKETING (=> drop): many DIFFERENT one-off public events in a single "
    "blast, ticketed public attractions, 'what's on'/things-to-do lists, promos/"
    "sales, general-audience programming open to anyone.\n\n"
    "Answer strictly as JSON: {{\"verdict\": \"drop\"|\"keep\", \"reason\": \"<8 words>\"}}.\n"
    "Do NOT keep a high-volume, all-unattributed, many-events-per-email roundup "
    "merely because it is kid-themed — that is exactly the marketing to drop. Keep "
    "ONLY when there is a concrete signal a child is ENROLLED with this sender. "
    "(Senders any family has a kid/school/camp tie to were already removed before "
    "you — so a borderline survivor with no enrollment tell is marketing.)"
)


def ai_confirm_marketing(
    candidate: Dict,
    *,
    display_name: str = '',
    client=None,
    model: str = _MODEL,
) -> tuple:
    """Per-candidate AI double-check. Returns ('drop'|'keep', reason). Bias to KEEP;
    fail-open ('keep') on any error or missing client. `client` is an Anthropic-style
    client (injectable for tests)."""
    import json as _json
    samples = '\n'.join(f'  - {s}' for s in (candidate.get('sample_subjects') or [])[:12]) or '  (none)'
    prompt = _AI_PROMPT.format(
        name=display_name or candidate.get('domain', ''),
        domain=candidate.get('domain', ''),
        fam=candidate.get('family_events', 0),
        mpe=candidate.get('max_events_per_email', 1),
        samples=samples,
    )
    try:
        if client is None:
            import os
            api_key = os.environ.get('ANTHROPIC_API_KEY')
            if not api_key:
                return ('keep', 'no api key (fail-open)')
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model=model, max_tokens=120,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = ''.join(getattr(b, 'text', '') for b in resp.content).strip()
        m = _json.loads(text[text.find('{'): text.rfind('}') + 1])
        verdict = str(m.get('verdict', 'keep')).lower().strip()
        reason = str(m.get('reason', ''))[:80]
        return ('drop' if verdict == 'drop' else 'keep', reason or 'ai')
    except Exception as e:
        return ('keep', f'error fail-open: {str(e)[:40]}')
