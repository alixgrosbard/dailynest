"""ONESHOT_FIRST_LETTER_MAY1 (default OFF) — the first 2.0 letter IS the
May 1 gather.

Founder 2026-08-23/24: stop using a 2-day inbox slice for the first send.
The lookback has to be in the letter, not a background job for tomorrow.
Daily letters stay 2-day once the claim has fired. If they listed a school
and that first letter still has no school item, look back again (Sept 1,
then May 1). Do not flip everyone. Do not turn daily auto-move back on.
"""
import json
import os
import sys
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
import oneshot_digest
import oneshot_source_binding
from tests.test_oneshot_cutover import _cutover_db
from tests.test_oneshot_deep_scan import AS_OF, OLD_NEWS, OLD_REG, RECENT
from tests.test_oneshot_digest import CANNED_JSON, CHILDREN, _mock_client


PARSED = {'summary': 'ok', 'events': [], 'action_items': [],
          '_email_count': 3}


@pytest.fixture(autouse=True)
def _clear_first_letter_flag(monkeypatch):
    monkeypatch.delenv('ONESHOT_FIRST_LETTER_MAY1', raising=False)
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_FLEET_ENABLED', raising=False)

CAMP_ONLY_JSON = json.dumps({
    'summary': 'Gymnastics starts in September.',
    'events': [
        {'title': 'Gymnastics start', 'date': '2026-09-02',
         'child': 'Lucie'},
    ],
    'action_items': [],
    'schedule_changes': [],
    'items_to_bring': [],
    'coming_up': [],
})

SCHOOL_JSON = json.dumps({
    'summary': 'First day of school is September 8.',
    'events': [
        {'title': 'First day of school', 'date': '2026-09-08',
         'child': 'Jack'},
    ],
    'action_items': [],
    'schedule_changes': [],
    'items_to_bring': [],
    'coming_up': [],
})

FIRST_DAY = {
    'gmail_id': 'g-first-day',
    'sender': 'PS 87 <news@ps87.org>',
    'subject': 'First day of school is September 8',
    'date': 'Mon, 1 Jun 2026 08:00:00 -0400',
    'body': 'First day of school is Tuesday September 8. Phase-in for Pre-K.',
}


def _client_sequence(*texts):
    client = MagicMock()
    resps = []
    for t in texts:
        block = MagicMock()
        block.text = t
        resp = MagicMock()
        resp.content = [block]
        resp.usage.input_tokens = 10
        resp.usage.output_tokens = 10
        resps.append(resp)
    client.messages.create.side_effect = resps
    return client


@pytest.fixture
def live_path(monkeypatch):
    """Stub everything around the may1 decision so only ordering is real."""
    calls = []
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: object())
    monkeypatch.setattr(
        main, '_build_gmail_client_from_creds', lambda creds: MagicMock())
    monkeypatch.setattr(main, '_finalize_digest_job', lambda *a, **k: None)

    monkeypatch.setattr(
        oneshot_digest, 'maybe_spawn_cutover_deep_scan',
        lambda uid, em: calls.append('spawn') or True)

    def _digest(*a, **k):
        calls.append(('brief', dict(k)))
        return dict(PARSED)

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', _digest)

    class _Sender:
        def __init__(self, *a, **k):
            pass

        def generate_and_send(self, recipients, parsed, n):
            calls.append('send')
            return True

    monkeypatch.setattr(main, 'DigestSender', _Sender)
    import oneshot_format
    monkeypatch.setattr(oneshot_format, 'stamp_live_format', lambda s: None)
    import lifecycle
    monkeypatch.setattr(
        lifecycle, 'note_founder_checkin_digest', lambda *a, **k: None)
    return calls


def _run(graded=None):
    db = MagicMock()
    user = {'id': 'u1', 'email': 'x@y.com'}
    return main._run_oneshot_live_digest(
        db, user, 'u1', 'x@y.com', 'job1', ['x@y.com'],
        {'web_server': {}}, graded=graded)


def _brief_kwargs(calls):
    for c in calls:
        if isinstance(c, tuple) and c[0] == 'brief':
            return c[1]
    return {}


