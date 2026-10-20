"""Four Letter Standard rules scored report-only: missed asks, asks hidden
in a gray prep line, old times after a change, prep said twice.

Every letter and email here is invented. Each rule has a case it must
flag, a case it must not flag, and a case it must call "not checked".
"""

from datetime import date, datetime

import letter_standard as ls
import letter_standard_report as lsr

SENT = datetime(2026, 10, 19, 11, 2)
DAY = date(2026, 10, 19)
KIDS = [{'name': 'Theo', 'school': 'Maple Grove Elementary'},
        {'name': 'Mira', 'school': 'Maple Grove Elementary'}]
GRAY = '<span style="font-size:12px;color:#8A8A94;">%s</span>'


def _row(title, day='', time='', kid='', kind='event', detail='',
         gray='', rid='x'):
    attrs = ' data-dn-briefing-id="%s:%s"' % (kind, rid)
    clock = ('<span class="dn-row-time"> &middot; %s</span>' % time) if time else ''
    date_div = ('<div class="dn-row-date">%s</div>' % day) if day else ''
    pill = ('<td class="dn-kid-cell"><span class="dn-kid" style="x">%s</span></td>'
            % kid) if kid else ''
    body = detail
    if gray:
        body = (body + '<br>' if body else '') + GRAY % gray
    det = ('<div class="dn-row-detail">%s</div>' % body) if body else ''
    links = ('<div class="dn-row-links"><a href="https://dailynest.io/email/'
             'item/%s/%s" class="dn-quiet-link">See email</a></div>' % (kind, rid))
    return ('<table class="dn-row" data-dn-one-brain-row="1"%s><!--dn-row-->'
            '<tr><td class="dn-row-cell">%s<table class="dn-title-row"><tr>'
            '<td class="dn-title-cell"><div class="dn-row-title">%s%s</div></td>'
            '%s</tr></table>%s%s</td></tr></table>'
            % (attrs, date_div, title, clock, pill, det, links))


def _letter(*rows):
    return ('<html><body><div style="letter-spacing:2.4px">MONDAY · OCTOBER 19'
            '</div><h1 class="dn-headline">Your daily briefing.</h1>'
            '<!--dn-eyebrow--><div class="dn-section-heading" style="x">Coming up'
            '</div>%s</body></html>' % ''.join(rows))


def _grade(html, sources=None, roster=KIDS):
    return lsr.grade(html, roster=roster, sent_at=SENT, sources=sources)


def _email(text, subject='Maple Grove Elementary: 3rd grade news', **extra):
    rec = {'id': 'm1', 'subject': subject, 'sender': 'office@maplegrove.org',
           'writer_text': text, 'writer_text_cut': False,
           'attachment_extraction_status': 'completed'}
    rec.update(extra)
    return rec


# ---------------------------------------------------------------- nothing_missed

def test_missed_ask_is_flagged_with_the_email_words():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22', kid='Theo'))
    src = {'emails': [_email(
        'Dear families. Please return the aquarium field trip permission '
        'slip by Oct 23 so Theo can attend.')]}
    res = _grade(html, src)['nothing_missed']
    assert res['checked']
    assert len(res['findings']) == 1
    f = res['findings'][0]
    # The email's words are not copied into the record: id and position.
    assert f['source_words'] == ''
    text = src['emails'][0]['writer_text']
    start, n = f['source']['offset'], f['source']['length']
    assert f['source']['id'] == 'm1'
    assert 'aquarium' in text[start:start + n]
    assert 'aquarium' not in f['detail']


def test_ask_that_reached_the_letter_is_not_flagged():
    html = _letter(_row('Return aquarium field trip permission slip',
                        'Due Fri, Oct 23', kind='action', kid='Theo'))
    src = {'emails': [_email(
        'Please return the aquarium field trip permission slip by Oct 23.')]}
    res = _grade(html, src)['nothing_missed']
    assert res['checked'] and res['findings'] == []


