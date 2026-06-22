"""Persistent entity store — write-time linkage (foundation slice, SHADOW).

The recurring digest defects all trace to one architectural fact: the live
pipeline resolves, attributes, and judges at RENDER time, in memory, per-email,
and throws it away nightly. The same real-world event mentioned across five
emails is re-derived five times and never accumulates. See
``docs/DIGEST_QUALITY_MACRO_2026-06-07.md`` (Part 2 "classify-then-read",
Part 3 staged plan).

This module is step 2 of the foundation slice: at the moment a run's events and
actions are persisted to ``pending_events`` / ``action_items``, resolve each row
to a PERSISTENT entity (``event_entities``) — link it to an existing entity or
create a new one — so facts accumulate across emails and across nights.

It is wired in SHADOW only:

  * It POPULATES ``event_entities`` + ``entity_links`` alongside the existing
    rows. It writes the previously-dead ``canonical_id`` back-pointer (provisioned
    2026-05-30, read by nothing). It changes NO render output.
  * The whole pass is gated behind ``ENTITY_STORE_SHADOW`` (default OFF), read at
    call time, so deploying it is inert until flipped — and it can be flipped on
    for ONE inbox (the founder's) via ``ENTITY_STORE_SHADOW_ALLOWLIST`` to
    populate without touching anyone else.

Linkage policy (deliberately conservative — a wrong merge drops a real event;
a missed merge just shows two rows, which is the status quo):

  1. BLOCK: an incoming row can only link to an entity that shares its blocking
     key — same calendar day (or both undated) AND same org domain AND a kid
     overlap. This is the cheap, safe candidate-narrowing; it never false-merges
     two things on different days or from different orgs.
  2. GUARD + MATCH: within the block, reuse the proven primitives —
     ``event_consolidation._same_event`` for the positive same-event signal and
     ``reconcile_guard.distinctive_conflict`` as the veto (different honoree /
     week / session / begins-vs-ends / activity). If a candidate passes the
     positive signal AND survives the conflict veto, link to it; else create a
     new entity.

Pure resolution logic (``resolve_link``) is unit-testable offline; the DB I/O
lives in ``link_run_to_entities``.
"""

from __future__ import annotations

import os
import re

from reconcile_guard import distinctive_conflict
from event_consolidation import (
    _same_event, _sender_domain, _get_date, _get_child,
    _distinctive_tokens, _strip_kids_for_conflict, looks_like_reschedule,
    _is_camp,
)
from semantic_reconciliation import _kid_compatible


# ----------------------------------------------------------------------------
# Shadow gate
# ----------------------------------------------------------------------------
def shadow_enabled(user_email: str = None) -> bool:
    """Default-OFF. ENTITY_STORE_SHADOW must be an on-value. If
    ENTITY_STORE_SHADOW_ALLOWLIST is set (comma-separated emails), the pass runs
    ONLY for those inboxes — the founder-only populate path. Read at call time so
    a Render env flip takes effect on the next run with no redeploy."""
    if os.environ.get('ENTITY_STORE_SHADOW', '').strip().lower() not in (
            '1', 'true', 'yes', 'on'):
        return False
    allow = os.environ.get('ENTITY_STORE_SHADOW_ALLOWLIST', '').strip()
    if not allow:
        return True
    emails = {e.strip().lower() for e in allow.split(',') if e.strip()}
    return (user_email or '').strip().lower() in emails


# ----------------------------------------------------------------------------
# Blocking key — the cheap, safe candidate narrower
# ----------------------------------------------------------------------------
_ORG_STOP = {'camp', 'school', 'studio', 'academy', 'center', 'centre', 'club',
             'co', 'inc', 'org', 'edu', 'com', 'net', 'office', 'info', 'mail',
             'noreply', 'no', 'reply', 'campminder', 'mg', 'email'}

# Weak-identity ACTIVITY/appointment nouns. These name WHAT KIND of thing it is,
# not WHICH real-world instance. When two candidates name DIFFERENT kids and the
# ONLY shared distinctive title token is one of these, that is NOT enough to
# confirm a shared event — far likelier two kids each have their own
# dentist/haircut/checkup. Used ONLY by the entity-store kid-overlap gate (Fix 1)
# so it stays strict for the persistent store without touching the live
# consolidation's token sets. Two kids sharing a real event-instance token
# ("ramapo", "first" day, a specific recital name) still merge.
_WEAK_IDENTITY_NOUNS = frozenset({
    'dentist', 'dental', 'orthodontist', 'orthodontic', 'doctor', 'pediatrician',
    'appointment', 'appt', 'checkup', 'check', 'visit', 'haircut', 'lesson',
    'lessons', 'practice', 'rehearsal', 'tutoring', 'tutor', 'therapy',
    'physical', 'exam', 'screening', 'cleaning', 'pickup', 'dropoff',
})


def _org_name_tokens(org_domain: str, sender: str = None) -> set:
    """Identity-irrelevant tokens drawn from the org/camp name itself
    ('ramapocamp.com' -> {'ramapo'}; 'dancestudio.com' -> {'dance'}). Stripped
    from a title's distinctive tokens so two events from the SAME org don't look
    related just because both repeat the org's name. Splits the domain label on
    camelCase-ish and known suffixes; drops generic org words."""
    dom = org_domain or _sender_domain(sender or '')
    label = (dom or '').split('.')[0].lower()
    if not label:
        return set()
    # Split a run-together label into candidate words by removing the org-stop
    # suffixes, then keep the remaining alpha chunks.
    parts = set()
    for sw in _ORG_STOP:
        if label.endswith(sw) and len(label) > len(sw):
            parts.add(label[:-len(sw)])
    parts.add(label)
    out = set()
    for p in parts:
        for chunk in re.findall(r'[a-z]+', p):
            if len(chunk) > 2 and chunk not in _ORG_STOP:
                out.add(chunk)
    return out


