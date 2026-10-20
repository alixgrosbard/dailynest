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
PRACTICE_WHAT = 'Soccer practice is Tuesday, October 27 at 4:00 p.m. at Miller Field'


def _ent(what=PRACTICE_WHAT, **reply):
    """One entry of the reader's own inventory (pass 1)."""
    e = dict(reply)
    e.setdefault('kind', 'event')
    e.setdefault('item', 'Soccer practice')      # round 9: the reader names the item
    e['what'] = what
    e['quotes'] = dict(reply.get('quotes') or {}, what=what)
    return e


def _inv(*entries):
    return fr.canned_reader({'inventory': list(entries)})


def _reads(*replies):
    """A test reader whose inventory names the email's one body sentence."""
    def _r(req):
        lines = [ln.strip() for ln in req['section'].split('\n') if ln.strip()]
        body = (lines[1] if len(lines) > 1 else lines[0]).rstrip('.')
        return {'inventory': [_ent(body, **rep) for rep in replies]}
    return _r


def _practice_row():
    return {'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'p', 'Soccer practice is Tuesday, October 27 at 4:00 p.m.',
           value='2026-10-27', time_value='4:00 PM'),
        _f('place', 'p', 'Miller Field')]}


def test_agreement_keeps_every_fact():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    row = _build([_practice_row()], [PRACTICE], _inv(_ent(**reply)))['events'][0]
    assert (row['date'], row['time'], row['location']) == ('2026-10-27', '4:00 PM', 'Miller Field')
    assert not row.get('_reader_note')


def test_a_quote_not_in_the_email_agrees_with_nothing():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, Oct 27th', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    row = _build([_practice_row()], [PRACTICE], _inv(_ent(**reply)))['events'][0]
    assert row['date'] == '' and row['time'] == '4:00 PM'


def test_the_reader_never_fills_a_blank():
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open',
             'facts': [_f('item', 'p', 'Soccer practice')]}]
    reply = {'status': 'open', 'date': '2026-10-27', 'quotes': {'date': 'Tuesday, October 27'}}
    row = _build(rows, [PRACTICE], _reads(reply))['events'][0]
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
    parsed = _build([_practice_row()], [PRACTICE], _inv(_ent(**reply)))
    row = parsed['events'][0]
    assert 'check: may be cancelled' in row['description']
    assert not parsed['_fact_copy_history']


def test_a_copied_cancel_the_reader_does_not_see_is_not_printed():
    em = _email('c', 'Hi,\n\nSoccer practice on Tuesday, October 27 is cancelled.\n\nCoach')
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'cancelled', 'facts': [
        _f('event_day', 'c', 'Soccer practice on Tuesday, October 27 is cancelled', value='2026-10-27'),
        _f('status', 'c', 'is cancelled')]}]
    # Round 5 (B1): with no reader the copied cancel is not printed either.
    without = _build(rows, [em], None)['events'][0]
    assert without['title'] == 'Soccer practice' and 'check: may be cancelled' in without['description']
    reply = {'status': 'open', 'date': '2026-10-27', 'quotes': {'date': 'Tuesday, October 27'}}
    row = _build(rows, [em], _reads(reply))['events'][0]
    assert row['title'] == 'Soccer practice' and 'check: may be cancelled' in row['description']


def test_a_zone_the_reader_reads_differently_blanks_the_clock():
    em = _email('z', 'Hi,\n\nThe webinar is Tuesday, October 27 at 1:00 PM PT / 4:00 PM ET.\n\nMs. O')
    rows = [{'kind': 'event', 'label': 'Webinar', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'z', 'The webinar is Tuesday, October 27', value='2026-10-27'),
        _f('time', 'z', '4:00 PM', value='4:00 PM')]}]
    # Round 9: a clock whose quote does not name the item needs the reader.
    assert _build(rows, [em], None)['events'][0]['time'] == ''
    right = {'item': 'Webinar', 'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'zone': 'ET',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 PM', 'zone': '4:00 PM ET'}}
    assert _build(rows, [em], _reads(right))['events'][0]['time'] == '4:00 PM ET'
    wrong = {'item': 'Webinar', 'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'zone': 'PT',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 PM', 'zone': 'PT'}}
    assert _build(rows, [em], _reads(wrong))['events'][0]['time'] == ''


def test_one_call_per_email_part():
    calls = []

    def counting(req):
        calls.append(req)
        return {'inventory': []}
    em2 = _email('q', 'Hi,\n\nPiano is Wednesday, October 28.\n\nStudio')
    rows = [_practice_row(), {'kind': 'event', 'label': 'Piano', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'q', 'Piano is Wednesday, October 28', value='2026-10-28')]}, _practice_row()]
    _build(rows, [PRACTICE, em2], counting)
    assert len(calls) == 2 and all('items' not in c for c in calls)
    assert calls[0]['sent'] == '2026-10-19'


