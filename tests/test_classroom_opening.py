"""Classroom-newsletter opening (2026-09-11).

Flag CLASSROOM_OPENING_ENABLED, default OFF, founder-only. The 2.0 writer
stays the sole editorial author of what the opening says; this module
only gates weekday/founder eligibility, verifies the writer's claim
against its own cited evidence, and renders the approved entry with no
second editorial pass. OFF and every non-eligible run are byte-identical.
"""
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import classroom_opening as co
import oneshot_digest
from digest_sender import DigestSender
from tests.test_oneshot_digest import CHILDREN, EMAILS

FOUNDER = 'alixgrosbard@gmail.com'
MONDAY = datetime(2026, 9, 7, 7, 0)     # a weekday
SATURDAY = datetime(2026, 9, 12, 7, 0)  # a weekend

NEWSLETTER_EMAIL = {
    'gmail_id': 'gid-newsletter-1',
    'sender': "Ms. Rivera <teacher@ps87.org>",
    'subject': 'Room 12 Classroom Newsletter - Week of Sept 8',
    'date': 'Fri, 5 Sep 2026 15:00:00 -0400',
    'body': ('This week Room 12 planted seeds in our science unit and '
             'read The Very Hungry Caterpillar together. '
             'Photo: https://example.com/room12/seedlings.jpg\n'
             'Reminder: permission slips for the farm trip are due Sept 15.'),
}

LOGISTICS_NEWSLETTER_EMAIL = {
    'gmail_id': 'gid-newsletter-2',
    'sender': "Ms. Rivera <teacher@ps87.org>",
    'subject': 'Room 12 Classroom Newsletter - Week of Sept 15',
    'date': 'Fri, 12 Sep 2026 15:00:00 -0400',
    'body': ('Reminders: early dismissal Friday at noon. '
             'Please send in box tops by Sept 20.'),
}

NOT_A_NEWSLETTER_EMAIL = {
    'gmail_id': 'gid-picture-day',
    'sender': 'PS 87 <news@ps87.org>',
    'subject': 'Picture Day',
    'date': 'Mon, 10 Aug 2026 08:00:00 -0400',
    'body': 'Picture day is Friday August 21. Wear uniforms.',
}


def _sender(email=FOUNDER):
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email
    return sender


def _letter(openings=None):
    letter = {
        '_one_brain_two_layer': True,
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [
            {'title': 'Soccer practice', 'date': '2026-09-08',
             'time': '4:00 PM', 'child': 'Jack'},
        ],
        'action_items': [
            {'task': 'Sign the farm trip permission slip',
             'deadline': '2026-09-15', 'child': 'Jack'},
        ],
    }
    if openings is not None:
        letter['classroom_openings'] = openings
    return letter


def _opening(**overrides):
    entry = {
        'recap': 'Room 12 planted seeds and read The Very Hungry Caterpillar.',
        'kind': 'activity',
        'child': 'Jack',
        'key': 'gid-newsletter-1',
        'gmail_id': 'gid-newsletter-1',
        'source_subject': 'Room 12 Classroom Newsletter - Week of Sept 8',
        'source_quote': 'planted seeds in our science unit',
        'photo_urls': ['https://example.com/room12/seedlings.jpg'],
    }
    entry.update(overrides)
    return entry


# ---- 1. flag off is byte-identical -----------------------------------------

def test_flag_off_is_off_for_everyone(monkeypatch):
    monkeypatch.delenv('CLASSROOM_OPENING_ENABLED', raising=False)
    assert co.enabled_for(FOUNDER) is False
    assert co.classroom_opening_enabled() is False


