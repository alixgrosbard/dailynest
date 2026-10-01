"""PROACTIVE RECALL — make sure we're picking up all the right emails.

Two complementary nets that answer the founder's question, "what can you do to
ensure we're picking up all the right emails (esp. missed camp emails)?":

  A. DROP REVIEW (review_drops)
     Read our OWN capture_log (every email the scanner saw + its verdict), pull
     the rows we DROPPED, and flag the ones that LOOK school/camp/activity — i.e.
     likely classifier FALSE NEGATIVES. Optionally a cheap AI confirm. The
     RECOVER action then clears their processed_emails dedup record so the next
     scan re-ingests them (the parser stays the precision layer).

  B. COVERAGE CHECK (coverage_report)
     For each child's registered camp/school, did ANY matching mail come through?
     Reuses digest_qa_checks.check_camp_coverage (the same signal the daily QA
     spot-check already uses) rather than reinventing it. Plus the inverse:
     senders we see a lot but ALWAYS drop.

Design notes:
  - Read-only / recoverable. review_drops and coverage_report mutate nothing.
    RECOVER only deletes dedup rows (db.forget_processed_email_ids), never any
    pending_events / action_items — the next scan re-extracts cleanly thanks to
    the parser's fuzzy dedup.
  - flag_drop is a PURE function so the false-negative heuristic is unit-tested
    offline with no DB or LLM.
  - The camp false-negative heuristic deliberately mirrors the scanner's own
    camp force-include signals (SmartScanner._is_camp_sender + the registered-
    camp compressed forms), so "what the review flags" tracks "what the scanner
    would now protect".
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Set


# Generic school/camp/activity vocabulary in a SENDER or SUBJECT that marks a
# dropped email as plausibly kid-related (so dropping it may be a miss).
_KID_CONTEXT_RE = re.compile(
    r'\b('
    r'camp|day\s*camp|sleepaway|overnight\s+camp|counselor|counsellor|camper|bunk|cabin|'
    r'school|academy|elementary|preschool|pre-?k|kindergarten|middle\s+school|pta|pto|'
    r'class(?:room)?|teacher|principal|field\s+trip|field\s+day|recess|'
    r'practice|rehearsal|recital|tryout|tournament|coach|lesson|swim|dance|gymnastics|soccer|'
    r'permission\s+slip|dismissal|drop-?off|pick-?up|parent'
    r')\b', re.I)


def _domain_of(sender: str) -> str:
    m = re.search(r'@([\w.\-]+)', (sender or '').lower())
    return m.group(1) if m else ''


def _kid_name_in_subject(subject: str, kid_names: Set[str]) -> Optional[str]:
    """Return the matching kid name if a registered kid's first name appears as a
    WHOLE WORD in the subject. Guards against short-name substring false hits
    (e.g. 'Bo' inside 'Book') by requiring word boundaries and >=3 chars."""
    s = (subject or '').lower()
    for nm in kid_names:
        nm = (nm or '').strip().lower()
        if len(nm) < 3:
            continue
        if re.search(r'\b' + re.escape(nm) + r'\b', s):
            return nm
    return None


def flag_drop(sender: str, subject: str,
              camp_forms: Set[str], kid_names: Set[str]) -> Optional[str]:
    """PURE: does this dropped email LOOK like a false negative? Returns a short
    human reason string if flagged, else None.

    Flag when ANY of:
      - the SENDER is a camp domain/platform (mirrors SmartScanner._is_camp_sender)
      - the sender domain ends in .edu / contains 'school'/'academy'/'camp'
      - a child's REGISTERED camp token appears in sender/subject
      - a registered kid's first name appears as a whole word in the subject
      - the sender/subject carries generic school/camp/activity vocabulary
    """
    sender = sender or ''
    subject = subject or ''
    blob = f"{sender} {subject}"
    dom = _domain_of(sender)

    # Camp sender identity, kept here so this 2.0 review path does not load
    # the retired scanner just to inspect one domain.
    try:
        from attribution_rules import _CAMP_PLATFORM_ROOTS
        root = '.'.join(dom.split('.')[-2:]) if dom else ''
        is_camp_sender = (root in _CAMP_PLATFORM_ROOTS
                          or bool(re.search(r'camp(?!aign|us)', dom)))
        if is_camp_sender:
            return 'camp sender domain/platform'
    except Exception:
        pass

    if dom:
        if dom.endswith('.edu'):
            return 'school (.edu) sender'
        if 'school' in dom or 'academy' in dom or 'camp' in dom:
            return f'school/camp sender domain ({dom})'

    # Registered camp token (compressed alnum form, same as the scanner).
    if camp_forms:
        text = re.sub(r'[^a-z0-9]', '', blob.lower())
        if any(f and f in text for f in camp_forms):
            return 'matches a registered camp on file'

    # Registered kid's first name in subject.
    hit = _kid_name_in_subject(subject, kid_names)
    if hit:
        return f"kid name in subject ({hit})"

    # Generic school/camp/activity vocabulary.
    if _KID_CONTEXT_RE.search(blob):
        return 'school/camp/activity wording'

    return None


def _camp_forms_for(children: List[Dict]) -> Set[str]:
    """Compressed alnum forms of every registered camp, matching the scanner's
    _camp_compressed_forms (split on ,/;/'and', keep pieces >= 6 chars)."""
    forms: Set[str] = set()
    for ch in (children or []):
        raw = ch.get('camp') or ''
        for piece in re.split(r'[;,/]| and ', raw):
            pc = re.sub(r'[^a-z0-9]', '', piece.lower())
            if len(pc) >= 6:
                forms.add(pc)
    return forms


def _kid_names_for(children: List[Dict]) -> Set[str]:
    """Registered kids' FIRST names, lowercased."""
    out: Set[str] = set()
    for ch in (children or []):
        nm = (ch.get('name') or '').strip().split()
        if nm:
            out.add(nm[0].lower())
    return out