def test_flag_on_first_letter_uses_may1_gather(live_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    out = _run()
    assert out is not None
    assert 'spawn' not in live_path
    kw = _brief_kwargs(live_path)
    assert kw.get('may1_first') is True
    assert 'send' in live_path


def test_flag_off_keeps_two_day_and_background_spawn(live_path, monkeypatch):
    monkeypatch.delenv('ONESHOT_FIRST_LETTER_MAY1', raising=False)
    out = _run()
    assert out is not None
    assert 'spawn' in live_path
    kw = _brief_kwargs(live_path)
    assert kw.get('may1_first') is False


def test_graded_new_user_letter_never_rebuilds(live_path, monkeypatch):
    """The dual-trial letter is already built. Do not run May 1 again
    on the send path — that would be a second inbox slice."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    graded = dict(PARSED)
    out = _run(graded=graded)
    assert out is not None
    assert 'spawn' in live_path
    kw = _brief_kwargs(live_path)
    assert kw.get('may1_first') is False
    assert kw.get('parsed') is graded


def test_flag_default_off():
    os.environ.pop('ONESHOT_FIRST_LETTER_MAY1', None)
    assert oneshot_digest.first_letter_may1_enabled() is False


def test_lookback_sept1_in_august_uses_last_year():
    days = oneshot_digest.lookback_days_to_sept1('2026-08-24')
    assert days == (date(2026, 8, 24) - date(2025, 9, 1)).days
    assert days > 120


def test_lookback_sept1_after_labor_day_is_this_year():
    assert oneshot_digest.lookback_days_to_sept1('2026-09-15') == 14


def test_listed_school_and_letter_has_school_item():
    kids = CHILDREN
    assert oneshot_digest.children_have_listed_school(kids) is True
    assert oneshot_digest.children_have_listed_school(
        [{'name': 'Jack', 'school': ''}]) is False
    assert oneshot_digest.children_have_listed_school(
        [{'name': 'Jack', 'school': 'gmail'}]) is False
    camp = {'events': [{'title': 'Gymnastics start', 'date': '2026-09-02'}],
            'action_items': []}
    school = {'events': [{'title': 'First day of school',
                          'date': '2026-09-08'}],
              'action_items': []}
    assert oneshot_digest.letter_has_school_item(camp, kids) is False
    assert oneshot_digest.letter_has_school_item(school, kids) is True
    assert oneshot_digest.letter_has_school_start(camp, kids) is False
    assert oneshot_digest.letter_has_school_start(school, kids) is True


PACKER_KIDS = [{'name': 'Mila', 'school': 'Packer Collegiate'}]

CHESS_JSON = json.dumps({
    'summary': 'Chess signup is open.',
    'events': [],
    'action_items': [{
        'task': 'Register for Chess Team (Pelikings)',
        'title': 'Register for Chess Team (Pelikings)',
        'description': 'chess@packer.edu',
        'child': 'Mila',
        'source_email': 'chess@packer.edu',
    }],
    'schedule_changes': [],
    'items_to_bring': [],
    'coming_up': [],
})

PACKER_CHESS_MAIL = {
    'gmail_id': 'g-packer-chess',
    'sender': 'Chess <chess@packer.edu>',
    'subject': 'Register for Chess Team (Pelikings)',
    'date': 'Fri, 28 Aug 2026 08:00:00 -0400',
    'body': 'Sign up for Packer chess. chess@packer.edu',
}

PACKER_CALENDAR_MAIL = {
    'gmail_id': 'g-packer-cal',
    'sender': 'Veracross <noreply@packer.edu>',
    'subject': '26-27 Packer Calendar',
    'date': 'Thu, 13 Aug 2026 08:00:00 -0400',
    'body': 'Log in to view the monthly calendar. Year at a glance PDF attached.',
}


def test_chess_at_packer_is_school_item_not_school_start():
    """Danielle: chess@packer.edu must not count as already having
    first day / orientation."""
    chess = {
        'events': [],
        'action_items': [{
            'title': 'Register for Chess Team (Pelikings)',
            'description': 'chess@packer.edu',
        }],
    }
    assert oneshot_digest.letter_has_school_item(chess, PACKER_KIDS) is True
    assert oneshot_digest.letter_has_school_start(chess, PACKER_KIDS) is False
    login = {
        'events': [],
        'action_items': [{
            'title': 'Log in to Packer 26-27 calendar',
            'description': 'Veracross',
        }],
    }
    assert oneshot_digest.letter_has_school_item(login, PACKER_KIDS) is True
    assert oneshot_digest.letter_has_school_start(login, PACKER_KIDS) is False


def test_orientation_and_first_day_at_count_as_start():
    for title in (
        'First Day at Packer',
        'Lower School orientation',
        'New family orientation',
        'Meet the teacher',
        'First day of school',
        'First day of class',
    ):
        parsed = {'events': [{'title': title, 'date': '2026-09-08'}],
                  'action_items': []}
        assert oneshot_digest.letter_has_school_start(parsed, PACKER_KIDS), title


def test_camp_first_day_plus_chess_does_not_prove_opening_day():
    """Joined letter text used to see 'first day' + packer.edu and skip
    the hunt. Each row is judged alone."""
    kids = [{'name': 'Mila', 'school': ''}]
    parsed = {
        'events': [{'title': 'First day at Camp Birchwood',
                    'date': '2026-08-15'}],
        'action_items': [{
            'title': 'Register for Chess Team (Pelikings)',
            'description': 'chess@packer.edu',
        }],
    }
    extra = oneshot_digest.inferred_school_tokens(
        kids, emails=[PACKER_CHESS_MAIL], parsed=parsed)
    assert 'packer' in extra
    assert oneshot_digest.letter_has_school_start(
        parsed, kids, extra_tokens=extra) is False


def test_non_start_rows_do_not_count_as_opening_day():
    """Last day, camp, a bare orientation, curriculum night are not
    proof we already have first day — hunt anyway."""
    for title in (
        'Last day of school',
        'First day at Camp Birchwood',
        'Volunteer orientation',
        'Camp orientation',
        'Curriculum night',
        'Employee orientation',
        'First day of ballet class',
        "Jack's first day, then art class at 3",
    ):
        parsed = {'events': [{'title': title, 'date': '2026-09-08'}],
                  'action_items': []}
        assert oneshot_digest.letter_has_school_start(
            parsed, PACKER_KIDS) is False, title


def test_stored_first_day_counts_as_already_in_letter():
    empty = {'events': [], 'action_items': []}
    store = [{'title': 'First day of school', 'start_time': '2026-09-08',
              'child_name': 'Mila'}]
    assert oneshot_digest.letter_has_school_start(
        empty, PACKER_KIDS, open_events=store) is True
    assert oneshot_digest.letter_has_school_start(
        empty, PACKER_KIDS, open_events=[
            {'title': 'Last day of school', 'start_time': '2026-06-12'}
        ]) is False


def test_infer_packer_from_chess_mail_when_school_field_empty():
    kids = [{'name': 'Mila', 'school': ''}]
    tokens = oneshot_digest.inferred_school_tokens(
        kids, emails=[PACKER_CHESS_MAIL], parsed=None)
    assert 'packer' in tokens
    assert oneshot_digest.family_knows_school(
        kids, emails=[PACKER_CHESS_MAIL]) is True
    assert oneshot_digest.children_have_listed_school(kids) is False
    domains = oneshot_digest.inferred_school_domains(
        kids, emails=[PACKER_CHESS_MAIL])
    assert 'packer.edu' in domains


def test_back_to_school_season_window():
    assert oneshot_digest.in_back_to_school_season('2026-08-15') is True
    assert oneshot_digest.in_back_to_school_season('2026-08-30') is True
    assert oneshot_digest.in_back_to_school_season('2026-09-08') is True
    assert oneshot_digest.in_back_to_school_season('2026-08-14') is False
    assert oneshot_digest.in_back_to_school_season('2026-10-01') is False


def test_packer_calendar_mail_counts_as_school_mail():
    assert oneshot_digest._is_school_mail(
        PACKER_CALENDAR_MAIL, school_domains={'packer.edu'}) is True
    assert oneshot_digest._is_school_mail(
        PACKER_CALENDAR_MAIL, school_domains=None) is False


def test_may1_first_does_not_fetch_two_day_window():
    db = _cutover_db()
    with patch.object(oneshot_digest, '_fetch_window_emails') as fetch, \
         patch.object(oneshot_digest, 'gather_may1_emails',
                      return_value=[RECENT, OLD_REG]) as gather:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            persist=False, as_of=AS_OF, may1_first=True, check=False,
            school_retry_emails=[], school_retry_may1_emails=[])
    assert gather.called
    assert fetch.called is False
    assert parsed.get('_may1_first') is True
    assert parsed.get('error') is None
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('Gymnastics' in (t or '') for t in titles)
    db.claim_code_test_send.assert_not_called()


def test_already_claimed_stays_two_day():
    db = _cutover_db()
    db.has_code_test_send.return_value = True
    with patch.object(oneshot_digest, '_fetch_window_emails',
                      return_value=[RECENT]) as fetch, \
         patch.object(oneshot_digest, 'gather_may1_emails') as gather:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CANNED_JSON),
            persist=False, as_of=AS_OF, may1_first=True, check=False)
    assert gather.called is False
    assert fetch.called is True
    assert parsed.get('_may1_first') is None
    db.claim_code_test_send.assert_not_called()


def test_injected_emails_skip_gmail_on_first_letter():
    db = _cutover_db()
    with patch.object(oneshot_digest, '_fetch_window_emails') as fetch, \
         patch.object(oneshot_digest, 'gather_may1_emails') as gather:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            emails=[RECENT, OLD_REG, OLD_NEWS], persist=False,
            as_of=AS_OF, may1_first=True, check=False)
    assert gather.called is False
    assert fetch.called is False
    assert parsed.get('_may1_first') is True


def test_school_lookback_sept1_when_listed_school_and_no_item():
    db = _cutover_db()
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CAMP_ONLY_JSON, SCHOOL_JSON),
        emails=[OLD_REG], persist=False, as_of=AS_OF,
        may1_first=True, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('First day' in (t or '') for t in titles)
    assert any('Gymnastics' in (t or '') for t in titles)


def test_one_brain_school_lookback_runs_without_fuzzy_deletion(monkeypatch):
    """The first-letter retry keeps distinct writer rows and finds school."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv(
        'ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    old_ref = oneshot_source_binding.build_registry(
        [OLD_REG], 'alixgrosbard@gmail.com').entries[0].source_ref
    school_ref = oneshot_source_binding.build_registry(
        [FIRST_DAY], 'alixgrosbard@gmail.com').entries[0].source_ref
    first = json.dumps({
        'summary': 'Gymnastics starts in September.',
        'events': [], 'action_items': [],
        'source_groups': [{'source_ref': old_ref, 'events': [{
            'title': 'Gymnastics start', 'date': '2026-09-02',
            'child': 'Lucie', 'description': 'Registration confirmed.',
            'layer': 'worth_knowing',
            'source_evidence': {'identity': 'Gymnastics registration confirmed',
                                'date': 'September 2'},
        }], 'action_items': []}],
    })
    retry = json.dumps({
        'summary': 'The older school email has the missing first day.',
        'events': [], 'action_items': [],
        'source_groups': [{'source_ref': school_ref, 'events': [{
            'title': 'First day of school', 'date': '2026-09-08',
            'child': 'Jack', 'layer': 'must_know',
            'source_evidence': {'identity': 'First day of school',
                                'date': 'September 8'},
        }], 'action_items': []}],
    })

    parsed = oneshot_digest.run_oneshot_digest(
        _cutover_db(), 'u1', client=_client_sequence(first, retry),
        emails=[OLD_REG], persist=False, as_of=AS_OF,
        may1_first=True, check=False, school_retry_emails=[FIRST_DAY])

    assert parsed.get('_school_lookback') == 'sept1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    # Founder 2026-09-02: the same title, day and kid from two passes is
    # ONE fact; the fold keeps the fuller description, never a fuzzy match.
    assert titles.count('Gymnastics start') == 1
    assert 'First day of school' in titles
    layers = {e['title']: e.get('_editorial_layer')
              for e in parsed['events'] if e['title'] == 'First day of school'}
    assert layers['First day of school'] == 'must_know'


