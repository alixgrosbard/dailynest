"""The fact-copy shadow path (fact_copy.py) and its comparison harness.

A fact is a copy, never a sentence: every date, time, place, amount,
condition and kid in a row is a span of the family's own email, copied by
code. These pin the rules that the letter facts fixture cannot see on its
own (the copied last day, the pre-send check, the inventory, isolation
from the send path).
"""
import json
import os
from datetime import date

import pytest

import fact_copy as fc
import fact_copy_compare as fcc
from account_boundary import ACCOUNT_ISOLATION_REFUSAL

UID = 'family-1'
KIDS = [{'name': 'Maya', 'grade': 3, 'school': 'Hillcrest Elementary'},
        {'name': 'Leo', 'grade': 1, 'school': 'Hillcrest Elementary'}]


def _email(gid, sent, body, subject='Note', sender='Office <o@school.example>', **kw):
    d = {'gmail_id': gid, 'date': sent, 'body': body, 'subject': subject,
         'sender': sender}
    d.update(kw)
    return d


def _row(kind, label, facts, kid='', status='open'):
    return {'kind': kind, 'label': label, 'kid': kid, 'status': status, 'facts': facts}


def _f(role, source, quote, **kw):
    d = {'role': role, 'source': source, 'quote': quote}
    d.update(kw)
    return d


TUE = 'Tue, 13 Oct 2026 15:00:00 -0400'
MON = 'Mon, 12 Oct 2026 09:00:00 -0400'
THU = 'Thu, 08 Oct 2026 14:30:00 -0400'


# ------------------------------------------------------------ copying

@pytest.mark.parametrize('text,anchor,want', [
    ('Saturday and Sunday, October 17-18', date(2026, 10, 13), ('2026-10-17', '2026-10-18', '')),
    ('Oct. 21–22', date(2026, 10, 8), ('2026-10-21', '2026-10-22', '')),
    ('October 30 - November 2', date(2026, 10, 13), ('2026-10-30', '2026-11-02', '')),
    ('next Wednesday', date(2026, 10, 8), ('2026-10-14', '', '')),
    ('this Friday', date(2026, 10, 13), ('2026-10-16', '', '')),
    ('Friday, October 23', date(2026, 10, 13), ('2026-10-23', '', '')),
])
def test_dates_are_copied_from_the_span_and_the_send_day(text, anchor, want):
    assert fc.copy_date(text, anchor) == want


@pytest.mark.parametrize('text,anchor,why', [
    ('next Wednesday', date(2026, 10, 12), 'ambiguous_next'),
    ('Friday, October 22', date(2026, 10, 13), 'weekday_disagrees'),
    ('this week', date(2026, 10, 13), 'no_date'),
    ('October 21 or October 28', date(2026, 10, 13), 'unclear_written'),
    ('in the gym', date(2026, 10, 13), 'no_date'),
])
def test_an_unprovable_date_is_blank_with_a_reason(text, anchor, why):
    assert fc.copy_date(text, anchor) == ('', '', why)


def test_a_relative_day_counts_from_the_email_not_the_letter():
    # "this Saturday" in an email sent Mon Oct 5 is Oct 10, whatever day
    # the letter goes out.
    assert fc.copy_date('this Saturday', date(2026, 10, 5))[0] == '2026-10-10'


@pytest.mark.parametrize('text,want', [
    ('Saturday, October 17, 10:00 a.m.', '10:00 AM'),
    ('from 5:30 to 7:00 p.m.', '5:30 PM'),
    ('at 1:00 PM Pacific', '1:00 PM Pacific'),
    ('at noon', '12:00 PM'),
])
def test_clocks_are_copied(text, want):
    assert fc.copy_time(text) == (want, '')


def test_a_clock_without_am_or_pm_or_two_clocks_gives_nothing():
    assert fc.copy_time('drop off at 7:30')[0] == ''
    assert fc.copy_time('at 10:00 a.m. or 2:00 p.m.') == ('', 'several_clocks')


def test_the_label_never_carries_a_fact():
    label, stripped = fc.framing_only('Bake sale Oct 17 at 9:00 a.m. ($5)')
    assert stripped and label == 'Bake sale'
    assert fc.framing_only('Science fair')[1] is False


def test_a_span_is_found_by_its_words_when_the_offsets_are_wrong():
    src = fc.build_sources([_email('m1', TUE, 'Hi.\n\nThe play is Thursday, October 22.')], UID, 'America/New_York')
    span, why = fc.resolve_span({'source': 'm1', 'quote': 'Thursday, October 22', 'start': 0, 'end': 5}, src)
    assert why == '' and span['text'] == 'Thursday, October 22'
    assert src['m1']['text'][span['start']:span['end']] == 'Thursday, October 22'
    assert fc.resolve_span({'source': 'm1', 'quote': 'Friday, October 23'}, src) == (None, 'quote_not_in_source')
    assert fc.resolve_span({'source': 'nope', 'quote': 'x'}, src) == (None, 'unknown_source')


# --------------------------------------------------------- whole letter

def _with_writer_reading(rows, emails, tz='America/New_York'):
    """The canned writer's own reading of each fact (the second reader),
    filled from the copy rules where a test does not give one: these tests
    are about the copy, not about the two readings disagreeing (that has
    its own tests below)."""
    sent = {e['gmail_id']: fc._sent_date(e['date'], tz) for e in emails}
    for r in rows:
        for f in r['facts']:
            anchor = sent.get(f['source'].split('#')[0])
            if f['role'] in ('event_day', 'deadline') and 'value' not in f:
                s, e, _ = (fc.copy_series if f.get('series') else fc.copy_date)(f['quote'], anchor)
                if s:
                    f['value'] = s
                    if e:
                        f['end_value'] = e
                t, _ = fc.copy_time(f['quote'])
                if t:
                    f.setdefault('time_value', t)
            elif f['role'] == 'time' and 'value' not in f:
                f['value'] = fc.copy_time(f['quote'])[0]
            elif f['role'] == 'amount' and 'value' not in f:
                f['value'] = fc.copy_amount(f['quote'])[0]
    return rows


def _naming_sentence(emails, src, label):
    """The sentence of the email that names the item: what a realistic
    reader quotes as its own words for it (round 10: identity is read
    from that quote)."""
    import fact_reader as fr
    for e in emails:
        if e['gmail_id'] != src.split('#')[0]:
            continue
        body = (e.get('body') or '') + '\n\n' + (e.get('attachment_text') or '')
        for lo, hi in fc.text_units(body):
            unit = body[lo:hi].strip().rstrip('.')
            if fr.span_names_item(unit, fc.framing_only(label)[0], [k['name'] for k in KIDS],
                                  fr.prefix_words(KIDS, e.get('sender') or '')):
                return unit
    return None


