"""QUIET_START_REQUIRES_BACKFILL — "nothing needs you yet" is a claim about
her inbox, so we may not make it before we have read it (2026-08-09).

THE FAILURE. A customer signed up email-first, never clicked the mailed
connect link, and came back through the ordinary Google door. That path
adopted her account and fired no 30-day backfill. She tapped "Send Digest
Now"; the 24-hour scan behind it found nothing; the quiet-start branch
replaced the empty digest with "Quiet so far. That won't last." Her actual 30
days held 150 kid-related emails.

The empty render was true and the sentence was false. The scan window, not the
school, was the reason nothing showed up.

WHY THIS GUARD AND NOT A REORDER. The quiet-start branch returns above the
pre-send safety gate, so it is also the one send shape the first-digest AI
review never evaluates. Moving it below the gate would not help — the gate's
selectors are meaningless on a static template. Refusing to make the claim
without evidence is the fix.

Also pinned here: when quiet-start DOES fire it explicitly consumes and
discards the pre-render pass's stashed AI findings. Those findings describe
the digest this email replaced. That is unconditional hygiene, not flagged —
an orphaned stash is state nobody owns.
"""

import datetime as _dt
import re

import pytest
from tests.neutral_db import reopen as neutral_reopen
import pytz

import digest_safety_gate
import email_service
from database import Database
from digest_sender import DigestSender

FLAG = 'QUIET_START_REQUIRES_BACKFILL'

_TZ = pytz.timezone('America/New_York')
NOW = _TZ.localize(_dt.datetime(2026, 7, 30, 21, 0))

QUIET_SUBJECT = "Quiet so far. That won't last."


@pytest.fixture(autouse=True)
def _quiet_start_is_on(monkeypatch):
    """Its prod state — this file is about the guard in front of it, not the
    kill switch behind it."""
    monkeypatch.setenv('QUIET_START_EMAIL', '1')


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'quiet_backfill.db'))


class _Mail:
    def __init__(self, monkeypatch):
        self.sent = []
        monkeypatch.setattr(email_service, 'send_email', self._send)

    def _send(self, to=None, subject=None, html_body=None, text_body=None,
              **kw):
        self.sent.append({'to': to, 'subject': subject,
                          'html': html_body or '', 'text': text_body or ''})
        return {'id': 'msg_test'}

    @property
    def subjects(self):
        return [m['subject'] for m in self.sent]


@pytest.fixture
def mail(monkeypatch):
    return _Mail(monkeypatch)


def _user(database):
    uid = database.create_user('parent@example.com', 'g-quiet',
                               display_name='Alix Grosbard')
    database.update_user(uid, digest_time='07:00',
                         timezone='America/New_York',
                         digest_frequency='daily', digest_days='everyday')
    database.sync_household_schedule_from_primary(uid)
    return uid


def _sender(database, uid):
    s = DigestSender(None, 'https://dailynest.io', database, user_id=uid)
    s._cached_user_email = 'parent@example.com'
    s._use_v2_layout = True
    s._v2_local_now_cache = NOW
    s._v2_now_local = lambda: NOW
    return s


def _backfill(database, uid, status):
    job_id = database.create_digest_job(uid, trigger_source='initial_scan')
    if status != 'running':
        database.complete_digest_job(job_id, status=status)
    return job_id


class _DbWithBrokenDirectReads:
    """Delegates everything to a real Database, except the quiet-start
    guard's own backfill read. That read used to be a direct `_connection()`
    reach from the caller, so breaking `_connection` was enough to simulate
    a blown-up read. 2026-09-09 moved it onto `has_successful_initial_scan`
    (a real Database method), so the read now happens INSIDE that method,
    against the real object's own `_connection` -- a proxy that only
    intercepts `_connection` no longer sees it. Break the method itself
    too, matching how its docstring says it behaves on a real failure
    ("Raises on error; the one caller already fails open around it")."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in ('_connection', 'has_successful_initial_scan'):
            raise RuntimeError('digest_jobs read blew up')
        return getattr(self._real, name)


def _empty():
    return {'summary': '', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []}


def _send(database, uid, mail_):
    s = _sender(database, uid)
    result = s.generate_and_send(['parent@example.com'], _empty(), 0)
    return s, result


# ------------------------------------------------ the guard, flag ON


class TestGuardOn:
    def test_no_backfill_at_all_declines(self, db, mail, monkeypatch):
        """The exact shape of the real failure."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)

        _send(db, uid, mail)

        assert QUIET_SUBJECT not in mail.subjects, (
            'we had not read her inbox, so we may not tell her it is quiet')
        assert mail.sent, 'the ordinary empty digest goes out instead'

    def test_a_running_backfill_declines(self, db, mail, monkeypatch):
        """A scheduled send can still race a slow backfill even with the
        manual button held."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _backfill(db, uid, 'running')

        _send(db, uid, mail)

        assert QUIET_SUBJECT not in mail.subjects

    def test_a_failed_backfill_declines(self, db, mail, monkeypatch):
        """A backfill that fell over is not evidence of a quiet inbox
        either. Declining costs her an ordinary empty digest, which is the
        send we would have made anyway."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _backfill(db, uid, 'failed')

        _send(db, uid, mail)

        assert QUIET_SUBJECT not in mail.subjects

    def test_a_completed_backfill_lets_it_fire(self, db, mail, monkeypatch):
        """The case the email was built for: we read 30 days and there really
        was nothing."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _backfill(db, uid, 'success')

        sender_obj, result = _send(db, uid, mail)

        assert result is True
        _nothing_sent(sender_obj, mail)

    def test_declining_does_not_burn_the_once_ever_claim(self, db, mail,
                                                         monkeypatch):
        """She gets exactly one quiet-start email in her life. A decline must
        leave it available for the send that has actually earned it."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _send(db, uid, mail)

        assert neutral_reopen(db).claim_quiet_start_email(uid) \
            is True

    def test_a_broken_check_sends_the_ordinary_digest(self, db, mail,
                                                      monkeypatch):
        """A guard must never be the reason a send falls over. Only the
        guard's own read is broken here — everything else on the db behaves,
        which is why the ordinary digest still ships."""
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _backfill(db, uid, 'success')
        s = _sender(db, uid)
        s.db = _DbWithBrokenDirectReads(db)

        result = s.generate_and_send(['parent@example.com'], _empty(), 0)

        assert QUIET_SUBJECT not in mail.subjects
        assert result is not False and mail.sent

    def test_a_broken_flag_read_sends_the_ordinary_digest(self, db, mail,
                                                          monkeypatch):
        import digest_sender
        monkeypatch.setenv(FLAG, '1')
        uid = _user(db)
        _backfill(db, uid, 'success')

        def _boom():
            raise RuntimeError('env read blew up')

        monkeypatch.setattr(digest_sender,
                            '_quiet_start_requires_backfill_enabled', _boom)

        _send(db, uid, mail)

        assert QUIET_SUBJECT not in mail.subjects
        assert mail.sent


