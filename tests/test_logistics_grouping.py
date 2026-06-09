"""Guard for the same-party logistics grouping (the Benny duplication fix).

Folds a party's logistics into one group even across several emails, with a date
guard, and never reproduces the over-merge traps (distinct honorees; camp rows).
"""

from logistics_grouping import group_logistics, event_key, event_headline, clean_subline


def _a(title, src="e", date=None):
    return {"title": title, "source_email_id": src, "date": date}


def test_benny_logistics_fold_even_across_different_emails():
    items = [
        _a("Arrive at Benny's birthday party promptly at 10:30am", "e1", "2026-06-11"),
        _a("Wear Knicks gear to Benny's birthday party (special request)", "e2", "2026-06-11"),
        _a("Do not bring siblings to Benny's birthday party", "e3", None),
        _a("Decide whether to use drop-off option at Benny's birthday party", "e4", "2026-06-11"),
    ]
    folds = [g for g in group_logistics(items) if len(g) > 1]
    assert len(folds) == 1 and len(folds[0]) == 4   # one party, four logistics


def test_distinct_honorees_never_grouped():
    items = [
        _a("RSVP for Mia's 7th Birthday Party", "e1"),
        _a("RSVP for Myla's 7th Birthday Party", "e1"),     # same email, different honoree
        _a("RSVP for Charlie's 4th Birthday Party", "e2"),
    ]
    assert all(len(g) == 1 for g in group_logistics(items))


def test_same_honoree_different_dates_split():
    items = [
        _a("Bring a gift to Benny's birthday party", "e1", "2026-06-11"),
        _a("Wrap a present for Benny's birthday party", "e2", "2026-09-20"),  # a different party
    ]
    assert all(len(g) == 1 for g in group_logistics(items))


def test_camp_theme_days_not_grouped():
    items = [
        _a("Week 1 Theme Day: Red, White & Blue Day", "c1"),
        _a("Week 8: Ramapo Green Out", "c1"),
    ]
    assert all(len(g) == 1 for g in group_logistics(items))


def test_headline_and_cleaned_sublines():
    hl = event_headline("Arrive at Benny's birthday party promptly at 10:30am")
    assert hl == "Benny's birthday party"
    assert clean_subline("Arrive at Benny's birthday party promptly at 10:30am", hl) == "Arrive promptly at 10:30am"
    assert clean_subline("Wear Knicks gear to Benny's birthday party (special request)", hl) == "Wear Knicks gear (special request)"


def test_event_key():
    assert event_key("Arrive at Benny's birthday party") == "benny"
    assert event_key("Closing Assembly at 10:30am") is None
