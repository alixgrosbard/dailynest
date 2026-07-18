"""2026-07-17 holistic-coverage batch — closes the scope gaps the three-way
review found (red team + two coverage audits, founder mandate: "ensure ALL
past fixes are holistic vs. specific to that one incident").

Covers: plain-text part hygiene, subject-branch hygiene, schedule-change
banner hygiene, grade/legal guards on schedule_changes, bring-item name
routing, and the held-digest force-stamp.
"""
import datetime
import os
import shutil
import sys
import tempfile

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _ds(now=datetime.datetime(2026, 7, 17, 7, 0)):
    ds = DigestSender.__new__(DigestSender)
    ds.db = None
    ds.user_id = None
    ds._v2_local_now_cache = NY.localize(now)
    return ds


# ------------------------------------------------- plain-text part hygiene

class TestPlainTextHygiene:
    def _text(self, parsed):
        s = _ds()
        return s._generate_text(parsed, email_count=1)

    def test_entities_and_daywords_cleaned_in_event_title(self):
        out = self._text({
            'summary': 'One thing today.',
            'events': [{'title': "Central&#x27;s picnic tomorrow",
                        'date': '2026-07-17', 'child': 'Jack'}],
        })
        assert "Central's picnic today" in out
        assert '&#x27;' not in out and 'tomorrow' not in out.lower()

    def test_em_dash_softened_in_action_task(self):
        out = self._text({
            'summary': 'x',
            'action_items': [{'task': 'Pay deposit — due soon',
                              'child': 'Jack'}],
        })
        assert '—' not in out
        assert 'Pay deposit' in out

    def test_schedule_change_line_cleaned(self):
        out = self._text({
            'summary': 'x',
            'schedule_changes': [{'change': 'Camp moved indoors tomorrow',
                                  'date': '2026-07-17', 'child': 'Family'}],
        })
        assert 'Camp moved indoors today' in out

    def test_coming_up_title_cleaned(self):
        out = self._text({
            'summary': 'x',
            'coming_up': [{'title': 'Recital &amp; reception',
                           'start_time': '2026-07-25', 'child_name': 'Lucie'}],
        })
        assert 'Recital & reception' in out
        assert '&amp;' not in out


# ------------------------------------------------- subject-branch hygiene

class TestSubjectBranchHygiene:
    def test_schedule_change_subject_softens_dash_and_resolves_dayword(self):
        s = _ds()
        # NOTE: fixture must avoid packing/gear words ("pack ...") — the
        # always-on _GEAR_LEAD_RE veto correctly blocks those from leading.
        subj = s._v2_subject_for_combined(
            [{'change': 'Early dismissal tomorrow — buses leave at noon',
              'date': '2026-07-17'}], [], [], [])
        assert '—' not in subj
        assert 'tomorrow' not in subj.lower()
        assert 'Early dismissal today' in subj

    def test_upcoming_event_subject_sanitized(self):
        s = _ds()
        subj = s._v2_subject_for_combined(
            [], [], [{'title': 'BOOK FAIR VOLUNTEERS NEEDED SOON',
                      'date': '2026-07-24'}], [])
        # de-SHOUT: an all-caps stored title no longer screams in the subject
        assert 'BOOK FAIR VOLUNTEERS NEEDED SOON' not in subj
        assert 'Book Fair' in subj

    def test_no_deadline_action_subject_sanitized(self):
        s = _ds()
        subj = s._v2_subject_for_combined(
            [], [{'task': 'Sign the form &#x27;today&#x27;'}], [], [])
        assert '&#x27;' not in subj


# --------------------------------------------- schedule-change banner hygiene

class TestBannerHygiene:
    def test_banner_resolves_stale_tomorrow(self):
        s = _ds()
        html = s._v2_render_schedule_changes_block(
            [{'change': 'Pickup moved to the gym tomorrow',
              'date': '2026-07-17', 'child': 'Family'}])
        assert 'tomorrow' not in html.lower()
        assert 'Pickup moved to the gym today' in html

    def test_banner_repairs_double_escaped_entity(self):
        # A stored "Central&#x27;s" without the unescape would be re-escaped
        # by _esc into "Central&amp;#x27;s" — which a mail client renders as
        # the LITERAL text "Central&#x27;s" (the double-escape defect). With
        # the unescape first, the source carries the correctly single-escaped
        # form and displays as "Central's".
        s = _ds()
        html = s._v2_render_schedule_changes_block(
            [{'change': "Central&#x27;s early dismissal.",
              'date': '2026-07-17', 'child': 'Family'}])
        assert '&amp;#x27;' not in html
        assert 'Central' in html


# --------------------------------------- grade + legal guards on schedule_changes

