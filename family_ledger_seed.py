"""FREE ledger seeding — no AI, no Gmail, pure DB (build spec section 4a).

Populates the Relationship Ledger from three sources the system ALREADY
trusts, so night one yields an auditable Ledger for the whole fleet at zero
marginal cost:

  detected_camps (unrevoked)           -> 'registration', source
                                          'camp_detection', kid NULL.
                                          Its detection bar already requires
                                          enrollment-grade evidence
                                          (camp_detection.py docstring).
  children.school (non-empty)          -> 'assignment', NAME-keyed, kid = that
                                          child. The parent typed it; a
                                          declared relationship. NOTE the North
                                          Star: school has its own zero-miss
                                          tier — school entries are
                                          ADDITIVE-ONLY and must never become a
                                          gate for school mail.
  sender_kid_bindings source=correction-> 'mention', kid = bound kid. A user
                                          correction is authoritative for the
                                          org->kid BINDING; it is deliberately
                                          NOT enrollment-grade (a correction
                                          proves who the mail is about, not
                                          that money moved), so it never
                                          un-suppresses marketing by itself.

Idempotent: every write goes through db.add_ledger_evidence (INSERT OR IGNORE
against idx_family_ledger_dedup), so re-running the seed inserts nothing new.
Dry-run default; execute=True writes. Personal/platform domains are refused at
the key step by org_key_for — a correction recorded against gmail.com can
never mint a gmail-keyed org.
"""

from typing import Dict, List

import family_ledger as fl


def seed_candidates_for_user(db, user_id: str) -> List[Dict]:
    """The rows the free seed WOULD write for one user (pure read)."""
    out: List[Dict] = []

    # 1. detected_camps — enrollment-grade by its own detection bar.
    try:
        for dc in (db.get_detected_camps(user_id) or []):
            domain = (dc.get('domain') or '').strip().lower()
            if not domain:
                continue
            # Key detected camps by DOMAIN — domain identity is the thing the
            # detection actually proved (the scanner force-includes by
            # domain). camp_name rides along as the audit label without a
            # verification gate (it is never rendered from here). A camp
            # detected on a personal/platform domain ABSTAINS: multi-tenant
            # domains would match every family on the platform.
            keyinfo = fl.org_key_for(f'x@{domain}', None)
            if not keyinfo:
                continue
            org_key, org_domain, _ = keyinfo
            out.append({
                'org_key': org_key, 'org_domain': org_domain,
                'org_name': (str(dc.get('camp_name') or '').strip() or None),
                'evidence_kind': 'registration',
                'evidence_sender': domain,
                'evidence_subject': None,
                'evidence_date': dc.get('first_seen'),
                'kid_name': None,
                'source': 'camp_detection',
            })
    except Exception as e:  # noqa: BLE001 — seed is best-effort per source
        print(f"[ledger-seed] detected_camps read failed for "
              f"{user_id[:8]}: {e}")

    # 2. children.school — a declared relationship, name-keyed (no domain
    # known from the settings field), kid = that child.
    try:
        for c in (db.get_user_children(user_id) or []):
            name = str(c.get('name') or '').strip()
            school = str(c.get('school') or '').strip()
            if not name or not school:
                continue
            keyinfo = fl.org_key_for('', school)
            if not keyinfo:
                continue  # all-generic name ('School') keys nothing
            org_key, org_domain, org_name = keyinfo
            out.append({
                'org_key': org_key, 'org_domain': org_domain,
                'org_name': org_name or school,
                'evidence_kind': 'assignment',
                'evidence_sender': None, 'evidence_subject': None,
                'evidence_date': None,
                'kid_name': name,
                'source': 'children_school',
            })
    except Exception as e:  # noqa: BLE001
        print(f"[ledger-seed] children read failed for {user_id[:8]}: {e}")

    # 3. correction-sourced sender_kid_bindings — authoritative kid binding,
    # mention-grade (no family-tie grant).
    try:
        bindings = {}
        if hasattr(db, 'get_user_corrected_bindings'):
            bindings = db.get_user_corrected_bindings(user_id) or {}
        for domain, kids in bindings.items():
            keyinfo = fl.org_key_for(f'x@{(domain or "").strip().lower()}',
                                     None)
            if not keyinfo:
                continue  # personal/platform domain -> abstain
            org_key, org_domain, org_name = keyinfo
            for kid in sorted({str(k or '').strip() for k in (kids or set())}):
                if not kid:
                    continue
                out.append({
                    'org_key': org_key, 'org_domain': org_domain,
                    'org_name': None,
                    'evidence_kind': 'mention',
                    'evidence_sender': domain, 'evidence_subject': None,
                    'evidence_date': None,
                    'kid_name': kid,
                    'source': 'correction_binding',
                })
    except Exception as e:  # noqa: BLE001
        print(f"[ledger-seed] corrected bindings read failed for "
              f"{user_id[:8]}: {e}")

    return out


def seed_ledger_for_user(db, user_id: str, execute: bool = False) -> Dict:
    """Seed (or dry-run) the free sources for one user. Bounded, reporting,
    idempotent. Dry-run reads everything and writes nothing."""
    report = {
        'user_id': user_id,
        'executed': bool(execute),
        'candidates': 0,
        'inserted': 0,
        'skipped_existing': 0,
        'by_source': {},
        'rows': [],
    }
    candidates = seed_candidates_for_user(db, user_id)
    report['candidates'] = len(candidates)
    for cand in candidates:
        src = cand.get('source') or '?'
        report['by_source'][src] = report['by_source'].get(src, 0) + 1
        row = {k: cand.get(k) for k in
               ('org_key', 'org_name', 'evidence_kind', 'kid_name', 'source')}
        if execute:
            inserted = db.add_ledger_evidence(
                user_id=user_id,
                org_key=cand['org_key'],
                evidence_kind=cand['evidence_kind'],
                org_domain=cand.get('org_domain'),
                org_name=cand.get('org_name'),
                evidence_email_id=None,
                evidence_subject=cand.get('evidence_subject'),
                evidence_sender=cand.get('evidence_sender'),
                evidence_date=cand.get('evidence_date'),
                kid_name=cand.get('kid_name'),
                source=cand['source'])
            row['inserted'] = bool(inserted)
            if inserted:
                report['inserted'] += 1
            else:
                report['skipped_existing'] += 1
        report['rows'].append(row)
    return report
