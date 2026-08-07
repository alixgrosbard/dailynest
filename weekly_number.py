"""THE WEEKLY NUMBER — the standing instrument for Phase 1 of
docs/CONVERGENCE_PLAN.md ("MEASURE").

The plan has always specified a weekly, multi-account, no-narrative-softening
number: "% of school emails correctly extracted, correctly dated, correctly
attributed, and visible — with a breakdown by failure class ... delivered to
the founder every Monday, trend included, no narrative softening. WRONG_DATE > 0
is a same-day incident." Until now it had only ever been run BY HAND. This
module is the standing version.

WHY IT MUST BE MULTI-ACCOUNT. Measured 2026-08-03 by hand: the founder's own
inbox carried 5 gradable items across three weeks of July, and ONE item across
five weeks of September 2025. A founder-only weekly number is statistically
meaningless — one item moving flips the headline by 100 points. So the
instrument pools several CONSENTING accounts, and the pooled ideal-item count
travels next to every percentage so a 1/1 can never read as health.

CONSENT IS THE HARD BOUNDARY. CONSENTED_ACCOUNTS below is the whole world this
module may touch. The WEEKLY_NUMBER_ACCOUNTS env var can only NARROW it; an
address that is not in the frozenset is REFUSED and named in the report, never
silently included and never silently dropped.

SAFETY. This module adds NO new access to customer state. It calls
sim_september.run_september_sim, which is strictly read-only against customer
state (shadow DB, read-only date-scoped Gmail, sends nothing — see that file's
SAFETY CONTRACT). The one thing we add on top is cleanup: the sim mkdtemp()s a
shadow dir and never removes it, which is fine for a hand-run and a slow leak
for a standing weekly job, so run_account creates its own shadow dir and
rmtree's it in a finally.

HONEST METRICS ONLY. summary['hit_rate'] is DEPRECATED and inflated (its own
docstring says "Do NOT reintroduce this as a headline number"). This module
reads hit_rate_v2 (recall) and precision, and a test pins by value that the
deprecated figure never reaches the report.

Every seam is injectable so the tests run fully offline.
"""

import os
import shutil
import tempfile
import time
from datetime import datetime, timedelta

# ---------------------------------------------------------------------------
# Consent + configuration
# ---------------------------------------------------------------------------

# The ONLY accounts this instrument may ever measure. Founder consent, granted
# 2026-08-03 ("Yes" to running sims on Frances and Meg). To extend it, the
# founder adds a line here — nothing else in the system may widen it, and
# WEEKLY_NUMBER_ACCOUNTS can only narrow it.
CONSENTED_ACCOUNTS = frozenset({
    'alixgrosbard@gmail.com',        # founder
    'meg.murphy07@gmail.com',        # consent granted 2026-08-03
    'francesmfontaine@gmail.com',    # consent granted 2026-08-03
})

# Below this many POOLED ideal items the headline prints NOT QUOTABLE. The
# first real run (2026-08-03, four hand runs) pooled 19 ideal items, so it
# fails this bar — correctly. n is the whole reason the bar exists.
MIN_POOLED_IDEAL_ITEMS = 20

# Emails examined per account per run. NOT 150: measured on prod 2026-08-03,
# one consenting account's trailing-21-day window returned 199 in-window emails
# with 28 captured. sim_september._live_fetch_metadata keeps messages[-cap:]
# and reports window_selection='oldest_first', so a 150 cap makes every single
# week a truncated slice of the OLDEST ~16 days and permanently blinds the
# number to the most recent ~5 days. It also buys almost nothing: Opus grading
# scales with CAPTURED emails (14% of considered here) plus a fixed 40-email
# capture-audit sample, not with `considered`. The extra headroom costs only
# Sonnet classification on the additional metadata.
DEFAULT_MAX_EMAILS = 400

# Runs per account. sim_september.MULTI_RUN_DEFAULT is 3 and both that module
# and the /admin/september-sim endpoint state the published number is a MEDIAN
# of 3 with its band. Running 1 is therefore a DEPARTURE from a rule written in
# the code, not a neutral default — so every report prints "single run per
# account, no variance band" until the week-over-week spread is measured.
DEFAULT_RUNS = 1

# Wall-clock budget for the whole run, checked BETWEEN accounts.
DEFAULT_BUDGET_MIN = 90

# Pricing for the cost ESTIMATE. claude_calls has no cost column
# (database.py:2047) and the only price map in the repo is a local variable
# inside an admin view (web_server.py), so this is a module-level constant here.
# USD per million tokens.
PRICE_PER_MTOK = {
    'claude-opus-4-7': (15.0, 75.0),
    'claude-opus-4-1': (15.0, 75.0),
    'claude-sonnet-4-6': (3.0, 15.0),
    'claude-haiku-4-5-20251001': (1.0, 5.0),
}
DEFAULT_PRICE_PER_MTOK = (15.0, 75.0)   # assume the Opus grader when unknown

# The grader's caller tag in claude_calls. NOTE: it does not distinguish a
# weekly run from a hand-run, so a window-scoped sum can over-count if someone
# hand-runs a sim during the weekly slot.
GRADER_CALLER = 'september_sim_grader'


def _live_21d(now_et):
    """Trailing 21 days ending YESTERDAY, in America/New_York.

    end is EXCLUSIVE (sim_september.build_window_query contract), so
    end = today's date, start = today - 21 days. Yesterday is the newest day
    included: today's mail is still arriving and would make the number a
    moving target within the day."""
    end = now_et.date()
    start = end - timedelta(days=21)
    return (start.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d'))


# label -> resolver(now_et) -> (start, end_exclusive). A second window (e.g.
# a frozen corpus, or the Sep-2025 archive once the roster is state-as-of-date)
# is DATA, not a code change.
WINDOWS = {
    'live_21d': _live_21d,
}
DEFAULT_WINDOW = 'live_21d'


def _now_et():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo('America/New_York'))
    except Exception:
        return datetime.utcnow()


# ---------------------------------------------------------------------------
# Flags (all read at CALL TIME — a Render flip takes effect on the next run)
# ---------------------------------------------------------------------------

def _truthy(raw):
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def weekly_number_enabled():
    """Master switch. OFF = nothing in this module runs at all."""
    return _truthy(os.environ.get('WEEKLY_NUMBER_ENABLED'))


def weekly_number_send_enabled():
    """Chained to the master switch: send genuinely requires both. OFF = the
    run happens and the snapshot persists, but no email is sent. That is the
    proving week; read it with /admin/weekly-number/run?status=1."""
    return weekly_number_enabled() and _truthy(
        os.environ.get('WEEKLY_NUMBER_SEND_ENABLED'))


def _env_int(name, default):
    try:
        v = int((os.environ.get(name) or '').strip())
    except (TypeError, ValueError):
        return default
    return v if v > 0 else default