def test_past_deadline_and_sale_mail_are_not_asks():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22'))
    src = {'emails': [
        _email('Theo: please return the library survey by Oct 2.'),
        _email('Maple Grove spirit wear: order by Oct 30 and get 20% off!',
               subject='Maple Grove spirit shop'),
    ]}
    res = _grade(html, src)['nothing_missed']
    assert res['checked'] and res['findings'] == []


def test_mail_about_no_registered_kid_is_not_judged():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22'))
    src = {'emails': [_email(
        'Please register for the adult pottery series by Oct 28.',
        subject='Pottery studio news', sender='hello@pottery.example')]}
    src['emails'][0]['sender'] = 'hello@pottery.example'
    res = _grade(html, src)['nothing_missed']
    assert res['checked'] and res['findings'] == []


def test_no_source_record_is_not_checked():
    res = _grade(_letter(_row('Fall picture day', 'Thu, Oct 22')))['nothing_missed']
    assert not res['checked']
    assert 'no record' in res['reason']


def test_untranscribed_attachment_is_not_checked():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22'))
    for extra in ({'attachment_extraction_status': 'pending'},
                  {'pdf_no_text': True},
                  {'attachment_extraction_status': None}):
        src = {'emails': [_email('Nothing here.', **extra)]}
        if extra.get('attachment_extraction_status', 'x') is None:
            del src['emails'][0]['attachment_extraction_status']
        res = _grade(html, src)['nothing_missed']
        assert not res['checked'], extra


def test_shortened_mail_is_not_checked():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22'))
    src = {'emails': [_email('x', writer_text_cut=True)]}
    assert not _grade(html, src)['nothing_missed']['checked']
    src = {'emails': [_email('x')], 'writer_plan': {'dropped': 2}}
    assert not _grade(html, src)['nothing_missed']['checked']


# ------------------------------------------------------------- dated_ask_is_todo

def test_hand_in_ask_in_the_gray_line_is_flagged():
    html = _letter(_row('Science fair', 'Fri, Oct 30', kid='Mira',
                        gray='Upload the project abstract'))
    res = _grade(html)['dated_ask_is_todo']
    assert res['checked'] and len(res['findings']) == 1
    assert 'Upload' in res['findings'][0]['source_words']


def test_earlier_deadline_in_the_gray_line_is_flagged():
    html = _letter(_row('Science fair', 'Fri, Oct 30', kid='Mira',
                        gray='Poster board needed by Oct 23'))
    res = _grade(html)['dated_ask_is_todo']
    assert len(res['findings']) == 1
    assert '2026-10-23' in res['findings'][0]['detail']


def test_bring_on_the_day_stays_gray():
    html = _letter(_row('Science fair', 'Fri, Oct 30', kid='Mira',
                        gray='Bring the poster · Wear the team shirt'))
    res = _grade(html)['dated_ask_is_todo']
    assert res['checked'] and res['findings'] == []


def test_gray_lines_without_markup_are_not_checked():
    letter = lsr.letter_from_rows(
        [{'kind': 'event', 'title': 'Science fair', 'date': '2026-10-30',
          'description': 'Upload the project abstract'}], '2026-10-19')
    res = lsr.grade_letter(letter)['dated_ask_is_todo']
    assert not res['checked']


# -------------------------------------------------------------- latest_time_only

def test_old_time_beside_the_change_is_flagged():
    html = _letter(_row('Chess club', 'Tue, Oct 20', time='3:00 PM',
                        detail='Moved to 4:15 PM this week.'))
    res = _grade(html)['latest_time_only']
    assert res['checked'] and len(res['findings']) == 1
    assert 'Moved to 4:15 PM' in res['findings'][0]['source_words']


def test_replaced_time_still_printed_is_flagged():
    html = _letter(_row('Chess club', 'Tue, Oct 20', time='3:00 PM',
                        detail='Meets at 4 PM rather than 3 PM.'))
    assert len(_grade(html)['latest_time_only']['findings']) == 1


def test_skipped_session_with_a_time_is_flagged():
    html = _letter(_row('Swim lesson', 'Wed, Oct 21', time='5:00 PM',
                        detail='No lesson this week, pool closed.'))
    assert len(_grade(html)['latest_time_only']['findings']) == 1


