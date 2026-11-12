"""The missed-item check: what do the emails state that the letter does not?
Watch-only by default; acts only on MISSED_ITEM_CHECK=act; every finding is
proven in code. No network: fake client, fake db."""
import copy
import datetime
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import missed_item_check as mic  # noqa: E402
import oneshot_digest as od  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = '2026-11-10'
KIDS = [{'name': 'Lucie', 'school': 'Fieldston', 'grade': '1st'}]
QUOTE = 'Fall picture day at Fieldston is Thursday, November 12 for all students'


def _emails():
    return [
        {'gmail_id': 'g1', 'subject': 'Fieldston news', 'date': '2026-11-09',
         'sender': 'office@fieldston.org',
         'body': QUOTE + '. Order forms came home. Also the book fair runs '
                 'Friday, November 13 in the gym.'},
        {'gmail_id': 'g2', 'subject': 'Your briefing', 'date': '2026-11-09',
         'sender': 'DailyNest <digest@dailynest.io>',
         'body': 'Picture day is November 12 in your briefing.'},
    ]


def _letter():
    return {'events': [{'title': 'Soccer practice', 'date': '2026-11-11',
                        'child': 'Lucie'}],
            'action_items': []}


def _item(**kw):
    base = {'kind': 'event', 'title': 'Fieldston: picture day',
            'date': '2026-11-12', 'time': '', 'child': 'Lucie',
            'source_email_num': 1, 'source_quote': QUOTE}
    base.update(kw)
    return base


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []
        self.calls = 0
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        self.prompts.append(kw['messages'][0]['content'])
        body = self.replies.pop(0) if self.replies else {'missing': []}
        if isinstance(body, Exception):
            raise body
        return types.SimpleNamespace(
            content=[types.SimpleNamespace(type='text', text=json.dumps(body))])


class FakeDb:
    def __init__(self, dismissed=None, done=None, events=None):
        self.events = []
        self.dismissed = dismissed or []
        self.done = done or []
        self.stored = events or []

    def log_quality_event(self, **kw):
        self.events.append(kw)

    def get_dismissed_items_detailed(self, user_id, days=60, limit=400):
        return self.dismissed

    def get_done_actions(self, user_id, limit=20):
        return self.done

    def get_quality_events_for_days(self, days, kinds):
        return self.stored


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.delenv(mic.FLAG, raising=False)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    monkeypatch.setattr(od, 'check_model_name', lambda: 'fake-model')


def _run(replies, parsed=None, db=None, emails=None, mode='shadow'):
    db = db or FakeDb()
    parsed = parsed if parsed is not None else _letter()
    client = FakeClient(replies)
    out = mic.check_letter(db, parsed, emails if emails is not None
                           else _emails(), KIDS, TODAY, user_id='u1',
                           user_email='a@x.com', client=client,
                           model='fake-model', mode=mode)
    return out, db, client, parsed


def _event(db):
    assert db.events, 'no quality event written'
    return json.loads(db.events[-1]['detail'])


# 1
def test_scope(monkeypatch):
    assert mic.scope() == 'shadow'
    monkeypatch.setenv(mic.FLAG, 'act')
    assert mic.scope() == 'act'
    monkeypatch.setenv(mic.FLAG, '0')
    assert mic.scope() == 'off'
    monkeypatch.setenv(mic.FLAG, '1')
    assert mic.scope() == 'shadow'


# 2
def test_shadow_records_and_changes_nothing():
    parsed = _letter()
    before = copy.deepcopy(parsed)
    out, db, _c, parsed = _run([{'missing': [_item()]}], parsed=parsed)
    assert parsed == before
    assert len(out['proven']) == 1 and not out['added']
    ev = _event(db)
    assert ev['proven_n'] == 1
    assert db.events[-1]['severity'] == 'warn'
    it = ev['items'][0]
    assert it['title'] == 'Fieldston: picture day'
    assert it['date'] == '2026-11-12' and it['gmail_id'] == 'g1'
    assert it['added'] is False


# 3
def test_quote_not_in_email_refused():
    out, _d, _c, _p = _run([{'missing': [_item(
        source_quote='Picture day is Thursday November 12 at the gym')]}])
    assert not out['proven']
    assert out['refused'][0]['why'] == 'quote not in the cited email'


# 4
def test_date_not_stated_in_quote_refused():
    out, _d, _c, _p = _run([{'missing': [_item(date='2026-11-13')]}])
    assert not out['proven']
    assert out['refused'][0]['why'] == 'date not stated in the quote'


# 5
@pytest.mark.parametrize('letter', [
    {'events': [{'title': 'ECFS: Picture Day', 'date': '2026-11-12'}],
     'action_items': []},
    {'events': [{'title': 'ECFS: Picture Day', 'date': '2026-11-12',
                 '_check_hidden': 'junk'}], 'action_items': []},
    {'events': [], 'action_items': [
        {'task': 'Send in picture day order form', 'deadline': '2026-11-12',
         'description': 'Fall picture day at Fieldston'}]},
])
def test_already_in_letter_refused(letter):
    out, _d, _c, _p = _run([{'missing': [_item(
        title='Fall picture day at Fieldston')]}], parsed=letter)
    assert not out['proven']
    assert out['refused'][0]['why'] == 'already in the letter'


