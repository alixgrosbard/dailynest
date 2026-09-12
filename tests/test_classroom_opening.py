import os
from datetime import datetime
from unittest.mock import MagicMock

import classroom_opening as co
import oneshot_digest
from digest_sender import signed_email_url


def _email(gid, subject, body, sender='teacher@example.org'):
    return {'gmail_id': gid, 'subject': subject, 'body': body, 'sender': sender,
            'mailbox': 'parent@example.com',
            'internalDate': '2026-09-11T14:00:00+00:00'}


def _candidate(subject='Room 2 Friday News', num=1, child='Maya'):
    return {
        'paragraph': 'Maya’s class explored shadows and made sun prints this week.',
        'child': child,
        'source_subject': subject,
        'source_email_num': num,
        'source_quote': 'explored shadows and made sun prints',
        'source_received_at': '2026-09-11T14:00:00+00:00',
        'photo_urls': ['https://photos.example.org/room-2'],
    }


def test_resolve_requires_exact_quote_and_subject_proof(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    emails = [
        _email('m1', 'Room 2 Friday News', 'We explored shadows and made sun prints. https://photos.example.org/room-2'),
        _email('m2', 'Room 3 Friday News', 'We planted bean seeds.'),
    ]
    got = co.resolve_candidates([_candidate()], emails, ['Maya'])
    assert got == [{
        'paragraph': 'Maya’s class explored shadows and made sun prints this week.',
        'child': 'Maya',
        'source_subject': 'Room 2 Friday News',
        'source_email_id': 'm1',
        'source_mailbox': 'parent@example.com',
        'source_quote': 'explored shadows and made sun prints',
        'source_received_at': '2026-09-11T14:00:00+00:00',
        'photo_urls': ['https://photos.example.org/room-2'],
    }]


def test_duplicate_subject_siblings_do_not_collide_and_unknown_stays_unknown(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    emails = [
        _email('m1', 'Weekly Classroom News', 'Maya explored shadows and made sun prints.'),
        _email('m2', 'Weekly Classroom News', 'Leo planted bean seeds and measured them.'),
    ]
    maya = _candidate(subject='Weekly Classroom News', child='Maya')
    unknown = dict(_candidate(subject='Weekly Classroom News', num=2, child='Not On Roster'),
                   paragraph='The class planted bean seeds.',
                   source_quote='planted bean seeds and measured them')
    got = co.resolve_candidates([maya, unknown], emails, ['Maya', 'Leo'])
    assert [row['source_email_id'] for row in got] == ['m1', 'm2']
    assert got[1]['child'] == 'Unknown'
    assert co.source_key('u1', got[0]) != co.source_key('u1', got[1])


def test_links_allow_https_only(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    row = _candidate()
    row['photo_urls'] = [
        'https://photos.example.org/album', 'javascript:alert(1)',
        'http://photos.example.org/insecure', 'https://photos.example.org/album']
    got = co.resolve_candidates(
        [row], [_email('m1', row['source_subject'], row['source_quote'] + ' https://photos.example.org/album')], ['Maya'])
    assert got[0]['photo_urls'] == ['https://photos.example.org/album']


def test_flag_off_is_byte_empty(monkeypatch):
    monkeypatch.delenv('CLASSROOM_OPENINGS_ENABLED', raising=False)
    assert co.resolve_candidates([_candidate()], [
        _email('m1', 'Room 2 Friday News', 'explored shadows and made sun prints')
    ], ['Maya']) == []
    assert co.render_html({'_classroom_openings': [_candidate()]}, None, 'u1',
                          'https://dailynest.io') == ''


class _Receipts:
    def __init__(self, seen=(), history=()):
        self.seen = set(seen)
        self.history = list(history)

    def get_classroom_opening_receipts(self, user_id, keys):
        return {key for key in keys if key in self.seen}

    def get_user_digest_history(self, user_id, limit):
        return self.history[:limit]


def test_any_weekday_and_next_digest_suppression_keeps_rows(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='m1', source_mailbox='parent@example.com')
    parsed = {'_classroom_openings': [opening],
              'action_items': [{'task': 'Return the permission slip'}]}
    html = co.render_html(parsed, _Receipts(), 'u1', 'https://dailynest.io')
    assert 'Maya’s class explored shadows' in html
    assert 'See the classroom photos' in html
    key = co.source_key('u1', opening)
    assert co.receipt_marker(key) in html
    assert co.render_html(parsed, _Receipts([key]), 'u1',
                          'https://dailynest.io') == ''
    assert parsed['action_items'] == [{'task': 'Return the permission slip'}]


def test_frozen_choice_does_not_reread_receipts_between_recipients(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='m1', source_mailbox='parent@example.com')
    parsed = {'_classroom_openings': [opening]}
    db = _Receipts()
    frozen = co.freeze_for_send(parsed, db, 'u1', 'https://dailynest.io')
    db.seen.add(co.source_key('u1', opening))
    assert co.render_html(parsed, db, 'u1', 'https://dailynest.io', frozen=frozen) == frozen['html']


def test_history_failure_suppresses_opening_without_marking(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='m1', source_mailbox='parent@example.com')
    class Broken:
        def get_classroom_opening_receipts(self, user_id, keys):
            raise RuntimeError('db unavailable')
    assert co.freeze_for_send({'_classroom_openings': [opening]}, Broken(), 'u1',
                              'https://dailynest.io') == {'html': '', 'text': ''}


def test_successful_digest_log_atomically_records_receipt(tmp_path):
    from database import Database
    db = Database(db_path=str(tmp_path / 'receipts.db'))
    uid = db.create_user('parent@example.com', 'g-parent', 'Parent')
    key = 'a' * 64
    assert db.get_classroom_opening_receipts(uid, [key]) == set()
    db.log_digest(1, 0, f'<html>{co.receipt_marker(key)}</html>', user_id=uid)
    assert db.get_classroom_opening_receipts(uid, [key]) == {key}


def test_normalization_preserves_writer_candidate_for_source_resolution(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    parsed = oneshot_digest._normalize_parsed({
        'events': [], 'action_items': [], 'classroom_openings': [_candidate()]},
        [{'name': 'Maya'}], one_brain=True)
    assert parsed['_classroom_opening_candidates'][0]['paragraph'].startswith(
        'Maya’s class')


def test_flag_off_does_not_change_writer_prompt(monkeypatch):
    monkeypatch.delenv('CLASSROOM_OPENINGS_ENABLED', raising=False)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [{'name': 'Maya'}],
        [_email('m1', 'Room 2 Friday News', 'A normal update')], '2026-09-11')
    assert 'classroom_openings' not in prompt
    assert 'Rules:\n1. Calendar first:' in prompt
    assert 'Rules:\n\n1. Calendar first:' not in prompt


def test_duplicate_candidate_key_renders_once_and_future_source_is_rejected(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='m1',
                   source_mailbox='parent@example.com')
    parsed = {'_classroom_openings': [opening, dict(opening)]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-11T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 1
    opening['source_received_at'] = '2026-09-12T14:00:00+00:00'
    assert co.freeze_for_send({'_classroom_openings': [opening]}, _Receipts(),
                              'u1', 'https://dailynest.io',
                              now='2026-09-11T15:00:00+00:00')['html'] == ''


def test_photo_url_must_be_exact_token_in_source(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    row = _candidate()
    row['photo_urls'] = ['https://photos.example.org/album']
    got = co.resolve_candidates([row], [_email(
        'm1', row['source_subject'], row['source_quote']
        + ' https://photos.example.org/album-longer')], ['Maya'])
    assert got[0]['photo_urls'] == []


def test_both_oneshot_renderers_put_opening_before_normal_action(tmp_path, monkeypatch):
    from database import Database
    from digest_sender import DigestSender
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    db = Database(str(tmp_path / 'render.db'))
    uid = db.create_user('render@example.com', 'g-render', 'Pat')
    sender = DigestSender(MagicMock(), 'https://dailynest.io', db, user_id=uid)
    sender._oneshot_read_only = True
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._force_todo_surface = True
    sender._force_static_digest_body = True
    sender._v2_local_now_cache = datetime.fromisoformat('2026-09-11T15:00:00+00:00')
    opening = dict(_candidate(), source_email_id='m1',
                   source_mailbox='render@example.com')
    parsed = {
        'summary': 'Ordinary generated summary that should be replaced.',
        'events': [],
        'action_items': [{'task': 'Return the permission slip', 'child': 'Maya',
                          'parent_actionable': 1, 'gmail_id': 'm1'}],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_classroom_openings': [opening],
    }
    for one_brain in (False, True):
        candidate = dict(parsed)
        if one_brain:
            candidate['_one_brain_two_layer'] = True
        html = sender._generate_html_v2(candidate, 1)
        text = sender._generate_text(candidate, 1)
        assert html.index('From Maya’s classroom') < html.rindex('Return the permission slip')
        assert text.index('From Maya’s classroom') < text.index('Return the permission slip')
        assert 'Ordinary generated summary that should be replaced.' not in html
        assert 'Ordinary generated summary that should be replaced.' not in text


def test_seen_or_flag_off_opening_does_not_bypass_empty_hold():
    parsed = {'events': [], 'action_items': [], '_classroom_openings': [_candidate()],
              '_classroom_opening_eligible': False}
    held = oneshot_digest.hold_if_still_empty(parsed)
    assert held.get('error') == oneshot_digest.EMPTY_LETTER_HOLD_ERROR


def test_old_last_send_does_not_make_spring_newsletter_fresh(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='spring',
                   source_mailbox='parent@example.com',
                   source_received_at='2026-05-15T14:00:00+00:00')
    db = _Receipts(history=[{'sent_at': '2026-05-01T14:00:00+00:00'}])
    assert co.freeze_for_send({'_classroom_openings': [opening]}, db, 'u1',
                              'https://dailynest.io',
                              now='2026-09-11T15:00:00+00:00')['html'] == ''


def test_unrelated_digest_after_friday_update_does_not_consume_saturday_opening(
        monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='friday-class',
                   source_mailbox='parent@example.com',
                   source_received_at='2026-09-11T14:00:00+00:00')
    db = _Receipts(history=[{'sent_at': '2026-09-11T22:00:00+00:00'}])
    html = co.freeze_for_send({'_classroom_openings': [opening]}, db, 'u1',
                              'https://dailynest.io',
                              now='2026-09-12T13:00:00+00:00')['html']
    assert 'Maya’s class explored shadows' in html


def _opening(child, subject, paragraph, quote, eid, photo_urls=None, num_offset=0):
    return {
        'paragraph': paragraph,
        'child': child,
        'source_subject': subject,
        'source_email_id': eid,
        'source_mailbox': f'parent{num_offset}@example.com',
        'source_quote': quote,
        'source_received_at': '2026-09-12T14:00:00+00:00',
        'photo_urls': photo_urls or [],
    }


def test_alix_saturday_fixture_groups_into_two_boxes_lucie_then_jack(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    lucie_1 = _opening(
        'Lucie', 'Pre-K Weekly Update',
        "Lucie's Pre-K class had a full second day: they made placemats to "
        "get ready for lunch, explored paint sticks at the art table, and "
        "talked through Monday's schedule. They also found Pete the Cat in "
        "the bathroom and practiced washing hands, a hunt Veronica says you "
        "may hear about all weekend.",
        'quote a', 'lucie-1')
    lucie_2 = _opening(
        'Lucie', 'Pre-K Weekly Update',
        "Lucie's Pre-K teachers said they had an absolutely wonderful day "
        "and sent start-of-year reminders rather than a learning recap.",
        'quote b', 'lucie-2', num_offset=1)
    jack_1 = _opening(
        'Jack', '2S Weekly Update',
        "Jack's 2S teachers welcomed families after the first two days and "
        "asked anyone who hasn't yet to confirm a permanent dismissal plan, "
        "send two photos, and book a 10-minute intake. Dismissal is 3:10 "
        "p.m. on the southwest side of 63rd Street, with daily P.E. shoes "
        "and a locker sweater; they also shared a class photo gallery.",
        'quote c', 'jack-1', photo_urls=['https://photos.example.org/2s'],
        num_offset=2)
    jack_2 = _opening(
        'Jack', '2S Weekly Update',
        "Jack's 2S class had a wonderful first day of school. The students "
        "did a great job settling in and were excited to see their "
        "classmates and start the year together.",
        'quote d', 'jack-2', num_offset=3)
    jack_3 = _opening(
        'Jack', '2S Weekly Update',
        "2S class parents Ukeme and Sandra wrote to introduce themselves "
        "and to share start-of-year reminders for families. There was no "
        "recap of what the children learned or did in class.",
        'quote e', 'jack-3', num_offset=4)
    parsed = {'_classroom_openings': [lucie_1, lucie_2, jack_1, jack_2, jack_3]}
    frozen = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                                now='2026-09-12T15:00:00+00:00')
    html = frozen['html']
    assert html.count('data-dn-classroom-opening="1"') == 2
    assert html.index('Lucie’s classroom') < html.index('Jack’s classroom')
    for opening in (lucie_1, lucie_2, jack_1, jack_2, jack_3):
        assert html.count(html_escape(opening['paragraph'])) == 1
    assert 'See the classroom photos' in html
    assert 'https://photos.example.org/2s' in html
    assert html.count('<!--dn-classroom-opening:') == 5
    assert html.count('See the teacher') == 5


def html_escape(text):
    import html as _html
    return _html.escape(text)


def test_same_child_conflicting_rooms_makes_two_boxes_both_paragraphs_kept(
        monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    room2 = _opening('Maya', 'Room 2 Weekly Update',
                     'Room 2 explored shadows this week.', 'q1', 'r2')
    room3 = _opening('Maya', 'Room 3 Weekly Update',
                     'Room 3 planted bean seeds this week.', 'q2', 'r3',
                     num_offset=1)
    parsed = {'_classroom_openings': [room2, room3]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 2
    assert 'explored shadows' in html
    assert 'planted bean seeds' in html


def test_unlabeled_does_not_block_a_later_room_split(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    room2 = _opening('Maya', 'Room 2 Weekly Update',
                     'Room 2 explored shadows this week.', 'q1', 'r2')
    unlabeled = _opening('Maya', 'Weekly Update',
                         'Maya had a wonderful day today.', 'q2', 'u1',
                         num_offset=1)
    room3 = _opening('Maya', 'Room 3 Weekly Update',
                     'Room 3 planted bean seeds this week.', 'q3', 'r3',
                     num_offset=2)
    parsed = {'_classroom_openings': [room2, unlabeled, room3]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 2
    assert 'explored shadows' in html
    assert 'wonderful day' in html
    assert 'planted bean seeds' in html


def test_duplicate_paragraph_still_keeps_every_source_link(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    first = _opening('Maya', 'Weekly Update',
                     'Maya explored shadows this week.', 'q1', 'dup-1',
                     photo_urls=['https://photos.example.org/one'])
    twin = _opening('Maya', 'Weekly Update',
                    'Maya explored shadows this week.', 'q2', 'dup-2',
                    photo_urls=['https://photos.example.org/two'],
                    num_offset=1)
    parsed = {'_classroom_openings': [first, twin]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 1
    assert html.count(html_escape('Maya explored shadows this week.')) == 1
    assert html.count('<!--dn-classroom-opening:') == 2
    assert html.count('See the teacher') == 2
    assert 'https://photos.example.org/one' in html
    assert 'https://photos.example.org/two' in html


def test_same_child_one_labeled_one_unlabeled_merges_into_one_box(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    labeled = _opening('Maya', '2S Weekly Update',
                       'The 2S class explored shadows this week.', 'q1', 'l1')
    unlabeled = _opening('Maya', 'Weekly Update',
                         'Maya had a wonderful day today.', 'q2', 'l2',
                         num_offset=1)
    parsed = {'_classroom_openings': [labeled, unlabeled]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 1
    assert 'explored shadows' in html
    assert 'wonderful day' in html


def test_named_child_does_not_merge_with_unknown(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    named = _opening('Maya', 'Weekly Update',
                     'Maya explored shadows this week.', 'q1', 'n1')
    unknown = _opening('Unknown', 'Weekly Update',
                       'The class planted bean seeds.', 'q2', 'n2',
                       num_offset=1)
    parsed = {'_classroom_openings': [named, unknown]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 2
    assert 'From Maya’s classroom' in html
    assert 'From the classroom' in html


def test_three_conflicting_rooms_fold_third_into_second_box_all_facts_kept(
        monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    room2 = _opening('Maya', 'Room 2 Weekly Update',
                     'Room 2 explored shadows this week.', 'q1', 'r2')
    room3 = _opening('Maya', 'Room 3 Weekly Update',
                     'Room 3 planted bean seeds this week.', 'q2', 'r3',
                     num_offset=1)
    room4 = _opening('Maya', 'Room 4 Weekly Update',
                     'Room 4 painted with watercolors this week.', 'q3', 'r4',
                     num_offset=2)
    parsed = {'_classroom_openings': [room2, room3, room4]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 2
    assert 'explored shadows' in html
    assert 'planted bean seeds' in html
    assert 'painted with watercolors' in html


def test_identity_ignores_ordinals_times_and_first_names(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    jack_1 = _opening(
        'Jack', '2S Weekly Update',
        "Dismissal is 3:10 p.m. on the southwest side of 63rd Street.",
        'q1', 'j1')
    jack_2 = _opening(
        'Jack', '2S Weekly Update',
        "2S class parents Ukeme and Sandra wrote to introduce themselves, "
        "and Veronica says you may hear about it all weekend.",
        'q2', 'j2', num_offset=1)
    parsed = {'_classroom_openings': [jack_1, jack_2]}
    html = co.freeze_for_send(parsed, _Receipts(), 'u1', 'https://dailynest.io',
                              now='2026-09-12T15:00:00+00:00')['html']
    assert html.count('data-dn-classroom-opening="1"') == 1


def test_single_opening_html_stays_byte_identical_shape(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    opening = dict(_candidate(), source_email_id='m1',
                   source_mailbox='parent@example.com')
    parsed = {'_classroom_openings': [opening]}
    html = co.render_html(parsed, _Receipts(), 'u1', 'https://dailynest.io')
    key = co.source_key('u1', opening)
    expected = (
        co.receipt_marker(key)
        + '<div data-dn-classroom-opening="1" style="margin:24px 0 26px;'
          'padding:18px 20px;background:#FDF8F3;border-left:3px solid #E8726A;'
          'font-family:Nunito,Arial,sans-serif;color:#2A2A33;">'
        + '<div style="font-size:12px;font-weight:800;color:#E8726A;'
          'letter-spacing:1.5px;text-transform:uppercase;margin-bottom:7px;">'
          'From Maya’s classroom</div>'
        + '<div style="font-family:Fraunces,Georgia,serif;font-size:20px;'
          'line-height:1.35;">Maya\u2019s class explored shadows and made '
          'sun prints this week.</div>'
        + '<div style="margin-top:10px;font-size:12px;">'
          '<a href="https://photos.example.org/room-2" style="color:#4A7AE5;'
          'text-decoration:none;font-weight:700;">See the classroom '
          'photos</a> &middot; '
          f'<a href="{html_escape(signed_email_url("https://dailynest.io", "u1", "m1"))}" '
          'style="color:#4A7AE5;text-decoration:none;font-weight:700;">'
          'See the teacher’s email</a></div></div>')
    assert html == expected


def test_raw_two_day_gather_includes_already_processed_friday_source(monkeypatch):
    import auth
    import gmail_client
    queries = []

    class _Request:
        def __init__(self, payload):
            self.payload = payload
        def execute(self):
            return self.payload

    class _Messages:
        def list(self, **kwargs):
            queries.append(kwargs['q'])
            return _Request({'messages': [{'id': 'processed-friday'}]})

    class _Users:
        def messages(self):
            return _Messages()

    class _Service:
        def users(self):
            return _Users()

    class _Gmail:
        def __init__(self, credentials):
            self.service = _Service()
        def _get_email_details(self, mid):
            return {'sender': 'Teacher <teacher@example.org>',
                    'subject': 'Friday classroom update',
                    'date': 'Fri, 11 Sep 2026 10:00:00 -0400',
                    'body': 'The class built bridges.'}

    monkeypatch.setattr(auth, 'get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(gmail_client, 'GmailClient', _Gmail)
    gathered = oneshot_digest._fetch_window_emails('u1', days=2)
    assert [row['gmail_id'] for row in gathered] == ['processed-friday']
    assert queries and 'after:' in queries[0]
    assert 'processed' not in queries[0].lower()
