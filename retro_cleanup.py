"""Retroactive cleanup for the 2026-08-12 spend-cap outage (2026-08-14).

INCIDENT: the Anthropic spend cap was hit 2026-08-12T21:00Z. Every AI call
failed, the classifier failed open, and junk was persisted as
pending_events / action_items rows that then shipped in real digests
("Your U-Haul Quote", "Every S.F. worker's salary", "Anthropic slips an
invisible signature into Claude", "Jason, your daily digest has arrived",
double-forwarded chains).

This module RECOVERABLY hides that junk (Hidden footer, one-tap restore —
never a hard delete) for:
  (a) all customers who signed up in the last `weeks` weeks (their whole
      account is young enough that outage junk dominates it), and
  (b) all users' items created during the outage window (since_iso -> now).

Two hide paths, two reasons:
  - 'retro_junk'     — the title/task matches a curated JUNK_TITLE_RES
    regex (near-zero false positive on kid content; applies to both
    cohorts, any created_at).
  - 'retro_unproven' — the sibling provenance_floor module (may not exist
    in this worktree; imported with a guard) says the item connects to no
    known kid/school/camp/activity/watched-sender, AND the row was created
    during the outage window. The floor ALONE never hides a pre-outage row.

HOUSE RULES honored here:
  - recoverable hides only (db.mark_event_hidden / db.mark_action_hidden,
    which themselves refuse dismissed and user-kept rows — so a double run
    or a double restart is a no-op by construction);
  - dry-run by default (execute=False);
  - fail-open everywhere: a per-row error skips the row, a floor error
    means 'keep', a missing provenance_floor means the regex path only.
"""

import re
from datetime import datetime, timedelta

# When the Anthropic spend cap was hit and the classifier started failing open.
OUTAGE_START_ISO = '2026-08-12T21:00:00'

# Sibling team's module — landed mid-overnight in this shared checkout, but
# treat it as optional: it may NOT exist in a given worktree/deploy yet.
# Absent module = the 'retro_unproven' path is simply off (fail-open to keep).
try:
    import provenance_floor as _provenance_floor  # noqa: F401
except Exception:  # noqa: BLE001  (ImportError or anything a broken module raises)
    _provenance_floor = None


