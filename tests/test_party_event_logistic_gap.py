"""Party-event recovery must fire when a party-platform email yielded only
mis-classified LOGISTICS (no clean party event).

Anchor (Benny, 2026-06-09): "Update: Benny's 7th Birthday Party" from
paperlesspost.com produced an event titled "Decide whether to use the drop-off
option at Benny's birthday party" (a logistic) + an "Arrive…" to-do — but never a
"Benny's 7th Birthday Party" event. The old idempotency guard saw *an* event for
that email and skipped recovery, so the party never surfaced as a dated event.
Now recovery only treats a CLEAN party title as already-captured.
"""

import claude_parser
from claude_parser import _is_clean_party_title


def test_clean_party_titles():
    assert _is_clean_party_title("Benny's 7th Birthday Party")
    assert _is_clean_party_title("Russell's party")
    assert _is_clean_party_title("Mia's Birthday Celebration")


def test_logistic_titles_are_not_clean_party_titles():
    assert not _is_clean_party_title("Decide whether to use the drop-off option at Benny's birthday party")
    assert not _is_clean_party_title("Arrive at Benny's birthday party promptly at 10:30am")
    assert not _is_clean_party_title("RSVP for Mia's birthday party")
    assert not _is_clean_party_title("Wear Knicks gear to Benny's party")
    assert not _is_clean_party_title("")


def _benny_email():
    return {
        'id': 'BEN1',
        'subject': "Update: Benny's 7th Birthday Party",
        'sender': "Rappaport Family <paperlesspost@paperlesspost.com>",
        'date': 'Mon, 08 Jun 2026 00:00:00 +0000',
        'body': "You're invited to Benny's birthday party! Come celebrate on "
                "Thursday, June 11 at 10:30am at Chelsea Piers. Drop-off is optional.",
    }


def test_recovers_party_when_only_a_logistic_event_exists():
    # The email already produced a logistic event (mis-classified) — recovery
    # must STILL synthesize the real dated party event.
    all_results = {
        'events': [{'title': "Decide whether to use the drop-off option at Benny's birthday party",
                    'date': '2026-06-11', 'gmail_id': 'BEN1'}],
        'action_items': [],
    }
    added = claude_parser.recover_party_invite_events(all_results, [_benny_email()])
    assert len(added) == 1
    ev = added[0]
    assert "Benny" in ev['title'] and ("birthday" in ev['title'].lower() or "party" in ev['title'].lower())
    assert ev['date'][:10] == '2026-06-11'
    # The logistic event is untouched; the real party is now ALSO present.
    titles = [e['title'] for e in all_results['events']]
    assert any(claude_parser._is_clean_party_title(t) for t in titles)


def test_still_no_duplicate_when_a_clean_party_event_exists():
    # If the model DID emit the clean party, recovery must not duplicate it.
    all_results = {
        'events': [{'title': "Benny's 7th Birthday Party", 'date': '2026-06-11', 'gmail_id': 'BEN1'}],
        'action_items': [],
    }
    added = claude_parser.recover_party_invite_events(all_results, [_benny_email()])
    assert added == []
    assert len(all_results['events']) == 1
