"""One-shot digest experiment (oneshot_digest.py + /admin/oneshot-preview).

Everything runs offline: the Anthropic client is a mock, emails are injected,
and no Gmail/API call ever happens (the real API is hard-capped as of
2026-08-14 anyway). See docs/ONESHOT_DIGEST_EXPERIMENT.md.
"""

import json
import os
import sys
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


CHILDREN = [
    {'name': 'Jack', 'nicknames': ['Jackie'], 'school': 'PS 87',
     'grade': '1st', 'camp': 'Camp Birchwood', 'activities': ['soccer']},
    {'name': 'Lucie', 'nicknames': [], 'school': 'PS 87', 'grade': 'Pre-K',
     'camp': '', 'activities': []},
]

EMAILS = [
    {'sender': 'PS 87 <news@ps87.org>', 'subject': 'Picture Day',
     'date': 'Mon, 10 Aug 2026 08:00:00 -0400',
     'body': 'Picture day is Friday August 21. Wear uniforms.'},
    {'sender': 'Coach <coach@soccer.org>', 'subject': 'Practice moved',
     'date': 'Tue, 11 Aug 2026 09:00:00 -0400',
     'body': 'Practice moves to 4 PM this week.'},
]


def _mock_client(reply_text):
    """Anthropic client whose messages.create returns a canned reply."""
    client = MagicMock()
    block = MagicMock()
    block.text = reply_text
    resp = MagicMock()
    resp.content = [block]
    resp.usage.input_tokens = 1000
    resp.usage.output_tokens = 200
    client.messages.create.return_value = resp
    return client


def _mock_db(user=None, children=None):
    db = MagicMock()
    db.get_user.return_value = user if user is not None else {
        'id': 'u1', 'email': 'p@example.com', 'display_name': 'Pat Parent'}
    db.get_user_children.return_value = (
        children if children is not None else CHILDREN)
    return db


CANNED_JSON = json.dumps({
    'summary': 'Picture day Friday; soccer practice moved to 4 PM.',
    'events': [
        {'title': "Jack's picture day — wear uniform", 'date': '2026-08-21',
         'time': '', 'child': 'jack', 'location': 'PS 87',
         'source_subject': 'Picture Day'},
        {'title': "Jack's soccer practice (moved)", 'date': 'sometime next week',
         'time': '4:00 PM', 'child': 'Jackie', 'location': '',
         'source_subject': 'Practice moved'},
        {'title': 'School potluck', 'date': None, 'time': '',
         'child': 'Spencer', 'location': '', 'source_subject': 'Potluck'},
    ],
    'action_items': [
        {'task': 'RSVP to family picnic', 'deadline': '2026-08-19',
         'child': 'both', 'urgency': 'HIGH',
         'source_subject': 'Permission slip'},
        {'task': "Pay Lucie's camp balance", 'deadline': '08/25/2026',
         'child': 'Lucie', 'urgency': 'not-a-level',
         'source_subject': 'Camp balance'},
    ],
})


# ----------------------------------------------------------- prompt builder

def test_prompt_includes_kids_date_and_rules():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent'}, CHILDREN, EMAILS, '2026-08-14')
    assert 'Jack' in prompt and 'Lucie' in prompt
    assert 'Jackie' in prompt                      # nickname on the roster
    assert 'Camp Birchwood' in prompt              # camp rides in
    assert '2026-08-14' in prompt
    assert 'Never invent dates' in prompt
    assert "'Family'" in prompt and "'Unknown'" in prompt
    assert 'STRICT JSON' in prompt
    assert 'Never say the day is quiet' in prompt
    assert 'Picture day is Friday August 21' in prompt
    # Alix 2026-08-15: two school emails, one picnic. RSVP is a to-do,
    # not a second calendar row.
    assert 'one entry per real-world event' in prompt
    assert 'Welcome Picnic' in prompt and 'Link Family' in prompt
    assert 'source_email_num' in prompt
    assert 'EMAIL number' in prompt


def test_prompt_trims_long_bodies():
    long_email = {'sender': 'a@b.c', 'subject': 'Long one', 'date': '',
                  'body': 'word ' * 3000}          # ~15,000 chars
    prompt = oneshot_digest.build_oneshot_prompt({}, [], [long_email],
                                                 '2026-08-14')
    # The body segment is capped near MAX_BODY_CHARS, not carried whole.
    body_start = prompt.index('Body:\n') + len('Body:\n')
    body_seg = prompt[body_start:]
    assert len(body_seg) < oneshot_digest.MAX_BODY_CHARS + 500
    assert '[truncated]' in prompt


def test_one_brain_prompt_keeps_long_clean_source_tail():
    tail = 'TAIL_FACT_7f31 ' * 700
    email = {'sender': 'school@example.test', 'subject': 'Long notice',
             'date': '', 'body': 'Lead-in.\n' + tail}

    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.test'}, [], [email], '2026-08-14',
        one_brain_override=True)

    body = prompt.split('Body:\n', 1)[1]
    assert 'TAIL_FACT_7f31 TAIL_FACT_7f31' in body
    assert '[truncated]' not in body

    # The source-proof matcher sees the same writer-visible body, so a fact
    # found only in the long tail can still be proven without using the raw
    # unbounded source archive.
    from briefing_state import _source_quote_in_body
    assert _source_quote_in_body(
        body, 'TAIL_FACT_7f31 TAIL_FACT_7f31')


def test_writer_visible_source_budget_scales_for_crowded_window():
    emails = [{
        'sender': 'school@example.test', 'subject': f'Notice {index}',
        'date': '', 'body': f'HEAD_{index} ' + ('x ' * 10000),
    } for index in range(20)]

    visible = oneshot_digest._writer_visible_source_emails(
        emails, one_brain=True)

    assert len(visible) == len(emails)
    assert max(len(email['body']) for email in visible) <= 15000
    assert sum(len(email['body']) for email in visible) <= 300000
    assert all(email['body'].startswith(f'HEAD_{index}')
               for index, email in enumerate(visible))