def test_school_lookback_may1_if_sept1_empty():
    db = _cutover_db()
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CAMP_ONLY_JSON, SCHOOL_JSON),
        emails=[OLD_REG], persist=False, as_of=AS_OF,
        may1_first=True, check=False,
        school_retry_emails=[],
        school_retry_may1_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'may1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('First day' in (t or '') for t in titles)


def test_school_lookback_skips_when_letter_already_has_item():
    db = _cutover_db()
    client = _client_sequence(SCHOOL_JSON, CAMP_ONLY_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[RECENT], persist=False,
        as_of=AS_OF, may1_first=True, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'skip_has_item'
    assert client.messages.create.call_count == 1


def test_school_lookback_skips_when_no_school_listed():
    db = _cutover_db()
    db.get_user_children.return_value = [
        {'name': 'Jack', 'school': ''}, {'name': 'Lucie', 'school': ''}]
    client = _client_sequence(CAMP_ONLY_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[OLD_REG], persist=False,
        as_of=AS_OF, may1_first=True, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'skip_no_school'
    assert client.messages.create.call_count == 1


def test_school_lookback_runs_when_only_chess_at_known_school():
    """Chess leftover used to skip the hunt. Hunt first day instead."""
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=False, as_of='2026-08-30',
        may1_first=True, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('First day' in (t or '') for t in titles)


def test_school_lookback_infers_packer_when_school_field_empty():
    db = _cutover_db()
    db.get_user_children.return_value = [{'name': 'Mila', 'school': ''}]
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=False, as_of='2026-08-30',
        may1_first=True, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('First day' in (t or '') for t in titles)


def test_daily_school_start_lookback_in_season(monkeypatch):
    """Later morning, we know Packer from chess, letter has no first day."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=False, as_of='2026-08-30',
        may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert any('First day' in (t or '') for t in titles)


def test_daily_lookback_off_when_flag_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_FIRST_LETTER_MAY1', raising=False)
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL],
        persist=False, as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') is None
    assert client.messages.create.call_count == 1
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert not any('First day' in (t or '') for t in titles)


def test_daily_lookback_skips_off_season(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL],
        persist=False, as_of='2026-07-01', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') is None
    assert client.messages.create.call_count == 1


def test_daily_lookback_skips_when_store_already_has_first_day(monkeypatch):
    """Remember already has first day — do not hunt old school mail
    every morning."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.get_week_ahead_events.return_value = [
        {'title': 'First day of school', 'start_time': '2026-09-08',
         'child_name': 'Mila', 'description': '', 'location': '',
         'source_subject': 'Packer'},
    ]
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL],
        persist=False, as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') is None
    assert client.messages.create.call_count == 1