def test_flag_on_is_founder_only_and_env_can_only_narrow(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    monkeypatch.delenv('CLASSROOM_OPENING_ACCOUNTS', raising=False)
    assert co.enabled_for(FOUNDER) is True
    assert co.enabled_for('someone@example.com') is False
    # env may only narrow the founder allowlist, never widen it
    monkeypatch.setenv('CLASSROOM_OPENING_ACCOUNTS', 'someone@example.com')
    assert co.enabled_for('someone@example.com') is False
    assert co.enabled_for(FOUNDER) is False


def test_off_letter_has_no_marker_and_no_section(monkeypatch):
    monkeypatch.delenv('CLASSROOM_OPENING_ENABLED', raising=False)
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    leftover = sender._generate_html_v2(_letter(openings=[_opening()]), 2)
    assert co.MARKER_PREFIX not in leftover
    assert 'From the classroom' not in leftover
    html_no_opening = sender._generate_html_v2(_letter(openings=None), 2)
    assert leftover == html_no_opening
    text_no_opening = sender._generate_text_one_brain(_letter(openings=None))
    assert 'FROM THE CLASSROOM' not in text_no_opening


# ---- 2. weekday triggering --------------------------------------------------

def test_is_opening_weekday():
    assert co.is_opening_weekday(MONDAY) is True
    assert co.is_opening_weekday(SATURDAY) is False


def test_should_ask_writer_requires_flag_weekday_and_unused(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    unused = [NEWSLETTER_EMAIL]
    assert co.should_ask_writer(FOUNDER, MONDAY, unused) is True
    # weekend: no, even with an unused newsletter and the flag on
    assert co.should_ask_writer(FOUNDER, SATURDAY, unused) is False
    # nothing unused: no, even on a weekday with the flag on
    assert co.should_ask_writer(FOUNDER, MONDAY, []) is False
    # flag off: no
    monkeypatch.delenv('CLASSROOM_OPENING_ENABLED', raising=False)
    assert co.should_ask_writer(FOUNDER, MONDAY, unused) is False


def test_stamp_context_empty_on_weekend(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    user = {'email': FOUNDER}
    stamped = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL], [], SATURDAY)
    assert stamped['_classroom_opening_unused'] == []


def test_stamp_context_populates_on_weekday(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    user = {'email': FOUNDER}
    stamped = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL, NOT_A_NEWSLETTER_EMAIL], [], MONDAY)
    assert stamped['_classroom_opening_unused'] == [NEWSLETTER_EMAIL]


# ---- 3. successful-send consumption ----------------------------------------

def test_shown_keys_read_only_from_successful_history():
    html = co.render_html([_opening()], lambda gid, subj: '')
    assert co.MARKER_PREFIX in html
    history = [{'digest_content': html}]
    shown = co.shown_keys_from_history(history)
    assert 'gid-newsletter-1' in shown


def test_history_row_with_no_content_never_consumes():
    """A failed send, a persist=False run, or a dry-run never writes
    digest_history.digest_content -- so a history row with none (or an
    empty string) must not count as 'already shown'."""
    history = [{'digest_content': None}, {'digest_content': ''}, {}]
    assert co.shown_keys_from_history(history) == set()


def test_once_shown_the_same_newsletter_is_no_longer_unused(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    html = co.render_html([_opening()], lambda gid, subj: '')
    history = [{'digest_content': html}]
    user = {'email': FOUNDER}
    stamped = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL], history, MONDAY)
    assert stamped['_classroom_opening_unused'] == []


# ---- 4. retry behavior ------------------------------------------------------

def test_a_failed_send_leaves_the_newsletter_unused_for_the_retry(monkeypatch):
    """Simulates: build 1 renders the opening but the send fails (nothing
    written to digest_history). Build 2 (the retry) must see the exact
    same unused newsletter, not a consumed one."""
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    user = {'email': FOUNDER}
    # Build 1 -- would render an opening, but the send never succeeds,
    # so nothing is ever appended to history.
    first = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL], [], MONDAY)
    assert first['_classroom_opening_unused'] == [NEWSLETTER_EMAIL]
    # Build 2 (retry) -- history is STILL empty, because the failed send
    # never persisted anything.
    retry = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL], [], MONDAY)
    assert retry['_classroom_opening_unused'] == [NEWSLETTER_EMAIL]


def test_a_successful_send_then_a_later_retry_of_a_new_build_does_not_reopen(monkeypatch):
    """Once a letter that actually sent recorded the marker, a LATER
    build (even one that thinks of itself as a retry/catch-up) must not
    re-ask about the same newsletter."""
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    html = co.render_html([_opening()], lambda gid, subj: '')
    history_after_send = [{'digest_content': html}]
    user = {'email': FOUNDER}
    later = co.stamp_classroom_opening_context(
        user, [NEWSLETTER_EMAIL], history_after_send, MONDAY)
    assert later['_classroom_opening_unused'] == []


# ---- 5. activity vs logistics copy (writer-authored, code only verifies) --