def test_a_forwarded_part_is_read_with_its_own_send_day():
    body = ('FYI\n\nBegin forwarded message:\n\nFrom: Coach\nDate: October 15, 2026 at 9:00:00 AM EDT\n\n'
            'Team photos are this Friday.\n')
    seen = []

    def reader(req):
        seen.append(req)
        return {'inventory': []}
    rows = [{'kind': 'event', 'label': 'Team photos', 'kid': '', 'status': 'open',
             'facts': [_f('event_day', 'f', 'Team photos are this Friday', value='2026-10-16')]}]
    _build(rows, [_email('f', body)], reader)
    # Round 6: the reader reads the whole message, each part with its own day.
    assert seen[0]['parts'][1]['sent'] == '2026-10-15' and 'FYI' in seen[0]['section']


def test_the_presend_check_requires_the_reader_agreement():
    reply = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
             'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}
    parsed = _build([_practice_row()], [PRACTICE], _inv(_ent(**reply)))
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
    import json as _json
    text = _json.dumps({'inventory': [_ent(**GOOD0)], 'matches': [{'row': 0, 'entry': 0}]})
    resp = SimpleNamespace(content=[SimpleNamespace(type='text', text=text)],
                           usage=SimpleNamespace(input_tokens=2000, output_tokens=150))
    monkeypatch.setattr(od, '_messages_create', lambda client, **kw: resp)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    reader = fr.make_reader(client=object(), model='gpt-5.6-sol', writer_model='grok-4.6')
    parsed = _build([_practice_row()], [PRACTICE], reader)
    assert parsed['events'][0]['date'] == '2026-10-27'
    usage = parsed['_fact_copy_counts']['reader_usage']
    # Two calls: the blind inventory, then the match.
    assert usage['calls'] == 2 and usage['input_tokens'] == 4000 and usage['usd'] > 0
    assert parsed['_fact_copy_counts']['reader_match_calls'] == 1


GOOD0 = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
         'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}


def test_the_prompt_shows_only_the_part_and_its_day():
    req = {'section': 'Team photos are this Friday.', 'sent': '2026-10-15', 'subject': 'Photos',
           'kids': ['Maya']}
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


# --------------------------------------------- review round 5 (PR 689, Oct 20)

GOOD = {'status': 'open', 'date': '2026-10-27', 'start_time': '4:00 PM', 'place': 'Miller Field',
        'quotes': {'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Miller Field'}}


def test_r5_the_reader_is_blind_to_the_writers_rows():
    seen = []

    def reader(req):
        seen.append(req)
        return {'inventory': [_ent(**GOOD)]}
    _build([_practice_row()], [PRACTICE], reader)
    assert set(seen[0]) == {'section', 'sent', 'parts', 'subject', 'kids'}
    assert 'Soccer practice' not in fr.build_prompt(dict(seen[0], section='')).split('EMAIL PART')[0]


@pytest.mark.parametrize('reply', [42, 'nope', {'items': 'x'}, None])
def test_r5_a_non_list_answer_agrees_with_nothing(reply):
    parsed = _build([_practice_row()], [PRACTICE], lambda req: reply)
    row = parsed['events'][0]
    assert (row['date'], row['time'], row['location']) == ('', '', '')
    assert 'check:' not in (row.get('description') or '')


@pytest.mark.parametrize('reply', [{}, {'status': 'banana'}, {'status': 'cancelled', 'quotes': {}}])
def test_r5_an_empty_or_unverifiable_answer_is_no_check_line(reply):
    row = _build([_practice_row()], [PRACTICE], _reads(reply))['events'][0]
    assert 'check:' not in (row.get('description') or '')


def test_r5_a_quote_must_contain_the_value():
    bad = dict(GOOD, quotes={'date': 'Tuesday, October 27', 'start_time': '4:00 p.m.', 'place': 'Coach'})
    row = _build([_practice_row()], [PRACTICE], _reads(bad))['events'][0]
    assert row['location'] == '' and row['date'] == '2026-10-27'
    bad = dict(GOOD, quotes={'date': 'a', 'start_time': '4:00 p.m.', 'place': 'Miller Field'})
    assert _build([_practice_row()], [PRACTICE], _reads(bad))['events'][0]['date'] == ''
    bad = dict(GOOD, quotes={'date': 'Tuesday, October 27', 'start_time': 'Soccer', 'place': 'Miller Field'})
    assert _build([_practice_row()], [PRACTICE], _reads(bad))['events'][0]['time'] == ''


