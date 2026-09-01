"""A retailer that says 'camp' is not a camp.

Measured on ONE morning, 2026-08-30, inside letters being written on the
single worker that writes every letter:

  Ulta Beauty        168,677 chars pulled over 8 page fetches
  Urthy (candles)    153,026
  Travelzoo           96,414
  Shutterfly          82,669
  DICK'S Clearance         0, after 8 requests that all returned 403

None of it about anybody's child. The camp gate falls through to a text
search over subject+body, so any marketing blast containing the word
"camp" (DICK'S sells camping gear) bought up to 8 web fetches.

That was affordable when a letter took 7 minutes. On 2026-09-01 the first
day of school doubled the mail per family, letters started taking 40+
minutes, and the watchdog began killing them mid-build.

The rule: refuse the fetch ONLY when the camp signal came from body text
alone AND the sender is bulk-mail marketing. A real camp's own domain,
display name, or booking platform still fetches -- including on bulk mail
-- because that is the signal we actually trust.
"""
import pytest

import link_fetcher


def _no_http(*a, **k):  # pragma: no cover - must never be called
    raise AssertionError('fetched a page it should have skipped')


CAMPY_HTML = (
    '<html><body><p>Summer camp gear blowout! Shop camp chairs.</p>'
    '<a href="https://example.com/sale">See the deals</a></body></html>'
)


class TestSignalSource:
    def test_booking_platform_is_platform(self):
        from attribution_rules import _CAMP_PLATFORM_ROOTS
        root = sorted(_CAMP_PLATFORM_ROOTS)[0]
        assert link_fetcher._camp_signal_source(
            f'Camp <hi@{root}>', 'x', 'y') == 'platform'

    def test_camp_in_domain_is_domain(self):
        assert link_fetcher._camp_signal_source(
            'Ramapo <info@ramapocamp.com>', 'x', 'y') == 'domain'

    def test_camp_in_display_name_is_display(self):
        assert link_fetcher._camp_signal_source(
            'Spring Lake Day Camp <friends@sldc.com>', 'x', 'y') == 'display'

    def test_body_text_only_is_text(self):
        assert link_fetcher._camp_signal_source(
            'DICK\'S <DSG@e.dcsg.com>', 'Sale', 'camp chairs') == 'text'

    def test_no_camp_anywhere_is_none(self):
        assert link_fetcher._camp_signal_source(
            'Ulta <U-Mail@e.ulta.com>', 'Lipstick', 'mascara') is None

    def test_campaign_and_campus_do_not_trip_it(self):
        assert link_fetcher._camp_signal_source(
            'X <a@b.com>', 'Our campaign', 'on campus') is None


class TestTheSkip:
    def test_marketing_sender_with_text_only_signal_is_refused(self):
        """Still refused. Since CAMP_LINK_TRUSTED_ONLY shipped later the
        same day, the refusal usually comes from the stronger gate (no
        school/camp signal in sender or subject) before this narrower
        marketing test is reached -- so assert the OUTCOME, not which
        layer produced it."""
        appended, outcomes = link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='"DICK\'S | Clearance" <DSG@e.dcsg.com>',
            subject='Score EPIC end-of-summer savings!', http_get=_no_http)
        assert appended == ''
        assert [o['reason'] for o in outcomes] in (
            ['marketing_sender'], ['untrusted_signal'])

    def test_the_narrow_marketing_layer_still_works_on_its_own(self,
                                                              monkeypatch):
        """With the broader gate off, the 2026-08-30 fix still stands by
        itself -- it is the fallback if the broader one is rolled back."""
        monkeypatch.setenv('CAMP_LINK_TRUSTED_ONLY', '0')
        appended, outcomes = link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='"DICK\'S | Clearance" <DSG@e.dcsg.com>',
            subject='Score EPIC end-of-summer savings!', http_get=_no_http)
        assert appended == ''
        assert outcomes == [{'url': '', 'reason': 'marketing_sender',
                             'chars': 0}]

    def test_kill_switch_restores_the_old_behaviour(self, monkeypatch):
        # Both layers off = the original fetch-everything behaviour.
        monkeypatch.setenv('CAMP_LINK_TRUSTED_ONLY', '0')
        monkeypatch.setenv('CAMP_LINK_SKIP_MARKETING', '0')
        calls = []

        def _http(url, **k):
            calls.append(url)
            return ('text/html', b'<html><body>hi</body></html>', 'fetched')

        link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='"DICK\'S | Clearance" <DSG@e.dcsg.com>',
            subject='Sale', http_get=_http, resolver=lambda h: '93.184.216.34')
        assert calls, 'kill switch should restore fetching'


