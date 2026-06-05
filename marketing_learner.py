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


def _root(domain: str) -> str:
    return '.'.join((domain or '').split('.')[-2:])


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
        out.append({
            'domain': dom,
            'family_events': s.get('family_events', 0),
            'user_count': s.get('user_count', 1),
            'score': score,
            'sample_subjects': s.get('sample_subjects', []),
        })
    out.sort(key=lambda c: c['score'], reverse=True)
    return out


_AI_PROMPT = (
    "You are auditing an email SENDER for a kids'/school digest. Decide if this "
    "sender is a MARKETING / public-programming / editorial newsletter blast "
    "(a museum, cultural venue, retailer, or 'what's on for families' roundup) — "
    "as opposed to a SCHOOL, CAMP, sports CLUB, studio, or any program a child is "
    "actually enrolled in.\n\n"
    "Sender: {name} <{domain}>\n"
    "Across the user base it produced {fam} events, ALL un-attributed to any "
    "specific child. Sample subjects/titles:\n{samples}\n\n"
    "Answer strictly as JSON: {{\"verdict\": \"drop\"|\"keep\", \"reason\": \"<8 words>\"}}.\n"
    "verdict=drop ONLY if you are confident it is marketing/public-programming. "
    "When unsure, answer keep — a wrongly dropped school/camp is far worse than "
    "a little marketing slipping through."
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