def review_drops(db, user_id: str, days: int = 30,
                 llm_call: Optional[Callable[[str, str], bool]] = None,
                 limit: int = 500) -> List[Dict]:
    """NET A. Read this user's DROPPED capture_log rows and return the ones that
    look like likely classifier false negatives (probably-missed emails).

    Each returned dict: {gmail_id, sender, subject, tier, reason, why}
      - reason: why the SCANNER dropped it (from capture_log)
      - why:    why WE think it might be a miss (from flag_drop)

    llm_call: optional cheap confirmer. Signature (sender, subject) -> bool
      ("is this about a child's school/camp/activity?"). When supplied, a flag is
      kept only if it returns True — lets us trade a few cents for precision.
      Read-only: nothing here mutates the DB.
    """
    children = []
    try:
        children = db.get_user_children(user_id) or []
    except Exception:
        children = []
    camp_forms = _camp_forms_for(children)
    kid_names = _kid_names_for(children)

    try:
        rows = db.get_capture_log_for_user(user_id, verdict='dropped', limit=limit)
    except Exception:
        rows = []

    flagged: List[Dict] = []
    for r in rows:
        sender = r.get('sender') or ''
        subject = r.get('subject') or ''
        why = flag_drop(sender, subject, camp_forms, kid_names)
        if not why:
            continue
        if llm_call is not None:
            try:
                if not llm_call(sender, subject):
                    continue
            except Exception:
                # Fail-open on the optional confirm: keep the heuristic flag.
                pass
        flagged.append({
            'gmail_id': r.get('gmail_id'),
            'sender': sender,
            'subject': subject,
            'tier': r.get('tier'),
            'reason': r.get('reason'),
            'why': why,
        })
    return flagged


def _events_for_coverage(db, user_id: str) -> List[Dict]:
    """Pull this user's ingested events + to-dos in the shape
    digest_qa_checks.check_camp_coverage expects (camp_label/title/task +
    source_sender/source_subject + kid_name). Fail-open to []."""
    out: List[Dict] = []
    try:
        import sqlite3
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT title, child_name, source_sender, source_subject "
                "FROM pending_events WHERE user_id = ?", (user_id,))
            for r in cur.fetchall():
                out.append({'title': r['title'], 'kid_name': r['child_name'],
                            'source_sender': r['source_sender'],
                            'source_subject': r['source_subject']})
        # action_items may or may not carry source columns; read defensively.
        # The probe and the fallback each get their own connection: on
        # Postgres a failed statement aborts the whole transaction, so a
        # fallback issued on the same connection would die with it (and take
        # the events read above with it).
        actions: List[Dict] = []
        try:
            with db._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    "SELECT task, child_name, source_sender, source_subject "
                    "FROM action_items WHERE user_id = ?", (user_id,))
                for r in cur.fetchall():
                    actions.append({'task': r['task'], 'kid_name': r['child_name'],
                                    'source_sender': r['source_sender'],
                                    'source_subject': r['source_subject']})
        except Exception:
            actions = []
            with db._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    "SELECT task, child_name FROM action_items WHERE user_id = ?",
                    (user_id,))
                for r in cur.fetchall():
                    actions.append({'task': r['task'], 'kid_name': r['child_name']})
        out.extend(actions)
    except Exception:
        return []
    return out