# Generic org-name tokens that carry NO org IDENTITY on their own. Two domains
# that share ONLY one of these ("summercamp.com" vs "wintercamp.com" both
# yielding "camp") are NOT the same org. Used by the cross-domain org-identity
# derivation (Fix 3) so "Camp Ramapo" and "Camp Ramaquois" never collapse onto
# one identity just because both say "camp". Superset of the per-label _ORG_STOP
# (which strips suffixes) plus seasons/generic descriptors.
_GENERIC_ORG_TOKENS = _ORG_STOP | {
    'summer', 'winter', 'spring', 'fall', 'autumn', 'day', 'sleepaway',
    'country', 'kids', 'children', 'youth', 'family', 'community', 'the',
    'and', 'for', 'of', 'pta', 'pto', 'parents', 'team', 'group', 'program',
    'programs', 'activities', 'sports', 'arts',
}


def _registered_org_tokens(children=None, watched_senders=None) -> set:
    """Distinctive identity tokens drawn from the FAMILY's own registered
    school/camp/program names (db.get_user_children().school/camp/programs +
    db.get_user_watched_senders().label). These are the strongest org-identity
    anchors — "Ramapo Day Camp" registered by the parent means "ramapo" is THE
    distinctive token, so office@ramapocamp.com and noreply@ramapo.campminder.com
    both resolve to it. Generic words ('camp', 'school', seasons) are dropped so
    we never match two different orgs on a shared generic word. Returns lowercase
    distinctive tokens of length > 2."""
    out = set()

    def _add(name):
        for chunk in re.findall(r'[a-z]+', (name or '').lower()):
            if len(chunk) > 2 and chunk not in _GENERIC_ORG_TOKENS:
                out.add(chunk)

    for c in (children or []):
        if not isinstance(c, dict):
            continue
        _add(c.get('school'))
        _add(c.get('camp'))
        progs = c.get('programs')
        if isinstance(progs, (list, tuple)):
            for p in progs:
                if isinstance(p, dict):
                    _add(p.get('name'))
                else:
                    _add(p)
    for ws in (watched_senders or []):
        if isinstance(ws, dict):
            _add(ws.get('label'))
    return out


def _domain_distinctive_token(domain: str, sender: str = None) -> str:
    """The single most distinctive (non-generic) token of a sender domain/label,
    or '' when the domain has none. 'ramapocamp.com' -> 'ramapo';
    'ramapo.campminder.com' -> 'ramapo' (campminder is a generic platform word we
    must NOT key on); 'summercamp.com' -> '' (only generic words). Used as the
    fallback org identity when the family hasn't registered the org name. Prefers
    the longest distinctive chunk so a meaningful name beats a stray short token."""
    dom = (domain or _sender_domain(sender or '') or '').lower()
    if not dom:
        return ''
    labels = [l for l in dom.split('.') if l]
    # Drop the TLD (last label).
    candidate_labels = labels[:-1] if len(labels) > 1 else labels
    toks = set()
    for label in candidate_labels:
        # Strip a run-together org-stop SUFFIX so a name fused to a generic word
        # reduces to its distinctive core ('ramapocamp' -> 'ramapo', so it
        # matches the bare 'ramapo' label on ramapo.campminder.com). Prefer the
        # LONGEST applicable strip. If a strip applies, use the stripped form
        # ONLY (never also the un-stripped full label — that would keep
        # 'ramapocamp' and defeat the cross-domain match).
        stripped = None
        for sw in sorted(_ORG_STOP, key=len, reverse=True):
            if label.endswith(sw) and len(label) > len(sw) + 2:
                stripped = label[:-len(sw)]
                break
        base = stripped if stripped is not None else label
        for chunk in re.findall(r'[a-z]+', base):
            if len(chunk) > 2 and chunk not in _GENERIC_ORG_TOKENS:
                toks.add(chunk)
    if not toks:
        return ''
    # Deterministic + meaningful: the longest token (ties -> alphabetical first).
    return sorted(toks, key=lambda t: (-len(t), t))[0]


def org_identity(row: dict, children=None, watched_senders=None) -> str:
    """A normalized ORG IDENTITY for blocking + candidate matching that matches
    across DOMAINS when they share a DISTINCTIVE org-name token (Fix 3 —
    same-org-different-domain: office@ramapocamp.com and
    noreply@ramapo.campminder.com both -> 'org:ramapo').

    Resolution order (most trustworthy first):
      1. A distinctive token from the FAMILY's registered school/camp/program
         names that appears in the sender domain. The parent told us the name;
         that's the authority.
      2. Else the single distinctive token of the sender domain itself.
      3. Else fall back to the raw full domain (no distinctive token to merge on,
         so different domains stay separate — the SAFE default).

    MUST NOT merge genuinely different orgs: the match requires a shared
    DISTINCTIVE (non-generic) token. "Camp Ramapo" (ramapocamp.com) and "Camp
    Ramaquois" (ramaquois.com) yield 'ramapo' vs 'ramaquois' and stay separate."""
    domain = _sender_domain(row.get('source_sender') or row.get('sender') or '')
    if not domain:
        return 'noorg'
    reg = _registered_org_tokens(children, watched_senders)
    if reg:
        # A registered token that occurs inside this domain wins.
        dom_l = domain.lower()
        hits = sorted((t for t in reg if t in dom_l),
                      key=lambda t: (-len(t), t))
        if hits:
            return 'org:' + hits[0]
    tok = _domain_distinctive_token(domain)
    if tok:
        return 'org:' + tok
    # No distinctive token at all — key on the raw domain so two genuinely
    # different generic-named orgs never collapse.
    return 'dom:' + domain


def block_key(row: dict, kind: str, children=None, watched_senders=None) -> str:
    """The deterministic linkage key: date | org-identity. Two rows can only be
    CONSIDERED for the same entity if they share this key — the cheap, safe
    candidate narrower. Kids are deliberately NOT in the block key: per-kid
    mentions of one event (Jack's first day + Lucie's first day, same camp, same
    day) must be able to land on one entity, and kid compatibility is handled in
    resolve_link by the kid-stripping inside the proven _same_event primitive.

    The org component is now the cross-domain ORG IDENTITY (Fix 3), not the raw
    domain, so one camp sending from two domains shares a block. When no
    registered names / watched senders are supplied the identity still collapses
    on a distinctive domain token; a generic-only domain falls back to the raw
    domain (the prior behavior), so the change is strictly safe.

    Stored on the entity for audit. Undated rows key on 'undated' so they still
    accumulate before a date is known."""
    day = (_get_date(row) or '')[:10] or 'undated'
    org = org_identity(row, children, watched_senders) or 'noorg'
    return f"{kind}|{day}|{org}"