def test_one_brain_prompt_binds_raw_source_and_counts_child_blocks():
    from oneshot_source_binding import build_registry

    tail = ('preface ' * 600) + (
        'UNIQUE_ACTION_ONLY_AFTER_2500_CHARS_9z deadline September 30 2026')
    email = {
        'gmail_id': 'mail-long-action',
        'source_mailbox_user_id': 'parent@example.test',
        'sender': 'school@example.test', 'subject': 'Action notice',
        'date': '', 'body': 'Lead-in. ' + tail,
        'source_parts': [{'kind': 'attachment', 'locator': 'calendar.pdf',
                          'body': 'PART_ACTION same day September 30 2026'}],
    }
    expected = build_registry([email], 'parent@example.test')
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.test'}, [], [email], '2026-09-22',
        one_brain_override=True)

    assert expected.entries[0].source_ref in prompt
    assert expected.entries[1].source_ref in prompt
    assert 'UNIQUE_ACTION_ONLY_AFTER_2500_CHARS_9z' in prompt
    assert 'PART_ACTION same day September 30 2026' in prompt


def test_source_parts_count_against_expanded_prose_budget():
    import re
    from oneshot_source_binding import build_registry

    emails = [{
        'gmail_id': f'mail-{i}', 'body': 'x ' * 100,
            'source_parts': [{'body': 'child ' * 3000, 'locator': f'p-{j}'}
                         for j in range(2)],
    } for i in range(20)]
    emails.append({'body': 'unbound root ' * 3000,
                   'source_parts': [{'body': 'unbound child ' * 3000}]})

    assert oneshot_digest._writer_source_block_count(emails) == 62
    assert oneshot_digest._writer_body_limit(62, True) == 4838
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.test'}, [], emails, '2026-09-22',
        one_brain_override=True)
    child_bodies = re.findall(
        r'--- EXTRACTED SOURCE .*?\n(?:Parent source ref: .*?\n)?'
        r'Title: .*?\nBody:\n(.*?)(?=\n\n---|\Z)', prompt, re.S)
    root_bodies = re.findall(r'--- EMAIL \d+.*?\nBody:\n(.*?)(?=\n\n---|\Z)',
                             prompt, re.S)
    assert len(child_bodies) == 40
    # Short roots keep all of their text and hand their unused room to the
    # long parts: every long part gets at least an even share, none gets
    # more than the per-block ceiling, and the total stays in budget.
    assert all(4838 <= len(body) <= oneshot_digest.ONE_BRAIN_MAX_BODY_CHARS
               for body in child_bodies)
    assert all(len(body) <= oneshot_digest.ONE_BRAIN_MAX_BODY_CHARS
               for body in root_bodies)
    assert sum(map(len, child_bodies + root_bodies)) <= 300000
    assert 'child child child' in prompt
    assert '[truncated]' in prompt
    registry = build_registry(emails[:20], 'parent@example.test')
    assert registry.entries[0].body == emails[0]['body']


def test_hidden_after_cap_and_quoted_tail_fail_visible_source_validation():
    from sunday_planning import _quote_in_source

    source = {'subject': 'Action notice',
              'body': 'Visible line. ' + ('filler ' * 500) +
                      '\nOn Tue, Sep 22, 2026 wrote:\n> HIDDEN_QUOTED_ACTION'}
    assert not _quote_in_source(
        'HIDDEN_QUOTED_ACTION', source,
        body_filter=lambda body: oneshot_digest.trim_body(body, max_chars=2500))


def test_visible_child_source_accepts_expanded_tail_but_rejects_hidden_tail():
    import day_highlights
    from oneshot_source_binding import build_registry

    child_body = 'child preface ' * 400 + 'VISIBLE_CHILD_FACT_9q'
    hidden_body = 'child preface ' * 1400 + 'HIDDEN_CHILD_FACT_9q'
    raw = {'gmail_id': 'child-mail', 'source_mailbox_user_id': 'box-a',
           'subject': 'Class update', 'body': 'root',
           'source_parts': [{'kind': 'attachment', 'locator': 'visible',
                             'body': child_body}]}
    registry = build_registry([raw], 'parent@example.test')
    visible = oneshot_digest._writer_visible_source_emails(
        [raw], one_brain=True,
        source_count=oneshot_digest._writer_source_block_count([raw]))
    assert 'VISIBLE_CHILD_FACT_9q' in visible[0]['source_parts'][0]['body']
    row = {'title': 'Class update', 'date': '2026-09-22',
           'source_subject': 'Class update', 'source_email_id': 'child-mail',
           'source_mailbox_user_id': 'box-a',
           '_source_binding_ref': registry.entries[0].source_ref,
           'day_highlight': {'category': 'one_time_event',
                             'as_of': '2026-09-22', 'confidence': 'high',
                             'evidence_quote': 'VISIBLE_CHILD_FACT_9q'}}
    checked = day_highlights.validate_parsed_highlights(
        {'events': [row], 'action_items': []}, visible, '2026-09-22',
        mailbox_user_id='box-a')
    assert checked['events'][0].get('day_highlight')

    raw['source_parts'][0]['body'] = hidden_body
    hidden = oneshot_digest._writer_visible_source_emails(
        [raw], one_brain=True,
        source_count=oneshot_digest._writer_source_block_count([raw]))
    rejected = dict(row, day_highlight=dict(row['day_highlight'],
                                             evidence_quote='HIDDEN_CHILD_FACT_9q'))
    checked = day_highlights.validate_parsed_highlights(
        {'events': [rejected], 'action_items': []}, hidden, '2026-09-22',
        mailbox_user_id='box-a')
    assert 'day_highlight' not in checked['events'][0]