def configured_max_emails():
    return _env_int('WEEKLY_NUMBER_MAX_EMAILS', DEFAULT_MAX_EMAILS)


def configured_runs():
    """Effective runs per account — HARD-CLAMPED TO 1.

    WEEKLY_NUMBER_RUNS is accepted and forwarded into the report so an
    operator's intent is visible, but it is NOT wired to anything: run_account
    calls sim_september.run_september_sim (the single-run helper) with no
    runs argument at all, never sim_september.run_september_sim_multi (the
    median-of-N helper the convergence plan actually specifies). Returning
    the raw env value here would let the report footer claim "N runs per
    account" for a run that only ever ran once. Until the multi-run path is
    genuinely wired in (a bigger change — the pooled counts above assume one
    run's counts per account, and a median headline needs a different
    aggregation), this always returns 1 regardless of the env var."""
    return 1


def configured_budget_min():
    return _env_int('WEEKLY_NUMBER_BUDGET_MIN', DEFAULT_BUDGET_MIN)


# ---------------------------------------------------------------------------
# Account resolution
# ---------------------------------------------------------------------------

def resolve_accounts(env_value=None, db=None):
    """Resolve the account list for this run.

    Returns (accounts, refused, skipped):
      accounts — list of consented emails with a live, active user row
      refused  — [{'email','reason'}] addresses asked for that are NOT in
                 CONSENTED_ACCOUNTS. NEVER silently dropped: an operator who
                 typo'd or who tried to widen the list must see it in the report.
      skipped  — [{'email','status','reason'}] consented addresses with no user
                 row or is_active=0. Status 'skipped_no_account' /
                 'skipped_inactive', NOT 'failed': consent revocation by churn
                 is not an ops failure and must not read like one.

    WEEKLY_NUMBER_ACCOUNTS can only NARROW the frozenset.
    """
    raw = env_value if env_value is not None else os.environ.get(
        'WEEKLY_NUMBER_ACCOUNTS', '')
    asked = [a.strip().lower() for a in (raw or '').replace(';', ',').split(',')
             if a.strip()]

    refused = []
    if asked:
        wanted = []
        for a in asked:
            if a in CONSENTED_ACCOUNTS:
                wanted.append(a)
            else:
                refused.append({
                    'email': a,
                    'reason': ('not in CONSENTED_ACCOUNTS — WEEKLY_NUMBER_'
                               'ACCOUNTS can only narrow the consented set'),
                })
    else:
        wanted = sorted(CONSENTED_ACCOUNTS)

    # Preserve a stable order regardless of how the env var was written.
    wanted = [a for a in sorted(CONSENTED_ACCOUNTS) if a in set(wanted)]

    if db is None:
        from database import Database
        db = Database()

    accounts, skipped = [], []
    for email in wanted:
        try:
            user = db.get_user_by_email(email)
        except Exception as e:
            skipped.append({'email': email, 'status': 'skipped_no_account',
                            'reason': f'lookup failed: {type(e).__name__}'})
            continue
        if not user:
            skipped.append({'email': email, 'status': 'skipped_no_account',
                            'reason': 'no user row'})
            continue
        if not user.get('is_active', 1):
            skipped.append({'email': email, 'status': 'skipped_inactive',
                            'reason': 'is_active=0'})
            continue
        accounts.append(email)
    return accounts, refused, skipped


def resolve_window(label=DEFAULT_WINDOW, now_et=None):
    """(start, end_exclusive) as 'YYYY-MM-DD' for a window label."""
    resolver = WINDOWS.get(label)
    if resolver is None:
        raise ValueError(f'unknown window label {label!r}; '
                         f'known: {sorted(WINDOWS)}')
    return resolver(now_et or _now_et())


# ---------------------------------------------------------------------------
# One account
# ---------------------------------------------------------------------------

def _summary_of(result):
    """The single-run summary dict from either a single-run result or a
    multi-run aggregate (whose first_run carries the real summary; the medians
    are for the band, the COUNTS we pool live on the runs themselves)."""
    if not isinstance(result, dict):
        return {}
    if 'summary' in result:
        return result.get('summary') or {}
    first = result.get('first_run') or {}
    return first.get('summary') or {}


def _counts_of(result):
    if not isinstance(result, dict):
        return {}
    if 'counts' in result:
        return result.get('counts') or {}
    first = result.get('first_run') or {}
    return first.get('counts') or {}


def run_account(email, start, end, max_emails=None, runs=None,
                run_sim=None, db=None, window_label=DEFAULT_WINDOW):
    """Run the sim for ONE consented account and return the report row.

    Never raises: any exception becomes status 'failed' with its type and
    message, so one bad account cannot sink the weekly number.

    Two things this adds over calling the sim directly:
      1. email -> user_id resolution (run_september_sim takes a user_id).
      2. Its own shadow dir, rmtree'd in a finally. run_september_sim
         mkdtemp()s one and never removes it (there is no rmtree anywhere in
         sim_september.py), which is a leak for a standing weekly job.
    """
    max_emails = max_emails or configured_max_emails()
    runs = runs or configured_runs()
    row = {
        'email': email,
        'window': {'start': start, 'end_exclusive': end,
                   'label': window_label},
        'status': 'failed',
        'runs': runs,
        'max_emails': max_emails,
    }

    if db is None:
        from database import Database
        db = Database()

    try:
        user = db.get_user_by_email(email)
    except Exception as e:
        row['error'] = f'{type(e).__name__}: {e}'
        return row
    if not user:
        row['status'] = 'skipped_no_account'
        row['error'] = 'no user row'
        return row
    if not user.get('is_active', 1):
        row['status'] = 'skipped_inactive'
        row['error'] = 'is_active=0'
        return row
    row['user_id'] = user.get('id')

    if run_sim is None:
        import sim_september
        run_sim = sim_september.run_september_sim

    shadow_dir = tempfile.mkdtemp(prefix='weekly_number_shadow_')
    t0 = time.time()
    try:
        result = run_sim(
            user_id=user['id'], start_date=start, end_date=end,
            max_emails=max_emails, shadow_dir=shadow_dir)
    except Exception as e:
        row['error'] = f'{type(e).__name__}: {e}'
        row['elapsed_s'] = round(time.time() - t0, 1)
        return row
    finally:
        shutil.rmtree(shadow_dir, ignore_errors=True)

    row['elapsed_s'] = round(time.time() - t0, 1)
    summary = _summary_of(result)
    counts = _counts_of(result)
    capture = summary.get('capture_audit') or {}
    safety = result.get('safety') or {}

    row.update({
        'counts': {
            'in_window': counts.get('in_window'),
            'considered': counts.get('considered'),
            'captured': counts.get('captured'),
            'dropped': counts.get('dropped'),
            'graded_emails': counts.get('graded_emails'),
        },
        'should_have_ideal_items': summary.get('should_have_ideal_items') or 0,
        'window_hits': summary.get('window_hits') or 0,
        'window_trayed': summary.get('window_trayed') or 0,
        'item_hits': summary.get('item_hits') or 0,
        'surfaced_items': summary.get('surfaced_items') or 0,
        'recall': summary.get('hit_rate_v2'),
        'precision': summary.get('precision'),
        'tray_rate': summary.get('tray_rate'),
        'tray_rate_exceeded': bool(summary.get('tray_rate_exceeded')),
        'by_class': dict(summary.get('by_class') or {}),
        'wrong_date_emails': list(summary.get('wrong_date_emails') or []),
        'unplaceable_items': summary.get('unplaceable_items') or 0,
        'grading_status': (summary.get('grading_status')
                           or result.get('grading_status') or 'ok'),
        'window_truncated': bool(result.get('window_truncated')),
        'window_selection': result.get('window_selection'),
        'graded_bodies_truncated': summary.get('graded_bodies_truncated') or 0,
        'capture_audit': {
            'ran': bool(capture.get('ran')),
            'dropped_total': capture.get('dropped_total') or 0,
            'sampled': capture.get('sampled') or 0,
            'sampled_with_real_items': capture.get(
                'sampled_with_real_items') or 0,
            'estimated_dropped_emails_with_items': capture.get(
                'estimated_dropped_emails_with_items') or 0,
        },
        'safety': {
            'state_untouched': safety.get('state_untouched'),
            'state_diff': safety.get('state_diff') or {},
        },
        'grader_model_used': result.get('grader_model_used'),
        'grader_fallback_used': bool(result.get('grader_fallback_used')),
        # A1 blind sub-sample source: the founder spot-checks the grader.
        'graded_emails': list(result.get('graded_emails') or []),
    })

    if row['grading_status'] == 'failed':
        row['status'] = 'degraded'
    elif not row['should_have_ideal_items']:
        # Inert for RECALL, but NOT inert overall: a 0-ideal-item account still
        # charges pooled PRECISION through EXTRA_ITEM findings.
        row['status'] = 'insufficient_volume'
    elif row['window_truncated']:
        row['status'] = 'truncated'
    else:
        row['status'] = 'ok'
    return row


