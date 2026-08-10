"""FIRST_SEND_BUTTON_AWAITS_BACKFILL — "Send Digest Now" must not build a
customer's first-ever digest before her inbox has been read (2026-08-09).

THE HOLE. `/trigger-digest` calls `run_digest_for_user` DIRECTLY, so it never
passes the first-send readiness gate that lives in `run_digest_for_household`.
It is the only first-send path with no backfill check on it at all. Both halves
of that showed up in one week of real signups:

  - one customer tapped the button 60 seconds before her scheduled send while
    her 30-day backfill still had 75 minutes to run: a thin first digest;
  - one customer had no backfill at ALL (the adopted-account hole, Item 1) and
    got "Quiet so far" over an inbox holding 150 kid-related emails.

The requirement this serves is the founder's: a first send must always be a
send the AI quality review actually evaluated. A digest built over an unscanned
inbox renders zero rows, and zero rows is the one shape that skips the review
entirely (the quiet-start branch returns above the gate).

What is pinned:
  1. Scope. Anyone with a digest_history row — every existing customer — is
     untouched on every path, flag on or off.
  2. Backfill running -> no job, no thread, she is told it is coming.
  3. No backfill ever + a mailbox -> the backfill is STARTED, still no digest.
  4. Backfill finished (or failed) -> sends exactly as today, and that send
     carries the first-digest sentinel, so the AI review is in scope.
  5. No mailbox -> not our case; send as today.
  6. Flag OFF -> byte-identical on all of the above.
  7. Any error in the check sends.
"""

import pytest

FLAG = 'FIRST_SEND_BUTTON_AWAITS_BACKFILL'


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


@pytest.fixture(autouse=True)
def _utc_clock():
    """Render runs UTC, and every timestamp in digest_jobs / digest_history is
    written by SQLite's CURRENT_TIMESTAMP (UTC) while the route ages them
    against datetime.now() (local). Those agree in production and disagree by
    the tz offset on a developer's machine, which silently inverts both the
    3-minute already-running guard and the stale-job sweep. Pin the test
    process to UTC so the clocks under test are production's."""
    import os
    import time
    prior = os.environ.get('TZ')
    os.environ['TZ'] = 'UTC'
    time.tzset()
    yield
    if prior is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = prior
    time.tzset()


@pytest.fixture
def sends(monkeypatch):
    """Capture the digest runs the route launches, without running the
    pipeline.

    Filtered to the route's own worker by name: web_server starts threads for
    several unrelated background lanes, and a blanket counter reads those as
    a send that never happened.
    """
    import web_server
    started = []

    class _Captured:
        def __init__(self, target=None, args=(), daemon=None, **kw):
            self._target, self._args = target, args

        def start(self):
            if getattr(self._target, '__name__', '') == 'run_in_background':
                started.append(self._args)

    monkeypatch.setattr(web_server.threading, 'Thread', _Captured)
    return started


@pytest.fixture
def fires(monkeypatch):
    import web_server
    calls = []
    monkeypatch.setattr(
        web_server, '_fire_first_digest_async',
        lambda uid, source='onboarding': calls.append((uid, source)))
    return calls


def _customer(db, email='parent@example.com'):
    """A paid, onboarded account — the state the dashboard button lives in."""
    uid = db.create_user(email, f'g-{email}', 'Parent')
    db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


def _login(client, uid):
    with client.session_transaction() as s:
        s['user_id'] = uid


def _tokens(db, uid):
    db.upsert_user_tokens(uid, 'access', 'refresh')


