"""Daily OLD-vs-NEW digest comparator — joins the Spot-Check QA email.

For each radar_preview.PREVIEW_ALLOWLIST account with BOTH a fresh shipped
snapshot (radar_run_snapshots, <= MAX_SNAPSHOT_AGE_HOURS old) and a populated
radar store, this reuses radar_shadow end-to-end — project_radar_items
anchored to the snapshot's meta.today, then diff_digests — and reduces the
diff to a founder-readable verdict line per account plus a GREEN/YELLOW/RED
roll-up. Continuous evidence of whether the NEW Radar engine covers what
production actually shipped, delivered inside the existing daily QA email
(digest_qa.build_qa_report renders the section).

Roll-up semantics (per radar_shadow's documented alarm rule — watch
missing + merged_differently, never missing alone):

  * GREEN  — at least one account compared, ZERO missing and ZERO
             merged_differently across all of them.
  * RED    — any missing item anywhere (the never-drop alarm).
  * YELLOW — no missing but merge groups need eyes, or nothing could be
             compared at all (no evidence is not parity).

TEMPORAL/STATUS SKEW (same caveat as /admin/radar/shadow-diff): the shipped
snapshot is point-in-time at send; the radar side is the CURRENT
status='active' rows. An item dismissed/completed AFTER the send shows as
missing here without being a real drop — the rendered section carries a
skew note saying so.

Cheap by design: pure local DB reads, no LLM, no network. Fail-open
throughout: per-account failures become skip rows, persistence failures are
swallowed, and digest_qa wraps the whole run so a comparator crash can
never block the QA email.

Persistence: each compared account's result dict is appended to the
radar_compare_results table (db.add_radar_compare_result) so week-over-week
trend is queryable later.
"""

from datetime import datetime, timedelta

# Same freshness bar as digest_qa.MAX_DIGEST_AGE_HOURS (not imported —
# digest_qa imports THIS module; keep the dependency one-way).
MAX_SNAPSHOT_AGE_HOURS = 36

_TITLE_MAX = 40       # truncation for titles quoted in the email
_TITLES_SHOWN = 5     # titles listed per account before "+N more"


def _parse_ts(stamp):
    """Parse a created_at stamp ('YYYY-MM-DD HH:MM:SS', ISO-T, date-only).
    Returns datetime or None — never raises."""
    s = str(stamp or '').strip().replace('T', ' ')
    for fmt, width in (('%Y-%m-%d %H:%M:%S', 19), ('%Y-%m-%d %H:%M', 16),
                       ('%Y-%m-%d', 10)):
        try:
            return datetime.strptime(s[:width], fmt)
        except ValueError:
            continue
    return None


def _is_fresh(created_at, now, max_age_hours=MAX_SNAPSHOT_AGE_HOURS):
    """True when created_at falls within max_age_hours of `now` (both UTC —
    radar_run_snapshots.created_at is CURRENT_TIMESTAMP). Unparseable
    stamps count as stale: rather skip than compare against unknown age."""
    dt = _parse_ts(created_at)
    if dt is None or now is None:
        return False
    return (now - dt) <= timedelta(hours=max_age_hours)


def _short_user(user):
    u = (user or '').strip()
    return u.split('@')[0] if '@' in u else (u or 'someone')


def _short_title(title):
    t = str(title or '').strip() or '(untitled)'
    return t if len(t) <= _TITLE_MAX else t[:_TITLE_MAX] + '...'


def _titles_of(dicts):
    return [_short_title(d.get('title')) for d in dicts if isinstance(d, dict)]


