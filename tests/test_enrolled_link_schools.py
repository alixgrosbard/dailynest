"""A family's own SCHOOL counts, not just their camp (2026-09-01).

Founder: "this should be camps and schools."

The enrolled-newsletter follow shipped camp-only and stayed that way. A
family's own school -- the one they typed at signup -- was refused twice:
once at the enrollment gate (which read only `children.camp` and detected
camp domains) and again at a "does this look like camp" gate. So a school
newsletter that is nothing but a "read it here" link has never had that
link read, for anybody.

This is the gate worth keeping when the loose reader is off, because it
asks about a FACT we hold -- does this child belong to this org -- rather
than guessing from words in a marketing email.
"""

import pytest

import link_fetcher as lf

ENV = 'ENROLLED_LINK_SCHOOLS'


def _kids(**kw):
    return [dict({'name': 'Jack'}, **kw)]


class TestSchoolsNowCount:
    @pytest.mark.parametrize('sender', [
        'Riverside School <office@riverside.org>',
        'Riverside Lower School <newsletter@riverside.org>',
        '"Riverside" <noreply@mail.riverside.org>',
    ])
    def test_the_school_they_typed_at_signup_is_enrolled(self, sender):
        assert lf._sender_is_enrolled(
            sender, _kids(school='Riverside School')) is True

    def test_camps_still_work_exactly_as_before(self):
        assert lf._sender_is_enrolled(
            'Camp Ramapo <info@ramapocamp.com>',
            _kids(camp='Camp Ramapo')) is True

    def test_a_school_they_do_not_attend_is_refused(self):
        assert lf._sender_is_enrolled(
            'Brownstone School <office@brownstone.org>',
            _kids(school='Riverside School')) is False

    def test_the_generic_word_school_cannot_carry_a_match(self):
        """'Riverside School' must match on 'riverside'. Otherwise every
        sender with 'school' in it becomes this family's school."""
        assert lf._sender_is_enrolled(
            'Some Other School <hi@elsewhere.com>',
            _kids(school='Riverside School')) is False

    @pytest.mark.parametrize('generic', ['school', 'academy', 'day', 'camp',
                                         'kids', 'center', 'club'])
    def test_no_generic_token_alone_enrolls_anyone(self, generic):
        assert lf._sender_is_enrolled(
            f'The {generic} people <hi@{generic}stuff.com>',
            _kids(school=f'Riverside {generic}')) is False

    def test_a_family_with_no_school_on_file_matches_nothing(self):
        assert lf._sender_is_enrolled(
            'Riverside School <office@riverside.org>', _kids()) is False

    def test_both_a_camp_and_a_school_can_match(self):
        kids = [{'name': 'Jack', 'school': 'Riverside School',
                 'camp': 'Camp Ramapo'}]
        assert lf._sender_is_enrolled('Riverside <a@riverside.org>', kids)
        assert lf._sender_is_enrolled('Ramapo <a@ramapocamp.com>', kids)


class TestKillSwitch:
    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv(ENV, raising=False)
        assert lf._enrolled_orgs_include_schools() is True

    def test_off_restores_camp_only(self, monkeypatch):
        monkeypatch.setenv(ENV, '0')
        assert lf._sender_is_enrolled(
            'Riverside School <office@riverside.org>',
            _kids(school='Riverside School')) is False
        # camps unaffected by the switch
        assert lf._sender_is_enrolled(
            'Camp Ramapo <info@ramapocamp.com>',
            _kids(camp='Camp Ramapo')) is True


class TestTheSecondGate:
    """Even once enrolled, a camp-only language test refused schools."""

    def test_a_school_newsletter_shell_is_no_longer_refused_as_not_camp(self):
        html = ('<p>This week&#39;s news is online.</p>'
                '<a href="https://riverside.org/newsletter">Read it here</a>')
        _out, outcomes = lf.follow_enrolled_newsletter_link(
            html,
            sender='Riverside School <office@riverside.org>',
            subject='Riverside Lower School Weekly Newsletter',
            children=_kids(school='Riverside School'),
            http_get=lambda u, **k: (200, {'content-type': 'text/html'},
                                     b'<html>Picture day is Sept 14</html>'),
            resolver=lambda h: '93.184.216.34')
        reasons = [o.get('reason') for o in outcomes]
        assert 'not_enrolled' not in reasons
        assert 'not_camp_or_school' not in reasons

    def test_a_stranger_is_still_refused_at_the_first_gate(self):
        _out, outcomes = lf.follow_enrolled_newsletter_link(
            '<a href="https://ulta.com/x">Shop</a>',
            sender='Ulta Beauty <u-mail@e.ulta.com>',
            subject='New skin care',
            children=_kids(school='Riverside School'),
            http_get=_never_called)
        assert [o.get('reason') for o in outcomes] == ['not_enrolled']


def _never_called(*a, **k):  # pragma: no cover
    raise AssertionError('fetched for a family that belongs to nothing')
