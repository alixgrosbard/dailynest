"""Per-family lookback terms (LOOKBACK_FAMILY_TERMS, unset = ON).

Founder 2026-08-30: "the keyword list is VERY SHORT... what about things
like 'calendar' 'school' enrollment enrolled — anything with the
registered kids' names, schools or camps."

The older tier of the signup deep look (day 31 back to May 1) was a
STATIC global query, so the highest-signal words we own — this family's
kid names, school, camps — were never asked for. These pin the widening,
the safety rails on it, and that the query and the client-side matcher
are built from the same list (widening one without the other either
fetches mail we drop, or matches mail we never fetch).
"""

import pytest

import oneshot_digest as od
from database import Database

FLAG = 'LOOKBACK_FAMILY_TERMS'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'lookback.db'))


def _family(db, kids):
    uid = db.create_user('lb@example.com', 'g-lb', 'LB Parent')
    for kid in kids:
        db.add_child(user_id=uid, **kid) if hasattr(db, 'add_child') else None
    return uid


class TestFlag:
    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        assert od.lookback_family_terms_enabled() is True

    def test_zero_is_off(self, monkeypatch):
        monkeypatch.setenv(FLAG, '0')
        assert od.lookback_family_terms_enabled() is False


class TestTermCleaning:
    def test_first_token_of_a_name_is_used(self):
        assert od._clean_lookback_term('Paisley Ann', is_name=True) == 'paisley'

    def test_generic_first_names_are_refused(self):
        """A name that is an ordinary word would fetch the whole inbox."""
        for name in ('May', 'Grace', 'Summer', 'Art'):
            assert od._clean_lookback_term(name, is_name=True) is None

    def test_short_terms_are_refused(self):
        assert od._clean_lookback_term('Jo', is_name=True) is None
        assert od._clean_lookback_term('PS', is_name=False) is None

    def test_school_names_keep_their_words(self):
        assert od._clean_lookback_term('Riverside Elementary') == \
            'riverside elementary'


class TestQueryBuilding:
    def test_no_terms_leaves_the_query_untouched(self):
        base = od.ENROLLMENT_GMAIL_QUERY
        assert od.build_lookback_query(base, []) == base

    def test_multiword_terms_are_quoted(self):
        q = od.build_lookback_query('(register)',
                                    ['paisley', 'riverside elementary'])
        assert 'paisley' in q
        assert '"riverside elementary"' in q
        assert q.startswith('((register) OR ')

    def test_the_generic_words_the_founder_named_are_present(self):
        for word in ('calendar', 'school', 'camp', 'schedule', 'teacher'):
            assert word in od._LOOKBACK_GENERIC_EXTRA


class TestMatcherMirrorsQuery:
    def test_family_term_mail_is_kept(self):
        """The whole point: a May email that matches NO generic keyword
        but names the kid must survive the client-side filter."""
        base = od._is_enrollment_mail
        email = {'subject': 'Fall placement for Paisley', 'body': 'Hello.'}
        assert base(email) is False
        widened = od.make_lookback_matcher(base, ['paisley'])
        assert widened(email) is True

    def test_base_keeps_are_still_kept(self):
        base = od._is_enrollment_mail
        email = {'subject': 'Registration confirmation', 'body': ''}
        widened = od.make_lookback_matcher(base, ['paisley'])
        assert widened(email) is True

    def test_unrelated_mail_still_dropped(self):
        base = od._is_enrollment_mail
        email = {'subject': 'Your Hulu bill', 'body': 'Thanks for paying.'}
        widened = od.make_lookback_matcher(base, ['paisley', 'riverside'])
        assert widened(email) is False

    def test_no_terms_returns_the_base_matcher_itself(self):
        base = od._is_enrollment_mail
        assert od.make_lookback_matcher(base, []) is base

    def test_matcher_failure_falls_back_to_base(self):
        def boom(email):
            raise RuntimeError('bad email shape')
        widened = od.make_lookback_matcher(boom, ['paisley'])
        # Base raises; the wrapper must not propagate.
        try:
            widened({'subject': 'x', 'body': 'y'})
        except RuntimeError:
            pytest.fail('matcher must not raise into the gather')


class TestFamilyTerms:
    def test_reads_names_schools_and_camps(self, db, monkeypatch):
        uid = db.create_user('f@example.com', 'g-f', 'F Parent')
        monkeypatch.setattr(db, 'get_user_children', lambda u: [
            {'name': 'Paisley Ann', 'school': 'Riverside Elementary',
             'camp': 'Camp Birchwood'},
            {'name': 'Mason', 'school': 'Riverside Elementary'},
        ])
        monkeypatch.setattr(db, 'get_detected_camps', lambda u: [
            {'name': 'Southampton Camp & Club'}])
        terms = od.family_lookback_terms(db, uid)
        assert 'paisley' in terms
        assert 'mason' in terms
        assert 'riverside elementary' in terms
        assert 'camp birchwood' in terms
        assert 'southampton camp & club' in terms
        assert len(terms) == len(set(terms)), 'terms must be de-duplicated'

    def test_capped(self, db, monkeypatch):
        uid = db.create_user('c@example.com', 'g-c', 'C Parent')
        monkeypatch.setattr(db, 'get_user_children', lambda u: [
            {'name': f'Kidname{i}', 'school': f'School{i} Academy'}
            for i in range(20)])
        monkeypatch.setattr(db, 'get_detected_camps', lambda u: [])
        assert len(od.family_lookback_terms(db, uid)) \
            <= od._LOOKBACK_MAX_FAMILY_TERMS

    def test_read_failure_is_soft(self, db, monkeypatch):
        uid = db.create_user('e@example.com', 'g-e', 'E Parent')

        def boom(u):
            raise RuntimeError('db down')
        monkeypatch.setattr(db, 'get_user_children', boom)
        monkeypatch.setattr(db, 'get_detected_camps', boom)
        assert od.family_lookback_terms(db, uid) == []


class TestGatherIntegration:
    def _emails(self):
        return [
            {'gmail_id': '1', 'subject': 'Registration confirmation',
             'body': '', 'date': '2026-06-01'},
            {'gmail_id': '2', 'subject': 'Fall placement for Paisley',
             'body': 'details', 'date': '2026-06-02'},
            {'gmail_id': '3', 'subject': 'Your Hulu bill',
             'body': 'pay up', 'date': '2026-06-03'},
        ]

    def test_flag_off_drops_the_kid_named_mail(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '0')
        kept = od.gather_lookback_emails(
            'uid-x', as_of='2026-08-30', emails=self._emails())
        subjects = ' | '.join(e['subject'] for e in kept)
        assert 'Registration confirmation' in subjects
        assert 'Paisley' not in subjects

    def test_flag_on_keeps_it(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setattr(od, 'family_lookback_terms',
                            lambda d, u: ['paisley'])
        kept = od.gather_lookback_emails(
            'uid-x', as_of='2026-08-30', emails=self._emails())
        subjects = ' | '.join(e['subject'] for e in kept)
        assert 'Paisley' in subjects
        assert 'Registration confirmation' in subjects
        assert 'Hulu' not in subjects, 'junk must still be dropped'