# Words that carry NO same-instance identity beyond marking "the event itself":
# day-sequence/placeholder markers ("first day", "last day", "opening day") and
# stray prepositions that slip past the title stopwords. Critical for camp
# predictability: the parser sometimes prefixes a logistics row with "First day
# of camp - ..." and sometimes doesn't. If 'first' counted as identity, a
# prefixed "First day - Ziploc bag" would share 'first' with the bare "First day"
# event and fold, while an un-prefixed "Bus pickup" would not — the exact
# non-deterministic fold the founder rejected. Stripping these markers reduces a
# bare "first day of camp" to {} (a placeholder that never swallows a logistics
# row) while leaving the real logistics identity ('ziploc', 'bus', 'pickup')
# intact, so the outcome is the same regardless of how the parser titled it.
_NON_IDENTITY_WORDS = frozenset({
    'at', 'on', 'in', 'by', 'up', 'no', 'a', 'an',
    # generic quantifiers — pure filler, never an instance identity. Without
    # these a terse "Label ALL belongings" and "carry belongings ALL summer"
    # weld on {all, belongings} at exactly the containment floor.
    'all', 'any', 'each', 'every',
    'first', 'last', 'opening', 'closing', 'welcome',
})


# ----------------------------------------------------------------------------
# Identity tokens — the SAME-INSTANCE fingerprint of a row's title.
# ----------------------------------------------------------------------------
def _identity_tokens(title: str, names, org_tokens: set) -> set:
    """The distinctive (identity-bearing) tokens of a title, with everything that
    is NOT a same-instance signal stripped:

      * kid first-names (so per-kid mentions of one event still match),
      * the org/camp NAME tokens (so "Ramapo bus" and "Ramapo lunch" don't look
        related just because both say "Ramapo"),
      * GENERIC org/event words ('camp', 'school', 'summer', 'day', 'program',
        'kids', ...) — the critical addition. Without this, every camp title
        falsely shares the literal token 'camp', the disjoint-token veto never
        fires, and the blanket same-camp-same-day merge swallows distinct
        logistics rows ("first day" eats "bus pickup"). Stripping the generic
        words leaves only the REAL instance identity ('bus', 'pickup', 'pajama',
        'orientation'), so two different camp facets are correctly disjoint and a
        bare "first day" placeholder (which reduces to {} or {'first'}) never
        absorbs a row that carries its own logistics identity.

    Returns the lowercased distinctive token set (possibly empty — an empty set
    means a placeholder title with no instance identity of its own)."""
    return (_distinctive_tokens(_strip_kids_for_conflict(title or '', names))
            - (org_tokens or set()) - _GENERIC_ORG_TOKENS - _NON_IDENTITY_WORDS)


def _kid_roster(children) -> list:
    """All registered kid FIRST names (lowercased), so EVERY kid mentioned in a
    title is stripped from the identity fingerprint — not just the one or two
    kids tagged on the specific rows being compared. Critical: a title like
    "Jack and Lucie's bus pickup" mentions both kids, but the rows may be tagged
    'Family' and 'Jack' respectively, leaving 'lucie' un-stripped and acting as a
    FALSE shared-identity token that welds two unrelated rows. Stripping the whole
    roster removes that. Tolerant of the children dict shape; returns [] when
    no roster is available (offline unit tests), so behavior is unchanged there."""
    out = []
    for c in (children or []):
        if isinstance(c, dict):
            nm = c.get('name') or c.get('child_name') or c.get('first_name') or ''
        else:
            nm = str(c or '')
        nm = nm.strip()
        if nm:
            out.append(nm.split()[0])
    return out


def _both_camp(row: dict, ent_row: dict) -> bool:
    """True iff BOTH the incoming row and the reconstructed entity-row read as
    camp (sender domain / camp-shaped title / activity_type='camp'). Fail-safe to
    False so a primitive error never forces the looser non-camp path."""
    try:
        return bool(_is_camp(row) and _is_camp(ent_row))
    except Exception:
        return False


# Fraction of the SHORTER title's identity the two rows must share to be judged
# the same camp facet. Containment (not raw count, not symmetric Jaccard) so a
# short "Camp Closed" (identity {closed}) still matches a longer "Camp Closed (No
# Camp Day)" while two long instructional sentences that share only a couple of
# incidental common words ("Send a Ziploc bag..." vs "wear a bathing suit..."
# sharing only 'send'/'clothes') do NOT weld. Calibrated on the founder's real
# inbox (2026-06-22): keeps the approved merges (Camp Closed = 1.0, Magic Show =
# 1.0, the prescription-med triplicate chains at 0.5-0.67) and splits the
# over-merges (Ziploc~swim = 0.30, bus-stop~label-belongings = 0.0). Conservative
# by design — a too-low value re-welds distinct facets, which is the permanent
# error; missing a low-overlap same-name pair is a safe extra row the judge
# (step 3) can still consolidate semantically.
_CAMP_CONTAINMENT_MIN = 0.4


def _camp_same_event(row: dict, ent_row: dict, id_a: set, id_b: set) -> bool:
    """Positive same-event decision for two CAMP rows that already share the
    date+org block. STRICTER than the legacy same-camp-same-day blanket merge
    (the source of the over-merge): the rows are the SAME event only when

      * BOTH titles are placeholders with no instance identity (id_a and id_b
        both empty — e.g. two per-kid "First day of camp" rows), OR
      * their shared instance tokens cover at least _CAMP_CONTAINMENT_MIN of the
        SHORTER title's identity. Containment, not a single shared token: a long
        instruction that merely shares one incidental common word ('send',
        'clothes') with another long instruction is NOT the same facet, while a
        terse "Camp Closed" still matches its longer twin.

    A placeholder (empty identity) NEVER absorbs a row that carries its own
    distinct logistics identity — that asymmetry is exactly the non-deterministic
    "first day eats Ziploc but not the packing list" fold the founder rejected.
    The result is PREDICTABLE: each distinct camp facet (bus, packing list, first
    day) is its own entity; only true per-kid duplicates of one facet collapse.
    Nesting logistics under the event is the judge/renderer's job (step 3), not
    the store's."""
    # Same calendar day defensively (the block already guarantees it; undated
    # both reduce to '' and compare equal).
    if (_get_date(row) or '')[:10] != (ent_row.get('date') or '')[:10]:
        return False
    if not id_a and not id_b:
        return True
    shared = id_a & id_b
    if not shared:
        return False
    return len(shared) / min(len(id_a), len(id_b)) >= _CAMP_CONTAINMENT_MIN


