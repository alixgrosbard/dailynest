"""Tests for the calendar-only dateless settle (Stage 1a, 2026-06-21).

The founder model: the digest is a CALENDAR. A dateless thing is never a
standalone row — it nests under its real event (org + compatible kid, UNIQUE,
not elapsed) or drops RECOVERABLY. The load-bearing invariant: anything with a
DATE is structurally immune from the drop; only dateless-and-no-match can drop.
"""

import uuid
from datetime import date

import pytest

import radar_brief
import radar_resolver as R


TODAY = '2026-06-20'


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-dateless-1", "Parent")


def _add(db, user_id, *, kind, title, org=None, kid=None, date=None,
         end_date=None, facets=None):
    item_id = str(uuid.uuid4())
    db.add_radar_item(item_id=item_id, user_id=user_id, kind=kind, title=title,
                      date=date, end_date=end_date,
                      kids=([kid] if kid else None), org=org,
                      facets=facets, status='active')
    return item_id


def _settle(db, user_id):
    # mirror the production summary seed (resolve_things) so absent-counter
    # assertions read 0, not KeyError.
    summary = {'errors': 0, 'dateless_nested': 0, 'dateless_dropped': 0}
    R._resolve_dateless_pile(db, user_id, TODAY, summary)
    return summary


def _status(db, item_id):
    it = db.get_radar_item(item_id)
    return it['status'], it.get('status_reason')


# --------------------------------------------------------------- pure helpers

class TestHelpers:
    def test_norm_org_collapses_and_lowercases(self):
        assert R._norm_org('  Ramapo   Day  Camp ') == 'ramapo day camp'
        assert R._norm_org('') is None
        assert R._norm_org(None) is None

    def test_event_elapsed_uses_end_date_then_date(self):
        assert R._event_elapsed({'date': '2026-06-01'}, TODAY) is True
        assert R._event_elapsed({'date': '2026-06-25'}, TODAY) is False
        # multi-day: still running because end_date is in the future
        assert R._event_elapsed(
            {'date': '2026-06-01', 'end_date': '2026-07-01'}, TODAY) is False
        # undatable -> not elapsed (fail-safe: don't block nesting)
        assert R._event_elapsed({}, TODAY) is False


# ------------------------------------------------- 1b: distinctive-token org match

class TestOrgSame:
    def test_camp_name_variants_match(self):
        # the marquee real-data case: same camp, two extractor names.
        assert R._org_same('Camp Ramapo', 'Ramapo Country Day Camp') is True
        assert R._org_same('Ramapo Country Day Camp', 'Camp Ramapo') is True

    def test_different_camps_stay_separate_PERMANENT_GUARD(self):
        # Ramaquois is a genuinely different camp; it must NEVER match Ramapo,
        # even though both are "Camp ...". This is the regression guard that
        # proves the looser match didn't get sloppy. Do not delete.
        assert R._org_same('Camp Ramapo', 'Camp Ramaquois') is False
        assert R._org_same('Camp Ramaquois', 'Ramapo Country Day Camp') is False

    def test_school_variants_match(self):
        assert R._org_same('Ethical Culture Fieldston School',
                           'Ethical Culture Fieldston School Library') is True

    def test_week_session_conflict_blocks_match(self):
        # shared distinctive token (vega) but different sessions -> NOT same.
        assert R._org_same('Camp Vega Week 1', 'Camp Vega Week 8') is False

    def test_only_generic_overlap_does_not_match(self):
        # sharing only generic words ('camp', 'school', 'day') is not a match.
        assert R._org_same('Camp Ramapo', 'Camp Wildwood') is False
        assert R._org_same('Riverdale School', 'Dalton School') is False

    def test_empty_orgs_do_not_match(self):
        assert R._org_same('', 'Camp Ramapo') is False
        assert R._org_same(None, None) is False


# --------------------------------------------------------------- nesting