def test_legacy_writer_keeps_existing_body_cap():
    email = {'sender': 'school@example.test', 'subject': 'Legacy notice',
             'date': '', 'body': 'legacy-tail ' * 3000}

    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.test'}, [], [email], '2026-08-14',
        one_brain_override=False)

    assert '[truncated]' in prompt


def test_trim_keeps_calendar_pdf_dates_past_the_prose_cap():
    """gmail_client already read the PDF. 2.0 was cutting at 2500 chars
    and losing first day. Keep the attachment block."""
    prose = ('Log in to Packer+ to view the monthly calendar. ' * 80)
    pdf = (
        oneshot_digest._PDF_MARKER
        + '\nYear at a Glance\nFirst day of school Tuesday September 8 2026\n'
        + 'Opening day assembly 8:15am\n'
    )
    body = prose + '\n\n' + pdf
    assert len(body) > oneshot_digest.MAX_BODY_CHARS
    trimmed = oneshot_digest.trim_body(body)
    assert 'First day of school Tuesday September 8 2026' in trimmed
    assert oneshot_digest._PDF_MARKER in trimmed
    prompt = oneshot_digest.build_oneshot_prompt(
        {}, [],
        [{'sender': 'noreply@packer.edu',
          'subject': '26-27 Packer Calendar',
          'date': '', 'body': body}],
        '2026-08-30')
    assert 'First day of school Tuesday September 8 2026' in prompt


def test_reply_marker_does_not_cut_the_attachment():
    """gmail appends the PDF last. A quoted-reply line in the mail (or a
    lookalike inside the PDF text) must not take the dates with it."""
    body = (
        'Forwarding the calendar.\n\n'
        'On Mon, Aug 10, 2026 at 9:00 AM Packer wrote:\n'
        '> see attached\n\n'
        + oneshot_digest._PDF_MARKER
        + '\nOn Tue Sep 8 2026 school opens\n'
        + 'First day of school Tuesday September 8 2026\n'
    )
    trimmed = oneshot_digest.trim_body(body)
    assert 'First day of school Tuesday September 8 2026' in trimmed
    assert 'see attached' not in trimmed


def test_prompt_strips_quoted_reply_tail():
    email = {'sender': 'a@b.c', 'subject': 'Re: trip', 'date': '',
             'body': ('Yes we will be there!\n\n'
                      'On Mon, Aug 10, 2026 at 9:00 AM School wrote:\n'
                      '> The trip is September 3.\n> Bring lunch.\n')}
    prompt = oneshot_digest.build_oneshot_prompt({}, [], [email],
                                                 '2026-08-14')
    assert 'Yes we will be there!' in prompt
    assert 'Bring lunch' not in prompt


def test_prompt_rule_block_stays_short():
    """The brevity IS the experiment: the whole prompt (minus the emails)
    stays a human-sized brief, not a rule swamp. The 14-day calendar
    strip is data (~4 lines), not more rules."""
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-14')
    assert len(prompt.split('\n')) < 125


def test_prompt_folds_age_fit_stale_and_catalog_into_existing_rules():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-14')
    flat = ' '.join(prompt.split())
    assert 'excludes every registered kid' in flat
    assert 'keep it if ANY kid' in flat
    assert 'fits, or if no band is stated' in flat
    assert 'usually under 15 rows' in flat
    assert '4–5' in flat
    assert 'UNDATED' in flat
    assert 'short headers' in flat
    assert 'short context bullet' in flat
    assert 'Calendar first' in flat
    assert 'one short line' in flat
    assert 'handbook bullet' in flat
    assert 'stored camp-handbook' in flat
    assert 'May-enrolled September' in flat
    assert 'opens in six weeks' in flat
    assert 'synagogue-wide' in flat
    assert 'comedy, galas' in flat
    assert 'OPEN TO-DOS that are still true MUST' in flat
    assert 'High Holiday admin' in flat
    assert "specific registered kid's program" in flat or 'kid program' in flat
    assert 'sitting AT that building' in flat
    assert 'Every registered kid belongs' in flat
    assert 'after-school' in flat
    assert 'tot shabbat' in flat
    assert 'phase-in' in flat
    assert '4a. This is a KID briefing' in prompt
    assert 'adult education' in flat
    assert 'caregiver trials' in flat
    # Folded, not appended as rules 13–20.
    assert '13.' not in prompt.split('EMAILS')[0]
    assert "this week's calendar" not in prompt
    assert 'FIRST day' in flat
    assert 'LAST day' in flat
    assert 'Medical, dental' in flat
    assert 'booking cutoff' in flat
    assert 'diagnosis' in flat
    assert 'out of season' in flat


def test_prompt_has_weekday_and_calendar_strip():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-14')
    assert 'Today is Friday, August 14, 2026' in prompt
    assert '(2026-08-14)' in prompt
    assert 'CALENDAR (weekday=date)' in prompt
    assert 'Fri Aug 14=2026-08-14' in prompt
    assert 'Thu Aug 27=2026-08-27' in prompt
    assert 'never compute one' in prompt
    assert 'Weekday words obey the CALENDAR strip' in prompt


def test_calendar_context_fails_open_on_bad_date():
    today_line, strip = oneshot_digest._calendar_context('not-a-date')
    assert today_line == 'Today is not-a-date.'
    assert strip == ''