# 6
def test_parent_dismissed_refused():
    db = FakeDb(dismissed=[{'title': 'Fieldston picture day',
                            'item_date': '2026-11-12'}])
    out, _d, _c, _p = _run([{'missing': [_item()]}], db=db)
    assert not out['proven']
    assert out['refused'][0]['why'] == 'handled by the parent'


# 7
def test_past_and_far_dates_refused():
    em = [{'gmail_id': 'g1', 'subject': 'x', 'date': '2026-11-01',
           'sender': 'o@fieldston.org',
           'body': 'Fieldston concert was Monday, November 2 for Lucie. '
                   'Fieldston spring fair is Saturday, December 19 for Lucie.'}]
    out, _d, _c, _p = _run([{'missing': [
        _item(date='2026-11-02', title='Fieldston concert',
              source_quote='Fieldston concert was Monday, November 2 for Lucie'),
        _item(date='2026-12-19', title='Fieldston spring fair',
              source_quote='Fieldston spring fair is Saturday, December 19 '
                           'for Lucie')]}], emails=em)
    assert [r['why'] for r in out['refused']] == [
        'already happened', 'too far out']


# 8
def test_too_many_proven_is_distrusted_and_adds_nothing(monkeypatch):
    days = [(datetime.date(2026, 11, 11) + datetime.timedelta(days=i))
            for i in range(8)]
    body = ' '.join(f'Fieldston trip{chr(97 + i)} is {d.strftime("%A, %B")} '
                    f'{d.day} for Lucie.' for i, d in enumerate(days))
    em = [{'gmail_id': 'g1', 'subject': 'x', 'date': '2026-11-09',
           'sender': 'o@fieldston.org', 'body': body}]
    items = [_item(
        title=f'Fieldston trip{chr(97 + i)}', date=d.isoformat(),
        source_quote=f'Fieldston trip{chr(97 + i)} is '
                     f'{d.strftime("%A, %B")} {d.day} for Lucie')
        for i, d in enumerate(days)]
    monkeypatch.setattr(od, 'finalize_one_brain_letter', lambda p, c, **k: p)
    parsed = _letter()
    before = copy.deepcopy(parsed)
    out, db, _c, parsed = _run([{'missing': items}], parsed=parsed,
                               emails=em, mode='act')
    assert len(out['proven']) == 8 > mic.MAX_PROVEN, out['refused']
    assert out['distrusted'] and not out['added']
    assert parsed == before
    assert _event(db)['distrusted'] is True


# 9
def test_act_adds_row_and_records_change(monkeypatch):
    monkeypatch.setattr(od, 'finalize_one_brain_letter', lambda p, c, **k: p)
    out, db, _c, parsed = _run([{'missing': [_item()]}], mode='act')
    assert out['added'] == ['Fieldston: picture day']
    row = parsed['events'][-1]
    assert row[mic.ADDED_MARK] is True and row['gmail_id'] == 'g1'
    assert row['source_quote'] == QUOTE and row['date'] == '2026-11-12'
    kinds = [e['kind'] for e in db.events]
    assert 'letter_changes' in kinds and mic.KIND in kinds
    assert _event(db)['items'][0]['added'] is True


# 10
def test_model_failure_is_fail_open():
    parsed = _letter()
    before = copy.deepcopy(parsed)
    out, db, _c, parsed = _run([RuntimeError('boom')], parsed=parsed)
    assert out['error'] and parsed == before
    assert _event(db)['error']


# 11
def test_off_mode_does_nothing():
    out, db, client, _p = _run([{'missing': [_item()]}], mode='off')
    assert client.calls == 0 and not db.events
    assert out['mode'] == 'off'


# 12
def test_own_mail_never_shown():
    _o, _d, client, _p = _run([{'missing': []}])
    assert client.prompts
    assert 'digest@dailynest.io' not in client.prompts[0]
    assert 'Picture day is November 12 in your briefing' not in client.prompts[0]
    assert 'Fieldston news' in client.prompts[0]


# 13
def test_note_examples_dedupes_and_counts():
    def row(email, err=None):
        d = {'mode': 'shadow', 'error': err, 'items': [] if err else [
            {'title': 'Picture day', 'date': '2026-11-12', 'urgent': False,
             'quote': 'q', 'gmail_id': 'g1', 'subject': 's', 'added': False}]}
        return {'user_id': 'u1', 'user_email': email, 'detail': json.dumps(d)}
    db = FakeDb(events=[row('A@x.com'), row('a@x.com'), row('b@x.com', 'boom')])
    res = mic.note_examples(db, datetime.date(2026, 11, 11))
    assert res['checked'] == 2 and res['could_not_check'] == 1
    assert len(res['items']) == 1
    assert res['items'][0]['title'] == 'Picture day'
    assert mic.note_examples(object(), datetime.date(2026, 11, 11)) == {
        'checked': 0, 'could_not_check': 0, 'items': []}