# Curated, conservative junk shapes. RULE: only patterns defensible as
# near-zero false positive on KID content — a parent's real item wrongly
# hidden is worse than junk kept (hides are recoverable, but still).
# Deliberately left OUT: "webinar" (schools/PTAs run real parent webinars),
# and any "newsletter for <name>" shape (a scout-troop newsletter forwarded
# by the other parent is real; those are junk only via the unproven+window
# path, never by regex).
JUNK_TITLE_RES = [
    # "Your U-Haul Quote" (shipped in the incident). Commercial price-quote
    # emails; no kid event/action is titled "your ... quote".
    re.compile(r"\byour .{0,20}quote\b", re.IGNORECASE),
    # "Jason, your daily digest has arrived" (shipped). Another product's
    # digest email. Two shapes so either half leaking into a title matches.
    re.compile(r"\byour daily digest\b", re.IGNORECASE),
    re.compile(r"\bdigest has arrived\b", re.IGNORECASE),
    # Double-forward chains are inbox flotsam, never a minted kid item.
    # A SINGLE "Fwd:" must NOT match — forwarded newsletters can be real
    # (e.g. "Fwd: Troop 216 Cary Newsletter for Rob Morrow").
    re.compile(r"^\s*fwd:\s*fwd:", re.IGNORECASE),
    # Classic commercial noise: percent-off promos, flash sales, shipping
    # offers. No school/camp/activity item is titled this way.
    # "% off" needs commerce context (sale/deal/shop/...): a bare percent-off
    # bit a REAL school-uniform order ("...using code CAMPUSREADY35 for 35%
    # off") in the fleet sweep. Schools hand out discounts on real kid gear.
    re.compile(r"^(?=.*\b(?:sale|deal|deals|shop|clearance|sitewide|coupon|promo)\b).*\b\d+%\s*off\b",
               re.IGNORECASE | re.DOTALL),
    re.compile(r"\b\d+%\s*off\s+(?:everything|sitewide|storewide|your\s+(?:next\s+)?(?:order|purchase))\b",
               re.IGNORECASE),
    re.compile(r"\bflash sale\b", re.IGNORECASE),
    re.compile(r"\bfree shipping\b", re.IGNORECASE),
    # "unsubscribe" in a TITLE means footer boilerplate leaked into the
    # extraction — kid items are never titled with it.
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    # "Every S.F. worker's salary" (shipped) — newspaper labor-data article.
    # Workers'-salary phrasing is journalism/HR vocabulary, not kid content.
    re.compile(r"\bworkers?'?s?\s+salar(?:y|ies)\b", re.IGNORECASE),
    # "Anthropic slips an invisible signature into Claude" (shipped) — an
    # AI-company name in a kid digest title is tech-press, never kid content.
    re.compile(r"\banthropic\b", re.IGNORECASE),
    # --- 2026-08-14 manual-QA additions (51 junk items hand-verified across
    #     the last 3 weeks of real customers; every pattern anchored to a
    #     real leaked item and checked against the real-kid-title battery).
    # Deal-site vocabulary ("Buy Chuck E. Cheese family deal ... code SUMMER
    # via the Groupon app" — one account carried ~30 of these).
    # NOTE (fleet-sweep lesson, same night): generic "code XXXX ... % off"
    # patterns were tried and REMOVED - they bit a real school-uniform task
    # ("Order Levi's Allen-Stevenson uniforms ... code CAMPUSREADY35 for 35%
    # off"). Schools hand out discount codes for real kid commerce; a
    # discount code alone is not junk. Deal-SITE vocabulary stays.
    re.compile(r"\bgroupon\b", re.IGNORECASE),
    re.compile(r"\bBOGO\b", re.IGNORECASE),
    re.compile(r"%\s*back\s+in\s+bonus\s+rewards\b", re.IGNORECASE),
    re.compile(r"\bweekly\s+deals\b", re.IGNORECASE),
    re.compile(r"\be?gift\s+card\b.{0,30}\b(?:deal|discount|\$)", re.IGNORECASE),
    # Retailer review/rating requests ("Rate your recent Sam's Club
    # purchase: White Nectarines, 4 lbs"; "Write a product review for the
    # Splendid pajama set"). Never a kid item.
    re.compile(r"\b(?:rate|review)\s+your\b.{0,30}\bpurchase\b", re.IGNORECASE),
    re.compile(r"\b(?:leave|submit)\s+a\s+star\s+rating\b", re.IGNORECASE),
    re.compile(r"\bwrite\s+a\s+product\s+review\b", re.IGNORECASE),
]

# Adult-content veto (founder directive 2026-08-14: adult events,
# prescriptions and other non-kid content are ALL out). The shapes live in
# family_filters._ADULT_LIFE_RES (shared with the digest-time B4.8 pass) so
# the retro sweep and the live pipeline can never disagree. Guarded import:
# absent module = the class is simply off.
try:
    from family_filters import is_adult_life_noise as _adult_noise
except Exception:  # noqa: BLE001
    _adult_noise = None


def _norm_ts(iso_or_sql):
    """Normalize an ISO-8601 timestamp to SQLite CURRENT_TIMESTAMP format
    ('YYYY-MM-DD HH:MM:SS') so plain string comparison is correct."""
    return (iso_or_sql or '').strip().replace('T', ' ')[:19]


def _build_vocab(db, user_id):
    """Per-user vocab for provenance_floor. Primary path is the real API,
    build_vocabulary(children, detected_camps, watched_senders); a
    build_vocab(db, user_id) callable is honored as a fallback shape.

    Returns None (floor OFF for this user) when the module is absent, when
    anything errors, or when the vocabulary is EMPTY — a profile-less
    account has nothing to prove against and enforcing there would hide
    every item (north star: never filter plausible kid content on no
    signal; same skip provenance_floor.apply_floor makes)."""
    if _provenance_floor is None:
        return None
    try:
        build = getattr(_provenance_floor, 'build_vocabulary', None)
        if callable(build):
            try:
                children = db.get_user_children(user_id) or []
            except Exception:  # noqa: BLE001
                children = []
            try:
                detected_camps = db.get_detected_camps(user_id) or []
            except Exception:  # noqa: BLE001
                detected_camps = []
            try:
                watched = db.get_user_watched_senders(user_id) or []
            except Exception:  # noqa: BLE001
                watched = []
            vocab = build(children, detected_camps, watched)
            is_empty = getattr(_provenance_floor, '_vocab_is_empty', None)
            if callable(is_empty) and is_empty(vocab):
                return None
            return vocab
        fn = getattr(_provenance_floor, 'build_vocab', None)
        if callable(fn):
            return fn(db, user_id)
    except Exception:  # noqa: BLE001
        return None
    return None