class TestScheduleChangeGuards:
    def test_grade_guard_filters_mismatched_schedule_change(self):
        from grade_utils import apply_grade_mismatch_guard
        kept, filtered = apply_grade_mismatch_guard(
            [{'change': '5th Grade Early Dismissal on Friday',
              'date': '2026-07-18', 'child': 'Family'}],
            registered_grades=['1'], item_kind='schedule_change')
        assert kept == []
        assert len(filtered) == 1
        assert filtered[0].get('_filter_reason')

    def test_grade_guard_keeps_matching_schedule_change(self):
        from grade_utils import apply_grade_mismatch_guard
        kept, filtered = apply_grade_mismatch_guard(
            [{'change': '1st Grade Early Dismissal on Friday',
              'date': '2026-07-18', 'child': 'Family'}],
            registered_grades=['1'], item_kind='schedule_change')
        assert len(kept) == 1 and filtered == []

    def test_legal_guard_reads_change_field(self):
        from family_filters import apply_legal_boilerplate_guard
        kept, filtered = apply_legal_boilerplate_guard(
            [{'change': 'Send written notice to opt out of the arbitration '
                        'agreement within 30 days'}],
            item_kind='schedule_change')
        assert kept == []
        assert len(filtered) == 1

    def test_legal_guard_keeps_real_schedule_change(self):
        from family_filters import apply_legal_boilerplate_guard
        kept, filtered = apply_legal_boilerplate_guard(
            [{'change': 'Early dismissal at 12:30 on Friday.'}],
            item_kind='schedule_change')
        assert len(kept) == 1 and filtered == []


# --------------------------- cardinal-rule guard: filtered SC persistence

class TestFilteredScheduleChangeNeverVanishes:
    """GOLDEN (principal review 2026-07-17): main.py's _hidden_events
    persistence loop skips undated/past rows and the Hidden footer is
    DB-backed, so an undated filtered schedule change would be removed from
    render AND never persisted — a silent delete, the cardinal sin.
    Schedule changes are the one item kind that renders while undated. The
    rule: a filtered SC either stays visible or lands in the sidecar with a
    persistable (today-or-future) date — it must NEVER vanish."""

    def test_undated_filtered_sc_returns_to_render(self):
        from claude_parser import _sc_split_persistable_hidden
        kept = []
        filtered = [{'change': '5th Grade Early Dismissal',
                     '_filter_reason': 'grade_mismatch', 'date': ''}]
        to_hide = _sc_split_persistable_hidden(filtered, kept)
        assert to_hide == []
        assert len(kept) == 1
        assert kept[0]['change'] == '5th Grade Early Dismissal'
        assert '_filter_reason' not in kept[0]  # mark cleared — renders clean

    def test_past_dated_filtered_sc_returns_to_render(self):
        from claude_parser import _sc_split_persistable_hidden
        kept = []
        filtered = [{'change': '5th Grade Early Dismissal',
                     '_filter_reason': 'grade_mismatch', 'date': '2020-01-01'}]
        to_hide = _sc_split_persistable_hidden(filtered, kept)
        assert to_hide == [] and len(kept) == 1

    def test_future_dated_filtered_sc_goes_to_sidecar_with_title(self):
        from claude_parser import _sc_split_persistable_hidden
        import datetime
        future = (datetime.date.today()
                  + datetime.timedelta(days=3)).strftime('%Y-%m-%d')
        kept = []
        filtered = [{'change': '5th Grade Early Dismissal',
                     '_filter_reason': 'grade_mismatch', 'date': future}]
        to_hide = _sc_split_persistable_hidden(filtered, kept)
        assert kept == []
        assert len(to_hide) == 1
        assert to_hide[0]['title'] == '5th Grade Early Dismissal'
        assert to_hide[0]['_filter_reason'] == 'grade_mismatch'

    def test_today_dated_filtered_sc_is_persistable(self):
        from claude_parser import _sc_split_persistable_hidden
        import datetime
        today = datetime.date.today().strftime('%Y-%m-%d')
        kept = []
        to_hide = _sc_split_persistable_hidden(
            [{'change': 'x', '_filter_reason': 'r', 'date': today}], kept)
        assert len(to_hide) == 1 and kept == []


# ------------------------------------------------- bring-item name routing

class TestBringItemNameRouting:
    def test_explicit_name_routes_bring_item(self):
        from attribution_rules import apply_explicit_name_attribution
        parsed = {'items_to_bring': [
            {'item': "Bring Lucie's cleats to practice", 'child': 'Family'}]}
        moved = apply_explicit_name_attribution(
            parsed, [{'name': 'Lucie'}, {'name': 'Jack'}])
        assert moved == 1
        assert parsed['items_to_bring'][0]['child'] == 'Lucie'

    def test_bring_item_without_name_untouched(self):
        from attribution_rules import apply_explicit_name_attribution
        parsed = {'items_to_bring': [
            {'item': 'Bring a labeled water bottle', 'child': 'Family'}]}
        moved = apply_explicit_name_attribution(
            parsed, [{'name': 'Lucie'}])
        assert moved == 0
        assert parsed['items_to_bring'][0]['child'] == 'Family'


# ------------------------------------------------- held-digest force stamp

class TestHeldForceStamp:
    def test_force_stamps_even_a_unique_subject(self, tmp, monkeypatch):
        monkeypatch.delenv('SUBJECT_STAMP_ALWAYS', raising=False)
        from database import Database
        db = Database(db_path=os.path.join(tmp, 't.db'))
        uid = db.create_user('h@example.com', 'g-h', 'H')
        ds = _ds()
        ds.db, ds.user_id = db, uid
        # Unique subject: the normal path would skip the stamp...
        assert ds._thread_unique_subject('Never seen before') == 'Never seen before'
        # ...but force=True (the safety-gate/held path) always stamps, since
        # held digests never write digest_history and the repeat check is blind.
        assert ds._thread_unique_subject('Never seen before', force=True) == \
            'Never seen before · Jul 17'
