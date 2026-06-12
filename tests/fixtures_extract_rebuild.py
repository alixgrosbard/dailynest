"""Fixtures for the extract-powered preview rebuild (2026-06-12).

Built from the EXACT stored shapes observed in the founder's June-11/12
previews (anonymized): the Benny note/venue/dropoff trio, the calendar-
boilerplate item, and the TRP instruction pile. The contaminated rows are
what the OLD parser stored; the emails + stubbed extractor responses are
what the NEW pipeline reads instead.

Dates are generated relative to ``today`` so the committed test stays
green forever; the SHAPES are verbatim.
"""

from datetime import date, timedelta


def _fmt_long(d: date) -> str:
    """'Saturday, June 13' (no leading zero)."""
    return f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}"


def _fmt_short(d: date) -> str:
    """'June 13'."""
    return f"{d.strftime('%B')} {d.day}"


def contaminated_store_rows(today: date):
    """The old parser's stored fragments, as they sat in radar_items
    tonight. Every one must be wiped (status_reason=
    'superseded_by_extract_v1') by the one-time reset."""
    benny_day = (today + timedelta(days=2)).isoformat()
    daniel_day = (today + timedelta(days=1)).isoformat()
    trp_day = (today + timedelta(days=4)).isoformat()
    return [
        # --- the Benny trio ---
        {'kind': 'dated', 'date': benny_day, 'time': '14:00', 'kids': [],
         'title': 'Event at The Dalton School - PE Center, 200 E 87th St'},
        {'kind': 'dateless', 'kids': ['Jack'],
         'title': 'Note: siblings cannot be accommodated at the party'},
        {'kind': 'deadline', 'date': benny_day, 'kids': ['Jack'],
         'title': "Drop off Benny at the PE Center entrance by 1:45 PM"},
        # --- the calendar-boilerplate item ---
        {'kind': 'dated', 'date': daniel_day, 'time': '14:00',
         'kids': ['Lucie'],
         'title': 'Add the June 12 event to your calendar'},
        # --- the TRP instruction pile ---
        {'kind': 'deadline', 'date': trp_day, 'kids': ['Jack'],
         'title': 'Take no action if you wish to keep the Tuition Refund '
                  'Plan coverage'},
        {'kind': 'dateless', 'kids': ['Jack'],
         'title': 'Alternatively, mail a check to the business office if '
                  'paying by mail'},
        {'kind': 'dateless', 'kids': ['Jack'],
         'title': 'Review your tuition insurance statement'},
    ]


def run_emails(today: date):
    """This run's scanned email dicts (the gmail_client._get_email_details
    shape): the three real-world things behind the fragments above."""
    benny_d = today + timedelta(days=2)
    daniel_d = today + timedelta(days=1)
    rsvp_d = today
    trp_d = today + timedelta(days=4)
    sent = _fmt_long(today)
    return [
        {'id': 'em-benny', 'sender':
            'Paperless Post <invitations@paperlesspost.com>',
         'subject': "You're invited to Benny's 7th Birthday Party!",
         'date': sent,
         'body': (
             f"Join us for Benny's 7th Birthday Party on "
             f"{_fmt_long(benny_d)} from 2:00pm to 4:00pm at The Dalton "
             f"School - PE Center, 200 E 87th St. "
             f"Note: siblings cannot be accommodated at the party. "
             f"Please drop off at the PE Center entrance by 1:45 PM. "
             f"Make sure the Knicks gear is ready for Benny's party.")},
        {'id': 'em-daniel', 'sender': 'Evite <invites@evite.com>',
         'subject': "Daniel's 4th Birthday Party",
         'date': sent,
         'body': (
             f"Daniel's 4th Birthday Party is on {_fmt_long(daniel_d)} at "
             f"2:00pm at Little Shop of Crafts. "
             f"Please RSVP by {_fmt_short(rsvp_d)}. "
             f"Add the {_fmt_short(daniel_d)} event to your calendar. "
             f"Going? Yes/No/Maybe")},
        {'id': 'em-trp', 'sender':
            'ECFS Business Office <businessoffice@ecfs.org>',
         'subject': 'Tuition Refund Plan (TRP) enrollment - action '
                    'required by ' + _fmt_short(trp_d),
         'date': sent,
         'body': (
             f"The Tuition Refund Plan (TRP) election for Jack is due by "
             f"{_fmt_short(trp_d)}. Take no action if you wish to keep the "
             f"coverage. Alternatively, mail a check to the business office "
             f"if paying by mail. Review your tuition insurance statement "
             f"and watch the TRP video before deciding.")},
    ]


