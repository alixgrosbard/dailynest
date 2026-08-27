"""SHARED_SCHOOL_FAMILY_FLOOR — a whole-school date at a school two or more
registered kids attend must never carry one kid's name.

Anchor (Alix, 2026-08-26): her 8:16am ET letter carried

    THU, SEP 10
    Ethical Culture Fieldston School: First day of school
    First day of the 2026-27 school year.                    [Lucie]

Both Jack and Lucie are registered at Ethical Culture Fieldston School.
Tagging one kid says the other one is not going, on the single most
important school date of the year. Founder: "both lucie and jack go to
ECFS. that is registered in my account so the brain should know that by
the information i've entered."

Two independent defects produced it:

  1. `attribution_rules.is_all_school_title` knows 'last day of school'
     and has never known 'first day of school'. The first day was never
     recognised as a whole-school title at all, so the existing
     `apply_attribution_rules` demote-to-Family rule could not fire.
     The missing vocabulary is taught to the FLOOR only
     (`is_whole_school_title_for_floor`), never to the shared detector:
     ~20 callers read that one and none of them asks whether siblings
     share the school, so widening it there would take a sole enrollee's
     picture day off that kid and move bytes in letters this bug never
     touched.

  2. Digest 2.0 returns at `main.py:2183`, BEFORE both deterministic
     guards that would otherwise have caught it — the parse-time
     `apply_attribution_rules` (parser is skipped entirely on 2.0) and
     the pre-send `_pre_send_sanity_check` at `main.py:3519`. On 2.0
     nothing but a prompt sentence stood between the writer and the pill.

The floor is relabel-only and never guesses the other way: a sole
enrollee keeps their name, a row naming a kid keeps that kid, and a row
carrying a grade band that fits fewer than all the same-school siblings
keeps its kid (Lucie's Pre-K transition days must stay Lucie).
"""

import json

import pytest

import attribution_rules as ar
import oneshot_digest


