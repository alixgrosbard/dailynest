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
rmtree's it in a finally. The second basis (below) is read-only on the same
terms: resend_grader's demand half seeds the same kind of shadow DB, its
delivered half is SELECT-only, and it proves state_untouched itself rather than
trusting the caller to check.

TWO BASES, ONE REPORT SHAPE. run_account can produce its number two ways:

  'sim'     sim_september.run_september_sim — old mail replayed through
            today's pipeline, graded against that same pipeline's reading of
            the mail. Circular by construction, and the only basis we have had
            until now.
  'resend'  resend_grader.grade_resend_window — the family's REAL mail graded
            against the digest they REALLY received, fetched back from Resend.
            Not circular. Gated by WEEKLY_NUMBER_RESEND_GRADER_ENABLED, default
            OFF, read at call time inside run_account.

The resend basis is adapted into the sim's result SHAPE
(_resend_grade_as_sim_result) rather than teaching the rest of this module a
second dialect: one reading side, two producers. Where the shapes genuinely
disagree the adapter says so out loud instead of filling a zero — the capture
audit is the case that matters, see that function.

SUNSET FOR WEEKLY_NUMBER_RESEND_GRADER_ENABLED. The flag AND the
sim_september branch inside run_account retire together once the resend basis
has produced FOUR consecutive quotable weekly snapshots and the founder
approves. sim_september stays importable for hand-run diagnostics after that;
it just stops being run_account's default path.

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
    # Widened 2026-08-13 to fix n, not to widen blast radius. The 2026-08-03
    # run pooled 19 ideal items against the bar of 20 below and failed it by
    # one, so a three-account pool is roughly a coin flip to return NOT
    # QUOTABLE, and even when it clears, one item is ~5% of the headline --
    # the instrument could not resolve any change smaller than that. Six
    # accounts put the expected pool near 38 and the resolution near 2.6%.
    # Same read-only terms as every account above; cost scales linearly
    # (~$3-5 per account-run, so ~$18-30/week against the $50 proving-week
    # ceiling).
    'jpkafenbaum@gmail.com',         # consent granted 2026-08-13
    'beckykatzdavis@gmail.com',      # consent granted 2026-08-13
    'samanthasrappaport@gmail.com',  # consent granted 2026-08-13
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
    'claude-opus-5': (5.0, 25.0),
    'claude-opus-4-8': (5.0, 25.0),
    'claude-opus-4-7': (5.0, 25.0),
    'claude-opus-4-1': (15.0, 75.0),
    'claude-sonnet-4-6': (3.0, 15.0),
    'claude-haiku-4-5-20251001': (1.0, 5.0),
}
DEFAULT_PRICE_PER_MTOK = (5.0, 25.0)   # assume the current Opus grader when unknown

# The grader's caller tag in claude_calls. NOTE: it does not distinguish a
# weekly run from a hand-run, so a window-scoped sum can over-count if someone
# hand-runs a sim during the weekly slot.
GRADER_CALLER = 'september_sim_grader'

# EVERY caller tag a weekly run can spend grader tokens under. The cost line
# must stay honest whichever basis ran, and a tag missing from here reads as
# "this run cost nothing", which is the flattering direction. 'resend_grader'
# is the two grading passes; 'resend_grader_screen' is the cheap metadata
# screen in front of them (both set in resend_grader.py's _log_claude calls).
GRADER_CALLERS = (GRADER_CALLER, 'resend_grader', 'resend_grader_screen')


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


def resend_grader_enabled():
    """Which BASIS run_account measures on. OFF (the default) = the sim, byte
    for byte as before. ON = resend_grader, which grades the family's real mail
    against the digest they really received.

    CHAINED to the master switch, in the code and in web_server's _KNOWN_FLAGS,
    for the same reason WEEKLY_NUMBER_SEND_ENABLED is: the only caller is
    run_account, run_account is only reached through a weekly-number run, and a
    master-off run does not happen at all. Reporting `effective: true` at
    /admin/flags for a basis that nothing is currently running would be a lie in
    the one direction that gets acted on.

    Read at CALL TIME inside run_account, never cached at import, so a Render
    flip takes effect on the next run with no redeploy. Rollback is unsetting
    it: the sim branch is untouched and still there.

    SUNSET: this flag and the sim_september branch inside run_account retire
    together once the resend basis has produced FOUR consecutive quotable
    weekly snapshots and the founder approves.
    """
    return weekly_number_enabled() and _truthy(
        os.environ.get('WEEKLY_NUMBER_RESEND_GRADER_ENABLED'))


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


# THE CAPTURE AUDIT THIS BASIS DOES NOT HAVE, stated rather than zeroed.
#
# sim_september samples the emails its SCANNER threw away, grades that sample,
# and extrapolates — that is how a capture failure gets a number there. The
# resend basis has no such sample and does not need one: build_demand_corpus
# hands the grader EVERY in-window email whatever the scanner thought of it, so
# an email the scanner wrongly dropped is graded inside the headline itself, as
# MISSED_EVENT or MISSED_TASK.
#
# ran=False WITH A REASON, never a dict of zeros. Zeros render as "of 40
# dropped emails sampled and graded, 0 contained a real item. ESTIMATE 0" —
# we looked and found nothing — which is the flattering absence this whole
# instrument exists to refuse. The reason travels all the way to the report;
# see build_report_email's capture section.
_RESEND_CAPTURE_AUDIT = {
    'ran': False,
    'reason': ('this basis has no scanner-drop sampling; capture failures '
               'surface as MISSED_EVENT/MISSED_TASK directly'),
}


