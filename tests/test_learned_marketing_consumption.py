"""Runtime consumption of learned marketing senders: the union into the marketing
check, env-gating, and the 'unless it's about my kid' conditional drop."""
import attribution_rules as ar
from attribution_rules import (is_marketing_domain_strict, marketing_drop_decision,
                               set_learned_marketing_domains)


def setup_function(_):
    set_learned_marketing_domains(set())  # clean slate each test


def test_learned_domain_unions_into_strict_check():
    assert not is_marketing_domain_strict('x@learned-blast.org', user_id='ada')
    set_learned_marketing_domains({'learned-blast.org'}, user_id='ada')
    assert is_marketing_domain_strict('x@learned-blast.org', user_id='ada')
    assert not is_marketing_domain_strict('x@learned-blast.org', user_id='bea')
    assert not is_marketing_domain_strict('x@learned-blast.org')


def test_hardcoded_still_works():
    assert is_marketing_domain_strict('"DoorDash" <no@doordash.com>')


def test_conditional_venue_kept_when_about_my_kid():
    # NYBG is a hand-curated venue (conditional). With an enrolled token present,
    # the email is KEPT (the kid takes a class there); without it, dropped.
    tokens = {'nybgkidsclub'}  # household's enrolled-program token
    assert marketing_drop_decision('hi@nybg.org', 'Rose Garden Tour', tokens) is True
    assert marketing_drop_decision(
        'hi@nybg.org', 'Your NYBGKidsClub class schedule', tokens) is False


def test_conditional_learned_kept_when_about_my_kid_else_dropped():
    set_learned_marketing_domains({'venue-camp.org'}, user_id='ada')
    tokens = {'venuecampsummer'}
    assert marketing_drop_decision(
        'a@venue-camp.org', 'Late Shift party', tokens, user_id='ada') is True
    assert marketing_drop_decision(
        'a@venue-camp.org', 'VenueCampSummer day 1 logistics', tokens,
        user_id='ada') is False
    assert marketing_drop_decision(
        'a@venue-camp.org', 'Late Shift party', tokens, user_id='bea') is False


def test_pure_commercial_is_unconditional():
    # DoorDash is NOT a venue/learned -> the kid-token bypass never applies.
    assert marketing_drop_decision(
        'x@doordash.com', 'Order for Emma at school', {'somekidschool'}) is True


def test_non_marketing_sender_not_dropped():
    assert marketing_drop_decision('teacher@ps267.com', 'Field day', set()) is False


def test_camp_platform_root_never_dropped():
    assert marketing_drop_decision('a@ses.iclasspro.com', 'Now booking', set()) is False


def test_refresh_clears_set_when_flag_off(monkeypatch):
    monkeypatch.delenv('LEARNED_MARKETING_ENABLED', raising=False)
    set_learned_marketing_domains({'stale.org'})

    class _DB:
        def get_active_marketing_domains(self, user_id=None):
            return {'should-not-load.org'}
    ar.refresh_learned_marketing_domains(_DB(), user_id='ada')
    assert ar._LEARNED_BY_ACCOUNT == {}  # flag off -> cleared, nothing loaded


def test_refresh_loads_when_flag_on(monkeypatch):
    monkeypatch.setenv('LEARNED_MARKETING_ENABLED', '1')
    ar._learned_refresh_state['ts'] = 0.0
    set_learned_marketing_domains(set())

    class _DB:
        def get_active_marketing_domains(self, user_id=None):
            assert user_id == 'ada'
            return {'loaded.org'}
    ar.refresh_learned_marketing_domains(_DB(), user_id='ada')
    assert 'loaded.org' in ar.learned_domains_for('ada')
    assert ar.learned_domains_for('bea') == set()
    assert ar.learned_domains_for(None) == set()
