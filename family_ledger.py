"""THE RELATIONSHIP LEDGER — org identity + evidence semantics (pure core).

The Ledger answers the question the parent can answer instantly and the
pipeline never could: "does this family actually USE this organization?"
One row per piece of evidence in the `family_ledger` table (database.py);
membership is EXISTS(unrevoked enrollment-grade row) — no threshold, no decay,
no aggregator. One receipt outweighs fifty newsletters by construction.

This module is PURE: no env reads, no I/O, no DB, never raises. It owns:
  * org identity  — org_key_for / registrable_root / ledger_orgs_for_email.
    Two-tier key: domain-keyed ('d:<root>') when the sender itself carries the
    org's identity; name-keyed ('n:<sorted-distinctive-tokens>') when the org
    is named only in content (a Square receipt for "Dance with Miss Rachel").
    None when the email cannot identify an org at all — a personal gmail or a
    payment processor with no readable program name writes NO ledger row.
  * evidence semantics — ENROLLMENT_GRADE_KINDS, per-kind strengths (audit
    only; no consumer reads strength — do NOT build scoring on it).
  * the evidence CLASSIFIER prompt + strict fail-CLOSED parser. The classifier
    asks ONE question (does this email only make sense if the family has
    ALREADY committed to this org?) instead of matching phrases. The model
    call itself is injected (llm_call) so this module stays offline-testable.
  * augment_children_with_ledger — the pure seam consumer 2 uses to hand
    ledger-bound program names to enrollment_attribution.resolve_enrolled_kids.

THE GMAIL ABSTAIN RULE (the single most dangerous failure mode): a sender at a
personal domain (gmail/yahoo/... — sender_utils.PERSONAL_EMAIL_DOMAINS) or a
multi-tenant platform (sender_utils.PLATFORM_DENYLIST) NEVER produces a
domain-keyed entry. The founder's school mail arrives from other parents'
personal gmails with the org only in the subject ("P+T Weekly Announcements");
the Ledger deliberately ABSTAINS there — that case belongs to the North Star's
school zero-miss tier, not to the Ledger. Keying freemail would bind every
personal sender in the inbox. Pinned in tests/test_family_ledger.py.

Never-guess: kid_name is only ever written from a LITERAL registered-name
match in the evidence email (kid_names_confirmed_in_text); the classifier's
kid_names output is intersected with the roster AND re-verified against the
text before write. NULL kid propagates to UNLABELED rendering, never 'Family'.

Flags (read by CONSUMERS, at call time — never here): LEDGER_ENABLED (master),
LEDGER_JUDGE_ORGS, LEDGER_KID_ATTRIBUTION, LEDGER_BEATS_MARKETING,
LEDGER_WRITE_ENABLED — all default OFF, all chained to the master in
/admin/flags. OFF = byte-identical everywhere.
"""

import json
import re
from email.utils import parsedate_to_datetime

from sender_utils import (extract_domain, is_personal_domain,
                          is_platform_domain)
from org_canonical import (_distinctive_tokens, _sender_verify_tokens,
                           _tokens_verifiable)

__all__ = [
    'ENROLLMENT_GRADE_KINDS', 'EVIDENCE_KINDS', 'KIND_STRENGTH',
    'registrable_root', 'org_key_for', 'ledger_orgs_for_email',
    'org_names_from_entries', 'kids_bound_to_org',
    'family_uses_org_entries', 'augment_children_with_ledger',
    'kid_names_confirmed_in_text', 'parse_evidence_date',
    'EVIDENCE_CLASSIFIER_PROMPT', 'build_classifier_input',
    'parse_classifier_verdicts', 'classify_evidence',
]

# Any ONE of these proves the family tie ("one proof, permanent until
# contradicted"). 'mention' is deliberately NOT here: it only completes the
# org->kid binding on an org whose family tie is already proven.
ENROLLMENT_GRADE_KINDS = frozenset(
    {'payment', 'registration', 'waiver', 'assignment'})

EVIDENCE_KINDS = ENROLLMENT_GRADE_KINDS | {'mention'}

# Fixed per-kind constants, written for audit + forward-compatibility only.
# NO consumer reads strength — the semantics are binary. Do not build a
# scoring model on this (the confidence-arithmetic mistake camp_detection
# already made).
KIND_STRENGTH = {'payment': 1.0, 'registration': 1.0,
                 'waiver': 0.9, 'assignment': 0.9, 'mention': 0.2}