def _agreeing_reader(rows, emails=()):
    """A canned second reader that reads the same values the writer did
    (round 9: with no reader, a fact prints only when its own quote names
    the item alone; these tests are about the copy, so the reader agrees).
    The reader names each item as the row does and quotes the writer's
    words."""
    import fact_reader as fr
    inv = []
    for r in rows:
        facts = r.get('facts') or []
        kind = 'todo' if r.get('kind') == 'todo' else 'event'
        droles = ('deadline',) if kind == 'todo' else ('event_day',)
        anchor = next((f for f in facts if f['role'] == 'item'), None) or \
            next((f for f in facts if f['role'] in (('ask',) if kind == 'todo' else droles)), None) or \
            (facts[0] if facts else None)
        if anchor is None:
            continue
        what = _naming_sentence(emails, anchor['source'], r.get('label') or '') or anchor['quote']
        e = {'item': fc.framing_only(r.get('label') or '')[0], 'what': what, 'kind': kind,
             'status': 'open', 'quotes': {'what': what}}
        for f in facts:
            if f['role'] in droles and f.get('value') and 'date' not in e:
                e['date'] = f['value']; e['quotes']['date'] = f['quote']
                if f.get('end_value'):
                    e['end_date'] = f['end_value']; e['quotes']['end_date'] = f['quote']
                if f.get('time_value'):
                    e['start_time'] = f['time_value']; e['quotes']['start_time'] = f['quote']
            elif f['role'] == 'time' and f.get('value') and 'start_time' not in e:
                e['start_time'] = f['value']; e['quotes']['start_time'] = f['quote']
            elif f['role'] == 'place' and 'place' not in e:
                e['place'] = f.get('value') or f['quote']; e['quotes']['place'] = f['quote']
            elif f['role'] == 'amount' and 'amount' not in e:
                e['amount'] = f.get('value') or f['quote']; e['quotes']['amount'] = f['quote']
            elif f['role'] == 'condition':
                e.setdefault('conditions', []).append(f['quote'])
            elif f['role'] == 'kid' and r.get('kid') and r.get('kid') != 'Family':
                e['kids'] = [k.strip() for k in r['kid'].split(',') if k.strip()]
                e['quotes']['kids'] = f['quote']
            elif f['role'] == 'ask':
                e['asked'] = True
        inv.append(e)
    return fr.canned_reader({'inventory': inv})


def _build(rows, emails, day='2026-10-16', reader='agree'):
    rows = _with_writer_reading(rows, emails)
    if reader == 'agree':
        reader = _agreeing_reader(rows, emails)
    return fc.build_letter({'rows': rows}, emails,
                           KIDS, UID, 'America/New_York', day, reader=reader)


def test_a_range_keeps_its_copied_last_day_and_a_missed_last_day_is_reported():
    em = _email('fest', TUE, 'The Fall Festival runs Saturday and Sunday, October 17-18, on the back field.')
    parsed = _build([_row('event', 'Fall Festival Oct 19',
                          [_f('event_day', 'fest', 'Saturday and Sunday, October 17-18')])], [em])
    ev = parsed['events'][0]
    assert (ev['date'], ev['end_date']) == ('2026-10-17', '2026-10-18')
    assert ev['title'] == 'Fall Festival'
    html = fc.render_letter(parsed, KIDS, '2026-10-16')
    import letter_standard
    shown = [r for r in letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows']
             if 'Fall Festival' in r['title']]
    assert shown and shown[0]['date'] == '2026-10-17'
    diffs = fc.render_differences(parsed, html, '2026-10-16')
    # Today's renderer prints a full row's last day only on the
    # briefing-upgrades path (PR 685). Either it printed, or the harness
    # says it did not; it is never silent.
    assert shown[0]['end_date'] == '2026-10-18' or any('last day' in d['what'] for d in diffs)


def test_a_written_series_runs_to_its_last_date():
    em = _email('uke', MON, 'Ukulele meets on these dates: October 21, October 28, November 4, December 16.')
    parsed = _build([_row('event', 'Ukulele', [_f(
        'event_day', 'uke', 'October 21, October 28, November 4, December 16', series=True)])], [em])
    ev = parsed['events'][0]
    assert (ev['date'], ev['end_date']) == ('2026-10-21', '2026-12-16')


def test_only_a_deadline_span_sets_a_to_do_date_and_only_an_event_day_sets_an_event():
    em = _email('farm', TUE, 'Tickets go on sale Monday, October 19. The farm trip is Monday, October 26. '
                             'Please send the signed form back by Friday, October 23.')
    parsed = _build([
        _row('event', 'Farm trip', [_f('booking_day', 'farm', 'Tickets go on sale Monday, October 19'),
                                    _f('event_day', 'farm', 'The farm trip is Monday, October 26')]),
        _row('todo', 'Signed form', [_f('event_day', 'farm', 'Monday, October 26'),
                                         _f('deadline', 'farm', 'by Friday, October 23'),
                                         _f('ask', 'farm', 'Please send the signed form back')]),
    ], [em])
    assert parsed['events'][0]['date'] == '2026-10-26'
    assert parsed['action_items'][0]['deadline'] == '2026-10-23'
    # A booking day is never copied as the trip's day.
    assert parsed['_fact_copy_counts']['date_role_booking_day_not_used'] == 1


def test_the_presend_check_blanks_a_fact_changed_after_copying_and_keeps_the_row():
    em = _email('play', TUE, 'The play is Thursday, October 22 at 6:30 p.m. in Harmon Hall.')
    parsed = _build([_row('event', 'Play', [_f('event_day', 'play', 'Thursday, October 22 at 6:30 p.m.'),
                                            _f('place', 'play', 'Harmon Hall')])], [em])
    ev = parsed['events'][0]
    assert (ev['date'], ev['time'], ev['location']) == ('2026-10-22', '6:30 PM', 'Harmon Hall')
    # Something later rewrites the copied day and adds a place with no span.
    ev['date'] = '2026-10-29'
    for f in ev['_facts']:
        if f['field'] == 'location':
            f['quote'] = 'Elm Street'
    sources = fc.build_sources([em], UID, 'America/New_York')
    fc.presend_check(parsed, sources, UID)
    assert parsed['events'] == [ev]
    assert ev['date'] == '' and ev['location'] == ''
    assert ev['time'] == '6:30 PM'
    assert parsed['_fact_copy_counts']['presend_blanked_location'] == 1


def test_a_value_with_no_span_is_blanked_at_the_presend_check():
    em = _email('m', TUE, 'Book fair Thursday, October 22.')
    parsed = _build([_row('event', 'Book fair', [_f('event_day', 'm', 'Thursday, October 22')])], [em])
    parsed['events'][0]['time'] = '9:00 AM'
    fc.presend_check(parsed, fc.build_sources([em], UID, 'America/New_York'), UID)
    assert parsed['events'][0]['time'] == ''
    assert parsed['events'][0]['date'] == '2026-10-22'


