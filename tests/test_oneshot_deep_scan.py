"""May 1 / 120-day-floor lookback + first-send double-check (Digest 2.0).

Offline — injected emails, mocked Anthropic, no Gmail.
See docs/DIGEST_THAT_WORKS_2026-08-14.md (signup deep scan).
"""

import sys
from datetime import date
from inspect import signature
from unittest.mock import MagicMock, patch

sys.path.insert(0, __import__('os').path.dirname(
    __import__('os').path.dirname(__import__('os').path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import (
    CANNED_JSON, CHILDREN, _mock_client, _mock_db,
)
from tests.test_oneshot_cutover import _cutover_db


AS_OF = '2026-08-15'

RECENT = {
    'gmail_id': 'g-recent',
    'sender': 'PS 87 <news@ps87.org>',
    'subject': 'Picture Day',
    'date': 'Mon, 10 Aug 2026 08:00:00 -0400',
    'body': 'Picture day is Friday August 21. Wear uniforms.',
}
OLD_REG = {
    'gmail_id': 'g-reg',
    'sender': 'Gymnastics <hello@iclasspro.com>',
    'subject': 'Fall gymnastics registration confirmed',
    'date': 'Tue, 5 May 2026 09:00:00 -0400',
    'body': 'Lucie is enrolled for September. First class September 2.',
}
OLD_NEWS = {
    'gmail_id': 'g-news',
    'sender': 'School <blast@ps87.org>',
    'subject': 'Weekly blast — cafeteria menu',
    'date': 'Wed, 6 May 2026 09:00:00 -0400',
    'body': 'Pizza Wednesday. Have a great week.',
}


# ---------------------------------------------------------------- lookback math

def test_lookback_august_uses_120_day_floor():
    # May 1 → Aug 15 is 106 days; floor is 120 (back through April).
    assert oneshot_digest.lookback_days_to_may1('2026-08-15') == 120
    assert oneshot_digest.lookback_hours_to_may1('2026-08-15') == 120 * 24


def test_lookback_june_uses_120_day_floor():
    assert oneshot_digest.lookback_days_to_may1('2026-06-15') == 120


def test_lookback_december_reaches_may1():
    days = oneshot_digest.lookback_days_to_may1('2026-12-15')
    assert days == (date(2026, 12, 15) - date(2026, 5, 1)).days
    assert days > 120


def test_lookback_march_uses_last_may1():
    days = oneshot_digest.lookback_days_to_may1('2027-03-15')
    assert days == (date(2027, 3, 15) - date(2026, 5, 1)).days


def test_lookback_on_may1_still_has_floor():
    assert oneshot_digest.lookback_days_to_may1('2026-05-01') == 120


def test_lookback_accepts_date_objects():
    assert oneshot_digest.lookback_days_to_may1(date(2026, 8, 15)) == 120


# ---------------------------------------------------------------- two-tier filter

def test_select_lookback_keeps_recent_and_old_registration():
    kept = oneshot_digest.select_lookback_emails(
        [RECENT, OLD_REG, OLD_NEWS], as_of=AS_OF)
    ids = [e['gmail_id'] for e in kept]
    assert 'g-recent' in ids
    assert 'g-reg' in ids
    assert 'g-news' not in ids


def test_enrollment_mail_detects_platforms():
    assert oneshot_digest._is_enrollment_mail(OLD_REG) is True
    assert oneshot_digest._is_enrollment_mail(OLD_NEWS) is False
    assert oneshot_digest._is_enrollment_mail(RECENT) is False


def test_union_parsed_dedupes_same_title_and_date():
    a = {
        'summary': 'One.',
        'events': [{'title': 'Gymnastics start', 'date': '2026-09-02',
                    'child': 'Lucie'}],
        'action_items': [],
    }
    b = {
        'summary': 'Two.',
        'events': [{'title': 'Gymnastics start', 'date': '2026-09-02',
                    'child': 'Lucie'},
                   {'title': 'Picture day', 'date': '2026-08-21',
                    'child': 'Jack'}],
        'action_items': [{'task': 'Sign slip', 'deadline': '2026-08-19'}],
    }
    merged = oneshot_digest._union_parsed([a, b])
    assert len(merged['events']) == 2
    assert len(merged['action_items']) == 1
    assert 'One.' in merged['summary']


# ---------------------------------------------------------------- deep scan

def test_deep_scan_persists_and_skips_gmail_when_emails_injected():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    parsed = oneshot_digest.run_oneshot_deep_scan(
        db, 'u1', client=client, emails=[RECENT, OLD_REG, OLD_NEWS],
        persist=True, as_of=AS_OF, force=True)
    assert parsed.get('error') is None
    assert parsed.get('skipped') is None
    assert parsed['_lookback_days'] == 120
    assert parsed['_email_count'] == 2  # news dropped
    assert db.add_pending_event.called
    assert db.add_action_item.called


def test_deep_scan_already_claimed_skips():
    db = _cutover_db()
    db.claim_code_test_send.return_value = False
    parsed = oneshot_digest.run_oneshot_deep_scan(
        db, 'u1', client=_mock_client(CANNED_JSON),
        emails=[RECENT], persist=True, as_of=AS_OF, force=False)
    assert parsed.get('skipped') == oneshot_digest.DEEP_SCAN_CLAIM_ALREADY
    assert db.add_pending_event.called is False


def test_deep_scan_runs_check_and_lookback_double_check():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    hide = [{'title': 'School potluck', 'reason': 'wrong kid'}]
    with patch.object(oneshot_digest, 'run_check', return_value=[]), \
         patch.object(oneshot_digest, 'run_lookback_double_check',
                      return_value=hide) as dbl:
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert dbl.called
    assert parsed['_check_flags'] == hide


def test_deep_scan_claude_fail_open_does_not_run_grok_check(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, 'run_check') as rc, \
         patch.object(oneshot_digest, 'run_lookback_double_check') as dbl:
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert parsed.get('error') is None
    assert rc.called is False
    assert dbl.called is False
    assert parsed.get('_check_vendor') != 'claude'


def test_deep_scan_claude_applies_relabel(monkeypatch):
    import llm_client
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    sentinel = object()
    monkeypatch.setattr(llm_client, 'make_check_client', lambda **k: sentinel)
    findings = [{
        'action': 'relabel', 'kind': 'event', 'idx': 0,
        'title': 'Picture day — wear uniform', 'cls': 'wrong_kid',
        'reason': 'no evidence for this kid',
    }]
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, 'run_check', return_value=findings), \
         patch.object(oneshot_digest, 'run_lookback_double_check',
                      return_value=[]):
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert parsed.get('_check_vendor') == 'claude'
    row = (parsed.get('events') or [None])[0]
    assert row is not None
    assert row.get('child') == ''
    assert row.get('_check_relabelled')
    assert parsed.get('_check_actions', {}).get('relabel') == 1


def test_deep_scan_fills_dates_once_after_chunks_are_glued(monkeypatch):
    """Dates are filled after the pieces are glued, not per chunk.
    Filling first would date two twins, then union would keep both."""
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    monkeypatch.setattr(oneshot_digest, 'DEEP_SCAN_CHUNK', 1)
    calls = []

    def spy(parsed, emails, **kwargs):
        calls.append({
            'titles': [e.get('title') for e in (parsed.get('events') or [])],
            'n_emails': len(emails or []),
        })
        return parsed

    chunk_a = {'events': [{'title': 'Game 1', 'date': None}],
               'action_items': []}
    chunk_b = {'events': [{'title': 'Imaging', 'date': None}],
               'action_items': []}
    with patch.object(oneshot_digest, '_brief_chunk',
                      side_effect=[chunk_a, chunk_b]), \
            patch('missing_dates.recover_missing_dates', side_effect=spy):
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=False, as_of=AS_OF, force=True, check=False)
    assert parsed.get('error') is None
    assert len(calls) == 1
    assert set(calls[0]['titles']) >= {'Game 1', 'Imaging'}


def test_deep_scan_strips_foreign_org_prefix_before_persist():
    # Bugbot on dce87bf: May-1 persist skipped the camp/school strip.
    from tests.test_foreign_org_prefix import CHILDREN as ALIX_KIDS
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    db.get_user_children.return_value = ALIX_KIDS
    mixed = {
        'summary': '',
        'events': [{
            'title': 'Ramapo Country Day Camp: ECFS Welcome Picnic',
            'date': '2026-09-08', 'child': 'Lucie',
        }],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, '_brief_chunk', return_value=mixed):
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True, check=False)
    assert parsed.get('error') is None
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert 'ECFS Welcome Picnic' in titles
    assert not any(
        (t or '').startswith('Ramapo') for t in titles)
    stored = [c.kwargs.get('title') for c in db.add_pending_event.call_args_list]
    assert 'ECFS Welcome Picnic' in stored
    assert not any((t or '').startswith('Ramapo') for t in stored)