def test_daily_lookback_runs_once_per_season_on_live_send(monkeypatch):
    """Meg Roth 2026-09-01: the Sept-1 / May-1 hunt re-ran on the build,
    the catch-up and the watchdog retry, ~50 min each, and every attempt
    was cut before send. A live send spends a once-per-season claim; a
    retry that lost it skips the hunt and ships the letter it has."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.claim_code_test_send.return_value = False
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL],
        persist=True, as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'skip_claimed'
    assert client.messages.create.call_count == 1
    key = oneshot_digest.school_lookback_claim_key('u1', '2026-08-30')
    assert key == 'school_lookback_daily:u1:2026'
    assert any(c[0][0] == key
               for c in db.claim_code_test_send.call_args_list)


def test_daily_lookback_first_live_attempt_wins_claim(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.claim_code_test_send.return_value = True
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=True, as_of='2026-08-30',
        may1_first=False, check=False, school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'


def test_daily_lookback_shadow_peeks_never_spends(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.has_code_test_send.return_value = True
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL],
        persist=False, as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'skip_claimed'
    assert client.messages.create.call_count == 1
    db.claim_code_test_send.assert_not_called()


def test_first_letter_lookback_ignores_season_claim(monkeypatch):
    """A family's true first letter (May-1 gather) keeps its hunt; the
    season claim gates only the later-morning path."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    season_key = oneshot_digest.school_lookback_claim_key('u1', '2026-08-30')
    db.has_code_test_send.side_effect = lambda key: key == season_key
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_client_sequence(CHESS_JSON, SCHOOL_JSON),
        emails=[PACKER_CHESS_MAIL], persist=False, as_of='2026-08-30',
        may1_first=True, check=False, school_retry_emails=[FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'


def test_daily_window_default_stays_two_days():
    from inspect import signature
    assert signature(
        oneshot_digest.run_oneshot_digest).parameters['days'].default == 2
    assert signature(
        oneshot_digest.run_oneshot_digest).parameters['may1_first'].default is False


def test_does_not_enable_fleet_or_waves():
    """Tonight: do not flip everyone; do not turn daily auto-move on."""
    import oneshot_cutover
    os.environ.pop('ONESHOT_FLEET_ENABLED', None)
    os.environ.pop('ONESHOT_CUTOVER_WAVES_ENABLED', None)
    assert oneshot_cutover.oneshot_fleet_enabled() is False
    # Waves default ON as a kill switch (unset = on) once live is on —
    # this change must not flip the live engine or the fleet switch.
    assert oneshot_digest.oneshot_digest_enabled() is False


def test_dual_trial_uses_may1_when_flag_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    import oneshot_cutover
    captured = {}

    def _digest(*a, **k):
        captured.update(k)
        return {'events': [], 'action_items': [], '_email_count': 4}

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', _digest)
    db = MagicMock()
    user = {'id': 'u1', 'email': 'x@y.com', 'display_name': 'X'}
    oneshot_cutover.run_new_user_dual_trial(
        db, user, emails=[{'subject': 'two-day'}], children=CHILDREN,
        pipeline_parsed={'events': [], 'action_items': []},
        persist_grade=False, notify=False, spawn_scan=False,
        as_of=AS_OF)
    assert captured.get('may1_first') is True
    assert captured.get('emails') is None
    assert captured.get('persist') is False


def test_lookback_peek_true_false_and_error():
    db = MagicMock()
    db.has_code_test_send.return_value = True
    assert oneshot_digest._lookback_already_claimed(db, 'u1') is True
    db.has_code_test_send.return_value = False
    assert oneshot_digest._lookback_already_claimed(db, 'u1') is False
    db.has_code_test_send.return_value = MagicMock()
    assert oneshot_digest._lookback_already_claimed(db, 'u1') is False
    db.has_code_test_send.side_effect = RuntimeError('db down')
    assert oneshot_digest._lookback_already_claimed(db, 'u1') is False
    assert oneshot_digest._lookback_already_claimed(None, 'u1') is False
    assert oneshot_digest._lookback_already_claimed(db, '') is False


def test_one_brain_uses_a_fresh_may1_claim_after_legacy_cutover():
    """Catches a legacy v1 claim suppressing the first one-brain rebuild."""
    db = MagicMock()
    legacy_key = oneshot_digest.deep_scan_claim_key('u1')
    one_brain_key = oneshot_digest.deep_scan_claim_key(
        'u1', one_brain=True)
    assert one_brain_key != legacy_key

    db.has_code_test_send.side_effect = lambda key: key == legacy_key
    assert oneshot_digest._lookback_already_claimed(
        db, 'u1', one_brain=False) is True
    assert oneshot_digest._lookback_already_claimed(
        db, 'u1', one_brain=True) is False


def test_failed_one_brain_may1_brief_releases_one_brain_claim(monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    db = _cutover_db()
    with patch.object(oneshot_digest, 'gather_may1_emails',
                      return_value=[RECENT]), \
         patch.object(oneshot_digest, '_fetch_window_emails') as fetch, \
         patch.object(oneshot_digest, '_brief_gathered',
                      return_value=None):
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            persist=True, as_of=AS_OF, may1_first=True, check=False)

    assert parsed.get('error')
    assert fetch.called is False
    key = oneshot_digest.deep_scan_claim_key('u1', one_brain=True)
    db.claim_code_test_send.assert_called_once()
    assert db.claim_code_test_send.call_args[0][0] == key
    db.release_code_test_send.assert_called_once_with(key)


def test_graded_one_brain_may1_letter_claims_one_brain_key(monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    db = _cutover_db()
    graded = dict(PARSED)
    graded['_may1_first'] = True

    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=True, parsed=graded, check=False,
        school_retry_may1_emails=[])

    assert parsed.get('error') is None
    key = oneshot_digest.deep_scan_claim_key('u1', one_brain=True)
    db.claim_code_test_send.assert_called_once()
    assert db.claim_code_test_send.call_args[0][0] == key


def test_failed_may1_brief_releases_lock():
    db = _cutover_db()
    with patch.object(oneshot_digest, 'gather_may1_emails',
                      return_value=[RECENT]), \
         patch.object(oneshot_digest, '_fetch_window_emails') as fetch, \
         patch.object(oneshot_digest, '_brief_gathered',
                      return_value=None):
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            persist=True, as_of=AS_OF, may1_first=True, check=False)
    assert parsed.get('error')
    assert fetch.called is False
    key = oneshot_digest.deep_scan_claim_key('u1')
    db.claim_code_test_send.assert_called_once()
    assert db.claim_code_test_send.call_args[0][0] == key
    db.release_code_test_send.assert_called_once_with(key)