# Second-level labels under a 2-char ccTLD that mean "the real root is one
# label deeper" (co.uk, ac.uk ...). Deliberately tiny. k12 has its own rule.
_MULTI_TLD_SLD = frozenset({'co', 'com', 'net', 'org', 'ac', 'edu', 'gov'})

# Tokens that carry no ORG IDENTITY in a name key. Three grammatical classes,
# not an org list: (1) function words — 'Dance with Miss Rachel' keys
# n:dance-rachel, and a key including 'with' would fragment one org across
# phrasings; (2) honorifics — 'Miss'/'Mr' title a person, they don't name an
# org; (3) email-genre words — 'Weekly Announcements', 'Newsletter', 'Update'
# describe the MAIL, not the sender ("P+T Weekly Announcements" is a subject
# line, and an org key minted from it would name-match every newsletter in
# the inbox; the P+T specimen must yield None — the gmail abstain pin's
# name-key half). Complements org_canonical._GENERIC_TOKENS, which was built
# for camp/program names and lacks the email-genre class.
_NAME_KEY_STOPWORDS = frozenset({
    # function words
    'with', 'without', 'from', 'into', 'per', 'via',
    # honorifics
    'miss', 'mister', 'mr', 'mrs', 'ms', 'dr',
    # email-genre words
    'weekly', 'monthly', 'daily', 'annual',
    'announcement', 'announcements', 'newsletter', 'newsletters',
    'news', 'update', 'updates', 'reminder', 'reminders',
    'digest', 'bulletin', 'notice', 'notices', 'email', 'emails',
})


def parse_evidence_date(raw):
    """Normalize a Gmail message's raw Date header (RFC 2822, e.g.
    'Sun, 02 Aug 2026 18:37:48 +0000 (UTC)') into an ISO 8601 string for
    evidence_date. Both call sites (smart_scanner.py, family_ledger_lookback.py)
    used to pass the header straight through unparsed -- SQLite's dynamic
    typing stored it silently, but a real TIMESTAMP column rejects it outright
    (found 2026-08-11 as 140 skipped family_ledger rows in a Postgres
    rehearsal backfill, all failing on the trailing '(UTC)'/'(EDT)'/etc.
    zone-name suffix that parsedate_to_datetime handles but Postgres's
    parser doesn't). Never raises -- an evidence row with no date is fine
    (the column is nullable and nothing sorts on it), a row silently dropped
    at insert time is not."""
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt is None:
            return None
        return dt.isoformat()
    except Exception:  # noqa: BLE001 — module contract is "never raises"
        return None


def _org_name_tokens(name):
    """The distinctive, identity-bearing tokens of an org name (org_canonical's
    distinctive-token rule minus grammar/honorifics). Empty for an all-generic
    name ('Summer Camp') — such a name can never key or match anything."""
    return {t for t in _distinctive_tokens(name) if t not in _NAME_KEY_STOPWORDS}


def registrable_root(domain):
    """The registrable root of a domain: 'mail.ramapocamp.com' (already
    collapsed by extract_domain) / 'events.ramapocamp.com' -> 'ramapocamp.com';
    'school.k12.ny.us' keeps its whole district identity (k12 rule).
    Pure string work; '' in -> '' out."""
    try:
        d = (domain or '').lower().strip().strip('.')
        if not d:
            return ''
        parts = [p for p in d.split('.') if p]
        if len(parts) <= 2:
            return d
        if 'k12' in parts:
            idx = parts.index('k12')
            return '.'.join(parts[max(0, idx - 1):])
        if len(parts[-1]) == 2 and parts[-2] in _MULTI_TLD_SLD:
            return '.'.join(parts[-3:])
        return '.'.join(parts[-2:])
    except Exception:
        return ''