def test_maybe_spawn_cutover_only_on_live_path(monkeypatch):
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    with patch.object(oneshot_digest, 'spawn_cutover_deep_scan') as spawn:
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'alixgrosbard@gmail.com') is False
        assert spawn.called is False
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    with patch.object(oneshot_digest, 'spawn_cutover_deep_scan') as spawn:
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'alixgrosbard@gmail.com') is True
        assert spawn.called is True
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'stranger@example.com') is False


# ---------------------------------------------------------------- first-send double-check

def _deep_parsed():
    return {
        'events': [{'title': 'Gymnastics', 'date': '2026-09-02',
                    'child': 'Lucie'}],
        'action_items': [],
    }


def _new_family_db(sent=0):
    """A family with `sent` letters behind them and a working claim table."""
    db = _cutover_db()
    spent = set()
    # Every distinct claim key wins once; a repeat of the same key loses.
    db.claim_code_test_send.side_effect = (
        lambda key, email: False if key in spent else (spent.add(key) or True))
    history = [{'id': 'd%d' % i} for i in range(sent)]
    db.get_user_digest_history.side_effect = (
        lambda uid, limit=10: history[:limit])
    return db


def test_deep_read_runs_on_each_of_the_first_two_letters():
    """The opening letters BOTH get the careful read, then it stops.

    It used to be one claim per account, so a family got the deep read on
    exactly one letter."""
    db = _new_family_db(sent=0)
    client = MagicMock()
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide, \
            patch.object(oneshot_digest, '_notify_opening_letter_review'):
        letters = [
            oneshot_digest.run_first_send_double_check(
                db, _deep_parsed(), CHILDREN, AS_OF, client,
                'claude-sonnet-4-6', user_id='u1',
                user_email='alixgrosbard@gmail.com')
            for _ in range(3)
        ]
    assert hide.call_count == 2, 'letters 1 and 2 each get their own read'
    assert letters[2] == [], 'letter 3 is an ordinary morning'
    callers = [c.kwargs['caller'] for c in hide.call_args_list]
    assert callers[0].endswith('#1') and callers[1].endswith('#2')


