"""The independent second reader for the fact-copy shadow path (PR 689,
review round 4). Canned answers and a fake client only: no model call."""
from datetime import date
from types import SimpleNamespace

import pytest

import fact_copy as fc
import fact_reader as fr

UID = 'u-reader'
MON = 'Mon, 19 Oct 2026 08:00:00 -0400'


def _email(gid, body, sent=MON):
    return {'gmail_id': gid, 'date': sent, 'sender': 'Coach <c@x.example>',
            'subject': 'Note', 'body': body}


def _f(role, src, quote, **kw):
    d = {'role': role, 'source': src, 'quote': quote}
    d.update(kw)
    return d


def _build(rows, emails, reader, day='2026-10-20', kids=None):
    return fc.build_letter({'rows': rows}, emails, kids or [], UID,
                           'America/New_York', day, reader=reader)


PRACTICE = _email('p', 'Hi,\n\nSoccer practice is Tuesday, October 27 at 4:00 p.m. at Miller Field.\n\nCoach')


def _practice_row():
    return {'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'p', 'Soccer practice is Tuesday, October 27 at 4:00 p.m.',
           value='2026-10-27', time_value='4:00 PM'),
        _f('place', 'p', 'Miller Field')]}


def test_agreement_keeps_every_fact():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    row = _build([_practice_row()], [PRACTICE], fr.canned_reader([reply]))['events'][0]
    assert (row['date'], row['time'], row['location']) == ('2026-10-27', '4:00 PM', 'Miller Field')
    assert not row.get('_reader_note')


def test_a_quote_not_in_the_email_agrees_with_nothing():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, Oct 27th', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    row = _build([_practice_row()], [PRACTICE], fr.canned_reader([reply]))['events'][0]
    assert row['date'] == '' and row['time'] == '4:00 PM'


def test_the_reader_never_fills_a_blank():
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open',
             'facts': [_f('item', 'p', 'Soccer practice')]}]
    reply = {'status': 'open', 'date': '2026-10-27', 'quotes': {'date': 'Tuesday, October 27'}}
    row = _build(rows, [PRACTICE], fr.canned_reader([reply]))['events'][0]
    assert row['date'] == ''


def test_a_failed_reader_blanks_and_keeps_the_row():
    def broken(req):
        raise RuntimeError('down')
    parsed = _build([_practice_row()], [PRACTICE], broken)
    row = parsed['events'][0]
    assert row['title'] == 'Soccer practice'
    assert (row['date'], row['time'], row['location']) == ('', '', '')
    assert parsed['_fact_copy_counts']['reader_failed_calls'] == 1


def test_a_cancel_the_reader_sees_is_a_note_never_hidden():
    reply = {'status': 'cancelled', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'status': 'Soccer practice', 'date': 'Tuesday, October 27',
                        'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    parsed = _build([_practice_row()], [PRACTICE], fr.canned_reader([reply]))
    row = parsed['events'][0]
    assert 'check: may be cancelled' in row['description']
    assert not parsed['_fact_copy_history']


def test_a_copied_cancel_the_reader_does_not_see_is_not_printed():
    em = _email('c', 'Hi,\n\nSoccer practice on Tuesday, October 27 is cancelled.\n\nCoach')
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'cancelled', 'facts': [
        _f('event_day', 'c', 'Soccer practice on Tuesday, October 27 is cancelled', value='2026-10-27'),
        _f('status', 'c', 'is cancelled')]}]
    without = _build(rows, [em], None)['events'][0]
    assert without['title'].endswith(': canceled')
    reply = {'status': 'open', 'date': '2026-10-27', 'quotes': {'date': 'Tuesday, October 27'}}
    row = _build(rows, [em], fr.canned_reader([reply]))['events'][0]
    assert row['title'] == 'Soccer practice' and 'check: may be cancelled' in row['description']


def test_a_zone_the_reader_reads_differently_blanks_the_clock():
    em = _email('z', 'Hi,\n\nThe webinar is Tuesday, October 27 at 1:00 PM PT / 4:00 PM ET.\n\nMs. O')
    rows = [{'kind': 'event', 'label': 'Webinar', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'z', 'The webinar is Tuesday, October 27', value='2026-10-27'),
        _f('time', 'z', '4:00 PM', value='4:00 PM')]}]
    plain = _build(rows, [em], None)['events'][0]
    assert plain['time'] == '4:00 PM ET'
    wrong = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'zone': 'PT',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 PM', 'zone': 'PT'}}
    assert _build(rows, [em], fr.canned_reader([wrong]))['events'][0]['time'] == ''


