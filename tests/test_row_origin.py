"""Every one-brain row carries an invisible origin tag (measurement only).

`_origin` is set once by the code that creates a row; a fold keeps the
survivor's origin and records the twin's in `_origin_merged`; the renderer
writes both as HTML attributes. Nothing a parent sees changes: the plain
text twin is identical, the printed rows are identical, and the fit ladder
does not count the attribute bytes. See row_origin.py.
"""
import os
import re
import sys
from datetime import date, datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import row_origin as ro  # noqa: E402
import oneshot_digest as od  # noqa: E402
import carry_forward as cf  # noqa: E402
import letter_fit  # noqa: E402
from digest_sender import DigestSender  # noqa: E402
from tests.test_carry_forward import _ac, _db_with_yesterday, _ev  # noqa: E402

TODAY = '2026-10-06'
KIDS = [{'name': 'Jack', 'school': 'ECFS', 'grade': '2'},
        {'name': 'Lucie', 'school': 'ECFS', 'grade': 'Pre-K'}]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    import llm_client

    def _refuse(*a, **k):
        raise RuntimeError('no model calls in tests')

    monkeypatch.setattr(llm_client, 'make_check_client', _refuse)
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    monkeypatch.setenv('TODO_CAP', '0')


def _origins(parsed, key='events'):
    return [r.get('_origin') for r in parsed.get(key) or []]


# ------------------------------------------------------------ the module
def test_stamp_is_set_once_and_never_overwritten():
    row = {'title': 'A'}
    ro.stamp(row, ro.WRITER_NEW)
    ro.stamp(row, ro.CARRY_FORWARD)
    assert row['_origin'] == 'writer_new'


def test_every_listed_origin_is_a_plain_lowercase_word():
    assert len(set(ro.ORIGINS)) == len(ro.ORIGINS) == 12
    for name in ro.ORIGINS:
        assert re.fullmatch(r'[a-z_]+', name)


def test_merge_keeps_the_survivor_origin_and_lists_the_twin_once():
    survivor = {'_origin': 'writer_new'}
    twin = {'_origin': 'carry_forward', '_origin_merged': ['reminder_memory']}
    ro.merge_origin(survivor, twin)
    ro.merge_origin(survivor, twin)  # idempotent
    assert survivor['_origin'] == 'writer_new'
    assert survivor['_origin_merged'] == ['carry_forward', 'reminder_memory']
    # a fresh list: the twin's own list is never shared
    assert survivor['_origin_merged'] is not twin['_origin_merged']
    assert twin['_origin'] == 'carry_forward'


def test_merge_never_lists_the_survivors_own_origin():
    survivor = {'_origin': 'carry_forward'}
    ro.merge_origin(survivor, {'_origin': 'carry_forward'})
    assert '_origin_merged' not in survivor


def test_untagged_rows_are_inferred_from_the_marks_producers_leave():
    assert ro.origin_of({'_empty_fill': True}) == 'empty_fill'
    assert ro.origin_of({'_carried': True}) == 'carry_forward'
    assert ro.origin_of({'_second_read_added': True}) == 'second_read'
    assert ro.origin_of({'_calendar_alert': True}) == 'calendar_alert'
    assert ro.origin_of({'source_sender': 'admin manual add'}) == 'curated'
    assert ro.origin_of({'title': 'x'}) == 'other'


# ------------------------------------------------------------ producers
def test_writer_rows_are_new_or_echo_a_memory_id():
    data = {'events': [{'title': 'Picnic', 'date': '2026-10-09', 'item_id': 'ev-1'},
                       {'title': 'Chess', 'date': '2026-10-10'}],
            'action_items': [{'task': 'Sign the form', 'item_id': 'ac-1'},
                             {'task': 'Pay the fee', 'item_id': ''}]}
    parsed = od._normalize_parsed(data, KIDS, one_brain=True)
    assert _origins(parsed) == ['writer_memory_id', 'writer_new']
    assert _origins(parsed, 'action_items') == ['writer_memory_id', 'writer_new']


def test_writer_row_matching_a_stored_row_without_an_id_is_memory_noid():
    parsed = od._normalize_parsed(
        {'events': [{'title': 'Picnic', 'date': '2026-10-09'},
                    {'title': 'Never stored', 'date': '2026-10-12'}],
         'action_items': []}, KIDS, one_brain=True)
    stored = [{'event_id': 'ev-1', 'title': 'Picnic',
               'start_time': '2026-10-09', 'child_name': 'Unknown',
               'source_email_id': 'g1', 'source_subject': 'Picnic mail'}]
    parsed = od.attach_source_from_store(parsed, stored, [], require_exact=True)
    assert _origins(parsed) == ['writer_memory_noid', 'writer_new']