def _actions_same_task(id_a: set, id_b: set) -> bool:
    """Positive same-task decision for two ACTION rows. A task is its own thing
    unless it is essentially the SAME SENTENCE (founder, 2026-06-22). This is the
    fix for the catastrophic ``action|undated|noorg`` over-merge, where a dozen
    unrelated to-dos with no resolvable org collapsed onto one entity via a loose
    0.6 title overlap.

    The bar:
      * both titles must carry distinctive instance tokens (a generic/empty title
        is its own thing — never merged on emptiness);
      * they must share at least one distinctive token; and
      * either the distinctive identities are IDENTICAL (the same sentence,
        re-sent), or the Jaccard overlap is >= 0.8 with >= 2 shared distinctive
        tokens (near-identical wording).

    Org identity does not, on its own, license an action merge: two different
    to-dos from the same camp ("submit the medical form" vs "pay the deposit")
    must stay two tasks. The block already scopes candidates to a shared org;
    this gate ensures only genuine duplicates collapse. The failure mode is
    UNDER-merge (a duplicate row), which is safe and recoverable; a wrong action
    merge would permanently hide a real task."""
    if not id_a or not id_b:
        return False
    shared = id_a & id_b
    if not shared:
        return False
    if id_a == id_b:
        return True
    jacc = len(shared) / len(id_a | id_b)
    return jacc >= 0.8 and len(shared) >= 2


# ----------------------------------------------------------------------------
# Pure resolution — given an incoming row + the candidate entities sharing its
# block, decide which entity to link to (or None = create new).
# ----------------------------------------------------------------------------
def resolve_link(row: dict, candidates: list, kind: str = 'event',
                 children=None, watched_senders=None):
    """Return the entity_id to link ``row`` to, or None to create a new entity.

    ``candidates`` are entity dicts (from get_entities_for_user filtered to the
    row's block_key) — they already share the date+org block. We then apply the
    distinctive-conflict veto, the disjoint-distinctive-token veto, the
    kid-overlap check, and the positive same-event signal, so two different
    events that happen to share a day+org do NOT merge (and per-kid mentions of
    ONE event still do).

    ``children`` / ``watched_senders`` (optional) supply the family's registered
    org names so the cross-domain org-identity (Fix 3) holds inside the positive
    _same_event check too: when the entity's stored domain and the row's domain
    resolve to the SAME org identity, we feed the row's own sender into the
    reconstructed entity-row so the camp-identity gate (which keys on raw domain)
    agrees, instead of splitting one camp's two domains.
    """
    row_kids = _get_child(row)
    row_sender = row.get('source_sender') or row.get('sender') or ''
    row_org = org_identity(row, children, watched_senders)
    roster = _kid_roster(children)
    for ent in candidates:
        ent_domain = ent.get('org_domain') or ''
        ent_org = org_identity(
            {'source_sender': '@' + ent_domain if ent_domain else ''},
            children, watched_senders)
        # When the row and the entity resolve to the SAME cross-domain org
        # identity but different raw domains, use the ROW's sender on the
        # reconstructed entity-row so _same_event's raw-domain camp/sender gate
        # doesn't split one org. Different identity -> keep the entity's own
        # domain (so a genuinely different org still fails the gate).
        ent_sender = (row_sender if (ent_org == row_org and row_sender)
                      else ('@' + ent_domain if ent_domain else ''))
        # Reconstruct a row-shaped dict from the entity so we can reuse the
        # proven _same_event / distinctive_conflict primitives unchanged.
        ent_row = {
            'title': ent.get('title') or '',
            'date': ent.get('event_date') or '',
            'start_time': ent.get('event_date') or '',
            'source_sender': ent_sender,
            'child': _entity_kid_label(ent),
            'activity_type': ent.get('activity_type') or '',
        }
        # Veto first (cheap, decisive): different honoree/week/session/activity.
        if distinctive_conflict(row.get('title') or '', ent_row['title']):
            continue
        # Identity tokens (the SAME-INSTANCE fingerprint): distinctive title
        # tokens with the kid names, the org/camp NAME tokens, AND the generic
        # org/event words ('camp', 'school', 'day', 'summer', ...) all stripped.
        # Stripping the generic words is what stops every camp title from falsely
        # sharing the literal token 'camp' (the bug that let the blanket
        # same-camp-same-day merge swallow distinct logistics rows).
        # Strip the row+entity kids AND the full registered roster, so a kid
        # named in a multi-kid title (tagged Family/other on the row) is never a
        # false shared-identity token.
        names = [row_kids, ent_row['child']] + roster
        org_tokens = _org_name_tokens(ent.get('org_domain'),
                                      row.get('source_sender') or row.get('sender'))
        id_a = _identity_tokens(row.get('title') or '', names, org_tokens)
        id_b = _identity_tokens(ent_row['title'], names, org_tokens)
        # Disjoint-identity veto: if BOTH titles carry distinctive instance tokens
        # and those sets are DISJOINT, they are different things ("bus schedule"
        # vs "lunch menu"). When one side is a placeholder with no instance
        # identity, we don't force overlap here — the positive gate below decides.
        if id_a and id_b and not (id_a & id_b):
            continue
        # KID-OVERLAP CHECK (Fix 1). When the two candidates name DIFFERENT
        # specific kids AND no shared distinctive token CONFIRMS a shared event,
        # do NOT merge — two kids each with their own dentist/lesson. The
        # confirming set additionally strips WEAK-IDENTITY activity nouns
        # ('dentist', 'appointment', 'lesson') — those name the KIND of thing,
        # not WHICH instance. A real instance token ('first' day, a recital name)
        # survives, so per-kid mentions of ONE event still merge. _kid_compatible
        # treats Family as compatible, so a Family row never blocks a per-kid row.
        if not _kid_compatible(row_kids, ent_row['child']):
            strong_a = id_a - _WEAK_IDENTITY_NOUNS
            strong_b = id_b - _WEAK_IDENTITY_NOUNS
            # Block only when there IS distinguishing identity that fails to
            # confirm a shared event ("Jack's dentist" vs "Lucie's dentist" —
            # only a weak noun in common). When BOTH sides are pure placeholders
            # (empty identity — a bare "first day of camp"), there is nothing
            # per-kid to distinguish; that is a shared COHORT event across kids,
            # so don't block — the positive camp gate (both-empty) merges it.
            if (id_a or id_b) and not (strong_a & strong_b):
                continue
        # POSITIVE same-instance decision — branch by kind.
        if kind == 'action':
            # A task is its own thing unless essentially the SAME SENTENCE. Org
            # identity narrows the block but does NOT license a merge on its own
            # (two different to-dos from one camp stay two tasks). This is the
            # fix for the action|undated|noorg over-merge.
            if _actions_same_task(id_a, id_b):
                return ent.get('entity_id')
            continue
        if _both_camp(row, ent_row):
            # STRICTER than the legacy same-camp-same-day blanket merge: require a
            # shared instance token or both-placeholder. Predictable, no swallow.
            if _camp_same_event(row, ent_row, id_a, id_b):
                return ent.get('entity_id')
            continue
        # Non-camp event: keep the proven _same_event signal. Force the over-merge
        # guard ON for THIS check (independent of the fleet env flag).
        prev = os.environ.get('CONSOLIDATION_OVERMERGE_GUARD')
        os.environ['CONSOLIDATION_OVERMERGE_GUARD'] = '1'
        try:
            if _same_event(row, ent_row):
                return ent.get('entity_id')
        except Exception:
            # Fail-safe: a primitive error must never cause a wrong merge.
            continue
        finally:
            if prev is None:
                os.environ.pop('CONSOLIDATION_OVERMERGE_GUARD', None)
            else:
                os.environ['CONSOLIDATION_OVERMERGE_GUARD'] = prev
    return None