def _floor_says_unproven(row, vocab):
    """Adapter for the provenance_floor API. Primary path:
    item_provenance(item, vocab) -> reason-or-None (None = unproven).
    An is_proven(row, vocab) callable is honored as a fallback shape.
    Fail-open: any error, unknown shape, or missing callable means
    'proven' -> keep."""
    if _provenance_floor is None or vocab is None:
        return False
    try:
        fn = getattr(_provenance_floor, 'item_provenance', None)
        if callable(fn):
            return fn(row, vocab) is None
        fn = getattr(_provenance_floor, 'is_proven', None)
        if callable(fn):
            return fn(row, vocab) is False
    except Exception:  # noqa: BLE001
        return False
    return False


def select_targets(db, weeks=4, since_iso=OUTAGE_START_ISO, only_user_id=None,
                   all_time=False):
    """Yield (user, item_kind, row) for every non-hidden, non-dismissed,
    non-user-kept pending_event / action_item that is in scope:

      cohort (a): the row belongs to a user created within `weeks` weeks
                  (any created_at), OR
      cohort (b): the row was created during the outage window
                  (since_iso -> now), any user.

    `user` is a dict with id/email/created_at; `item_kind` is 'event' or
    'action'; `row` carries the id/title-or-task/created_at plus a stamped
    `_in_outage_window` bool so judge() can enforce the floor-only-in-window
    rule. Rows are materialized before yielding so no read connection is
    held open while the caller writes hides."""
    import sqlite3
    since = _norm_ts(since_iso)
    user_cutoff = (datetime.utcnow() - timedelta(weeks=weeks)).strftime(
        '%Y-%m-%d %H:%M:%S')
    out = []
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        users = {r['id']: dict(r) for r in cur.execute(
            "SELECT id, email, created_at FROM users").fetchall()}
        recent_uids = {uid for uid, u in users.items()
                       if _norm_ts(str(u.get('created_at') or '')) >= user_cutoff}
        # description / source_sender / source_email_id ride along so the
        # provenance floor can prove items via family vocabulary, known
        # senders, and the sms-/fwd- user-submitted prefixes (a texted or
        # forwarded item must never be floor-hidden).
        for kind, sql in (
            ('event',
             "SELECT user_id, event_id AS id, title, description, "
             "source_sender, source_email_id, created_at "
             "FROM pending_events WHERE dismissed_at IS NULL "
             "AND hidden_at IS NULL AND user_unhidden_at IS NULL"),
            ('action',
             "SELECT user_id, item_id AS id, task, "
             "source_email_id, created_at "
             "FROM action_items WHERE dismissed_at IS NULL "
             "AND hidden_at IS NULL AND user_unhidden_at IS NULL "
             "AND done = 0"),
        ):
            for r in cur.execute(sql).fetchall():
                row = dict(r)
                uid = row.get('user_id')
                if only_user_id and uid != only_user_id:
                    continue
                user = users.get(uid)
                if not user:
                    continue
                in_window = _norm_ts(str(row.get('created_at') or '')) >= since
                if not all_time and uid not in recent_uids and not in_window:
                    continue
                row['_in_outage_window'] = in_window
                out.append((user, kind, row))
    return iter(out)