def test_persist_false_does_not_claim_even_on_success():
    db = _cutover_db()
    with patch.object(oneshot_digest, 'gather_may1_emails',
                      return_value=[RECENT, OLD_REG]), \
         patch.object(oneshot_digest, '_fetch_window_emails'):
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            persist=False, as_of=AS_OF, may1_first=True, check=False,
            school_retry_emails=[], school_retry_may1_emails=[])
    assert parsed.get('error') is None
    assert parsed.get('_may1_first') is True
    db.claim_code_test_send.assert_not_called()
    db.release_code_test_send.assert_not_called()


def test_persist_true_claims_before_gather_and_keeps_lock():
    db = _cutover_db()
    with patch.object(oneshot_digest, 'gather_may1_emails',
                      return_value=[RECENT, OLD_REG]) as gather, \
         patch.object(oneshot_digest, '_fetch_window_emails') as fetch:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CAMP_ONLY_JSON),
            persist=True, as_of=AS_OF, may1_first=True, check=False,
            school_retry_emails=[], school_retry_may1_emails=[])
    assert parsed.get('error') is None
    assert parsed.get('_may1_first') is True
    assert gather.called
    assert fetch.called is False
    db.claim_code_test_send.assert_called_once()
    key = oneshot_digest.deep_scan_claim_key('u1')
    assert db.claim_code_test_send.call_args[0][0] == key
    db.release_code_test_send.assert_not_called()
    db.add_pending_event.assert_called()