def _row_reschedule_signal(row: dict) -> bool:
    """True iff the incoming row carries a HIGH-PRECISION moved-to signal on its
    subject or title (reuses event_consolidation.looks_like_reschedule — matches
    'rescheduled', 'new date', 'moved to', 'postponed', ... but NOT a bare 'Re:'
    or 'Reminder'). The whole moved-to re-link path only fires on this signal."""
    return (looks_like_reschedule(row.get('source_subject'))
            or looks_like_reschedule(row.get('subject'))
            or looks_like_reschedule(row.get('title')))


def resolve_moved_to(row: dict, all_entities: list,
                     children=None, watched_senders=None):
    """RESCHEDULE MOVED-TO RE-LINK (Fix 2). When a row carries a high-precision
    reschedule signal, its NEW date lands it in a different date block, so the
    normal date+org block spawns a DUPLICATE entity instead of updating the
    original. This searches ALL of the user's entities of this kind for the SAME
    org identity + same identity (distinctive-token title match), kid-compatible,
    no distinctive_conflict, IGNORING the date block. Returns the unique matching
    entity_id, or None.

    Conservative by construction (a wrong re-link is permanent):
      * fires ONLY when the row itself carries the explicit moved-to signal;
      * requires a UNIQUE unambiguous identity match — 0 or >1 matches -> None
        (the caller then creates a new entity, the safe outcome);
      * requires a SHARED distinctive (non-org, non-kid) title token, so a moved
        "Soccer practice" never re-links onto a moved "Piano lesson";
      * skips any entity already on the row's new date (that's the normal-block
        path's job, not a reschedule re-link);
      * applies the same distinctive_conflict + kid-compat vetoes as resolve_link.
    """
    if not _row_reschedule_signal(row):
        return None
    row_org = org_identity(row, children, watched_senders)
    if not row_org or row_org in ('noorg',):
        return None
    new_day = (_get_date(row) or '')[:10]
    row_kids = _get_child(row)
    roster = _kid_roster(children)
    matches = []
    for ent in all_entities or []:
        # Same org identity (cross-domain aware).
        ent_org = org_identity(
            {'source_sender': '@' + (ent.get('org_domain') or '')
             if ent.get('org_domain') else ''},
            children, watched_senders)
        if ent_org != row_org:
            continue
        ent_title = ent.get('title') or ''
        # Skip an entity already on the NEW date — that's the normal block path.
        if new_day and (ent.get('event_date') or '')[:10] == new_day:
            continue
        # Honoree/week/session/begins-ends/activity veto.
        if distinctive_conflict(row.get('title') or '', ent_title):
            continue
        ent_kid = _entity_kid_label(ent)
        if not _kid_compatible(row_kids, ent_kid):
            continue
        # Require a SHARED distinctive instance token: the same real activity,
        # just moved. Uses the same identity fingerprint as resolve_link (kid +
        # org + generic-org words stripped), so a moved "Soccer practice" never
        # re-links onto a moved "Piano lesson", and two camp facets never re-link
        # just because both say "camp". Disjoint identity -> not a reschedule.
        names = [row_kids, ent_kid] + roster
        org_tokens = _org_name_tokens(ent.get('org_domain'),
                                      row.get('source_sender') or row.get('sender'))
        da = _identity_tokens(row.get('title') or '', names, org_tokens)
        db_ = _identity_tokens(ent_title, names, org_tokens)
        if not (da and db_ and (da & db_)):
            continue
        matches.append(ent.get('entity_id'))
    # Unique unambiguous match only.
    uniq = list(dict.fromkeys(m for m in matches if m))
    return uniq[0] if len(uniq) == 1 else None