# ---------------------------------------------------------------------------
# Pooling — pure math, no I/O
# ---------------------------------------------------------------------------

# Statuses whose counts enter the pool.
#
# 'insufficient_volume' is INCLUDED deliberately, and this is the one place the
# build spec is internally inconsistent: it says "only 'ok' or 'truncated'
# enter the pool" and, three paragraphs later, corrects the original design
# with "a 0-ideal-item account is inert for RECALL only — it still charges
# pooled PRECISION via EXTRA_ITEM." Excluding it would honour the first
# sentence and break the second, and the second is the one with prod evidence
# behind it. Including it is arithmetically safe for recall (0 added to both
# the numerator and the denominator) and is the only way an account that
# surfaced nine items against zero owed ones can dock precision, which is
# exactly the failure the number exists to expose. Flagged for the architect.
POOLED_STATUSES = ('ok', 'truncated', 'insufficient_volume')


def pool(account_rows):
    """MICRO-average across accounts (sum the counts, then divide), never a
    macro average of per-account rates: a macro average lets an account with
    one ideal item swing the headline as hard as an account with fifteen.

    Only 'ok' and 'truncated' rows enter the pool. In particular an account
    whose grading_status is 'failed' is EXCLUDED even though its
    window_hits/should_have_ideal_items counts are still populated
    (sim_september.py:1064-1072 blanks the five RATE metrics but leaves the
    counts), so an unmeasured run would otherwise silently pollute the pool.

    DENOMINATOR HONESTY: recall is WINDOW-UNIQUE (thread re-quotes collapsed);
    precision and by_class are PER-EMAIL findings. Two different denominators.
    The report says so; if it did not, the next reader would "reconcile" them
    and break one.
    """
    rows = [r for r in (account_rows or [])
            if r.get('status') in POOLED_STATUSES]

    should_have = sum(int(r.get('should_have_ideal_items') or 0) for r in rows)
    window_hits = sum(int(r.get('window_hits') or 0) for r in rows)
    window_trayed = sum(int(r.get('window_trayed') or 0) for r in rows)
    item_hits = sum(int(r.get('item_hits') or 0) for r in rows)
    surfaced = sum(int(r.get('surfaced_items') or 0) for r in rows)
    unplaceable = sum(int(r.get('unplaceable_items') or 0) for r in rows)

    try:
        from sim_september import TRAY_HIT_WEIGHT, TRAY_RATE_CEILING
    except Exception:          # pragma: no cover - sim always importable
        TRAY_HIT_WEIGHT, TRAY_RATE_CEILING = 0.5, 0.15

    numerator = window_hits + TRAY_HIT_WEIGHT * window_trayed
    recall = round(numerator / should_have, 4) if should_have else None
    precision = round(item_hits / surfaced, 4) if surfaced else None
    tray_rate = round(window_trayed / should_have, 4) if should_have else None

    by_class = {}
    for r in rows:
        for cls, n in (r.get('by_class') or {}).items():
            by_class[cls] = by_class.get(cls, 0) + int(n or 0)

    capture = {'dropped_total': 0, 'sampled': 0, 'sampled_with_real_items': 0,
               'estimated_dropped_emails_with_items': 0}
    counts = {'in_window': 0, 'considered': 0, 'captured': 0, 'dropped': 0,
              'graded_emails': 0}
    bodies_truncated = 0
    for r in rows:
        for k in capture:
            capture[k] += int((r.get('capture_audit') or {}).get(k) or 0)
        for k in counts:
            counts[k] += int((r.get('counts') or {}).get(k) or 0)
        bodies_truncated += int(r.get('graded_bodies_truncated') or 0)

    wrong_date_emails = []
    for r in rows:
        wrong_date_emails.extend(r.get('wrong_date_emails') or [])

    return {
        'accounts_pooled': len(rows),
        'should_have_ideal_items': should_have,
        'recall_numerator': numerator,
        'window_hits': window_hits,
        'window_trayed': window_trayed,
        'item_hits': item_hits,
        'surfaced_items': surfaced,
        'recall': recall,
        'precision': precision,
        'tray_rate': tray_rate,
        'tray_rate_ceiling': TRAY_RATE_CEILING,
        'tray_rate_exceeded': bool(tray_rate is not None
                                   and tray_rate > TRAY_RATE_CEILING),
        'by_class': by_class,
        'wrong_date_count': int(by_class.get('WRONG_DATE') or 0),
        'wrong_date_emails': wrong_date_emails,
        'unplaceable_items': unplaceable,
        'capture_audit': capture,
        'counts': counts,
        'graded_bodies_truncated': bodies_truncated,
        'quotable': bool(should_have >= MIN_POOLED_IDEAL_ITEMS),
    }