def test_attach_from_writer_keeps_activity_kind_and_quote():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.',
        'kind': 'activity', 'child': 'Jack',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
        'photo_urls': ['https://example.com/room12/seedlings.jpg'],
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert out['classroom_openings'][0]['kind'] == 'activity'
    assert out['classroom_openings'][0]['recap'] == 'Room 12 planted seeds this week.'
    assert out['classroom_openings'][0]['photo_urls'] == [
        'https://example.com/room12/seedlings.jpg']


def test_attach_from_writer_keeps_logistics_kind():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'This newsletter was reminders only -- early dismissal and box tops.',
        'kind': 'logistics', 'child': '',
        'source_email_num': 1,
        'source_subject': LOGISTICS_NEWSLETTER_EMAIL['subject'],
        'source_quote': 'early dismissal Friday at noon',
    }]}
    out = co.attach_from_writer(
        parsed, data, [LOGISTICS_NEWSLETTER_EMAIL], set())
    assert out['classroom_openings'][0]['kind'] == 'logistics'


def test_invalid_kind_defaults_to_logistics():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Something happened.',
        'kind': 'sparkle',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert out['classroom_openings'][0]['kind'] == 'logistics'


def test_unverified_quote_drops_the_whole_claim():
    """A quote that is not actually in the cited email's own text proves
    nothing -- the entire claim is dropped, never rendered as-is."""
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 went on a field trip to the moon.',
        'kind': 'activity',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'went on a field trip to the moon',
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert 'classroom_openings' not in out


def test_non_newsletter_source_is_refused():
    """Even with a perfect quote, a row citing an email that is not
    shaped like a classroom newsletter (Picture Day) must not become an
    opening."""
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Picture day is coming up.',
        'kind': 'logistics',
        'source_email_num': 1,
        'source_subject': NOT_A_NEWSLETTER_EMAIL['subject'],
        'source_quote': 'Picture day is Friday August 21',
    }]}
    out = co.attach_from_writer(parsed, data, [NOT_A_NEWSLETTER_EMAIL], set())
    assert 'classroom_openings' not in out


def test_already_shown_key_is_refused_even_if_cited_again():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.',
        'kind': 'activity',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    shown = {co.opening_key(NEWSLETTER_EMAIL)}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], shown)
    assert 'classroom_openings' not in out


def test_child_not_on_the_roster_is_blanked_not_replaced():
    """Refuse a name the writer invented. Do not pick Jack or Lucie."""
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.',
        'kind': 'activity', 'child': 'Millie',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    out = co.attach_from_writer(
        parsed, data, [NEWSLETTER_EMAIL], set(),
        children=[{'name': 'Jack'}, {'name': 'Lucie'}])
    assert out['classroom_openings'][0]['child'] == ''


def test_registered_child_the_writer_named_is_kept():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.',
        'kind': 'activity', 'child': 'Jack',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    out = co.attach_from_writer(
        parsed, data, [NEWSLETTER_EMAIL], set(),
        children=[{'name': 'Jack'}, {'name': 'Lucie'}])
    assert out['classroom_openings'][0]['child'] == 'Jack'


def test_classdojo_and_this_week_we_count_as_classroom_newsletters():
    dojo = {
        'gmail_id': 'gid-dojo',
        'sender': 'ClassDojo <no-reply@classdojo.com>',
        'subject': 'New class story',
        'body': 'See what happened today.',
    }
    weekly = {
        'gmail_id': 'gid-weekly',
        'sender': 'Sarah Chen <schen@ecfs.org>',
        'subject': 'Weekly update',
        'body': 'This week we painted at the easels and sang a new song.',
    }
    assert co.is_classroom_newsletter(dojo) is True
    assert co.is_classroom_newsletter(weekly) is True
    assert co.is_classroom_newsletter(NOT_A_NEWSLETTER_EMAIL) is False


def test_unknown_child_value_is_blanked_not_guessed():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.',
        'kind': 'activity', 'child': 'Unknown',
        'source_email_num': 1,
        'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert out['classroom_openings'][0]['child'] == ''


def test_at_most_one_opening_even_with_multiple_claims():
    parsed = {}
    data = {'classroom_openings': [
        {'recap': 'First claim.', 'kind': 'activity',
         'source_email_num': 1, 'source_subject': NEWSLETTER_EMAIL['subject'],
         'source_quote': 'planted seeds in our science unit'},
        {'recap': 'Second claim.', 'kind': 'logistics',
         'source_email_num': 2,
         'source_subject': LOGISTICS_NEWSLETTER_EMAIL['subject'],
         'source_quote': 'early dismissal Friday at noon'},
    ]}
    out = co.attach_from_writer(
        parsed, data, [NEWSLETTER_EMAIL, LOGISTICS_NEWSLETTER_EMAIL], set())
    assert len(out['classroom_openings']) == 1
    assert out['classroom_openings'][0]['recap'] == 'First claim.'