def test_new_time_shown_with_its_old_time_is_fine():
    html = _letter(
        _row('Chess club', 'Tue, Oct 20', time='4:15 PM',
             detail='Moved to 4:15 PM, rather than 3 PM.'),
        _row('Swim lesson: no lesson this week', 'Wed, Oct 21', time='5:00 PM',
             detail='No lesson this week, pool closed.'),
        _row('Robotics', 'Thu, Oct 22', time='3:30 PM',
             detail='Pickup at 5 PM by the gym.'))
    res = _grade(html)['latest_time_only']
    assert res['checked'] and res['findings'] == []


def test_empty_letter_is_not_checked_for_time():
    res = _grade('<html><body></body></html>')['latest_time_only']
    assert not res['checked']


# -------------------------------------------------------------------- prep_once

def test_gray_line_repeating_the_detail_is_flagged():
    html = _letter(_row('Fall concert', 'Thu, Oct 22', kid='Theo',
                        detail='Wear a white shirt and black pants.',
                        gray='Wear white shirt and black pants'))
    res = _grade(html)['prep_once']
    assert res['checked'] and len(res['findings']) == 1


def test_bottom_todo_repeating_the_event_is_flagged():
    html = _letter(
        _row('Fall concert', 'Thu, Oct 22', kid='Theo',
             detail='Wear a white shirt and black pants.'),
        _row('Wear white shirt and black pants', 'Due Thu, Oct 22',
             kind='action', kid='Theo', rid='y'))
    res = _grade(html)['prep_once']
    assert len(res['findings']) == 1
    assert res['findings'][0]['row']['kind'] == 'action'


def test_two_kids_with_the_same_list_are_two_notes():
    html = _letter(
        _row('Fall concert', 'Thu, Oct 22', kid='Theo',
             detail='Wear a white shirt and black pants.'),
        _row('Wear white shirt and black pants', 'Due Thu, Oct 22',
             kind='action', kid='Mira', rid='y'),
        _row('Field day', 'Fri, Oct 23', kid='Mira',
             detail='Sunscreen and a water bottle.',
             gray='Bring a hat'))
    res = _grade(html)['prep_once']
    assert res['checked'] and res['findings'] == []


def test_prep_and_gray_ask_rules_agree_when_gray_lines_cannot_be_read():
    letter = lsr.letter_from_rows([
        {'kind': 'event', 'title': 'Fall concert', 'date': '2026-10-22',
         'description': 'Wear a white shirt and black pants.', 'kids': []},
        {'kind': 'action', 'title': 'Wear white shirt and black pants',
         'date': '', 'description': '', 'kids': []},
    ], '2026-10-19')
    res = lsr.grade_letter(letter)
    assert not res['prep_once']['checked']
    assert not res['dated_ask_is_todo']['checked']
    assert res['prep_once']['reason'] == res['dated_ask_is_todo']['reason']


def test_unreadable_letter_is_not_checked_for_prep():
    res = _grade('')['prep_once']
    assert not res['checked']


# ----------------------------------------------------------------- the summary

def test_summary_counts_checked_and_not_checked_apart():
    a = _grade(_letter(_row('Chess club', 'Tue, Oct 20', time='3:00 PM',
                            detail='Moved to 4:15 PM.')))
    b = _grade(_letter(_row('Robotics', 'Thu, Oct 22')))
    s = lsr.summarize([a, b, None])
    t = s['latest_time_only']
    assert (t['checked'], t['not_checked'], t['letters_with_findings'],
            t['findings']) == (2, 1, 1, 1)
    m = s['nothing_missed']
    assert m['checked'] == 0 and m['not_checked'] == 3
    lines = lsr.report_lines(s)
    assert any('Missed asks: no letter could be checked' in ln for ln in lines)
    assert any('1 found in 1 of 2 letters checked; 1 letters not checked' in ln
               for ln in lines)


def test_report_only_rules_never_touch_the_score():
    html = _letter(_row('Chess club', 'Tue, Oct 20', time='3:00 PM',
                        detail='Moved to 4:15 PM.'))
    graded = ls.grade(html, '', KIDS, sent_at=SENT)
    assert not ({f['rule'] for f in graded['findings']} & set(lsr.RULE_IDS))
    assert not (set(lsr.RULE_IDS) & set(ls.RULES))