def org_key_for(sender, org_name_hint=None):
    """-> (org_key, org_domain|None, org_name|None), or None when this email
    cannot identify an org at all. None means NO LEDGER ROW — that is the
    correct outcome for a personal gmail or a payment processor with no
    readable program name.

    Tier decision: does the sender itself carry the org's identity?
      1. Non-personal, non-platform sender domain whose identity is not
         CONTRADICTED by the org-name hint (hint tokens verifiable against the
         sender, or no hint at all) -> domain-keyed 'd:<registrable-root>'.
      2. Else a hint with >=1 distinctive token -> name-keyed
         'n:<sorted-tokens>'. A Square receipt naming "Dance with Miss Rachel"
         keys n:dance-rachel, never d:squareup.com — the token-verifiability
         test is what removes the need for a payment-processor list.
      3. Else None.
    """
    try:
        hint = (str(org_name_hint).strip()
                if org_name_hint is not None else '')
        hint_toks = _org_name_tokens(hint) if hint else set()
        dom = extract_domain(sender or '')
        if dom and not is_personal_domain(dom) and not is_platform_domain(dom):
            if not hint_toks or _tokens_verifiable(
                    hint_toks, _sender_verify_tokens(sender)):
                root = registrable_root(dom)
                if root:
                    return ('d:' + root, root, hint or None)
        if hint_toks:
            return ('n:' + '-'.join(sorted(hint_toks)), None, hint)
        return None
    except Exception:
        return None


def _sender_display(sender):
    """The display-name part of a sender string (never the address/domain —
    domain identity goes through the domain path, not the text path)."""
    s = (sender or '').strip()
    if '<' in s:
        return s.split('<', 1)[0].strip()
    if '@' in s:
        return ''
    return s


def ledger_orgs_for_email(entries, sender, subject='', title=''):
    """The ledger entries this email belongs to. Two paths:
      * DOMAIN: registrable root of the sender's domain equals the entry's
        org_domain root. Exact, strongest.
      * NAME: EVERY distinctive token of the entry's org_name appears
        word-bounded in sender-display + subject + title. Full subset, not
        any-token — "Dance with Miss Rachel" needs both `dance` and `rachel`
        and can't be triggered by an unrelated email mentioning a Rachel.
    Pure; fail-open to whatever matched so far."""
    out = []
    try:
        dom = extract_domain(sender or '')
        root = registrable_root(dom) if dom else ''
        hay = ' '.join([_sender_display(sender), subject or '',
                        title or '']).lower()
        hay_words = set(re.findall(r'[a-z0-9]+', hay))
        for e in (entries or []):
            if not isinstance(e, dict):
                continue
            edom = registrable_root(e.get('org_domain') or '')
            if edom and root and edom == root:
                out.append(e)
                continue
            toks = _org_name_tokens(e.get('org_name') or '')
            if toks and all(t in hay_words for t in toks):
                out.append(e)
        return out
    except Exception:
        return out


def family_uses_org_entries(entries, org_key):
    """Pure counterpart of db.family_uses_org: True iff any UNREVOKED
    ENROLLMENT-GRADE row carries this org_key. Fifty mentions -> False."""
    try:
        for e in (entries or []):
            if not isinstance(e, dict) or e.get('revoked_at'):
                continue
            if (e.get('org_key') == org_key
                    and (e.get('evidence_kind') or '')
                    in ENROLLMENT_GRADE_KINDS):
                return True
        return False
    except Exception:
        return False


def kids_bound_to_org(entries, org_key):
    """Distinct kid names on unrevoked rows for one org (any kind — a mention
    completes the binding once the family tie exists). Set of stored names."""
    out = set()
    try:
        for e in (entries or []):
            if not isinstance(e, dict) or e.get('revoked_at'):
                continue
            if e.get('org_key') != org_key:
                continue
            k = str(e.get('kid_name') or '').strip()
            if k:
                out.add(k)
        return out
    except Exception:
        return out


def org_names_from_entries(entries, enrollment_only=True):
    """Distinct org names, insertion-ordered, from unrevoked entries. With
    enrollment_only (the default), an org contributes only when it has at
    least one enrollment-grade row — a mention-only org proves no family tie
    and must not be folded into the judge's family-org context."""
    try:
        enrolled = set()
        if enrollment_only:
            for e in (entries or []):
                if (isinstance(e, dict) and not e.get('revoked_at')
                        and (e.get('evidence_kind') or '')
                        in ENROLLMENT_GRADE_KINDS and e.get('org_key')):
                    enrolled.add(e.get('org_key'))
        out, seen = [], set()
        for e in (entries or []):
            if not isinstance(e, dict) or e.get('revoked_at'):
                continue
            if enrollment_only and e.get('org_key') not in enrolled:
                continue
            nm = str(e.get('org_name') or '').strip()
            low = nm.lower()
            if len(nm) >= 3 and low not in seen:
                seen.add(low)
                out.append(nm)
        return out
    except Exception:
        return []