def test_r5_place_must_match_exactly():
    em = _email('r', 'Hi,\n\nChess is Tuesday, October 27 in Room 12.\n\nClub')
    rows = [{'kind': 'event', 'label': 'Chess', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'r', 'Chess is Tuesday, October 27 in Room 12', value='2026-10-27'),
        _f('place', 'r', 'Room 12')]}]
    rep = {'item': 'Chess', 'status': 'open', 'date': '2026-10-27', 'place': 'Room 1',
           'quotes': {'date': 'Tuesday, October 27', 'place': 'Room 1'}}
    assert _build(rows, [em], _reads(rep))['events'][0]['location'] == ''
    rep = dict(rep, place='Room 12', quotes={'date': 'Tuesday, October 27', 'place': 'Room 12'})
    assert _build(rows, [em], _reads(rep))['events'][0]['location'] == 'Room 12'


def test_r5_an_entry_whose_words_are_not_in_the_email_is_dropped():
    bad = dict(_ent(**GOOD), quotes=dict(GOOD['quotes'], what='Soccer practice is Wednesday'))
    row = _build([_practice_row()], [PRACTICE], _inv(bad))['events'][0]
    assert (row['date'], row['time'], row['location']) == ('', '', '')


def test_r5_the_vendor_check_uses_the_writers_actual_model():
    with pytest.raises(RuntimeError):
        fr.make_reader(client=object(), model='gpt-5.6-sol', writer_model='gpt-5.6-sol')
    with pytest.raises(RuntimeError):
        fr.make_reader(client=object(), model='claude-sonnet-4-6', writer_model='claude-opus-4-7')
    with pytest.raises(RuntimeError):
        fr.make_reader(client=object(), model='mystery-model', writer_model='grok-4.6')
    assert callable(fr.make_reader(client=object(), model='gpt-5.6-sol', writer_model='grok-4.6'))


def test_r5_a_reply_with_no_usage_is_unpriced_not_free(monkeypatch):
    import oneshot_digest as od
    resp = SimpleNamespace(content=[SimpleNamespace(type='text', text='{"items": []}')], usage=None)
    monkeypatch.setattr(od, '_messages_create', lambda client, **kw: resp)
    logged = []
    monkeypatch.setattr(od, '_log_oneshot_call', lambda resp, caller, model, uid: logged.append(caller))
    reader = fr.make_reader(client=object(), model='gpt-5.6-sol', writer_model='grok-4.6')
    _build([_practice_row()], [PRACTICE], reader)
    assert reader.usage['priced'] is False and reader.usage['usd'] is None
    assert logged == ['fact_reader']


def test_r5_a_per_letter_call_cap(monkeypatch):
    calls = []

    def reader(req):
        calls.append(1)
        return [GOOD for _ in req['items']]
    reader.max_calls = 1
    emails = [PRACTICE, _email('q', 'Hi,\n\nPiano is Wednesday, October 28.\n\nStudio')]
    rows = [_practice_row(), {'kind': 'event', 'label': 'Piano', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'q', 'Piano is Wednesday, October 28', value='2026-10-28')]}]
    parsed = _build(rows, emails, reader)
    assert len(calls) == 1 and parsed['_fact_copy_counts']['reader_skipped_parts'] == 1
    assert parsed['events'][1]['date'] == ''


def test_r5_the_send_window_is_checked_before_every_call():
    calls = []

    def reader(req):
        calls.append(1)
        return [GOOD for _ in req['items']]
    reader.before_call = lambda: False
    parsed = _build([_practice_row()], [PRACTICE], reader)
    assert calls == [] and parsed['_fact_copy_counts']['reader_skipped_parts'] == 1


def test_r5_a_big_part_is_one_call():
    calls = []

    def reader(req):
        calls.append(1)
        return {'inventory': []}
    _build([_practice_row() for _ in range(12)], [PRACTICE], reader)
    assert calls == [1]


@pytest.mark.parametrize('body,day', [
    ('FYI\n\nFrom: Coach\nTo: Parents\nCc: Office\nSent: Thursday, October 15, 2026 9:00 AM\nSubject: x\n\nHi.', date(2026, 10, 15)),
    ('FYI\n\nVon: Coach\nGesendet: Donnerstag, 15. Oktober 2026 09:00\nAn: Eltern\n\nHallo.', None),
    ('FYI\n\nLe jeu. 15 oct. 2026 à 09:00, Coach a écrit :\n> Bonjour.', date(2026, 10, 15)),
])
def test_r5_more_forward_headers(body, day):
    src = fc.build_sources([_email('h', body)], UID, 'America/New_York')['h']
    assert len(src['sections']) == 2
    assert src['sections'][1][1] == day