# ------------------------------------------------- nightly and morning wiring

def _seed_letter(db, tmp_path, monkeypatch, html, capture=None):
    import grader_capture
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dn.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-parent')
    db.add_child(uid, 'Theo', school='Maple Grove Elementary')
    hid = db.log_digest(1, 1, '<html>stored</html>', user_id=uid,
                        resend_message_id='r1', subject='s')
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = ? WHERE id = ?",
                     ('2026-10-19 11:02:00', hid))
        conn.execute("UPDATE users SET timezone = 'America/New_York' "
                     "WHERE id = ?", (uid,))
        conn.commit()
    if capture is not None:
        import json
        import os
        folder = os.path.join(grader_capture.capture_root(), str(uid))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, '2026-10-19T080000Z_abc123.json'),
                  'w') as fh:
            json.dump(dict(capture, built_at='2026-10-19T08:00:00+00:00'), fh)
    return uid


def test_nightly_records_report_only_rules_beside_the_score(
        temp_db, tmp_path, monkeypatch):
    import letter_standard_nightly as lsn
    html = _letter(
        _row('Chess club', 'Tue, Oct 20', time='3:00 PM',
             detail='Moved to 4:15 PM.'),
        _row('Fall picture day', 'Thu, Oct 22', kid='Theo', rid='p'))
    _seed_letter(temp_db, tmp_path, monkeypatch, html, capture={
        'emails': [_email('Please return the aquarium field trip permission '
                          'slip by Oct 23 so Theo can attend.')],
        'writer_plan': {'dropped': 0, 'shortened': 0}})
    s = lsn.run(temp_db, report_day=date(2026, 10, 19),
                fetch=lambda rid: (html, 'Your daily briefing'))
    ro = s['report_only']
    assert ro['latest_time_only']['findings'] == 1
    assert ro['nothing_missed']['checked'] == 1
    assert ro['nothing_missed']['findings'] == 1
    lines = lsn.report_lines(s)
    assert any(ln.startswith('Missed asks: 1 found in 1 of 1 letters checked')
               for ln in lines)


def test_nightly_without_a_capture_says_not_checked(
        temp_db, tmp_path, monkeypatch):
    import letter_standard_nightly as lsn
    html = _letter(_row('Fall picture day', 'Thu, Oct 22', kid='Theo'))
    _seed_letter(temp_db, tmp_path, monkeypatch, html)
    s = lsn.run(temp_db, report_day=date(2026, 10, 19),
                fetch=lambda rid: (html, 'Your daily briefing'))
    m = s['report_only']['nothing_missed']
    assert (m['checked'], m['not_checked']) == (0, 1)
    assert any('Missed asks: no letter could be checked' in ln
               for ln in lsn.report_lines(s))


def test_morning_note_facts_carry_checked_and_not_checked():
    import morning_note
    standard = {'passing': 1, 'graded': 2, 'report_only': lsr.summarize([
        _grade(_letter(_row('Chess club', 'Tue, Oct 20', time='3:00 PM',
                            detail='Moved to 4:15 PM.')))])}
    facts = morning_note._report_only_facts(standard)
    t = facts['Old times shown after a change']
    assert (t['letters_checked'], t['letters_not_checked'], t['findings']) == (1, 0, 1)
    m = facts['Missed asks']
    assert m['letters_checked'] == 0 and m['letters_not_checked'] == 1
    assert m['why_not_checked']


def test_bare_clock_in_the_detail_still_counts():
    # A saved-letter shape: "a 3:30 start rather than 10:30", row at 10:30.
    html = _letter(_row('Craft studio: birthday party', 'Sat, Oct 24',
                        time='10:30 AM',
                        detail='Host confirmed a 3:30 start rather than 10:30.'))
    assert len(_grade(html)['latest_time_only']['findings']) == 1
    ok = _letter(_row('Craft studio: birthday party', 'Sat, Oct 24',
                      time='3:30 PM',
                      detail='Host confirmed a 3:30 start rather than 10:30.'))
    assert _grade(ok)['latest_time_only']['findings'] == []