def test_another_accounts_message_stops_the_build_and_returns_no_rows():
    own = _email('own', TUE, 'Spelling test Friday, October 23.')
    foreign = _email('theirs', TUE, 'Grandparents Day is Friday, November 6.',
                     source_mailbox_user_id='someone-else')
    parsed = _build([_row('event', 'Spelling test', [_f('event_day', 'own', 'Friday, October 23')]),
                     _row('event', 'Grandparents Day', [_f('event_day', 'theirs', 'Friday, November 6')])],
                    [own, foreign])
    assert parsed.get('error_code') == ACCOUNT_ISOLATION_REFUSAL
    assert not parsed.get('events') and not parsed.get('action_items')


def test_an_invented_source_id_blanks_the_fact_and_is_not_a_refusal():
    em = _email('own', TUE, 'Spelling test Friday, October 23.')
    parsed = _build([_row('event', 'Spelling test', [_f('event_day', 'made-up', 'Friday, October 23')])], [em])
    assert not parsed.get('error')
    assert parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['span_not_found'] == 1


def test_three_states_of_missing_evidence():
    ask = _email('ask', TUE, 'Please send in a family photo for our classroom wall.')
    note = _email('note', TUE, 'Our class is collecting canned food for the pantry this month.')
    done1 = _email('reg', MON, 'Please register for chess by Friday, October 16.')
    done2 = _email('conf', TUE, "Maya's registration for chess is confirmed.")
    parsed = _build([
        _row('todo', 'Send a family photo', [_f('ask', 'ask', 'Please send in a family photo')]),
        _row('todo', 'Bring canned food', [_f('ask', 'note', 'Our class is collecting canned food')]),
        _row('todo', 'Register for chess', [_f('ask', 'reg', 'Please register for chess'),
                                           _f('deadline', 'reg', 'by Friday, October 16'),
                                           _f('status', 'conf', "registration for chess is confirmed")],
             status='done'),
    ], [ask, note, done1, done2])
    todo = parsed['action_items']
    photo = [t for t in todo if 'photo' in t['task']]
    assert len(photo) == 1 and fc.DEADLINE_UNCLEAR in photo[0]['description']
    assert photo[0]['deadline'] is None
    note_row = [e for e in parsed['events'] if e.get('_fact_copy_kind') == 'note']
    assert note_row and note_row[0]['title'].startswith('Note from')
    assert 'collecting canned food' in note_row[0]['description']
    # A confirmation in ANOTHER email never closes the to-do: status is
    # not inferred across emails (that is item-state work, slice 3).
    assert [t['task'] for t in todo if 'chess' in t['task']] == ['Register for chess']
    assert not parsed['_fact_copy_history']
    rep = fc.facts_report(parsed)
    assert rep['deadline_unclear'] == 1 and rep['neutral_notes'] == 1


def test_a_plain_status_in_the_rows_own_sentence_closes_it():
    import fact_reader
    em = _email('c', TUE, "Maya's chess registration is confirmed.")

    def rows():
        return [_row('todo', 'Chess registration',
                     [_f('item', 'c', "Maya's chess registration is confirmed"),
                      _f('ask', 'c', 'chess registration'),
                      _f('status', 'c', 'registration is confirmed')], status='done')]
    # Round 5: a done leaves the active list only when the second reader
    # agrees; on the copier's word alone it stays, with a check line.
    alone = _build(rows(), [em], reader=None)
    assert not alone['_fact_copy_history']
    assert 'check: may already be done' in alone['action_items'][0]['description']
    what = "Maya's chess registration is confirmed"
    reader = fact_reader.canned_reader({'inventory': [
        {'item': 'Chess registration', 'what': what, 'kind': 'todo', 'status': 'done',
         'quotes': {'what': what, 'status': 'registration is confirmed'}}]})
    both = fc.build_letter({'rows': _with_writer_reading(rows(), [em])}, [em], KIDS, UID,
                           'America/New_York', '2026-10-16', reader=reader)
    assert [h['task'] for h in both['_fact_copy_history']] == ['Chess registration']


def test_a_status_the_span_does_not_prove_leaves_the_to_do_open():
    em = _email('reg', MON, 'Please register for chess by Friday, October 16. Spots are filling up.')
    parsed = _build([_row('todo', 'Register for chess',
                          [_f('ask', 'reg', 'Please register for chess'),
                           _f('deadline', 'reg', 'by Friday, October 16'),
                           _f('status', 'reg', 'Spots are filling up')], status='done')], [em])
    assert len(parsed['action_items']) == 1
    assert not parsed['_fact_copy_history']


def test_a_kid_needs_its_own_words_in_a_span():
    em = _email('k', TUE, 'First grade picnic is Friday, October 23. Third graders bring a blanket.')
    parsed = _build([
        _row('event', 'First grade picnic', [_f('event_day', 'k', 'Friday, October 23'), _f('kid', 'k', 'First grade')],
             kid='Leo'),
        _row('event', 'Blanket', [_f('event_day', 'k', 'Friday, October 23'), _f('kid', 'k', 'Third graders')],
             kid='Leo'),
    ], [em])
    assert parsed['events'][0]['child'] == 'Leo'      # grade 1 fits exactly one kid
    assert parsed['events'][1]['child'] == ''         # "Third graders" is not Leo


def test_a_place_in_the_footer_is_refused():
    em = _email('p', TUE, 'The play is Thursday, October 22.\n\nThanks,\nOffice\n\n--\n412 Elm Street\nUnsubscribe')
    parsed = _build([_row('event', 'Play', [_f('event_day', 'p', 'Thursday, October 22'),
                                            _f('place', 'p', '412 Elm Street')])], [em])
    assert parsed['events'][0]['location'] == ''
    assert parsed['_fact_copy_counts']['blanked_location'] == 1


def test_an_expired_event_is_history_not_a_hide():
    em = _email('g', 'Mon, 05 Oct 2026 18:00:00 -0400', 'The game this week is Saturday at 10:00 a.m.')
    parsed = _build([_row('event', 'Game', [_f('event_day', 'g', 'this week is Saturday at 10:00 a.m.')])],
                    [em], day='2026-10-14')
    assert not parsed['events']
    assert parsed['_fact_copy_history'][0]['_fact_copy_state'] == 'expired'


def test_an_attachment_is_its_own_source():
    import attachment_text
    em = _email('fly', TUE, 'Flyer attached!\n\n' + attachment_text.IMAGE_MARKER
                + '\nFALL CARNIVAL\nSaturday, October 24\n12:00 p.m. to 3:00 p.m.')
    parsed = _build([_row('event', 'Fall carnival', [_f('event_day', 'fly#attachment',
                                                  'Saturday, October 24\n12:00 p.m. to 3:00 p.m.')])], [em])
    ev = parsed['events'][0]
    assert (ev['date'], ev['time']) == ('2026-10-24', '12:00 PM')
    assert ev['_facts'][0]['source'] == 'fly#attachment'


# ------------------------------------------------------- isolation

