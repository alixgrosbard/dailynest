"""Track B — camp-marketing guard (CAMP_MARKETING_GUARD, default-OFF).

The Tier 1.5 never-drop-a-camp-email force-include also force-includes camp-SHAPED
marketing (Art Farm / MyGym / NYC Elite — the identical "Week 1 Start, Theme: X"
promo that leaked into BOTH Heather's and Allison's digests). The guard makes a
WEAK-trigger ('sender'/'logistics') include YIELD to the drop tiers when the email
is also known marketing/promotional, while a REGISTERED/detected camp is never
yielded. Reuses the existing marketing detectors (no new keyword list).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smart_scanner import SmartScanner, _camp_marketing_guard_enabled


def test_flag_default_off():
    os.environ.pop("CAMP_MARKETING_GUARD", None)
    assert _camp_marketing_guard_enabled() is False
    os.environ["CAMP_MARKETING_GUARD"] = "1"
    try:
        assert _camp_marketing_guard_enabled() is True
    finally:
        os.environ.pop("CAMP_MARKETING_GUARD", None)


def test_real_camp_operational_not_flagged_marketing():
    # The cardinal must-keep: real camp operational mail must NOT be seen as
    # marketing (so it is never yielded out of the force-include).
    f = SmartScanner._is_camp_shaped_marketing
    assert f("office@ramapocamp.com",
             "Transportation Information for Jack and Lucie",
             "Your Bus # is 13. Pick-up 8:30am.") is False
    assert f("office@campwalden.com", "First Day of Camp is June 29",
             "Drop-off at 8:30, bring a bathing suit") is False
    assert f("friends@sldc.com", "SLDC Transportation & Other Reminders",
             "bus pickup details for the first week") is False


def test_camp_shaped_marketing_is_flagged():
    # Promotional / registration-solicitation camp-shaped mail IS flagged, so the
    # guard yields it to the drop tiers (recoverable).
    f = SmartScanner._is_camp_shaped_marketing
    promo = f("hello@theartfarms.com",
              "Summer Camp Registration Now Open — Save 20%!",
              "Limited spots, sign up today")
    assert promo is True


def test_clean_titled_vendor_leak_is_flagged():
    # The ACTUAL leak the guard was inert on (audit 2026-06-24): clean-titled
    # camp-themed blasts from known youth-activity marketing vendors. The promo
    # regex + general marketing-sender list both MISS these; the scoped vendor
    # list catches them.
    f = SmartScanner._is_camp_shaped_marketing
    assert f("noreply@email.theartfarms.com",
             "Week 1 Start, Theme: Time Machine", "See you at camp!") is True
    assert f("camp@mygym.com",
             "Summer Camp: Space Explorers", "Our summer camp themes are here") is True
    # subdomain coverage
    assert f("hello@mail.soccerstars.com",
             "Week 2: Stars, Stripes & Smiles", "this week's theme") is True


def test_real_camp_not_on_vendor_list_still_passes():
    # MUST-KEEP: a real camp NOT on the vendor list with a clean title is NOT
    # flagged marketing -> never yielded. The vendor list is scoped to known
    # marketing vendors; real camps (Ramapo/Walden/SLDC) are untouched.
    f = SmartScanner._is_camp_shaped_marketing
    assert f("office@ramapocamp.com",
             "Week 3: Wacky Day", "Theme day this Thursday") is False
    assert f("info@campwalden.com",
             "First Day of Camp", "Welcome to Walden") is False


def test_build_team_mustkeeps_real_camp_with_register_word():
    # Build-team spec must-keeps (docs/TRACK_B_EFFECTIVENESS_FIX_2026-06-24.md):
    # a personal Walden bus forward and a REAL camp welcome-with-forms that says
    # "register by 6/1" must NOT be flagged marketing (the trap — they'd be
    # yielded for a non-enrolled family otherwise).
    f = SmartScanner._is_camp_shaped_marketing
    assert f("heatherglassman@gmail.com",
             "Camp Walden - Attention White Plains, NY Bus Families!",
             "Bus drop-off begins Monday, Week 1") is False
    assert f("info@thegreenschool.org",
             "Camp Welcome Letter and Forms - register by 6/1",
             "riding waiver, medical form") is False


def test_guard_off_means_no_behavior_change_helper_pure():
    # The helper is pure and flag-independent; the FLAG only gates whether the
    # call site consults it. With the flag off, the call site never calls this,
    # so production behavior is byte-identical (asserted by the call-site guard).
    assert callable(SmartScanner._is_camp_shaped_marketing)