def test_r5_a_body_date_after_the_outer_send_day_is_not_a_send_day():
    body = 'FYI\n\n---------- Forwarded message ---------\nFrom: Coach\nDate: Friday, October 30, 2026\n\nHi.'
    src = fc.build_sources([_email('d', body)], UID, 'America/New_York')['d']
    assert src['sections'][1][1] is None


@pytest.mark.parametrize('text,quote,zone', [
    ('Call at 4 p.m. Eastern (1 p.m. Pacific).', '4 p.m.', 'Eastern'),
    ('Call at 4 p.m. Eastern (1 p.m. Pacific).', '1 p.m.', 'Pacific'),
    ('Call at 4 pm eastern.', '4 pm', 'Eastern'),
    ('Call (4:00 PM Eastern).', '4:00 PM', 'Eastern'),
])
def test_r5_zone_variants(text, quote, zone):
    at = text.index(quote) + len(quote)
    assert fc.zone_for(text, 0, len(text), at=at) == zone


@pytest.mark.parametrize('text,quote', [
    ('Open house 9 a.m. – 3 p.m. on Friday, October 23.', '3 p.m.'),
    ('Open house from 9 to 3 p.m. on Friday, October 23.', '3 p.m.'),
    ('Pick up no later than 3 p.m. on Friday, October 23.', '3 p.m.'),
    ('The fair wraps up at 3 p.m. on Friday, October 23.', '3 p.m.'),
])
def test_r5_an_end_clock_quoted_alone_is_never_the_start(text, quote):
    em = _email('t', 'Hi,\n\n' + text + '\n\nPTO')
    rows = [{'kind': 'event', 'label': 'Open house fair', 'kid': '', 'status': 'open', 'facts': [
        _f('item', 't', text.rstrip('.')),
        _f('time', 't', quote, value='3:00 PM')]}]
    assert _build(rows, [em], None)['events'][0]['time'] == ''


def test_r5_amount_is_read_too():
    em = _email('a', 'Hi,\n\nThe field trip on Friday, October 23 costs $15.\n\nPTO')
    rows = [{'kind': 'event', 'label': 'Field trip', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'a', 'The field trip on Friday, October 23 costs $15', value='2026-10-23'),
        _f('amount', 'a', '$15', value='$15')]}]
    rep = {'status': 'open', 'date': '2026-10-23', 'amount': '$12',
           'quotes': {'date': 'Friday, October 23', 'amount': '$15'}}
    assert '$15' not in (_build(rows, [em], _reads(rep))['events'][0].get('description') or '')


def test_r5_a_canned_writer_with_no_model_gets_no_reader():
    import fact_copy_compare as fcc
    capture = {'format': 1, 'letter_day': '2026-10-20', 'emails': [PRACTICE]}
    res = fcc.run_family(capture, children=[], user_id=UID, tz_name='America/New_York',
                         family_label='f', delivered={'html': '', 'source': 'missing', 'why': 'x'},
                         writer_payload={'rows': [_practice_row()]}, with_reader=True)
    assert res['refused'] and 'writer' in res['reader_error']


def test_r5_the_page_shows_the_readers_calls_and_cost(monkeypatch):
    import fact_copy_compare as fcc
    import oneshot_digest as od
    text = __import__('json').dumps({'inventory': [_ent(**GOOD)]})
    resp = SimpleNamespace(content=[SimpleNamespace(type='text', text=text)],
                           usage=SimpleNamespace(input_tokens=2000, output_tokens=150))
    monkeypatch.setattr(od, '_messages_create', lambda client, **kw: resp)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    import llm_client
    monkeypatch.setattr(llm_client, 'make_check_client', lambda **kw: object())
    monkeypatch.setattr(od, 'deep_review_model', lambda fallback=None: 'gpt-5.6-sol')
    capture = {'format': 1, 'letter_day': '2026-10-20',
               'emails': [dict(PRACTICE, writer_text=PRACTICE['body'])]}
    res = fcc.run_family(capture, children=[], user_id=UID, tz_name='America/New_York',
                         family_label='f', delivered={'html': '', 'source': 'missing', 'why': 'x'},
                         writer_payload={'rows': [_practice_row()]}, with_reader=True,
                         writer_model='grok-4.6')
    assert res['report']['reader_calls'] == 1 and res['report']['reader_usage']['usd'] > 0
    assert '1 call(s)' in res['page'] and 'gpt-5.6-sol' in res['page']
    assert 'reader_calls=1' in fcc.log_summary(dict(res, handle='f'))


# ------------------------------------------ Astra's review (PR 689, Oct 20)