# ----------------------------------------------------------------------------
# DATE RECONCILIATION (the "missing half" of no-wrong-date, founder 2026-06-22).
# When two copies of ONE event land on different dates (a guide-grounded date and
# a drifted original), the authoritative date wins and they become one entity.
# See docs/ENTITY_DATE_RECONCILIATION_DESIGN_2026-06-22.md.
# ----------------------------------------------------------------------------
# Date authority tiers (highest wins). parent_guide is the only tier strong enough
# to reconcile a drift HERE — a reschedule/confirmation is already handled upstream
# by resolve_moved_to (which moves to the new date on an explicit moved-to signal).
_DATE_AUTH_GUIDE = 3        # parent/school guide corroborated date
_DATE_AUTH_CONFIRM = 2      # confirmation / reschedule follow-up
_DATE_AUTH_ORIGINAL = 1     # a first-mention extraction (the default)


def _date_authority(row: dict) -> int:
    """The authority tier of a row's DATE. parent_guide (3) when the date is
    guide-corroborated (`_recovered_from == 'camp_guide'` or a theme-day date
    correction); confirmation (2) on an explicit reschedule/confirmation signal;
    original (1) otherwise. Drives which date wins when one entity's sources
    disagree.

    Reads a PERSISTED ``date_authority`` column first when present (a DB row from
    the dry-run carries the column, but not the transient `_recovered_from`
    breadcrumb that only exists at parse time) — so the dry-run sees the same tier
    the write path stamped. A NULL/absent column falls through to the breadcrumb
    derivation, which yields original(1) for a row with no signal — never
    mis-tagging an un-grounded date as guide."""
    persisted = row.get('date_authority')
    if persisted not in (None, ''):
        try:
            v = int(persisted)
            if v in (_DATE_AUTH_ORIGINAL, _DATE_AUTH_CONFIRM, _DATE_AUTH_GUIDE):
                return v
        except (TypeError, ValueError):
            pass
    if (row.get('_recovered_from') == 'camp_guide'
            or row.get('_theme_day_date_recovered')):
        return _DATE_AUTH_GUIDE
    if _row_reschedule_signal(row):
        return _DATE_AUTH_CONFIRM
    return _DATE_AUTH_ORIGINAL


def resolve_date_conflict(row: dict, all_entities: list,
                          children=None, watched_senders=None):
    """CROSS-DATE RECONCILIATION. For a row that found no normal-block match and no
    reschedule re-link, find the unique same-org same-identity entity on a
    DIFFERENT date, gated on an AUTHORITY ASYMMETRY where one side is
    parent-guide-grounded and the other is not. Returns ``(entity_id, winning_date)``
    or None. The winner is the higher-authority (guide) date — the row links to that
    entity and the entity is moved to the winning date, collapsing the split.

    Conservative by construction (a wrong reconcile is permanent — stricter than the
    reschedule re-link, which already requires a unique match):
      * fires ONLY when exactly one of {row, entity} carries a parent-guide date and
        the other a lower tier — the asymmetry is what separates 'same event,
        drifted date' from 'two genuinely different same-type events on two days'
        (two un-grounded originals on different dates are NEVER reconciled);
      * requires a UNIQUE entity match (0 or >1 -> None);
      * requires a SHARED distinctive (kid-, org-, generic-stripped) title token;
      * applies the same distinctive_conflict + kid-compat vetoes as resolve_link;
      * never moves a higher-authority date onto a lower one (the guide date wins).
    """
    row_auth = _date_authority(row)
    row_org = org_identity(row, children, watched_senders)
    if not row_org or row_org in ('noorg',):
        return None
    row_day = (_get_date(row) or '')[:10]
    if not row_day:
        return None
    row_kids = _get_child(row)
    roster = _kid_roster(children)
    matches = []   # (entity_id, winning_date)
    for ent in all_entities or []:
        ent_org = org_identity(
            {'source_sender': '@' + (ent.get('org_domain') or '')
             if ent.get('org_domain') else ''},
            children, watched_senders)
        if ent_org != row_org:
            continue
        ent_day = (ent.get('event_date') or '')[:10]
        if not ent_day or ent_day == row_day:
            continue   # need a DIFFERENT date; same date is the normal-block path
        ent_auth = int(ent.get('date_authority') or _DATE_AUTH_ORIGINAL)
        # AUTHORITY-ASYMMETRY gate: one side guide-grounded, the other lower. This
        # is the safety that prevents welding two genuinely-different-date events.
        if not (max(row_auth, ent_auth) >= _DATE_AUTH_GUIDE and row_auth != ent_auth):
            continue
        ent_title = ent.get('title') or ''
        if distinctive_conflict(row.get('title') or '', ent_title):
            continue
        ent_kid = _entity_kid_label(ent)
        names = [row_kids, ent_kid] + roster
        org_tokens = _org_name_tokens(ent.get('org_domain'),
                                      row.get('source_sender') or row.get('sender'))
        da = _identity_tokens(row.get('title') or '', names, org_tokens)
        db_ = _identity_tokens(ent_title, names, org_tokens)
        if not (da and db_ and (da & db_)):
            continue
        # KID gate (resolve_link-style, NOT the hard _kid_compatible veto): a
        # theme day legitimately spans kids (Jack's + Lucie's Water Day are ONE
        # event), so different kids are fine WHEN a STRONG shared instance token
        # confirms the same event. Different kids sharing only a WEAK noun
        # ("Jack's dentist" vs "Lucie's dentist") are two events -> blocked.
        if not _kid_compatible(row_kids, ent_kid):
            strong_a = da - _WEAK_IDENTITY_NOUNS
            strong_b = db_ - _WEAK_IDENTITY_NOUNS
            if not (strong_a & strong_b):
                continue
        win_date = row_day if row_auth > ent_auth else ent_day
        matches.append((ent.get('entity_id'), win_date))
    ent_ids = list(dict.fromkeys(m[0] for m in matches if m[0]))
    if len(ent_ids) != 1:
        return None
    return matches[0]


def _entity_kid_label(ent: dict) -> str:
    """Render an entity's accumulated kid set back to a label for the primitives.
    [] -> 'Family'; ['Jack'] -> 'Jack'; ['Jack','Lucie'] -> 'Jack & Lucie'."""
    import json
    try:
        kids = json.loads(ent.get('kids') or '[]')
    except Exception:
        kids = []
    kids = [k for k in kids if k]
    if not kids:
        return 'Family'
    return ' & '.join(kids)


