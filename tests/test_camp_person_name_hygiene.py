"""PERSON-NAMED CAMP HYGIENE (org-label fabrication fix, 2026-07-10).

A detected_camps.camp_name that is a PERSON ('Erik Landgren at ECFS', 'Layla
DeLuca', 'Camp Ramaquois | Leslie Collier') is not a camp NAME. Left alone it
canonicalizes an org's rows and fabricates a human's name onto mail that never
carried it (the founder's ECFS incident). This module proves:

  - normalize_person_named_camp normalizes 'person at org' to the org, dismisses
    a bare person name, and leaves real camp names untouched;
  - detection-time: a person-named display never becomes the stored camp_name;
  - the DB person-name cleanup pass rewrites/dismisses correctly, dry vs execute.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import camp_detection as cd


# ---------- normalizer --------------------------------------------------------

class TestNormalizer:
    def test_person_at_org_normalizes_to_org(self):
        assert cd.normalize_person_named_camp("Erik Landgren at ECFS") == \
            ('normalize', 'ECFS')

    def test_org_pipe_person_normalizes_to_org(self):
        assert cd.normalize_person_named_camp("Camp Ramaquois | Leslie Collier") == \
            ('normalize', 'Camp Ramaquois')

    def test_bare_person_dismissed(self):
        assert cd.normalize_person_named_camp("Layla DeLuca") == ('dismiss', '')

    def test_bare_person_two_word_dismissed(self):
        for nm in ("Justin Barilla", "Lucia Guajardo", "Sabrina Geer",
                   "Jodi Pfeffer", "Miriam Gold", "Aaron Grosbard"):
            assert cd.normalize_person_named_camp(nm) == ('dismiss', ''), nm

    def test_two_people_shared_surname_dismissed(self):
        assert cd.normalize_person_named_camp("Michelle & Mitchell Kessler") == \
            ('dismiss', '')

    def test_middle_initial_dismissed(self):
        assert cd.normalize_person_named_camp("John Q. Smith") == ('dismiss', '')

    def test_real_camp_name_untouched(self):
        for nm in ("Ramapo Country Day Camp", "Kingswood Camp for Boys",
                   "Camp Wildwood", "Spring Lake Day Camp",
                   "Elite Gymnastics", "JCC Manhattan", "Mohawk Day Camp",
                   "The Y", "92nd Street Y", "Chelsea Piers"):
            assert cd.normalize_person_named_camp(nm) == ('keep', nm), nm

    def test_empty_kept(self):
        assert cd.normalize_person_named_camp("") == ('keep', "")
        assert cd.normalize_person_named_camp(None) == ('keep', None)

    def test_person_at_org_where_org_is_multiword(self):
        assert cd.normalize_person_named_camp("Sarah Kaplan at Camp Winadu") == \
            ('normalize', 'Camp Winadu')


# ---------- detection time ----------------------------------------------------

class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def get_scanner_seen_mail(self, user_id):
        return self._rows


def test_person_display_name_never_stored_as_camp_name():
    """A camp-platform sender signed by a person must not store the person as
    the camp name — it falls back to the domain-derived org."""
    rows = [
        {'sender': 'Erik Landgren <erik@ecfs-camp.campminder.com>',
         'subject': 'Welcome to camp! Your camper forms', 'date': '2026-06-01'},
        {'sender': 'Erik Landgren <erik@ecfs-camp.campminder.com>',
         'subject': 'Packing list and bus schedule', 'date': '2026-06-02'},
    ]
    out = cd.detect_camps_for_user(_FakeDB(rows), 'u1')
    assert out, "camp should still be detected"
    for c in out:
        # never the bare person name
        assert cd.normalize_person_named_camp(c.camp_name)[0] != 'dismiss', \
            c.camp_name


def test_person_at_org_display_normalized_at_detect():
    rows = [
        {'sender': 'Erik Landgren at ECFS <summercamp@ecfs.org>',
         'subject': 'Welcome to camp! Your camper forms', 'date': '2026-06-01'},
        {'sender': 'Erik Landgren at ECFS <summercamp@ecfs.org>',
         'subject': 'Packing list and bus schedule', 'date': '2026-06-02'},
    ]
    out = cd.detect_camps_for_user(_FakeDB(rows), 'u1')
    assert out
    # 'Erik Landgren at ECFS' -> 'ECFS'
    assert out[0].camp_name == 'ECFS'


# ---------- DB cleanup pass ---------------------------------------------------

class _CleanupDB:
    from database import Database as _RealDB
    detected_camps_person_name_cleanup = \
        _RealDB.detected_camps_person_name_cleanup

    def __init__(self, rows):
        self.rows = rows

    class _Conn:
        def __init__(self, outer):
            self.outer = outer
            self.row_factory = None

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=()):
            s = sql.lower().strip()
            if s.startswith('select'):
                self._result = [r for r in self.outer.rows
                                if r.get('dismissed_at') is None]
                return self
            if s.startswith('update') and 'camp_name' in s:
                new_name, uid, dom = params
                for r in self.outer.rows:
                    if (r['user_id'] == uid and r['domain'] == dom
                            and r.get('dismissed_at') is None):
                        r['camp_name'] = new_name
                return self
            if s.startswith('update') and 'dismissed_at' in s:
                _now, uid, dom = params
                for r in self.outer.rows:
                    if (r['user_id'] == uid and r['domain'] == dom
                            and r.get('dismissed_at') is None):
                        r['dismissed_at'] = _now
                return self
            return self

        def fetchall(self):
            return self._result

        def commit(self):
            pass

    def _connection(self):
        return _CleanupDB._Conn(self)


def test_cleanup_dry_mutates_nothing():
    rows = [
        {'user_id': 'u1', 'domain': 'ecfs.org',
         'camp_name': 'Erik Landgren at ECFS', 'dismissed_at': None},
        {'user_id': 'u1', 'domain': 'ramapocamp.com',
         'camp_name': 'Ramapo Country Day Camp', 'dismissed_at': None},
    ]
    db = _CleanupDB(rows)
    res = db.detected_camps_person_name_cleanup(
        cd.normalize_person_named_camp, execute=False)
    assert res['count'] == 1
    assert res['matched'][0]['action'] == 'normalize'
    assert res['matched'][0]['new_name'] == 'ECFS'
    # untouched on dry run
    assert rows[0]['camp_name'] == 'Erik Landgren at ECFS'


def test_cleanup_execute_normalizes_and_dismisses():
    rows = [
        {'user_id': 'u1', 'domain': 'ecfs.org',
         'camp_name': 'Erik Landgren at ECFS', 'dismissed_at': None},
        {'user_id': 'u2', 'domain': 'fscamps.com',
         'camp_name': 'Layla DeLuca', 'dismissed_at': None},
        {'user_id': 'u3', 'domain': 'ramapocamp.com',
         'camp_name': 'Ramapo Country Day Camp', 'dismissed_at': None},
    ]
    db = _CleanupDB(rows)
    res = db.detected_camps_person_name_cleanup(
        cd.normalize_person_named_camp, execute=True)
    assert res['count'] == 2
    by = {r['domain']: r for r in rows}
    # 'person at org' normalized to the ORG, row kept.
    assert by['ecfs.org']['camp_name'] == 'ECFS'
    assert by['ecfs.org']['dismissed_at'] is None
    # bare person on a REAL CAMP domain -> the row KEEPS its protection and
    # loses the fabricated person name (rewritten to the domain-derived label).
    # CONTRACT REVERSED 2026-07-24: this used to soft-dismiss, on the reasoning
    # that a clean org-signed mail would re-register the camp. But
    # re-registration needs a full detection cycle, and until then the camp has
    # no force-include protection — which is exactly why Heather's Spring Lake
    # (and this very domain, fscamps.com) had camp mail filtered as noise for
    # two weeks. An ugly label beats absent protection; the fabricated human
    # name is still removed.
    assert by['fscamps.com']['dismissed_at'] is None
    assert by['fscamps.com']['camp_name'] == 'Fscamps'
    # real camp untouched
    assert by['ramapocamp.com']['camp_name'] == 'Ramapo Country Day Camp'
    assert by['ramapocamp.com']['dismissed_at'] is None