def test_astra_the_reader_is_shown_the_whole_part_never_cut():
    filler = 'Classroom news about rivers. ' * 600
    em = _email('l', 'Hi,\n\nSoccer practice is Tuesday, October 27.\n\n' + filler + '\n\nCorrection: practice is cancelled.')
    seen = []

    def reader(req):
        seen.append(req)
        return [None for _ in req['items']]
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'l', 'Soccer practice is Tuesday, October 27', value='2026-10-27')]}]
    _build(rows, [em], reader)
    assert 'Correction: practice is cancelled.' in seen[0]['section']


def test_astra_a_part_too_long_to_read_whole_is_refused_and_counted(monkeypatch):
    monkeypatch.setattr(fr, 'SECTION_MAX_CHARS', 200)
    calls = []
    em = _email('l2', 'Hi,\n\nSoccer practice is Tuesday, October 27.\n\n' + 'x ' * 300)
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'l2', 'Soccer practice is Tuesday, October 27', value='2026-10-27')]}]
    parsed = _build(rows, [em], lambda req: calls.append(1) or [GOOD])
    assert calls == [] and parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['reader_skip_reasons'] == ['email too long to read whole']


@pytest.mark.parametrize('label,quote,same', [
    ('Pay the chess fee', "Maya's chess registration is confirmed", False),
    ('Pay for the trip', 'We received your trip payment', True),
    ('RSVP for the gala', 'Thank you for your RSVP to the gala', True),
    ('RSVP for the gala', 'Thank you for your RSVP', False),
    ('Register for chess', 'Your chess registration is confirmed', True),
    ('Register for chess', 'Your registration is confirmed', False),
    ('Return the permission slip', 'Thank you for registering', False),
])
def test_astra_done_closes_only_the_same_obligation(label, quote, same):
    assert fr.same_obligation(label, quote) is same


def test_astra_presend_never_prints_text_no_fact_supports():
    em = _email('m', 'Hi,\n\nThe field trip on Friday, October 23 costs $15.\n\nPTO')
    rows = [{'kind': 'event', 'label': 'Field trip', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'm', 'The field trip on Friday, October 23 costs $15', value='2026-10-23'),
        _f('amount', 'm', '$15', value='$15')]}]
    parsed = _build(rows, [em], None)
    row = parsed['events'][0]
    row['description'] = '$150; required for everyone'
    src = fc.build_sources([em], UID, 'America/New_York')
    again = fc.presend_check(parsed, src, UID)
    assert again['events'][0]['description'] == ''
    assert again['_fact_copy_counts']['presend_description_rebuilt'] == 1


def test_astra_render_differences_sees_pm_turned_am():
    import letter_standard
    parsed = {'events': [{'title': 'Play', 'date': '2026-10-22', 'time': '6:30 PM'}], 'action_items': []}
    orig = letter_standard.parse
    try:
        letter_standard.parse = lambda html, **kw: {'rows': [{'title': 'Play', 'date': '2026-10-22',
                                                              'time': '6:30 AM', 'kids': []}]}
        diffs = fc.render_differences(parsed, '<html/>', '2026-10-20')
    finally:
        letter_standard.parse = orig
    assert any('clock printed 6:30 AM' in d['what'] for d in diffs)


def test_astra_the_reader_reports_what_the_writer_left_out():
    em = _email('inv', 'Hi,\n\nSoccer practice is Tuesday, October 27. Please return the photo form by Friday, October 23.\n\nCoach')
    reader = _inv(_ent('Soccer practice is Tuesday, October 27', **GOOD_SOCCER),
                  _ent('Please return the photo form by Friday, October 23', kind='todo', date='2026-10-23',
                       item='Photo form', quotes={'date': 'by Friday, October 23'}),
                  _ent('A made-up thing', kind='event', item='A made-up thing'))
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'inv', 'Soccer practice is Tuesday, October 27', value='2026-10-27')]}]
    parsed = _build(rows, [em], reader)
    assert parsed['events'][0]['date'] == '2026-10-27'
    left = parsed['_reader_left_out']
    assert [x['kind'] for x in left] == ['todo'] and left[0]['date'] == '2026-10-23'
    assert parsed['_fact_copy_counts']['reader_left_out'] == 1
    assert len(parsed['action_items']) == 0      # reported, never added


GOOD_SOCCER = {'status': 'open', 'date': '2026-10-27', 'quotes': {'date': 'Tuesday, October 27'}}


def test_astra_the_prompt_asks_for_its_own_inventory_first():
    req = {'section': 'x', 'sent': '2026-10-19', 'subject': 's', 'kids': [],
           'items': [{'n': 0, 'kind': 'event', 'label': 'Soccer practice'}]}
    p = fr.build_prompt(req)
    assert '"inventory"' in p and 'every event and every obligation' in p.lower()
    assert 'Soccer practice' not in p