# ----------------------------------------------------------------------------
# Write-time entry point — link a finished run's rows to entities (SHADOW)
# ----------------------------------------------------------------------------
def link_run_to_entities(db, user_id: str, rows: list, kind: str = 'event',
                         household_id: str = None) -> dict:
    """For each persisted per-email ``row`` (must carry its DB id under
    'event_id' for events / 'item_id' for actions), block on its key, resolve to
    an existing entity or create one, accumulate its facts, and record the link.

    Returns a small summary dict (rows_seen, entities_created, rows_linked,
    rows_skipped) for the comparison tool + logging. Fail-soft per row: one bad
    row never aborts the rest.
    """
    summary = {'rows_seen': 0, 'entities_created': 0,
               'rows_linked': 0, 'rows_skipped': 0, 'rows_moved': 0}
    id_field = 'event_id' if kind == 'event' else 'item_id'
    # Pull the family's registered org names once for cross-domain org identity
    # (Fix 3). Fail-soft: if these readers don't exist / error, the identity
    # derivation falls back to the domain-token / raw-domain path.
    children, watched = None, None
    try:
        children = db.get_user_children(user_id)
    except Exception:
        children = None
    try:
        watched = db.get_user_watched_senders(user_id)
    except Exception:
        watched = None
    for row in rows or []:
        try:
            item_id = row.get(id_field) or row.get('event_id') or row.get('item_id')
            if not item_id:
                summary['rows_skipped'] += 1
                continue
            summary['rows_seen'] += 1
            bk = block_key(row, kind, children, watched)
            candidates = db.get_entities_for_user(
                user_id, entity_kind=kind, block_key=bk)
            entity_id = resolve_link(row, candidates, kind, children, watched)
            moved = False
            # RESCHEDULE MOVED-TO RE-LINK (Fix 2): only when the normal block
            # found no match AND the row carries an explicit moved-to signal,
            # search across date blocks for the SAME org+identity entity and
            # re-link to it (updating its date) instead of spawning a duplicate.
            if not entity_id and _row_reschedule_signal(row):
                all_ents = db.get_entities_for_user(user_id, entity_kind=kind)
                entity_id = resolve_moved_to(row, all_ents, children, watched)
                if entity_id:
                    moved = True
            kids = [k for k in [_get_child(row)] if k]
            srcs = [s for s in [row.get('source_email_id') or row.get('gmail_id')] if s]
            org = _sender_domain(row.get('source_sender') or row.get('sender') or '')
            if entity_id:
                db.accumulate_entity(
                    entity_id,
                    title=row.get('title') or row.get('task'),
                    event_date=(_get_date(row) or '')[:10] or None,
                    org_domain=org or None,
                    kids=kids,
                    activity_type=row.get('activity_type'),
                    source_email_ids=srcs,
                )
                # On a moved-to re-link, accumulate_entity's COALESCE leaves the
                # OLD date in place; explicitly move the entity to the new date
                # and record the provenance (Fix 2).
                if moved:
                    new_day = (_get_date(row) or '')[:10] or None
                    if new_day:
                        try:
                            db.update_entity_date(
                                entity_id, new_day,
                                source_email_id=(row.get('source_email_id')
                                                 or row.get('gmail_id')))
                            summary['rows_moved'] += 1
                        except Exception as e:
                            print(f"[entity-store SHADOW] move-date failed "
                                  f"entity={entity_id!r}: {type(e).__name__} {e!r}")
            else:
                entity_id = db.create_entity(
                    user_id=user_id,
                    title=row.get('title') or row.get('task') or '',
                    entity_kind=kind,
                    event_date=(_get_date(row) or '')[:10] or None,
                    org_domain=org or None,
                    kids=kids,
                    activity_type=row.get('activity_type'),
                    block_key=bk,
                    source_email_ids=srcs,
                    household_id=household_id,
                )
                summary['entities_created'] += 1
            db.link_item_to_entity(entity_id, user_id, kind, item_id)
            summary['rows_linked'] += 1
        except Exception as e:
            summary['rows_skipped'] += 1
            print(f"[entity-store SHADOW] link failed kind={kind} "
                  f"item={row.get(id_field)!r}: {type(e).__name__} {e!r}")
    return summary


# ----------------------------------------------------------------------------
# READ-ONLY DRY-RUN VALIDATOR — resolve real rows IN MEMORY, persist NOTHING.
# ----------------------------------------------------------------------------
def _row_label(row: dict, kind: str) -> str:
    """A short human label for the report: id | title | date | kid."""
    iid = (row.get('event_id') if kind == 'event' else row.get('item_id')) or '?'
    title = (row.get('title') or row.get('task') or '').strip()
    day = (_get_date(row) or row.get('deadline') or '')[:10] or 'undated'
    kid = (_get_child(row) or 'Family')
    return f"{iid} | {title!r} | {day} | {kid}"


