import os
from datetime import datetime
from unittest.mock import MagicMock

import pytest

import classroom_opening as co
import oneshot_digest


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
    # Received an hour ago: a fixed date ages out of the 7-day window and
    # turned this test red on its own a week after it was written.
    from datetime import datetime, timedelta, timezone
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    opening = dict(_candidate(), source_email_id='m1', source_mailbox='parent@example.com',
                   source_received_at=recent)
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


def test_parked_letter_release_records_receipt(tmp_path):
    """A pre-built letter that mails later must also mark its classroom
    paragraph delivered, or it replays the next day (Sept 22-23)."""
    from database import Database
    db = Database(db_path=str(tmp_path / 'held.db'))
    uid = db.create_user('parent@example.com', 'g-parent', 'Parent')
    key = 'b' * 64
    html = f'<html>{co.receipt_marker(key)}<p>letter</p></html>'
    hold_id = db.create_held_digest(uid, 'parent@example.com',
                                    reasons='advance_snapshot|{}', html=html)
    assert db.get_classroom_opening_receipts(uid, [key]) == set()
    db.log_held_digest_once(hold_id, user_id=uid, email_count=1,
                            items_extracted=1, content=html)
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


def _classroom_prompt(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [{'name': 'Maya'}],
        [_email('m1', 'Classroom update', 'A source-backed update')],
        '2026-09-11')
    return ' '.join(prompt.split())