def test_astra_live_fixture_mode_calls_the_writer(monkeypatch):
    import letter_facts_eval as lfe
    import json as _json
    case = _json.load(open('tests/fixtures/letter_facts/cases.json'))
    c = next(x for x in case['cases'] if x['id'] == 'fact_copy_next_wednesday_counts_from_the_send_day')
    called = []

    def fake_writer(children, emails, letter_day, tz_name, family_user_id='', client=None, model=None):
        called.append(len(emails))
        return {'rows': c['fact_writer']['rows'], '_writer': {'model': 'grok-4.6'}}
    monkeypatch.setenv('LETTER_FACTS_LIVE_WRITER', '1')
    monkeypatch.setattr(fc, 'run_writer', fake_writer)
    lfe.run_case(c)
    assert called == [1]


# ------------------------------- identity first (Astra, 11:53pm ET, Oct 19)

PIC = 'Dear families,\n\nPicture day is Friday, October 23. The book fair is all week.\n\nOffice'


def test_identity_a_date_from_another_items_sentence_never_belongs_to_an_entry():
    text = PIC
    book = fr.verify_entries([{'what': 'The book fair is all week', 'kind': 'event', 'date': '2026-10-23',
                               'quotes': {'what': 'The book fair is all week',
                                          'date': 'Picture day is Friday, October 23'}}],
                             text, 0, len(text), date(2026, 10, 19))
    assert book[0]['date'] is None and 'date' in book[0]['_dropped']
    pic = fr.verify_entries([{'what': 'Picture day is Friday, October 23', 'kind': 'event', 'date': '2026-10-23',
                              'quotes': {'what': 'Picture day is Friday, October 23', 'date': 'Friday, October 23'}}],
                            text, 0, len(text), date(2026, 10, 19))
    assert pic[0]['date'] == '2026-10-23'


def test_identity_a_place_match_with_the_wrong_name_is_a_different_item():
    em = _email('pb', PIC)
    rows = [{'kind': 'event', 'label': 'Book fair', 'kid': '', 'status': 'open', 'facts': [
        _f('item', 'pb', 'Picture day is Friday, October 23'),
        _f('event_day', 'pb', 'Picture day is Friday, October 23', value='2026-10-23')]}]
    reader = _inv(_ent('Picture day is Friday, October 23', date='2026-10-23',
                       quotes={'date': 'Friday, October 23'}))
    parsed = _build(rows, [em], reader)
    assert parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['reader_no_matching_item'] == 1
    assert [x['what'] for x in parsed['_reader_left_out']] == ['Picture day is Friday, October 23']


def test_identity_a_correction_anywhere_in_the_part_that_names_the_item_belongs_to_it():
    text = ('Hi,\n\nThe fall fair is Saturday, October 31.\n\n' + 'News. ' * 50
            + '\n\nCorrection: the fall fair is cancelled.')
    e = fr.verify_entries([{'what': 'The fall fair is Saturday, October 31', 'kind': 'event',
                            'status': 'cancelled',
                            'quotes': {'what': 'The fall fair is Saturday, October 31',
                                       'status': 'Correction: the fall fair is cancelled'}}],
                          text, 0, len(text), date(2026, 10, 19))
    assert e[0]['status'] == 'cancelled'


# ---------------------------------------------- round 6 (PR 689, Oct 20)

def test_r6_two_calls_and_the_match_pick_must_be_placed_by_evidence():
    em = _email('m2', PIC)
    rows = [{'kind': 'event', 'label': 'Picture day', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'm2', 'Picture day is Friday, October 23', value='2026-10-23')]}]
    seen = []
    inventory = [_ent('Picture day is Friday, October 23', date='2026-10-23', item='Picture day',
                      quotes={'date': 'Friday, October 23'}),
                 _ent('The book fair is all week', item='Book fair')]

    def reader(req):
        seen.append(('inventory', set(req)))
        return {'inventory': inventory}

    def match_wrong(req):
        seen.append(('match', req['rows'][0]['label']))
        return {0: 1}      # pairs picture day with the book fair
    reader.match = match_wrong
    parsed = _build(rows, [em], reader)
    assert [k for k, _ in seen] == ['inventory', 'match']
    assert 'rows' not in seen[0][1] and 'items' not in seen[0][1]
    assert parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['reader_match_refused'] == 1

    def match_right(req):
        return {0: 0}
    reader.match = match_right
    assert _build(rows, [em], reader)['events'][0]['date'] == '2026-10-23'