def _always_dropped_senders(db, user_id: str, min_drops: int = 3) -> List[Dict]:
    """Senders we've seen >= min_drops times in capture_log and NEVER captured.
    A loud always-dropped sender is a candidate the classifier may be wrong on."""
    seen: Dict[str, Dict[str, int]] = {}
    try:
        rows = db.get_capture_log_for_user(user_id, limit=2000)
    except Exception:
        rows = []
    for r in rows:
        snd = (r.get('sender') or '').strip().lower()
        if not snd:
            continue
        bucket = seen.setdefault(snd, {'dropped': 0, 'captured': 0})
        if (r.get('verdict') or '') == 'captured':
            bucket['captured'] += 1
        else:
            bucket['dropped'] += 1
    out = []
    for snd, c in seen.items():
        if c['captured'] == 0 and c['dropped'] >= min_drops:
            out.append({'sender': snd, 'drops': c['dropped']})
    out.sort(key=lambda x: -x['drops'])
    return out


def _domain_of_sender(sender: str) -> str:
    m = re.search(r'@([\w.\-]+)', (sender or '').lower())
    return m.group(1).rstrip('.>') if m else ''


def detected_camp_gaps(db, user_id: str) -> List[Dict]:
    """DETECTION-DRIVEN coverage (2026-06-13). The founder's insight: 99% of
    families never filled children.camp, so the registered-camp coverage check
    above is near-dead for them. Instead, for each camp we've DETECTED from the
    family's OWN inbox (detected_camps), check whether that domain's recent mail
    is being DROPPED by the scanner — if it is, that's an actionable coverage
    gap (a camp we KNOW the family is enrolled in whose mail we're losing).

    Returns [{domain, camp_name, dropped, captured, message}] for detected camps
    with >= 1 recent drop and no offsetting capture. Read-only. Fail-open to [].
    Requires db.get_detected_camps + get_capture_log_for_user (so it no-ops
    silently on fake DBs in tests that don't provide them)."""
    if not (hasattr(db, 'get_detected_camps')
            and hasattr(db, 'get_capture_log_for_user')):
        return []
    try:
        detected = db.get_detected_camps(user_id) or []
    except Exception:
        return []
    if not detected:
        return []
    # Tally per-domain capture vs drop from our own log.
    try:
        rows = db.get_capture_log_for_user(user_id, limit=2000) or []
    except Exception:
        rows = []
    tally: Dict[str, Dict[str, int]] = {}
    for r in rows:
        dom = _domain_of_sender(r.get('sender') or '')
        if not dom:
            continue
        b = tally.setdefault(dom, {'dropped': 0, 'captured': 0})
        if (r.get('verdict') or '') == 'captured':
            b['captured'] += 1
        else:
            b['dropped'] += 1

    out: List[Dict] = []
    for c in detected:
        dom = (c.get('domain') or '').lower()
        if not dom:
            continue
        b = tally.get(dom, {'dropped': 0, 'captured': 0})
        # A gap = recent mail from this KNOWN camp is being dropped and we have
        # no offsetting capture. (Captured-and-dropped mix is fine — at least
        # some is getting through; the always-dropped pattern is the problem.)
        if b['dropped'] >= 1 and b['captured'] == 0:
            name = c.get('camp_name') or dom
            out.append({
                'domain': dom,
                'camp_name': name,
                'dropped': b['dropped'],
                'captured': b['captured'],
                'message': (f"{name} ({dom}) looks like a camp this family is "
                            f"enrolled in, but {b['dropped']} of its recent "
                            "emails were dropped and none captured."),
                'severity': 'high',
            })
    return out