# 14
def test_wiring_in_oneshot_digest():
    src = open(os.path.join(ROOT, 'oneshot_digest.py'), encoding='utf-8').read()
    start = src.index("# The second read of a family's opening letters (founder")
    mid = src.index('import missed_item_check as _missed', start)
    refold = src.index('refold_letter_rows(', mid)
    assert start < mid < refold
    guard = src[src.rindex('if (persist', start, mid):mid]
    assert 'not strict_shadow' in guard and 'not emails_injected' in guard
    assert src.index('[second-read] skipped (fail-open)', start) < mid


# Review additions (2026-11-10).

def test_school_name_alone_is_not_the_same_item():
    """Two things on one day at the same school are two things. The first
    cut treated "Fieldston: picture day" and "Fieldston book fair" as one
    because they shared the school's name, which would hide a real miss."""
    parsed = {'events': [{'title': 'Fieldston: picture day',
                          'date': '2026-11-13', 'child': 'Lucie'}],
              'action_items': []}
    quote = 'the book fair runs Friday, November 13 in the gym'
    out, _db, _c, _p = _run([{'missing': [_item(
        title='Fieldston book fair', date='2026-11-13',
        source_quote=quote)]}], parsed=parsed)
    assert [i['title'] for i in out['proven']] == ['Fieldston book fair']


def test_same_item_in_other_words_is_still_refused():
    parsed = {'events': [{'title': 'Fieldston: Picture Day',
                          'date': '2026-11-12', 'child': 'Lucie'}],
              'action_items': []}
    out, _db, _c, _p = _run([{'missing': [_item(
        title='Fall picture day at Fieldston')]}], parsed=parsed)
    assert out['proven'] == []
    assert out['refused'][0]['why'] == 'already in the letter'


def test_added_row_is_counted_as_filled_in_not_as_a_moved_date(monkeypatch):
    import letter_change_alarm
    monkeypatch.setattr(od, 'finalize_one_brain_letter',
                        lambda parsed, children, today_iso=None: parsed)
    seen = []
    monkeypatch.setattr(
        letter_change_alarm, 'record',
        lambda db, uid, email, changer, mode, changes, live=True:
        seen.extend(changes))
    _run([{'missing': [_item()]}], mode='act')
    assert seen and letter_change_alarm._bucket(seen[0]) == 'filled'


def test_initials_before_the_colon_do_not_make_two_things_one():
    """"ECFS" is not on file as the school's name, so it has to be set
    aside by shape: the part before the colon, and any ALL-CAPS token."""
    parsed = {'events': [{'title': 'ECFS: Picture Day', 'date': '2026-11-13'}],
              'action_items': []}
    quote = 'the book fair runs Friday, November 13 in the gym'
    out, _db, _c, _p = _run([{'missing': [_item(
        title='ECFS book fair', date='2026-11-13', source_quote=quote)]}],
        parsed=parsed)
    assert [i['title'] for i in out['proven']] == ['ECFS book fair']


class ClaimDb(FakeDb):
    """FakeDb with the real claim rule: True when absent or different."""

    def __init__(self):
        super().__init__()
        self.state = {}

    def claim_app_state(self, key, value):
        if self.state.get(key) == value:
            return False
        self.state[key] = value
        return True


def test_watching_the_same_emails_twice_in_a_day_asks_once():
    db = ClaimDb()
    _out, _db, first, _p = _run([{'missing': []}], db=db)
    out, _db, second, _p = _run([{'missing': []}], db=db)
    assert first.calls == 1 and second.calls == 0
    assert out.get('skipped')
    assert len(db.events) == 1          # the repeat writes no second record


def test_a_new_email_is_checked_again_the_same_day():
    db = ClaimDb()
    _run([{'missing': []}], db=db)
    more = _emails() + [{'gmail_id': 'g9', 'subject': 'Field trip',
                         'date': '2026-11-10', 'sender': 'teacher@fieldston.org',
                         'body': 'The field trip is Friday, November 13.'}]
    _out, _db, client, _p = _run([{'missing': []}], db=db, emails=more)
    assert client.calls == 1


def test_acting_mode_never_skips_a_rebuild(monkeypatch):
    monkeypatch.setattr(od, 'finalize_one_brain_letter',
                        lambda parsed, children, today_iso=None: parsed)
    db = ClaimDb()
    _run([{'missing': [_item()]}], db=db, mode='act')
    _out, _db, client, parsed = _run([{'missing': [_item()]}], db=db, mode='act')
    assert client.calls == 1
    assert any(r.get(mic.ADDED_MARK) for r in parsed['events'])