def judge(row, vocab_or_none):
    """('hide', reason) / ('keep', None) for one selected row.

    hide when:
      - a JUNK_TITLE_RES matches the title/task -> 'retro_junk'; OR
      - provenance_floor is importable AND vocab provided AND the item
        evaluates unproven AND the row was created during the outage
        window -> 'retro_unproven'. The floor ALONE never hides a
        pre-outage row (that guard is the `_in_outage_window` stamp)."""
    title = (row.get('title') or row.get('task') or '').strip()
    for rx in JUNK_TITLE_RES:
        if rx.search(title):
            return ('hide', 'retro_junk')
    # Adult-content veto: shared shapes with the digest-time B4.8 pass.
    # Applies to every cohort and any created_at (a prescription row from
    # June is as out-of-place as one from this week). High-precision by
    # construction; deliberately no kid-label override (mislabeling is the
    # failure this closes).
    if _adult_noise is not None:
        try:
            blob = ' '.join(str(row.get(k) or '')
                            for k in ('title', 'task', 'description'))
            if _adult_noise(blob):
                return ('hide', 'retro_adult')
        except Exception:  # noqa: BLE001  fail-open: keep
            pass
    if (row.get('_in_outage_window')
            and _provenance_floor is not None
            and vocab_or_none is not None
            and _floor_says_unproven(row, vocab_or_none)):
        return ('hide', 'retro_unproven')
    return ('keep', None)


def undo_stale(db, execute=False):
    """Self-correcting undo: re-judge every row this module ever hid
    (hidden_reason 'retro_junk' / 'retro_adult' / 'retro_unproven', not
    dismissed, not user-touched) under the CURRENT patterns, and unhide any
    row the current patterns no longer flag. Exists because the first fleet
    sweep's bare-prescription and discount-code patterns caught real kid
    items (camp medication logistics, Magnus Health forms, a school-uniform
    order); after a pattern fix, this restores every over-hidden row without
    hand-picking. Dry-run by default."""
    import sqlite3
    report = {'dry_run': not execute, 'examined': 0, 'restored': 0,
              'still_hidden': 0, 'restored_titles': []}
    rows = []
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        for kind, sql in (
            ('event',
             "SELECT user_id, event_id AS id, title, description "
             "FROM pending_events WHERE dismissed_at IS NULL "
             "AND user_unhidden_at IS NULL AND hidden_at IS NOT NULL "
             "AND hidden_reason IN ('retro_junk','retro_adult','retro_unproven')"),
            ('action',
             "SELECT user_id, item_id AS id, task, '' AS description "
             "FROM action_items WHERE dismissed_at IS NULL "
             "AND user_unhidden_at IS NULL AND hidden_at IS NOT NULL "
             "AND hidden_reason IN ('retro_junk','retro_adult','retro_unproven')"),
        ):
            for r in cur.execute(sql).fetchall():
                rows.append((kind, dict(r)))
    vocab_cache = {}
    for kind, row in rows:
        report['examined'] += 1
        row['_in_outage_window'] = True  # widest re-judge: floor applies too
        uid = row.get('user_id')
        # VOCAB-AWARE re-judge (first-cut lesson: judging with vocab=None
        # meant floor verdicts could never be reproduced, so every
        # retro_unproven row restored - including genuine window junk the
        # boot run had correctly hidden with real vocabulary).
        if uid not in vocab_cache:
            vocab_cache[uid] = _build_vocab(db, uid)
        try:
            verdict, _ = judge(row, vocab_cache[uid])
        except Exception:  # noqa: BLE001
            verdict = 'keep'  # fail toward restoring
        if verdict == 'hide':
            report['still_hidden'] += 1
            continue
        title = (row.get('title') or row.get('task') or '')[:80]
        report['restored'] += 1
        if len(report['restored_titles']) < 60:
            report['restored_titles'].append(title)
        if execute:
            try:
                # source='machine': an administrative restore must never be
                # recorded as a PARENT keep (the user_unhidden_source column
                # exists precisely so a bulk sweep cannot forge one).
                if kind == 'event':
                    db.unhide_event(row['user_id'], row['id'], source='machine')
                else:
                    db.unhide_action(row['user_id'], row['id'], source='machine')
            except Exception as e:  # noqa: BLE001
                print(f"[retro-cleanup] undo_stale unhide failed {row['id']}: {e}")
    return report


