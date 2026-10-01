"""NO KIDS, NO BACKFILL — the first-digest fire requires onboarding to be
complete (2026-08-09, redteam R2-1).

THE FAILURE. `_fire_first_digest_async` guarded on a MAILBOX and nothing
else. But the scan matches against the parent's registered children, so an
account with no kids yet runs a 30-day scan with no names to match, finds
almost nothing, and STILL completes `status='success'`. That success row is
what later lifts the quiet-start guard — so the kid-less scan is not merely
wasted work, it is what hands her "Quiet so far" over a real unread inbox
once she finishes setting up. The same failure the whole first-send effort
exists to end, re-created through a different door.

TWO DOORS, ONE SEAM. An abandoned signup (typed her address, quit at the kids
screen) can reach the fire two ways:

  1. ADOPTION — she ignores the mailed link and comes back through Google.
  2. THE MAILED LINK ITSELF — /start re-sends it to ANY unclaimed row under
     reason='resume_unclaimed', including hers, and that lands on
     is_connect_attach.

Neither has an ordering guarantee. The first draft of this fix guarded only
door 1, which is why the guard now lives inside `_fire_first_digest_async`
next to the mailbox check instead of at any call site.

These tests let the REAL function run and assert on what it actually did —
the claim column and the work it started — rather than on whether a patched
call happened, because the wiring is no longer where the decision is made.
"""

import pytest

FLAG = 'ADOPTED_ACCOUNT_FIRST_DIGEST_FIRE'


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


@pytest.fixture
def work(monkeypatch):
    """Let the real `_fire_first_digest_async` run its guards and its claim
    (both synchronous) while capturing the daemon thread instead of running
    a 30-day Gmail + Claude scan."""
    import web_server
    started = []

    class _Captured:
        def __init__(self, target=None, args=(), daemon=None, **kw):
            self._target, self._args = target, args

        def start(self):
            started.append(getattr(self._target, '__name__', '?'))

    monkeypatch.setattr(web_server.threading, 'Thread', _Captured)
    return started


def _abandoned(db, email='parent@example.com'):
    """She typed her address at /start and quit at the kids screen: a real
    row, a placeholder Google id, no children, onboarding incomplete."""
    uid = db.create_user(email, f'pending:{email}', 'Parent')
    db.update_user(uid, onboarding_complete=0)
    return uid


def _finished(db, uid):
    db.update_user(uid, onboarding_complete=1)


def _claim_available(db, uid):
    """True when the one-time claim has NOT been burned. Consumes it, so
    call it last in a test."""
    return db.claim_first_digest(uid) is True


def _tokens(db, uid):
    db.upsert_user_tokens(uid, 'access', 'refresh')


# ------------------------------------------------------- the seam itself


class TestTheGuardAtTheSeam:
    def test_an_abandoned_signup_starts_no_backfill(self, app, work):
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')

        assert work == [], (
            'a scan with no kid names finds nothing and still writes the '
            'success row that suppresses the quiet-start guard')

    def test_it_does_not_burn_the_claim(self, app, work):
        """The claim must survive, or the /onboard/schedule fire that runs
        the moment her kids ARE on file would no-op and she would get no
        backfill at all. Same reasoning as the mailbox guard above it."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')

        assert _claim_available(d, uid)

    def test_it_fires_once_onboarding_is_complete(self, app, work):
        """Waiting costs her nothing."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')
            assert work == []
            _finished(d, uid)
            web_server._fire_first_digest_async(uid, source='connect_attach')

        assert len(work) == 1, 'now she has kids, so the backfill runs'
        assert not _claim_available(d, uid), 'and the claim is burned'

    def test_the_mailbox_guard_still_comes_first(self, app, work):
        """An onboarded account with no mailbox is still skipped, and still
        without burning the claim — the email-first path depends on it."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _finished(d, uid)          # onboarded, but never connected Gmail

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='onboarding')

        assert work == []
        assert _claim_available(d, uid)

    def test_an_unreadable_user_row_skips_rather_than_scans(self, app, work,
                                                            monkeypatch):
        """Fail CLOSED here, deliberately unlike the mailbox check above it.
        There a read error costs nothing; here it would run the kid-less scan
        whose success row is the whole defect. Closed is recoverable: the
        claim is untouched, so a later call site fires it properly."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _finished(d, uid)
        _tokens(d, uid)

        # type(d), not Database: on Postgres `Database()` is a PostgresDatabase.
        real_get_user = type(d).get_user

        def _boom(self, _uid):
            raise RuntimeError('users read blew up')

        monkeypatch.setattr(type(d), 'get_user', _boom)
        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')
        monkeypatch.setattr(type(d), 'get_user', real_get_user)

        assert work == []
        assert _claim_available(d, uid)


# ------------------------------------------------- door 2: the mailed link


class TestTheConnectLinkDoor:
    """/start's resume_unclaimed branch mails a connect link to any unclaimed
    row, so an abandoned signup can arrive at is_connect_attach. This is the
    door the first draft of the fix left open."""

    def test_start_really_does_mail_a_link_to_an_abandoned_signup(
            self, client, monkeypatch):
        """The premise, pinned. If this ever stops being true the guard is
        still correct, but the reason for it changes."""
        import email_service
        from database import Database
        sent = []
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda to=None, subject=None, html_body=None, **kw:
                sent.append(to))
        d = Database()
        _abandoned(d, 'abandoned@example.com')

        client.post('/start', data={'email': 'abandoned@example.com'})

        assert sent, (
            'an abandoned signup can be re-sent the connect link, so the '
            'connect path has no ordering guarantee either')

    def test_the_connect_attach_fire_is_gated_by_the_same_seam(self, app,
                                                               work):
        """The connect callback's fire is unconditional at its call site —
        it is the seam inside the function that refuses."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')

        assert work == []
        assert _claim_available(d, uid)

    def test_a_completed_signup_through_the_link_still_fires(self, app, work):
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _finished(d, uid)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='connect_attach')

        assert len(work) == 1


# ------------------------------------- the callers that must not regress


class TestExistingCallersAreUnaffected:
    """Every call site that exists today reaches the fire with onboarding
    already complete, so the guard is a no-op for all of them. Asserted
    against the route source rather than trusted."""

    def test_onboard_plan_sets_the_flag_before_it_fires(self):
        import inspect
        import web_server
        src = inspect.getsource(web_server.onboard_plan)
        assert ('onboarding_complete=1' in src
                and src.index('onboarding_complete=1')
                < src.index('_fire_first_digest_async')), (
            'the onboarding fire must stay downstream of the flag it now '
            'depends on')

    def test_billing_success_fires_only_after_onboarding(self, app, work):
        """The /billing/success caller is always post-onboarding in the real
        flow; if that ever stops being true the guard now stops it rather
        than letting a kid-less scan through."""
        from database import Database
        import web_server
        d = Database()
        uid = _abandoned(d)
        _finished(d, uid)
        _tokens(d, uid)

        with app.app_context():
            web_server._fire_first_digest_async(uid, source='billing_success')

        assert len(work) == 1