def test_established_family_is_not_re_read():
    """An established family is not a new customer. The deploy that ships
    this must not re-read the whole fleet's next two mornings."""
    db = _new_family_db(sent=40)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide:
        flags = oneshot_digest.run_first_send_double_check(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='old@example.com')
    assert flags == []
    assert hide.called is False


def test_second_letter_still_gets_read_after_one_send():
    """One letter behind them is still an opening letter."""
    db = _new_family_db(sent=1)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide, \
            patch.object(oneshot_digest, '_notify_opening_letter_review'):
        oneshot_digest.run_first_send_double_check(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='new@example.com')
    assert hide.called is True


def test_unreadable_history_still_reads_the_letter():
    """Fail OPEN: a new family must never lose their careful read to a
    database hiccup."""
    db = _new_family_db(sent=0)
    db.get_user_digest_history.side_effect = RuntimeError('db down')
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide, \
            patch.object(oneshot_digest, '_notify_opening_letter_review'):
        oneshot_digest.run_first_send_double_check(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='new@example.com')
    assert hide.called is True


def test_deep_read_hides_flow_back_to_the_letter():
    db = _new_family_db(sent=0)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[{'title': 'Gymnastics',
                                     'reason': 'hide'}]), \
            patch.object(oneshot_digest, '_notify_opening_letter_review'):
        flags = oneshot_digest.run_first_send_double_check(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1',
            user_email='alixgrosbard@gmail.com')
    assert flags[0]['title'] == 'Gymnastics'


def test_deep_read_records_a_clean_letter_without_emailing(monkeypatch):
    """A reviewer heard from only when it finds something is indistinguishable
    from one that never ran — that is how the letter-1 gap hid. So a clean run
    is still RECORDED. It just never reaches an inbox (founder 2026-08-27:
    "I don't want an email, I want it to just work")."""
    sent = []
    fake = MagicMock()
    fake.send_alert_email.side_effect = lambda s, b: sent.append((s, b))
    monkeypatch.setitem(sys.modules, 'notifications', fake)
    parsed = _deep_parsed()
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        oneshot_digest._notify_opening_letter_review(
            parsed, [], 1, 'gpt-5.6-sol', 'u1', 'newmom@example.com')
    out = buf.getvalue()
    assert sent == [], 'the careful read must not email anyone'
    assert 'newmom@example.com' in out and 'clean' in out, \
        'but a clean run is still recorded in the log'