def compare_account(snapshot, radar_rows, item_sources=None):
    """Pure per-account compare: project the radar rows with radar_shadow
    (anchored to the snapshot's meta.today so both sides bucket against the
    same run day) and diff against the shipped snapshot items. Returns a
    flat JSON-serializable result row (the persisted trend record).

    SOURCE-OVERLAP PRE-PASS (recalibration, 2026-06-12): the rebuilt engine
    RENAMES and CONSOLIDATES — six TRP fragments map to one renamed radar
    row, so title alignment alone scored "matched 3 of 29, 20 missing" on a
    digest the radar fully covered. `item_sources` (radar item_id -> set of
    linked observations' source_email_ids, from
    db.get_source_ids_for_radar_items) lets a shipped item whose
    source_email_id fed ANY radar item count as COVERED
    (kind 'covered_by_source') before title matching. Only shipped items
    with NO source-covered radar item proceed to the title diff and can be
    'missing'. Result splits: covered_by_source / title_matched / missing /
    merged; `matched` stays the headline total (source + title) so the
    roll-up math and trend rows read the same way as before."""
    from radar_shadow import project_radar_items, diff_digests
    digest = snapshot.get('digest_json') or {}
    shipped = [i for i in (digest.get('items') or []) if isinstance(i, dict)]
    today = (digest.get('meta') or {}).get('today')

    # Source-overlap coverage: union of every radar item's observation
    # source ids. Restricted to the radar rows actually being compared.
    radar_source_ids = set()
    if item_sources:
        for row in (radar_rows or []):
            if not isinstance(row, dict):
                continue
            for sid in (item_sources.get(row.get('item_id')) or ()):
                if sid:
                    radar_source_ids.add(str(sid))

    covered_by_source = []
    to_title_match = []
    for item in shipped:
        sid = str(item.get('source_email_id') or '').strip()
        if sid and sid in radar_source_ids:
            covered_by_source.append(item)
        else:
            to_title_match.append(item)

    radar_items = project_radar_items(radar_rows, today=today)
    diff = diff_digests(radar_items, to_title_match)
    s = diff['summary']

    # Titles for the email: missing = the never-drop alarm, merged = the
    # "needs eyes" groups (a merge can hide a true drop — see radar_shadow).
    merged_titles = []
    for group in diff['merged_differently']:
        shipped_side = group.get('shipped')
        if isinstance(shipped_side, list):
            merged_titles += _titles_of(shipped_side)
        elif isinstance(shipped_side, dict):
            merged_titles += _titles_of([shipped_side])

    return {
        'user': (snapshot.get('user_email') or '').strip(),
        'snapshot_id': snapshot.get('snapshot_id'),
        'snapshot_created_at': snapshot.get('created_at'),
        'today': today,
        'shipped_count': len(shipped),
        'radar_count': s['radar_count'],
        # headline total: source-covered + title-matched
        'matched': s['matched'] + len(covered_by_source),
        'covered_by_source': len(covered_by_source),
        'title_matched': s['matched'],
        'missing': s['missing'],
        'extra': s['extra'],
        'date_mismatch': s['date_mismatch'],
        'merged_differently': s['merged_differently'],
        'missing_titles': _titles_of(diff['missing']),
        'merged_titles': merged_titles,
    }


def _rollup(accounts):
    """Reduce per-account rows to the topline + GREEN/YELLOW/RED status."""
    compared = len(accounts)
    covered = sum(1 for a in accounts
                  if not a['missing'] and not a['merged_differently'])
    total_missing = sum(a['missing'] for a in accounts)
    total_merged = sum(a['merged_differently'] for a in accounts)
    if total_missing > 0:
        status = 'RED'
    elif compared and total_merged == 0:
        status = 'GREEN'
    else:
        # merged groups need eyes, or nothing compared (no evidence != parity)
        status = 'YELLOW'
    return {
        'status': status,
        'compared': compared,
        'covered': covered,
        'total_missing': total_missing,
        'total_merged': total_merged,
    }


def _persist(db, now, accounts):
    """Append each account row to radar_compare_results for trend queries.
    Best-effort: a DB without the method, or a failing insert, never breaks
    the comparison (the email is the primary deliverable)."""
    add = getattr(db, 'add_radar_compare_result', None)
    if add is None:
        return
    run_date = now.strftime('%Y-%m-%d')
    for account in accounts:
        try:
            add(run_date, account.get('user') or '', account)
        except Exception as e:                # noqa: BLE001 — fail-open
            print(f"[radar-compare] persist failed for "
                  f"{account.get('user')}: {e}")


def run_radar_comparison(db, now_utc=None, allowlist=None):
    """Compare every allowlisted account and return
    {'accounts': [...], 'skipped': [{'user','reason'}], 'allowlist_size',
    'rollup': {...}}. Per-account failures become skip rows; only a truly
    unexpected top-level failure raises (digest_qa catches it fail-open)."""
    now = now_utc or datetime.utcnow()
    if allowlist is None:
        from radar_preview import PREVIEW_ALLOWLIST
        allowlist = PREVIEW_ALLOWLIST
    emails = sorted((e or '').strip().lower() for e in allowlist)

    accounts, skipped = [], []
    for email in emails:
        try:
            snap = db.get_latest_radar_run_snapshot(email)
            if not snap or not isinstance(snap.get('digest_json'), dict):
                skipped.append({'user': email,
                                'reason': 'no shipped snapshot yet'})
                continue
            if not _is_fresh(snap.get('created_at'), now):
                dt = _parse_ts(snap.get('created_at'))
                when = dt.strftime('%b %-d') if dt else 'unknown date'
                skipped.append({'user': email,
                                'reason': f'snapshot too old (from {when})'})
                continue
            user_id = snap.get('user_id')
            radar_rows = (db.get_radar_items_for_user(user_id, status='active')
                          if user_id else [])
            if not radar_rows:
                skipped.append({'user': email, 'reason': 'radar store empty'})
                continue
            # Source-overlap coverage map (bounded: one indexed JOIN per
            # 400 active items). Fail-open: a DB without the accessor (or a
            # failing fetch) degrades to pure title matching — never skips
            # the account.
            item_sources = None
            get_sources = getattr(db, 'get_source_ids_for_radar_items', None)
            if get_sources is not None:
                try:
                    item_sources = get_sources(
                        [r.get('item_id') for r in radar_rows
                         if isinstance(r, dict)])
                except Exception as e:        # noqa: BLE001 — fail-open
                    print(f"[radar-compare] source-id fetch failed for "
                          f"{email}: {e}")
                    item_sources = None
            accounts.append(compare_account(snap, radar_rows,
                                            item_sources=item_sources))
        except Exception as e:                # noqa: BLE001 — one bad account
            print(f"[radar-compare] compare failed for {email}: {e}")
            skipped.append({'user': email,
                            'reason': f'comparison failed ({type(e).__name__})'})

    result = {
        'accounts': accounts,
        'skipped': skipped,
        'allowlist_size': len(emails),
        'rollup': _rollup(accounts),
    }
    _persist(db, now, accounts)
    return result