# ---------------------------------------------------------------------------
# Grader cost (exact tokens + a LABELLED estimate)
# ---------------------------------------------------------------------------

def grader_token_usage(started_at, ended_at, db=None):
    """Exact grader token counts from claude_calls in [started_at, ended_at],
    plus a cost ESTIMATE from PRICE_PER_MTOK.

    The cost is NOT a measured fact — claude_calls has no cost column. And the
    caller tag does not distinguish a weekly run from a hand-run, so a sim
    hand-run inside this window inflates the sum. Both caveats are printed in
    the report footer.
    """
    out = {'calls': 0, 'tokens_in': 0, 'tokens_out': 0, 'cost_cents': 0,
           'models': [], 'error': None}
    try:
        if db is None:
            from database import Database
            db = Database()
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT model, COUNT(*), COALESCE(SUM(input_tokens), 0), "
                "COALESCE(SUM(output_tokens), 0) FROM claude_calls "
                "WHERE caller = ? AND called_at BETWEEN ? AND ? "
                "GROUP BY model",
                (GRADER_CALLER, started_at, ended_at),
            ).fetchall()
    except Exception as e:
        out['error'] = f'{type(e).__name__}: {e}'
        return out

    cost = 0.0
    for model, n, tin, tout in rows:
        pin, pout = PRICE_PER_MTOK.get(model, DEFAULT_PRICE_PER_MTOK)
        cost += (tin / 1_000_000.0) * pin + (tout / 1_000_000.0) * pout
        out['calls'] += int(n or 0)
        out['tokens_in'] += int(tin or 0)
        out['tokens_out'] += int(tout or 0)
        out['models'].append(model)
    out['cost_cents'] = int(round(cost * 100))
    return out


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

# 07:00 UTC. CORRECTED 2026-08-07: this used to read "the digest-QA grader
# starts at 07:30", which was never true — 07:30 only ever existed in
# render.yaml (which ships nothing on this project) while the live grader cron
# ran at 23:45 UTC. What 07:00 actually buys is 30 minutes before the
# in-process DB backup (web_server.py:1098-1104) and 2 hours before the
# earliest morning digest send, which is 09:00 UTC (measured 2026-08-07, not
# the 10:00 this file used to assert). The hour is unchanged; only the
# justification was wrong.
HARD_STOP_UTC_HOUR = 7


def _default_hard_stop_utc(now_utc=None):
    """Target wall-clock stop for the scheduled Monday slot: 07:00 UTC, which
    is 30 minutes before the in-process DB backup and 2 hours before the
    earliest morning digest send (09:00 UTC, measured 2026-08-07). Only
    applies to a run that STARTS before 07:00 UTC — a deliberate hand-trigger
    later in the day is bounded by the minute budget alone, not by a stop time
    that has already passed.

    NOT A HARD GUARANTEE despite the name: like the minute budget, this is
    checked ONLY BETWEEN accounts in run_weekly_number's loop, so it can skip
    accounts that have not started yet but cannot interrupt one already
    running. A slow account can still finish well after 07:00 UTC and run into
    the 07:30 backup, or past 09:00 into the morning sends. It will NOT
    collide with the digest-QA grader, which targets 02:15 UTC and finishes
    hours before this cron starts. See render.yaml's weekly-number cron
    comment."""
    now_utc = now_utc or datetime.utcnow()
    stop = now_utc.replace(hour=HARD_STOP_UTC_HOUR, minute=0, second=0,
                           microsecond=0)
    return stop if now_utc < stop else None


def _week_of(now_et):
    """ISO Monday of the week this run belongs to, America/New_York."""
    d = now_et.date()
    return (d - timedelta(days=d.weekday())).strftime('%Y-%m-%d')