def test_no_founder_email_anywhere_in_the_deep_read(monkeypatch):
    """End to end: reading an opening letter sends no mail at all."""
    sent = []
    fake = MagicMock()
    fake.send_alert_email.side_effect = lambda s, b: sent.append((s, b))
    monkeypatch.setitem(sys.modules, 'notifications', fake)
    db = _new_family_db(sent=0)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[{'title': 'x', 'reason': 'junk'}]):
        oneshot_digest.run_pre_send_deep_review(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='new@example.com')
    assert sent == [], 'findings are fixed silently, not mailed'


def test_deep_read_can_use_a_stronger_model(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
    monkeypatch.delenv('FIRST_LETTERS_DEEP_MODEL', raising=False)
    assert oneshot_digest.deep_review_model('claude-sonnet-4-6') == \
        'claude-sonnet-4-6'
    monkeypatch.setenv('FIRST_LETTERS_DEEP_MODEL', 'claude-opus-4-7')
    assert oneshot_digest.deep_review_model('claude-sonnet-4-6') == \
        'claude-opus-4-7'


def test_deep_model_from_the_wrong_house_is_refused(monkeypatch):
    """The reader is built for CHECK_VENDOR's house. A model from the other
    house would error, the review would fail open, and a deep read that
    never ran would look exactly like a clean one."""
    monkeypatch.setenv('CHECK_VENDOR', 'openai')
    monkeypatch.setenv('CHECK_OPENAI_MODEL', 'gpt-5.6-sol')
    monkeypatch.setenv('FIRST_LETTERS_DEEP_MODEL', 'claude-opus-4-7')
    assert oneshot_digest.deep_review_model() == 'gpt-5.6-sol'

    monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
    monkeypatch.setenv('FIRST_LETTERS_DEEP_MODEL', 'gpt-5.6-sol')
    assert oneshot_digest.deep_review_model('claude-sonnet-4-6') == \
        'claude-sonnet-4-6'


def test_deep_model_unknown_name_is_trusted(monkeypatch):
    """An unrecognised name is a new model, not a mistake — pass it."""
    monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
    monkeypatch.setenv('FIRST_LETTERS_DEEP_MODEL', 'some-new-reader-9')
    assert oneshot_digest.deep_review_model('claude-sonnet-4-6') == \
        'some-new-reader-9'


def test_graded_first_letter_still_gets_the_deep_read():
    """The new-family first letter arrives pre-written and graded. That
    path returned early and skipped the deep read entirely."""
    db = _mock_db()
    graded = {
        'summary': '', 'events': [], 'action_items': [],
        '_check_flags': [],
    }
    with patch.object(oneshot_digest, '_deep_review_client',
                      return_value=MagicMock()), \
            patch.object(oneshot_digest, 'run_pre_send_deep_review',
                         return_value=[{'title': 'Adults-only gala',
                                        'reason': 'not kid content'}]) as deep:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', persist=True, as_of=AS_OF,
            parsed=graded, first_double_check=True)
    assert deep.called, 'the graded first letter must get the deep read'
    assert parsed['_check_flags'][0]['title'] == 'Adults-only gala'


def test_deep_read_count_is_visible_on_admin_flags():
    """/admin/flags must be able to answer 'is anybody deep-reading the
    opening letters', including the 0 case."""
    import web_server
    names = [n for (n, _k, _c) in web_server._KNOWN_FLAGS]
    assert 'FIRST_LETTERS_DEEP_COUNT' in names
    mod, fn, allowed, default, _why = \
        web_server._ENUM_FLAGS['FIRST_LETTERS_DEEP_COUNT']
    assert (mod, fn) == ('oneshot_digest', 'first_letters_deep_scope')
    assert oneshot_digest.first_letters_deep_scope() in allowed
    assert default == '2'
    # The every-letter switch must be visible too: "is the careful read
    # running for everyone" is exactly the question /admin/flags exists for.
    assert 'DEEP_REVIEW_ALL_DIGESTS' in names


def test_deep_read_count_clamped(monkeypatch):
    monkeypatch.setenv('FIRST_LETTERS_DEEP_COUNT', '0')
    assert oneshot_digest.first_letters_deep_count() == 0
    monkeypatch.setenv('FIRST_LETTERS_DEEP_COUNT', '99')
    assert oneshot_digest.first_letters_deep_count() == 5
    monkeypatch.setenv('FIRST_LETTERS_DEEP_COUNT', 'nonsense')
    assert oneshot_digest.first_letters_deep_count() == 2


