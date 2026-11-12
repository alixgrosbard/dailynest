"""The second read of a family's opening letters looks for what Alix
corrected on Emily Arsenault's first letter (2026-09-09): details left
out, the first two rows being the same thing, date and time repeated.
It adds and folds with proof; it never removes for any other reason."""
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import first_letter_read as flr  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = '2026-09-09'
KIDS = [{'name': 'August', 'school': 'Keewaydin Elementary', 'grade': '1st'}]


def _emails():
    return [
        {'gmail_id': 'g1', 'subject': 'Pack 38 Open House',
         'sender': 'pack38@scouts.org', 'date': '2026-09-05',
         'body': 'Pack 38 Open House is Thursday, September 18 at 6:00 PM at '
                 'Bethel Lutheran. Bring a folding chair. Uniforms optional.'},
        {'gmail_id': 'g2', 'subject': 'Keewaydin: picture day',
         'sender': 'office@keewaydin.mpls.k12.mn.us', 'date': '2026-09-06',
         'body': "Picture day for all students is Friday, September 26. "
                 "Order forms go home with your child next week."},
        {'gmail_id': 'g3', 'subject': 'Mpls Kids invoice for June',
         'sender': 'minneapolis@arux.app', 'date': '2026-06-02',
         'body': 'Your invoice for June is ready. Amount due $120.'},
    ]


def _letter():
    return {
        'events': [
            {'title': 'Pack 38 Open House at Bethel', 'date': '2026-09-18',
             'time': '6:00 PM', 'child': 'August', 'location': '',
             'description': 'Thursday, September 18 at 6:00 PM.'},
            {'title': 'MPRB Youth Soccer 8U: last day', 'date': '2026-10-04',
             'child': 'August'},
        ],
        'action_items': [
            {'task': 'Attend the Pack 38 open house', 'deadline': '2026-09-18',
             'child': 'August'},
            {'task': 'Pay the Mpls Kids September invoice', 'deadline': '2026-09-15',
             'child': 'August'},
        ],
    }


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        body = self.replies.pop(0) if self.replies else {}
        if isinstance(body, Exception):
            raise body
        return types.SimpleNamespace(
            content=[types.SimpleNamespace(text=json.dumps(body))])


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv('FIRST_LETTERS_SECOND_READ', raising=False)
    monkeypatch.delenv('ONE_BRAIN_WHEN_ECHO_STRIP', raising=False)


def _run(reply, letter=None, notes=None, **kw):
    client = FakeClient([reply])
    sent = []
    parsed = flr.second_read(
        None, letter or _letter(), _emails(), KIDS, TODAY, user_id='u1',
        user_email='emily@example.com', client=client, model='reader-x',
        claim=1, notify=lambda s, b: sent.append((s, b)), **kw)
    return parsed, client, sent


def test_a_missing_item_with_proof_is_added_with_its_source():
    parsed, client, sent = _run({'additions': [{
        'kind': 'event', 'title': 'Keewaydin: picture day', 'date': '2026-09-26',
        'time': '', 'location': '', 'description': 'Order forms come home next week',
        'child': 'August', 'source_email_num': 2,
        'source_quote': 'Picture day for all students is Friday'}]})
    titles = [e['title'] for e in parsed['events']]
    assert 'Keewaydin: picture day' in titles
    added = [e for e in parsed['events'] if e['title'] == 'Keewaydin: picture day'][0]
    assert added['gmail_id'] == 'g2' and added[flr.ADDED_MARK] is True
    assert added['child'] == 'August'
    assert parsed['_second_read']['added'] == 1
    assert 'added 1' in sent[0][0]
    assert 'Keewaydin: picture day' in sent[0][1]