def test_no_send_path_imports_the_shadow_path():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('main.py', 'digest_sender.py', 'oneshot_digest.py', 'scheduler.py',
                 'email_service.py', 'digest_recovery.py', 'hand_send.py'):
        path = os.path.join(here, name)
        if not os.path.exists(path):
            continue
        text = open(path, encoding='utf-8').read()
        assert 'fact_copy' not in text, f'{name} reaches the shadow path'


def test_the_writer_prompt_asks_for_spans_not_facts():
    em = _email('m', TUE, 'Book fair Thursday, October 22.', subject='Book fair')
    prompt = fc.build_prompt(KIDS, [em], '2026-10-16', 'America/New_York', UID)
    assert 'SOURCE m (email)' in prompt
    assert 'YOU NEVER WRITE A FACT' in prompt
    assert 'booking_day' in prompt and 'deadline' in prompt


# ------------------------------------------------------- inventory and page

def _capture(**over):
    cap = {
        'format': 1, 'user_id': 'u1', 'letter_day': '2026-10-15',
        'built_at': '2026-10-15T08:00:00+00:00', 'code': 'abc', 'path': 'one_brain',
        'writer_plan': {'emails_in': 2, 'emails_read': 2, 'dropped': 0, 'shortened': 0},
        'emails': [
            {'id': 'e1', 'date': TUE, 'sender': 'Office <o@s.example>', 'subject': 'Play',
             'writer_text': 'The play is Thursday, October 22 at 6:30 p.m.', 'body_chars': 50,
             'writer_text_cut': False},
            {'id': 'e2', 'date': TUE, 'sender': 'PTO <p@s.example>', 'subject': 'Flyer',
             'writer_text': 'Flyer attached', 'has_image': True, 'body_chars': 14,
             'writer_text_cut': False},
        ],
        'gathered': [{'id': 'e1'}, {'id': 'e2'}, {'id': 'e3', 'subject': 'Our letter',
                                                  'sender': 'DailyNest'}],
        'remember_block': '', 'open_actions': [], 'open_events': [],
        'letter_rows': {}, 'summary': '',
    }
    cap.update(over)
    return cap


def test_a_format_1_capture_is_never_complete_and_says_why():
    inv = fcc.inventory(_capture())
    assert inv['status'] == 'incomplete'
    joined = ' | '.join(inv['reasons'])
    assert 'never transcribed' in joined
    assert 'original bytes' in joined
    assert 'gather stopped' in joined
    assert [f['id'] for f in inv['filtered_before_writer']] == ['e3']


def test_a_capture_missing_its_gathered_list_and_plan_says_so():
    inv = fcc.inventory(_capture(gathered=None, writer_plan=None,
                                 writer_plan_ignored=True))
    joined = ' | '.join(inv['reasons'])
    assert 'gathered list' in joined and 'writer plan' in joined


def test_the_comparison_page_leaves_every_grade_empty():
    cap = _capture()
    writer = {'rows': [_row('event', 'Play', [_f('event_day', 'e1', 'Thursday, October 22 at 6:30 p.m.',
                                                 value='2026-10-22', time_value='6:30 PM')])]}
    delivered_html = fc.render_letter(
        fc.build_letter(writer, fcc.capture_emails(cap), KIDS, 'u1', 'America/New_York', '2026-10-15'),
        KIDS, '2026-10-15')
    res = fcc.run_family(cap, children=KIDS, user_id='u1', tz_name='America/New_York',
                         family_label='ali...', delivered={'html': delivered_html, 'source': 'resend'},
                         writer_payload=writer)
    page = res['page']
    assert 'Graded: no.' in page
    assert page.count('<td class="grade"></td>') >= 6
    assert 'Capture: incomplete.' in page
    assert 'event_day' in page          # the span evidence column
    assert not res['refused']


def test_a_delivered_letter_that_is_not_resend_html_is_labelled():
    page = fcc.comparison_page(family_label='x', inv=fcc.inventory(_capture()),
                               delivered={'html': '<p>x</p>', 'source': 'stored_fallback',
                                          'why': 'send-time copy, not the Resend HTML that shipped'},
                               shadow_html='', fact_parsed=None, differences=[], report={})
    assert 'not the Resend HTML that shipped' in page


def test_shadow_for_family_dry_then_execute_writes_only_shadow_artifacts(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'live.db'))
    from database import Database
    import grader_capture
    db = Database(str(tmp_path / 'live.db'))
    email = sorted(grader_capture.CAPTURE_ACCOUNTS)[0]
    uid = db.create_user(email, 'g-1', display_name='A')
    db.add_child(uid, 'Maya', school='Hillcrest Elementary', grade=3)
    folder = os.path.join(grader_capture.capture_root(), str(uid))
    os.makedirs(folder)
    with open(os.path.join(folder, '2026-10-15T080000Z_abcdef.json'), 'w') as fh:
        json.dump(_capture(user_id=str(uid)), fh)

    dry = fcc.shadow_for_family(db, email)
    assert dry['capture_status'] == 'incomplete' and 'would' in dry

    writer = {'rows': [_row('event', 'Play', [_f('event_day', 'e1', 'Thursday, October 22 at 6:30 p.m.')])]}
    before_events = db.get_week_ahead_events(uid, as_of='2026-10-15') or []
    out = fcc.shadow_for_family(db, email, execute=True, writer_payload=writer,
                                fetch_fn=lambda _mid: None)
    assert out['delivered_source'] == 'missing'
    assert out['shadow_letter'] and out['comparison']
    assert (db.get_week_ahead_events(uid, as_of='2026-10-15') or []) == before_events
    with db._connection() as con:
        assert con.execute('SELECT COUNT(*) FROM digest_history').fetchone()[0] == 0


def test_a_family_off_the_capture_list_is_refused(tmp_path):
    from database import Database
    db = Database(str(tmp_path / 'x.db'))
    assert fcc.shadow_for_family(db, 'stranger@example.com')['error'] == 'not a capture family'


def test_a_clean_letter_passes_the_presend_check_with_nothing_blanked():
    em = _email('t', TUE, 'Please return the form by Friday, October 23 at 3:00 p.m. to the front office.')
    parsed = _build([_row('todo', 'Return the form',
                          [_f('ask', 't', 'Please return the form'),
                           _f('deadline', 't', 'by Friday, October 23 at 3:00 p.m.'),
                           _f('place', 't', 'the front office')])], [em])
    counts = parsed['_fact_copy_counts']
    assert not [k for k in counts if k.startswith('presend_blanked')], counts
    todo = parsed['action_items'][0]
    assert (todo['deadline'], todo['time'], todo['location']) == ('2026-10-23', '3:00 PM', 'the front office')


# ------------------------------------------------------------- the route