# ---- 6. retained actions: an opening never touches events/action_items ----

def test_attach_from_writer_never_touches_action_items_or_events():
    parsed = {'events': [{'title': 'Soccer'}],
              'action_items': [{'task': 'Sign the slip'}]}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.', 'kind': 'activity',
        'source_email_num': 1, 'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert out['events'] == [{'title': 'Soccer'}]
    assert out['action_items'] == [{'task': 'Sign the slip'}]


def test_letter_with_opening_still_renders_the_action_item_row(monkeypatch):
    """The classroom opening and the permission-slip to-do from the SAME
    email both appear -- the opening never absorbs the to-do."""
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    html = sender._generate_html_v2(_letter(openings=[_opening()]), 2)
    assert 'From the classroom' in html
    assert 'Sign the farm trip permission slip' in html
    text = sender._generate_text_one_brain(_letter(openings=[_opening()]))
    assert 'Sign the farm trip permission slip' in text


# ---- links: photo + source ---------------------------------------------

def test_verified_photo_urls_keeps_only_urls_in_the_source_email():
    email = dict(NEWSLETTER_EMAIL)
    urls = co._verified_photo_urls(
        ['https://example.com/room12/seedlings.jpg',
         'https://not-in-the-email.example.com/fake.jpg'],
        email)
    assert urls == ['https://example.com/room12/seedlings.jpg']


def test_attach_from_writer_drops_unverified_photo_url():
    parsed = {}
    data = {'classroom_openings': [{
        'recap': 'Room 12 planted seeds this week.', 'kind': 'activity',
        'source_email_num': 1, 'source_subject': NEWSLETTER_EMAIL['subject'],
        'source_quote': 'planted seeds in our science unit',
        'photo_urls': ['https://not-in-the-email.example.com/fake.jpg'],
    }]}
    out = co.attach_from_writer(parsed, data, [NEWSLETTER_EMAIL], set())
    assert out['classroom_openings'][0]['photo_urls'] == []


def test_render_html_uses_photo_links_not_embedded_images():
    html = co.render_html([_opening()], lambda gid, subj: '')
    assert 'See photos' in html
    assert 'https://example.com/room12/seedlings.jpg' in html
    assert '<img ' not in html


def test_render_html_uses_source_url_fn_for_see_email_link():
    calls = []

    def _url_fn(gid, subj):
        calls.append((gid, subj))
        return 'https://mail.google.com/mail/u/0/#search/x'

    html = co.render_html([_opening()], _url_fn)
    assert calls == [('gid-newsletter-1',
                       'Room 12 Classroom Newsletter - Week of Sept 8')]
    assert 'See email' in html
    assert 'https://mail.google.com/mail/u/0/#search/x' in html


def test_render_html_no_link_when_source_url_fn_returns_empty():
    html = co.render_html([_opening()], lambda gid, subj: '')
    assert 'See email' not in html


# ---- render: marker + escaping ---------------------------------------------

def test_render_html_empty_when_no_openings():
    assert co.render_html([], lambda gid, subj: '') == ''
    assert co.render_html(None, lambda gid, subj: '') == ''
    assert co.render_text([], lambda gid, subj: '') == []


def test_render_html_escapes_the_writers_own_words():
    opening = _opening(recap='Room 12 read <script>alert(1)</script> & liked it.')
    html = co.render_html([opening], lambda gid, subj: '')
    assert '<script>' not in html
    assert '&lt;script&gt;' in html
    assert '&amp;' in html


def test_render_html_carries_the_marker_for_that_key():
    html = co.render_html([_opening()], lambda gid, subj: '')
    assert f'{co.MARKER_PREFIX}gid-newsletter-1{co.MARKER_SUFFIX}' in html


def test_render_text_includes_child_and_see_email():
    text = co.render_text(
        [_opening()], lambda gid, subj: 'https://mail.google.com/x')
    assert 'FROM THE CLASSROOM' in text
    assert any('Jack' in line for line in text)
    assert any('See email: https://mail.google.com/x' in line for line in text)