class TestTheRealSenders:
    """Every one of these actually cost us fetches on 2026-08-30."""

    @pytest.mark.parametrize('sender', [
        '"DICK\'S | Clearance" <DSG@e.dcsg.com>',
        'Ulta Beauty <U-Mail@e.ulta.com>',
        'Shutterfly <Shutterfly@em.shutterfly.com>',
        'Walgreens <walgreens@eml.walgreens.com>',
        'Travelzoo <confirm@email.travelzoo.com>',
        'Sephora Daily Deals <shop@beauty.sephora.com>',
    ])
    def test_measured_retail_senders_are_bulk(self, sender):
        assert link_fetcher._bulk_mail_sender(sender) is True

    @pytest.mark.parametrize('sender', [
        'Ms Kelly <kelly@ps9.org>',
        'Registrar <office@brearley.edu>',
        'Lindsay Lee <jlindsaylee@gmail.com>',
        'News <news@somewhere.org>',
    ])
    def test_schools_parents_and_nonprofits_are_not(self, sender):
        assert link_fetcher._bulk_mail_sender(sender) is False


class TestRealCampsStillFetch:
    """north star Q1 -- could this remove something real?"""

    def _fetching_http(self, calls):
        def _http(url, **k):
            calls.append(url)
            return ('text/html',
                    b'<html><body>' + b'Camp dates: June 20. ' * 20
                    + b'</body></html>', 'fetched')
        return _http

    def test_camp_in_domain_still_fetches_even_on_bulk_mail(self):
        calls = []
        link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='News <news@ramapocamp.com>',
            subject='Week 6', http_get=self._fetching_http(calls),
            resolver=lambda h: '93.184.216.34')
        assert calls, 'a real camp domain must still be read'

    def test_camp_in_display_name_still_fetches(self):
        calls = []
        link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='Spring Lake Day Camp <friends@sldc.com>',
            subject='Packing list', http_get=self._fetching_http(calls),
            resolver=lambda h: '93.184.216.34')
        assert calls, 'a camp display name must still be read'

    def test_an_ordinary_non_marketing_sender_still_fetches(self):
        """A school or a parent forwarding a camp note is not marketing."""
        calls = []
        link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='Ms Kelly <kelly@ps9.org>',
            subject='Camp forms', http_get=self._fetching_http(calls),
            resolver=lambda h: '93.184.216.34')
        assert calls, 'a school sender must still be read'


class TestFailsOpen:
    def test_a_broken_marketing_check_fetches_rather_than_drops(
            self, monkeypatch):
        # Scoped to this layer: with the broader trusted-signal gate on,
        # a DICK'S blast is refused before _bulk_mail_sender is consulted
        # at all, so turn that one off to exercise this fail-open path.
        monkeypatch.setenv('CAMP_LINK_TRUSTED_ONLY', '0')

        def _boom(_s):
            raise RuntimeError('down')

        monkeypatch.setattr(link_fetcher, '_bulk_mail_sender', _boom)
        calls = []

        def _http(url, **k):
            calls.append(url)
            return ('text/html', b'<html><body>hi</body></html>', 'fetched')

        link_fetcher.fetch_linked_camp_content(
            CAMPY_HTML, sender='"DICK\'S" <DSG@e.dcsg.com>', subject='Sale',
            http_get=_http, resolver=lambda h: '93.184.216.34')
        assert calls, 'a broken check must not silently stop reading camps'
