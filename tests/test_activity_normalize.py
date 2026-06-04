"""Area 1 (2026-06-04): deterministic activity_type upgrade for ambiguous
camp/religious milestones, with promo/commerce guardrails."""

from activity_normalize import normalize_activity_type


def test_camp_milestones_upgrade():
    # Require BOTH a 'camp' token AND an operational milestone.
    assert normalize_activity_type('Camp Opens', 'other') == 'camp'
    assert normalize_activity_type('Southampton camps start', 'admin') == 'camp'
    assert normalize_activity_type('First Day of Camp', 'commerce') == 'camp'
    assert normalize_activity_type('Camp drop-off Monday', 'other') == 'camp'
    assert normalize_activity_type('Sleepaway camp packing list', 'other') == 'camp'
    assert normalize_activity_type('Camp session 2 begins', '') == 'camp'


def test_no_camp_word_not_upgraded():
    # Context-free fragments with NO 'camp' token must NOT be rescued (they're
    # adult/vague traps the family-noise LLM should still drop).
    for t in ('First session begins', 'Session 2 begins Monday', 'Visiting Day',
              'Pilates session 2', 'Final session of our masterclass',
              'Wine down session 2'):
        assert normalize_activity_type(t, 'other') == 'other', t


def test_camp_marketing_not_upgraded():
    # 'camp' present but NO operational milestone (or promo language) -> not camp.
    for t in ('Summer camp guide 2026', 'Find the perfect summer camp',
              'Summer camp enrollment now open - register today',
              'Reserve your summer camp spot', 'Why our summer camp builds confidence'):
        assert normalize_activity_type(t, 'commerce') == 'commerce', t


def test_religious_upgrade():
    assert normalize_activity_type('Hebrew School starts', 'other') == 'religious'
    assert normalize_activity_type('Sunday School resumes', 'admin') == 'religious'


def test_promo_and_commerce_do_not_upgrade():
    # Verifier-proven traps: must stay their ambiguous type, NOT camp.
    for t in ('Boot camp fitness class', 'Camp store sale',
              'Camp registration save $50', 'Summer camp 20% off',
              'Camp gift shop now open', 'Boot camp workout series'):
        assert normalize_activity_type(t, 'other') == 'other', t


def test_never_override_confident_category():
    assert normalize_activity_type('Camp Opens', 'school') == 'school'
    assert normalize_activity_type('Dance Showcase', 'arts') == 'arts'
    assert normalize_activity_type('Camp Opens', 'sports') == 'sports'


def test_genuine_junk_unchanged():
    # Stays 'other' -> still reaches the family-noise LLM and drops as vague.
    assert normalize_activity_type(
        'Re-verify subscription preferably on this date', 'other') == 'other'
    assert normalize_activity_type('', 'other') == 'other'
    assert normalize_activity_type('Quarterly newsletter', 'other') == 'other'