# ---- DigestSender one-brain rendering: ordering ----------------------------

def test_html_opening_renders_before_week_view_and_sections(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    sender = _sender()
    sender._v2_local_now_cache = datetime(2026, 9, 6, 7, 0)  # a Sunday
    letter = _letter(openings=[_opening()])
    html = sender._generate_html_v2(letter, 2)
    assert 'From the classroom' in html
    assert html.index('From the classroom') < html.index('The week ahead')
    # The hidden inbox-preview preheader (invisible in Gmail) may itself
    # quote the first visible row's title, so compare against the
    # rendered row markup, not a bare substring search that could match
    # inside that hidden div.
    assert html.index('From the classroom') < html.index(
        'dn-row-title">Soccer practice')


def test_html_no_opening_when_key_missing_from_parsed():
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    html = sender._generate_html_v2(_letter(openings=None), 2)
    assert 'From the classroom' not in html


def test_text_opening_renders_before_week_view_and_sections(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.setenv('CLASSROOM_OPENING_ENABLED', '1')
    sender = _sender()
    sender._v2_local_now_cache = datetime(2026, 9, 6, 7, 0)  # a Sunday
    letter = _letter(openings=[_opening()])
    text = sender._generate_text_one_brain(letter)
    assert 'FROM THE CLASSROOM' in text
    assert text.index('FROM THE CLASSROOM') < text.index('THE WEEK AHEAD')


def test_render_helpers_are_fail_open_on_garbage(monkeypatch):
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    bad_letter = _letter(openings=['not a dict'])
    # must not raise
    html = sender._generate_html_v2(bad_letter, 2)
    assert 'From the classroom' not in html
    text = sender._generate_text_one_brain(bad_letter)
    assert 'FROM THE CLASSROOM' not in text


# ---- prompt contract: schema/rule only injected when eligible -------------

def test_prompt_byte_identical_when_nothing_unused(monkeypatch):
    monkeypatch.delenv('CLASSROOM_OPENING_ENABLED', raising=False)
    profile = {'display_name': 'Alix', 'email': FOUNDER}
    a = oneshot_digest.build_oneshot_prompt(profile, CHILDREN, EMAILS, '2026-08-15')
    b = oneshot_digest.build_oneshot_prompt(profile, CHILDREN, EMAILS, '2026-08-15')
    assert a == b
    assert 'classroom_openings' not in a
    assert 'CLASSROOM OPENING' not in a


def test_prompt_adds_schema_and_rule_when_unused_is_stamped(monkeypatch):
    profile = {
        'display_name': 'Alix', 'email': FOUNDER,
        '_classroom_opening_unused': [NEWSLETTER_EMAIL],
        '_classroom_opening_shown': set(),
    }
    emails = [NEWSLETTER_EMAIL, NOT_A_NEWSLETTER_EMAIL]
    prompt = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, emails, '2026-08-15')
    assert '"classroom_openings"' in prompt
    assert 'CLASSROOM OPENING' in prompt
    assert 'EMAIL 1' in prompt


def test_prompt_omits_schema_when_unused_is_empty(monkeypatch):
    profile = {
        'display_name': 'Alix', 'email': FOUNDER,
        '_classroom_opening_unused': [],
        '_classroom_opening_shown': set(),
    }
    prompt = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    assert 'classroom_openings' not in prompt
    assert 'CLASSROOM OPENING' not in prompt


# ---- union across chunks: dedupe + cap at one ------------------------------

def test_union_parsed_dedupes_classroom_openings_across_chunks():
    chunk1 = {'events': [], 'action_items': [], 'summary': '',
              'classroom_openings': [_opening(key='gid-newsletter-1')]}
    chunk2 = {'events': [], 'action_items': [], 'summary': '',
              'classroom_openings': [_opening(key='gid-newsletter-1')]}
    combined = oneshot_digest._union_parsed(
        [chunk1, chunk2], one_brain=True, children=[], today_iso='2026-09-08')
    assert len(combined.get('classroom_openings') or []) == 1


def test_union_parsed_keeps_no_opening_when_none_present():
    chunk1 = {'events': [], 'action_items': [], 'summary': ''}
    combined = oneshot_digest._union_parsed(
        [chunk1], one_brain=True, children=[], today_iso='2026-09-08')
    assert 'classroom_openings' not in combined
