"""Durable-judgment Part 0 — the fulfill-floor LOGISTICS token extension.

The fulfill floor turns a judge 'drop' back into a keep for an item that carries
an UNAMBIGUOUS fulfill signal. Part 0 adds a camp/program day-of LOGISTICS group
(departure/return day, a scheduled parent phone call, a lesson slot) that used to
resolve to Family/Unknown and get mislabeled 'drop'. The context co-signal AND
every existing veto (retail, cold-join, catalog-price, adult) still apply — a
"Register for lessons $400" must NOT be floored.
"""
import judge_consumer as jc


CAMP = 'info@campwalden.org'


def test_confirmed_real_logistics_titles_pass():
    # The three confirmed-real rows the extension exists to keep.
    assert jc._has_fulfill_signal('Camp Walden Phone Call #1', '', CAMP, ['Ari'])
    assert jc._has_fulfill_signal('Departure Day', '', CAMP, ['Ari'])
    assert jc._has_fulfill_signal(
        'Silver Music Lesson with Sage Cole', '',
        'school@silvermusicschool.org', ['Ari'])


def test_marker_and_join_junk_still_fails():
    # None of the register/price/marker junk may be floored.
    for title in ('Blue Starz Fall Classes Begin',
                  'Register for July Teen Night $30',
                  'Session 13 ends',
                  'Daily Update: PepFest'):
        assert not jc._has_fulfill_signal(title, '', CAMP, ['Ari']), title


def test_logistics_requires_context():
    # A bare logistics token with NO kid/camp/school context does not fire.
    assert not jc._has_fulfill_signal('Departure Day', '', 'friend@gmail.com', [])


def test_logistics_vetoed_by_cold_join_and_price():
    # A lesson token + registration/catalog-price is a solicitation -> vetoed.
    assert not jc._has_fulfill_signal(
        'Register for Fall Lessons', 'Enroll now — $400/session', CAMP, ['Ari'])
    assert not jc._has_fulfill_signal(
        'Piano Lessons', 'Sign-up open, $50/week', CAMP, ['Ari'])


def test_logistics_word_boundaries():
    # "department" must not trip \bdepart\b; "lessening" must not trip \blesson\b.
    assert not jc._has_fulfill_signal('Department Meeting Notes', '', CAMP, ['Ari'])
    assert not jc._has_fulfill_signal('Lessening the load', '', CAMP, ['Ari'])


def test_marketing_solicitation_classifier():
    assert jc._is_marketing_solicitation('Register for July Teen Night $30')
    assert jc._is_marketing_solicitation('Summer sale', '20% off sitewide')
    assert jc._is_marketing_solicitation('Enroll now for fall', '')
    assert not jc._is_marketing_solicitation('Camp Walden Phone Call #1', '')
    assert not jc._is_marketing_solicitation('Departure Day', '')