def test_the_route_is_admin_only_and_dry_by_default(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    assert client.get('/admin/fact-copy/shadow?user=all').status_code == 404
    resp = client.get('/admin/fact-copy/shadow?key=k&user=all')
    body = resp.get_json()
    assert resp.status_code == 200 and body['dry_run'] is True
    assert len(body['families']) == 4      # the four capture families
    assert client.get('/admin/fact-copy/shadow?key=k').status_code == 400


def test_the_route_will_not_start_while_a_letter_is_being_written(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    import send_window
    started = []
    monkeypatch.setattr(send_window, 'clock_state', lambda now=None: (False, False, 'quiet'))
    monkeypatch.setattr(send_window, 'digests_in_flight', lambda _db: (1, ''))
    import threading
    monkeypatch.setattr(threading.Thread, 'start', lambda self: started.append(self))
    resp = client.get('/admin/fact-copy/shadow?key=k&user=all&execute=1')
    assert resp.status_code == 409 and not started
    monkeypatch.setattr(send_window, 'digests_in_flight', lambda _db: (None, 'db locked'))
    resp = client.get('/admin/fact-copy/shadow?key=k&user=all&execute=1')
    assert resp.status_code == 409 and not started

    monkeypatch.setattr(send_window, 'digests_in_flight', lambda _db: (0, ''))
    monkeypatch.setattr(send_window, 'clock_state', lambda now=None: (True, True, 'heavy'))
    resp = client.get('/admin/fact-copy/shadow?key=k&user=all&execute=1')
    assert resp.status_code == 409 and not started


# ------------------------------------- the independent review, Oct 19 night

@pytest.mark.parametrize('text,anchor,want', [
    # Year rollover: an email sent Jan 3 about Dec 30 means the Dec 30 just gone.
    ('December 30 - January 2', date(2027, 1, 3), ('2026-12-30', '2027-01-02', '')),
    ('the December 30 concert', date(2027, 1, 3), ('2026-12-30', '', '')),
    ('December 30 - January 2', date(2026, 12, 1), ('2026-12-30', '2027-01-02', '')),
    # A number followed by a clock is not a day.
    ('Saturday, Oct 10 - 11 am', date(2026, 10, 5), ('2026-10-10', '', '')),
    ('10/19-10/23', date(2026, 10, 13), ('2026-10-19', '2026-10-23', '')),
    ('Oct 9-10, 2026', date(2026, 10, 1), ('2026-10-09', '2026-10-10', '')),
])
def test_review_dates_now_copy_right(text, anchor, want):
    assert fc.copy_date(text, anchor) == want


@pytest.mark.parametrize('text,anchor,why', [
    ('Oct 19 or 20', date(2026, 10, 13), 'unclear_written'),
    ('Oct 19 and 26', date(2026, 10, 13), 'several_dates'),
    ('10/19 and 10/26', date(2026, 10, 13), 'several_dates'),
    ('last Friday', date(2026, 10, 14), 'unclear_relative'),
    ("Register today for Saturday's game", date(2026, 10, 14), 'several_dates'),
    ('Monday, no school. Tomorrow too', date(2026, 10, 14), 'several_dates'),
])
def test_review_dates_now_blank(text, anchor, why):
    assert fc.copy_date(text, anchor) == ('', '', why)


@pytest.mark.parametrize('text,want', [
    ('until 3 pm', ''),
    ('Ends at 3 p.m.', ''),
    ('between 3 and 4 p.m.', '3:00 PM'),
    ('11 a.m.-1 p.m.', '11:00 AM'),
    ('Bruce Museum, Greenwich, CT at 4 pm', '4:00 PM'),
    ("4 pm at ET's Pizza", '4:00 PM'),
    ('1:00 PM Pacific', '1:00 PM Pacific'),
    ('noon to 2', '12:00 PM'),
])
def test_review_clocks(text, want):
    assert fc.copy_time(text)[0] == want


@pytest.mark.parametrize('status,text', [
    ('done', 'You have not registered yet'),
    ('done', 'Not yet confirmed'),
    ('cancelled', 'no school bus on Monday; school is open'),
    ('cancelled', "Practice isn't cancelled"),
])
def test_review_a_negated_status_is_no_proof(status, text):
    assert not fc.status_proven(status, text)


def test_review_cancelled_and_done_still_prove_when_plain():
    assert fc.status_proven('cancelled', 'Soccer practice is cancelled because of field work')
    # "No school on Monday" is not a plain statement that an item IS
    # cancelled; it is left to the writer to name the closure as an item.
    assert not fc.status_proven('cancelled', 'No school on Monday.')
    assert fc.status_proven('done', "Maya's registration is confirmed")


def test_review_a_kid_is_never_narrowed_to_one_child():
    kids = [{'name': 'Jack', 'grade': 1}, {'name': 'Lucie', 'grade': 0}]
    assert fc.kid_proven('', 'Jack and Lucie both need', kids) == 'Jack,Lucie'
    assert fc.kid_proven('Jack', 'Jack and Lucie both need', kids) == ''
    assert fc.kid_proven('Jack,Lucie', 'Jack and Lucie both need', kids) == 'Jack,Lucie'
    assert fc.kid_proven('', 'Kindergarten and 1st grade families', kids) == 'Jack,Lucie'
    # Every registered kid in every grade named: Lucie (K); no 2nd grader.
    assert fc.kid_proven('', 'Kindergarten and 2nd grade families', kids) == 'Lucie'


@pytest.mark.parametrize('label,want', [
    ('SAT prep class', 'SAT prep class'),
    ('Sun safety assembly', 'Sun safety assembly'),
    ('Wed dress rehearsal', 'Wed dress rehearsal'),
    ('Sat., Oct 17 bake sale', 'bake sale'),
    ('Bake sale on Saturday', 'Bake sale'),
])
def test_review_label_keeps_real_words(label, want):
    assert fc.framing_only(label)[0] == want


def test_review_a_last_day_never_goes_in_the_clock_field():
    em = _email('f', TUE, 'The fair runs Saturday and Sunday, October 17-18.')
    parsed = _build([_row('event', 'Fair', [_f('event_day', 'f', 'Saturday and Sunday, October 17-18')])], [em])
    assert 'end_time' not in parsed['events'][0]
    assert parsed['events'][0]['end_date'] == '2026-10-18'


def test_review_the_presend_check_rechecks_the_kid():
    em = _email('k', TUE, 'Maya needs her library book on Friday, October 23.')
    parsed = _build([_row('event', 'Library book', [_f('event_day', 'k', 'Friday, October 23'),
                                               _f('kid', 'k', 'Maya needs her library book')], kid='Maya')], [em])
    assert parsed['events'][0]['child'] == 'Maya'
    parsed['events'][0]['child'] = 'Leo'
    fc.presend_check(parsed, fc.build_sources([em], UID, 'America/New_York'), UID)
    assert parsed['events'][0]['child'] == ''


def test_review_a_note_never_shows_a_deadline_as_its_day():
    em = _email('n', TUE, 'Our class is collecting canned food through Friday, October 23.')
    parsed = _build([_row('todo', 'Bring canned food',
                          [_f('ask', 'n', 'Our class is collecting canned food'),
                           _f('deadline', 'n', 'through Friday, October 23')])], [em])
    note = parsed['events'][0]
    assert note['_fact_copy_kind'] == 'note' and note['date'] == ''
    assert parsed['_fact_copy_counts']['note_deadline_not_shown'] == 1


def test_review_render_differences_never_compares_against_the_wrong_row():
    em = _email('a', TUE, 'Picnic Friday, October 23. Concert Thursday, October 22.')
    parsed = _build([_row('event', '', [_f('event_day', 'a', 'Picnic Friday, October 23')]),
                     _row('event', '', [_f('event_day', 'a', 'Concert Thursday, October 22')])], [em])
    html = fc.render_letter(parsed, KIDS, '2026-10-16')
    diffs = fc.render_differences(parsed, html, '2026-10-16')
    assert not any('date printed' in d['what'] for d in diffs)


def test_review_the_saved_page_carries_no_live_links():
    page_html = '<a href="https://dailynest.io/digest/unhide/x?sig=abc">Undo</a><img src="https://dailynest.io/track/open.gif">'
    out = fcc.inert(page_html)
    assert 'sig=abc' not in out and '/track/' not in out and 'Undo' in out


def test_review_logs_and_file_names_carry_no_address_or_row_text():
    line = fcc.log_summary({'handle': fcc.family_handle('a@b.example'), 'capture_status': 'incomplete',
                            'report': {'rows': 2}, 'render_differences': [{'title': 'Secret party'}]})
    assert 'Secret' not in line and 'a@b' not in line
    assert fcc.family_handle('A@B.example') == fcc.family_handle('a@b.example')


# ------------------------------- the second review (Astra's), Oct 19 night

def test_second_reading_is_the_writers_value_and_date_reader():
    # Two readers must agree. The writer's own value is one; for a written
    # date, date_reader (a separate parser) is the other.
    ok = {'field': 'date', 'value': '2026-10-19', 'writer_value': '2026-10-19'}
    assert fc.second_reading(ok, 'Oct 19', date(2026, 10, 13)) is True
    assert fc.second_reading(dict(ok, writer_value='2026-10-20'), 'Oct 19', date(2026, 10, 13)) is False
    assert fc.second_reading(dict(ok, writer_value=None), 'Oct 19', date(2026, 10, 13)) is False
    # Even when the writer and the copier agree, date_reader must see it.
    assert fc.second_reading({'field': 'date', 'value': '2026-10-20', 'writer_value': '2026-10-20'},
                             'Oct 19', date(2026, 10, 13)) is False
    # A last day needs the writer's last day too.
    assert fc.second_reading({'field': 'date', 'value': '2026-10-17', 'end_value': '2026-10-18',
                              'writer_value': '2026-10-17', 'writer_end_value': ''},
                             'October 17-18', date(2026, 10, 13)) is False
    assert fc.second_reading({'field': 'time', 'value': '9:00 PM', 'writer_value': '9:00 AM'},
                             'at 9', None) is False
    assert fc.second_reading({'field': 'time', 'value': '9:00 AM', 'writer_value': '9 am'},
                             'at 9 am', None) is True


def test_the_second_reading_shares_no_code_with_the_copier(monkeypatch):
    # Break every copy rule the second reading could lean on: it must still
    # decide the same way, because it never calls them.
    for name in ('copy_date', 'copy_time', 'copy_series', '_relative_date', 'kid_proven'):
        monkeypatch.setattr(fc, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError(name)))
    assert fc.second_reading({'field': 'date', 'value': '2026-10-16', 'writer_value': '2026-10-16'},
                             'this Friday', date(2026, 10, 13)) is True


def test_the_presend_check_blanks_when_the_second_reading_disagrees(monkeypatch):
    em = _email('m', TUE, 'Book fair Thursday, October 22.')
    parsed = _build([_row('event', 'Book fair', [_f('event_day', 'm', 'Thursday, October 22')])], [em])
    assert parsed['events'][0]['date'] == '2026-10-22'
    monkeypatch.setattr(fc, 'second_reading', lambda *a, **k: False)
    fc.presend_check(parsed, fc.build_sources([em], UID, 'America/New_York'), UID)
    assert parsed['events'][0]['date'] == ''
    assert parsed['_fact_copy_counts']['second_reading_disagreed_date'] == 1


def test_a_kid_span_must_share_the_rows_sentence_and_source():
    a = _email('a', TUE, 'Maya did great in reading. The pumpkin walk is Friday, October 23.')
    b = _email('b', TUE, 'Maya needs a costume.')
    parsed = _build([
        _row('event', 'Pumpkin walk', [_f('event_day', 'a', 'The pumpkin walk is Friday, October 23'),
                                       _f('kid', 'a', 'Maya did great')], kid='Maya'),
        _row('event', 'Walk again', [_f('event_day', 'a', 'Friday, October 23'),
                                     _f('kid', 'b', 'Maya needs a costume')], kid='Maya'),
    ], [a, b], reader=None)
    # Round 9: a kid whose quote does not name this item never prints on
    # the copier's word alone.
    assert [e['child'] for e in parsed['events']] == ['', '']
    assert parsed['_fact_copy_counts']['blanked_needs_reader'] >= 2


def test_sentence_bounds_do_not_split_at_a_month_abbreviation():
    text = 'Hi. The play is Oct. 22 at 6:30 p.m. in the hall for Maya. Bye.'
    lo, hi = fc.sentence_bounds(text, text.index('Oct.'), text.index('Oct.') + 4)
    assert 'Maya' in text[lo:hi] and 'Hi.' not in text[lo:hi] and 'Bye' not in text[lo:hi]


def test_a_household_partners_message_is_not_foreign():
    em = _email('p', TUE, 'Retakes are Thursday, November 5.', source_mailbox_user_id='partner-1')
    parsed = fc.build_letter({'rows': [_row('event', 'Retakes', [_f('event_day', 'p', 'Retakes are Thursday, November 5',
                                                                  value='2026-11-05')])]},
                             [em], KIDS, UID, 'America/New_York', '2026-10-16',
                             household_ids=[UID, 'partner-1'])
    assert not parsed.get('error') and parsed['events'][0]['date'] == '2026-11-05'
    refused = fc.build_letter({'rows': [_row('event', 'Retakes', [_f('event_day', 'p', 'Thursday, November 5')])]},
                              [em], KIDS, UID, 'America/New_York', '2026-10-16')
    assert refused.get('error_code') == ACCOUNT_ISOLATION_REFUSAL


def test_the_grader_capture_keeps_the_mailbox_owner():
    import grader_capture
    rec = grader_capture._email_record({'id': 'x', 'body': 'hi', 'source_mailbox_user_id': 'u-9'})
    assert rec['source_mailbox_user_id'] == 'u-9'


@pytest.mark.parametrize('text,anchor,want', [
    ('next week Friday', date(2026, 10, 19), '2026-10-30'),
    ('Friday of next week', date(2026, 10, 19), '2026-10-30'),
    ('a week from Friday', date(2026, 10, 19), '2026-10-30'),
    ('Friday the 30th', date(2026, 10, 19), '2026-10-30'),
    ('August 30', date(2026, 10, 13), '2026-08-30'),
    ('June 12', date(2026, 10, 13), '2027-06-12'),
])
def test_second_review_dates(text, anchor, want):
    assert fc.copy_date(text, anchor)[0] == want


def test_second_review_meridiem_and_asks_and_status():
    assert fc.copy_time('Saturday 9 to 1 pm')[0] == '9:00 AM'
    assert fc.copy_time('10-2pm')[0] == '10:00 AM'
    assert fc.copy_time('11 until 1 pm')[0] == '11:00 AM'
    assert fc.copy_date('the following Monday', date(2026, 10, 19))[2] == 'unclear_relative'
    for text in ('You do not need to sign the form',
                 'If you would like a yearbook, please register',
                 'already paid do not need to pay again'):
        assert not fc.is_ask(text), text
    for status, text in (('done', 'If you have already registered, please disregard'),
                         ('done', 'Have you registered yet'),
                         ('cancelled', 'If the game is cancelled due to rain'),
                         ('no_action_needed', 'If your child is not attending, no action is needed')):
        assert not fc.status_proven(status, text), text
    assert fc._sent_date('Mon, 19 Oct 2026 23:30:00 -0700', 'America/New_York') == date(2026, 10, 19)
    kids = [{'name': 'Will', 'grade': 2}]
    assert fc.kid_proven('', 'Players will need cleats', kids) == ''
    assert fc.kid_proven('', "Will's cleats are in the gym", kids) == 'Will'


# ------------------------------------------- review round 3 (PR 689, Oct 20)

def test_round3_forwarded_and_quoted_parts_have_their_own_send_day():
    body = ('FYI.\n\n---------- Forwarded message ---------\nFrom: Coach\n'
            'Date: Thu, Oct 15, 2026 at 9:00 AM\nSubject: Photos\n\n'
            'Team photos are this Friday.\n\nOn Wed, Oct 14, 2026 at 6:00 PM Coach '
            '<c@x.example> wrote:\n> Practice is tomorrow.\n')
    src = fc.build_sources([_email('fw', 'Mon, 19 Oct 2026 08:00:00 -0400', body)],
                           UID, 'America/New_York')['fw']
    assert fc.sent_at(src, 0) == date(2026, 10, 19)
    assert fc.sent_at(src, src['text'].index('Team photos')) == date(2026, 10, 15)
    assert fc.sent_at(src, src['text'].index('Practice')) == date(2026, 10, 14)
    prompt = fc.build_prompt(KIDS, [_email('fw', 'Mon, 19 Oct 2026 08:00:00 -0400', body)],
                             '2026-10-20', 'America/New_York', UID)
    assert 'part. Sent: 2026-10-15' in prompt and 'part. Sent: 2026-10-14' in prompt
    assert 'Sent: 2026-10-19' in prompt


def test_round3_an_unreadable_quoted_header_gives_no_relative_day():
    body = 'Ok!\n\nOn some day, Coach wrote:\n> Practice is tomorrow.\n'
    src = fc.build_sources([_email('q', MON, body)], UID, 'America/New_York')['q']
    assert fc.sent_at(src, src['text'].index('Practice')) is None


@pytest.mark.parametrize('text,zone', [
    ('The call is Tuesday, October 27 at 1:00 PM (Pacific).', 'Pacific'),
    ('The call is Tuesday, October 27 at 1:00 PM, Pacific time.', 'Pacific'),
    ('In Eastern Time: the call is at 1:00 PM.', 'Eastern'),
    ('The call is at 1 PM PST.', 'PST'),
    ('Meet at Central Park at 1 PM.', ''),
    ('Meet at ET\'s Pizza at 1 PM.', ''),
    ('Meet in Greenwich, CT at 4 pm.', ''),
])
def test_round3_a_zone_anywhere_in_the_item_sentence(text, zone):
    assert fc.zone_for(text, 0, len(text)) == zone


def test_round3_an_all_times_line_sets_the_zone_for_what_follows():
    text = 'All times below are Pacific.\n\nMath night is at 6 pm.'
    lo = text.index('Math')
    assert fc.zone_for(text, lo, len(text)) == 'Pacific'
    assert fc.zone_for('Math night is at 6 pm.\n\nAll times are Pacific.', 0, 22) == ''


def test_round3_units_follow_the_layout():
    wrapped = 'The play is Thursday,\nOctober 22 at 6:30 p.m. in Harmon\nHall. Doors open at 6.'
    units = [wrapped[a:b] for a, b in fc.text_units(wrapped)]
    assert units[0].endswith('Harmon\nHall.')
    listing = 'Oct 20 Picture day\nOct 22 Book fair'
    assert [listing[a:b] for a, b in fc.text_units(listing)] == ['Oct 20 Picture day', 'Oct 22 Book fair']
    flyer = 'FALL CARNIVAL\nSaturday, October 24\n12:00 p.m. to 3:00 p.m.\nBack field'
    assert [flyer[a:b] for a, b in fc.text_units(flyer)] == [flyer]


def test_round3_an_anchor_is_capped_at_its_first_sentence():
    text = 'The book fair is Thursday. The bake sale is at 3 pm.'
    assert fc.sentence_bounds(text, 0, len(text)) == (0, text.index('.') + 1)


@pytest.mark.parametrize('before,why', [
    ('The game was moved from ', 'another_day'),
    ('The fair is Saturday, rain date ', 'another_day'),
    ('The game was moved to ', ''),
    ('The concert has been postponed to ', ''),
    ('The game was rescheduled. It is ', 'unclear_written'),
])
def test_round3_date_veto_reads_the_whole_sentence(before, why):
    text = before + 'Thursday, October 22.'
    assert fc.date_vetoed(text, len(before), 0, len(text)) == why


def test_round3_postponed_and_moved_are_not_cancelled():
    assert fc.status_proven('postponed', 'The concert has been postponed')
    assert not fc.status_proven('cancelled', 'The concert has been postponed')
    assert fc.status_proven('moved', 'Practice was moved')
    assert fc.STATUS_TITLE['postponed'] == 'postponed'


def test_round3_a_status_in_another_year_or_taken_back_does_not_count():
    unit = 'The fall fair was cancelled in 2024, but it is back on Saturday.'
    assert not fc.status_stated('cancelled', 'was cancelled', unit, 'Fall fair', unit, unit, 2026)


def test_round3_a_series_checks_its_weekday():
    a = date(2026, 10, 19)
    assert fc.copy_series('Wednesdays: October 21, October 29, November 4', a)[2] == 'weekday_disagrees'
    assert fc.copy_series('Wednesdays: October 21, October 28, November 4', a)[:2] == ('2026-10-21', '2026-11-04')
    assert fc.copy_series('October 21 or October 28', a)[2] == 'unclear_written'


@pytest.mark.parametrize('text,name,hit', [
    ('Union Jack day is Friday', 'Jack', False),
    ('The Lincoln Center trip', 'Lincoln', False),
    ('Dear Will, the recital', 'Will', False),
    ('Hi Maya, see you Friday', 'Maya', False),
    ('Maya and Leo are in the play', 'Leo', True),
    ('Pick up Maya. Leo stays.', 'Leo', True),
])
def test_round3_a_name_inside_a_proper_name_or_a_greeting_is_not_the_kid(text, name, hit):
    assert fc._names_kid(name, text) is hit


@pytest.mark.parametrize('text,grades', [
    ('grades 1 thru 3', {1, 2, 3}),
    ('1st—3rd grade', {1, 2, 3}),
    ('grades 2/3', {2, 3}),
    ('grades 10 and up', {10, 11, 12}),
    ('grades 11+', {11, 12}),
])
def test_round3_grade_ranges(text, grades):
    assert fc._grades_in(text) == grades


def test_round3_an_extra_second_reader_must_agree(monkeypatch):
    em = _email('p', TUE, 'The play is Thursday, October 22.')
    rows = [_row('event', 'Play', [_f('event_day', 'p', 'The play is Thursday, October 22')])]
    assert _build(rows, [em])['events'][0]['date'] == '2026-10-22'
    monkeypatch.setattr(fc, 'EXTRA_SECOND_READERS', [lambda fact, piece, anchor: False])
    rows = [_row('event', 'Play', [_f('event_day', 'p', 'The play is Thursday, October 22')])]
    assert _build(rows, [em])['events'][0]['date'] == ''


# ---- review round 8: structural pairing, numbers, amounts, corrections

def test_a_number_is_one_token_through_its_comma_and_point():
    assert fc._find_quote('Please pay $1,200 per family.', '$1') is None
    assert fc._find_quote('Snacks are $1.50 per child.', '$1') is None
    assert fc._find_quote('It was 1,200 people.', '200') is None
    assert fc._find_quote('Picture day is Oct 23rd.', 'Oct 23') is not None


def test_an_amount_keeps_its_whole_unit_and_no_comma():
    assert fc.copy_amount('$20 per student per session, due Monday')[0] == '$20 per student per session'
    assert fc.copy_amount('$30 per hour')[0] == '$30 per hour'
    assert fc.copy_amount('$20, due Monday')[0] == '$20'
    assert fc.copy_amount('$5/child')[0] == '$5 per child'


def test_a_fact_stands_alone_only_when_its_quote_names_the_item_with_one_value():
    calm = 'Hi families, the carnival flyer is attached.'
    assert fc.alone('date', 'The fall play is Friday, October 23', 'Fall play', [], calm) == ''
    assert fc.alone('date', 'Friday, October 23', 'Fall play', [], calm) == 'item_not_named_in_quote'
    assert fc.alone('date', 'Book fair setup is Sunday, Oct 25', 'Book fair', [], calm) == 'item_not_named_in_quote'
    assert fc.alone('date', 'Picture day is Friday, Oct 23; the book fair', 'Book fair', [], calm) \
        == 'quote_crosses_a_clause'
    assert fc.alone('date', 'Picture day Oct 23, book fair Oct 26', 'Picture day', [], calm) \
        == 'two_values_in_quote'
    assert fc.alone('date', 'The 5K is Saturday, Oct 24 (rain date Sunday, Oct 25)', '5K', [], calm) \
        == 'unsure_words_in_quote'
    assert fc.alone('date', 'FALL CARNIVAL Friday, October 23', 'Fall carnival', [],
                    'The carnival has moved to the 24th.') == 'message_says_something_changed'
    assert fc.alone('date', 'Carnival on Oct 23', 'Carnival', ['Book fair'], calm) == ''
    assert fc.alone('date', 'Carnival and book fair Oct 23', 'Carnival', ['Book fair'], calm) != ''
    assert fc.alone('date', 'Carnival is Oct 23 with the book fair', 'Carnival', ['Book fair'], calm) \
        == 'another_item_in_quote'


def test_a_second_value_for_the_item_anywhere_in_the_message_blocks_it():
    em = _email('bf', TUE, 'Book fair is Friday, October 23. Please note the book fair is Friday, October 30 this year.')
    src = fc.build_sources([em], UID, 'America/New_York')
    span = {'source': 'bf', 'start': 0, 'end': 31}
    assert fc.value_conflict('date', '2026-10-23', 'Book fair', src, span)[0] == 'another_value_elsewhere'
    reply = _email('rp', TUE, 'The book fair is Friday, October 30.\n\nOn Mon, Oct 12, 2026 at 9:00 AM PTO wrote:\n'
                              '&gt; The book fair is Friday, October 23.')
    src = fc.build_sources([reply], UID, 'America/New_York')
    text = src['rp']['text']
    at = text.index('The book fair is Friday, October 23')
    assert fc.value_conflict('date', '2026-10-23', 'Book fair', src,
                             {'source': 'rp', 'start': at, 'end': at + 10})[0] in ('quoted_part', 'another_value_elsewhere')


def test_a_newer_change_blanks_only_the_kinds_it_touches_and_respects_scope():
    old = _email('o', MON, 'The book fair is Friday, October 23 at 3:00 PM.')
    for newer, field, hit in [('The book fair is pushed to 4.', 'time', True),
                              ('The book fair has been postponed.', 'date', True),
                              ('The 5th grade book fair is now Friday, October 30.', 'date', False),
                              ('If it rains, the book fair will now be Friday, October 30.', 'date', False)]:
        src = fc.build_sources([old, _email('n', TUE, newer)], UID, 'America/New_York')
        why = fc.value_conflict(field, '2026-10-23' if field == 'date' else '3:00 PM', 'Book fair', src,
                                {'source': 'o', 'start': 0, 'end': 20}, children=KIDS)[0]
        assert (why == 'newer_change') is hit, newer


def test_a_scope_skips_a_change_only_when_the_roster_excludes_every_kid():
    fifth = [{'name': 'Maya', 'grade': 5, 'school': 'Lincoln Middle School', 'class_identifier': 'Ms. Lee'}]
    third = [{'name': 'Maya', 'grade': 3, 'school': 'Hillcrest Elementary', 'class_identifier': 'Mr. Park'}]
    for text in ('The 5th grade book fair is now Friday', 'The Lincoln Middle School book fair is now',
                 "Ms. Lee's class book fair is now", "Maya's book fair is now", 'Per Dr. Smith, the book fair is now',
                 "This year's book fair is now", 'The book fair for every class is now'):
        assert not fc.excludes_family(text, fifth), text
    for text in ('The 5th grade book fair is now Friday', 'The Lincoln Middle School book fair is now',
                 "Ms. Lee's class book fair is now", "Next year's book fair is now"):
        assert fc.excludes_family(text, third), text
    assert not fc.excludes_family('The 5th grade book fair is now Friday', [{'name': 'Maya'}])