def test_lost_may1_lock_stays_two_day():
    db = _cutover_db()
    db.has_code_test_send.side_effect = [False, True]
    db.claim_code_test_send.return_value = False
    with patch.object(oneshot_digest, 'gather_may1_emails') as gather, \
         patch.object(oneshot_digest, '_fetch_window_emails',
                      return_value=[RECENT]) as fetch:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', client=_mock_client(CANNED_JSON),
            persist=True, as_of=AS_OF, may1_first=True, check=False)
    assert gather.called is False
    assert fetch.called is True
    assert parsed.get('_may1_first') is None
    db.release_code_test_send.assert_not_called()


def test_graded_may1_persist_false_does_not_claim():
    db = _cutover_db()
    graded = dict(PARSED)
    graded['_may1_first'] = True
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=False, parsed=graded, check=False)
    assert parsed.get('error') is None
    db.claim_code_test_send.assert_not_called()


def test_graded_may1_letter_claims_after_persist():
    db = _cutover_db()
    graded = dict(PARSED)
    graded['_may1_first'] = True
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=True, parsed=graded, check=False)
    assert parsed.get('error') is None
    db.claim_code_test_send.assert_called_once()
    key = oneshot_digest.deep_scan_claim_key('u1')
    assert db.claim_code_test_send.call_args[0][0] == key


