"""Tests for recover_party_invite_events — the deterministic backstop that
turns a party-platform invite into a DATED event when the parser only
produced a dateless RSVP to-do.

Hardened per senior review: platform-only gating, party-date ranking (not
'first date wins'), co-located times, correct 'child' field, fold the orphan
RSVP to-do, and N/N false-positive guards.
"""
import claude_parser

RUSSELL_BODY = (
    "We are looking forward to celebrating Russell's 7th Birthday this "
    "Thursday 6/4! Please be sure to email your child's teacher... You will "
    "need to pick up your child from the party when it concludes, which is at "
    "Bleecker Trading UWS on 185 W. 80th Street at 5:00pm."
)

CELINA_BODY = (
    "For: Lucie Grosbard VIEW THE CARD Celina's 4th Birthday Party "
    "Sunday, June 7 1:30PM - 3:30PM EDT Chelsea Piers Field House"
)


def _russell_email():
    return {
        'id': 'R1',
        'subject': "Russell's 7th Birthday Party Reminder",
        'sender': 'Randi Asnas <paperlesspost@paperlesspost.com>',
        'date': 'Mon, 01 Jun 2026 22:22:26 +0000',
        'body': RUSSELL_BODY,
    }


def test_recovers_russell_dated_event_date_only():
    # The only time in the body (5pm) is a far-away PICKUP time, not co-located
    # with the date — so we emit date-only rather than staple a wrong time.
    all_results = {'events': [], 'action_items': []}
    added = claude_parser.recover_party_invite_events(all_results, [_russell_email()])
    assert len(added) == 1
    ev = all_results['events'][0]
    assert ev['date'] == '2026-06-04'
    assert ev['child'] == 'Family'
    assert 'Russell' in ev['title'] and 'Reminder' not in ev['title']
    assert ev['gmail_id'] == 'R1'


def test_celina_attributes_to_invitee_via_for_line():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'C1', 'subject': "Celina's 4th Birthday Party",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Thu, 30 Apr 2026 02:43:47 +0000', 'body': CELINA_BODY,
    }]
    added = claude_parser.recover_party_invite_events(
        all_results, emails, known_children=[{'name': 'Lucie'}])
    assert len(added) == 1
    ev = all_results['events'][0]
    assert ev['date'].startswith('2026-06-07')
    assert '13:30' in ev['date']
    assert ev['child'] == 'Lucie'      # the field the pipeline actually reads


def test_picks_party_date_not_rsvp_deadline():
    # The senior panel's exact failing case: "RSVP by June 5 ... party June 13".
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'P1', 'subject': "You're invited",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Reminder to RSVP by Friday, June 5. The party is Saturday, June 13 at 2:00pm.",
    }]
    added = claude_parser.recover_party_invite_events(all_results, emails)
    assert len(added) == 1
    assert all_results['events'][0]['date'] == '2026-06-13 14:00'


def test_ignores_order_number_picks_real_date():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'O1', 'subject': "Party details",
        'sender': 'evite@evite.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Order #6/4 confirmed. The party is June 13 at 2pm.",
    }]
    added = claude_parser.recover_party_invite_events(all_results, emails)
    assert len(added) == 1
    assert all_results['events'][0]['date'].startswith('2026-06-13')


def test_folds_orphan_rsvp_action_into_event():
    all_results = {
        'events': [],
        'action_items': [{
            'task': "RSVP to Russell's 7th Birthday Party",
            'child': 'Family', 'gmail_id': 'R1', 'deadline': None,
        }],
    }
    claude_parser.recover_party_invite_events(all_results, [_russell_email()])
    act = all_results['action_items'][0]
    assert act['deadline'] == '2026-06-04'
    assert act['related_event_title'] == "Russell's 7th Birthday Party"


def test_does_not_duplicate_when_event_already_extracted():
    all_results = {
        'events': [{'title': "Russell's party", 'date': '2026-06-04', 'gmail_id': 'R1'}],
        'action_items': [],
    }
    added = claude_parser.recover_party_invite_events(all_results, [_russell_email()])
    assert added == []
    assert len(all_results['events']) == 1


def test_no_event_when_date_is_behind_a_link():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'G1', 'subject': "Areef's Birthday Celebration",
        'sender': 'noreply@greenvelope.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': 'Natasha sent you an invitation. Please click the link below to RSVP.',
    }]
    assert claude_parser.recover_party_invite_events(all_results, emails) == []


def test_non_platform_sender_is_never_synthesized():
    # Subject says "birthday party" but the sender is not an invite platform —
    # do NOT fabricate an event (marketing/newsletters/personal mail).
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'N1', 'subject': "Maya's Birthday Party",
        'sender': 'mom@gmail.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Join us Saturday, June 13 at 2pm!",
    }]
    assert claude_parser.recover_party_invite_events(all_results, emails) == []


def test_platform_promo_with_no_event_cue_makes_no_event():
    # Party PLATFORMS send marketing too. A date with no party/birthday cue
    # near it must NOT become a fabricated event.
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'M1', 'subject': "Save 30% on holiday cards",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Save 30% on holiday cards. Offer ends January 15.",
    }]
    assert claude_parser.recover_party_invite_events(all_results, emails) == []