# THE TWO CLASSES BOTH PASSES CAN SEE, and the reason by_class takes the MAX of
# the two rather than the recall count alone.
#
# The recall pass reads owed items; the precision pass reads shown items. A
# wrong-dated item is a finding on BOTH, so SUMMING would print WRONG_DATE 4 for
# two wrong dates. But recall-only UNDER-counts, and there are three real paths
# to a precision-side WRONG_DATE that recall never sees: a batch where the
# grader silently omits a row for one email (grade_recall counts exactly this as
# emails_missing_grader_row), the recall prompt's own instruction to skip
# generic newsletters and pure FYI while precision still judges the shown item,
# and ordinary inter-rater disagreement between two independent Opus calls. None
# of those fails the account, so the finding simply vanished from the report —
# with no INCIDENT prefix — on the one class the convergence plan calls a
# same-day incident.
#
# max() is the only aggregation that is wrong in neither direction: it can never
# double-count an item both passes found, and can never print fewer than the
# larger pass alone found. Scoped to these two classes ONLY. MISSED_EVENT,
# MISSED_TASK and DEMOTED_TO_TRAY have no precision-side equivalent (the
# precision prompt forbids all three), and EXTRA_ITEM has no recall-side one, so
# recall-only and precision-only sourcing stay correct for those.
_BOTH_PASS_CLASSES = ('WRONG_DATE', 'WRONG_KID')


def _resend_grade_as_sim_result(demand_corpus, delivered_corpus, grade_result,
                                window, user_id=None):
    """resend_grader's output, in sim_september.run_september_sim's SHAPE.

    ONE READING SIDE, TWO PRODUCERS. run_account, pool, _snapshot_fields and
    build_report_email all read the sim's shape and have done since this module
    was written. Teaching them a second dialect would mean four readers each
    branching on basis, which is four places for the two bases to drift apart.
    So the translation happens once, here, and everything downstream is
    basis-agnostic except where the basis genuinely changes what a number MEANS
    (the precision ceiling, the capture audit, the footer's basis line).

    Where the two shapes do not correspond, this fills in the honest answer and
    not the convenient one:

      capture_audit   _RESEND_CAPTURE_AUDIT — ran=False plus the reason. Never
                      a zeroed dict.
      by_class        the RECALL pass supplies every class it can see (OK,
                      MISSED_*, WRONG_*, DEMOTED_TO_TRAY) and the PRECISION
                      pass supplies EXTRA_ITEM ALONE. They are not summed: the
                      two passes count different objects (owed items vs shown
                      items) and the same wrong-dated item is a finding on
                      both, so summing would print WRONG_DATE 4 for two wrong
                      dates — on the one class the convergence plan calls a
                      same-day incident. EXTRA_ITEM is the only class the
                      recall pass is forbidden to emit, so it is the only one
                      taken from precision. WRONG_DATE and WRONG_KID, which
                      BOTH passes can see, take the MAX of the two counts —
                      never the sum, never recall alone. See
                      _BOTH_PASS_CLASSES for the three paths by which a
                      precision-side wrong date was otherwise vanishing from
                      the report entirely.
      item_hits       from the PRECISION summary, because it is precision's
                      numerator and pool() recomputes item_hits/surfaced_items.
                      The recall pass forbids EXTRA_ITEM, so ITS item_hits over
                      ITS surfaced_items is 1.0 by construction — sourcing this
                      from the recall pass publishes a perfect precision nobody
                      measured. resend_grader's own headline already resolves
                      this; we read its headline rather than re-deriving.
      window_truncated  true if EITHER half was capped: a truncated source
                      fetch or a truncated digest read both make the number a
                      floor, and run_account's status must say so either way.

    The extra key `resend` carries what has no sim equivalent at all (the
    ceiling caveat's downgrade count, the screen's counts, the digest read, the
    caveat list). run_account copies it onto the row; nothing else reads the
    sim shape for it.
    """
    grade_result = grade_result or {}
    demand_corpus = demand_corpus if isinstance(demand_corpus, dict) else {}
    delivered_corpus = delivered_corpus or {}

    head = grade_result.get('headline') or {}
    recall = grade_result.get('recall') or {}
    precision = grade_result.get('precision') or {}
    r_sum = recall.get('summary') or {}
    p_sum = precision.get('summary') or {}
    r_grader = recall.get('grader') or {}
    p_grader = precision.get('grader') or {}

    r_bc = dict(r_sum.get('by_class') or {})
    p_bc = dict(p_sum.get('by_class') or {})
    by_class = {c: int(n or 0) for c, n in r_bc.items()}
    by_class['EXTRA_ITEM'] = int(p_bc.get('EXTRA_ITEM') or 0)
    for cls in _BOTH_PASS_CLASSES:
        by_class[cls] = max(int(by_class.get(cls) or 0),
                            int(p_bc.get(cls) or 0))

    counts_in = demand_corpus.get('counts') or {}
    truncated = bool(demand_corpus.get('window_truncated')
                     or delivered_corpus.get('truncated'))

    # A1's blind sub-sample reads graded_emails and shows the founder findings
    # to argue with. The PRECISION pass's findings are the ones this basis
    # mechanically rewrites (see _downgrade_unsupportable_extras), so they are
    # exactly the verdicts most worth spot-checking; they ride along labelled
    # by the digest they came from, since a digest block has no subject line of
    # its own that means anything to a reader.
    graded_emails = list(recall.get('graded_emails') or [])
    for gb in (precision.get('graded_blocks') or []):
        graded_emails.append({
            'id': gb.get('digest_history_id'),
            'subject': f"[digest delivered {gb.get('sent_at')}]",
            'findings': list(gb.get('findings') or []),
        })

    summary = {
        'hit_rate_v2': head.get('recall_hit_rate_v2'),
        'precision': head.get('precision'),
        'item_hits': head.get('item_hits'),
        'should_have_ideal_items': head.get('should_have_ideal_items'),
        'window_hits': head.get('window_hits'),
        'window_trayed': head.get('window_trayed'),
        'surfaced_items': head.get('surfaced_items'),
        'tray_rate': head.get('tray_rate'),
        'tray_rate_exceeded': bool(head.get('tray_rate_exceeded')),
        'by_class': by_class,
        'wrong_date_count': int(by_class.get('WRONG_DATE') or 0),
        'wrong_date_emails': list(r_sum.get('wrong_date_emails') or []),
        'unplaceable_items': head.get('unplaceable_items') or 0,
        'grading_status': grade_result.get('grading_status') or 'ok',
        'graded_bodies_truncated': r_sum.get('graded_bodies_truncated') or 0,
        'capture_audit': dict(_RESEND_CAPTURE_AUDIT),
        'window_truncated': truncated,
    }

    return {
        'user_id': user_id if user_id is not None else demand_corpus.get(
            'user_id'),
        'basis': 'resend',
        'window': dict(window or {}),
        'grading_status': grade_result.get('grading_status') or 'ok',
        'window_truncated': truncated,
        'window_examined': demand_corpus.get('window_examined'),
        'window_total_available': demand_corpus.get('window_total_available'),
        'window_selection': demand_corpus.get('window_selection'),
        'grader_model_used': (r_grader.get('grader_model_used')
                              or p_grader.get('grader_model_used')),
        'grader_fallback_used': bool(r_grader.get('grader_fallback_used')
                                     or p_grader.get('grader_fallback_used')),
        'counts': {
            'in_window': counts_in.get('in_window'),
            'considered': counts_in.get('considered'),
            'captured': counts_in.get('captured'),
            'dropped': counts_in.get('dropped'),
            'graded_emails': recall.get('emails_graded'),
            'max_emails_cap': counts_in.get('max_emails_cap'),
        },
        'summary': summary,
        'graded_emails': graded_emails,
        'safety': grade_result.get('safety') or {},
        # No sim equivalent. run_account copies this onto the row; the ceiling
        # caveat and the footer's basis line are built off it.
        'resend': {
            'extra_items_downgraded': int(
                precision.get('extra_items_downgraded') or 0),
            'unverifiable_pre_window': int(
                precision.get('unverifiable_pre_window') or 0),
            # The other two ways our own evidence goes missing. Carried because
            # the ceiling caveat is sized off the whole gap, not off the
            # downgrade count alone: the precision prompt tells the grader to
            # resolve doubt to UNVERIFIABLE_PRE_WINDOW itself, so the
            # code-level downgrade only ever catches the residual and zero
            # downgrades is the COMMON case on a run whose evidence was badly
            # incomplete.
            'corpus_omitted': int(
                precision.get('source_emails_omitted_for_size') or 0),
            'window_truncated': truncated,
            # Recall's own under-answer counter. grade_recall increments this
            # when a batch SUCCEEDS but the grader returns no row for one of
            # its emails, which is the one visible signal that the recall
            # by_class above may be incomplete for a reason other than a
            # grading failure. It is dropped by every other reader, so it has
            # to ride out here or it never reaches a human.
            'emails_missing_grader_row': int(
                recall.get('emails_missing_grader_row')
                or r_sum.get('emails_missing_grader_row') or 0),
            # Precision's own two under-answer counters, carried for the same
            # reason and by the same route. They are NOT one counter split in
            # two for tidiness: a missing row means a delivered digest's whole
            # content sat out of the denominator, while a short findings list
            # means SOME of one digest's shown items were never judged, which
            # shrinks the denominator while leaving item_hits alone and so
            # moves precision UP. A reader has to be able to tell them apart.
            'blocks_missing_grader_row': int(
                precision.get('blocks_missing_grader_row')
                or p_sum.get('blocks_missing_grader_row') or 0),
            'shown_items_missing_findings': int(
                precision.get('shown_items_missing_findings')
                or p_sum.get('shown_items_missing_findings') or 0),
            'screen': dict(grade_result.get('screen') or {}),
            'screen_leakage_audit': grade_result.get('screen_leakage_audit'),
            'digests_examined': delivered_corpus.get('digests_examined'),
            'digests_resend_ok': delivered_corpus.get('digests_resend_ok'),
            'digests_fallback_used': delivered_corpus.get(
                'digests_fallback_used'),
            'degraded': bool(delivered_corpus.get('degraded')),
            'conservation_issues': list(
                grade_result.get('conservation_issues') or []),
            'caveats': list(grade_result.get('caveats') or []),
        },
    }


