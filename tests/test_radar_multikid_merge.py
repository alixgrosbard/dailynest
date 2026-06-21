"""Tests for the universal multi-kid merge (Invariant #7, 2026-06-21).

Same date + same org + differs ONLY by kid (or a program-general row of the
same thing) -> ONE event, union kids, cleanest non-kid title. MUST be universal
(camp / school / league / studio), so the generalization tests use NON-camp
examples. Over-merge is the danger; under-merge is the safe degrade.
"""

import uuid

import pytest

import radar_resolver as R


TODAY = '2026-06-20'


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-mk-1", "Parent")


def _kids(db, user_id, names):
    for n in names:
        db.add_child(user_id, n)


def _add(db, user_id, *, title, org=None, kid=None, date, facets=None):
    item_id = str(uuid.uuid4())
    db.add_radar_item(item_id=item_id, user_id=user_id, kind='dated',
                      title=title, date=date, org=org,
                      kids=([kid] if kid else None), facets=facets,
                      status='active')
    return item_id


def _merge(db, user_id):
    summary = {'errors': 0, 'multikid_merges': 0, 'multikid_absorbed': 0}
    R._merge_multikid_events(db, user_id, TODAY, summary)
    return summary


def _active(db, user_id):
    return [i for i in db.get_radar_items_for_user(user_id, status='active')]


# --------------------------------------------------------------- pure helpers

class TestHelpers:
    def test_strip_kids(self):
        assert R._strip_kids("Jack's Camp Ramapo Flex 6 session",
                             {'jack'}) == 'Camp Ramapo Flex 6 session'
        assert R._strip_kids("Lucie's Mini-Day #1",
                             {'lucie'}) == 'Mini-Day #1'

    def test_is_program_general(self):
        assert R._is_program_general('Camp season dates', 'Camp Ramapo',
                                     set()) is True
        assert R._is_program_general('Camp Ramapo BBQ', 'Camp Ramapo',
                                     set()) is False   # has a real activity


# ------------------------------------------------- the founder's camp case (3->1)

class TestCampThreeIntoOne:
    def test_general_plus_two_sessions_merge_to_one(self, temp_db, user):
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title='Camp season dates',
             org='Ramapo Country Day Camp', kid=None, date='2026-06-29')
        _add(temp_db, user, title="Jack's Camp Ramapo Flex 6 session",
             org='Camp Ramapo', kid='Jack', date='2026-06-29',
             facets=[{'text': 'Session: Flex 6'}])
        _add(temp_db, user, title="Lucie's Camp Ramapo Flex 6 session",
             org='Camp Ramapo', kid='Lucie', date='2026-06-29')
        summ = _merge(temp_db, user)

        act = _active(temp_db, user)
        assert len(act) == 1, 'three June-29 rows collapse to one'
        merged = act[0]
        assert sorted(merged['kids']) == ['Jack', 'Lucie']      # union
        assert 'jack' not in merged['title'].lower()            # non-kid title
        assert 'lucie' not in merged['title'].lower()
        assert summ['multikid_merges'] == 1
        assert summ['multikid_absorbed'] == 2


# ----------------------------------------------- GENERALIZATION (non-camp!)

class TestGeneralizesBeyondCamp:
    def test_soccer_league_per_kid_emails_merge(self, temp_db, user):
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's Saturday soccer game",
             org='Downtown Soccer League', kid='Jack', date='2026-06-27')
        _add(temp_db, user, title="Lucie's Saturday soccer game",
             org='Downtown Soccer League', kid='Lucie', date='2026-06-27')
        summ = _merge(temp_db, user)
        act = _active(temp_db, user)
        assert len(act) == 1 and summ['multikid_merges'] == 1
        assert sorted(act[0]['kids']) == ['Jack', 'Lucie']

    def test_school_back_to_school_night_merges(self, temp_db, user):
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's Back to School Night",
             org='Riverside Elementary', kid='Jack', date='2026-09-08')
        _add(temp_db, user, title="Lucie's Back to School Night",
             org='Riverside Elementary', kid='Lucie', date='2026-09-08')
        summ = _merge(temp_db, user)
        assert len(_active(temp_db, user)) == 1 and summ['multikid_merges'] == 1


# ----------------------------------------------- NEGATIVE: must NOT over-merge

class TestDoesNotOverMerge:
    def test_different_activity_same_day_stays_separate(self, temp_db, user):
        # Jack soccer + Lucie ballet, same day, even same org -> different
        # activities -> two rows.
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's soccer game",
             org='City Rec', kid='Jack', date='2026-06-27')
        _add(temp_db, user, title="Lucie's ballet recital",
             org='City Rec', kid='Lucie', date='2026-06-27')
        summ = _merge(temp_db, user)
        assert len(_active(temp_db, user)) == 2 and summ['multikid_merges'] == 0

    def test_different_weeks_stay_separate(self, temp_db, user):
        # same camp, same kids, different session weeks -> two rows.
        _kids(temp_db, user, ['Jack'])
        _add(temp_db, user, title='Theme Day Week 1', org='Camp Vega',
             kid='Jack', date='2026-07-02')
        # different DATE anyway, but also lock the within-day number guard:
        _add(temp_db, user, title='Theme Day Week 1 extra', org='Camp Vega',
             kid='Jack', date='2026-07-02')
        # these share a date; cores differ ('theme day week 1' vs '... extra')
        summ = _merge(temp_db, user)
        # distinct cores -> no 2-member group -> no merge
        assert summ['multikid_merges'] == 0

    def test_different_camps_same_day_stay_separate(self, temp_db, user):
        # Ramaquois guard carries over: different camp, same day -> separate.
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's session", org='Camp Ramapo',
             kid='Jack', date='2026-06-29')
        _add(temp_db, user, title="Lucie's session", org='Camp Ramaquois',
             kid='Lucie', date='2026-06-29')
        summ = _merge(temp_db, user)
        assert len(_active(temp_db, user)) == 2 and summ['multikid_merges'] == 0

    def test_no_org_never_merges(self, temp_db, user):
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's playdate", org=None, kid='Jack',
             date='2026-06-27')
        _add(temp_db, user, title="Lucie's playdate", org=None, kid='Lucie',
             date='2026-06-27')
        summ = _merge(temp_db, user)
        assert summ['multikid_merges'] == 0


# ----------------------------------------------- idempotent + flag

class TestStability:
    def test_idempotent(self, temp_db, user):
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's soccer game", org='League',
             kid='Jack', date='2026-06-27')
        _add(temp_db, user, title="Lucie's soccer game", org='League',
             kid='Lucie', date='2026-06-27')
        _merge(temp_db, user)
        summ2 = _merge(temp_db, user)          # second pass: nothing left to do
        assert summ2['multikid_merges'] == 0
        assert len(_active(temp_db, user)) == 1

    def test_kill_switch_off(self, temp_db, user, monkeypatch):
        monkeypatch.setenv('RADAR_MULTIKID_MERGE', '0')
        _kids(temp_db, user, ['Jack', 'Lucie'])
        _add(temp_db, user, title="Jack's soccer game", org='League',
             kid='Jack', date='2026-06-27')
        _add(temp_db, user, title="Lucie's soccer game", org='League',
             kid='Lucie', date='2026-06-27')
        summ = _merge(temp_db, user)
        assert summ['multikid_merges'] == 0 and len(_active(temp_db, user)) == 2
