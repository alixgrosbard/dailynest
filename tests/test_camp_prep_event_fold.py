"""Track C — camp-prep EVENT fold in event_consolidation (CAMP_PREP_FOLD, OFF).

Distinct from the existing display-time ACTION fold (test_camp_prep_fold.py):
this is the event_consolidation path. A camp's bus/welcome/packing email explodes
into N standalone same-day EVENT rows (Neha's Camp Walden -> ~6 'Jun 25' Bodie
rows) because the prep instructions are extracted WITHOUT the camp sender, so
_is_camp is False for them and they never merge. With CAMP_PREP_FOLD ON they fold
into ONE checklist; OFF is unchanged. Distinct same-day events must NOT merge.
"""
import os

import event_consolidation as ec


SRC = "gmail_walden_bus_1"


def _walden_rows():
    return [
        {"title": "Camp Walden first day", "date": "2026-06-25",
         "child_name": "Bodie", "source_sender": "info@campwalden.com",
         "source_email_id": SRC, "activity_type": "camp",
         "description": "First day of Camp Walden"},
        {"title": "Plan bus route to camp", "date": "2026-06-25",
         "child_name": "Bodie", "source_email_id": SRC},
        {"title": "Hand EpiPen to bus counselor", "date": "2026-06-25",
         "child_name": "Bodie", "source_email_id": SRC},
        {"title": "Send nut-free snacks", "date": "2026-06-25",
         "child_name": "Bodie", "source_email_id": SRC},
        {"title": "Check backpack", "date": "2026-06-25",
         "child_name": "Bodie", "source_email_id": SRC},
        {"title": "Bring Montreal passport", "date": "2026-06-25",
         "child_name": "Bodie", "source_email_id": SRC},
    ]


def _set(val):
    if val is None:
        os.environ.pop("CAMP_PREP_FOLD", None)
    else:
        os.environ["CAMP_PREP_FOLD"] = val


def test_flag_off_is_unchanged_explosion():
    _set(None)
    assert len(ec.group_events(_walden_rows())) == 6


def test_flag_on_folds_into_one_checklist():
    _set("1")
    try:
        groups = ec.group_events(_walden_rows())
        assert len(groups) == 1, [[r["title"] for r in g] for g in groups]
        survivor = ec.select_survivor(groups[0])
        assert "Walden" in survivor["title"]
        folded = " ".join(survivor.get("_folded_lines") or [])
        for needle in ("EpiPen", "snacks", "passport", "backpack"):
            assert needle.lower() in folded.lower(), (needle, folded)
    finally:
        _set(None)


def test_flag_on_does_not_fold_non_camp_cluster():
    # MUST-KEEP: my early check requires a camp signal (is_camp on one side).
    # A NON-camp pair from one school email on one day — even with a prep-ish
    # title — must NOT be folded by CAMP_PREP_FOLD (it is not camp prep). This is
    # the case my flag actually gates; it must leave non-camp behavior untouched.
    _set("1")
    try:
        rows = [
            {"title": "PTA budget meeting", "date": "2026-09-10",
             "child_name": "Family", "source_sender": "pta@brownstone.org",
             "source_email_id": "school_email_1",
             "description": "Vote on the annual budget"},
            {"title": "Sign the field-trip permission slip", "date": "2026-09-10",
             "child_name": "Family", "source_sender": "pta@brownstone.org",
             "source_email_id": "school_email_1"},
        ]
        # Neither is camp -> my early check is a no-op -> base behavior. They must
        # NOT be folded by the camp-prep path (separate is correct here).
        groups = ec.group_events(rows)
        assert len(groups) == 2, [[r["title"] for r in g] for g in groups]
    finally:
        _set(None)


def test_flag_on_does_not_cross_source_emails():
    _set("1")
    try:
        rows = [
            {"title": "Camp Walden first day", "date": "2026-06-25",
             "child_name": "Bodie", "source_sender": "info@campwalden.com",
             "source_email_id": "email_A", "activity_type": "camp"},
            {"title": "Pack the sunscreen", "date": "2026-06-25",
             "child_name": "Bodie", "source_email_id": "email_B"},
        ]
        assert len(ec.group_events(rows)) == 2
    finally:
        _set(None)


def test_flag_on_does_not_fold_different_days():
    _set("1")
    try:
        rows = [
            {"title": "Camp Walden first day", "date": "2026-06-25",
             "child_name": "Bodie", "source_sender": "info@campwalden.com",
             "source_email_id": SRC, "activity_type": "camp"},
            {"title": "Pack the duffel", "date": "2026-06-26",
             "child_name": "Bodie", "source_email_id": SRC},
        ]
        assert len(ec.group_events(rows)) == 2
    finally:
        _set(None)