def stub_llm_responses(today: date):
    """What a well-behaved radar_extract call returns for each email: ONE
    thing per real-world thing, details attached, rsvp a property, every
    date carrying a verbatim span receipt. Includes one model-noise
    boilerplate thing (the calendar chrome) to prove the resolver kills it.
    Keyed by a substring of the email subject."""
    benny_d = today + timedelta(days=2)
    daniel_d = today + timedelta(days=1)
    rsvp_d = today
    trp_d = today + timedelta(days=4)
    return {
        "Benny's 7th Birthday Party": (
            '{"things": [{'
            '"title": "Benny\'s 7th Birthday Party",'
            '"kind": "dated", "date": "' + benny_d.isoformat() + '",'
            '"time": "14:00", "end_date": null,'
            '"kids": ["Jack"], "audience": "kid",'
            '"org": "Paperless Post",'
            '"location": "The Dalton School - PE Center, 200 E 87th St",'
            '"details": ['
            '{"text": "Siblings cannot be accommodated", "span": "Note: '
            'siblings cannot be accommodated at the party"},'
            '{"text": "Drop off at the PE Center entrance by 1:45 PM", '
            '"span": null},'
            '{"text": "Wear Knicks gear", "span": null}],'
            '"rsvp": null,'
            '"span": "' + _fmt_long(benny_d) + '"}]}'
        ),
        "Daniel's 4th Birthday Party": (
            '{"things": [{'
            '"title": "Daniel\'s 4th Birthday Party",'
            '"kind": "dated", "date": "' + daniel_d.isoformat() + '",'
            '"time": "14:00", "end_date": null,'
            '"kids": ["Lucie"], "audience": "kid",'
            '"org": "Evite", "location": "Little Shop of Crafts",'
            '"details": [],'
            '"rsvp": {"required": true, "by": "' + rsvp_d.isoformat()
            + '", "span": "RSVP by ' + _fmt_short(rsvp_d) + '"},'
            '"span": "' + _fmt_long(daniel_d) + '"},'
            # model noise: the calendar chrome emitted as a thing — the
            # resolver must nest/dismiss it, never render it.
            '{"title": "Add the ' + _fmt_short(daniel_d)
            + ' event to your calendar",'
            '"kind": "dated", "date": "' + daniel_d.isoformat() + '",'
            '"time": "14:00", "end_date": null,'
            '"kids": ["Lucie"], "audience": "kid",'
            '"org": "Evite", "location": null, "details": [],'
            '"rsvp": null,'
            '"span": "' + _fmt_short(daniel_d) + '"}]}'
        ),
        'Tuition Refund Plan': (
            '{"things": [{'
            '"title": "Tuition Refund Plan (TRP) enrollment decision",'
            '"kind": "deadline", "date": "' + trp_d.isoformat() + '",'
            '"time": null, "end_date": null,'
            '"kids": ["Jack"], "audience": "kid",'
            '"org": "ECFS Business Office", "location": null,'
            '"details": ['
            '{"text": "Take no action to keep the coverage", "span": null},'
            '{"text": "Alternatively, mail a check to the business office", '
            '"span": null},'
            '{"text": "Review your tuition insurance statement", '
            '"span": null},'
            '{"text": "Watch the TRP video", "span": null}],'
            '"rsvp": null,'
            '"span": "due by ' + _fmt_short(trp_d) + '"}]}'
        ),
    }


def make_stub_llm(today: date):
    """llm_call(prompt) -> canned JSON, routed by the SUBJECT line the
    extraction prompt embeds. Unknown prompts return an empty things list."""
    responses = stub_llm_responses(today)
    calls = []

    def _call(prompt):
        calls.append(prompt)
        for key, raw in responses.items():
            if key in prompt:
                return raw
        return '{"things": []}'

    _call.calls = calls
    return _call
