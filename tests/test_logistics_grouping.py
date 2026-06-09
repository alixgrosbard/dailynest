"""Guard for the same-email/same-party logistics grouping (the Benny duplication fix).

Must fold Benny's 4 logistics into one group, and must NOT reproduce the over-merge
traps (distinct parties from different emails; camp theme days with no party phrase).
"""

from logistics_grouping import group_logistics, event_key


def _a(title, src):
    return {"title": title, "source_email_id": src}


def test_benny_four_logistics_fold_into_one():
    items = [
        _a("Arrive at Benny's birthday party promptly at 10:30am", "rappaport-1"),
        _a("Wear Knicks gear to Benny's birthday party (special request)", "rappaport-1"),
        _a("Do not bring siblings to Benny's birthday party", "rappaport-1"),
        _a("Decide whether to use drop-off option at Benny's birthday party", "rappaport-1"),
    ]
    groups = group_logistics(items)
    folds = [g for g in groups if len(g) > 1]
    assert len(folds) == 1 and len(folds[0]) == 4


def test_distinct_parties_different_emails_not_grouped():
    items = [
        _a("Open Paperless Post to RSVP for Mia's 7th Birthday Party", "email-a"),
        _a("Open Paperless Post to RSVP for Myla's 7th Birthday Party", "email-b"),
    ]
    groups = group_logistics(items)
    assert all(len(g) == 1 for g in groups)   # different honorees + different emails


def test_two_parties_same_email_still_separate():
    # Even if two parties were mentioned in one email, different honorees -> separate.
    items = [
        _a("RSVP for Charlie's 4th Birthday Party", "digest-1"),
        _a("RSVP for Daniel's 4th Birthday Party", "digest-1"),
    ]
    groups = group_logistics(items)
    assert all(len(g) == 1 for g in groups)


def test_camp_theme_days_not_grouped():
    # No possessive-party phrase -> never grouped (these over-merged before).
    items = [
        _a("Week 1 Theme Day: Red, White & Blue Day", "camp-1"),
        _a("Week 8: Ramapo Green Out", "camp-1"),
    ]
    groups = group_logistics(items)
    assert all(len(g) == 1 for g in groups)


def test_event_key_extraction():
    assert event_key("Arrive at Benny's birthday party") == "benny"
    assert event_key("RSVP for Daniel's 4th Birthday Party") == "daniel"
    assert event_key("Closing Assembly at 10:30am") is None