# The real roster, as registered in her account.
JACK_LUCIE_SAME_SCHOOL = [
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School', 'grade': 1},
    {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School', 'grade': -1},
]

# Inverse case: siblings at DIFFERENT schools. A school-named event must stay
# on the kid who actually attends that school.
JACK_LUCIE_DIFFERENT_SCHOOLS = [
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School', 'grade': 1},
    {'name': 'Lucie', 'school': 'Brooklyn Friends School', 'grade': -1},
]

# The row exactly as it shipped.
REAL_TITLE = 'Ethical Culture Fieldston School: First day of school'
REAL_DETAIL = 'First day of the 2026\u201327 school year.'


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('SHARED_SCHOOL_FAMILY_FLOOR', '1')


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    monkeypatch.delenv('SHARED_SCHOOL_FAMILY_FLOOR', raising=False)


# ---------------------------------------------------------------------------
# Defect 1 — the first/last day asymmetry in the shared detector.
# ---------------------------------------------------------------------------
NEW_VOCABULARY = (
    'First day of school',
    'First day of classes',
    'First day of the 2026-27 school year',
    'First day of the school year',
    'Opening day of school',
    'Back-to-School Night',
    'Back to School Night for parents',
    'Picture Day',
    'School photo day',
    'Curriculum Night',
    'Meet the Teacher',
)


class TestFirstDayVocabulary:
    def test_last_day_was_already_recognised(self):
        # Pre-existing behavior, flag irrelevant: this is why 'last day of
        # school' has always routed to Family and 'first day' never did.
        assert ar.is_all_school_title('Last day of school')
        assert ar.is_whole_school_title_for_floor('Last day of school')

    def test_first_day_recognised_when_on(self, on):
        assert ar.is_whole_school_title_for_floor(REAL_TITLE)
        for t in NEW_VOCABULARY:
            assert ar.is_whole_school_title_for_floor(t), t

    def test_first_day_not_recognised_when_off(self):
        assert not ar.is_whole_school_title_for_floor(REAL_TITLE)
        for t in NEW_VOCABULARY:
            assert not ar.is_whole_school_title_for_floor(t), t

    def test_shared_detector_never_learns_the_new_vocabulary(self, on):
        # The ~20 callers of is_all_school_title must not move in EITHER flag
        # state. Step 6c of the parser relabels an all-school title to Family
        # with no sibling test, and _v2_is_general_school demotes one into the
        # compact block — both would fire for families this bug never touched.
        assert not ar.is_all_school_title(REAL_TITLE)
        for t in NEW_VOCABULARY:
            assert not ar.is_all_school_title(t), t

    def test_widening_does_not_swallow_a_kids_own_row(self, on):
        # These must stay off the whole-school list in BOTH flag states, or
        # the floor would eat a real kid's row.
        for t in ('Pre-K Transition, Whole Group (8:45-11:00 AM)',
                  'Pre-K Orientation for Parents',
                  "Jack's first swim lesson",
                  'Ellis Island Field Trip',
                  'First day of camp',
                  'Chess club first session'):
            assert not ar.is_whole_school_title_for_floor(t), t
            assert not ar.is_all_school_title(t), t


# ---------------------------------------------------------------------------
# Defect 2 — the floor itself. Relabel only, never a drop.
# ---------------------------------------------------------------------------
class TestSharedSchoolFloor:
    def test_the_real_row_becomes_family(self, on):
        parsed = {'events': [{
            'title': REAL_TITLE,
            'description': REAL_DETAIL,
            'date': '2026-09-10',
            'child': 'Lucie',
        }]}
        n = ar.apply_shared_school_floor(parsed, JACK_LUCIE_SAME_SCHOOL)
        assert n == 1
        ev = parsed['events'][0]
        assert ev['child'] == 'Family'
        assert ev['_routing_source'] == 'shared_school_family_floor'
        # Relabel only — the row, its date and its words are untouched.
        assert ev['title'] == REAL_TITLE
        assert ev['description'] == REAL_DETAIL
        assert ev['date'] == '2026-09-10'

    def test_the_real_row_is_untouched_when_off(self):
        parsed = {'events': [{
            'title': REAL_TITLE, 'description': REAL_DETAIL,
            'date': '2026-09-10', 'child': 'Lucie',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Lucie'
        assert '_routing_source' not in parsed['events'][0]

    def test_sole_enrollee_keeps_their_name(self, on):
        # The other direction of the bar. Only Jack is at Fieldston, so
        # Fieldston's first day IS Jack's day.
        parsed = {'events': [{
            'title': REAL_TITLE, 'date': '2026-09-10', 'child': 'Jack',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_DIFFERENT_SCHOOLS) == 0
        assert parsed['events'][0]['child'] == 'Jack'

    def test_single_kid_household_keeps_their_name(self, on):
        parsed = {'events': [{
            'title': REAL_TITLE, 'date': '2026-09-10', 'child': 'Jack',
        }]}
        assert ar.apply_shared_school_floor(parsed, [
            {'name': 'Jack', 'school': 'Ethical Culture Fieldston School',
             'grade': 1}]) == 0
        assert parsed['events'][0]['child'] == 'Jack'

    def test_a_grade_band_that_fits_one_kid_keeps_that_kid(self, on):
        # Lucie is the only Pre-K kid. A Pre-K first day is hers, even
        # though both siblings are at that school.
        parsed = {'events': [{
            'title': 'Fieldston: First day of school for Pre-K',
            'date': '2026-09-10', 'child': 'Lucie',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_a_title_naming_the_kid_keeps_the_kid(self, on):
        parsed = {'events': [{
            'title': "Jack's first day of school", 'date': '2026-09-10',
            'child': 'Jack',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Jack'

    def test_already_family_is_not_counted_twice(self, on):
        parsed = {'events': [{
            'title': REAL_TITLE, 'date': '2026-09-10', 'child': 'Family',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Family'

    def test_blank_and_unknown_are_left_alone(self, on):
        # The floor only ever REMOVES a wrong name. It never fills a blank —
        # that is the door's job, and blank beats a guess.
        for val in ('', 'Unknown', None):
            parsed = {'events': [{'title': REAL_TITLE, 'child': val}]}
            assert ar.apply_shared_school_floor(
                parsed, JACK_LUCIE_SAME_SCHOOL) == 0
            assert parsed['events'][0]['child'] == val

    def test_a_non_school_row_is_untouched(self, on):
        parsed = {'events': [{
            'title': 'New York Empire Baseball: fall season begins',
            'date': '2026-09-02', 'child': 'Jack',
        }]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Jack'

    def test_covers_actions_brings_and_schedule_changes(self, on):
        parsed = {
            'events': [{'title': REAL_TITLE, 'child': 'Lucie'}],
            'action_items': [{'task': 'Sign the school Back-to-School Night form',
                              'child': 'Lucie'}],
            'items_to_bring': [{'item': 'School Picture Day order form',
                                'child': 'Jack'}],
            'schedule_changes': [{'change': 'First day of school is Sep 10',
                                  'child': 'Lucie'}],
        }
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 4
        assert parsed['events'][0]['child'] == 'Family'
        assert parsed['action_items'][0]['child'] == 'Family'
        assert parsed['items_to_bring'][0]['child'] == 'Family'
        assert parsed['schedule_changes'][0]['child'] == 'Family'

    def test_child_name_key_is_honored(self, on):
        # action_items loaded from the DB carry the kid in child_name.
        parsed = {'action_items': [{
            'task': 'Sign the school Picture Day form', 'child_name': 'Lucie'}]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 1
        assert parsed['action_items'][0]['child_name'] == 'Family'

    def test_a_row_we_cannot_tell_is_school_abstains(self, on):
        # "Picture Day" is whole-school vocabulary, but a camp has picture day
        # too. With neither the shared school's name nor the word 'school'
        # anywhere on the row, we cannot tell, so the kid keeps their name.
        parsed = {'events': [{
            'title': 'Camp Ramapo: Picture Day', 'child': 'Lucie'}]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_another_schools_first_day_relayed_by_our_org_abstains(self, on):
        # Becky 2026-08-14: a Temple Sholom bulletin relayed North Mianus's
        # first day. That is not the shared school's date, so the floor keeps
        # its hands off it.
        parsed = {'events': [{
            'title': 'Temple Sholom: First Day of School, North Mianus School',
            'child': 'Lucie'}]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 0
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_bare_first_day_with_no_org_prefix_still_fires(self, on):
        parsed = {'events': [{
            'title': 'First day of school', 'child': 'Lucie'}]}
        assert ar.apply_shared_school_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL) == 1
        assert parsed['events'][0]['child'] == 'Family'

    def test_no_roster_is_a_no_op(self, on):
        parsed = {'events': [{'title': REAL_TITLE, 'child': 'Lucie'}]}
        assert ar.apply_shared_school_floor(parsed, []) == 0
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_kid_with_no_school_on_file_is_a_no_op(self, on):
        # We cannot know whether they share a school, so we do not act.
        roster = [{'name': 'Jack', 'school': '', 'grade': 1},
                  {'name': 'Lucie', 'school': '', 'grade': -1}]
        parsed = {'events': [{'title': REAL_TITLE, 'child': 'Lucie'}]}
        assert ar.apply_shared_school_floor(parsed, roster) == 0
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_school_name_matching_ignores_case_and_padding(self, on):
        roster = [
            {'name': 'Jack', 'school': '  Ethical Culture Fieldston School '},
            {'name': 'Lucie', 'school': 'ethical culture fieldston school'},
        ]
        parsed = {'events': [{'title': REAL_TITLE, 'child': 'lucie'}]}
        assert ar.apply_shared_school_floor(parsed, roster) == 1
        assert parsed['events'][0]['child'] == 'Family'

    def test_bad_input_never_raises(self, on):
        assert ar.apply_shared_school_floor(None, JACK_LUCIE_SAME_SCHOOL) == 0
        assert ar.apply_shared_school_floor({}, None) == 0
        assert ar.apply_shared_school_floor(
            {'events': [None, 'not a dict', {}]},
            JACK_LUCIE_SAME_SCHOOL) == 0


# ---------------------------------------------------------------------------
# The pill she actually reads. A row resurfaced from the store was labelled on
# an earlier day and never passes the producers again, so the renderer is the
# only place every rendered row is guaranteed to arrive.
# ---------------------------------------------------------------------------
@pytest.fixture
def sender():
    import shutil
    import tempfile
    from unittest.mock import MagicMock

    from database import Database
    from digest_sender import DigestSender

    d = tempfile.mkdtemp()
    db = Database(db_path=d + '/shared_school.db')
    uid = db.create_user('sharedschool@example.com', 'g-ss', 'Shared School')
    for kid in JACK_LUCIE_SAME_SCHOOL:
        db.add_child(uid, kid['name'], school=kid['school'])
    s = DigestSender(gmail_client=MagicMock(),
                     base_url='http://localhost:5000',
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_render_flags(monkeypatch):
    for f in ('PROGRAM_PREFIX_ENABLED', 'BLANK_ATTRIBUTION_ENABLED',
              'ENROLLMENT_PILL_ENABLED', 'CLUE_ATTRIBUTION_ENABLED',
              'UNKNOWN_LABEL_BLANK_ENABLED'):
        monkeypatch.delenv(f, raising=False)


class TestRenderedPill:
    def _row(self):
        return {'title': REAL_TITLE, 'description': REAL_DETAIL,
                'child': 'Lucie'}

    def test_the_row_she_read_prints_family_when_on(self, sender, on):
        pill, title = sender._v2_resolve_pill(self._row(), REAL_TITLE)
        assert pill == 'Family'
        assert title == REAL_TITLE

    def test_the_row_she_read_still_prints_lucie_when_off(self, sender):
        pill, _ = sender._v2_resolve_pill(self._row(), REAL_TITLE)
        assert pill == 'Lucie'

    def test_a_grade_banded_row_keeps_its_kid_when_on(self, sender, on):
        row = {'title': 'Pre-K Transition, Whole Group (8:45-11:00 AM)',
               'child': 'Lucie'}
        pill, _ = sender._v2_resolve_pill(row, row['title'])
        assert pill == 'Lucie'

    def test_a_camp_row_keeps_its_kid_when_on(self, sender, on):
        row = {'title': 'Camp Ramapo: Picture Day', 'child': 'Jack'}
        pill, _ = sender._v2_resolve_pill(row, row['title'])
        assert pill == 'Jack'


class TestFlooredRowSurvivesDedup:
    """The floor must never cost her a row.

    Sep 10 arrived twice in the real letter: the whole-school first day and
    Lucie's own Pre-K phase-in morning. `_v2_dedup_events` only compares rows
    with the same effective kid, so while both said Lucie the phase-in morning
    was folded away (prod log 2026-08-26T12:15:56Z). Once the first day reads
    Family the two stop looking like one row, and `_v2_drop_dup_family` cannot
    delete the Family copy either, because a whole-school title and a phase-in
    title do not overlap enough.
    """

    REAL_PREK = ('Ethical Culture Fieldston School: '
                 'Pre-K Transition, Whole Group (8:45\u201311:00 AM)')

    def _rows(self, first_day_kid):
        return [
            {'title': REAL_TITLE, 'date': '2026-09-10',
             'description': REAL_DETAIL, 'child': first_day_kid},
            {'title': self.REAL_PREK, 'date': '2026-09-10', 'child': 'Lucie'},
        ]

    def test_both_days_survive_once_the_first_day_is_family(self, sender):
        kept = sender._v2_dedup_events(self._rows('Family'))
        assert len(kept) == 2
        assert {e['title'] for e in kept} == {REAL_TITLE, self.REAL_PREK}

    def test_this_is_the_fold_that_shipped(self, sender):
        # Both on Lucie is what prod did, and one of the two rows went away.
        kept = sender._v2_dedup_events(self._rows('Lucie'))
        assert len(kept) == 1


# ---------------------------------------------------------------------------
# Defect 2's 2.0 hook — the floor only helps if run_oneshot actually calls it.
# 5111283a wired the wrapper; the unit tests above never walked that path.
# ---------------------------------------------------------------------------
def _oneshot_client(reply_text):
    from unittest.mock import MagicMock
    client = MagicMock()
    block = MagicMock()
    block.text = reply_text
    resp = MagicMock()
    resp.content = [block]
    resp.usage.input_tokens = 10
    resp.usage.output_tokens = 10
    client.messages.create.return_value = resp
    return client


def _oneshot_db(children):
    from unittest.mock import MagicMock
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'alixgrosbard@gmail.com',
        'display_name': 'Alix'}
    db.get_user_children.return_value = children
    return db


FIRST_DAY_EMAIL = [{
    'sender': 'ECFS <news@ecfs.org>',
    'subject': 'First day of school',
    'date': 'Wed, 26 Aug 2026 08:00:00 -0400',
    'body': 'First day of the 2026-27 school year is Thursday September 10.',
}]

FIRST_DAY_JSON = json.dumps({
    'summary': 'First day of school is September 10.',
    'events': [{
        'title': REAL_TITLE, 'date': '2026-09-10', 'time': '',
        'child': 'Lucie', 'location': '',
        'source_subject': 'First day of school',
    }],
    'action_items': [],
})


class TestOneshotWiring:
    """Digest 2.0 skips the parser. This wrapper is the only floor on that path."""

    def test_run_oneshot_still_calls_the_wrapper(self):
        import inspect
        src = inspect.getsource(oneshot_digest.run_oneshot)
        assert 'apply_shared_school_family_floor' in src

    def test_wrapper_relabels_the_real_row(self, on):
        parsed = {'events': [{
            'title': REAL_TITLE, 'description': REAL_DETAIL,
            'date': '2026-09-10', 'child': 'Lucie',
        }]}
        out = oneshot_digest.apply_shared_school_family_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL)
        assert out['events'][0]['child'] == 'Family'
        assert out is parsed

    def test_wrapper_is_untouched_when_off(self):
        parsed = {'events': [{
            'title': REAL_TITLE, 'date': '2026-09-10', 'child': 'Lucie',
        }]}
        oneshot_digest.apply_shared_school_family_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL)
        assert parsed['events'][0]['child'] == 'Lucie'

    def test_wrapper_fail_open_leaves_the_row(self, on, monkeypatch):
        def boom(*_a, **_k):
            raise RuntimeError('floor exploded')

        monkeypatch.setattr(ar, 'apply_shared_school_floor', boom)
        parsed = {'events': [{
            'title': REAL_TITLE, 'date': '2026-09-10', 'child': 'Lucie',
        }]}
        out = oneshot_digest.apply_shared_school_family_floor(
            parsed, JACK_LUCIE_SAME_SCHOOL)
        assert out['events'][0]['child'] == 'Lucie'

    def test_run_oneshot_relabels_after_the_writer(self, on):
        result = oneshot_digest.run_oneshot(
            _oneshot_db(JACK_LUCIE_SAME_SCHOOL), 'u1',
            client=_oneshot_client(FIRST_DAY_JSON), emails=FIRST_DAY_EMAIL)
        assert 'error' not in result
        assert result['events'][0]['title'] == REAL_TITLE
        assert result['events'][0]['child'] == 'Family'
        assert result['events'][0]['date'] == '2026-09-10'

    def test_run_oneshot_keeps_lucie_when_off(self):
        result = oneshot_digest.run_oneshot(
            _oneshot_db(JACK_LUCIE_SAME_SCHOOL), 'u1',
            client=_oneshot_client(FIRST_DAY_JSON), emails=FIRST_DAY_EMAIL)
        assert 'error' not in result
        assert result['events'][0]['child'] == 'Lucie'