def test_a_quote_that_is_not_in_the_email_is_refused():
    parsed, _, sent = _run({'additions': [{
        'kind': 'event', 'title': 'Keewaydin: picture day', 'date': '2026-09-26',
        'source_email_num': 2, 'source_quote': 'Picture day is cancelled forever'}]})
    assert all(e['title'] != 'Keewaydin: picture day' for e in parsed['events'])
    assert parsed['_second_read']['refused'] == 1
    assert 'refused' in sent[0][1].lower()


def test_something_that_already_happened_is_not_missing():
    parsed, _, _ = _run({'additions': [{
        'kind': 'action', 'title': 'Pay the June invoice', 'date': '2026-06-15',
        'source_email_num': 3, 'source_quote': 'Your invoice for June is ready'}]})
    assert all('June' not in a['task'] for a in parsed['action_items'])


def test_a_row_already_in_the_letter_is_not_added_twice():
    parsed, _, _ = _run({'additions': [{
        'kind': 'event', 'title': 'Pack 38 Open House at Bethel', 'date': '2026-09-18',
        'source_email_num': 1, 'source_quote': 'Pack 38 Open House is Thursday'}]})
    assert sum(1 for e in parsed['events']
               if e['title'] == 'Pack 38 Open House at Bethel') == 1


def test_a_stated_detail_is_filled_in_and_never_repeats_the_header():
    parsed, _, _ = _run({'details': [
        {'row': 'E1', 'detail': 'Bring a folding chair',
         'source_email_num': 1, 'source_quote': 'Bring a folding chair'},
        {'row': 'E1', 'detail': 'Thursday, September 18 at 6:00 PM',
         'source_email_num': 1, 'source_quote': 'Thursday, September 18 at 6:00 PM'},
    ]})
    desc = parsed['events'][0]['description']
    assert 'Bring a folding chair' in desc
    assert desc.count('September 18') <= 1
    assert parsed['_second_read']['details'] == 1


def test_an_unproven_detail_is_ignored():
    parsed, _, _ = _run({'details': [
        {'row': 'E2', 'detail': 'Wear cleats', 'source_email_num': 1,
         'source_quote': 'wear your cleats please'}]})
    assert 'Wear cleats' not in str(parsed['events'][1].get('description') or '')


def test_twins_fold_to_the_hidden_footer_and_the_fuller_row_stays():
    parsed, _, sent = _run({'twins': [{'keep': 'E1', 'drop': 'A1'}]})
    dropped = parsed['action_items'][0]
    assert dropped['_check_hidden'] == flr.TWIN_REASON
    assert parsed['events'][0].get('_check_hidden') is None
    assert any(h['title'] == 'Attend the Pack 38 open house'
               for h in parsed['_one_brain_hidden'])
    assert 'folded 1' in sent[0][0]


def test_two_dates_or_two_kids_are_never_twins():
    letter = _letter()
    letter['action_items'][0]['deadline'] = '2026-09-25'
    parsed, _, _ = _run({'twins': [{'keep': 'E1', 'drop': 'A1'}]}, letter=letter)
    assert parsed['action_items'][0].get('_check_hidden') is None
    letter = _letter()
    letter['action_items'][0]['child'] = 'Molly'
    parsed, _, _ = _run({'twins': [{'keep': 'E1', 'drop': 'A1'}]}, letter=letter)
    assert parsed['action_items'][0].get('_check_hidden') is None


def test_the_read_never_removes_for_any_other_reason():
    """A reply shaped like a hide verdict does nothing."""
    parsed, _, _ = _run({'hides': [{'row': 'E2', 'reason': 'junk'}],
                         'flags': [{'title': 'MPRB Youth Soccer 8U: last day'}]})
    assert all(not r.get('_check_hidden') for r in parsed['events'])
    assert len(parsed['events']) == 2 and len(parsed['action_items']) == 2


def test_an_established_family_is_not_read(monkeypatch):
    import oneshot_digest as od
    monkeypatch.setattr(od, '_claim_opening_letter', lambda db, u, e: None)
    client = FakeClient([{'additions': []}])
    letter = _letter()
    out = flr.second_read(None, letter, _emails(), KIDS, TODAY, client=client,
                          model='m')
    assert out is letter and client.prompts == [] and '_second_read' not in out