def _run_resend_basis(user_id, start, end, max_emails, db, shadow_dir,
                      resend_mod, window_label=DEFAULT_WINDOW):
    """One account, graded on the delivered digest. Returns the sim-shaped dict.

    The pipeline is resend_grader's own, in its own order: fetch what she was
    SENT, fetch what her inbox OWED her, screen the owed pile down cheaply,
    audit what the screen threw away, then grade both directions.

    THE SCREEN IS WIRED IN, and its audit with it. Without the screen this
    grades every in-window email (up to 400) on Opus, which is roughly a 5x
    cost multiple for no accuracy gain — narrowing it is what the screen was
    built for. But a screen is an unmeasured filter sitting in the middle of a
    measurement instrument, so audit_screen_leakage is REALLY RUN, with a real
    grader, not called with no grader so it can return a tidy ran=False: it
    full-grades a sample of what the screen threw away and reports how much of
    it carried real items. That number sizes a hole in OUR instrument, not a
    customer-visible failure, so it rides out under its own key and is never
    summed with anything on the product's scoreboard.

    The audit is also the one step here allowed to fail without failing the
    account. It measures the measurement; losing it costs us a caveat, while
    letting it raise would cost the whole week's number for that account.

    The roster is the real household roster, read the same way sim_september
    reads it (db.get_user_children), and it goes to BOTH passes: the shared
    rules treat roster-supported attribution as correct inference, so a pass
    without the roster marks every correctly-inferred kid WRONG_KID.
    """
    demand = resend_mod.build_demand_corpus(
        user_id, start, end, real_db=db, max_emails=max_emails,
        shadow_dir=shadow_dir)
    delivered = resend_mod.build_delivered_corpus(db, user_id, start, end)

    screen_result = resend_mod.screen_source_emails(
        demand.get('source_emails') or [])
    try:
        # The sim's batch grader is the real full read here, and it is the
        # right one: the audit asks "what SHOULD have been found in an email
        # our own screen refused to read", which is that grader's exact
        # question. It logs under a caller tag GRADER_CALLERS already sums, so
        # the cost line stays complete.
        import sim_september
        leakage = resend_mod.audit_screen_leakage(
            screen_result[1], grade_batch=sim_september._default_grade_batch)
    except Exception as e:
        leakage = {'audit_kind': 'screen_leakage', 'ran': False,
                   'reason': f'audit raised: {type(e).__name__}: {e}'[:200]}

    try:
        roster = db.get_user_children(user_id) or []
    except Exception as e:
        # A roster we cannot read is not a reason to abandon the run, but it IS
        # a reason the WRONG_KID count that follows reads harsher than it
        # should, so it is printed rather than swallowed.
        print(f"[weekly-number] roster unavailable for {user_id}: {e}")
        roster = None

    graded = resend_mod.grade_resend_window(
        demand, delivered, screen_result=screen_result, leakage_audit=leakage,
        roster=roster)

    window = {'start': start, 'end_exclusive': end, 'label': window_label}
    return _resend_grade_as_sim_result(demand, delivered, graded, window,
                                       user_id=user_id)


