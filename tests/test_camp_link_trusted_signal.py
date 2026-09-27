"""Only the sender or the subject may buy web fetches (2026-09-01).

Measured inside ONE live letter build (Becky, 17:05-17:40 UTC, 195 emails,
36 minutes) AFTER the morning's marketing-sender fix had shipped. Still
being followed to the web:

  Dana Katz <dana@miltons.com>   'FW: Time to Schedule your Pottery Barn K'
  Dana Katz <dana@miltons.com>   'FW: Time to Schedule your West Elm Deliv'
  Wayfair <service@wayfair.com>  'Confirmed: Your FedEx return pickup on W'
  DailyNest <digest@dailynest.io> a dozen of our OWN past briefings

Eight fetches apiece, none about anybody's child, inside the one worker
that writes every letter.

Two root causes, both fixed here:

  1. `packing`, `drop-off` and `pick-up` were in the camp word list. They
     are shipping words. That alone explains Wayfair and Pottery Barn.
  2. The gate asked "is this sender a retailer?" -- a blocklist of every
     store on the internet, which can never be finished, and which by
     construction misses a friend forwarding one (a human address) and our
     own digest address.

Turned around: only a school/camp signal in the SENDER or the SUBJECT may
spend fetches. Body text may not. That answers all four rows above at once
and needs no maintenance.

North star Q1 -- could this remove something real? No row is ever dropped;
only link enrichment is skipped. The cost is a school/camp email whose
sender AND subject both say nothing, which is why the school branch (new
here -- the reader was camp-only) is deliberately generous.
"""

import pytest

import link_fetcher as lf

TRUSTED = 'CAMP_LINK_TRUSTED_ONLY'


def _sig(sender='', subject='', body=''):
    return lf._camp_signal_source(sender, subject, body)


# ------------------------------------------------- the measured offenders

class TestTheRowsFromBeckysBuild:
    @pytest.mark.parametrize('sender,subject', [
        ('Dana Katz <dana@miltons.com>',
         'FW: Time to Schedule your Pottery Barn Kids Delivery'),
        ('Dana Katz <dana@miltons.com>',
         'FW: Time to Schedule your West Elm Delivery'),
        ('Wayfair <service@wayfair.com>',
         'Confirmed: Your FedEx return pickup on Wednesday'),
        ('Shopbop <service@em.shopbop.com>',
         'Return request confirmation for order #12345'),
    ])
    def test_retail_logistics_mail_is_not_camp(self, sender, subject):
        """Body says 'pickup'/'packing'. Sender and subject say retail."""
        body = ('Your order is packed and ready. Schedule your delivery '
                'or pickup window. Drop-off is also available.')
        assert _sig(sender, subject, body) in (None, 'text')

    def test_a_friend_forwarding_a_store_email_is_refused(self):
        """The case a marketing-sender blocklist can never catch: a real
        person's address forwarding a retailer."""
        html = '<a href="https://potterybarnkids.com/schedule">Schedule</a>'
        out, outcomes = lf.fetch_linked_camp_content(
            html,
            sender='Dana Katz <dana@miltons.com>',
            subject='FW: Time to Schedule your Pottery Barn Kids Delivery',
            http_get=_never_called)
        assert out == ''
        # Either refusal is correct: 'untrusted_signal' when the body
        # said something camp-ish, or no signal at all now that the
        # shipping words are gone. What must never happen is a fetch --
        # _never_called raises if one is attempted.
        assert outcomes in ([], [{'url': '', 'reason': 'untrusted_signal',
                                  'chars': 0}])

    def test_our_own_briefings_are_never_followed(self):
        """digest@dailynest.io is not a retailer, so no marketing test
        could ever have caught it. We wrote these; re-reading the pages we
        linked is pure waste."""
        assert _sig('DailyNest <digest@dailynest.io>',
                    "Today: Register child for ATP Camp (Tennis)",
                    'camp camp camp counselors bunk') is None

    def test_own_domain_beats_every_other_signal(self):
        assert _sig('Camp Mohawk <digest@dailynest.io>',
                    'Day Camp session dates', 'campers') is None


def _never_called(*a, **k):  # pragma: no cover - fetching is the bug
    raise AssertionError('fetched a link it should have refused')


# ----------------------------------------------- real camps still fetch

class TestRealCampsStillWork:
    def test_camp_own_domain(self):
        assert _sig('Camp Yavneh <info@campyavneh.org>',
                    'Shabbat Shalom from Machaneh Yavneh!', '') == 'domain'

    def test_booking_platform(self):
        assert _sig('Mohawk Day Camp via CampSite <services@campsite.com>',
                    '18 new photos of Millie', '') in ('platform', 'domain',
                                                       'display')

    def test_display_name(self):
        assert _sig('Mohawk Day Camp <hello@mohawk-example.com>',
                    'Photos are up', '') == 'display'

    def test_camp_named_in_the_subject_only(self):
        """A friend forwarding a REAL camp invite: human sender, but the
        camp is named in the subject. This is the case the tightening is
        designed to keep."""
        assert _sig('Dana Katz <dana@miltons.com>',
                    'Fwd: Camp Ramapo session dates + packing list',
                    'see attached') == 'subject'

    def test_a_camp_subject_actually_fetches(self):
        calls = []

        def _get(url, **k):
            calls.append(url)
            return (200, {'content-type': 'text/html'},
                    b'<html><body>Session dates: June 24</body></html>')

        out, outcomes = lf.fetch_linked_camp_content(
            '<a href="https://example.org/guide">Parent guide</a>',
            sender='Dana Katz <dana@miltons.com>',
            subject='Fwd: Camp Ramapo session dates',
            http_get=_get, resolver=lambda h: '93.184.216.34')
        assert calls, 'a named camp in the subject must still be read'