def run_weekly_number(now=None, window_label=DEFAULT_WINDOW,
                      accounts_env=None, max_emails=None, runs=None,
                      budget_min=None, db=None, run_sim=None,
                      run_account_fn=None, send=None, send_email_fn=None,
                      token_usage_fn=None, hard_stop_utc=None):
    """Run the instrument end to end: resolve accounts, run each, pool, persist,
    and (when SEND is on) email the founder.

    Persists the snapshot row at run START with run_status='running' and
    UPDATEs it at the end. A manual overnight deploy restarting the web service
    mid-run would otherwise leave no row, no email, and no signal at all —
    and manual overnight deploys are the standing deploy policy, i.e. exactly
    this window.
    """
    now_et = now or _now_et()
    started_at = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    t_start = time.time()

    max_emails = max_emails or configured_max_emails()
    runs = runs or configured_runs()
    budget_min = budget_min or configured_budget_min()
    if send is None:
        send = weekly_number_send_enabled()

    if db is None:
        from database import Database
        db = Database()

    accounts, refused, skipped = resolve_accounts(accounts_env, db=db)
    start, end = resolve_window(window_label, now_et)

    report = {
        'week_of': _week_of(now_et),
        'generated_at': now_et.isoformat(),
        'window': {'label': window_label, 'start': start, 'end_exclusive': end},
        'accounts_requested': list(accounts),
        'refused': refused,
        'max_emails': max_emails,
        'runs_per_account': runs,
        'budget_min': budget_min,
        'shadow': (not send),
        'snapshot_id': None,
    }

    snapshot_id = None
    try:
        snapshot_id = db.save_weekly_number_snapshot(
            run_status='running', week_of=report['week_of'],
            window_label=window_label, window_start=start, window_end=end,
            accounts_requested=len(accounts), runs_per_account=runs,
            max_emails=max_emails, shadow=1 if not send else 0)
        report['snapshot_id'] = snapshot_id
    except Exception as e:
        report['snapshot_error'] = f'{type(e).__name__}: {e}'

    rows = []
    for s in skipped:
        rows.append({'email': s['email'], 'status': s['status'],
                     'error': s['reason']})

    runner = run_account_fn or run_account
    budget_s = budget_min * 60
    if hard_stop_utc is None:
        hard_stop_utc = _default_hard_stop_utc()
    report['hard_stop_utc'] = (hard_stop_utc.isoformat()
                               if hard_stop_utc else None)
    for i, email in enumerate(accounts):
        over_budget = (time.time() - t_start) > budget_s
        if hard_stop_utc is not None and datetime.utcnow() >= hard_stop_utc:
            over_budget = True
        if over_budget and i > 0:
            rows.append({'email': email, 'status': 'skipped_budget',
                         'error': f'budget {budget_min} min exhausted'})
            continue
        rows.append(runner(email, start, end, max_emails=max_emails,
                           runs=runs, run_sim=run_sim, db=db,
                           window_label=window_label))

    report['accounts'] = rows
    report['pooled'] = pool(rows)

    statuses = [r.get('status') for r in rows]
    report['counts_by_status'] = {
        'ok': statuses.count('ok'),
        'truncated': statuses.count('truncated'),
        'degraded': statuses.count('degraded'),
        'insufficient_volume': statuses.count('insufficient_volume'),
        'failed': statuses.count('failed'),
        'skipped_no_account': statuses.count('skipped_no_account'),
        'skipped_inactive': statuses.count('skipped_inactive'),
        'skipped_budget': statuses.count('skipped_budget'),
    }
    # RUN UNMEASURED: every account that actually got as far as grading had its
    # grader fail (the 2026-07-26 Opus-temperature dead-scoreboard class). The
    # headline must never print "recall 0%" or a blank percentage for that.
    graded_attempts = [r for r in rows if r.get('status') in
                       ('ok', 'truncated', 'degraded', 'insufficient_volume')]
    report['unmeasured'] = bool(
        graded_attempts and all(r.get('status') == 'degraded'
                                for r in graded_attempts))
    report['grader_models_used'] = sorted({
        r.get('grader_model_used') for r in rows if r.get('grader_model_used')})
    report['grader_fallback_used'] = any(
        r.get('grader_fallback_used') for r in rows)

    ended_at = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    usage_fn = token_usage_fn or grader_token_usage
    try:
        report['grader_usage'] = usage_fn(started_at, ended_at, db=db)
    except Exception as e:
        report['grader_usage'] = {'calls': 0, 'tokens_in': 0, 'tokens_out': 0,
                                  'cost_cents': 0, 'models': [],
                                  'error': f'{type(e).__name__}: {e}'}
    report['elapsed_s'] = round(time.time() - t_start, 1)

    # Environment facts the report must state honestly (read at call time).
    report['env'] = {
        'JUDGE_RENDER_RECONCILE': os.environ.get(
            'JUDGE_RENDER_RECONCILE', '(unset)'),
        'WEEKLY_NUMBER_ACCOUNTS': os.environ.get(
            'WEEKLY_NUMBER_ACCOUNTS', '(unset)'),
    }

    prev = None
    try:
        prev = db.get_previous_weekly_number_snapshot(window_label, started_at)
    except Exception:
        prev = None
    report['previous'] = prev

    subject, html, text = build_report_email(report, prev)
    report['subject'] = subject

    if snapshot_id is not None:
        try:
            db.finish_weekly_number_snapshot(
                snapshot_id, **_snapshot_fields(report))
        except Exception as e:
            report['snapshot_error'] = f'{type(e).__name__}: {e}'

    report['sent'] = False
    if send:
        try:
            fn = send_email_fn
            if fn is None:
                from email_service import send_email as fn
            to = (os.environ.get('NOTIFY_EMAIL')
                  or 'alixgrosbard@gmail.com').strip()
            fn(to=to, subject=subject, html_body=html, text_body=text)
            report['sent'] = True
            report['sent_to'] = to
        except Exception as e:
            report['send_error'] = f'{type(e).__name__}: {e}'
    return report


def _snapshot_fields(report):
    """Flatten the report into the weekly_number_snapshots column set."""
    import json
    p = report.get('pooled') or {}
    cbs = report.get('counts_by_status') or {}
    bc = p.get('by_class') or {}
    ca = p.get('capture_audit') or {}
    counts = p.get('counts') or {}
    usage = report.get('grader_usage') or {}
    # detail_json keeps the whole report MINUS the per-email graded detail
    # (bulky, and it carries real subject lines we don't want duplicated).
    slim = dict(report)
    slim['accounts'] = [
        {k: v for k, v in r.items() if k != 'graded_emails'}
        for r in (report.get('accounts') or [])
    ]
    slim.pop('previous', None)
    return {
        'run_status': 'complete',
        'completed_at': datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
        'accounts_ok': cbs.get('ok', 0) + cbs.get('truncated', 0),
        'accounts_failed': cbs.get('failed', 0) + cbs.get('degraded', 0),
        'accounts_insufficient': cbs.get('insufficient_volume', 0),
        'accounts_truncated': cbs.get('truncated', 0),
        'accounts_skipped': (cbs.get('skipped_no_account', 0)
                             + cbs.get('skipped_inactive', 0)
                             + cbs.get('skipped_budget', 0)),
        'should_have_items': p.get('should_have_ideal_items', 0),
        'recall_numerator': p.get('recall_numerator', 0),
        'recall': p.get('recall'),
        'precision_': p.get('precision'),
        'item_hits': p.get('item_hits', 0),
        'surfaced_items': p.get('surfaced_items', 0),
        'tray_items': p.get('window_trayed', 0),
        'tray_rate': p.get('tray_rate'),
        'tray_rate_exceeded': 1 if p.get('tray_rate_exceeded') else 0,
        'missed_event': int(bc.get('MISSED_EVENT') or 0),
        'wrong_date': int(bc.get('WRONG_DATE') or 0),
        'wrong_kid': int(bc.get('WRONG_KID') or 0),
        'missed_task': int(bc.get('MISSED_TASK') or 0),
        'extra_item': int(bc.get('EXTRA_ITEM') or 0),
        'demoted_to_tray': int(bc.get('DEMOTED_TO_TRAY') or 0),
        'unplaceable_items': p.get('unplaceable_items', 0),
        'emails_in_window': counts.get('in_window', 0),
        'emails_examined': counts.get('considered', 0),
        'emails_captured': counts.get('captured', 0),
        'emails_graded': counts.get('graded_emails', 0),
        'bodies_truncated': p.get('graded_bodies_truncated', 0),
        'capture_sampled': ca.get('sampled', 0),
        'capture_with_items': ca.get('sampled_with_real_items', 0),
        'capture_est_lost': ca.get('estimated_dropped_emails_with_items', 0),
        'quotable': 1 if p.get('quotable') else 0,
        'shadow': 1 if report.get('shadow') else 0,
        'grader_model': ', '.join(report.get('grader_models_used') or []) or None,
        'grader_fallback': 1 if report.get('grader_fallback_used') else 0,
        'grader_tokens_in': usage.get('tokens_in', 0),
        'grader_tokens_out': usage.get('tokens_out', 0),
        'grading_cost_cents': usage.get('cost_cents', 0),
        'detail_json': json.dumps(slim, default=str)[:400000],
    }


# ---------------------------------------------------------------------------
# The Monday email
# ---------------------------------------------------------------------------

CORAL = '#C44536'
INK = '#1A1A1F'
DIM = '#6B6B72'
LINE = '#E4DCD0'
CREAM = '#FDF8F3'
HEADER_BG = '#F7F0E6'