def comparison_needs_eyes(result):
    """True when the comparator result should force the QA email to send:
    an errored run, or any non-GREEN roll-up (missing/merged/nothing
    compared). GREEN keeps a clean day clean."""
    if not isinstance(result, dict) or not result:
        return False
    if result.get('error'):
        return True
    return (result.get('rollup') or {}).get('status') != 'GREEN'


def _quoted(titles):
    """'(A; B; C +2 more)' — bounded title list for one email line."""
    shown = [str(t) for t in titles[:_TITLES_SHOWN]]
    extra = len(titles) - len(shown)
    inner = '; '.join(shown)
    if extra > 0:
        inner += f' +{extra} more'
    return f' ({inner})' if inner else ''


def _account_line(a):
    """One founder-readable verdict line, e.g.
    'becky: NEW matched 21 of 23 shipped items; 2 missing (A; B), 1 extra,
    0 date conflicts'."""
    missing = int(a.get('missing') or 0)
    extra = int(a.get('extra') or 0)
    dm = int(a.get('date_mismatch') or 0)
    merged = int(a.get('merged_differently') or 0)
    cbs = int(a.get('covered_by_source') or 0)
    line = (f"  - {_short_user(a.get('user'))}: NEW matched "
            f"{a.get('matched', 0)} of {a.get('shipped_count', 0)} "
            f"shipped items")
    if cbs:
        # The rebuilt engine renames + consolidates; say HOW the coverage
        # was established so a renamed-but-covered day reads as covered.
        line += (f" ({cbs} by source, "
                 f"{int(a.get('title_matched') or 0)} by title)")
    line += f"; {missing} missing"
    line += _quoted(a.get('missing_titles') or []) if missing else ''
    line += (f", {extra} extra, {dm} date "
             f"conflict{'s' if dm != 1 else ''}")
    if merged:
        line += (f", {merged} merged differently"
                 f"{_quoted(a.get('merged_titles') or [])}")
    return line


_ROLLUP_BLURB = {
    'GREEN': 'the new engine dropped nothing the old one shipped.',
    'YELLOW': 'nothing missing, but some items merged differently - '
              'worth a quick look.',
    'RED': 'the new engine is missing shipped items - check the titles below.',
}


def render_comparator_section(result):
    """Plain-text lines for the QA email section. Accepts the
    run_radar_comparison result, an {'error': ...} dict (fail-open path),
    or garbage — never raises, always returns at least the header."""
    lines = []
    try:
        n = (result or {}).get('allowlist_size') if isinstance(result, dict) else None
        label = f"the {n} test accounts" if n else "the test accounts"
        lines.append(f"Old vs new engine ({label}):")

        if not isinstance(result, dict) or not result:
            lines.append("  - no comparison ran today.")
            return lines
        if result.get('error'):
            lines.append(f"  - the comparison errored today "
                         f"({_short_title(result['error'])}). The QA checks "
                         "above are unaffected; flag it if this repeats.")
            return lines

        accounts = result.get('accounts')
        accounts = accounts if isinstance(accounts, list) else []
        skipped = result.get('skipped')
        skipped = skipped if isinstance(skipped, list) else []
        roll = result.get('rollup') or {}
        status = roll.get('status', 'YELLOW')

        if accounts:
            blurb = _ROLLUP_BLURB.get(status, '')
            lines.append(f"  {status} - {blurb}" if blurb else f"  {status}")
            tm = roll.get('total_missing', 0)
            lines.append(f"  NEW engine parity: {roll.get('covered', 0)} of "
                         f"{roll.get('compared', 0)} accounts fully covered; "
                         f"{tm} total missing item{'s' if tm != 1 else ''} "
                         "across accounts.")
            for a in accounts:
                if isinstance(a, dict):
                    lines.append(_account_line(a))
        else:
            lines.append(f"  {status} - no accounts could be compared today.")

        for s in skipped:
            if isinstance(s, dict):
                lines.append(f"  - {_short_user(s.get('user'))}: skipped - "
                             f"{s.get('reason', 'unknown')}")

        if accounts:
            lines.append("  (Items finished or dismissed after the send can "
                         "show as missing - timing skew, not always a real "
                         "drop.)")
    except Exception as e:                    # noqa: BLE001 — render fail-open
        print(f"[radar-compare] render failed: {e}")
        lines.append("  - the comparison section errored while rendering.")
    return lines