def test_a_writer_row_that_echoed_an_id_keeps_writer_memory_id():
    parsed = od._normalize_parsed(
        {'events': [{'title': 'Picnic', 'date': '2026-10-09',
                     'item_id': 'ev-1'}], 'action_items': []},
        KIDS, one_brain=True)
    stored = [{'event_id': 'ev-1', 'title': 'Picnic',
               'start_time': '2026-10-09', 'child_name': 'Unknown',
               'source_email_id': 'g1', 'source_subject': 'Picnic mail'}]
    parsed = od.attach_source_from_store(parsed, stored, [], require_exact=True)
    assert _origins(parsed) == ['writer_memory_id']


def test_carry_forward_rows_are_tagged_and_a_hand_checked_row_is_curated():
    db = _db_with_yesterday(
        [_ev('ev-1', 'Rising Ballers: first class', '2026-10-09 16:30'),
         _ev('ev-2', 'Parent night', '2026-10-12', source_sender='admin manual add')],
        [])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    by_title = {e['title']: e['_origin'] for e in out['events']}
    assert by_title == {'Rising Ballers: first class': 'carry_forward',
                        'Parent night': 'curated'}


def test_reminder_memory_restores_a_to_do_with_its_own_origin():
    from tests.test_reminder_memory import (
        FakeDB, REMINDER_CHESS, SIGN_UP_CHESS, _apply)
    fresh = dict(SIGN_UP_CHESS, created_at='2026-09-25 11:00:00')
    out = _apply(FakeDB([fresh]), {'action_items': []}, emails=[REMINDER_CHESS])
    assert _origins(out, 'action_items') == ['reminder_memory']


def test_reminder_memory_tagging_a_writer_row_keeps_the_writer_origin():
    from tests.test_reminder_memory import (
        FakeDB, REMINDER_CHESS, SIGN_UP_CHESS, _apply)
    parsed = {'action_items': [
        {'task': 'Sign up for Chess Club spring session', 'child': 'Jack',
         '_origin': 'writer_new'}]}
    out = _apply(FakeDB([SIGN_UP_CHESS]), parsed, emails=[REMINDER_CHESS])
    assert out['action_items'][0]['_asked_again'] is True
    assert out['action_items'][0]['_origin'] == 'writer_new'


def test_calendar_alert_rows_are_tagged():
    import calendar_alert as ca
    em = {'id': 'g1', 'gmail_id': 'g1', 'subject':
          'Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
          'sender': 'Google Calendar <calendar-notification@google.com>',
          'body': '', 'date': '2026-08-31', 'snippet': ''}
    kids = [{'name': 'Ellie'}]
    rows = ca.extract_kid_events(em, kids, today='2026-08-31')
    assert rows and rows[0]['_origin'] == 'calendar_alert'
    fallback = ca.fallback_kid_events(em, kids)
    assert fallback and fallback[0]['_origin'] == 'calendar_alert'
    merged = ca.merge_into_parsed({'events': []}, [em], kids,
                                  today_iso='2026-08-31')
    assert _origins(merged) == ['calendar_alert']


def test_published_calendar_rows_are_tagged():
    import school_calendar as sc
    kids = [{'name': 'Jack', 'school': 'ECFS', 'grade': '1st'},
            {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School',
             'grade': 'Pre-K'}]
    out = sc.merge_published_school_days(
        {'events': [{'title': 'ECFS: first day of school', 'date': '2026-09-10',
                     'child': 'Family', '_origin': 'writer_new'}],
         'action_items': []}, kids, '2026-08-23')
    injected = [e for e in out['events'] if e.get('_school_calendar')
                and e.get('source') == 'school_calendar'
                and e.get('_origin') == 'published_calendar']
    assert injected, 'a published day was injected with its origin'
    # the writer's own first-day row is only stamped, never re-tagged
    first = [e for e in out['events'] if 'first day' in e['title'].lower()]
    assert [e['_origin'] for e in first] == ['writer_new']