# -------------------------------------------------------- school (new)

class TestSchoolNowCounts:
    """There was NO school branch before this change -- the reader was
    camp-only, so a school's own newsletter never got its links read."""

    @pytest.mark.parametrize('sender', [
        'Riverside School <office@riverside.edu>',
        'PS 198 <info@ps198.k12.ny.us>',
        'Brownstone School <admin@brownstoneschool.org>',
        'Lower School Office <ls@example.com>',
        'Kim Ortiz, Principal <kortiz@example.com>',
    ])
    def test_school_senders(self, sender):
        assert _sig(sender, 'Weekly update', '') in ('school', 'display')

    @pytest.mark.parametrize('subject', [
        'First day of school is Tuesday',
        'PTA meeting agenda',
        'Early release Friday',
        'Back-to-school night',
        'Kindergarten supply list',
    ])
    def test_school_subjects(self, subject):
        assert _sig('Someone <a@b.com>', subject, '') == 'subject'

    def test_a_gap_sale_is_not_school(self):
        """'back to school sale' in a retailer's BODY must not qualify."""
        assert _sig('Gap <news@em.gap.com>', 'Up to 50% off',
                    'Our back-to-school sale is on') is None


# ----------------------------------------- shipping words are not camp

class TestShippingWordsRemoved:
    @pytest.mark.parametrize('word', ['packing', 'drop-off', 'pickup',
                                      'pick-up', 'drop off'])
    def test_logistics_words_no_longer_match(self, word):
        assert lf._CAMP_RE.search(word) is None, (
            f'{word!r} is a shipping word, not a camp word')

    def test_packing_list_still_matches(self):
        assert lf._CAMP_RE.search('packing list') is not None

    def test_real_camp_words_survive(self):
        for w in ('camp', 'campers', 'counselors', 'bunk', 'sleepaway',
                  'color war', 'visiting day', 'theme day', 'cabin'):
            assert lf._CAMP_RE.search(w) is not None, w


# ------------------------------------------------------ the kill switch

class TestKillSwitch:
    def test_off_restores_body_text_fetching(self, monkeypatch):
        """The rollback. With the switch off, a body-only camp word buys
        fetches again, exactly as it did before this change."""
        monkeypatch.setenv(TRUSTED, '0')
        monkeypatch.setenv('CAMP_LINK_SKIP_MARKETING', '0')
        calls = []

        def _get(url, **k):
            calls.append(url)
            return (200, {'content-type': 'text/html'}, b'<html>x</html>')

        html = ('<p>Our campers love it. See the counselors guide.</p>'
                '<a href="https://example.org/guide.pdf">Guide</a>')
        assert _sig('Dana Katz <dana@miltons.com>', 'FW: Delivery',
                    lf._html_to_text(html)) == 'text'
        lf.fetch_linked_camp_content(
            html,
            sender='Dana Katz <dana@miltons.com>',
            subject='FW: Delivery',
            http_get=_get, resolver=lambda h: '93.184.216.34')
        assert calls, 'switch off must restore the old behaviour'

    def test_on_refuses_that_same_email(self, monkeypatch):
        """Same email, switch on (the default): no fetch."""
        monkeypatch.delenv(TRUSTED, raising=False)
        html = ('<p>Our campers love it. See the counselors guide.</p>'
                '<a href="https://example.org/guide.pdf">Guide</a>')
        out, outcomes = lf.fetch_linked_camp_content(
            html,
            sender='Dana Katz <dana@miltons.com>',
            subject='FW: Delivery',
            http_get=_never_called)
        assert out == ''
        assert outcomes == [{'url': '', 'reason': 'untrusted_signal',
                             'chars': 0}]

    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv(TRUSTED, raising=False)
        assert lf._trusted_signal_only() is True

    def test_own_domain_is_not_switchable(self, monkeypatch):
        """Reading our own briefings is never right, at any setting."""
        monkeypatch.setenv(TRUSTED, '0')
        assert _sig('DailyNest <digest@dailynest.io>', 'Camp', 'camp') is None


# ------------------------------------------------------------ safety

class TestFailsOpen:
    def test_signal_check_never_raises(self):
        for bad in (None, '', 123, object()):
            try:
                lf._camp_signal_source(bad, bad, bad)
            except Exception as e:  # noqa: BLE001
                pytest.fail(f'raised on {bad!r}: {e}')

    def test_no_row_is_ever_dropped(self):
        """The reader only ever adds text. A refusal returns empty, never
        an error and never a signal to drop the email."""
        out, outcomes = lf.fetch_linked_camp_content(
            '<a href="https://example.com/x">x</a>',
            sender='Wayfair <service@wayfair.com>',
            subject='Your FedEx return pickup',
            http_get=_never_called)
        assert out == ''