# ------------------------------------------------ the flag, OFF


class TestFlagOff:
    @pytest.mark.parametrize('backfill', [None, 'running', 'failed',
                                          'success'])
    def test_off_is_todays_behavior(self, db, mail, monkeypatch, backfill):
        """OFF: the takeover fires on an empty first digest regardless of
        what the backfill did. Since 2026-09-06 the takeover SENDS NOTHING
        (Alix: never tell a customer it is quiet, and never mail a blank
        briefing either), so "fires" means no mail at all."""
        monkeypatch.delenv(FLAG, raising=False)
        uid = _user(db)
        if backfill:
            _backfill(db, uid, backfill)

        sender_obj, _ = _send(db, uid, mail)

        _nothing_sent(sender_obj, mail)

    @pytest.mark.parametrize('raw', ['0', 'false', 'no', 'off', ''])
    def test_offish_values_are_off(self, db, mail, monkeypatch, raw):
        monkeypatch.setenv(FLAG, raw)
        uid = _user(db)

        sender_obj, _ = _send(db, uid, mail)

        _nothing_sent(sender_obj, mail)

    def test_the_helper_reads_the_env_at_call_time(self, monkeypatch):
        from digest_sender import _quiet_start_requires_backfill_enabled as f
        monkeypatch.delenv(FLAG, raising=False)
        assert f() is False
        monkeypatch.setenv(FLAG, 'yes')
        assert f() is True
        monkeypatch.setenv(FLAG, 'off')
        assert f() is False

    def test_the_flag_is_registered_for_admin_flags(self):
        from web_server import _KNOWN_FLAGS
        assert any(name == FLAG for name, _k, _c in _KNOWN_FLAGS)


# ------------------------------------- the stash, unconditional hygiene


class TestOrphanedAiFindingsAreDiscarded:
    def _stash(self, uid):
        digest_safety_gate.stash_first_digest_ai_findings(
            uid, [{'check_id': 'first_digest_ai_review', 'severity': 'major',
                   'detail': 'about the digest we are about to replace'}])

    def test_a_quiet_start_send_consumes_the_stash(self, db, mail,
                                                   monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _user(db)
        self._stash(uid)

        sender_obj, result = _send(db, uid, mail)

        assert result is True
        _nothing_sent(sender_obj, mail)
        assert digest_safety_gate.consume_first_digest_ai_findings(uid) \
            is None, (
            'the findings describe a render that never shipped; leaving them '
            'stashed leaves state nobody owns')

    def test_the_findings_are_only_discarded_never_acted_on(self, db, mail,
                                                            monkeypatch):
        """A stashed MAJOR finding about the replaced digest must not hold
        the takeover, alert on it, or turn it back into a send. With or
        without the stash the outcome is the same: nothing mails."""
        monkeypatch.delenv(FLAG, raising=False)
        uid = _user(db)

        self._stash(uid)
        s1, r1 = _send(db, uid, mail)
        _nothing_sent(s1, mail)

        # A second, independent database (on Postgres the suite maps a new
        # path to a fresh clone of the template).
        db2 = Database(db_path=str(getattr(db, 'db_path', 'second-store')) + '2')
        uid2 = _user(db2)
        mail.sent.clear()
        s2, r2 = _send(db2, uid2, mail)
        _nothing_sent(s2, mail)
        assert r1 is r2 is True

    def test_no_stash_is_not_an_error(self, db, mail, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _user(db)

        sender_obj, result = _send(db, uid, mail)

        assert result is True
        _nothing_sent(sender_obj, mail)


def _nothing_sent(sender_obj, mail):
    """The takeover since 2026-09-06: no quiet letter, no blank briefing,
    and the sender says so, so the founder check-in tick stays away."""
    assert mail.sent == [], mail.subjects
    assert getattr(sender_obj, '_quiet_start_took_over', False) is True


def _norm(text):
    return re.sub(r'\s+', ' ', text or '').strip()