def test_r6_every_email_in_the_window_is_read_even_the_ones_the_writer_skipped():
    skipped = _email('skip', 'Hi,\n\nPlease return the signed permission slip by Friday, October 23.\n\nMs. Ortiz')
    seen = []

    def reader(req):
        seen.append(req['section'])
        if 'permission slip' in req['section']:
            return {'inventory': [_ent('Please return the signed permission slip by Friday, October 23',
                                       kind='todo', date='2026-10-23', quotes={'date': 'by Friday, October 23'})]}
        return {'inventory': [_ent(**GOOD)]}
    parsed = _build([_practice_row()], [PRACTICE, skipped], reader)
    assert len(seen) == 2
    assert [x['kind'] for x in parsed['_reader_left_out']] == ['todo']


@pytest.mark.parametrize('label,quote,row_kids,same', [
    ('Farm trip payment', 'Your registration for the farm trip is confirmed', [], False),
    ("Pay Jack's field trip fee", "Lucie's field trip payment has been received", ['Jack'], False),
    ("Pay Jack's field trip fee", "Jack's field trip payment has been received", ['Jack'], True),
    ('Pay for the trip', 'We received your trip payment', [], True),
    ('RSVP for the gala', 'Thank you for your RSVP to the gala', [], True),
    ('Pay the zoo trip fee', 'We received your payment for art club', [], False),
    ('Return the permission slip', 'We received your RSVP for the gala', [], False),
    ('Pay the zoo trip fee', 'Your zoo trip fee has been refunded', [], False),
])
def test_r6_done_matches_the_kind_and_the_kid(label, quote, row_kids, same):
    assert fr.same_obligation(label, quote, row_kids, ['Jack', 'Lucie']) is same


def test_r6_the_title_is_rebuilt_before_send():
    em = _email('t6', 'Hi,\n\nPlease pay the trip fee by Friday, October 23.\n\nOffice')
    rows = [{'kind': 'todo', 'label': 'Pay trip fee', 'kid': '', 'status': 'open', 'facts': [
        _f('ask', 't6', 'Please pay the trip fee by Friday, October 23'),
        _f('deadline', 't6', 'Friday, October 23', value='2026-10-23')]}]
    parsed = _build(rows, [em], None)
    parsed['action_items'][0]['task'] = 'Pay trip fee (required for everyone, cash only)'
    again = fc.presend_check(parsed, fc.build_sources([em], UID, 'America/New_York'), UID)
    assert again['action_items'][0]['task'] == 'Pay trip fee'
    assert again['_fact_copy_counts']['presend_title_rebuilt'] == 1
    assert fc.framing_only('Pay trip fee (required for everyone, cash only)')[0] == 'Pay trip fee'


@pytest.mark.parametrize('copied,printed,differs', [
    ('1:00 PM', '11:00 PM', True), ('6:30 PM', '6:30 AM', True), ('6:30 PM', '6:30 p.m.', False)])
def test_r6_render_differences_compares_clocks_exactly(copied, printed, differs):
    import letter_standard
    parsed = {'events': [{'title': 'Play', 'date': '2026-10-22', 'time': copied}], 'action_items': []}
    orig = letter_standard.parse
    try:
        letter_standard.parse = lambda html, **kw: {'rows': [{'title': 'Play', 'date': '2026-10-22',
                                                              'time': printed, 'kids': []}]}
        diffs = fc.render_differences(parsed, '<html/>', '2026-10-20')
    finally:
        letter_standard.parse = orig
    assert any('clock printed' in d['what'] for d in diffs) is differs


def test_r6_the_reader_sees_the_whole_message_with_its_parts():
    body = 'Practice tomorrow is cancelled, sorry!\n\nOn Sun, Oct 18, 2026 at 6:00 PM Coach wrote:\n> Soccer practice is Tuesday, October 20.\n'
    em = _email('wm', body)
    seen = []

    def reader(req):
        seen.append(req)
        return {'inventory': []}
    rows = [{'kind': 'event', 'label': 'Soccer practice', 'kid': '', 'status': 'open', 'facts': [
        _f('event_day', 'wm', 'Soccer practice is Tuesday, October 20', value='2026-10-20')]}]
    _build(rows, [em], reader)
    assert 'Practice tomorrow is cancelled' in seen[0]['section']
    assert seen[0]['parts'][1]['sent'] == '2026-10-18'
    assert 'was sent 2026-10-18' in fr.build_prompt(seen[0])


def test_r7_a_proof_in_the_items_own_sentence_needs_no_item_word():
    assert fr.same_obligation('RSVP for the gala', 'Thank you for your RSVP', same_sentence=True)
    assert not fr.same_obligation('RSVP for the gala', 'Thank you for your RSVP')


# ---------------------------------------------- round 7 (PR 689, Oct 20)