def test_weekday_mismatch_findings_undate():
    parsed = {
        'events': [
            {'title': 'Soccer', 'date': '2026-08-17',  # Monday
             'time': 'Tuesday 1:30 PM', 'description': ''},
            {'title': 'Piano Tuesdays', 'date': '2026-08-18',  # Tuesday
             'time': '', 'description': ''},
            {'title': 'Camp last day', 'date': '2026-08-21',
             'time': '', 'description': '', '_from_store': True},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.weekday_mismatch_findings(parsed, '2026-08-14')
    assert len(findings) == 1
    f = findings[0]
    assert f['cls'] == 'weekday_mismatch'
    assert f['action'] == 'undate'
    assert f['title'] == 'Soccer'
    assert not oneshot_digest._hides_only([f])
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('undate') == 1
    assert parsed['events'][0]['date'] is None
    assert parsed['events'][1]['date'] == '2026-08-18'
    assert parsed['events'][2]['date'] == '2026-08-21'


def test_ghost_name_findings_skip_roster_and_mail():
    parsed = {
        'events': [
            {'title': 'Playdate', 'child': 'Spencer', 'date': '2026-08-21'},
            {'title': 'Soccer', 'child': 'Jack', 'date': '2026-08-21'},
            {'title': 'Class with Maya', 'child': 'Maya', 'date': '2026-08-21'},
        ],
        'action_items': [],
    }
    emails = [{'subject': 'Welcome Maya', 'body': 'Maya starts Tuesday.'}]
    findings = oneshot_digest.ghost_name_findings(
        parsed, CHILDREN, emails=emails)
    assert len(findings) == 1
    assert findings[0]['cls'] == 'ghost_kid'
    assert findings[0]['action'] == 'relabel'
    assert 'Spencer' in findings[0]['reason']
    assert not oneshot_digest._hides_only(findings)
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('relabel') == 1
    assert parsed['events'][0]['child'] == ''
    assert parsed['events'][0]['title'] == 'Playdate'
    assert parsed['events'][1]['child'] == 'Jack'
    assert parsed['events'][2]['child'] == 'Maya'


def test_recover_rsvp_asks_mints_picnic_without_inventing_a_deadline():
    emails = [{
        'subject': 'Pre-K Welcome Picnic',
        'body': 'Lucie is invited to the picnic on September 8. Please RSVP.',
    }]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    rsvps = [a for a in out['action_items']
             if 'rsvp' in (a.get('task') or '').lower()]
    assert len(rsvps) == 1
    assert rsvps[0]['deadline'] is None
    assert rsvps[0]['child'] == 'Lucie'


def test_recover_rsvp_asks_ignores_please_reply_to_this_email():
    emails = [{
        'subject': 'Weekly class newsletter',
        'body': 'Please reply to this email if you have questions about class.',
    }]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    assert out['action_items'] == []


def test_recover_rsvp_asks_skips_when_todo_already_covers():
    emails = [{
        'subject': 'Pre-K Welcome Picnic',
        'body': 'Please RSVP to the picnic for Lucie.',
    }]
    parsed = {
        'action_items': [{
            'task': 'RSVP to Lucie picnic', 'deadline': None, 'child': 'Lucie',
        }],
    }
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    picnic = [a for a in out['action_items']
              if 'picnic' in (a.get('task') or '').lower()]
    assert len(picnic) == 1


def test_recover_rsvp_asks_skips_ticketmaster_comedy():
    emails = [{
        'subject': 'Please RSVP for extra dates',
        'body': 'Comedy night. Buy adult tickets on ticketmaster.',
    }]
    parsed = {'events': [], 'action_items': []}
    out = oneshot_digest.recover_rsvp_asks(parsed, emails, CHILDREN)
    assert out['action_items'] == []


def test_exact_duplicate_findings_fold_extra_therapy():
    parsed = {
        'events': [
            {'title': 'Therapy', 'child': 'Jack', 'date': '2026-08-24'},
            {'title': 'Therapy', 'child': 'Jack', 'date': '2026-08-24',
             'description': 'Occupational therapy at 3pm'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.exact_duplicate_findings(parsed)
    assert len(findings) == 1
    assert findings[0]['action'] == 'fold'
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('fold') == 1
    hidden = [e for e in parsed['events'] if e.get('_check_hidden')]
    visible = [e for e in parsed['events'] if not e.get('_check_hidden')]
    assert len(hidden) == 1
    assert len(visible) == 1
    assert visible[0]['title'] == 'Therapy'


def test_exact_duplicate_keeps_two_kids_same_title():
    parsed = {
        'events': [
            {'title': 'Awana attendee form', 'child': 'Jack', 'date': None},
            {'title': 'Awana attendee form', 'child': 'Lucie', 'date': None},
        ],
        'action_items': [],
    }
    assert oneshot_digest.exact_duplicate_findings(parsed) == []


def test_exact_duplicate_folds_model_twin_of_store_floor():
    parsed = {
        'events': [
            {'title': 'Therapy', 'child': 'Jack', 'date': '2026-08-24',
             '_from_store': True},
            {'title': 'Therapy', 'child': 'Jack', 'date': '2026-08-24'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.exact_duplicate_findings(parsed)
    assert len(findings) == 1
    assert findings[0]['idx'] == 1
    oneshot_digest.apply_check_actions(parsed, findings)
    assert not parsed['events'][0].get('_check_hidden')
    assert parsed['events'][1].get('_check_hidden')


def test_exact_duplicate_folds_extra_store_floor_twin():
    parsed = {
        'events': [
            {'title': 'Confirm or reschedule Dr. Kalnicki appointment',
             'child': 'Davey', 'date': '2026-08-24',
             '_from_store': True},
            {'title': 'Confirm or reschedule Dr. Kalnicki appointment',
             'child': 'Davey', 'date': '2026-08-24',
             '_conserved': True,
             'description': 'She will wait for a new time after this '
                            'morning’s 9:45 visit was moved.'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.exact_duplicate_findings(parsed)
    assert len(findings) == 1
    oneshot_digest.apply_check_actions(parsed, findings)
    hidden = [e for e in parsed['events'] if e.get('_check_hidden')]
    visible = [e for e in parsed['events'] if not e.get('_check_hidden')]
    assert len(visible) == 1
    assert len(hidden) == 1
    assert visible[0].get('_conserved') or visible[0].get('_from_store')


def test_fold_after_copy_back_hides_conserved_twin():
    parsed = {
        'events': [
            {'title': 'Confirm or reschedule Dr. Kalnicki appointment',
             'child': 'Davey', 'date': '2026-08-24'},
        ],
        'action_items': [],
    }
    flags = oneshot_digest.exact_duplicate_findings(parsed)
    assert flags == []
    parsed['events'].append({
        'title': 'Confirm or reschedule Dr. Kalnicki appointment',
        'child': 'Davey', 'date': '2026-08-24',
        '_conserved': True,
    })
    flags = oneshot_digest._fold_visible_duplicates(parsed, flags)
    hidden = [e for e in parsed['events'] if e.get('_check_hidden')]
    visible = [e for e in parsed['events'] if not e.get('_check_hidden')]
    assert len(visible) == 1
    assert len(hidden) == 1


def test_near_dup_folds_allison_therapy_wording():
    parsed = {
        'events': [
            {'title': 'therapy sessions with Karinna, Thursdays at 2:45 PM (fall)',
             'child': '', 'date': '2026-09-03'},
            {'title': 'Therapy with Karinna · 2:45 pm',
             'child': '', 'date': '2026-09-03'},
        ],
        'action_items': [],
    }
    findings = oneshot_digest.exact_duplicate_findings(parsed)
    assert len(findings) == 1
    assert findings[0]['action'] == 'fold'
    oneshot_digest.apply_check_actions(parsed, findings)
    visible = [e for e in parsed['events'] if not e.get('_check_hidden')]
    hidden = [e for e in parsed['events'] if e.get('_check_hidden')]
    assert len(visible) == 1
    assert len(hidden) == 1
    assert 'Karinna' in visible[0]['title']


def test_near_dup_keeps_two_register_lines():
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Register for Imagine Swimming final camp week',
             'deadline': None, 'child': ''},
            {'task': 'Register for Fall 2026 Beaver Den classes',
             'deadline': None, 'child': ''},
        ],
    }
    assert oneshot_digest.exact_duplicate_findings(parsed) == []


def test_near_dup_keeps_two_clocks_same_day():
    parsed = {
        'events': [
            {'title': 'Therapy with Karinna · 2:45 pm',
             'child': 'Jack', 'date': '2026-09-03'},
            {'title': 'Therapy with Karinna · 3:30 pm',
             'child': 'Jack', 'date': '2026-09-03'},
        ],
        'action_items': [],
    }
    assert oneshot_digest.exact_duplicate_findings(parsed) == []


def test_grade_label_does_not_drop_prek_or_kindergarten():
    assert oneshot_digest._grade_label({'grade': -1}) == 'pre-k'
    assert oneshot_digest._grade_label({'grade': 0}) == 'kindergarten'
    assert oneshot_digest._grade_label({'grade': 2}) == '2nd grade'
    assert 'pre-k' in oneshot_digest._child_line({'name': 'Charlie', 'grade': -1})
    assert '1st' in oneshot_digest._child_line({'name': 'Jack', 'grade': '1st'})


# --------------------------------------------------------------- run_oneshot

def test_run_oneshot_returns_pipeline_shape():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', days=7, model='test-model',
        client=_mock_client(CANNED_JSON), emails=EMAILS)

    assert 'error' not in result
    for key in ('summary', 'events', 'action_items', 'schedule_changes',
                'items_to_bring', 'coming_up'):
        assert key in result, f'missing parsed_data key {key}'
    assert result['schedule_changes'] == []
    assert result['items_to_bring'] == []
    assert result['coming_up'] == []
    assert result['_email_count'] == 2
    assert result['_model'] == 'test-model'


def test_run_oneshot_normalizes_dates_iso_or_none():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', client=_mock_client(CANNED_JSON), emails=EMAILS)
    dates = [e['date'] for e in result['events']]
    assert dates[0] == '2026-08-21'
    assert dates[1] is None          # 'sometime next week' never invented
    assert dates[2] is None
    deadlines = [a['deadline'] for a in result['action_items']]
    assert deadlines == ['2026-08-19', '2026-08-25']  # US format converted


def test_run_oneshot_normalizes_child_names():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', client=_mock_client(CANNED_JSON), emails=EMAILS)
    kids = [e['child'] for e in result['events']]
    assert kids[0] == 'Jack'        # 'jack' -> registered casing
    assert kids[1] == 'Jack'        # nickname 'Jackie' -> Jack
    assert kids[2] in ('Unknown', '')  # unregistered 'Spencer' clamped / blanked
    action_kids = [a['child'] for a in result['action_items']]
    assert action_kids[0] == 'Family'   # 'both' -> Family (family picnic)
    assert action_kids[1] == 'Lucie'
    # Urgency clamped to the valid set.
    assert [a['urgency'] for a in result['action_items']] == ['high', 'medium']
    # Undated homework only renders when parent_actionable==1.
    assert all(a.get('parent_actionable') == 1 for a in result['action_items'])


def test_run_oneshot_tolerates_fenced_json_with_prose():
    reply = ('Here is the briefing you asked for:\n```json\n'
             + CANNED_JSON + '\n```\nLet me know if you need anything else.')
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client(reply), emails=EMAILS)
    assert 'error' not in result
    assert len(result['events']) == 3


def test_run_oneshot_malformed_output_returns_error_not_exception():
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client('sorry, I cannot do that'),
        emails=EMAILS)
    assert set(result.keys()) == {'error'} or 'error' in result
    assert result['error']


def test_run_oneshot_api_failure_returns_error():
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError('spend cap reached')
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=client, emails=EMAILS)
    assert 'error' in result and 'spend cap reached' in result['error']


def test_run_oneshot_unknown_user_returns_error():
    db = _mock_db()
    db.get_user.return_value = None
    result = oneshot_digest.run_oneshot(db, 'nope', client=_mock_client('{}'),
                                        emails=EMAILS)
    assert 'error' in result


def test_run_oneshot_empty_window_returns_empty_parsed_no_api_call():
    client = _mock_client(CANNED_JSON)
    result = oneshot_digest.run_oneshot(_mock_db(), 'u1', client=client,
                                        emails=[])
    assert 'error' not in result
    assert result['events'] == [] and result['action_items'] == []
    client.messages.create.assert_not_called()


def test_run_oneshot_caps_email_count():
    many = [dict(EMAILS[0]) for _ in range(oneshot_digest.MAX_EMAILS + 40)]
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client(CANNED_JSON), emails=many)
    assert result['_email_count'] == oneshot_digest.MAX_EMAILS


# ------------------------------------------------------------------ compare

def test_compare_overlap_math():
    oneshot = {
        'events': [
            {'title': 'Picture day — wear uniform'},
            {'title': 'Soccer practice moved to 4 PM'},
            {'title': 'Book fair volunteers needed'},
        ],
        'action_items': [{'task': 'Sign the permission slip'}],
    }
    pipeline = {
        'events': [
            {'title': 'Picture Day (wear uniform)'},       # fuzzy match
            {'title': 'PTA gala silent auction'},           # pipeline-only
        ],
        'action_items': [
            {'task': 'Sign permission slip'},               # fuzzy match
            {'task': 'Pay camp balance'},                   # pipeline-only
        ],
    }
    result = oneshot_digest.compare(oneshot, pipeline)

    assert result['counts']['events'] == {'oneshot': 3, 'pipeline': 2,
                                          'in_both': 1}
    assert result['counts']['action_items'] == {'oneshot': 1, 'pipeline': 2,
                                                'in_both': 1}
    assert result['events']['only_in_pipeline'] == ['PTA gala silent auction']
    assert sorted(result['events']['only_in_oneshot']) == [
        'Book fair volunteers needed', 'Soccer practice moved to 4 PM']
    assert result['action_items']['only_in_pipeline'] == ['Pay camp balance']
    assert result['action_items']['only_in_oneshot'] == []


def test_titles_match_threshold():
    assert oneshot_digest._titles_match('Picture Day', 'picture day photos')
    assert not oneshot_digest._titles_match('Picture Day', 'Soccer practice')
    assert not oneshot_digest._titles_match('', 'anything')


def test_compare_handles_empty_inputs():
    result = oneshot_digest.compare({}, {})
    assert result['counts']['events'] == {'oneshot': 0, 'pipeline': 0,
                                          'in_both': 0}


# ------------------------------------------------ stored-window comparator

def test_stored_window_parsed_reads_undismissed_rows(temp_db):
    uid = temp_db.create_user('stored@example.com', 'g-stored-1', 'Stored')
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " child_name) VALUES ('ev1', ?, 'Picture Day', '2026-08-21', 'Jack')",
            (uid,))
        cur.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " child_name, dismissed_at) VALUES ('ev2', ?, 'Dismissed thing',"
            " '2026-08-22', 'Jack', CURRENT_TIMESTAMP)", (uid,))
        cur.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline,"
            " child_name) VALUES ('ai1', ?, 'Sign slip', '2026-08-19', 'Lucie')",
            (uid,))
    parsed = oneshot_digest.stored_window_parsed(temp_db, uid, days=7)
    assert [e['title'] for e in parsed['events']] == ['Picture Day']
    assert [a['task'] for a in parsed['action_items']] == ['Sign slip']
    for key in ('summary', 'events', 'action_items', 'schedule_changes',
                'items_to_bring', 'coming_up'):
        assert key in parsed