def test_platform_membership_renewal_makes_no_event():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'M2', 'subject': "Your Premium membership",
        'sender': 'evite@evite.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Your Premium membership renews on June 30. Manage your plan anytime.",
    }]
    assert claude_parser.recover_party_invite_events(all_results, emails) == []


def test_low_signal_titles_not_collapsed():
    # Two different parties with junk 'You're invited' subjects on adjacent
    # days must NOT dedup into one (honoree is unknown -> no honoree dedup).
    all_results = {'events': [], 'action_items': []}
    emails = [
        {'id': 'L1', 'subject': "You're invited",
         'sender': 'paperlesspost@paperlesspost.com',
         'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
         'body': "Join us for the party on June 13 at the park."},
        {'id': 'L2', 'subject': "You're invited",
         'sender': 'paperlesspost@paperlesspost.com',
         'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
         'body': "Join us for the party on June 14 at the museum."},
    ]
    added = claude_parser.recover_party_invite_events(all_results, emails)
    assert len(added) == 2


def test_attribute_only_via_addressee_not_guest_list():
    assert claude_parser._attribute_party_kid(
        "Birthday Party", "Guests: Mia, Lucie, Sam", [{'name': 'Lucie'}]) == 'Family'


def test_attribute_does_not_pick_the_honoree():
    assert claude_parser._attribute_party_kid(
        "Jack's Birthday Party", "For: Jack", [{'name': 'Jack'}]) == 'Family'


def test_attribute_addressee_invitee():
    assert claude_parser._attribute_party_kid(
        "Celina's 4th Birthday Party", "For: Lucie", [{'name': 'Lucie'}]) == 'Lucie'


def test_recovered_event_not_stolen_by_title_routing():
    # known_children names 'Russell' (a classmate sharing the kid's name);
    # title-name routing must not promote the synthesized party off 'Family'.
    p = claude_parser.ClaudeParser.__new__(claude_parser.ClaudeParser)
    p.known_children = [{'name': 'Russell'}]
    all_results = {'events': [], 'action_items': []}
    claude_parser.recover_party_invite_events(all_results, [_russell_email()])
    ev = all_results['events'][0]
    assert ev['child'] == 'Family'
    routed = p._enforce_title_name_routing([ev])
    assert routed[0]['child'] == 'Family'


def test_attend_by_deadline_phrasing_not_chosen():
    # 'attend by Friday, June 5' is the RSVP deadline; June 13 is the party.
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'D1', 'subject': "You're invited",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Kindly let us know if you can attend by Friday, June 5. "
                "Party: Saturday, June 13 at 2pm.",
    }]
    added = claude_parser.recover_party_invite_events(all_results, emails)
    assert len(added) == 1
    assert all_results['events'][0]['date'] == '2026-06-13 14:00'


def test_pickup_time_not_used_as_start():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'PU1', 'subject': "Birthday party details",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "The party is June 13. Pickup at 5pm.",
    }]
    claude_parser.recover_party_invite_events(all_results, emails)
    assert all_results['events'][0]['date'] == '2026-06-13'   # date-only


def test_title_derived_from_body_when_subject_low_signal():
    all_results = {'events': [], 'action_items': []}
    emails = [{
        'id': 'T1', 'subject': "You're invited!",
        'sender': 'evite@evite.com',
        'date': 'Mon, 01 Jun 2026 00:00:00 +0000',
        'body': "Join us for Maya's 5th Birthday Party on June 13 at 2pm!",
    }]
    claude_parser.recover_party_invite_events(all_results, emails)
    assert 'Maya' in all_results['events'][0]['title']


def test_folds_respond_to_action_vocab():
    all_results = {
        'events': [],
        'action_items': [{
            'task': "Respond to Russell's party invite",
            'child': 'Family', 'gmail_id': 'R1', 'deadline': None,
        }],
    }
    claude_parser.recover_party_invite_events(all_results, [_russell_email()])
    act = all_results['action_items'][0]
    assert act['deadline'] == '2026-06-04'
    assert act['related_event_title']


def test_cross_email_dedup_skips_reminder_when_event_exists():
    all_results = {
        'events': [{'title': "Russell's 7th Birthday Party", 'date': '2026-06-04', 'gmail_id': 'A1'}],
        'action_items': [],
    }
    emails = [{
        'id': 'B1', 'subject': "Russell's 7th Birthday Party Reminder",
        'sender': 'paperlesspost@paperlesspost.com',
        'date': 'Wed, 03 Jun 2026 00:00:00 +0000',
        'body': "Reminder: Russell's 7th Birthday this Thursday 6/4 at the park.",
    }]
    added = claude_parser.recover_party_invite_events(all_results, emails)
    assert added == []
    assert len(all_results['events']) == 1


def test_verifier_skips_recovered_events():
    # The AI date-grounding pass must not re-drop a deterministically
    # recovered event (it would only see a bare '6/4').
    p = claude_parser.ClaudeParser.__new__(claude_parser.ClaudeParser)

    def _boom(*a, **k):
        raise AssertionError("grounding must be skipped for recovered events")

    p._verify_grounding = _boom
    parsed = {
        'events': [{'title': "Russell's party", 'date': '2026-06-04',
                    'gmail_id': 'R1', '_recovered_from': 'party_invite'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    out = p.verify_extractions(parsed, emails=[{'id': 'R1', 'body': 'this Thursday 6/4'}])
    assert len(out['events']) == 1