def unpin_machine_restores(db, start_iso, end_iso, execute=False):
    """Repair for the 2026-08-14 undo pass: rows it restored were stamped
    user_unhidden_at with the DEFAULT source ('user'), pinning them against
    every future machine hide as if a parent had tapped Add. For rows whose
    user_unhidden_at falls inside the given administrative window, clear
    user_unhidden_at/user_unhidden_source so the normal hide machinery can
    judge them again. Bounded by an explicit window so a real parent keep
    from any other time is never touched. Dry-run by default."""
    import sqlite3
    s, e = _norm_ts(start_iso), _norm_ts(end_iso)
    report = {'dry_run': not execute, 'window': [s, e], 'unpinned': 0}
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        for table in ('pending_events', 'action_items'):
            n = cur.execute(
                f"SELECT COUNT(*) c FROM {table} "
                "WHERE user_unhidden_at IS NOT NULL "
                "AND user_unhidden_at >= ? AND user_unhidden_at <= ?",
                (s, e)).fetchone()['c']
            report['unpinned'] += n
            if execute and n:
                cur.execute(
                    f"UPDATE {table} SET user_unhidden_at = NULL, "
                    "user_unhidden_source = NULL "
                    "WHERE user_unhidden_at IS NOT NULL "
                    "AND user_unhidden_at >= ? AND user_unhidden_at <= ?",
                    (s, e))
        if execute:
            conn.commit()
    return report


