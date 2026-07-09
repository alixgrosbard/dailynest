"""FIX 1 (2026-07-08) — camp-platform marketing exemption.

campsite-mail.com (Mohawk Day Camp's transactional ESP) was hidden by
is_marketing_sender's 'mail.' subdomain heuristic, burying 88 real-logistics
items across 8 users. Adding its root to _CAMP_PLATFORM_ROOTS exempts it. Other
audited candidates (camp.com toy store, idtechonline promo, ce-go therapist CE,
kidcreatestudio art-studio promo) stay marketing.

(FIX 3 — the camp_date_recovery marketing exemption — is covered separately in
test_camp_fallback_marketing_exempt.py.)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as ar


# ---------- FIX 1: campsite-mail is exempt, real marketing still marketing ----

def test_campsite_mail_not_marketing():
    """mail.campsite-mail.com — the Mohawk Day Camp gap — is exempt."""
    assert ar.is_marketing_sender(
        'Mohawk Day Camp <camp@mail.campsite-mail.com>') is False
    assert ar.is_marketing_sender('info@mail.campsite-mail.com') is False


def test_campsite_mail_bare_root_exempt():
    assert ar.is_marketing_sender('x@campsite-mail.com') is False


def test_campsite_mail_in_platform_roots():
    assert 'campsite-mail.com' in ar._CAMP_PLATFORM_ROOTS


def test_existing_camp_platforms_still_exempt():
    # Regression: the pre-existing roots must keep working.
    for s in ('a@mail.campminder.com', 'b@campbrain.com', 'c@ses.iclasspro.com'):
        assert ar.is_marketing_sender(s) is False, s


def test_real_marketing_still_marketing():
    # The audited NON-camp junk that is_marketing_sender governs must stay
    # flagged. (camp.com — the toy retailer — is hidden via the Gmail-promotions
    # / learned-marketing path, NOT is_marketing_sender, so it's not asserted
    # here; the point of this test is that the campsite-mail exemption didn't
    # loosen the known-marketing list.)
    assert ar.is_marketing_sender('deals@doordash.com') is True
    assert ar.is_marketing_sender('promo@mg.chuckecheese.com') is True
    assert ar.is_marketing_sender('offers@e.lego.com') is True


def test_marketing_drop_decision_exempts_campsite():
    # The scanner-side drop path also exempts the root.
    assert ar.marketing_drop_decision('x@mail.campsite-mail.com') is False