def run_account(email, start, end, max_emails=None, runs=None,
                run_sim=None, db=None, window_label=DEFAULT_WINDOW,
                resend_mod=None):
    """Run ONE consented account on the live basis and return the report row.

    Never raises: any exception becomes status 'failed' with its type and
    message, so one bad account cannot sink the weekly number.

    WHICH BASIS is decided here and nowhere else, by resend_grader_enabled()
    read at CALL TIME. OFF (the default) runs sim_september exactly as this
    function always has, and resend_grader is not imported at all on that path.
    ON runs _run_resend_basis and translates its answer into the sim's shape,
    so everything below this branch is basis-agnostic. (sim_september IS still
    imported on the resend path, for the screen-leakage audit's batch grader
    and for the scoring math resend_grader borrows; what never runs there is
    run_september_sim.) row['basis'] records which one actually ran, because a
    number whose basis is not stated is a number that will eventually be
    compared against the wrong week.

    Two things this adds over calling either grader directly:
      1. email -> user_id resolution (both entry points take a user_id).
      2. Its own shadow dir, rmtree'd in a finally. run_september_sim
         mkdtemp()s one and never removes it (there is no rmtree anywhere in
         sim_september.py), which is a leak for a standing weekly job;
         build_demand_corpus does the same, and takes the same shadow_dir.

    resend_mod is the injection seam for the resend basis (the resend_grader
    module, or a stand-in in tests). It is only consulted when the flag is on.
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

    use_resend = resend_grader_enabled()
    row['basis'] = 'resend' if use_resend else 'sim'
    if use_resend:
        if resend_mod is None:
            import resend_grader
            resend_mod = resend_grader
    elif run_sim is None:
        import sim_september
        run_sim = sim_september.run_september_sim

    shadow_dir = tempfile.mkdtemp(prefix='weekly_number_shadow_')
    t0 = time.time()
    try:
        if use_resend:
            result = _run_resend_basis(
                user['id'], start, end, max_emails, db, shadow_dir,
                resend_mod, window_label=window_label)
        else:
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

    # WHY THE CAPTURE-AUDIT REASON IS COPIED UP. The five keys above collapse a
    # not-run audit to zeros, which renders as "sampled 0, found 0, ESTIMATE 0"
    # — indistinguishable from an audit that ran and found nothing. Only a basis
    # that states WHY it has no sampling gets to say so; the sim supplies no
    # reason, so its row is unchanged key-for-key.
    if capture.get('reason'):
        row['capture_audit']['reason'] = capture['reason']

    # WHY THE SAFETY REASON IS COPIED UP TOO. _state_safety returns
    # state_untouched=None WITH a reason when the read-only guarantee could not
    # be VERIFIED, which is a different thing from False (a write was actually
    # detected). Dropping the reason left the footer with nothing to
    # distinguish them, and its warning fired only on `is False`, so an
    # UNVERIFIED run rendered no warning at all — the exact silent pass the
    # check exists to prevent. Only written when there is one, so a clean row
    # keeps the keys it always had.
    if safety.get('reason'):
        row['safety']['reason'] = safety['reason']

    # THE CEILING FIGURE. On the resend basis the precision pass mechanically
    # rewrites EXTRA_ITEM to UNVERIFIABLE_PRE_WINDOW whenever our own evidence
    # was incomplete, which on a real account is nearly always. So its precision
    # is a CEILING on correctness, not a measurement of it, and the count of
    # rewrites is what lets every renderer say so. Written only on the resend
    # basis: the sim never downgrades anything, and every reader treats a
    # missing key as 0, so the sim row keeps exactly the keys it always had.
    resend_detail = result.get('resend') or {}
    if resend_detail:
        row['extra_items_downgraded'] = int(
            resend_detail.get('extra_items_downgraded') or 0)
        row['emails_missing_grader_row'] = int(
            resend_detail.get('emails_missing_grader_row') or 0)
        row['blocks_missing_grader_row'] = int(
            resend_detail.get('blocks_missing_grader_row') or 0)
        row['shown_items_missing_findings'] = int(
            resend_detail.get('shown_items_missing_findings') or 0)
        row['resend'] = resend_detail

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

    # A basis that has no drop sampling says so, instead of contributing four
    # zeros that read as a clean audit. Only added when a row supplied a reason,
    # so a pool of sim rows is untouched key-for-key.
    capture_reasons = sorted({(r.get('capture_audit') or {}).get('reason')
                              for r in rows
                              if (r.get('capture_audit') or {}).get('reason')})
    if capture_reasons:
        capture['ran'] = any((r.get('capture_audit') or {}).get('ran')
                             for r in rows)
        capture['reason'] = '; '.join(capture_reasons)

    # THE PRECISION CEILING, POOLED. Counted only off resend rows because only
    # that basis downgrades; summed rather than maxed because each downgrade is
    # one item whose correctness we could not confirm either way.
    bases = sorted({(r.get('basis') or 'sim') for r in rows})
    extra_items_downgraded = sum(
        int(r.get('extra_items_downgraded') or 0) for r in rows
        if r.get('basis') == 'resend')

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
        'bases': bases,
        'extra_items_downgraded': extra_items_downgraded,
    }


# ---------------------------------------------------------------------------
# Grader cost (exact tokens + a LABELLED estimate)
# ---------------------------------------------------------------------------

def grader_token_usage(started_at, ended_at, db=None):
    """Exact grader token counts from claude_calls in [started_at, ended_at],
    plus a cost ESTIMATE from PRICE_PER_MTOK.

    Sums over EVERY tag in GRADER_CALLERS, not just the sim's, so the cost line
    stays honest whichever basis ran: a resend-graded run spends under
    'resend_grader' and 'resend_grader_screen' and would otherwise report as
    free.

    The cost is NOT a measured fact — claude_calls has no cost column. And the
    caller tags do not distinguish a weekly run from a hand-run, so a sim or
    grader hand-run inside this window inflates the sum. Both caveats are
    printed in the report footer.
    """
    out = {'calls': 0, 'tokens_in': 0, 'tokens_out': 0, 'cost_cents': 0,
           'models': [], 'error': None}
    try:
        if db is None:
            from database import Database
            db = Database()
        with db._connection() as conn:
            placeholders = ', '.join('?' for _ in GRADER_CALLERS)
            rows = conn.execute(
                "SELECT model, COUNT(*), COALESCE(SUM(input_tokens), 0), "
                "COALESCE(SUM(output_tokens), 0) FROM claude_calls "
                f"WHERE caller IN ({placeholders}) "
                "AND called_at BETWEEN ? AND ? "
                "GROUP BY model",
                tuple(GRADER_CALLERS) + (started_at, ended_at),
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
        'WEEKLY_NUMBER_RESEND_GRADER_ENABLED': os.environ.get(
            'WEEKLY_NUMBER_RESEND_GRADER_ENABLED', '(unset)'),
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
        # PERSISTED so next week's "vs last week" line can state them. Both are
        # read back as COLUMNS there, not out of detail_json, because a
        # precision figure that renders without its ceiling caveat is the exact
        # failure requirement 3 exists to prevent, and detail_json is a 400KB
        # blob nobody parses to render one line.
        'basis': ', '.join(_bases_used(report)) or None,
        'extra_items_downgraded': p.get('extra_items_downgraded', 0),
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


# THE PRECISION CEILING CAVEAT. Mandatory wherever a resend-graded precision
# figure is rendered, and there is no code path that shows one without it.
#
# WHY IT IS NOT OPTIONAL. resend_grader's precision pass resolves an item it
# cannot support to UNVERIFIABLE_PRE_WINDOW rather than EXTRA_ITEM whenever OUR
# OWN evidence was incomplete, because in that state "no source email supports
# this" is a claim about our missing evidence rather than about the product.
# That is correct, and it is also systematically optimistic: on a real account
# the screen always drops something, so the precision this basis reports is a
# CEILING on correctness, never a hallucination rate. A bare "precision 94%"
# from this basis, forwarded without the caveat, is the number being quoted as
# something it is not.
#
# WHAT THE TRIGGER USED TO BE, AND WHY THAT WAS BACKWARDS. It fired only on
# extra_items_downgraded > 0 — the count of findings the CODE-LEVEL rewrite
# (_downgrade_unsupportable_extras) caught. But _RESEND_PRECISION_SYSTEM
# already instructs the grader to "resolve every genuine doubt toward
# UNVERIFIABLE_PRE_WINDOW, never toward EXTRA_ITEM", so the grader does most of
# that work itself and the code-level mechanism only ever catches the residual.
# Zero downgrades is therefore the COMMON case on a run where the screen
# dropped plenty of source mail and the corpus was truncated — and in that case
# nothing rendered at all and precision printed bare. Precision is a ceiling in
# that run for exactly the same underlying reason. So the trigger is evidence
# incompleteness itself, and the stated magnitude is the size of the evidence
# gap, not the residual the downgrade mechanism happened to catch.
_GAP_KEYS = ('unverifiable', 'screened_out', 'corpus_omitted', 'downgraded')


def _ceiling_caveat(gap):
    """The caveat text for one evidence gap, or '' when there is no gap.

    Every component is named in its own units. They are NOT summed into one
    scalar: shown items and source emails are different objects, and this
    instrument does not get to add them together in the one sentence whose job
    is to say what it could not see."""
    parts = []
    if int(gap.get('unverifiable') or 0):
        parts.append(f"{int(gap['unverifiable'])} shown item(s) could not be "
                     f"confirmed either way")
    if int(gap.get('screened_out') or 0):
        parts.append(f"{int(gap['screened_out'])} source email(s) were "
                     f"withheld by our own screen")
    if int(gap.get('corpus_omitted') or 0):
        parts.append(f"{int(gap['corpus_omitted'])} source email(s) did not "
                     f"fit the grading corpus")
    if gap.get('truncated'):
        parts.append('the source fetch hit its cap')
    if int(gap.get('downgraded') or 0):
        parts.append(f"{int(gap['downgraded'])} EXTRA_ITEM finding(s) were "
                     f"downgraded to unverifiable")
    if not parts:
        return ''
    return (' (precision is a CEILING, not an error rate: '
            + '; '.join(parts) + ')')


def _resend_rows(report):
    """Account rows that actually RAN on the resend basis. A row with no basis
    key never got as far as choosing one."""
    return [r for r in (report.get('accounts') or [])
            if r.get('basis') == 'resend']


def _row_evidence_gap(row):
    """One account's evidence gap. Reads the resend sub-dict, falling back to
    the row's own downgrade count so a row assembled without that sub-dict
    still renders its ceiling rather than a bare percentage."""
    d = row.get('resend') or {}
    screen = d.get('screen') or {}
    return {
        'unverifiable': int(d.get('unverifiable_pre_window') or 0),
        'screened_out': int(screen.get('screened_out') or 0),
        'corpus_omitted': int(d.get('corpus_omitted') or 0),
        'downgraded': int(row.get('extra_items_downgraded') or 0),
        'truncated': bool(d.get('window_truncated')
                          or row.get('window_truncated')),
    }


def _evidence_gap(report):
    """The pooled evidence gap across every resend-graded row. All zeros and
    truncated=False on a pure sim run, so no sim renderer ever grows a
    ceiling."""
    gap = {k: 0 for k in _GAP_KEYS}
    gap['truncated'] = False
    for r in _resend_rows(report):
        g = _row_evidence_gap(r)
        for k in _GAP_KEYS:
            gap[k] += g[k]
        gap['truncated'] = gap['truncated'] or g['truncated']
    return gap


def _evidence_incomplete(gap):
    return bool(any(int(gap.get(k) or 0) for k in _GAP_KEYS)
                or gap.get('truncated'))


def _downgrades_of(report):
    """Pooled EXTRA_ITEM downgrades, resend rows only. 0 on any sim run."""
    return int((report.get('pooled') or {}).get('extra_items_downgraded') or 0)


def _bases_used(report):
    """Which bases actually RAN this week, sorted, from the account rows.

    Not read off pooled['bases']: an account can run, fail, and be excluded
    from the pool, and the footer still has to state what it ran on. A row with
    no basis key never got as far as choosing one (skipped, no user row), so it
    contributes nothing rather than a default.
    """
    return sorted({r.get('basis') for r in (report.get('accounts') or [])
                   if r.get('basis')})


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
    txt += _ceiling_caveat(_evidence_gap(report))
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
    # The subject carries a precision figure too, and the subject is the part
    # that gets forwarded without anyone opening the email — the same reason
    # NOT QUOTABLE had to be moved up here. Short form only; the full sentence
    # is one line down in the headline.
    ceiling = (' (precision = ceiling)'
               if _evidence_incomplete(_evidence_gap(report)) else '')
    core = (f"Weekly number: recall {_pct(p.get('recall'))} "
            f"({hits:g}/{n} items), precision {_pct(p.get('precision'))}"
            f"{ceiling}")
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
                f"precision {_pct(p.get('precision'))}{ceiling}")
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
    WRONG_DATE banner, class table, tray line, capture audit, instrument holes
    (resend-graded runs only), per-account table, vs last week, footer."""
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
        all_named = list(p.get('wrong_date_emails') or [])
        named = all_named[:10]
        subs = [f'<li>{_esc(e.get("subject"))}</li>' for e in named]
        capped = len(all_named) - len(named)
        # wrong_date_emails is a RECALL-pass artefact: it names the SOURCE
        # EMAIL an owed item came from. A wrong date the PRECISION pass caught
        # is a finding against a delivered digest block, which has no source
        # subject to name, so the count can legitimately exceed this LIST
        # (not the display cap). Computing this against the CAPPED list would
        # misreport ordinary 10+ overflow as a precision-side finding. Say so,
        # or the gap reads as a missing-data bug in the banner.
        precision_only = max(0, wd - len(all_named))
        tail_parts = []
        if precision_only > 0:
            tail_parts.append(
                f'{precision_only} of these were found on the precision pass, '
                f'which reads delivered digests rather than source emails, '
                f'so they have no source subject to name here. Their detail '
                f'is in the A1 blind sub-sample in the footer.')
        if capped > 0:
            tail_parts.append(
                f'{capped} more are named in wrong_date_emails but cut from '
                f'this list at 10 for length.')
        tail = ' '.join(tail_parts)
        add(f'<div style="background:{CORAL};color:#fff;padding:14px 16px;'
            f'border-radius:8px;margin:0 0 18px;">'
            f'<div style="font-weight:800;font-size:16px;">WRONG_DATE {wd} — '
            f'same-day incident per the convergence plan.</div>'
            f'<ul style="margin:8px 0 0;padding-left:20px;font-size:14px;">'
            f'{"".join(subs)}</ul>'
            + (f'<div style="margin:8px 0 0;font-size:13px;">{_esc(tail)}</div>'
               if tail else '')
            + '</div>',
            f'\n!! WRONG_DATE {wd} — same-day incident per the convergence '
            f'plan.\n'
            + '\n'.join(f'   - {e.get("subject")}' for e in named)
            + (f'\n   {tail}' if tail else '') + '\n')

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

    # (5) capture audit — the size of the hole the headline cannot see.
    # A basis with NO drop sampling renders its REASON, never four zeros: "0
    # sampled, 0 with real items, ESTIMATE 0" reads as an audit that ran and
    # found nothing, which is the opposite of what it means.
    if ca.get('reason') and not ca.get('ran'):
        cap_html = (f'{counts.get("captured", 0)} captured of '
                    f'{counts.get("considered", 0)} examined. NOT SAMPLED on '
                    f'this basis: {ca.get("reason")}. There is no estimate of '
                    f'a drop pile here, and the absence of one is not a clean '
                    f'result.')
        cap_text = cap_html
    else:
        cap_html = (
            f'{counts.get("captured", 0)} captured of '
            f'{counts.get("considered", 0)} examined; '
            f'{ca.get("dropped_total", 0)} dropped. Of '
            f'{ca.get("sampled", 0)} dropped emails sampled and graded, '
            f'{ca.get("sampled_with_real_items", 0)} contained a real item. '
            f'ESTIMATE: {ca.get("estimated_dropped_emails_with_items", 0)} '
            f'dropped emails with real items across the whole dropped pile. '
            f'The headline number cannot see any of these.')
        cap_text = (
            f'{counts.get("captured", 0)} captured of '
            f'{counts.get("considered", 0)} examined; '
            f'{ca.get("dropped_total", 0)} dropped. '
            f'{ca.get("sampled_with_real_items", 0)}/{ca.get("sampled", 0)} '
            f'sampled dropped emails had real items. ESTIMATE '
            f'{ca.get("estimated_dropped_emails_with_items", 0)} dropped '
            f'emails with items.')
        if ca.get('reason'):
            extra = (f' Some account(s) contributed no sampling: '
                     f'{ca.get("reason")}.')
            cap_html += extra
            cap_text += extra
    add(f'<h2 style="font-size:15px;margin:0 0 4px;color:{INK};">'
        f'Capture audit</h2>'
        f'<p style="font-size:14px;margin:0 0 18px;color:{INK};">'
        f'{cap_html}</p>',
        f'\nCAPTURE AUDIT: {cap_text}\n')

    # (5b) instrument holes — everything the resend basis PAID FOR and could
    # not previously say out loud. The screen-leakage audit runs on the real
    # grader model at real cost, roughly 40 full-body grades per account per
    # week, and its finding never reached a human; nor did grade_resend_window's
    # caveat list, nor the unverifiable count, nor the screened-out count.
    #
    # ITS OWN SECTION, BELOW THE CAPTURE AUDIT AND NEVER INSIDE IT. The capture
    # audit sizes what the PRODUCT dropped; every number here sizes what THIS
    # MEASUREMENT could not see. They are not the same quantity and must never
    # be summed or compared, which is why the section says so in its first line
    # rather than trusting the reader to know.
    #
    # Rendered ONLY when a row actually ran on the resend basis. A sim run has
    # none of this data, and an empty section printing zeros would read as an
    # instrument with no holes in it.
    r_rows = _resend_rows(report)
    if r_rows:
        leak = {'ran': False, 'dropped_total': 0, 'sampled': 0,
                'sampled_with_real_items': 0,
                'estimated_dropped_emails_with_items': 0}
        leak_reasons = []
        screened_out = screen_failures = unverif = missing_rows = 0
        missing_blocks = unjudged_items = 0
        for r in r_rows:
            d = r.get('resend') or {}
            sc = d.get('screen') or {}
            screened_out += int(sc.get('screened_out') or 0)
            screen_failures += len(sc.get('screen_failures') or [])
            unverif += int(d.get('unverifiable_pre_window') or 0)
            missing_rows += int(d.get('emails_missing_grader_row') or 0)
            missing_blocks += int(d.get('blocks_missing_grader_row') or 0)
            unjudged_items += int(d.get('shown_items_missing_findings') or 0)
            audit = d.get('screen_leakage_audit') or {}
            if audit.get('ran'):
                leak['ran'] = True
                for k in ('dropped_total', 'sampled', 'sampled_with_real_items',
                          'estimated_dropped_emails_with_items'):
                    leak[k] += int(audit.get(k) or 0)
            elif audit.get('reason'):
                leak_reasons.append(f'{r.get("email")}: {audit["reason"]}')

        holes = ['These size the holes in THIS INSTRUMENT, not in the product. '
                 'They are never summed into, and never compared against, the '
                 'MISSED_EVENT / MISSED_TASK counts above: those count what the '
                 'PRODUCT failed to deliver to a parent, these count what the '
                 'measurement itself could not see.']
        if leak['ran']:
            holes.append(
                f'Screen leakage audit: of {leak["sampled"]} screened-out '
                f'email(s) sampled and fully graded, '
                f'{leak["sampled_with_real_items"]} carried a real item. '
                f'ESTIMATE {leak["estimated_dropped_emails_with_items"]} '
                f'screened-out email(s) with real items across the '
                f'{leak["dropped_total"]} the screen dropped. That is mail OUR '
                f'OWN screen refused to read, so recall above is over-stated '
                f'by an unknown amount.')
        else:
            holes.append(
                'Screen leakage audit: DID NOT RUN'
                + (f' ({"; ".join(leak_reasons)})' if leak_reasons else '')
                + '. The screen therefore sat in front of the grade unmeasured, '
                  'and the absence of an estimate is not a clean result.')
        holes.append(
            f'Screened out before grading: {screened_out} email(s). Screen '
            f'batches that failed and whose emails were kept and graded '
            f'anyway: {screen_failures}.')
        holes.append(
            f'Unverifiable: {unverif} shown item(s) the precision pass could '
            f'neither confirm nor condemn. Counted as neither a pass nor a '
            f'failure, and they are the main reason precision here is a '
            f'ceiling.')
        holes.append(
            f'Source emails a SUCCESSFUL grade batch returned no row for: '
            f'{missing_rows}. Non-zero means the recall failure classes above '
            f'may be incomplete for a reason other than a grading failure.')
        holes.append(
            f'Delivered digests a SUCCESSFUL precision batch returned no row '
            f'for: {missing_blocks}. Non-zero means whatever those digests '
            f'showed her never entered the precision denominator at all.')
        holes.append(
            f'Shown items the precision pass listed but never judged (row '
            f'present, findings short): {unjudged_items}. These leave the '
            f'precision denominator while the hits stay, so precision above is '
            f'over-stated. The grader answering LESS reads as the product '
            f'doing BETTER.')
        for r in r_rows:
            for c in ((r.get('resend') or {}).get('caveats') or []):
                holes.append(f'CAVEAT {r.get("email")}: {c}')
        add(f'<h2 style="font-size:15px;margin:0 0 4px;color:{INK};">'
            f'Instrument holes</h2>'
            f'<div style="font-size:13px;color:{INK};line-height:1.7;'
            f'margin:0 0 18px;">{"<br>".join(_esc(h) for h in holes)}</div>',
            '\nINSTRUMENT HOLES\n' + '\n'.join(f'  {h}' for h in holes) + '\n')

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
        # A resend-graded row's precision NEVER renders bare. See
        # _ceiling_caveat: incomplete evidence is what makes this figure a
        # ceiling, and a per-account row is exactly where someone reads one
        # account's precision without the pooled headline next to it.
        if r.get('basis') == 'resend':
            pre += _ceiling_caveat(_row_evidence_gap(r))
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
        # Last week's precision is a figure too, and it is read here off the
        # snapshot COLUMNS, not off this run's rows — so the ceiling caveat has
        # to be persisted to be sayable. It is (basis + extra_items_downgraded
        # columns). Without this, a resend-graded week would render bare in
        # every subsequent week's report.
        # NULL basis means 'sim'. That is what the schema migration comment
        # says, and it is what every snapshot written before the resend basis
        # existed actually is. Defaulting to '' instead made the BASIS CHANGED
        # warning below structurally silent on the ONE week it matters most:
        # the first resend week, whose entire history is NULL-basis sim rows.
        prev_basis = (prev_snapshot.get('basis') or 'sim').strip()
        # Membership, not startswith: the persisted value is a comma-joined
        # sorted list, so a mixed week reads 'resend, sim' and a future basis
        # sorting before 'resend' would silently drop the caveat.
        prev_ceiling = ''
        if 'resend' in prev_basis:
            prev_dg = int(prev_snapshot.get('extra_items_downgraded') or 0)
            # Only the downgrade count is persisted (no schema change here), so
            # last week's full evidence gap is not recoverable. A resend week
            # is a ceiling either way, so the caveat still renders and says
            # plainly that its size is unknown rather than printing bare.
            prev_ceiling = _ceiling_caveat({'downgraded': prev_dg}) or (
                ' (precision is a CEILING, not an error rate: graded on the '
                'resend basis, where our own evidence is incomplete by '
                'construction; the size of that week\'s gap is not persisted)')
        prev_txt = (
            f'Last week ({prev_snapshot.get("week_of")}): recall '
            f'{_pct(prev_snapshot.get("recall"))} '
            f'({prev_snapshot.get("recall_numerator") or 0:g}/{pn} items), '
            f'precision {_pct(prev_snapshot.get("precision_"))} '
            f'({prev_snapshot.get("item_hits") or 0}/'
            f'{prev_snapshot.get("surfaced_items") or 0} surfaced)'
            f'{prev_ceiling}. '
            f'This week: {head_txt}. No trend arrow: the no-change '
            f'week-to-week spread has not been measured yet, and the two '
            f'weeks’ denominators differ.')
        this_basis = ', '.join(_bases_used(report)) or 'sim'
        if prev_basis and prev_basis != this_basis:
            prev_txt += (f' AND THE BASIS CHANGED: last week was graded on '
                         f'{prev_basis}, this week on {this_basis}. The two '
                         f'numbers measure different things and must not be '
                         f'read as a trend at all.')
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
    # THE BASIS LINE. What this number was measured AGAINST is the single most
    # load-bearing fact in the footer, so it is stated per basis rather than
    # left as one sentence that is true for only one of them.
    bases_used = _bases_used(report)
    if bases_used == ['resend']:
        foot.append('This number is graded against the digest the family '
                    'actually received (fetched back from Resend), not a '
                    're-simulated parse. B1 does not apply to it: it is not a '
                    'parse-stage number.')
    elif 'resend' in bases_used:
        per_basis = ', '.join(
            f'{r.get("email")}: {r.get("basis")}'
            for r in (report.get('accounts') or []) if r.get('basis'))
        foot.append(
            f'MIXED BASIS this week, so the pooled figure sums two different '
            f'measurements: {per_basis}. Resend-graded accounts are graded '
            f'against the digest actually received; sim-graded accounts are a '
            f'parse-stage re-simulation (B1), not the rendered-manifest '
            f'number.')
    else:
        foot.append('B1: this is a parse-stage number, not the '
                    'rendered-manifest number.')
    if 'resend' in bases_used:
        gap = _evidence_gap(report)
        foot.append(
            f'Precision on the resend basis is a CEILING, not a hallucination '
            f'rate. This week our own evidence was incomplete by: '
            f'{gap["unverifiable"]} shown item(s) the grader could not confirm '
            f'either way, {gap["screened_out"]} source email(s) removed by our '
            f'screen before grading, {gap["corpus_omitted"]} source email(s) '
            f'that did not fit the grading corpus, source fetch truncated: '
            f'{bool(gap["truncated"])}, and {_downgrades_of(report)} '
            f'EXTRA_ITEM finding(s) mechanically downgraded to unverifiable. '
            f'The true error count is higher than the figure above by an '
            f'unknown amount.')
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
    # TWO SEVERITIES, DELIBERATELY NOT ONE LINE. state_untouched=False means a
    # write WAS detected. None means the check could not be run at all, so the
    # read-only guarantee is UNVERIFIED. Warning on `is False` alone left the
    # second one rendering nothing, which is the silent pass the check exists
    # to prevent; collapsing them into one message would be the opposite
    # mistake, since only the first is evidence of anything.
    graded_rows = [r for r in (report.get('accounts') or []) if 'safety' in r]
    warn_rows = [r for r in graded_rows
                 if (r.get('safety') or {}).get('state_untouched') is False]
    unverified_rows = [r for r in graded_rows
                       if (r.get('safety') or {}).get(
                           'state_untouched') is None]
    if warn_rows:
        tables = sorted({t for r in warn_rows
                         for t in ((r.get('safety') or {}).get('state_diff')
                                   or {})})
        foot.append(
            f'WARN (not an incident), WRITE DETECTED: state_untouched=False '
            f'for {", ".join(r.get("email") for r in warn_rows)}; diffing '
            f'tables: {", ".join(tables) or "unknown"}. Shadow-DB isolation is '
            f'structural (sim_september.py:208-275), and _STATE_TABLES is also '
            f'written by the sender-bindings cron (04:00 UTC), the watchdog '
            f'(every 10 min) and inbound SMS, so a diff is not proof of a sim '
            f'write.')
    if unverified_rows:
        reasons = sorted({(r.get('safety') or {}).get('reason')
                          for r in unverified_rows
                          if (r.get('safety') or {}).get('reason')})
        foot.append(
            f'WARN, UNVERIFIED (no write was detected, and none was ruled '
            f'out either): state_untouched could not be computed for '
            f'{", ".join(r.get("email") for r in unverified_rows)}. This is '
            f'NOT a clean read-only result; the check itself did not run. '
            f'Reason(s): {"; ".join(reasons) or "not stated"}.')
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