def augment_children_with_ledger(children, entries):
    """Consumer-2 seam: a COPY of the roster where each kid's `activities`
    gains the org names of ledger orgs bound to EXACTLY that kid. The existing
    resolver (enrollment_attribution.resolve_enrolled_kids -> _program_values)
    then does all the matching — no new matcher.

    Never-guess enforcement lives here too:
      * only ENROLLMENT-confirmed orgs augment (family tie proven);
      * an org bound to 2+ kids augments NOBODY (ambiguity abstains);
      * an org bound to no kid augments nobody (NULL stays unlabeled).
    Fail-open: any error returns the roster unchanged."""
    try:
        by_org = {}
        for e in (entries or []):
            if not isinstance(e, dict) or e.get('revoked_at'):
                continue
            k = e.get('org_key')
            if not k:
                continue
            rec = by_org.setdefault(
                k, {'names': [], 'kids': set(), 'enrolled': False})
            nm = str(e.get('org_name') or '').strip()
            if nm and nm not in rec['names']:
                rec['names'].append(nm)
            kid = str(e.get('kid_name') or '').strip()
            if kid:
                rec['kids'].add(kid.split()[0].lower())
            if (e.get('evidence_kind') or '') in ENROLLMENT_GRADE_KINDS:
                rec['enrolled'] = True
        if not by_org:
            return list(children or [])
        out = []
        for c in (children or []):
            if not isinstance(c, dict):
                out.append(c)
                continue
            full = str(c.get('name') or '').strip()
            first = full.split()[0].lower() if full else ''
            extra = []
            if first:
                for rec in by_org.values():
                    if not rec['enrolled'] or len(rec['kids']) != 1:
                        continue
                    if first in rec['kids']:
                        extra.extend(n for n in rec['names'] if n)
            if not extra:
                out.append(c)
                continue
            c2 = dict(c)
            acts = c2.get('activities')
            if isinstance(acts, str) and acts.strip():
                merged = [acts]
            elif isinstance(acts, (list, tuple)):
                merged = list(acts)
            else:
                merged = []
            for n in extra:
                if n not in merged:
                    merged.append(n)
            c2['activities'] = merged
            out.append(c2)
        return out
    except Exception:
        return list(children or [])


def kid_names_confirmed_in_text(candidate_names, children, text):
    """Never-guess gate for kid_name writes: of `candidate_names` (e.g. the
    classifier's kid_names output), return the ROSTER names whose registered
    first name BOTH matches a candidate AND literally appears word-bounded in
    the evidence text. A name the model returned that isn't on the roster, or
    isn't actually in the email, is dropped (-> the caller writes NULL)."""
    out = []
    try:
        low_text = (text or '').lower()
        cand = {str(n or '').strip().split()[0].lower()
                for n in (candidate_names or []) if str(n or '').strip()}
        for c in (children or []):
            full = str((c or {}).get('name') or '').strip() \
                if isinstance(c, dict) else str(c or '').strip()
            if not full:
                continue
            first = full.split()[0]
            if first.lower() not in cand:
                continue
            if re.search(r'\b' + re.escape(first.lower()) + r'\b', low_text):
                if full not in out:
                    out.append(full)
        return out
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Evidence classifier — its own ~40-line prompt, NOT the parser prompt.
# Independently versionable; doesn't perturb extraction. The model call is
# injected (llm_call) so nothing here does I/O. Fail-CLOSED for writes: an
# unparseable response / wrong length / unknown kind yields 'none' verdicts,
# and 'none' writes nothing. The Ledger GRANTS permission (it un-suppresses
# marketing), so a bad grant re-opens the class the marketing rules close.
# ---------------------------------------------------------------------------