def _backfill_job(db, uid, status, age_seconds=300):
    """A backfill job, aged past the route's pre-existing 3-minute
    already-running guard and short of the 30-minute stale-job sweep.

    That guard is why this hole survived: it blocks the button for the first
    180 seconds of ANY running job, so a quick tap looks handled. A 30-day
    backfill runs for tens of minutes (75, for the customer this was found
    on), and every press after minute three sailed straight through.
    """
    from datetime import datetime, timedelta
    job_id = db.create_digest_job(uid, trigger_source='initial_scan')
    if status != 'running':
        db.complete_digest_job(job_id, status=status)
    stamp = (datetime.now()
             - timedelta(seconds=age_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as c:
        c.execute("UPDATE digest_jobs SET created_at = ? WHERE id = ?",
                  (stamp, job_id))
    return job_id


def _past_digest(db, uid, age_seconds=3600):
    """A digest she has already received — the thing that puts her out of
    scope. Aged past the route's own 5-minute resend rate limit."""
    from datetime import datetime, timedelta
    db.log_digest(email_count=3, items_extracted=1, content='{}', user_id=uid)
    stamp = (datetime.now()
             - timedelta(seconds=age_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as c:
        c.execute("UPDATE digest_history SET sent_at = ? WHERE user_id = ?",
                  (stamp, uid))


def _jobs(db, uid):
    with db._connection() as c:
        return c.execute(
            "SELECT trigger_source, status FROM digest_jobs "
            "WHERE user_id = ? ORDER BY created_at", (uid,)).fetchall()


def _manual_jobs(db, uid):
    return [r for r in _jobs(db, uid) if r[0] == 'manual']


def _post(client):
    return client.post('/trigger-digest')


# ---------------------------------------------------- 2. backfill running


class TestBackfillStillRunning:
    def test_no_digest_is_built(self, client, sends, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'running')
        _login(client, uid)

        resp = _post(client)

        assert resp.status_code in (301, 302)
        assert sends == [], 'no pipeline run may start over a half-read inbox'
        assert _manual_jobs(d, uid) == [], (
            'and no manual job row either — the check runs BEFORE the job is '
            'created, so a held press leaves no orphan')

    def test_she_is_told_it_is_coming(self, client, sends, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'running')
        _login(client, uid)

        _post(client)
        with client.session_transaction() as s:
            flashes = [m for _cat, m in s.get('_flashes', [])]

        assert any('last 30 days' in m for m in flashes), flashes

    def test_no_second_queue_is_built(self, client, sends, fires,
                                      monkeypatch):
        """The catch-up loop already delivers after the backfill lands.
        Kicking another backfill here would burn nothing and confuse the
        job ledger."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'running')
        _login(client, uid)

        _post(client)

        assert fires == []


# ------------------------------------------------- 3. no backfill has run


class TestNoBackfillEverRan:
    def test_the_backfill_is_started_instead(self, client, sends, fires,
                                             monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _login(client, uid)

        _post(client)

        assert fires == [(uid, 'connect_attach')], (
            'the account has a mailbox nobody has ever scanned; start the '
            'backfill she should already have had')
        assert sends == [], 'and do not send a digest over the unscanned inbox'
        assert _manual_jobs(d, uid) == []

    def test_no_mailbox_is_not_our_case(self, client, sends, fires,
                                        monkeypatch):
        """An account with no tokens has nothing to back-fill. Leave it to
        the ordinary pipeline, which already handles a missing mailbox."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _login(client, uid)

        _post(client)

        assert fires == []
        assert len(sends) == 1


# ---------------------------------------------------- 4. backfill finished


class TestBackfillComplete:
    def test_it_sends(self, client, sends, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'success')
        _login(client, uid)

        _post(client)

        assert len(sends) == 1
        assert _manual_jobs(d, uid), 'the ordinary manual job row is created'

    def test_that_send_is_in_scope_for_the_first_digest_ai_review(
            self, client, sends, monkeypatch):
        """The whole point of holding the other two cases. Once the inbox HAS
        been read, the button's send is a first send like any other and
        main.run_digest_for_user arms the sentinel that puts the AI review
        (and the coverage gate) in scope for it."""
        from database import Database
        from main import _first_send_gate_sentinel
        import digest_safety_gate as dsg
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'success')
        _login(client, uid)

        _post(client)

        assert len(sends) == 1
        assert _first_send_gate_sentinel(d, uid) == dsg.FIRST_DIGEST_SENTINEL

    def test_a_failed_backfill_never_holds_the_button(self, client, sends,
                                                      monkeypatch):
        """Same rule the household readiness gate follows: a FAILED backfill
        must never be the reason a customer gets no digest."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _backfill_job(d, uid, 'failed')
        _login(client, uid)

        _post(client)

        assert len(sends) == 1


# --------------------------------- 2b. the failed-retry churn window


def _claim(db, uid, age_seconds=0):
    """Burn the first-digest claim through the real writer, optionally aged.

    `first_digest_started_at` is written by claim_first_digest and by nothing
    else (it is deliberately absent from update_user's allowed_fields), so
    the fixture goes through it and then ages the column directly.
    """
    from datetime import datetime, timedelta
    assert db.claim_first_digest(uid) is True
    if age_seconds:
        stamp = (datetime.utcnow()
                 - timedelta(seconds=age_seconds)).strftime(
                     '%Y-%m-%d %H:%M:%S')
        with db._connection() as c:
            c.execute("UPDATE users SET first_digest_started_at = ? "
                      "WHERE id = ?", (stamp, uid))


class TestFailedRetryChurnWindow:
    """The gate must survive the sweep rewriting the rows underneath it.

    `expire_stale_digest_jobs` flips a still-running initial_scan to 'failed'
    at 30 minutes and spawns ONE retry carrying the same trigger_source; that
    retry is itself flipped around minute 60, while the original scan thread
    may still be working. Reading only the NEWEST row's status meant that
    past the first hour the gate saw 'failed' and sent the partial data it
    exists to withhold. The 75-minute backfill that prompted this branch sat
    squarely in that window.
    """

    def _churned(self, db, uid, claim_age):
        """Both the original and its one retry marked failed, as the sweep
        leaves them, with the claim still active."""
        _claim(db, uid, age_seconds=claim_age)
        _backfill_job(db, uid, 'failed', age_seconds=claim_age)
        _backfill_job(db, uid, 'failed', age_seconds=claim_age - 1800)

    def test_it_holds_at_seventy_five_minutes(self, client, sends, fires,
                                              monkeypatch):
        """Meg's actual timing, in the window where every job row says
        'failed' and the scan is still going."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        self._churned(d, uid, claim_age=75 * 60)
        _login(client, uid)

        _post(client)

        assert sends == [], (
            'the newest row says failed, but no backfill has SUCCEEDED and '
            'the claim is still recent — this is the partial-data send the '
            'gate was built for')
        assert fires == [], 'the claim is burned; firing would be a no-op'
        assert _manual_jobs(d, uid) == []

    @pytest.mark.parametrize('minutes', [31, 61, 90, 119])
    def test_it_holds_across_the_whole_churn_window(self, client, sends,
                                                    monkeypatch, minutes):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        self._churned(d, uid, claim_age=minutes * 60)
        _login(client, uid)

        _post(client)

        assert sends == [], f'must still hold at {minutes} minutes'

    def test_a_succeeded_backfill_beats_a_newer_failed_row(self, client,
                                                           sends,
                                                           monkeypatch):
        """The predicate is 'did any run succeed', not 'what is newest'. A
        later failed retry must not re-hold a customer whose backfill
        already landed."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _claim(d, uid, age_seconds=40 * 60)
        _backfill_job(d, uid, 'success', age_seconds=2400)
        _backfill_job(d, uid, 'failed', age_seconds=600)
        _login(client, uid)

        _post(client)

        assert len(sends) == 1

    def test_the_hold_is_bounded(self, client, sends, monkeypatch):
        """Past the window, "we're still reading your email" stops being
        true. A permanently dead backfill must not withhold her manual send
        forever — the same rule the household readiness gate follows."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        self._churned(d, uid, claim_age=5 * 60 * 60)
        _login(client, uid)

        _post(client)

        assert len(sends) == 1

    def test_the_window_matches_the_documented_timings(self):
        """Sized from the sweep's own numbers (30 min + one retry) plus the
        75-minute real case, not picked round."""
        from web_server import FIRST_SEND_HOLD_WINDOW_SECONDS as w
        assert w >= 90 * 60, 'must outlast the failed-retry churn'
        assert w <= 6 * 60 * 60, 'must not become an unbounded hold'


class TestTheFreshClaimRace:
    """F4. The claim is burned synchronously inside the button's own fire,
    but the initial_scan row is not created until the backfill thread gets
    going a second or two later. In that gap there is a claim and no job
    row at all — which is the dormant customer's exact signature.

    The claim-age window closes it for free: a claim seconds old is inside
    the hold window, so a genuinely new account holds rather than sending
    over an inbox whose scan has not started."""

    def test_a_seconds_old_claim_holds(self, client, sends, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _claim(d, uid)          # just now, no job row yet
        _login(client, uid)

        _post(client)

        assert sends == [], (
            'the backfill thread has not written its job row yet; this is a '
            'brand-new account mid-fire, not a dormant one')


# ------------------------------------------- 1b. the dormant customer


class TestDormantReturningCustomer:
    """THE BLOCKER principal caught, and the reason this branch checks the
    claim as well as the job rows.

    `cleanup_old_records(days=30)` runs FLEET-WIDE after every delivery
    (main.py) and hard-deletes digest_history AND digest_jobs past 30 days.
    So a customer back from a summer pause has no history row, no
    initial_scan row, and a mailbox — byte-for-byte a brand-new account by
    every signal this route can see.

    Without the claim check she would hit the never-ran branch on every
    press, forever: firing is a no-op on a burned claim, so the initial_scan
    row that would release her never appears. Her SCHEDULED digest keeps
    working (the household gate only holds on status='running'), which is
    exactly what would have made this silent.
    """

    def _dormant(self, db):
        """No history, no jobs, tokens, and a first digest claimed long ago.

        The claim is burned through the real `claim_first_digest`, the only
        writer of that column, then aged: a returning customer's claim is
        months old, and that age is what separates her from a brand-new
        account whose backfill is mid-flight right now.
        """
        uid = _customer(db)
        _tokens(db, uid)
        _claim(db, uid, age_seconds=120 * 24 * 60 * 60)
        return uid

    def test_she_sends_instead_of_holding_forever(self, client, sends, fires,
                                                  monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = self._dormant(d)
        _login(client, uid)

        _post(client)

        assert len(sends) == 1, (
            'a returning customer whose rows aged out must not be mistaken '
            'for a new account and held')
        assert fires == [], (
            'and firing would be a no-op on her burned claim, so it must not '
            'be attempted')
        assert _manual_jobs(d, uid), 'the ordinary manual job row is created'

    def test_the_button_does_not_wedge_across_repeated_presses(self, client,
                                                              sends,
                                                              monkeypatch):
        """The failure mode was permanent, not transient. Press it three
        times over separate requests and every one must send."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = self._dormant(d)
        _login(client, uid)

        for _ in range(3):
            _post(client)
            # Between presses, land the send the captured thread never ran:
            # mark the manual job finished and drop the history row. Both are
            # pre-existing rate limiters (3-minute already-running, 5-minute
            # resend), not what is under test.
            with d._connection() as c:
                c.execute("UPDATE digest_jobs SET status = 'success' "
                          "WHERE user_id = ? AND trigger_source = 'manual'",
                          (uid,))
                c.execute("DELETE FROM digest_history WHERE user_id = ?",
                          (uid,))

        assert len(sends) == 3

    def test_a_genuinely_new_account_is_still_held(self, client, sends, fires,
                                                   monkeypatch):
        """The claim check must not swallow the case the gate exists for.
        Same shape as the dormant customer minus the claim."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        _login(client, uid)

        _post(client)

        assert sends == []
        assert fires == [(uid, 'connect_attach')]


# --------------------------------------------------------- 1. the scope


class TestExistingCustomersAreUntouched:
    @pytest.mark.parametrize('backfill', [None, 'running'])
    def test_a_customer_with_history_always_sends(self, client, sends, fires,
                                                  monkeypatch, backfill):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        if backfill:
            _backfill_job(d, uid, backfill)
        _past_digest(d, uid)
        _login(client, uid)

        _post(client)

        assert len(sends) == 1, (
            'a customer who has ever received a digest is out of scope, even '
            'mid-backfill'
        )
        assert fires == []


# ------------------------------------------------------------- 6. flag off


class TestFlagOff:
    @pytest.mark.parametrize('backfill', [None, 'running'])
    def test_off_sends_on_every_path(self, client, sends, fires, monkeypatch,
                                     backfill):
        from database import Database
        monkeypatch.delenv(FLAG, raising=False)
        d = Database()
        uid = _customer(d)
        _tokens(d, uid)
        if backfill:
            _backfill_job(d, uid, backfill)
        _login(client, uid)

        _post(client)

        assert len(sends) == 1
        assert fires == []
        assert _manual_jobs(d, uid)


# ------------------------------------------------------------ 7. fail-open


def test_a_broken_readiness_check_still_sends(client, sends, fires,
                                              monkeypatch):
    """Fail-open is the rule: a defensive check must never itself be the
    thing that costs a customer her digest. The flag read is inside the try
    for exactly this reason, so raising there stands in for any failure in
    the block."""
    from database import Database
    import web_server
    d = Database()
    uid = _customer(d)
    _tokens(d, uid)
    _login(client, uid)

    def _boom():
        raise RuntimeError('env read blew up')

    monkeypatch.setattr(web_server,
                        '_first_send_button_awaits_backfill_enabled', _boom)

    _post(client)

    assert len(sends) == 1
    assert fires == []


# -------------------------------------------------------------- the flag


def test_flag_helper_is_read_at_call_time(monkeypatch):
    from web_server import _first_send_button_awaits_backfill_enabled as f
    monkeypatch.delenv(FLAG, raising=False)
    assert f() is False
    monkeypatch.setenv(FLAG, 'yes')
    assert f() is True
    monkeypatch.setenv(FLAG, 'off')
    assert f() is False


def test_flag_is_registered_for_admin_flags():
    from web_server import _KNOWN_FLAGS
    assert any(name == FLAG for name, _k, _c in _KNOWN_FLAGS)