def test_stored_published_calendar_rows_are_tagged():
    import school_calendar as sc
    from tests.test_published_school_span_duplicates import (
        CHILDREN, SchoolDB)
    out = sc.merge_stored_school_days(
        SchoolDB(), 'test', {'events': []}, CHILDREN, '2026-09-13')
    stored = [e for e in out['events'] if e.get('_school_calendar')]
    assert stored
    assert {e['_origin'] for e in stored} == {'published_calendar'}


def test_second_read_additions_are_tagged():
    import first_letter_read as flr
    emails = [{'gmail_id': 'g2', 'subject': 'Keewaydin: picture day',
               'sender': 'office@keewaydin.mpls.k12.mn.us', 'date': '2026-09-06',
               'body': 'Picture day for all students is Friday, September 26. '
                       'Order forms go home with your child next week.'}]
    parsed = {'events': [], 'action_items': []}
    findings = {'additions': [{
        'kind': 'event', 'title': 'Picture day', 'date': '2026-09-26',
        'source_email_num': 1, 'child': '',
        'source_quote': 'Picture day for all students is Friday, September 26'}]}
    report = flr.apply_findings(parsed, findings, emails,
                                [{'name': 'August'}], '2026-09-09')
    assert report['added'] == ['event: Picture day']
    assert _origins(parsed) == ['second_read']


def test_empty_fill_rows_are_tagged():
    parsed = od.fill_empty_letter_from_store(
        {'events': [], 'action_items': [], 'schedule_changes': [],
         'items_to_bring': [], 'coming_up': []},
        [{'task': 'Return the health form', 'deadline': '2026-10-10',
          'child_name': 'Jack', 'source_email_id': 'g1'}],
        [{'title': 'Soccer practice', 'start_time': '2026-10-08 16:00',
          'child_name': 'Jack'}],
        children=KIDS, today_iso=TODAY)
    assert _origins(parsed) == ['empty_fill']
    assert _origins(parsed, 'action_items') == ['empty_fill']


def test_an_amendment_notes_itself_and_the_dropped_memory_row_folds_in():
    from tests.test_source_backed_schedule_amendments import (
        _emails, _parsed, _stored)
    parsed = _parsed()
    parsed['events'][0]['_origin'] = 'writer_memory_id'
    parsed['events'][1]['_origin'] = 'writer_new'
    parsed['events'][2]['_origin'] = 'writer_new'
    out = od.reconcile_source_backed_schedule_amendments(
        parsed, _stored(), _emails(), '2026-09-17')
    game, activity = out['events']
    assert game['_origin'] == 'writer_new'
    assert game['_origin_merged'] == ['writer_memory_id', 'amendment']
    assert activity['_origin'] == 'writer_new'
    assert '_origin_merged' not in activity


