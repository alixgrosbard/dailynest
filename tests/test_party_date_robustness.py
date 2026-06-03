"""Audit round-4 must-fixes on party-date selection (the panel's exact cases):
#1 a time-range ("2-4") must not be read as a date and beat the real party date;
#2 a phone number ("Call us at 12/5") must not fabricate a party date;
#3 a LONE cue-anchored date must still recover (the deadline demotion is a
   tie-breaker, not a hard reject) — fixes a recall regression.
"""
import claude_parser


def _recover(body, subject="You're invited"):
    ar = {'events': [], 'action_items': []}
    em = [{'id': 'x', 'subject': subject,
           'sender': 'paperlesspost@paperlesspost.com',
           'date': 'Mon, 01 Jun 2026 00:00:00 +0000', 'body': body}]
    claude_parser.recover_party_invite_events(ar, em)
    return ar['events']


def test_lone_cue_date_recovers_even_with_attend_wording():   # #3 recall regression
    evs = _recover("We hope you can attend! Come celebrate June 13 at 2pm.")
    assert len(evs) == 1
    assert evs[0]['date'].startswith('2026-06-13')


def test_time_range_not_read_as_date():                        # #1
    evs = _recover("Jack's party! It's the 6/13 from 2-4.")
    assert len(evs) == 1
    assert evs[0]['date'].startswith('2026-06-13')             # not a 2027-02-04 phantom


def test_phone_number_not_fabricated_as_date():                # #2
    evs = _recover("Come celebrate Jack's birthday! Call us at 12/5 with questions.")
    assert evs == []                                           # 12/5 is a phone, not a party date


def test_lone_party_date_far_from_cue_recovers():              # senior-review #1
    # 'party' sits ~46 chars before the date (different sentence). With a ±30
    # cue window this was silently dropped; ±60 recovers it. The platform gate
    # + phone/deadline guards still prevent marketing fabrication.
    evs = _recover("Come celebrate at a party! Looking forward to this amazing event. June 20 at 3:00 PM.")
    assert len(evs) == 1
    assert evs[0]['date'].startswith('2026-06-20')


def test_rsvp_by_then_party_still_picks_party():               # regression of the original case
    evs = _recover("Reminder to RSVP by Friday, June 5. The party is Saturday, June 13 at 2:00pm.")
    assert len(evs) == 1
    assert evs[0]['date'] == '2026-06-13 14:00'


def test_runon_body_attributes_only_addressee_not_later_mention():   # should-fix #3
    # One-line body: addressee is "The Smith Family"; a registered kid (Maya)
    # is mentioned LATER in the same line — must not attribute to Maya.
    assert claude_parser._attribute_party_kid(
        "You're invited",
        "For: The Smith Family VIEW THE CARD Maya is so excited to celebrate",
        [{'name': 'Maya'}]) == 'Family'


def test_addressee_bounded_still_finds_real_invitee():
    # Celina one-liner: addressee Lucie, then platform UI + the honoree.
    assert claude_parser._attribute_party_kid(
        "Celina's 4th Birthday Party",
        "For: Lucie Grosbard VIEW THE CARD Celina's 4th Birthday Party",
        [{'name': 'Lucie'}]) == 'Lucie'