def test_r7_a_cut_off_answer_is_never_repaired_into_a_complete_one(monkeypatch):
    import oneshot_digest as od
    resp = SimpleNamespace(content=[SimpleNamespace(type='text', text='{"inventory": [{"what": "Soccer'),],
                           usage=SimpleNamespace(input_tokens=10, output_tokens=8000), stop_reason='max_tokens')
    monkeypatch.setattr(od, '_messages_create', lambda client, **kw: resp)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    reader = fr.make_reader(client=object(), model='gpt-5.6-sol', writer_model='grok-4.6')
    parsed = _build([_practice_row()], [PRACTICE], reader)
    assert parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['reader_truncated'] == 1
    raw = SimpleNamespace(choices=[SimpleNamespace(finish_reason='length')])
    assert fr._truncated(SimpleNamespace(stop_reason=None, _raw=raw))


def test_r7_cited_emails_are_read_before_skipped_ones():
    order = []

    def reader(req):
        order.append(req['section'][:40])
        return {'inventory': [_ent(**GOOD)]}
    reader.max_calls = 1
    skipped = _email('a-skip', 'Hi,\n\nSomething else entirely.\n\nX')
    parsed = _build([_practice_row()], [skipped, PRACTICE], reader)
    assert len(order) == 1 and 'Soccer practice' in order[0]
    assert parsed['events'][0]['date'] == '2026-10-27'


def test_r7_the_body_and_its_attachment_are_read_as_one():
    import attachment_text
    body = ('Hi,\n\nCorrection: the attached flyer has the wrong day.\n\nPTO\n\n'
            + attachment_text.IMAGE_MARKER + '\nFALL CARNIVAL\nFriday, October 23\nBack field')
    em = _email('ba', body)
    seen = []

    def reader(req):
        seen.append(req['section'])
        return {'inventory': []}
    rows = [{'kind': 'event', 'label': 'Fall carnival', 'kid': '', 'status': 'open', 'facts': [
        _f('item', 'ba#attachment', 'FALL CARNIVAL'),
        _f('event_day', 'ba#attachment', 'Friday, October 23', value='2026-10-23')]}]
    _build(rows, [em], reader)
    assert len(seen) == 1 and 'Correction' in seen[0] and 'FALL CARNIVAL' in seen[0]


def test_r7_a_reader_outage_keeps_the_unchecked_value_on_the_record_only():
    def broken(req):
        raise RuntimeError('down')
    row = _build([_practice_row()], [PRACTICE], broken)['events'][0]
    assert row['date'] == ''
    assert any(b.get('unchecked_value') == '2026-10-27' for b in row['_blanked'])


def test_with_no_reader_only_a_fact_that_stands_alone_prints():
    row = {'_fact_copy_kind': 'event', 'date': '2026-10-26', 'end_date': '', 'time': '4:00 PM',
           '_facts': [{'field': 'date', 'value': '2026-10-26', 'alone': False},
                      {'field': 'time', 'value': '4:00 PM', 'alone': True}]}
    counts = {}
    fr.blank_unpaired(row, counts)
    assert row['date'] == '' and row['time'] == '4:00 PM' and counts['blanked_needs_reader'] == 1
    assert row['_facts'][0]['blanked'] and not row['_facts'][1].get('blanked')


def test_same_item_needs_the_same_words_both_ways():
    assert fr.same_item('Book fair', 'book fairs')
    assert not fr.same_item('Book fair', 'Book fair setup')
    assert not fr.same_item('Book fair setup', 'Book fair')
    assert fr.same_item("Pay Jack's field trip fee", 'field trip fee', ['Jack'])


def test_identity_is_read_from_the_readers_own_words():
    pre = fr.prefix_words([{'school': 'Hillcrest Elementary'}], 'Scholastic Book Fairs <f@x.example>')
    keep = [('The PTA Book Fair is Monday', 'Book fair'),
            ('The Scholastic Book Fair opens Monday', 'Book fair'),
            ('School picture day is Thursday', 'Picture day'),
            ('The Hillcrest Fall Festival is Saturday', 'Fall Festival'),
            ('Parent-teacher conferences are Tuesday', 'Parent teacher conferences'),
            ('The Grade 4 concert is Wednesday', '4th grade concert'),
            ('The Fall Festival is Saturday', 'Fall Festival (back field)')]
    refuse = [('Book fair setup is Sunday', 'Book fair'),
              ('Picture day retakes are Thursday', 'Picture day'),
              ('The Fall Festival bake sale is Sunday', 'Fall Festival'),
              ('Spring book fair is Monday', 'Book fair'),
              ('The trip payment is due Friday', 'Pay for the trip')]
    assert all(fr.span_names_item(s, lab, ['Maya'], pre) for s, lab in keep)
    assert not any(fr.span_names_item(s, lab, ['Maya'], pre) for s, lab in refuse)