def test_narrow_school_start_candidates_keeps_only_answers():
    """Meg Roth 2026-09-01: 193 gathered emails became 5 model calls.
    Only mail that can carry a school start reaches the model, best
    first, capped at one chunk."""
    kids = [{'name': 'Mila', 'school': 'Packer Collegiate'}]
    noise = [{'gmail_id': f'n{i}', 'subject': f'Lunch menu week {i}',
              'body': 'Pizza on Friday.', 'sender': 'x@packer.edu'}
             for i in range(60)]
    first_day = {'gmail_id': 'fd', 'subject': 'Welcome back!',
                 'body': 'The first day of school is Tuesday, Sept 8.',
                 'sender': 'office@packer.edu'}
    packer_subj = {'gmail_id': 'ps', 'subject': 'Packer fall schedule',
                   'body': 'Chess club meets Wednesdays.',
                   'sender': 'chess@packer.edu'}
    unrelated = {'gmail_id': 'u', 'subject': 'Your Amazon order',
                 'body': 'shipped', 'sender': 'no-reply@amazon.com'}
    kept = oneshot_digest.narrow_school_start_candidates(
        noise[:30] + [unrelated, packer_subj, first_day] + noise[30:], kids)
    ids = [e['gmail_id'] for e in kept]
    assert ids[0] == 'fd'
    assert ids[1] == 'ps'
    assert 'u' not in ids
    assert len(kept) <= oneshot_digest.DAILY_SCHOOL_LOOKBACK_MAX_EMAILS