def test_the_kill_switch_skips_it(monkeypatch):
    monkeypatch.setenv('FIRST_LETTERS_SECOND_READ', '0')
    client = FakeClient([{'additions': []}])
    out = flr.second_read(None, _letter(), _emails(), KIDS, TODAY, client=client,
                          model='m', claim=1)
    assert client.prompts == [] and '_second_read' not in out


def test_a_dead_reader_leaves_the_letter_exactly_as_written():
    letter = _letter()
    before = json.dumps(letter, sort_keys=True)
    client = FakeClient([RuntimeError('reader down')])
    out = flr.second_read(None, letter, _emails(), KIDS, TODAY, client=client,
                          model='m', claim=1, notify=lambda s, b: None)
    assert json.dumps({k: v for k, v in out.items() if k != '_second_read'},
                      sort_keys=True) == before


def test_a_clean_read_still_reports_to_the_founder():
    parsed, _, sent = _run({'additions': [], 'details': [], 'twins': []})
    assert len(sent) == 1 and 'found nothing missing' in sent[0][0]


def test_the_reader_sees_the_letter_and_the_kids_and_the_emails():
    _, client, _ = _run({'additions': []})
    p = client.prompts[0]
    assert 'August' in p and 'Keewaydin Elementary' in p
    assert 'E1 EVENT' in p and 'A1 ACTION' in p
    assert '--- EMAIL 1 ---' in p and 'Pack 38 Open House' in p
    assert 'in August' in p               # the month-vs-kid caution


def test_many_emails_are_ranked_and_capped():
    emails = [{'gmail_id': str(i), 'subject': 'noise', 'body': 'x',
               'date': '2026-06-01'} for i in range(300)]
    emails[250] = {'gmail_id': 'k', 'subject': "August's teacher",
                   'body': 'Keewaydin', 'date': '2026-06-01'}
    ranked = flr.rank_emails(emails, KIDS)
    assert len(ranked) == flr.MAX_EMAILS
    assert any(e['gmail_id'] == 'k' for e in ranked)


def test_it_is_wired_before_the_one_brain_letter_is_saved():
    src = open(os.path.join(ROOT, 'oneshot_digest.py'), encoding='utf-8').read()
    hook = src.index('from first_letter_read import second_read')
    finalize = src.rindex('parsed = finalize_one_brain_letter(', 0, hook)
    persist = src.index('parsed = persist_one_brain_letter(', hook)
    assert finalize < hook < persist
    assert 'if first_double_check and persist:' in src[finalize:hook]


def test_the_switch_is_registered():
    src = open(os.path.join(ROOT, 'web_server.py'), encoding='utf-8').read()
    assert "('FIRST_LETTERS_SECOND_READ', 'killsw', None)" in src


# ---- _already_in_letter must call are_duplicates(row, probe, kind) ----

def _dup_letter():
    return {
        'events': [{'title': 'Greenwich Pediatric Dental: Oliver',
                    'date': '2026-11-12'}],
        'action_items': [{'task': 'Return the signed permission slip',
                          'deadline': '2026-11-12'}],
    }


def test_already_in_letter_sees_a_reworded_event():
    assert flr._already_in_letter(
        _dup_letter(), 'event',
        "Greenwich Pediatric Dental: Oliver's appointment", '2026-11-12')


def test_already_in_letter_sees_a_reworded_todo():
    assert flr._already_in_letter(
        _dup_letter(), 'action',
        'Return signed permission slip to teacher', '2026-11-12')


def test_already_in_letter_ignores_a_different_fact_same_day():
    assert not flr._already_in_letter(
        _dup_letter(), 'event', 'Science Fair', '2026-11-12')
    assert not flr._already_in_letter(
        _dup_letter(), 'action', 'Order yearbook', '2026-11-12')