def test_one_call_per_email_part():
    calls = []

    def counting(req):
        calls.append(req)
        return [None for _ in req['items']]
    em2 = _email('q', 'Hi,\n\nPiano is Wednesday, October 28.\n\nStudio')
    rows = [_practice_row(), {'kind': 'event', 'label': 'Piano', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'q', 'Piano is Wednesday, October 28', value='2026-10-28')]}, _practice_row()]
    _build(rows, [PRACTICE, em2], counting)
    assert len(calls) == 2 and sorted(len(c['items']) for c in calls) == [1, 2]
    assert calls[0]['sent'] == '2026-10-19'


def test_a_forwarded_part_is_read_with_its_own_send_day():
    body = ('FYI\n\nBegin forwarded message:\n\nFrom: Coach\nDate: October 15, 2026 at 9:00:00 AM EDT\n\n'
            'Team photos are this Friday.\n')
    seen = []

    def reader(req):
        seen.append(req)
        return [None]
    rows = [{'kind': 'event', 'label': 'Team photos', 'kid': '', 'status': 'open',
             'facts': [_f('event_day', 'f', 'Team photos are this Friday', value='2026-10-16')]}]
    _build(rows, [_email('f', body)], reader)
    assert seen[0]['sent'] == '2026-10-15' and 'FYI' not in seen[0]['section']


def test_the_presend_check_requires_the_reader_agreement():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    parsed = _build([_practice_row()], [PRACTICE], fr.canned_reader([reply]))
    fact = next(f for f in parsed['events'][0]['_facts'] if f['field'] == 'date')
    assert fr.reader_agrees(fact, '', None) is True
    assert fr.reader_agrees(dict(fact, reader_agreed=False), '', None) is False


def test_the_real_reader_refuses_the_writers_vendor(monkeypatch):
    import llm_client
    monkeypatch.setattr(llm_client, 'check_vendor_is_writer_vendor', lambda: True)
    with pytest.raises(RuntimeError):
        fr.make_reader()


def test_the_real_reader_records_its_cost(monkeypatch):
    import oneshot_digest as od
    text = ('{"items": [{"n": 0, "status": "open", "date": "2026-10-27", "start_time": "4:00 PM", '
            '"place": "Miller Field", "quotes": {"date": "Tuesday, October 27", '
            '"start_time": "4:00 p.m.", "place": "Miller Field"}}]}')
    resp = SimpleNamespace(content=[SimpleNamespace(type='text', text=text)],
                           usage=SimpleNamespace(input_tokens=2000, output_tokens=150))
    monkeypatch.setattr(od, '_messages_create', lambda client, **kw: resp)
    reader = fr.make_reader(client=object(), model='gpt-5.6-sol')
    parsed = _build([_practice_row()], [PRACTICE], reader)
    assert parsed['events'][0]['date'] == '2026-10-27'
    usage = parsed['_fact_copy_counts']['reader_usage']
    assert usage['calls'] == 1 and usage['input_tokens'] == 2000 and usage['usd'] > 0


def test_the_prompt_shows_only_the_part_and_its_day():
    req = {'section': 'Team photos are this Friday.', 'sent': '2026-10-15', 'subject': 'Photos',
           'kids': ['Maya'], 'items': [{'n': 0, 'kind': 'event', 'label': 'Team photos',
                                        'named_by': 'Team photos are this Friday'}]}
    p = fr.build_prompt(req)
    assert 'sent 2026-10-15' in p and 'Team photos are this Friday.' in p and 'No quote, no value' in p


def test_off_by_default():
    parsed = _build([_practice_row()], [PRACTICE], None)
    assert parsed['_fact_copy_reader'] == '' and 'reader_calls' not in parsed['_fact_copy_counts']


def test_render_differences_reports_a_merge():
    parsed = {'events': [{'title': 'Practice', 'date': '2026-10-19', 'time': '10:00 AM'},
                         {'title': 'Practice', 'date': '2026-10-19', 'location': 'Studio B'}],
              'action_items': []}
    import letter_standard
    orig = letter_standard.parse
    try:
        letter_standard.parse = lambda html, **kw: {'rows': [{'title': 'Practice', 'date': '2026-10-19',
                                                              'time': '10:00 AM', 'kids': []}]}
        diffs = fc.render_differences(parsed, '<html/>', '2026-10-20')
    finally:
        letter_standard.parse = orig
    assert sum('merged' in d['what'] for d in diffs) == 2


def test_section_for_picks_the_part():
    src = {'text': 'aaa\nbbb\nccc', 'sent': date(2026, 10, 19),
           'sections': [(0, date(2026, 10, 19)), (4, date(2026, 10, 15))]}
    assert fr.section_for(src, 5) == (4, 11, date(2026, 10, 15))
    assert fr.section_for(src, 1) == (0, 4, date(2026, 10, 19))
