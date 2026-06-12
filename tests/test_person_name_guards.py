"""Defects 3 + 4 (2026-06-12 spot-check, karina.rousou).

Defect 3 — orphan row: a digest row rendering just "Carolyn Capizzi" +
Edit/Dismiss, no task. The render-sanity filter now routes a row whose
ENTIRE display title is a bare person-name shape (2-3 capitalized
name-shaped words, no task/event vocabulary, < 30 chars) and which carries
no deadline and no description to the recoverable Hidden mechanism
(hidden_reason='render_sanity').

Defect 4 — camp prep list titled after a person: "Camp prep list (Carolyn
Capizzi)". The fold's parenthetical came from the sender DISPLAY name,
which can be a staff person. The label is now guarded: a person-name shape
is refused; the fold falls back to a proper camp name found in the member
texts, else the plain headline.

Shared detector: title_utils.is_person_name_only — conservative so event
titles like "Field Day" / "Picture Day" can never read as a person.
"""

import datetime

import pytz

from digest_sender import DigestSender
from title_utils import is_person_name_only

NY = pytz.timezone("America/New_York")


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 12, 7, 0))
    return s


# ---- the detector ---------------------------------------------------------------

class TestIsPersonNameOnly:
    def test_bare_first_last_name_matches(self):
        assert is_person_name_only("Carolyn Capizzi")

    def test_three_word_name_matches(self):
        assert is_person_name_only("Mary Beth Capizzi")

    def test_field_day_is_not_a_person(self):
        assert not is_person_name_only("Field Day")

    def test_picture_day_is_not_a_person(self):
        assert not is_person_name_only("Picture Day")

    def test_spirit_week_is_not_a_person(self):
        assert not is_person_name_only("Spirit Week")

    def test_book_fair_is_not_a_person(self):
        assert not is_person_name_only("Book Fair")

    def test_single_word_never_matches(self):
        # Any capitalized noun would over-fire; orphan rows ship full names.
        assert not is_person_name_only("Carolyn")
        assert not is_person_name_only("Yearbook")

    def test_task_sentence_never_matches(self):
        assert not is_person_name_only("Bring Water Shoes")
        assert not is_person_name_only("Sign the permission slip")

    def test_lowercase_words_never_match(self):
        assert not is_person_name_only("carolyn capizzi")

    def test_long_text_never_matches(self):
        assert not is_person_name_only(
            "Wolfgang Amadeus Theophilus Mozartson Jr")

    def test_empty_and_none_safe(self):
        assert not is_person_name_only("")
        assert not is_person_name_only(None)

    def test_camp_org_names_are_not_people(self):
        # Real org display names the fold label SHOULD keep using.
        assert not is_person_name_only("Ramapo Country Day Camp")
        assert not is_person_name_only("Packer Summer Camp")


# ---- defect 3: the render-sanity filter ------------------------------------------

class _StubDB:
    def __init__(self):
        self.hidden_calls = []

    def mark_action_hidden(self, user_id, item_id, reason):
        self.hidden_calls.append((user_id, item_id, reason))
        return True

    def get_item_assignment(self, *a, **k):
        return None


class TestOrphanPersonNameRow:
    def test_bare_person_name_row_flagged(self):
        s = _sender()
        a = {"task": "Carolyn Capizzi", "child": "", "deadline": ""}
        assert s._v2_action_render_sanity_reason(a) == "person_name_only"

    def test_field_day_row_not_flagged(self):
        s = _sender()
        a = {"task": "Field Day", "child": "", "deadline": ""}
        assert s._v2_action_render_sanity_reason(a) == ""

    def test_picture_day_row_not_flagged(self):
        s = _sender()
        a = {"task": "Picture Day", "child": "", "deadline": ""}
        assert s._v2_action_render_sanity_reason(a) == ""

    def test_person_name_with_deadline_not_flagged(self):
        # A dated row carries information (the date eyebrow) — leave it.
        s = _sender()
        a = {"task": "Carolyn Capizzi", "child": "", "deadline": "2026-06-15"}
        assert s._v2_action_render_sanity_reason(a) == ""

    def test_person_name_with_description_not_flagged(self):
        s = _sender()
        a = {"task": "Carolyn Capizzi", "child": "",
             "deadline": "", "description": "New classroom aide starting"}
        assert s._v2_action_render_sanity_reason(a) == ""

    def test_filter_hides_recoverably_via_db(self):
        db = _StubDB()
        s = _sender(db=db, user_id="u1")
        bad = {"task": "Carolyn Capizzi", "child": "", "deadline": "",
               "_action_id": "act-orphan"}
        good = {"task": "Bring snacks", "child": "Elias",
                "deadline": "2026-06-12", "_action_id": "act-good"}
        kept = s._v2_render_sanity_filter([bad, good])
        assert kept == [good]
        assert db.hidden_calls == [("u1", "act-orphan", "render_sanity")]

    def test_sorted_rows_never_ship_the_orphan(self):
        s = _sender()
        html = s._v2_render_sorted_rows(
            [{"task": "Carolyn Capizzi", "child": "", "deadline": "",
              "_action_id": "act-orphan", "gmail_id": ""}], [])
        assert "Capizzi" not in html
        qc = getattr(s, "_qc_hidden", None) or []
        assert any(it.get("_action_id") == "act-orphan" for it in qc)


# ---- defect 4: the camp-prep fold label -------------------------------------------

PREP_TASKS = [
    "Pack 2 towels in a disposable bag for your child's first day of camp",
    "Send child to camp on first day wearing a bathing suit under clothes",
    "Label ALL of your child's belongings before the first day of camp",
]


def _prep_actions(sender_display):
    return [{"task": t, "child": "Elias", "deadline": "2026-06-15",
             "gmail_id": "msg-prep-1", "source_sender": sender_display,
             "_action_id": f"a{i}"} for i, t in enumerate(PREP_TASKS)]


class TestCampPrepFoldLabel:
    def test_person_sender_never_becomes_the_label(self):
        s = _sender()
        out = s._v2_fold_camp_prep(
            _prep_actions("Carolyn Capizzi <cc@school.org>"))
        assert len(out) == 1
        assert "Carolyn Capizzi" not in out[0]["task"]
        assert "Capizzi" not in out[0]["task"]
        assert "first day of camp prep list" in out[0]["task"].lower()

    def test_org_sender_still_labels_the_fold(self):
        s = _sender()
        out = s._v2_fold_camp_prep(
            _prep_actions("Ramapo Country Day Camp <office@rcdc.org>"))
        assert len(out) == 1
        assert "Ramapo Country Day Camp" in out[0]["task"]

    def test_person_sender_falls_back_to_camp_name_in_tasks(self):
        s = _sender()
        tasks = _prep_actions("Carolyn Capizzi <cc@school.org>")
        tasks[0]["task"] = ("Pack 2 towels for your child's first day "
                            "at Camp Vega")
        out = s._v2_fold_camp_prep(tasks)
        assert len(out) == 1
        assert "Camp Vega" in out[0]["task"]
        assert "Capizzi" not in out[0]["task"]