# ------------------------------------------------------ review fixes (PR 690)

def test_skip_or_move_about_another_day_is_not_this_row():
    html = _letter(
        _row('Soccer practice', 'Tue, Oct 20', time='4:00 PM',
             detail='No practice next week (Thanksgiving break).'),
        _row('Art class', 'Tue, Oct 20', time='3:30 PM',
             detail='No class on Election Day, Nov 3.'),
        _row('Piano lesson', 'Mon, Oct 19', time='4:00 PM',
             detail='Wednesday lessons moved to 5:00 PM; Monday stays the same.'))
    res = _grade(html)['latest_time_only']
    assert res['checked'] and res['findings'] == []


def test_skip_or_move_naming_this_rows_day_still_counts():
    html = _letter(
        _row('Soccer practice', 'Tue, Oct 20', time='4:00 PM',
             detail='No practice on Tuesday, field closed.'),
        _row('Piano lesson', 'Mon, Oct 19', time='4:00 PM',
             detail='Monday lessons moved to 5:00 PM.'))
    assert _grade(html)['latest_time_only']['count'] == 2


def test_ask_the_build_kept_or_the_parent_handled_is_not_missed():
    html = _letter(_row('Fall picture day', 'Thu, Oct 22', kid='Theo'))
    emails = [_email('Please return the aquarium field trip permission slip '
                     'by Oct 23. Theo should pay the robotics competition '
                     'entry fee by Oct 24.')]
    src = {'emails': emails,
           'letter_rows': {'action_items': [
               {'task': 'Return aquarium field trip permission slip'}]},
           'handled': ['Pay robotics competition entry fee']}
    res = _grade(html, src)['nothing_missed']
    assert res['checked'] and res['count'] == 0
    assert (res['held_back'], res['handled']) == (1, 1)
    s = lsr.summarize([_grade(html, src)])
    assert (s['nothing_missed']['held_back'],
            s['nothing_missed']['handled']) == (1, 1)
    assert any('Not counted as missed: 1' in ln for ln in lsr.report_lines(s))


def test_missed_asks_on_an_empty_letter_is_not_checked():
    src = {'emails': [_email('Please return the aquarium field trip '
                             'permission slip by Oct 23.')]}
    res = _grade(_letter(), src)['nothing_missed']
    assert not res['checked'] and res['findings'] == []


def test_true_count_survives_the_capped_list():
    rows = [_row('Club %d' % i, 'Tue, Oct 20', time='3:00 PM',
                 detail='Moved to 4:15 PM.', rid='r%d' % i) for i in range(14)]
    res = _grade(_letter(*rows))['latest_time_only']
    assert res['count'] == 14
    assert len(res['findings']) == lsr.MAX_FINDINGS_PER_RULE
    assert lsr.summarize([_grade(_letter(*rows))])['latest_time_only'][
        'findings'] == 14


def test_morning_note_prompt_never_reads_unchecked_as_zero():
    import morning_note
    prompt = morning_note.writer_prompt({'letters': {}})
    assert 'letters_checked is 0' in prompt


def test_nightly_reads_the_parents_done_and_hide_taps(
        temp_db, tmp_path, monkeypatch):
    import letter_standard_nightly as lsn
    html = _letter(_row('Fall picture day', 'Thu, Oct 22', kid='Theo'))
    uid = _seed_letter(temp_db, tmp_path, monkeypatch, html, capture={
        'emails': [_email('Please return the aquarium field trip permission '
                          'slip by Oct 23 so Theo can attend.')],
        'writer_plan': {'dropped': 0, 'shortened': 0}})
    temp_db.add_action_item('a-1', 'Return aquarium field trip permission slip',
                            user_id=uid)
    temp_db.mark_action_done('a-1')
    s = lsn.run(temp_db, report_day=date(2026, 10, 19),
                fetch=lambda rid: (html, 'Your daily briefing'))
    m = s['report_only']['nothing_missed']
    assert (m['checked'], m['findings'], m['handled']) == (1, 0, 1)