def fix_dates(db, execute=False, horizon_days=730, mono_min=5,
              mono_far_days=90):
    """Repair two BROKEN-DATE classes found in the 2026-08-14 manual QA.
    Items are real; only their dates are wrong, which hides them in the far
    future instead of surfacing when needed. Nulling a date NEVER deletes an
    item (an undated action renders in the to-do list; the extraction stays
    recoverable). Dry-run by default.

      1. IMPOSSIBLE YEARS: a deadline/date with year < 2020 or beyond
         today + horizon_days (default 2y) is garbage ("269-06-06" shipped
         in prod). Date -> NULL.
      2. DEADLINE MONO-CULTURE: one source email whose actions ALL carry the
         SAME far-future deadline (>= mono_min actions sharing one deadline
         more than mono_far_days out) is the parser stamping an email-level
         date onto every task (a tutor email put the March 2027 SSAT date on
         8 unrelated to-dos). mono_min is 5, not 4: the fleet dry-run showed
         a Camp OTX enrollment email with exactly 4 steps genuinely due
         Feb 1 2027 - a real shared deadline. Stamping produces LARGE
         mono-cultures; small groups sharing a date are usually legitimate. Those deadlines -> NULL; the tasks keep
         rendering as undated to-dos NOW instead of hiding for months.
    """
    import sqlite3
    from collections import defaultdict
    today = datetime.utcnow()
    horizon = (today + timedelta(days=horizon_days)).strftime('%Y-%m-%d')
    far = (today + timedelta(days=mono_far_days)).strftime('%Y-%m-%d')
    report = {'dry_run': not execute, 'impossible_year': 0,
              'monoculture_deadlines': 0, 'samples': []}
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        # ---- class 1: impossible years, both tables.
        # pending_events stores its date in start_time (no 'date' column; the
        # audit endpoint aliases it). start_time is NOT NULL by schema, so a
        # broken-date EVENT cannot be un-dated - it is hidden RECOVERABLY
        # (reason 'retro_broken_date' -> Hidden footer) instead. Actions keep
        # the null-deadline repair (task survives, surfaces now).
        ev_rows = cur.execute(
            "SELECT event_id AS id, user_id, title, start_time AS d "
            "FROM pending_events WHERE start_time IS NOT NULL "
            "AND dismissed_at IS NULL AND hidden_at IS NULL "
            "AND (substr(start_time,1,4) < '2020' "
            "     OR substr(start_time,1,10) > ?)", (horizon,)).fetchall()
        act_rows = cur.execute(
            "SELECT item_id AS id, task AS title, deadline AS d "
            "FROM action_items WHERE deadline IS NOT NULL "
            "AND dismissed_at IS NULL "
            "AND (substr(deadline,1,4) < '2020' "
            "     OR substr(deadline,1,10) > ?)", (horizon,)).fetchall()
        hide_events = [dict(r) for r in ev_rows]
        for r in act_rows:
            report['impossible_year'] += 1
            if len(report['samples']) < 40:
                report['samples'].append(
                    f"year:{(r['d'] or '')[:10]} {(r['title'] or '')[:60]}")
            if execute:
                # Same shape as database.demote_action_dateless: stash the
                # old deadline (reversible) and force parent_actionable=1 in
                # the SAME statement — an undated row with any other value
                # silently vanishes from the digest (see the invariant in
                # todo_promotion.py / tests/test_deadline_strip_invariant.py).
                cur.execute(
                    "UPDATE action_items "
                    "SET demoted_deadline = CASE "
                    "        WHEN demoted_deadline IS NULL "
                    "             OR demoted_deadline = '' "
                    "        THEN deadline ELSE demoted_deadline END, "
                    "    deadline = NULL, parent_actionable = 1 "
                    "WHERE item_id = ?", (r['id'],))
        # ---- class 3: wrong-year FIRST-DAY events (date_reader's 334-day
        # roll-forward stamped "June 10" from an August email as NEXT June,
        # ~10 months out; root cause fixed forward by date_sanity's
        # FIRST_DAY_YEAR_SANITY guard - this heals the stored rows). A
        # first-day-titled event whose start_time sits > 274 days after its
        # created_at gets re-anchored to the year-earlier twin when that twin
        # is >= created_at (announced-forward stays plausible); otherwise the
        # reading is ambiguous and the row is hidden recoverably.
        try:
            from date_sanity import is_first_day_title as _ifd
        except Exception:  # noqa: BLE001
            _ifd = None
        # Camp rows are EXEMPT from the retro heal: sleepaway camps genuinely
        # announce next-summer sessions a year out ("Camp Walden First
        # Session (Summer 2027)" is real), and unlike the parse-time guard we
        # no longer have the email text to disambiguate. A row that NAMES its
        # stamped year is likewise announced-forward and real.
        _camp_re = re.compile(r'\bcamp\b|\bvisiting\s+day\b|\bsession\b',
                              re.IGNORECASE)
        if _ifd is not None:
            for r in cur.execute(
                    "SELECT event_id AS id, user_id, title, "
                    "start_time, created_at FROM pending_events "
                    "WHERE start_time IS NOT NULL AND dismissed_at IS NULL "
                    "AND hidden_at IS NULL "
                    "AND substr(start_time,1,10) <= ?", (horizon,)).fetchall():
                try:
                    if not _ifd(r['title'] or ''):
                        continue
                    if _camp_re.search(r['title'] or ''):
                        continue
                    if str(r['start_time'])[:4] in (r['title'] or ''):
                        continue
                    st = datetime.fromisoformat(str(r['start_time'])[:10])
                    ca = datetime.fromisoformat(
                        str(r['created_at'] or '')[:10])
                except (TypeError, ValueError):
                    continue
                if (st - ca).days <= 274:
                    continue
                twin = st.replace(year=st.year - 1)
                report['first_day_wrong_year'] = report.get(
                    'first_day_wrong_year', 0) + 1
                if len(report['samples']) < 40:
                    report['samples'].append(
                        f"firstday:{st.date()} {(r['title'] or '')[:55]}")
                if not execute:
                    continue
                if twin >= ca:
                    new_val = (twin.strftime('%Y-%m-%d')
                               + str(r['start_time'])[10:])
                    cur.execute("UPDATE pending_events SET start_time = ? "
                                "WHERE event_id = ?", (new_val, r['id']))
                else:
                    hide_events.append(
                        {'id': r['id'], 'user_id': r['user_id'],
                         'title': r['title'], 'd': str(r['start_time'])})
        if execute:
            conn.commit()
        for r in hide_events:
            report['impossible_year'] += 1
            if len(report['samples']) < 40:
                report['samples'].append(
                    f"year:{(r['d'] or '')[:10]} {(r['title'] or '')[:60]}")
            if execute:
                try:
                    db.mark_event_hidden(r['user_id'], r['id'],
                                         'retro_broken_date')
                except Exception as e:  # noqa: BLE001
                    print(f"[retro-cleanup] hide broken-date event failed "
                          f"{r['id']}: {e}")
        # ---- class 2: same-source deadline mono-culture (actions).
        groups = defaultdict(list)
        for r in cur.execute(
                "SELECT item_id, user_id, source_email_id, deadline, task "
                "FROM action_items WHERE deadline IS NOT NULL "
                "AND dismissed_at IS NULL AND hidden_at IS NULL "
                "AND source_email_id IS NOT NULL AND source_email_id != '' "
                "AND substr(deadline,1,10) > ?", (far,)).fetchall():
            groups[(r['user_id'], r['source_email_id'],
                    (r['deadline'] or '')[:10])].append(dict(r))
        for key, members in groups.items():
            if len(members) < mono_min:
                continue
            report['monoculture_deadlines'] += len(members)
            for m in members[:6]:
                if len(report['samples']) < 40:
                    report['samples'].append(
                        f"mono:{key[2]} {(m['task'] or '')[:60]}")
            if execute:
                for m in members:
                    # Same demote shape as above: reversible stash + forced
                    # parent_actionable=1, never a bare deadline strip.
                    cur.execute(
                        "UPDATE action_items "
                        "SET demoted_deadline = CASE "
                        "        WHEN demoted_deadline IS NULL "
                        "             OR demoted_deadline = '' "
                        "        THEN deadline ELSE demoted_deadline END, "
                        "    deadline = NULL, parent_actionable = 1 "
                        "WHERE item_id = ?", (m['item_id'],))
        if execute:
            conn.commit()
    return report