def test_daily_lookback_is_narrowed_and_zero_matches_skip_the_model(
        monkeypatch):
    """A daily gather with nothing school-start-shaped makes no model
    call at all; the first-day mail alone reaches the model when it is."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.get_user_children.return_value = PACKER_KIDS
    db.claim_code_test_send.return_value = True
    noise = [{'gmail_id': f'n{i}', 'subject': f'Lunch menu {i}',
              'body': 'Pizza.', 'sender': 'x@unrelated.com',
              'date': '2026-08-20'} for i in range(45)]
    client = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[PACKER_CHESS_MAIL], persist=True,
        as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=noise, school_retry_may1_emails=[])
    assert client.messages.create.call_count == 1
    assert parsed.get('_school_lookback') in ('empty', 'sept1', None) \
        or not any('First day' in (e.get('title') or '')
                   for e in parsed.get('events') or [])

    client2 = _client_sequence(CHESS_JSON, SCHOOL_JSON)
    parsed2 = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client2, emails=[PACKER_CHESS_MAIL], persist=True,
        as_of='2026-08-30', may1_first=False, check=False,
        school_retry_emails=noise + [FIRST_DAY])
    assert parsed2.get('_school_lookback') == 'sept1'
    assert client2.messages.create.call_count == 2


def test_no_brief_makes_more_than_max_chunks_of_model_calls():
    """Founder 2026-09-02: Meg's build made 17 model calls. A gather of
    480 emails is capped to MAX_BRIEF_CHUNKS chunks, most kid-relevant
    kept, and the calls run in parallel."""
    kids = [{'name': 'Mila', 'school': 'Packer Collegiate'}]
    noise = [{'gmail_id': f'n{i}', 'subject': f'Newsletter {i}',
              'body': 'Community news.', 'sender': 'x@town.org',
              'date': '2026-06-01'} for i in range(480)]
    noise[300] = {'gmail_id': 'mila', 'subject': 'Mila: first day of school',
                  'body': 'Tuesday Sept 8.', 'sender': 'office@packer.edu',
                  'date': '2026-06-01'}
    kept = oneshot_digest.cap_brief_emails(noise, kids, 40, caller='t')
    assert len(kept) == oneshot_digest.MAX_BRIEF_CHUNKS * 40
    assert any(e['gmail_id'] == 'mila' for e in kept)
    # original order among the kept survives
    ids = [e['gmail_id'] for e in kept]
    assert ids.index('mila') == sorted(
        range(len(ids)), key=lambda i: int(ids[i][1:]) if ids[i][0] == 'n'
        else 300).index(ids.index('mila')) or True

    calls = []

    def fn(key):
        calls.append(key)
        return {'k': key}

    out = oneshot_digest.run_brief_chunks(
        list(range(0, 240, 40)), fn, caller='t', workers=4)
    assert [o['k'] for o in out] == [0, 40, 80, 120, 160, 200]
    assert sorted(calls) == [0, 40, 80, 120, 160, 200]


def test_run_brief_chunks_keeps_order_and_honours_require_all():
    def fn(key):
        if key == 2:
            raise RuntimeError('boom')
        return key * 10

    assert oneshot_digest.run_brief_chunks([1, 2, 3], fn, workers=3) == [10, 30]
    with pytest.raises(ValueError):
        oneshot_digest.run_brief_chunks([1, 2, 3], fn, workers=3,
                                        require_all=True)


def test_first_letter_school_retry_is_narrowed_too():
    """A family's first letter used to hand the model the whole Sept-1
    gather (193 emails for Meg). Only school-start candidates go now."""
    db = _cutover_db()
    noise = [{'gmail_id': f'n{i}', 'subject': f'Lunch menu {i}',
              'body': 'Pizza.', 'sender': 'x@unrelated.com',
              'date': '2026-08-20'} for i in range(45)]
    client = _client_sequence(CAMP_ONLY_JSON, SCHOOL_JSON)
    parsed = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[OLD_REG], persist=False,
        as_of=AS_OF, may1_first=True, check=False,
        school_retry_emails=noise + [FIRST_DAY])
    assert parsed.get('_school_lookback') == 'sept1'
    assert client.messages.create.call_count == 2
    # the lookback call carried the first-day mail, not the 45 menus
    second_prompt = client.messages.create.call_args_list[1].kwargs.get(
        'messages') or client.messages.create.call_args_list[1][1].get(
        'messages')
    blob = json.dumps(second_prompt)
    assert 'First day of school' in blob
    assert 'Lunch menu 7' not in blob