def test_deep_read_off_reads_no_letters():
    """Count 0 is a real off switch: no claim spent, no model call."""
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    with patch.object(oneshot_digest, 'first_letters_deep_count',
                      return_value=0), \
            patch.object(oneshot_digest,
                         '_hide_flags_from_first_digest_review') as hide:
        flags = oneshot_digest.run_first_send_double_check(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='x@example.com')
    assert flags == []
    assert hide.called is False
    assert db.claim_code_test_send.called is False


def test_graded_letter_deep_read_fails_open_with_no_reader():
    """No reader (dead key, no credit) must never cost a family the letter."""
    db = _mock_db()
    graded = {'summary': '', 'events': [], 'action_items': []}
    with patch.object(oneshot_digest, '_deep_review_client',
                      return_value=None):
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', persist=True, as_of=AS_OF,
            parsed=graded, first_double_check=True)
    assert not parsed.get('error')


def test_run_oneshot_digest_first_double_check_adds_hide_flags():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    extra = [{'title': 'School potluck', 'reason': 'wrong kid'}]
    with patch.object(oneshot_digest, 'run_pre_send_deep_review',
                      return_value=extra) as dbl:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', days=2, client=_mock_client(CANNED_JSON),
            emails=[RECENT], persist=True, as_of=AS_OF,
            first_double_check=True, check=False)
    assert dbl.called
    assert extra[0] in (parsed.get('_check_flags') or [])


def test_daily_engine_default_window_is_two_days():
    """The morning send is still 2 days of new mail. May 1 is the one-time sweep."""
    assert signature(oneshot_digest.run_oneshot_digest).parameters['days'].default == 2


# ------------------------------------------------- careful read on EVERY letter

def test_every_letter_gets_the_careful_read(monkeypatch):
    """Founder directive 2026-08-27: not just the opening two."""
    monkeypatch.delenv('DEEP_REVIEW_ALL_DIGESTS', raising=False)
    db = _new_family_db(sent=40)          # long-established family
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[{'title': 'Adults-only gala',
                                     'reason': 'not kid content'}]) as hide, \
            patch.object(oneshot_digest,
                         '_notify_opening_letter_review') as note:
        flags = oneshot_digest.run_pre_send_deep_review(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='old@example.com')
    assert hide.called, 'an ordinary morning must still get the careful read'
    assert flags[0]['title'] == 'Adults-only gala', 'and its fixes apply'
    assert not note.called, 'no founder email for an ordinary letter'


def test_opening_letters_still_reported(monkeypatch):
    monkeypatch.delenv('DEEP_REVIEW_ALL_DIGESTS', raising=False)
    db = _new_family_db(sent=0)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide, \
            patch.object(oneshot_digest,
                         '_notify_opening_letter_review') as note:
        oneshot_digest.run_pre_send_deep_review(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='new@example.com')
    assert note.called, 'an opening letter is still reported, clean or not'
    assert hide.call_count == 1, 'read once, not twice'


def test_kill_switch_falls_back_to_opening_letters_only(monkeypatch):
    monkeypatch.setenv('DEEP_REVIEW_ALL_DIGESTS', '0')
    db = _new_family_db(sent=40)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide:
        flags = oneshot_digest.run_pre_send_deep_review(
            db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
            'claude-sonnet-4-6', user_id='u1', user_email='old@example.com')
    assert flags == []
    assert hide.called is False


def test_every_letter_read_fails_open(monkeypatch):
    """A dead reader never costs a family their letter."""
    monkeypatch.delenv('DEEP_REVIEW_ALL_DIGESTS', raising=False)
    db = _new_family_db(sent=40)
    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      side_effect=RuntimeError('reader down')):
        try:
            oneshot_digest.run_pre_send_deep_review(
                db, _deep_parsed(), CHILDREN, AS_OF, MagicMock(),
                'claude-sonnet-4-6', user_id='u1', user_email='o@example.com')
        except Exception as e:
            raise AssertionError('must never raise into the send path: %s' % e)


def test_deep_review_all_switch_reads_at_call_time(monkeypatch):
    monkeypatch.setenv('DEEP_REVIEW_ALL_DIGESTS', '0')
    assert oneshot_digest.deep_review_all_enabled() is False
    monkeypatch.setenv('DEEP_REVIEW_ALL_DIGESTS', '1')
    assert oneshot_digest.deep_review_all_enabled() is True
    monkeypatch.delenv('DEEP_REVIEW_ALL_DIGESTS', raising=False)
    assert oneshot_digest.deep_review_all_enabled() is True, 'unset = ON'