def run(db, execute=False, weeks=4, since_iso=OUTAGE_START_ISO,
        rescan=False, only_user_id=None, all_time=False):
    """One full cleanup pass. execute=False (the default) is a DRY RUN:
    nothing is written, the report says what WOULD move.

    When execute=True, hides go through db.mark_event_hidden /
    db.mark_action_hidden with their built-in guards (dismissed and
    user-kept rows are refused; a False/exception is counted as refused
    and skipped, never retried destructively).

    rescan=True AND execute=True additionally deletes processed_emails
    rows in the outage window for the selected scope, so the next
    scheduled scan re-parses those Gmail messages with a working
    classifier (mirrors /admin/forget-emails; parser fuzzy-dedup absorbs
    re-extraction). ONLY flip rescan AFTER the API spend cap is raised —
    re-parsing during the outage would just fail open again.
    """
    report = {
        'dry_run': not execute,
        'weeks': weeks,
        'since': since_iso,
        'scope': only_user_id or 'all users',
        'floor_available': _provenance_floor is not None,
        'examined': 0,
        'all_time': bool(all_time),
        'would_hide': {'retro_junk': 0, 'retro_unproven': 0, 'retro_adult': 0},
        'hidden': {'retro_junk': 0, 'retro_unproven': 0, 'retro_adult': 0},
        'refused': 0,
        'per_user': {},
        'sample_titles': [],
        'rescan': {'requested': bool(rescan), 'deleted_processed_emails': 0},
    }
    vocab_cache = {}
    for user, kind, row in select_targets(
            db, weeks=weeks, since_iso=since_iso, only_user_id=only_user_id,
            all_time=all_time):
        report['examined'] += 1
        uid = user['id']
        if uid not in vocab_cache:
            vocab_cache[uid] = _build_vocab(db, uid)
        try:
            verdict, reason = judge(row, vocab_cache[uid])
        except Exception:  # noqa: BLE001  fail-open: a broken row is kept
            continue
        if verdict != 'hide':
            continue
        report['would_hide'][reason] += 1
        user_key = user.get('email') or uid
        report['per_user'][user_key] = report['per_user'].get(user_key, 0) + 1
        if len(report['sample_titles']) < 50:
            report['sample_titles'].append(
                (row.get('title') or row.get('task') or '')[:160])
        if execute:
            try:
                ok = (db.mark_event_hidden(uid, row['id'], reason)
                      if kind == 'event'
                      else db.mark_action_hidden(uid, row['id'], reason))
                if ok:
                    report['hidden'][reason] += 1
                else:
                    report['refused'] += 1
            except Exception:  # noqa: BLE001
                report['refused'] += 1

    if rescan and execute:
        # Mirror /admin/forget-emails' SQL shape: delete the dedupe rows in
        # the window so the next scan re-fetches + re-parses those messages.
        # ONLY do this after the spend cap is raised (documented above).
        try:
            since = _norm_ts(since_iso)
            with db._connection() as conn:
                cur = conn.cursor()
                if only_user_id:
                    cur.execute(
                        """DELETE FROM processed_emails
                           WHERE user_id = ? AND processed_at >= ?""",
                        (only_user_id, since))
                else:
                    cur.execute(
                        "DELETE FROM processed_emails WHERE processed_at >= ?",
                        (since,))
                conn.commit()
                report['rescan']['deleted_processed_emails'] = cur.rowcount
        except Exception as e:  # noqa: BLE001  fail-open; hides already landed
            report['rescan']['error'] = f'{type(e).__name__}: {e}'
    return report