def test_classroom_prompt_makes_openings_optional_and_useful(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert 'optional source-backed classroom insight' in prompt
    assert 'learned, made, read, practiced, or reached a social milestone' in prompt
    assert 'class life' in prompt
    assert 'Skip housekeeping' in prompt
    assert 'concrete classroom experience' in prompt
    assert 'consequential parent context' not in prompt
    assert 'not already fully conveyed by the normal event and action rows' not in prompt
    assert 'for every current teacher or classroom update, emit one' not in prompt


def test_classroom_prompt_omits_empty_and_meta_openings(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    for excluded in ('thank-you or weekend wishes',
                     'meal plan or newsletter-posted notice',
                     'class-parent introduction', 'link-only ping',
                     'thin welcome', 'photos-were-posted-to-the-gallery'):
        assert excluded in prompt
    assert 'Never write meta-commentary' in prompt
    for forbidden in ('no learning recap', 'logistics-only',
                      'email does not contain'):
        assert forbidden in prompt
    assert 'A photo or gallery link may accompany a substantive classroom narrative' in prompt
    assert 'cannot create an opening by itself' in prompt


def test_classroom_prompt_preserves_specific_teacher_voice_without_fake_quote(
        monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert 'Preserve specific teacher language such as “we,” “our,”' in prompt
    assert '“our mathematicians”' in prompt
    assert 'Do not flatten vivid source language into generic school prose' in prompt
    assert 'Do not present a paraphrase as a verbatim teacher quote' in prompt


def test_classroom_prompt_requires_separate_classroom_requests(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert 'Every distinct classroom ask is its own action_item' in prompt
    assert 'two photos' in prompt
    assert 'contact-routing details' in prompt
    assert 'Do not fold two asks into one row' in prompt


def test_classroom_prompt_keeps_real_actions_and_portal_followups(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert 'Keep important logistics as normal event or action rows' in prompt
    assert 'required form, test result, or urgent notice' in prompt
    assert 'specific follow-up action and state the uncertainty' in prompt
    assert 'Do not turn ads or optional generic program offers' in prompt
    assert 'enrolled activities, real requests, deadlines, baby care' in prompt
    assert 'school closures' in prompt
    assert 'kid-relevant events, important logistics, or learning insights' in prompt
    assert 'even when they have no action' in prompt
    assert 'Every distinct real request stays in normal rows' in prompt
    assert 'conditional forms and photo requests' in prompt
    assert 'teacher, office, attendance, bus, and medical contact routing' in prompt
    assert 'recurring pickup and checkout instructions' in prompt
    assert 'daily gear and every intake option' in prompt
    assert 'Do not invent a deadline' in prompt
    assert 'A photo request is an action; a photo gallery is only a link' in prompt
    assert 'Preserve standing follow-up and contingency instructions separately' in prompt
    assert 'from an initial one-time form' in prompt
    assert 'Use a concise natural task title' in prompt
    assert 'Put conditions and detailed routing in its description' in prompt
    assert 'Never leave a dangling clause' in prompt


def test_one_brain_treats_stored_open_todos_as_candidates_not_forced_rows(
        monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [{'name': 'Maya'}],
        [_email('m1', 'Classroom update', 'A source-backed update')],
        '2026-09-11', one_brain_override=True,
        remember_block='OPEN TO-DOS (candidates for action_items):\n'
                       '- Read generic newsletter\n- Submit required health form\n')
    flat = ' '.join(prompt.split())
    assert 'OPEN TO-DOS are candidates, not automatic rows' in flat
    assert 'still-relevant obligations, deadlines, required forms, and medical follow-ups' in flat
    assert 'generic promotion, empty read-notice, duplicate, or already handled' in flat
    assert 'Sparse context is not proof that an item is completed or optional' in flat
    assert 'OPEN TO-DOS that are still true MUST appear' not in flat


def test_prompt_deduplicates_only_source_proven_schedule_changes(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert 'Reconcile an explicit schedule change only when the source proves' in prompt
    assert 'Preserve distinct events, children, and institutions' in prompt
    assert 'Conflicting times without clear supersession' in prompt
    assert 'state the uncertainty' in prompt
    assert 'Keep each date and time with its named activity' in prompt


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


def test_three_updates_for_same_child_render_one_paragraph_and_consume_all(
        monkeypatch):
    """Founder 2026-09-26: one paragraph per kid, at most. The newest
    update wins; the older ones are consumed so they never replay."""
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    openings = [
        dict(_candidate(), paragraph='Monday exact writer paragraph.',
             source_email_id='m1', source_mailbox='parent@example.com',
             source_received_at='2026-09-07T14:00:00+00:00',
             photo_urls=['https://photos.example.org/first']),
        dict(_candidate(), paragraph='Friday recap writer paragraph.',
             child=' maya ',
             source_email_id='m3', source_mailbox='parent@example.com',
             source_received_at='2026-09-11T14:00:00+00:00',
             photo_urls=['https://photos.example.org/friday']),
        dict(_candidate(), paragraph='Wednesday exact writer paragraph.',
             child='MAYA',
             source_email_id='m2', source_mailbox='parent@example.com',
             source_received_at='2026-09-09T14:00:00+00:00',
             photo_urls=[]),
    ]

    frozen = co.freeze_for_send(
        {'_classroom_openings': openings}, _Receipts(), 'u1',
        'https://dailynest.io', now='2026-09-11T15:00:00+00:00')

    assert frozen['html'].count('data-dn-classroom-opening="1"') == 1
    assert frozen['html'].count('From Maya’s classroom') == 1
    assert frozen['text'].count('From Maya’s classroom') == 1
    assert 'Friday recap writer paragraph.' in frozen['html']
    assert 'Friday recap writer paragraph.' in frozen['text']
    for stale in ('Monday exact writer paragraph.',
                  'Wednesday exact writer paragraph.'):
        assert stale not in frozen['html']
        assert stale not in frozen['text']
    assert '/email/m3' in frozen['html']
    assert '/email/m1' not in frozen['html']
    assert 'https://photos.example.org/friday' in frozen['html']
    assert 'https://photos.example.org/first' not in frozen['html']
    for row in openings:
        assert co.receipt_marker(co.source_key('u1', row)) in frozen['html']
    assert co.receipt_keys(frozen['html']) == {
        co.source_key('u1', row) for row in openings}


def test_children_and_unknown_render_in_independent_boxes_after_receipt_filter(
        monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    maya_seen = dict(_candidate(), paragraph='Already delivered Maya update.',
                     source_email_id='maya-seen', source_mailbox='parent@example.com')
    maya_fresh = dict(_candidate(), paragraph='Fresh Maya update.',
                      source_email_id='maya-fresh', source_mailbox='parent@example.com')
    leo = dict(_candidate(child='Leo'), paragraph='Fresh Leo update.',
               source_email_id='leo-fresh', source_mailbox='parent@example.com')
    unknown = dict(_candidate(child='Unknown'), paragraph='Unattributed class update.',
                   source_email_id='unknown-fresh', source_mailbox='parent@example.com')

    frozen = co.freeze_for_send(
        {'_classroom_openings': [maya_seen, maya_fresh, leo, unknown]},
        _Receipts([co.source_key('u1', maya_seen)]), 'u1',
        'https://dailynest.io', now='2026-09-11T15:00:00+00:00')

    assert frozen['html'].count('data-dn-classroom-opening="1"') == 3
    assert 'Already delivered Maya update.' not in frozen['html']
    assert 'Fresh Maya update.' in frozen['html']
    assert 'Fresh Leo update.' in frozen['html']
    assert 'Unattributed class update.' in frozen['html']
    assert frozen['html'].count('From Maya’s classroom') == 1
    assert frozen['html'].count('From Leo’s classroom') == 1
    assert frozen['html'].count('From the classroom') == 1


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


def test_paragraph_is_useful_keeps_learning_and_logistics_rejects_empty_meta():
    # Keep: real learning recap.
    assert co.paragraph_is_useful(
        'Maya’s Pre-K class had a full second day: they made placemats to '
        'get ready for lunch, explored paint sticks at the art table, and '
        'talked through Monday’s schedule. They also found Pete the Cat in '
        'the bathroom and practiced washing hands.')
    # Keep: useful logistics with a concrete ask, time, and item.
    assert co.paragraph_is_useful(
        'Leo’s 2S teachers welcomed families after the first two days and '
        'asked anyone who hasn’t yet to confirm a permanent dismissal plan, '
        'send two photos, and book a 10-minute intake. Dismissal is 3:10 '
        'p.m. on the southwest side of 63rd Street, with daily P.E. shoes '
        'and a locker sweater; they also shared a class photo gallery.')
    # Keep: honest uncertainty that still names a concrete thing.
    assert co.paragraph_is_useful(
        'The note mentioned a field trip but did not name the day.')
    # Keep: pointer plus a real fact.
    assert co.paragraph_is_useful(
        'See the photos — the class made sun prints.')
    # Keep: concrete logistics.
    assert co.paragraph_is_useful('Picture Day is Thursday. Wear a blue shirt.')
    assert co.paragraph_is_useful('Library books are due Monday.')
    assert co.paragraph_is_useful('No school Friday for a teacher workday.')
    # Keep: a named book is a recap, not "read the newsletter."
    assert co.paragraph_is_useful('They read Pete the Cat and sang the hello song.')
    assert co.paragraph_is_useful("They talked through Monday’s schedule.")

    # Reject: blank.
    assert not co.paragraph_is_useful('')
    assert not co.paragraph_is_useful('   ')
    # Reject: empty first-day fluff.
    assert not co.paragraph_is_useful(
        'Leo’s 2S class had a wonderful first day of school. The students '
        'did a great job settling in and were excited to see their '
        'classmates and start the year together.')
    # Reject: meta about a missing recap.
    assert not co.paragraph_is_useful(
        'Maya’s Pre-K teachers said they had an absolutely wonderful day '
        'and sent start-of-year reminders rather than a learning recap.')
    # Reject: intro plus explicit no-recap commentary.
    assert not co.paragraph_is_useful(
        '2S class parents wrote to introduce themselves and to share '
        'start-of-year reminders for families. There was no recap of what '
        'the children learned or did in class.')
    # Reject: generic pointers.
    assert not co.paragraph_is_useful("See this week's classroom newsletter for more.")
    assert not co.paragraph_is_useful('Check the email for details.')
    assert not co.paragraph_is_useful('The teacher sent a Friday update.')
    # Reject: thin welcome and gallery-posted notice with no class life.
    assert not co.paragraph_is_useful(
        'Leo’s 2S teachers welcomed families after the first two days and '
        'shared a class photo gallery.')
    assert not co.paragraph_is_useful(
        'Teachers posted photos to the classroom gallery.')
    # Keep: a separate photo ask or contact-routing detail is a real request.
    assert co.paragraph_is_useful(
        'If you have not already, please send two photos of Leo.')
    assert co.paragraph_is_useful(
        'Email the classroom parents with questions, or contact the 2S team.')
    # Keep: named class-life work even when classmates are mentioned.
    assert co.paragraph_is_useful(
        'Maya’s class launched the investigation Our Classroom Community, '
        'with a focus question about names. They are getting to know their '
        'classmates.')
    assert co.paragraph_is_useful(
        'The class held community talks to listen and reflect on the 25th '
        'anniversary of 9/11.')
    assert co.paragraph_is_useful(
        'Second grade started morning circle, a world-map corner, and '
        'All About Me bags this week.')
    # Reject: great-start / wonderful-job with no class life.
    assert not co.paragraph_is_useful(
        'The class is off to a great start. They did a great job learning '
        'the routines and a wonderful job on their work.')
    # Reject: summer catch-up and practicing routines are not a recap.
    assert not co.paragraph_is_useful(
        'Teachers used the first week for summer catch-up, practicing '
        'classroom routines, and talking about how to encourage and support '
        'each other so they grow in math.')


def test_resolve_drops_empty_meta_and_newsletter_pointers(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    fluff = dict(_candidate(subject='2S Weekly News', num=1),
                 paragraph='Leo’s 2S class had a wonderful first day of school. '
                           'The students did a great job settling in and were '
                           'excited to see their classmates and start the year '
                           'together.',
                 source_quote='wonderful first day of school')
    pointer = dict(_candidate(subject='2S Weekly News', num=1),
                   paragraph="See this week's classroom newsletter for more.",
                   source_quote='classroom newsletter for more')
    emails = [_email('m1', '2S Weekly News',
                     'It was a wonderful first day of school. The students did '
                     'a great job settling in and were excited to see their '
                     'classmates and start the year together. See this week\'s '
                     'classroom newsletter for more.')]
    assert co.resolve_candidates([fluff], emails, ['Leo']) == []
    assert co.resolve_candidates([pointer], emails, ['Leo']) == []


def test_resolve_keeps_learning_recap_and_drops_logistics_only(monkeypatch):
    """A pure ask-list (dismissal time + send photos + book an intake, and
    nothing else about the child's day) is logistics-only and is now
    dropped: the prompt already turns each of those asks into its own
    to-do row, so repeating them as the opening paragraph is redundant.
    Only the real recap survives."""
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    recap = dict(_candidate(subject='Pre-K Friday News', num=1, child='Maya'))
    logistics = dict(
        _candidate(subject='2S Weekly News', num=2, child='Leo'),
        paragraph='Dismissal is 3:10 p.m.; please send two photos and book a '
                  '10-minute intake.',
        source_quote='Dismissal is 3:10 p.m.')
    emails = [
        _email('m1', 'Pre-K Friday News',
               'We explored shadows and made sun prints. '
               'https://photos.example.org/room-2'),
        _email('m2', '2S Weekly News', 'Dismissal is 3:10 p.m.; send two photos.'),
    ]
    got = co.resolve_candidates([recap, logistics], emails, ['Maya', 'Leo'])
    assert [row['source_email_id'] for row in got] == ['m1']


def test_flag_on_prompt_omits_empty_classroom_openings(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [{'name': 'Maya'}],
        [_email('m1', 'Room 2 Friday News', 'A normal update')], '2026-09-11')
    assert 'for every current teacher' not in prompt
    assert 'omit a thin welcome' in prompt.lower()
    assert 'skip housekeeping' in prompt.lower()
    assert 'great-start or wonderful-job' in prompt
    assert 'summer catch-up plus classroom' in prompt


def test_resolve_drops_thin_welcome_and_gallery_notice(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    welcome = dict(_candidate(subject='2S Weekly News', num=1, child='Leo'),
                   paragraph='Leo’s 2S teachers welcomed families after the '
                             'first two days and shared a class photo gallery.',
                   source_quote='shared a class photo gallery')
    emails = [_email('m1', '2S Weekly News',
                     'We welcomed families after the first two days and '
                     'shared a class photo gallery.')]
    assert co.resolve_candidates([welcome], emails, ['Leo']) == []


@pytest.mark.parametrize('paragraph', [
    # Founder review, PR #395 blocker: real class life that hit no
    # allowlisted verb/phrase under the old code and was wrongly dropped.
    "We learned about the life cycle of butterflies this week.",
    "Our mathematicians are learning to compare numbers using ten frames.",
    "The class went on a nature walk and collected leaves for our science "
    "table.",
    "Leo lost his first tooth and the class celebrated with a song!",
    "Maya was student of the week and shared her favorite book with the "
    "class.",
    "We observed caterpillars turning into chrysalises.",
    "Students began learning Spanish greetings.",
    "We welcomed a new class pet, a hamster named Pickles.",
    "Our readers are reading independently for 10 minutes a day.",
])
def test_blocker_fix_keeps_real_learning_paragraphs(paragraph):
    assert co.paragraph_is_useful(paragraph)


@pytest.mark.parametrize('paragraph', [
    # One excited word around a short real fact must not sink the fact.
    "The class had an amazing time building volcanoes.",
    "What a fantastic week! We planted bean seeds.",
    "Maya did a wonderful job reading her poem aloud.",
    "Excited to share that we started our apple unit.",
    "We had a great day at the pumpkin patch.",
    "Great start! Kids painted self-portraits.",
    "Have a wonderful weekend! We learned the letter B.",
])
def test_an_excited_word_does_not_drop_a_short_real_recap(paragraph):
    assert co.paragraph_is_useful(paragraph)


@pytest.mark.parametrize('paragraph', [
    # Empty/meta.
    "No learning recap this week.",
    # Pointer-only.
    "Photos are posted in the gallery.",
    # Pure fluff.
    "What a great start to the year! Have a wonderful weekend!",
    # Thin welcome.
    "Welcome back! We cannot wait to see everyone return Monday.",
    # Logistics-only: every ask here already becomes its own to-do row.
    "Dismissal is 3:10 p.m.; please send two photos and book a 10-minute "
    "intake.",
])
def test_blocker_fix_still_drops_the_five_empty_shapes(paragraph):
    assert not co.paragraph_is_useful(paragraph)


def test_blocklist_fix_fails_on_prior_allowlist_code():
    """Proves the parametrized cases above actually exercise the fix: the
    pre-fix allowlist implementation (return _has_learning(text) or
    _has_useful_logistics(text), with no 'learn'/'welcomed a ... pet'/etc.
    verbs registered) drops every one of the required-True paragraphs."""
    import re as _re

    _old_learning_verb_re = _re.compile(
        r'\b(made|make|making|explored|explore|exploring|practiced|practice|'
        r'practicing|planted|plant|planting|painted|paint|painting|drew|drawn|'
        r'draws?|wrote|written|writes?|writing|sang|sing|sings|singing|'
        r'counted|count|counting|measured|measure|measuring|discussed|discuss|'
        r'discussing|studied|study|studies|studying|built|build|builds|'
        r'building|created|create|creates|creating|finished|finish|finishes|'
        r'finishing|presented|present|presents|presenting|found|talked|talk|'
        r'talking|played|play|plays|playing)\b', _re.IGNORECASE)
    _old_learning_phrase_re = _re.compile(
        r"wash(?:ed|ing)?\s+(?:their |his |her |)?hands|art table|"
        r'placemats?|paint sticks?|sun prints?|circle time|story time|'
        r'morning circle|outdoor play', _re.IGNORECASE)
    _old_class_life_noun_re = _re.compile(
        r'\binvestigation\b|\b(?:focus|essential) question\b|'
        r'\bcurriculum\b|\bunit\b|\b9/?11\b|\bseptember 11\b|\banniversary\b|'
        r'\b(?:class|community) talks\b', _re.IGNORECASE)
    _old_read_learning_re = _re.compile(
        r'\bread\s+(?!the\s+(?:newsletter|email|update|app|message)\b)\S+',
        _re.IGNORECASE)
    _old_logistics_phrase_re = _re.compile(
        r'picture day|no school|early dismissal|dismissal|field trip|'
        r'\blibrary\b|permission (?:slip|form)|\bform\b|\bsnack\b|'
        r'water bottle|\bshoes\b|\bsweater\b|\blocker\b|\bintake\b|'
        r'\bconfirm\b|\bwear\b|\bbring\b|\bpack\b|\breturn(?:ed|ing)?\b|'
        r'\bdue\b|\bcancell?ed\b|\bdelayed\b|\bschedule\b|'
        r'send (?:two )?photos|upload (?:two )?photos|two photos|'
        r'\bcontact\b|email the (?:teacher|class|room|parents?)|'
        r'classroom (?:email|phone)|reply to the (?:teacher|class)',
        _re.IGNORECASE)
    _old_time_pattern_re = _re.compile(
        r'\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?\b|\b\d+-minute\b', _re.IGNORECASE)

    def _old_has_learning(text):
        scored = co._HOUSEKEEPING_RE.sub(' ', text)
        return bool(_old_read_learning_re.search(scored)
                    or _old_learning_verb_re.search(scored)
                    or _old_learning_phrase_re.search(scored)
                    or _old_class_life_noun_re.search(scored))

    def _old_has_useful_logistics(text):
        return bool(_old_logistics_phrase_re.search(text)
                    or _old_time_pattern_re.search(text))

    def _old_paragraph_is_useful(text):
        return _old_has_learning(text) or _old_has_useful_logistics(text)

    required_true = [
        "We learned about the life cycle of butterflies this week.",
        "Our mathematicians are learning to compare numbers using ten "
        "frames.",
        "The class went on a nature walk and collected leaves for our "
        "science table.",
        "Leo lost his first tooth and the class celebrated with a song!",
        "Maya was student of the week and shared her favorite book with "
        "the class.",
        "We observed caterpillars turning into chrysalises.",
        "Students began learning Spanish greetings.",
        "We welcomed a new class pet, a hamster named Pickles.",
        "Our readers are reading independently for 10 minutes a day.",
    ]
    old_results = [_old_paragraph_is_useful(p) for p in required_true]
    assert any(not result for result in old_results), (
        "expected the pre-fix allowlist logic to drop at least one real "
        "learning paragraph; if this fails the regression cases above no "
        "longer prove the fix")


def test_filtering_happens_before_choosing_newest_per_kid(monkeypatch):
    """A newer classroom email whose paragraph is fluff-only never becomes
    a candidate at all (filtered in resolve_candidates), so an older,
    useful paragraph for the same kid is the one shown -- filtering runs
    before, not after, freeze_for_send's newest-per-kid choice. The shown
    (older) row still gets its receipt recorded so it never replays."""
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    older_useful = dict(
        _candidate(subject='Room 2 Monday News', num=1, child='Maya'),
        source_received_at='2026-09-08T14:00:00+00:00')
    newer_fluff = dict(
        _candidate(subject='Room 2 Friday News', num=1, child='Maya'),
        paragraph='What a great start to the year! Have a wonderful '
                  'weekend!',
        source_quote='wonderful weekend',
        source_received_at='2026-09-11T14:00:00+00:00')
    emails_mon = [_email('m-mon', 'Room 2 Monday News',
                         'We explored shadows and made sun prints. '
                         'https://photos.example.org/room-2')]
    emails_fri = [_email('m-fri', 'Room 2 Friday News',
                         'What a great start to the year! Have a '
                         'wonderful weekend!')]

    resolved_mon = co.resolve_candidates(
        [older_useful], emails_mon, ['Maya'])
    resolved_fri = co.resolve_candidates(
        [newer_fluff], emails_fri, ['Maya'])

    # The fluff paragraph never became a candidate in the first place.
    assert resolved_fri == []
    assert [row['source_email_id'] for row in resolved_mon] == ['m-mon']

    merged = resolved_mon + resolved_fri
    frozen = co.freeze_for_send(
        {'_classroom_openings': merged}, _Receipts(), 'u1',
        'https://dailynest.io', now='2026-09-11T15:00:00+00:00')

    assert 'Maya’s class explored shadows' in frozen['html']
    assert 'wonderful weekend' not in frozen['html']
    shown_key = co.source_key('u1', resolved_mon[0])
    assert co.receipt_marker(shown_key) in frozen['html']
    # No marker exists for the filtered-out row -- it was never a
    # candidate, so there is nothing to replay tomorrow either.
    assert co.receipt_keys(frozen['html']) == {shown_key}


# Alix 2026-10-10, off her Oct 10 letter: Jack's 2S update got its box but
# Veronica's Pre-K newsletter for Lucie (sign-ups, cubbies, library, the
# home-school independence slide, the weekly photo album) got none. "For
# classroom updates, we usually do a blurb at the top with a link out to
# photos."
PREK_BODY = (
    'Good Afternoon Families, Thank you to all those who were able to join '
    'last night. Below is our Pre-K newsletter. Please use the link below to '
    'sign up to be a lunch guest. Please use the link below to sign up for '
    'Mystery Reader. Please check your child\'s cubbies. We have Library '
    'every E day. Home -> School Connection: Find ways for students to be '
    'independent at home. Pack their backpacks. Fill their water bottles. '
    'Zip up jacket. Jobs/chores- over the next few weeks students will be '
    'generating the jobs they believe are needed in our community. '
    'Weekly Photo Album https://photos.app.goo.gl/ZsR86hL5rfSa1ZnAA')


def test_classroom_prompt_gives_every_teacher_update_its_blurb(monkeypatch):
    prompt = _classroom_prompt(monkeypatch)
    assert ("A teacher's own class newsletter or weekly update for a "
            "registered child always gets that child's opening") in prompt
    assert 'even when most of it is reminders and sign-ups' in prompt
    assert 'copy its photo album link' in prompt
    assert 'Its asks and reminders still get their own rows' in prompt


def test_prek_newsletter_blurb_survives_with_its_photo_link(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    candidate = {
        'paragraph': ('Pre-K is working on independence at home: packing '
                      'backpacks, filling water bottles and zipping jackets. '
                      'Over the next few weeks the children will come up '
                      'with the classroom jobs they think our community '
                      'needs.'),
        'child': 'Lucie',
        'source_subject': 'Pre-K Newsletter',
        'source_email_num': 1,
        'source_quote': 'students will be generating the jobs they believe '
                        'are needed in our community',
        'photo_urls': ['https://photos.app.goo.gl/ZsR86hL5rfSa1ZnAA'],
    }
    emails = [_email('1a12218a604308f9', 'Pre-K Newsletter', PREK_BODY,
                     sender='vvazquez@ecfs.org')]
    got = co.resolve_candidates([candidate], emails, ['Jack', 'Lucie'])
    assert len(got) == 1
    assert got[0]['child'] == 'Lucie'
    assert got[0]['photo_urls'] == [
        'https://photos.app.goo.gl/ZsR86hL5rfSa1ZnAA']