class TestNesting:
    def test_camp_note_nests_across_org_name_variant(self, temp_db, user):
        # 1b: event tagged 'Camp Ramapo', note tagged 'Ramapo Country Day Camp'
        # (same camp). The note must nest, not drop to the footer.
        ev = _add(temp_db, user, kind='dated', title='Camp Ramapo starts',
                  org='Camp Ramapo', kid='Jack', date='2026-06-29')
        note = _add(temp_db, user, kind='dateless', title='2026 Ramapo Parent Guide',
                    org='Ramapo Country Day Camp', kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_nested'] == 1
        assert _status(temp_db, note) == ('dismissed', 'nested_dateless')
        facets = {f['text'] for f in (temp_db.get_radar_item(ev)['facets'] or [])}
        assert '2026 Ramapo Parent Guide' in facets

    def test_different_camp_note_does_not_nest(self, temp_db, user):
        # Ramaquois note must NOT nest under the Ramapo event -> drops to footer.
        _add(temp_db, user, kind='dated', title='Camp Ramapo starts',
             org='Camp Ramapo', kid='Jack', date='2026-06-29')
        note = _add(temp_db, user, kind='dateless', title='Ramaquois camper forms',
                    org='Camp Ramaquois', kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_nested'] == 0
        assert _status(temp_db, note) == ('hidden', 'dateless_uncovered')
    def test_camp_note_nests_under_its_event(self, temp_db, user):
        ev = _add(temp_db, user, kind='dated', title='Camp Ramapo starts',
                  org='Ramapo Day Camp', kid='Jack', date='2026-06-29')
        note = _add(temp_db, user, kind='dateless', title='Packing list',
                    org='Ramapo Day Camp', kid='Jack',
                    facets=[{'text': 'Label belongings', 'obs_id': None}])
        summ = _settle(temp_db, user)

        assert summ['dateless_nested'] == 1
        assert _status(temp_db, note) == ('dismissed', 'nested_dateless')
        # the note's title + its own facet carried onto the event
        facet_texts = {f['text'] for f in temp_db.get_radar_item(ev)['facets']}
        assert 'Packing list' in facet_texts
        assert 'Label belongings' in facet_texts

    def test_only_active_event_with_date_is_a_target(self, temp_db, user):
        # a covering event in the PAST does not adopt a late note -> drop
        _add(temp_db, user, kind='dated', title='Camp Ramapo (done)',
             org='Ramapo Day Camp', kid='Jack', date='2026-06-01')
        note = _add(temp_db, user, kind='dateless', title='Packing list',
                    org='Ramapo Day Camp', kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_dropped'] == 1
        assert _status(temp_db, note) == ('hidden', 'dateless_uncovered')


# --------------------------------------------------------------- negative 1

class TestRecoverableDrop:
    def test_uncovered_dateless_drops_recoverably_not_deleted(self, temp_db,
                                                              user):
        note = _add(temp_db, user, kind='dateless',
                    title='Volunteer sign-up sheet', org='PTA', kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_dropped'] == 1
        # recoverable: still in the store, 'hidden' (so the brief counts it into
        # the recoverable hidden footer) with an inspectable reason
        it = temp_db.get_radar_item(note)
        assert it is not None
        assert it['status'] == 'hidden'
        assert it['status_reason'] == 'dateless_uncovered'

    def test_no_org_dateless_drops(self, temp_db, user):
        # without an org there is no strong match key -> never guess -> drop
        _add(temp_db, user, kind='dated', title='Camp starts',
             org='Ramapo Day Camp', kid='Jack', date='2026-06-29')
        note = _add(temp_db, user, kind='dateless', title='Bring a water bottle',
                    org=None, kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_dropped'] == 1
        assert _status(temp_db, note)[1] == 'dateless_uncovered'


# --------------------------------------------------------------- negative 2

class TestTwoCampCollision:
    def test_kid_check_routes_note_to_the_right_camp(self, temp_db, user):
        # SAME org, two kids' sessions. A Jack note must nest under Jack's,
        # never Lucie's. The compatible-kid check is the guard.
        jack_camp = _add(temp_db, user, kind='dated', title="Jack's session",
                         org='Sleepaway Camp', kid='Jack', date='2026-06-29')
        lucie_camp = _add(temp_db, user, kind='dated', title="Lucie's session",
                          org='Sleepaway Camp', kid='Lucie', date='2026-07-06')
        note = _add(temp_db, user, kind='dateless', title='Jack medication note',
                    org='Sleepaway Camp', kid='Jack')
        summ = _settle(temp_db, user)

        assert summ['dateless_nested'] == 1
        jf = {f['text'] for f in (temp_db.get_radar_item(jack_camp)['facets'] or [])}
        lf = {f['text'] for f in (temp_db.get_radar_item(lucie_camp)['facets'] or [])}
        assert 'Jack medication note' in jf
        assert 'Jack medication note' not in lf

    def test_same_camp_many_events_nests_under_earliest_anchor(self, temp_db, user):
        # a real camp has many dated rows; general camp context matches all of
        # them but that is NOT ambiguity — it nests under the camp's ANCHOR
        # (earliest dated event), not dropped.
        anchor = _add(temp_db, user, kind='dated', title='Camp season starts',
                      org='Camp Vega', kid=None, date='2026-06-29')
        _add(temp_db, user, kind='dated', title='Theme Day Week 1',
             org='Camp Vega', kid=None, date='2026-07-06')
        _add(temp_db, user, kind='dated', title='Carnival Week 6',
             org='Camp Vega', kid=None, date='2026-08-10')
        note = _add(temp_db, user, kind='dateless', title='Camp Vega packing list',
                    org='Camp Vega', kid='Jack')
        summ = _settle(temp_db, user)
        assert summ['dateless_nested'] == 1
        assert summ['dateless_dropped'] == 0
        facets = {f['text'] for f in (temp_db.get_radar_item(anchor)['facets'] or [])}
        assert 'Camp Vega packing list' in facets   # nested under the earliest

    def test_two_different_camps_ambiguous_drops(self, temp_db, user):
        # a note whose org names TWO genuinely different camps (Ramapo AND
        # Ramaquois) matches both, but the two camps do NOT share a distinctive
        # token with EACH OTHER -> survivors span 2 camps -> genuine ambiguity
        # -> drop, never guess.
        _add(temp_db, user, kind='dated', title='Ramapo season starts',
             org='Camp Ramapo', kid=None, date='2026-06-29')
        _add(temp_db, user, kind='dated', title='Ramaquois season starts',
             org='Camp Ramaquois', kid=None, date='2026-07-06')
        note = _add(temp_db, user, kind='dateless',
                    title='Ramapo and Ramaquois shared carpool',
                    org='Ramapo Ramaquois carpool', kid=None)
        summ = _settle(temp_db, user)
        assert summ['dateless_dropped'] == 1
        assert summ['dateless_nested'] == 0


# --------------------------------------------------------------- DATE IMMUNITY

class TestDateImmunity:
    def test_dated_items_are_never_touched_by_the_pass(self, temp_db, user):
        ev = _add(temp_db, user, kind='dated', title='Field day',
                  org='School', kid='Jack', date='2026-06-25')
        dl = _add(temp_db, user, kind='deadline', title='Medical form due',
                  org='Camp', kid='Jack', date='2026-06-30')
        _settle(temp_db, user)
        # both keep a date -> structurally immune -> still active
        assert temp_db.get_radar_item(ev)['status'] == 'active'
        assert temp_db.get_radar_item(dl)['status'] == 'active'

    def test_a_dateless_deadline_is_still_dateless_and_settles(self, temp_db,
                                                               user):
        # guard against confusion: 'deadline' kind WITHOUT a date is not what
        # we store (the view coerces dateless), but a dateless item that is a
        # genuine to-do with no date + no cover still drops recoverably.
        note = _add(temp_db, user, kind='dateless', title='Sign permission slip',
                    org='School', kid='Jack')
        _settle(temp_db, user)
        assert _status(temp_db, note) == ('hidden', 'dateless_uncovered')


# ----------------------------------------------- brief surfaces the drop (E2E)

class TestBriefSurfacesDrop:
    def test_hidden_uncovered_item_counts_into_recoverable_footer(self):
        # negative case 1, end to end: a dropped (hidden) item is COUNTED into
        # the brief's recoverable hidden footer — it lands recoverably, not gone.
        items = [
            {'kind': 'dated', 'title': 'Field day', 'date': '2026-06-25',
             'kids': ['Jack'], 'facets': [], 'status': 'active'},
            {'kind': 'dateless', 'title': 'Volunteer sheet', 'kids': ['Jack'],
             'facets': [], 'status': 'hidden',
             'status_reason': 'dateless_uncovered'},
        ]
        # _bucket returns (buckets, hidden[, later]) depending on brief version;
        # the hidden count is element [1] in either shape.
        res = radar_brief._bucket(items, date(2026, 6, 20))
        hidden = res[1]
        assert hidden == 1
        assert 'recoverable' in radar_brief._hidden_line_copy(hidden)