def _pct(v):
    return '—' if v is None else f'{round(v * 100)}%'


def _esc(s):
    import html
    return html.escape(str(s if s is not None else ''))


def _headline(report):
    """(text, is_unmeasured). Both numbers ALWAYS travel with their raw counts;
    a bare percentage is never emitted anywhere in this report."""
    p = report.get('pooled') or {}
    n = p.get('should_have_ideal_items') or 0
    if report.get('unmeasured'):
        failed = (report.get('counts_by_status') or {}).get('degraded', 0)
        total = len(report.get('accounts_requested') or [])
        return (f'RUN UNMEASURED — the grader failed on {failed}/{total} '
                f'accounts. No number this week.'), True
    hits = p.get('recall_numerator') or 0
    hits_s = (f'{hits:g}')
    txt = (f"recall {_pct(p.get('recall'))} ({hits_s}/{n} ideal items), "
           f"precision {_pct(p.get('precision'))} "
           f"({p.get('item_hits') or 0}/{p.get('surfaced_items') or 0} "
           f"surfaced items)")
    if not p.get('quotable'):
        txt += f" — NOT QUOTABLE, n={n} < {MIN_POOLED_IDEAL_ITEMS}"
    return txt, False


def _subject(report):
    p = report.get('pooled') or {}
    n_acc = (report.get('counts_by_status') or {}).get('ok', 0) + \
        (report.get('counts_by_status') or {}).get('truncated', 0)
    if report.get('unmeasured'):
        failed = (report.get('counts_by_status') or {}).get('degraded', 0)
        total = len(report.get('accounts_requested') or []) or failed
        return (f'RUN UNMEASURED — weekly number: grader failed on '
                f'{failed}/{total} accounts')
    n = p.get('should_have_ideal_items') or 0
    hits = p.get('recall_numerator') or 0
    core = (f"Weekly number: recall {_pct(p.get('recall'))} "
            f"({hits:g}/{n} items), precision {_pct(p.get('precision'))}")
    # NOT QUOTABLE must be visible in the SUBJECT LINE itself, not only the
    # body: the subject is what gets forwarded/quoted without anyone opening
    # the email, so "recall 53% (10/19 items)" reads like a real number even
    # though the body says NOT QUOTABLE right below the headline. This is the
    # ONLY prefix allowed to precede the WRONG_DATE incident marker below —
    # it flags data validity, not content, and both can be true at once.
    quotable = bool(p.get('quotable'))
    not_quotable_prefix = ('' if quotable else
                           f'NOT QUOTABLE (n={n}<{MIN_POOLED_IDEAL_ITEMS}) — ')
    wd = p.get('wrong_date_count') or 0
    if wd > 0:
        # WRONG_DATE > 0 is a same-day incident per the convergence plan, so it
        # leads the subject line — nothing else in the subject may precede it,
        # other than the NOT QUOTABLE data-validity marker above.
        return (f"{not_quotable_prefix}INCIDENT — WRONG_DATE {wd} | Weekly "
                f"number: recall {_pct(p.get('recall'))} ({hits:g}/{n}), "
                f"precision {_pct(p.get('precision'))}")
    return (f'{not_quotable_prefix}{core} — {n_acc} '
            f'account{"s" if n_acc != 1 else ""}')