def coverage_report(db, user_id: str, days: int = 60) -> Dict:
    """NET B. Proactively detect missing camp/school senders for a user.

    Returns:
      {
        'detected_camp_gaps': [ {domain, camp_name, dropped, message} ... ],
            # PRIMARY: camp DETECTED from the inbox whose mail is being dropped.
            # This is the 99%-case signal — it doesn't need children.camp filled.
        'camp_coverage_gaps': [ {camp, kid, message} ... ],
            # ADDITIONAL: REGISTERED camp on file with no ingested mail. Kept for
            # the minority who fill the field; detection is primary.
        'always_dropped_senders': [ {sender, drops} ... ],  # loud + never captured
      }

    Detection (detected_camp_gaps) is the primary basis; registered-camp gaps
    (check_camp_coverage) remain as an additional source. Read-only.
    """
    try:
        children = db.get_user_children(user_id) or []
    except Exception:
        children = []

    gaps: List[Dict] = []
    try:
        from digest_qa_checks import check_camp_coverage
        events = _events_for_coverage(db, user_id)
        # Captured-mail evidence lets check_camp_coverage split 'no mail' from
        # 'mail captured but nothing extracted' (the Horace Mann state). Pass the
        # senders/subjects we've CAPTURED so a camp whose mail arrives but whose
        # dates never extract surfaces as an EXTRACTION gap, not a recall gap.
        captured_camp_mail = _captured_camp_mail(db, user_id)
        findings = check_camp_coverage(children, events, user=user_id,
                                       captured_camp_mail=captured_camp_mail)
        for f in findings:
            # Pull the camp name back out of the finding for a structured field.
            msg = getattr(f, 'message', '') or ''
            m = re.search(r'"([^"]+)"', msg)
            gaps.append({
                'camp': m.group(1) if m else '',
                'message': msg,
                'severity': getattr(f, 'severity', 'high'),
                'check_id': getattr(f, 'check_id', 'camp_coverage_missing'),
            })
    except Exception:
        gaps = []

    return {
        'detected_camp_gaps': detected_camp_gaps(db, user_id),
        'camp_coverage_gaps': gaps,
        'always_dropped_senders': _always_dropped_senders(db, user_id),
    }


def _captured_camp_mail(db, user_id: str) -> List[Dict]:
    """Camp-tier CAPTURED mail from the capture log — {sender, subject} for each
    email captured by a camp force-include tier (camp_recall / camp_detected /
    registered). This is the evidence that lets the coverage check tell 'no mail'
    from 'mail captured but nothing extracted'. Read-only; fail-open to []."""
    try:
        rows = db.get_capture_log_for_user(user_id, limit=2000) or []
    except Exception:
        return []
    camp_tiers = {'camp_recall', 'camp_detected'}
    out: List[Dict] = []
    for r in rows:
        if (r.get('verdict') or '') != 'captured':
            continue
        if (r.get('tier') or '') not in camp_tiers:
            continue
        out.append({'sender': r.get('sender') or '',
                    'subject': r.get('subject') or ''})
    return out


def recall_rescan(scanner, db, user_id: str, days: int = 35) -> Dict:
    """NET C. Run the scanner over a WIDER window than the daily 24h scan and
    report which kid-related emails are NOT yet in processed_emails — i.e. mail
    that arrived during a daily-scan gap (or future-dated and never re-scanned)
    and would be newly captured.

    Read-only by itself: it classifies + diffs against processed_emails but does
    NOT run the parser or send anything. (The scanner's scan() persists
    processed_emails as a side effect of its normal classify pass; the wider
    window is what surfaces the gap. The RECOVER action — clearing dedup so the
    NEXT digest scan re-extracts — is forget_processed_email_ids.)

    scanner: any object with .scan(hours_back) -> [ {id, sender, subject} ... ]
             (SmartScanner in prod; injected fake in tests).
    days: clamped to [1, 90]. processed_emails dedup keeps a wide window cheap.
    """
    days = max(1, min(int(days or 35), 90))
    try:
        kid_emails = scanner.scan(hours_back=days * 24) or []
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}', 'newly_capturable': []}

    newly = []
    for e in kid_emails:
        gid = e.get('id') or e.get('gmail_id')
        if not gid:
            continue
        try:
            already = db.is_email_processed(gid, user_id)
        except Exception:
            already = False
        if already:
            continue
        newly.append({
            'gmail_id': gid,
            'sender': e.get('sender'),
            'subject': e.get('subject'),
        })
    return {
        'window_days': days,
        'kid_related_in_window': len(kid_emails),
        'newly_capturable': newly,
    }