EVIDENCE_CLASSIFIER_PROMPT = """\
You decide whether an email is EVIDENCE that a family already has a
relationship with an organization.

The ONE question: does this email only make sense if the family has ALREADY
committed to this organization? An email reporting a completed transaction or
an established standing is evidence. An INVITATION to transact is never
evidence, no matter how personalized or how much registration vocabulary it
carries.

  "Register for Summer Camp — spots filling!"   -> none (invitation)
  "Your registration is confirmed"              -> registration (standing)

Kinds:
  payment      money moved from the family to the org
  registration the org confirms the family or child holds a spot
  waiver       the family signed or submitted something (waiver, policy
               agreement, medical form, handbook acknowledgment). A
               PARENT-ONLY signature still proves the FAMILY tie.
  assignment   the org placed the child into a unit (class, section, bunk,
               team, teacher, roster)
  none         everything else, including all marketing and all invitations

Also return:
  org_name   the organization this email is FROM or ABOUT, as the email itself
             states it. Never invent a name; return "" if the email does not
             state one.
  kid_names  any child first names the email states. Never infer a child from
             the program, the grade, or the parent's name. [] when none.
  confidence high | low. Use low whenever you are unsure. Only high is stored.

Return STRICT JSON, one object per input email, in input order:
[{"kind":..., "org_name":..., "kid_names":[...], "confidence":...}]
"""

# Per-email body budget for classifier input.
CLASSIFIER_BODY_CHARS = 1200

_NONE_VERDICT = {'kind': 'none', 'org_name': '', 'kid_names': [],
                 'confidence': 'low'}


def build_classifier_input(emails):
    """The user-message block for one classifier batch: sender, subject,
    first CLASSIFIER_BODY_CHARS chars of body per email."""
    lines = []
    for i, em in enumerate(emails or [], 1):
        em = em or {}
        body = str(em.get('body') or em.get('snippet') or '')
        lines.append(
            f"EMAIL {i}\n"
            f"FROM: {str(em.get('sender') or '')[:300]}\n"
            f"SUBJECT: {str(em.get('subject') or '')[:300]}\n"
            f"BODY: {body[:CLASSIFIER_BODY_CHARS]}\n")
    return '\n'.join(lines)


def parse_classifier_verdicts(text, expected_n):
    """STRICT parser, fail-CLOSED: returns exactly expected_n verdict dicts or
    []. Any malformation — no JSON array, wrong length, non-dict element, an
    unrecognized kind (including 'mention', which this classifier never
    produces) — voids the WHOLE batch, and a void batch writes nothing."""
    try:
        m = re.search(r'\[.*\]', text or '', re.DOTALL)
        if not m:
            return []
        data = json.loads(m.group(0))
        if not isinstance(data, list) or len(data) != int(expected_n):
            return []
        out = []
        for v in data:
            if not isinstance(v, dict):
                return []
            kind = str(v.get('kind') or '').strip().lower()
            if kind not in ('payment', 'registration', 'waiver',
                            'assignment', 'none'):
                return []
            kn = v.get('kid_names')
            if not isinstance(kn, list):
                kn = []
            out.append({
                'kind': kind,
                'org_name': str(v.get('org_name') or '').strip(),
                'kid_names': [str(x).strip() for x in kn if str(x).strip()],
                'confidence': str(v.get('confidence') or '').strip().lower(),
            })
        return out
    except Exception:
        return []


def classify_evidence(emails, llm_call, batch_size=10):
    """Classify emails into evidence verdicts, batched. `llm_call(prompt_text)
    -> raw model text` is injected by the caller (which owns the client, the
    model name and the flag). Returns a verdict list ALIGNED with `emails`;
    any failed/unparseable batch degrades to all-'none' for that batch
    (fail-closed: nothing gets written), never raises."""
    out = []
    try:
        emails = list(emails or [])
        bs = max(1, int(batch_size or 10))
        for i in range(0, len(emails), bs):
            batch = emails[i:i + bs]
            verdicts = []
            try:
                text = llm_call(
                    EVIDENCE_CLASSIFIER_PROMPT + '\n\n'
                    + build_classifier_input(batch))
                verdicts = parse_classifier_verdicts(text, len(batch))
            except Exception:
                verdicts = []
            if len(verdicts) != len(batch):
                verdicts = [dict(_NONE_VERDICT) for _ in batch]
            out.extend(verdicts)
        return out
    except Exception:
        while len(out) < len(list(emails or [])):
            out.append(dict(_NONE_VERDICT))
        return out