def _blind_sample(report, k=5):
    """A1 blind sub-sample: up to k graded findings for the founder to
    spot-check the GRADER itself. Divergence tracking is a later build; the
    sample is not."""
    out = []
    for r in (report.get('accounts') or []):
        for ge in (r.get('graded_emails') or []):
            for f in (ge.get('findings') or []):
                out.append({
                    'subject': ge.get('subject'),
                    'class': f.get('class'),
                    'detail': (f.get('detail') or '')[:220],
                })
    if not out:
        return []
    # Evenly spaced so the sample spans the week rather than one account.
    step = max(1, len(out) // k)
    return out[::step][:k]


def build_report_email(report, prev_snapshot=None):
    """(subject, html, text). Body order is FIXED by the spec: headline,
    WRONG_DATE banner, class table, tray line, capture audit, per-account
    table, vs last week, footer."""
    p = report.get('pooled') or {}
    subject = _subject(report)
    head_txt, unmeasured = _headline(report)
    win = report.get('window') or {}
    cbs = report.get('counts_by_status') or {}
    ca = p.get('capture_audit') or {}
    counts = p.get('counts') or {}
    usage = report.get('grader_usage') or {}
    env = report.get('env') or {}

    H, T = [], []

    def add(h, t=None):
        H.append(h)
        if t is not None:
            T.append(t)

    # (1) headline
    add(f'<h1 style="font-size:22px;margin:0 0 6px;color:{CORAL};">'
        f'The weekly number</h1>'
        f'<p style="font-size:18px;font-weight:700;margin:0 0 4px;color:{INK};">'
        f'{_esc(head_txt)}</p>'
        f'<p style="color:{DIM};font-size:13px;margin:0 0 18px;">'
        f'Week of {_esc(report.get("week_of"))} · window '
        f'{_esc(win.get("label"))} {_esc(win.get("start"))} → '
        f'{_esc(win.get("end_exclusive"))} (end exclusive) · '
        f'{cbs.get("ok", 0) + cbs.get("truncated", 0)} account(s) pooled</p>',
        f'THE WEEKLY NUMBER — {head_txt}\n'
        f'Week of {report.get("week_of")} | window {win.get("label")} '
        f'{win.get("start")} -> {win.get("end_exclusive")} (end exclusive)\n')

    # (2) WRONG_DATE banner — above everything else
    wd = p.get('wrong_date_count') or 0
    if wd > 0:
        subs = []
        for e in (p.get('wrong_date_emails') or [])[:10]:
            subs.append(f'<li>{_esc(e.get("subject"))}</li>')
        add(f'<div style="background:{CORAL};color:#fff;padding:14px 16px;'
            f'border-radius:8px;margin:0 0 18px;">'
            f'<div style="font-weight:800;font-size:16px;">WRONG_DATE {wd} — '
            f'same-day incident per the convergence plan.</div>'
            f'<ul style="margin:8px 0 0;padding-left:20px;font-size:14px;">'
            f'{"".join(subs)}</ul></div>',
            f'\n!! WRONG_DATE {wd} — same-day incident per the convergence '
            f'plan.\n' + '\n'.join(
                f'   - {e.get("subject")}'
                for e in (p.get('wrong_date_emails') or [])[:10]) + '\n')

    # (3) class table — counts only, no percentages
    bc = p.get('by_class') or {}
    order = ('MISSED_EVENT', 'WRONG_DATE', 'WRONG_KID', 'MISSED_TASK',
             'EXTRA_ITEM', 'DEMOTED_TO_TRAY', 'OK')
    rows = ''.join(
        f'<tr><td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
        f'{c}</td><td style="padding:7px 12px;border-bottom:1px solid {LINE};'
        f'font-weight:700;font-variant-numeric:tabular-nums;">'
        f'{int(bc.get(c) or 0)}</td></tr>' for c in order)
    add(f'<h2 style="font-size:15px;margin:0 0 4px;color:{INK};">'
        f'Failure classes</h2>'
        f'<p style="color:{DIM};font-size:12px;margin:0 0 8px;">Per-email '
        f'findings (thread re-quotes included) — a different denominator from '
        f'recall, which is window-unique. Counts only, no percentages.</p>'
        f'<table style="width:100%;border-collapse:collapse;background:#fff;'
        f'border:1px solid {LINE};border-radius:8px;font-size:14px;'
        f'margin:0 0 18px;">{rows}</table>',
        '\nFAILURE CLASSES (per-email findings; thread re-quotes included — a '
        'different denominator from recall, which is window-unique)\n' +
        '\n'.join(f'  {c}: {int(bc.get(c) or 0)}' for c in order) + '\n')

    # (4) A2 tray line — exit criterion 2
    tr = p.get('tray_rate')
    ceiling = p.get('tray_rate_ceiling')
    tray_txt = (f'Tray rate {_pct(tr)} ({p.get("window_trayed") or 0}/'
                f'{p.get("should_have_ideal_items") or 0} ideal items trayed), '
                f'ceiling {_pct(ceiling)}.')
    if p.get('tray_rate_exceeded'):
        tray_txt += ' CEILING EXCEEDED — the tray is absorbing recall.'
    add(f'<p style="font-size:14px;margin:0 0 18px;'
        f'color:{CORAL if p.get("tray_rate_exceeded") else INK};'
        f'font-weight:{"700" if p.get("tray_rate_exceeded") else "400"};">'
        f'{_esc(tray_txt)}</p>',
        f'\nTRAY (A2, exit criterion 2): {tray_txt}\n')

    # (5) capture audit — the size of the hole the headline cannot see
    add(f'<h2 style="font-size:15px;margin:0 0 4px;color:{INK};">'
        f'Capture audit</h2>'
        f'<p style="font-size:14px;margin:0 0 18px;color:{INK};">'
        f'{counts.get("captured", 0)} captured of {counts.get("considered", 0)} '
        f'examined; {ca.get("dropped_total", 0)} dropped. Of '
        f'{ca.get("sampled", 0)} dropped emails sampled and graded, '
        f'{ca.get("sampled_with_real_items", 0)} contained a real item. '
        f'ESTIMATE: {ca.get("estimated_dropped_emails_with_items", 0)} dropped '
        f'emails with real items across the whole dropped pile. The headline '
        f'number cannot see any of these.</p>',
        f'\nCAPTURE AUDIT: {counts.get("captured", 0)} captured of '
        f'{counts.get("considered", 0)} examined; '
        f'{ca.get("dropped_total", 0)} dropped. '
        f'{ca.get("sampled_with_real_items", 0)}/{ca.get("sampled", 0)} '
        f'sampled dropped emails had real items. ESTIMATE '
        f'{ca.get("estimated_dropped_emails_with_items", 0)} dropped emails '
        f'with items.\n')

    # (6) per-account table — never a bare percentage. Both rates are DERIVED
    # from this row's own counts (not read off the sim's rate fields) so a
    # per-account figure can never disagree with the pooled arithmetic above.
    arows, atext = [], []
    for r in (report.get('accounts') or []):
        email = r.get('email')
        st = r.get('status')
        n = r.get('should_have_ideal_items') or 0
        num = (r.get('window_hits') or 0) + 0.5 * (r.get('window_trayed') or 0)
        surf = r.get('surfaced_items') or 0
        hits = r.get('item_hits') or 0
        pre = (f'{_pct(round(hits / surf, 4) if surf else None)} '
               f'({hits}/{surf} surfaced)')
        if st in ('ok', 'truncated'):
            rec = (f'{_pct(round(num / n, 4) if n else None)} '
                   f'({num:g}/{n} items)')
        elif st == 'insufficient_volume':
            rec = '0 ideal items — insufficient volume'
        else:
            rec = _esc(r.get('error') or st)
            pre = '—'
        cap = (f'{(r.get("counts") or {}).get("captured", "—")}/'
               f'{(r.get("counts") or {}).get("considered", "—")}')
        arows.append(
            f'<tr>'
            f'<td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
            f'{_esc(email)}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
            f'{rec}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
            f'{pre}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
            f'{_esc(cap)}</td>'
            f'<td style="padding:7px 12px;border-bottom:1px solid {LINE};">'
            f'{_esc(st)}</td></tr>')
        atext.append(f'  {email}: recall {rec} | precision {pre} | '
                     f'captured {cap} | {st}')
    add(f'<h2 style="font-size:15px;margin:0 0 8px;color:{INK};">Per account'
        f'</h2><table style="width:100%;border-collapse:collapse;'
        f'background:#fff;border:1px solid {LINE};border-radius:8px;'
        f'font-size:13px;margin:0 0 18px;"><thead><tr>'
        + ''.join(
            f'<th style="text-align:left;padding:8px 12px;background:'
            f'{HEADER_BG};font-size:11px;text-transform:uppercase;'
            f'letter-spacing:0.6px;color:{DIM};">{h}</th>'
            for h in ('Account', 'Recall', 'Precision', 'Captured', 'Status'))
        + f'</tr></thead><tbody>{"".join(arows)}</tbody></table>',
        '\nPER ACCOUNT\n' + '\n'.join(atext) + '\n')

    # (7) vs last week — both weeks' figures WITH both weeks' item counts
    if prev_snapshot:
        pn = prev_snapshot.get('should_have_items') or 0
        prev_txt = (
            f'Last week ({prev_snapshot.get("week_of")}): recall '
            f'{_pct(prev_snapshot.get("recall"))} '
            f'({prev_snapshot.get("recall_numerator") or 0:g}/{pn} items), '
            f'precision {_pct(prev_snapshot.get("precision_"))} '
            f'({prev_snapshot.get("item_hits") or 0}/'
            f'{prev_snapshot.get("surfaced_items") or 0} surfaced). '
            f'This week: {head_txt}. No trend arrow: the no-change '
            f'week-to-week spread has not been measured yet, and the two '
            f'weeks’ denominators differ.')
    else:
        prev_txt = ('No previous complete run for this window label — this is '
                    'the baseline week, so there is no trend yet.')
    add(f'<p style="font-size:13px;color:{DIM};margin:0 0 18px;">'
        f'{_esc(prev_txt)}</p>',
        f'\nVS LAST WEEK: {prev_txt}\n')

    # (8) footer — all of it
    foot = []
    foot.append(
        f'Accounts: {cbs.get("ok", 0)} ok, {cbs.get("truncated", 0)} '
        f'truncated, {cbs.get("insufficient_volume", 0)} insufficient volume, '
        f'{cbs.get("degraded", 0)} grader-failed, {cbs.get("failed", 0)} '
        f'failed, {cbs.get("skipped_no_account", 0)} no account, '
        f'{cbs.get("skipped_inactive", 0)} inactive, '
        f'{cbs.get("skipped_budget", 0)} skipped for budget.')
    for r in (report.get('accounts') or []):
        if r.get('status') in ('failed', 'degraded', 'skipped_no_account',
                               'skipped_inactive', 'skipped_budget'):
            foot.append(f'  {r.get("email")}: {r.get("status")} — '
                        f'{r.get("error") or "(no detail)"}')
    for rf in (report.get('refused') or []):
        foot.append(f'REFUSED {rf.get("email")}: {rf.get("reason")}')
    foot.append(
        f'Cap {report.get("max_emails")} emails per account per run. Window '
        f'{win.get("label")} {win.get("start")} → {win.get("end_exclusive")} '
        f'(end exclusive). The live fetch keeps the OLDEST tail of a window '
        f'(window_selection=oldest_first), so a truncated account is a slice '
        f'of the oldest part of its window, not a random sample.')
    trunc = [r.get('email') for r in (report.get('accounts') or [])
             if r.get('window_truncated')]
    foot.append('Window truncated for: ' + (', '.join(trunc) if trunc
                                            else 'none.'))
    # Hardcoded, not interpolated from runs_per_account: WEEKLY_NUMBER_RUNS is
    # accepted and forwarded (see configured_runs docstring) but not wired to
    # a real multi-run path, so the footer must never print a run count that
    # was not actually run.
    foot.append(
        '1 run per account. Single run per account, no variance band yet '
        'measured; the same account measured 19%/77%/22% across three hand '
        'runs with no product change. sim_september states the published '
        'number is a median of 3 — this instrument is not there yet.')
    foot.append(
        f'Grader model(s) used: '
        f'{", ".join(report.get("grader_models_used") or []) or "none"}; '
        f'fallback used: {bool(report.get("grader_fallback_used"))}.')
    foot.append(
        f'Emails graded {counts.get("graded_emails", 0)}; graded bodies '
        f'middle-truncated (A3): {p.get("graded_bodies_truncated", 0)}. '
        f'Grader tokens {usage.get("tokens_in", 0)} in / '
        f'{usage.get("tokens_out", 0)} out across {usage.get("calls", 0)} '
        f'calls. Cost ESTIMATE ${usage.get("cost_cents", 0) / 100.0:.2f} — an '
        f'estimate, not a measured fact: claude_calls has no cost column, and '
        f'the caller tag does not distinguish this weekly run from a hand-run '
        f'in the same window.')
    foot.append('A4: live rule count not instrumented (Amendment A4 open).')
    foot.append(
        f'C6: JUDGE_RENDER_RECONCILE = '
        f'{env.get("JUDGE_RENDER_RECONCILE")}. While unset, the resurrection '
        f'class is a live exposure.')
    foot.append('B1: this is a parse-stage number, not the rendered-manifest '
                'number.')
    foot.append(
        'B6: the Sep-2025 archive window is not included. The replay clock IS '
        'anchored (sim_september.py:800-812), but the roster is today’s '
        'roster (_seed_shadow_db reads live children), so replaying an archive '
        'window would manufacture WRONG_KID.')
    # CORRECTED 2026-08-07. This line used to state the quiet band as
    # 01:00-10:00 UTC. That was never measured, and it is wrong at BOTH ends:
    # counting every active user's digest_time through their own timezone,
    # 01:00 UTC carries one send and 09:00 UTC carries one. The counted-empty
    # band is 02:00-08:00 UTC (23:00 UTC 20 users, 11:00 UTC 26, 12:00 5,
    # 14:00 5, 10:00 2, one each at 00/01/09/13/16/21). The Monday 05:30 UTC
    # slot sits inside the corrected band, so the mitigation claim itself
    # still holds -- only the stated boundaries were false. Single source of
    # truth for this band is now digest_qa.quiet_window_state.
    foot.append('B7: grading runs in the web process; B7 is not closed. '
                'Mitigation is the quiet window (Monday 05:30 UTC, inside the '
                'measured 02:00-08:00 UTC band with no digest sends).')
    foot.append('B5: per-failure-family precision/recall cut not yet computed.')
    foot.append(f'WEEKLY_NUMBER_ACCOUNTS = '
                f'{env.get("WEEKLY_NUMBER_ACCOUNTS")} (can only narrow the '
                f'consented set).')
    warn_rows = [r for r in (report.get('accounts') or [])
                 if (r.get('safety') or {}).get('state_untouched') is False]
    if warn_rows:
        tables = sorted({t for r in warn_rows
                         for t in ((r.get('safety') or {}).get('state_diff')
                                   or {})})
        foot.append(
            f'WARN (not an incident): state_untouched=False for '
            f'{", ".join(r.get("email") for r in warn_rows)}; diffing tables: '
            f'{", ".join(tables) or "unknown"}. Shadow-DB isolation is '
            f'structural (sim_september.py:208-275), and _STATE_TABLES is also '
            f'written by the sender-bindings cron (04:00 UTC), the watchdog '
            f'(every 10 min) and inbound SMS, so a diff is not proof of a sim '
            f'write.')
    if report.get('shadow'):
        foot.append('SHADOW MODE: WEEKLY_NUMBER_SEND_ENABLED is off, so this '
                    'run persisted a snapshot and sent no email.')

    sample = _blind_sample(report)
    if sample:
        foot.append('A1 blind sub-sample — spot-check the GRADER, not the '
                    'product. Reply with any of these you disagree with:')
        for s in sample:
            foot.append(f'  [{s.get("class")}] {s.get("subject")} — '
                        f'{s.get("detail")}')

    add('<h2 style="font-size:15px;margin:0 0 8px;color:%s;">Footer</h2>'
        '<div style="font-size:12px;color:%s;line-height:1.7;">%s</div>'
        % (INK, DIM, '<br>'.join(_esc(f) for f in foot)),
        '\nFOOTER\n' + '\n'.join(foot) + '\n')

    html = (
        '<!doctype html><html><body style="font-family:-apple-system,'
        f'BlinkMacSystemFont,\'Segoe UI\',sans-serif;background:{CREAM};'
        f'color:{INK};margin:0;padding:24px;">'
        '<div style="max-width:680px;margin:0 auto;">'
        + ''.join(H) +
        '</div></body></html>')
    text = ''.join(T)
    return subject, html, text