# ------------------------------------------------------------ folds
def test_exact_twins_fold_into_the_survivor_and_record_the_other_origin():
    parsed = {'events': [
        {'title': 'Picture retake day', 'date': '2026-10-14', 'child': 'Jack',
         '_origin': 'carry_forward', '_carried': True},
        {'title': 'Picture retake day', 'date': '2026-10-14', 'child': 'Jack',
         '_origin': 'writer_new'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': []}
    out = od.finalize_one_brain_letter(parsed, KIDS, today_iso=TODAY)
    rows = [e for e in out['events'] if not e.get('_check_hidden')]
    assert len(rows) == 1
    assert rows[0]['_origin'] == 'carry_forward'
    assert rows[0]['_origin_merged'] == ['writer_new']


def test_a_paraphrase_fold_records_the_merged_origin():
    parsed = {'events': [
        {'title': 'ECFS: picture retake day', 'date': '2026-10-14',
         'child': 'Jack', '_origin': 'writer_new'},
        {'title': 'Picture retake day at ECFS', 'date': '2026-10-14',
         'child': 'Jack', '_origin': 'published_calendar'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': []}
    out = od.finalize_one_brain_letter(parsed, KIDS, today_iso=TODAY)
    rows = [e for e in out['events'] if not e.get('_check_hidden')]
    assert len(rows) == 1
    assert {rows[0]['_origin'], *rows[0].get('_origin_merged', [])} == {
        'writer_new', 'published_calendar'}
    assert rows[0]['_origin'] not in rows[0].get('_origin_merged', [])


def test_the_provable_twin_merge_never_lends_the_survivor_the_twin_origin():
    survivor = {'title': 'A'}
    twin = {'title': 'A', '_origin': 'carry_forward',
            '_origin_merged': ['empty_fill']}
    od._merge_one_brain_provable_twins(survivor, twin)
    assert survivor['_origin'] == 'other'
    assert survivor['_origin_merged'] == ['carry_forward', 'empty_fill']
    assert survivor['_origin_merged'] is not twin['_origin_merged']


def test_the_one_brain_merge_twin_records_origin():
    survivor = {'title': 'Chess lesson', 'date': '2026-10-08', 'child': 'Jack',
                '_origin': 'writer_new'}
    twin = {'title': 'Chess lesson', 'date': '2026-10-08', 'child': 'Jack',
            '_origin': 'carry_forward'}
    od._one_brain_merge_twin(survivor, twin)
    assert survivor['_origin'] == 'writer_new'
    assert survivor['_origin_merged'] == ['carry_forward']


def test_the_same_fact_judge_merge_records_origin():
    import same_fact_judge as sfj
    survivor = {'title': 'A', 'date': '2026-10-08', '_origin': 'writer_new'}
    twin = {'title': 'A', 'date': '2026-10-08', '_origin': 'second_read'}
    sfj._merge(survivor, twin, 'event')
    assert survivor['_origin_merged'] == ['second_read']


def test_a_carried_row_absorbing_a_writer_rewrite_records_it():
    carried = {'title': 'Chess', 'date': '2026-10-08', 'child': 'Jack',
               '_origin': 'carry_forward', '_carried_id': 'ev-1'}
    fresh = {'title': 'Chess lesson at ECFS', 'date': '2026-10-08',
             'child': 'Jack', '_origin': 'writer_new'}
    od._merge_carried_rewrite({}, carried, fresh, 'event', ['Jack'], [])
    assert carried['_origin'] == 'carry_forward'
    assert carried['_origin_merged'] == ['writer_new']


def test_absorb_twin_records_origin():
    import row_hygiene as rh
    keep = {'title': 'Picture day', '_origin': 'published_calendar'}
    gone = {'title': 'Picture day', '_origin': 'writer_new'}
    rh.absorb_twin(keep, gone, 'event')
    assert keep['_origin_merged'] == ['writer_new']


def test_every_render_time_drop_leaves_its_origin_on_the_kept_row():
    import letter_standard as ls
    live = {'title': 'ECFS Homecoming', 'date': '2026-10-17', 'time': '11:30 AM',
            'child': 'Family', '_origin': 'carry_forward'}
    canceled = {'title': 'ECFS Homecoming canceled', 'date': '2026-10-17',
                'child': 'Family', '_origin': 'writer_new'}
    events, _actions, dropped = ls.one_fact_one_row([live, canceled], [], [], [])
    assert dropped
    assert len(events) == 1
    assert events[0]['_origin_merged'] == [
        'carry_forward' if events[0]['_origin'] == 'writer_new' else 'writer_new']


def test_game_grouping_records_the_folded_notes():
    parsed = {'events': [
        {'title': 'Team Harbor vs Tigers game', 'date': '2026-10-10',
         'time': '9:00 AM', 'child': 'Jack', '_origin': 'writer_new'},
        {'title': 'Bring Team Harbor post-game treats', 'date': '2026-10-10',
         'child': 'Jack', '_origin': 'carry_forward'}],
        'action_items': []}
    od._one_brain_group_game_occurrences(parsed)
    assert len(parsed['events']) == 1
    assert parsed['events'][0]['_origin_merged'] == ['carry_forward']


# ------------------------------------------------------------ the renderer
def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'parent@example.com'
    sender._v2_local_now_cache = datetime(2026, 10, 6, 7, 0)
    return sender


def _letter(tagged):
    def row(i, origin, **extra):
        out = {'title': f'Westside practice {i}', 'date': f'2026-10-{8 + i:02d}',
               'time': '4:30 PM', 'child': 'Jack', 'description': 'Bring water.',
               '_editorial_layer': 'worth_knowing', 'gmail_id': f'g{i:012x}',
               'source_subject': f'Subject {i}', 'event_id': f'e{i}'}
        out.update(extra)
        if tagged:
            out['_origin'] = origin
        return out
    events = [row(0, 'writer_new'),
              row(1, 'carry_forward', _origin_merged=['writer_new']
                  if tagged else None),
              row(2, 'published_calendar')]
    if not tagged:
        for e in events:
            e.pop('_origin_merged', None)
    actions = [{'task': 'Sign the form', 'deadline': '2026-10-09',
                'child': 'Lucie', 'description': 'Reply to the email.',
                '_editorial_layer': 'worth_knowing', 'gmail_id': 'a1',
                'source_subject': 'Form', 'item_id': 'a1',
                '_done_url': 'https://dailynest.io/done/a1',
                **({'_origin': 'reminder_memory'} if tagged else {})}]
    return {'_one_brain_two_layer': True, 'events': events,
            'action_items': actions, 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': []}


_ATTR = re.compile(r' data-dn-origin(?:-merged)?="[a-z_,]*"')


def test_the_renderer_emits_the_origin_attribute_on_every_row():
    html = _sender()._generate_html_v2(_letter(True), 4)
    rows = re.findall(r'<table class="dn-row"[^>]*>', html)
    assert len(rows) == 4
    joined = ' '.join(rows)
    for origin in ('writer_new', 'carry_forward', 'published_calendar',
                   'reminder_memory'):
        assert f'data-dn-origin="{origin}"' in joined
    assert 'data-dn-origin-merged="writer_new"' in joined
    assert joined.count('data-dn-origin-merged') == 1


def test_an_untagged_row_still_prints_a_tag():
    html = _sender()._generate_html_v2(_letter(False), 4)
    assert html.count('data-dn-origin="other"') == 4


def test_the_attribute_changes_nothing_a_parent_sees():
    tagged = _sender()
    plain = _sender()
    html_t = tagged._generate_html_v2(_letter(True), 4)
    text_t = tagged._generate_text(_letter(True), 4)
    html_p = plain._generate_html_v2(_letter(False), 4)
    text_p = plain._generate_text(_letter(False), 4)
    # the plain text twin is byte-identical
    assert text_t == text_p
    assert 'data-dn-origin' not in text_t
    # the HTML is byte-identical once the invisible attributes are removed
    assert _ATTR.sub('', html_t) == _ATTR.sub('', html_p)
    assert html_t.count('data-dn-one-brain-row="1"') == 4
    # the origin never appears as visible text
    visible = re.sub(r'<[^>]+>', ' ', html_t)
    assert 'carry_forward' not in visible and 'published_calendar' not in visible


def test_stored_copy_keeps_the_tags_and_the_mailed_copy_has_none():
    html_t = _sender()._generate_html_v2(_letter(True), 4)
    html_p = _sender()._generate_html_v2(_letter(False), 4)
    assert 'data-dn-origin' in html_t          # the copy we save
    mailed = letter_fit.mailed_html(html_t)
    assert 'data-dn-origin' not in mailed      # the copy Resend gets
    assert 'data-dn-origin' in html_t          # the caller's copy untouched
    # Resend's bytes equal what they were before the tags existed.
    assert mailed == letter_fit.mailed_html(html_p)
    assert mailed == _ATTR.sub('', html_t)
    assert letter_fit.mailed_bytes(html_t) == len(mailed.encode('utf-8'))


def test_origin_tags_are_stripped_even_with_the_fit_switch_off(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    html_t = _sender()._generate_html_v2(_letter(True), 4)
    assert 'data-dn-origin' in html_t
    assert 'data-dn-origin' not in letter_fit.mailed_html(html_t)


def test_the_safety_gate_and_qa_measure_the_same_bytes_with_or_without_tags():
    import digest_qa_checks
    import digest_safety_gate
    html_t = _sender()._generate_html_v2(_letter(True), 4)
    html_p = _sender()._generate_html_v2(_letter(False), 4)
    assert letter_fit.mailed_bytes(html_t) == letter_fit.mailed_bytes(html_p)
    tags = ' data-dn-origin="carry_forward" data-dn-origin-merged="writer_new"'
    row_tagged = '<table class="dn-row" data-dn-one-brain-row="1"%s></table>' % tags
    row_plain = '<table class="dn-row" data-dn-one-brain-row="1"></table>'
    # Letters sitting exactly on each tier edge: the verdicts do not move
    # when the tags are added (they are not counted by either check).
    for limit in (digest_safety_gate.MAJOR_BYTES,
                  digest_safety_gate.CATASTROPHIC_BYTES,
                  digest_qa_checks.GMAIL_CLIP_HTML_BYTES):
        shell = '<html><body>%s</body></html>'
        fill = limit - len((shell % row_plain).encode('utf-8'))
        for extra in (-1, 0, 1):
            body = 'y' * (fill + extra) + row_plain
            plain = shell % body
            tagged = plain.replace(row_plain, row_tagged)
            assert (letter_fit.mailed_bytes(tagged)
                    == letter_fit.mailed_bytes(plain))
            assert ([f.check_id for f in digest_safety_gate.check_size(tagged)]
                    == [f.check_id for f in digest_safety_gate.check_size(plain)])
            assert (digest_qa_checks.check_clip_size(tagged)
                    == digest_qa_checks.check_clip_size(plain))


def test_live_send_path_strips_before_the_provider_and_after_the_saved_copy():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sender_src = open(os.path.join(root, 'digest_sender.py')).read()
    web_src = open(os.path.join(root, 'web_server.py')).read()
    assert 'html_to_send = _letter_fit.mailed_html(html_to_send)' in sender_src
    assert 'html_body=_letter_fit.mailed_html(html_to_send)' in web_src
    # the printed-row log reads the final base_html, before any envelope strip
    log_at = sender_src.index('_row_origin_mod.log_printed(self.user_id, base_html)')
    assert log_at < sender_src.index(
        'html_to_send = _letter_fit.mailed_html(html_to_send)')


def test_attrs_html_only_prints_known_origins_escaped():
    row = {'_origin': '"><script>x</script>',
           '_origin_merged': ['writer_new', '"bad', 'carry_forward']}
    out = ro.attrs_html(row)
    assert out == (' data-dn-origin="other"'
                   ' data-dn-origin-merged="writer_new,carry_forward"')
    assert ro.attrs_html({'_origin': 'carry_forward'}) == \
        ' data-dn-origin="carry_forward"'


def test_printed_counts_read_the_final_html_and_the_log_names_only_counts(capsys):
    html = _sender()._generate_html_v2(_letter(True), 4)
    assert ro.printed_counts(html) == {
        'carry_forward': 1, 'published_calendar': 1,
        'reminder_memory': 1, 'writer_new': 1}
    ro.log_printed('user-uuid-1', html)
    out = capsys.readouterr().out
    line = [ln for ln in out.splitlines() if ln.startswith('[row-origin]')]
    assert line == ["[row-origin] user=user-uuid-1 counts={'carry_forward': 1, "
                    "'published_calendar': 1, 'reminder_memory': 1, "
                    "'writer_new': 1}"]
    assert 'Westside' not in line[0]
    ro.log_printed('u', '<html>no rows</html>')
    assert '[row-origin]' not in capsys.readouterr().out


def test_a_prep_to_do_folded_into_an_event_line_records_its_origin(monkeypatch):
    monkeypatch.setenv('TODO_LAYOUT_V2', '1')
    parsed = {'_one_brain_two_layer': True, 'summary': '',
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
              'events': [{'title': 'Field trip to the zoo', 'date': '2026-10-09',
                          'child': 'Jack', 'event_id': 'e1', 'gmail_id': 'g1',
                          'source_subject': 'Zoo', '_origin': 'writer_new',
                          '_editorial_layer': 'worth_knowing'}],
              'action_items': [{'task': 'Pack a lunch for the zoo trip',
                                'deadline': '2026-10-09', 'child': 'Jack',
                                'related_event_title': 'Field trip to the zoo',
                                'item_id': 'a1', 'gmail_id': 'g2',
                                'source_subject': 'Zoo lunch',
                                '_origin': 'carry_forward',
                                '_done_url': 'https://dailynest.io/done/a1',
                                '_editorial_layer': 'worth_knowing'}]}
    html = _sender()._generate_html_v2(parsed, 2)
    assert 'Pack a lunch' in html
    assert html.count('data-dn-one-brain-row="1"') == 1
    assert 'data-dn-origin-merged="carry_forward"' in html


# ------------------------------------------------------------ persisted letter
def test_persist_stamps_unset_rows_and_no_longer_logs_there(capsys):
    from unittest.mock import MagicMock
    db = MagicMock()
    db.add_pending_event.return_value = 'event-1'
    db.add_action_item.return_value = 'action-1'
    parsed = {'_one_brain_two_layer': True,
              'events': [{'title': 'Picnic', 'date': '2026-10-09',
                          'child': 'Jack', '_empty_fill': True,
                          '_editorial_layer': 'worth_knowing'},
                         {'title': 'Chess', 'date': '2026-10-10',
                          'child': 'Jack', '_origin': 'writer_new',
                          '_editorial_layer': 'worth_knowing'}],
              'action_items': []}
    out = od.persist_one_brain_letter(db, 'u-123', parsed, '')
    assert [e['_origin'] for e in out['events']] == ['empty_fill', 'writer_new']
    assert '[row-origin]' not in capsys.readouterr().out