def _resolve_in_memory(rows: list, kind: str, children, watched) -> list:
    """Resolve a list of per-email rows through the (fixed) resolver into an
    IN-MEMORY entity set. Returns a list of in-memory entity dicts, each with:
    entity_id (synthetic 'mem-N'), title, event_date, org_domain, kids, block_key,
    activity_type, and members (the rows that collapsed onto it). Mirrors
    link_run_to_entities' decision order (block -> resolve_link -> moved-to
    reschedule re-link) but writes to a Python list, never the DB."""
    import json
    entities = []   # in-memory entity dicts
    by_block = {}   # block_key -> [entity dicts]
    next_id = [0]

    def _mk_entity(row, bk):
        next_id[0] += 1
        ent = {
            'entity_id': f'mem-{next_id[0]}',
            'title': row.get('title') or row.get('task') or '',
            'event_date': (_get_date(row) or row.get('deadline') or '')[:10] or None,
            'org_domain': _sender_domain(
                row.get('source_sender') or row.get('sender') or '') or None,
            'kids': json.dumps(sorted({_get_child(row)} - {'', 'Family',
                                                           'family', 'Unknown'})),
            'activity_type': row.get('activity_type') or '',
            'block_key': bk,
            'date_authority': _date_authority(row),
            'members': [row],
        }
        entities.append(ent)
        by_block.setdefault(bk, []).append(ent)
        return ent

    def _accumulate(ent, row):
        # Richest title wins; union kids; keep date (resolver already blocked).
        t = row.get('title') or row.get('task') or ''
        if len(t) > len(ent.get('title') or ''):
            ent['title'] = t
        cur = set(json.loads(ent.get('kids') or '[]'))
        k = (_get_child(row) or '').strip()
        if k and k.lower() not in ('family', 'unknown', ''):
            cur.add(k)
        ent['kids'] = json.dumps(sorted(cur))
        # A guide-grounded mention upgrades the entity's date authority (its date
        # is the same — same block — but it now resists a future drift).
        ent['date_authority'] = max(int(ent.get('date_authority') or 1),
                                    _date_authority(row))
        ent['members'].append(row)

    for row in rows or []:
        try:
            bk = block_key(row, kind, children, watched)
            cands = by_block.get(bk, [])
            eid = resolve_link(row, cands, kind, children, watched)
            target = None
            if eid:
                target = next((e for e in cands if e['entity_id'] == eid), None)
            if target is None and _row_reschedule_signal(row):
                meid = resolve_moved_to(row, entities, children, watched)
                if meid:
                    target = next((e for e in entities
                                   if e['entity_id'] == meid), None)
                    if target is not None:
                        # Reschedule: move it to the new date + re-block it so
                        # the in-memory shape matches the persisted behavior.
                        new_day = (_get_date(row) or '')[:10] or None
                        if new_day:
                            old_bk = target['block_key']
                            if old_bk in by_block and target in by_block[old_bk]:
                                by_block[old_bk].remove(target)
                            target['event_date'] = new_day
                            target['block_key'] = block_key(
                                row, kind, children, watched)
                            by_block.setdefault(
                                target['block_key'], []).append(target)
                            target['_moved'] = True
            # DATE RECONCILIATION: no normal-block and no reschedule match, but a
            # same-org same-identity entity exists on a DIFFERENT date with an
            # authority asymmetry (one guide-grounded). Re-link to it and move the
            # entity to the winning (authoritative) date, collapsing the split.
            if target is None:
                dconf = resolve_date_conflict(row, entities, children, watched)
                if dconf:
                    deid, win_date = dconf
                    target = next((e for e in entities
                                   if e['entity_id'] == deid), None)
                    if target is not None:
                        ent_was = target.get('event_date')
                        row_day = (_get_date(row) or '')[:10]
                        # The losing date (the one corrected to win_date) is the
                        # drifted ROW's date when the entity already held the
                        # authoritative date, else the entity's old date.
                        losing = row_day if win_date != row_day else ent_was
                        old_bk = target['block_key']
                        if old_bk in by_block and target in by_block[old_bk]:
                            by_block[old_bk].remove(target)
                        target['event_date'] = win_date
                        target['date_authority'] = max(
                            int(target.get('date_authority') or 1),
                            _date_authority(row))
                        target['block_key'] = block_key(
                            dict(row, date=win_date, start_time=win_date),
                            kind, children, watched)
                        by_block.setdefault(
                            target['block_key'], []).append(target)
                        target['_date_reconciled'] = {
                            'from': losing, 'to': win_date}
            if target is not None:
                _accumulate(target, row)
            else:
                _mk_entity(row, bk)
        except Exception as e:
            print(f"[entity-store dry-run] resolve failed: "
                  f"{type(e).__name__} {e!r}")
    return entities


def dry_run_compare(db, user_id: str) -> dict:
    """READ-ONLY validation: read this user's current pending_events +
    action_items, resolve them in memory through the (fixed) resolver building
    in-memory entities, and return the collapse report. PERSISTS NOTHING — no
    create_entity / accumulate_entity / link_item_to_entity is called, the live
    rows are never mutated. This is what runs on prod to validate the matching
    fixes while prod stays read-only.

    The report (per kind): source row count, would-be entity count, the multi-row
    merges (which rows collapsed onto one entity) and the rows that stayed
    separate, plus a count of reschedule moved-to re-links observed."""
    report = {'user_id': user_id, 'event': {}, 'action': {}}
    # Family org-name context for cross-domain identity (read-only).
    children, watched = None, None
    try:
        children = db.get_user_children(user_id)
    except Exception:
        children = None
    try:
        watched = db.get_user_watched_senders(user_id)
    except Exception:
        watched = None

    def _fetch(kind):
        table = 'pending_events' if kind == 'event' else 'action_items'
        import sqlite3
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                f"SELECT * FROM {table} WHERE user_id = ? "
                f"AND dismissed_at IS NULL", (user_id,))
            return [dict(r) for r in cur.fetchall()]

    for kind in ('event', 'action'):
        try:
            rows = _fetch(kind)
        except Exception as e:
            report[kind] = {'error': f'{type(e).__name__}: {e}'}
            continue
        entities = _resolve_in_memory(rows, kind, children, watched)
        merges, singletons, moved = [], [], 0
        date_reconciliations = []
        for ent in entities:
            if ent.get('_moved'):
                moved += 1
            rec = ent.get('_date_reconciled')
            if rec:
                # A drifted copy was snapped to the authoritative (guide) date.
                date_reconciliations.append({
                    'entity_title': ent.get('title'),
                    'from_date': rec.get('from'),
                    'to_date': rec.get('to'),
                    'members': [_row_label(m, kind)
                                for m in (ent.get('members') or [])],
                })
            members = ent.get('members') or []
            if len(members) > 1:
                merges.append({
                    'entity_title': ent.get('title'),
                    'event_date': ent.get('event_date'),
                    'block_key': ent.get('block_key'),
                    'moved_to_relink': bool(ent.get('_moved')),
                    'date_reconciled': bool(ent.get('_date_reconciled')),
                    'members': [_row_label(m, kind) for m in members],
                })
            else:
                singletons.append(_row_label(members[0], kind) if members
                                  else '(empty)')
        report[kind] = {
            'source_rows': len(rows),
            'would_be_entities': len(entities),
            'rows_collapsed': len(rows) - len(entities),
            'reschedule_relinks': moved,
            'date_reconciliations': date_reconciliations,
            'merges': merges,
            'stayed_separate': singletons,
        }
    return report