# ------------------------------------------------------- endpoint gating

def test_endpoint_no_key_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/oneshot-preview').status_code == 404


def test_endpoint_wrong_key_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    r = client.get('/admin/oneshot-preview?key=wrong&user=a@b.c')
    assert r.status_code == 404


def test_endpoint_fails_closed_on_empty_admin_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', '')
    r = client.get('/admin/oneshot-preview?key=&user=a@b.c')
    assert r.status_code == 404


def test_endpoint_missing_user_param_400(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only')
    assert r.status_code == 400


def test_endpoint_unknown_user_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=nobody@example.com')
    assert r.status_code == 404


def test_endpoint_happy_path_with_mocked_runner(client, temp_db, monkeypatch):
    """run_oneshot is monkeypatched so no Gmail/Anthropic call happens; the
    route's JSON envelope + compare wiring is what's under test."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('one@example.com', 'g-one-1', 'One Shot')

    canned = {
        'summary': 'One thing.', 'events': [{'title': 'Picture Day',
        'date': '2026-08-21', 'time': '', 'child': 'Jack', 'location': '',
        'description': '', 'source_subject': 'Picture Day'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [], '_email_count': 5, '_model': 'test-model',
    }
    monkeypatch.setattr(oneshot_digest, 'run_oneshot',
                        lambda *a, **kw: dict(canned))

    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=one@example.com&days=7&compare=1')
    assert r.status_code == 200
    d = r.get_json()
    assert d['parsed']['events'][0]['title'] == 'Picture Day'
    assert d['emails_in_window'] == 5
    assert d['compare']['counts']['events']['oneshot'] == 1
    assert 'NOT a fresh' in d['compare']['comparison_source']
    # Internal metadata keys don't leak into the parsed payload.
    assert not any(k.startswith('_') for k in d['parsed'])


def test_endpoint_error_result_returns_502(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('two@example.com', 'g-two-1', 'Two Shot')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot',
                        lambda *a, **kw: {'error': 'API spend cap reached'})
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=two@example.com')
    assert r.status_code == 502
    assert 'spend cap' in r.get_json()['error']


def test_endpoint_assurance_preview_never_stamps_no_claude(
        client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('SCHOOL_CALENDAR_ASSURANCE', raising=False)
    uid = temp_db.create_user('alixgrosbard@gmail.com', 'g-prev-ep', 'Alix')
    temp_db.add_child(uid, 'Jack', school='ECFS')
    import school_calendar as sc
    cal = sc.apply_dates(
        temp_db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')

    def boom(*a, **kw):
        raise AssertionError('oneshot must not run on cheap assurance preview')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot', boom)
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', boom)

    r = client.get(
        '/admin/oneshot-preview?key=test-admin-key-only'
        '&user=alixgrosbard@gmail.com&assurance=1&today=2026-08-16')
    assert r.status_code == 200
    d = r.get_json()
    assert d['preview'] is True
    assert d['stamped'] is False
    assert d['lines'] == [
        "We've got Ethical Culture Fieldston's calendar. "
        "No days off in the next 30 days, but one date to know is below."
    ]
    assert d['school_started'][0]['started'] is False
    assert temp_db.school_calendar_announced(uid, cal['id']) is False

    html = client.get(
        '/admin/oneshot-preview?key=test-admin-key-only'
        '&user=alixgrosbard@gmail.com&assurance=1&render=1&today=2026-08-16')
    assert html.status_code == 200
    assert b'got Ethical Culture Fieldston' in html.data
    assert b'date to know' in html.data
    assert temp_db.school_calendar_announced(uid, cal['id']) is False


def test_preview_memory_1_uses_engine_not_hour0(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('one@example.com', 'g-one-1', 'One Shot')
    called = {}

    def fake_engine(*a, **kw):
        called['persist'] = kw.get('persist')
        return {
            'summary': 'x', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
            '_email_count': 1, '_model': 't',
        }

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_engine)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot',
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError('hour0 should not run')))
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=one@example.com&memory=1')
    assert r.status_code == 200
    d = r.get_json()
    assert d['engine'] == 'digest_2_0_memory'
    assert called.get('persist') is False


def test_preview_bg_1_needs_memory(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('one@example.com', 'g-one-1', 'One Shot')
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=one@example.com&bg=1')
    assert r.status_code == 400
    assert 'memory=1' in r.get_json()['error']


def test_preview_bg_1_spawns_and_does_not_run_engine_on_request(
        client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('one@example.com', 'g-one-1', 'One Shot')
    spawned = {}

    def fake_spawn(uid, email, days=7):
        spawned['uid'] = uid
        spawned['email'] = email
        spawned['days'] = days
        return None

    monkeypatch.setattr(oneshot_digest, 'spawn_preview', fake_spawn)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError('engine must not run on the request thread')))
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot',
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError('hour0 must not run')))
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=one@example.com&memory=1&render=1&bg=1')
    assert r.status_code == 200
    d = r.get_json()
    assert d['status'] == 'started'
    assert d['persist'] is False
    assert d['send'] is False
    assert spawned.get('email') == 'one@example.com'
    assert spawned.get('days') == 7


def test_spawn_preview_saves_html_and_does_not_email(monkeypatch, tmp_path):
    monkeypatch.setattr(oneshot_digest, 'shadow_artifact_dir',
                        lambda: str(tmp_path))
    called = {}

    def fake_engine(*a, **kw):
        called['persist'] = kw.get('persist')
        return {
            'summary': 'x', 'events': [], 'action_items': [],
            '_email_count': 1, '_model': 't',
        }

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_engine)
    monkeypatch.setattr(
        oneshot_digest, 'render_oneshot_html',
        lambda *a, **kw: ('<p>Complete Awana form</p>', 't', 'Briefing'))

    class FakeDB:
        pass

    monkeypatch.setattr('database.Database', lambda: FakeDB())
    emailed = []

    def no_send(*a, **kw):
        emailed.append(1)
        raise AssertionError('preview must not send mail')

    monkeypatch.setattr(oneshot_digest, 'send_shadow_digest', no_send)
    t = oneshot_digest.spawn_preview(
        'u1', 'allison.hamilton33@gmail.com', days=7)
    t.join(3)
    assert t.is_alive() is False
    assert called.get('persist') is False
    files = list(tmp_path.glob('*.html'))
    assert files
    body = files[0].read_text()
    assert 'Complete Awana form' in body
    assert '2.0 preview' in body
    marker = '<!-- day-highlights-diagnostic:'
    payload = json.loads(body.split(marker, 1)[1].split(' -->', 1)[0])
    assert payload['version'] == 1
    assert set(payload) == {'version', 'stages', 'rejections'}
    # The artifact header names the preview's account. The diagnostic comment
    # itself is fixed counters only and cannot echo account or Digest content.
    comment = body.split(marker, 1)[1].split(' -->', 1)[0]
    assert 'allison.hamilton33@gmail.com' not in comment
    assert 'Complete Awana form' not in comment
    assert emailed == []


def test_spawn_preview_resets_diagnostic_context_when_engine_raises(monkeypatch, tmp_path):
    import day_highlights

    monkeypatch.setattr(oneshot_digest, 'shadow_artifact_dir',
                        lambda: str(tmp_path))
    original_context = day_highlights.preview_diagnostics
    after_exit = []

    @contextmanager
    def observed_context():
        try:
            with original_context() as collector:
                yield collector
        finally:
            after_exit.append(day_highlights._PREVIEW_DIAGNOSTICS.get() is None)

    monkeypatch.setattr(day_highlights, 'preview_diagnostics', observed_context)
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('boom')))

    class FakeDB:
        pass

    monkeypatch.setattr('database.Database', lambda: FakeDB())
    thread = oneshot_digest.spawn_preview('u1', 'preview@example.com')
    thread.join(3)

    assert thread.is_alive() is False
    assert after_exit == [True]
    assert 'Preview failed: boom' in next(tmp_path.glob('*.html')).read_text()


def test_shadow_endpoints_no_key_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/oneshot-shadows').status_code == 404
    assert client.get('/admin/oneshot-shadows/view?file=x').status_code == 404
    assert client.get('/admin/oneshot-shadows/run?user=all').status_code == 404


def test_shadow_run_refuses_stranger_and_dry_does_not_spawn(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-shadows/run?key=test-admin-key-only'
                   '&user=eve@evil.com&execute=1')
    assert r.status_code == 400
    with patch.object(oneshot_digest, 'spawn_shadow') as spawn:
        r = client.get('/admin/oneshot-shadows/run?key=test-admin-key-only'
                       '&user=beckykatzdavis@gmail.com')
    assert r.status_code == 200
    d = r.get_json()
    assert d['execute'] is False
    assert d['persist'] is False
    spawn.assert_not_called()


def test_shadow_run_refuses_unknown_model(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-shadows/run?key=test-admin-key-only'
                   '&user=jpkafenbaum@gmail.com&model=gpt-4&execute=1')
    assert r.status_code == 400
    d = r.get_json()
    assert 'unknown model' in d['error']
    assert 'claude-sonnet-5' in d['allowed']


def test_shadow_run_passes_sonnet_5_to_spawn(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('jpkafenbaum@gmail.com', 'g-jordan', 'Jordan')
    with patch.object(oneshot_digest, 'spawn_shadow') as spawn:
        r = client.get('/admin/oneshot-shadows/run?key=test-admin-key-only'
                       '&user=jpkafenbaum@gmail.com&model=sonnet-5'
                       '&execute=1')
    assert r.status_code == 200
    d = r.get_json()
    assert d['model'] == 'claude-sonnet-5'
    spawn.assert_called_once()
    args, kwargs = spawn.call_args
    assert kwargs.get('model') == 'claude-sonnet-5' or (
        len(args) >= 3 and args[2] == 'claude-sonnet-5')


def _jp_live_kids():
    return [
        {'name': 'Julian', 'grade': -1,
         'school': 'Central Synagogue Nursery School'},
        {'name': 'Mason', 'grade': 1, 'school': 'PS 267'},
        {'name': 'Spencer', 'grade': -3},
    ]


def test_oneshot_attribution_fixes_moves_3k_off_baby(monkeypatch):
    monkeypatch.setenv('GRADE_LEVEL_ATTRIBUTION_VETO', '1')
    parsed = {'events': [], 'action_items': [{
        'task': "Complete and bring registration packet for Spencer's 3K "
                "enrollment",
        'child': 'Spencer',
        'gmail_id': 'g1',
        'source_subject': 'East 57th 3K Acceptance',
    }]}
    emails = [{'gmail_id': 'g1', 'subject': 'East 57th 3K Acceptance',
               'body': 'Please complete the registration packet.'}]
    out = oneshot_digest._apply_oneshot_attribution_fixes(
        parsed, _jp_live_kids(), emails,
        user_email='jpkafenbaum@gmail.com')
    assert out['action_items'][0]['child'] == 'Julian'
    assert 'Spencer' not in out['action_items'][0]['task']
    assert 'Julian' in out['action_items'][0]['task']


def test_oneshot_attribution_fixes_veto_off_leaves_spencer(monkeypatch):
    """No fleet 3K keyword route. Veto off → pill stays on Spencer."""
    monkeypatch.delenv('GRADE_LEVEL_ATTRIBUTION_VETO', raising=False)
    parsed = {'events': [], 'action_items': [{
        'task': "Complete and bring registration packet for Spencer's 3K "
                "enrollment",
        'child': 'Spencer',
        'source_subject': 'East 57th 3K Acceptance',
    }]}
    out = oneshot_digest._apply_oneshot_attribution_fixes(
        parsed, _jp_live_kids(), [],
        user_email='jpkafenbaum@gmail.com')
    assert out['action_items'][0]['child'] == 'Spencer'


def test_water_fill_never_below_even_share_and_never_over_budget():
    needs = [100, 50, 20000, 9000, 0, 30000]
    caps = oneshot_digest._water_fill(needs, 6 * 4000, 16000)
    assert sum(caps) <= 6 * 4000
    assert all(cap <= 16000 for cap in caps)
    assert all(cap >= min(need, 4000) for cap, need in zip(caps, needs))
    assert caps[0] == 100 and caps[1] == 50 and caps[4] == 0
    # Unused room from short blocks reaches the long ones.
    assert caps[2] > 4000 and caps[5] > 4000


def test_crowded_window_long_notice_tail_survives_beside_short_mail():
    """A 40-email chunk used to give every email the same 7,500 characters,
    so one long school notice lost its tail while short notes left their
    share unused. The tail now reaches the writer, and the prompt, the proof
    checks and the budget all agree."""
    short = [{'gmail_id': f'short-{i}', 'sender': 's@example.test',
              'subject': f'Note {i}', 'date': '', 'body': 'Pickup at 3.'}
             for i in range(39)]
    long_notice = {'gmail_id': 'long', 'sender': 'school@example.test',
                   'subject': 'Weekly notice', 'date': '',
                   'body': ('Section text. ' * 800) +
                           'LATE_SECTION_FACT_4k Open School Night childcare '
                           'signup closes Sep 26.'}
    emails = short + [long_notice]
    count = oneshot_digest._writer_source_block_count(emails)
    visible = oneshot_digest._writer_visible_source_emails(
        emails, one_brain=True, source_count=count)
    assert 'LATE_SECTION_FACT_4k' in visible[-1]['body']
    assert sum(len(e['body']) for e in visible) <= (
        oneshot_digest._writer_body_limit(count, True) * count)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'parent@example.test'}, [], emails, '2026-09-22',
        one_brain_override=True)
    assert 'LATE_SECTION_FACT_4k' in prompt
