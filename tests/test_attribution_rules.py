"""Tests for attribution_rules.py — kid attribution + marketing
suppression rules.

Anchor cases from Neha Ruch's 2026-05-29 inspect-emails audit:
- "All School Shabbat Dinner RSVP deadline" tagged Bodie -> Family
- "Tech Working Group's community conversation on AI" tagged Bodie -> Family
- "Last day of school with early dismissal" tagged Bodie -> Family
- "NYC Pride March with ECFS" tagged Bodie -> Family
- "Fall Registration Live and After school enrichment fair" tagged Bodie -> Family
- "P+T Social Venues & Recommendations Survey deadline" tagged Bodie -> Family
- Chuck E. Cheese promotional events (Bodie) -> marketing-suppress
- Eventbrite party marketing (Family) -> marketing-suppress
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# =================================================================
# single_kid_school_keep (founder-gated kid-aware all-school demote)
# =================================================================

JACK_ECFS = {'name': 'Jack', 'school': 'ECFS'}
LUCIE_ECFS = {'name': 'Lucie', 'school': 'ECFS'}
LUCIE_OAK = {'name': 'Lucie', 'school': 'Oak Room Preschool'}
_LASTDAY = 'Last day of school - dismissal at 12:00pm from classrooms for all grades'


def _sc(child):
    return [{'change': _LASTDAY, 'child': child}]


def test_single_kid_at_school_keeps_kid_when_enabled():
    from attribution_rules import apply_attribution_rules
    items = _sc('Jack')
    apply_attribution_rules(items, 'schedule_change', sender_lookup=lambda i: None,
                            children_list=[JACK_ECFS, LUCIE_OAK],
                            apply_marketing=False, single_kid_school_keep=True)
    assert items[0]['child'] == 'Jack'
    assert items[0]['_routing_source'] == 'all_school_title_single_kid'


def test_two_kids_same_school_still_demotes_to_family():
    from attribution_rules import apply_attribution_rules
    items = _sc('Jack')
    apply_attribution_rules(items, 'schedule_change', sender_lookup=lambda i: None,
                            children_list=[JACK_ECFS, LUCIE_ECFS],
                            apply_marketing=False, single_kid_school_keep=True)
    # both kids share ECFS -> genuinely whole-household -> Family
    assert items[0]['child'] == 'Family'
    assert items[0]['_routing_source'] == 'all_school_title'


def test_keep_off_demotes_to_family_legacy_behavior():
    from attribution_rules import apply_attribution_rules
    items = _sc('Jack')
    apply_attribution_rules(items, 'schedule_change', sender_lookup=lambda i: None,
                            children_list=[JACK_ECFS, LUCIE_OAK],
                            apply_marketing=False, single_kid_school_keep=False)
    # gate off (non-founder) -> unchanged legacy demote
    assert items[0]['child'] == 'Family'


def test_keep_requires_school_on_record():
    from attribution_rules import apply_attribution_rules
    items = _sc('Jack')
    apply_attribution_rules(items, 'schedule_change', sender_lookup=lambda i: None,
                            children_list=[{'name': 'Jack'}, LUCIE_OAK],  # Jack no school
                            apply_marketing=False, single_kid_school_keep=True)
    assert items[0]['child'] == 'Family'  # can't claim it's Jack's school


def test_non_all_school_title_untouched_with_keep():
    from attribution_rules import apply_attribution_rules
    items = [{'change': 'Oak Room pajama party - send children in pajamas', 'child': 'Lucie'}]
    apply_attribution_rules(items, 'schedule_change', sender_lookup=lambda i: None,
                            children_list=[JACK_ECFS, LUCIE_OAK],
                            apply_marketing=False, single_kid_school_keep=True)
    assert items[0]['child'] == 'Lucie'  # not an all-school title -> branch never fires


# =================================================================
# is_all_school_title
# =================================================================

def test_all_school_prefix_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("All School Shabbat Dinner RSVP deadline")
    assert is_all_school_title("All-School Picnic")
    assert is_all_school_title("all-school assembly")


def test_all_grades_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("Last day of school with early dismissal at 12:00pm")
    assert is_all_school_title("Last day of classes for all students with early dismissal")
    assert is_all_school_title("Memorial Day school closed")
    assert is_all_school_title("for all grades on last day of school")


def test_p_plus_t_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("P+T Social Venues & Recommendations Survey deadline")
    assert is_all_school_title("PTA meeting tomorrow")
    assert is_all_school_title("Parent Teacher conference")
    assert is_all_school_title("Parents Association meeting")


def test_community_events_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("Tech Working Group's community conversation on AI")
    assert is_all_school_title("Community conversation on screens and kids")
    assert is_all_school_title("Town Hall with the Head of School")
    assert is_all_school_title("Spring Open House for prospective families")


def test_pride_march_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("NYC Pride March with ECFS")
    assert is_all_school_title("Pride March 2026")


def test_registration_and_enrichment_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("Fall Registration Live")
    assert is_all_school_title("Fall Registration Live and After school enrichment fair at Ethical Culture")
    assert is_all_school_title("Spring registration opens Monday")
    assert is_all_school_title("After-school programming details")


def test_library_books_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("All library books and audiobooks must be returned")
    assert is_all_school_title("Library books due Friday")


def test_field_day_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("Field Day this Friday")
    assert is_all_school_title("Spring Field Day")


def test_school_wide_caught():
    from attribution_rules import is_all_school_title
    assert is_all_school_title("School-wide announcement")
    assert is_all_school_title("schoolwide picnic")


def test_kid_specific_titles_not_caught():
    """These titles name a SPECIFIC kid event and should NOT be flipped to Family."""
    from attribution_rules import is_all_school_title
    assert not is_all_school_title("Ellis Island Field Trip")  # field trip != field day
    assert not is_all_school_title("Jack's piano lesson")
    assert not is_all_school_title("Pre-K Picnic")
    assert not is_all_school_title("5th Grade Celebration")  # grade-mismatch handles this
    assert not is_all_school_title("Friday Play Club")
    # Family Friday is a class-event name in some schools — when it
    # appears AFTER a kid-prefix it's class-specific and shouldn't match
    assert not is_all_school_title("Lyla -- Family Friday: 1C Inclusive Playground")


def test_closing_assembly_caught():
    """Verify closing assembly is caught."""
    from attribution_rules import is_all_school_title
    assert is_all_school_title("Closing Assembly")
    assert is_all_school_title("Closing Ceremony")


def test_empty_and_none():
    from attribution_rules import is_all_school_title
    assert not is_all_school_title("")
    assert not is_all_school_title(None)


# =================================================================
# is_marketing_sender
# =================================================================

def test_chuckecheese_is_marketing():
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender('"Chuck E. Cheese" <guestrelations@mg.chuckecheese.com>')
    assert is_marketing_sender('guestrelations@mg.chuckecheese.com')


def test_eventbrite_marketing_is_marketing():
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender("Eventbrite <marketing@plans.eventbrite.com>")
    assert is_marketing_sender("noreply@em.eventbrite.com")


def test_five_below_is_marketing():
    """Aug 1 punch list Fix 1 (allison.hamilton33): a Five Below promo whose
    wording didn't trip the content-keyword veto still needs to be caught by
    domain alone, matching the exact real sender that slipped through."""
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender('"Five Below" <reply@e.fivebelow.com>')
    assert is_marketing_sender("reply@e.fivebelow.com")
    assert is_marketing_sender("reply@email.fivebelow.com")


def test_school_sender_is_not_marketing():
    """News from school is NOT marketing even if subdomain is news.*"""
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("Erik Landgren at ECFS <elandgren@ecfs.org>")
    assert not is_marketing_sender("news@ecfs.org")
    assert not is_marketing_sender("news@brownstone.org")
    assert not is_marketing_sender("Dan Ruch <dan.ruch@gmail.com>")


def test_random_marketing_subdomains():
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender("noreply@marketing.example.com")
    assert is_marketing_sender("offers@promo.brand.com")
    assert is_marketing_sender("deals@deals.somesite.com")


def test_gmail_is_not_marketing():
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("Mom <somemom@gmail.com>")
    assert not is_marketing_sender("paperlesspost@paperlesspost.com")  # invite, not marketing


def test_dailynest_own_sender_is_not_marketing():
    """If a user happens to have DailyNest scanning their inbox and
    receives forwarded digests, the digest sender should NOT be
    flagged as marketing — even though dailynest.io doesn't get the
    .org/.edu exemption."""
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("DailyNest <digest@dailynest.io>")
    assert not is_marketing_sender("noreply@dailynest.io")


def test_legit_eventbrite_ticket_not_marketing():
    """Legitimate Eventbrite ticket emails come from noreply@eventbrite.com
    or eventbrite.com — only the marketing subdomains are caught."""
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("noreply@eventbrite.com")
    assert not is_marketing_sender("tickets@eventbrite.com")
    # But marketing IS caught:
    assert is_marketing_sender("Eventbrite <marketing@plans.eventbrite.com>")


def test_news_dot_school_not_marketing():
    """news.* is a marketing prefix BUT .org/.edu domains exempt so
    school newsletters pass through."""
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("news@ecfs.org")
    assert not is_marketing_sender("news.fieldston@fieldston.edu")
    assert not is_marketing_sender("news@brownstone.org")


# =================================================================
# apply_attribution_rules
# =================================================================

def test_apply_rules_reroutes_all_school_to_family():
    from attribution_rules import apply_attribution_rules
    items = [
        {'title': 'All School Shabbat Dinner', 'child': 'Bodie'},
        {'title': 'Field Day', 'child': 'Bodie'},
        {'title': 'Ellis Island Field Trip', 'child': 'Bodie'},  # NOT all-school
    ]
    rerouted, _ = apply_attribution_rules(
        items, 'event', sender_lookup=lambda it: None, children_list=[]
    )
    assert rerouted == 2
    assert items[0]['child'] == 'Family'
    assert items[1]['child'] == 'Family'
    assert items[2]['child'] == 'Bodie'  # left alone
    assert items[0].get('_routing_source') == 'all_school_title'


def test_apply_rules_marks_marketing_items():
    from attribution_rules import apply_attribution_rules
    items = [
        {'title': 'VIP Bring a Friend Day', 'child': 'Bodie',
         '_sender': 'guestrelations@mg.chuckecheese.com'},
        {'title': 'Picture Day', 'child': 'Bodie',
         '_sender': 'news@ecfs.org'},
    ]
    rerouted, marketing = apply_attribution_rules(
        items, 'event',
        sender_lookup=lambda it: it.get('_sender'),
        children_list=[],
    )
    assert marketing == 1
    assert items[0].get('_filter_reason') == 'marketing_sender'
    assert items[1].get('_filter_reason') is None


def test_apply_rules_does_not_touch_family_tagged_items():
    """When a row is already tagged Family, don't bump the rerouted counter."""
    from attribution_rules import apply_attribution_rules
    items = [
        {'title': 'All School Shabbat Dinner', 'child': 'Family'},
    ]
    rerouted, _ = apply_attribution_rules(
        items, 'event', sender_lookup=lambda it: None, children_list=[]
    )
    assert rerouted == 0  # already Family


def test_apply_rules_action_items_use_task_field():
    """Actions use 'task' not 'title'."""
    from attribution_rules import apply_attribution_rules
    items = [
        {'task': 'RSVP for All-School Shabbat', 'child': 'Bodie'},
    ]
    rerouted, _ = apply_attribution_rules(
        items, 'action', sender_lookup=lambda it: None, children_list=[]
    )
    assert rerouted == 1
    assert items[0]['child'] == 'Family'


# =================================================================
# V7 (audit 2026-05-29): bare chuckecheese.com is a REAL party-booking
# confirmation domain, not marketing. Only the marketing subdomain
# (mg.chuckecheese.com) should be suppressed. The scanner already admits
# bare chuckecheese.com; the parser must not re-hide it.
# =================================================================

def test_bare_chuckecheese_party_confirmation_is_not_marketing():
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender('"Chuck E. Cheese" <party@chuckecheese.com>') is False
    assert is_marketing_sender('party@chuckecheese.com') is False


def test_mg_chuckecheese_marketing_subdomain_still_suppressed():
    """Defense-in-depth: the marketing subdomain stays flagged via the
    'mg.' prefix even though the bare domain was removed from the list."""
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender('guestrelations@mg.chuckecheese.com') is True


# =================================================================
# V8 (audit 2026-05-29): schedule_changes must run through the all-school
# reroute. Their human text lives in the 'change' field (not title/task),
# and they should be re-attributed to Family but NEVER marketing-hidden.
# =================================================================

def test_schedule_change_all_school_reroutes_to_family():
    from attribution_rules import apply_attribution_rules
    scs = [{
        'change': 'Early dismissal at noon for all grades on the last day of school',
        'type': 'early_dismissal',
        'child': 'Jack',
        'source_sender': 'news@ecfs.org',
    }]
    rerouted, marketing = apply_attribution_rules(
        scs, 'schedule_change',
        sender_lookup=lambda it: it.get('source_sender'),
        children_list=[],
        apply_marketing=False,
    )
    assert scs[0]['child'] == 'Family'
    assert scs[0].get('_routing_source') == 'all_school_title'
    assert rerouted == 1
    assert marketing == 0  # marketing branch disabled for schedule_changes


def test_schedule_change_kid_specific_stays_on_kid():
    """A genuinely kid-specific schedule change keeps the kid pill."""
    from attribution_rules import apply_attribution_rules
    scs = [{
        'change': "Jack's class dismisses early at 1pm for a dentist assembly",
        'type': 'early_dismissal',
        'child': 'Jack',
        'source_sender': 'teacher@ecfs.org',
    }]
    rerouted, _ = apply_attribution_rules(
        scs, 'schedule_change',
        sender_lookup=lambda it: it.get('source_sender'),
        children_list=[], apply_marketing=False,
    )
    assert scs[0]['child'] == 'Jack'
    assert rerouted == 0


# B-33 — camp booking platforms must not be treated as marketing
def test_camp_platform_subdomains_not_marketing():
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("confirmations@email.iclasspro.com")
    assert not is_marketing_sender("noreply@mail.campspot.com")
    assert not is_marketing_sender("info@news.ultracamp.com")
    assert not is_marketing_sender("camp@members.campminder.com")
    assert not is_marketing_sender("noreply@campbrain.com")


def test_non_camp_marketing_subdomains_still_flagged():
    from attribution_rules import is_marketing_sender
    assert is_marketing_sender("noreply@marketing.example.com")
    assert is_marketing_sender("guestrelations@mg.chuckecheese.com")
    assert is_marketing_sender("deals@deals.somesite.com")


def test_school_domains_still_exempt_after_camp_change():
    from attribution_rules import is_marketing_sender
    assert not is_marketing_sender("news@ecfs.org")
    assert not is_marketing_sender("Mom <mom@gmail.com>")


def test_camp_platforms_auto_include_at_tier_2_5():
    from sender_utils import ACTIVITY_PLATFORM_DOMAINS
    for d in ("campspot.com", "ultracamp.com", "campminder.com",
              "campbrain.com", "campdoc.com", "iclasspro.com"):
        assert d in ACTIVITY_PLATFORM_DOMAINS


# B-41 — camp -> kid attribution + friendly camp-milestone titles
def test_match_camp_kid_routes_to_the_one_kid():
    from attribution_rules import match_camp_kid
    kids = [{'name': 'Addie', 'camp': 'Camp Vega'}, {'name': 'Theo', 'camp': 'ECFS Day Camp'}]
    assert match_camp_kid(kids, sender='noreply@campvega.com', subject='Packing', body='Dear Vega Families') == 'Addie'

def test_match_camp_kid_comma_list():
    from attribution_rules import match_camp_kid
    kids = [{'name': 'Leo', 'camp': "Steve & Kate's, Asphalt Green"}]
    assert match_camp_kid(kids, sender='info@asphaltgreen.org', subject='Week 4', body='') == 'Leo'

def test_match_camp_kid_multi_kid_names_both():
    # Both kids attend the same camp + the email is non-specific -> NAME both
    # (comma -> side-by-side pills), not the vaguer "Family". Convention: name
    # the kids you know; Family only for whole-household / unsure.
    from attribution_rules import match_camp_kid
    kids = [{'name': 'A', 'camp': 'Camp Vega'}, {'name': 'B', 'camp': 'Camp Vega'}]
    assert match_camp_kid(kids, sender='x@campvega.com', subject='', body='Camp Vega') == 'A,B'

def test_match_camp_kid_no_camp_set():
    from attribution_rules import match_camp_kid
    assert match_camp_kid([{'name': 'A', 'camp': None}], sender='x@campvega.com') is None

def test_camp_milestone_titles():
    from attribution_rules import camp_milestone_title
    assert camp_milestone_title('Opening Day', 'Camp Vega') == 'First Day of Camp Vega'
    assert camp_milestone_title('Camp Ends', 'Camp Vega') == 'Last Day of Camp Vega'
    assert camp_milestone_title('Visiting Day', 'Camp Vega') == 'Camp Vega Visiting Day'
    assert camp_milestone_title('Phone Call Reservation System opens', 'Camp Vega') == 'Reserve Phone Calls, Camp Vega'
    assert camp_milestone_title('Opening Day', '') == 'Opening Day'        # no camp -> unchanged


def test_camp_milestone_titles_special_days_qualified():
    # B2 (2026-06-18): theme/water/spirit/color-war days lead with the PROGRAM
    # name, never bare. No em-dash (house rule). Mirrors "{camp} Visiting Day".
    from attribution_rules import camp_milestone_title
    assert camp_milestone_title('Theme Day', 'Camp Ramapo') == 'Camp Ramapo Theme Day'
    assert camp_milestone_title('Water Day', 'Camp Ramapo') == 'Camp Ramapo Water Day'
    assert camp_milestone_title('Spirit Day', 'Camp Ramapo') == 'Camp Ramapo Spirit Day'
    assert camp_milestone_title('Color War', 'Camp Vega') == 'Camp Vega Color War'
    # already names the camp -> left as-is (no double-prefix)
    assert camp_milestone_title('Camp Ramapo Theme Day: Green Out', 'Camp Ramapo') \
        == 'Camp Ramapo Theme Day: Green Out'
    # never an em-dash
    assert '—' not in camp_milestone_title('Theme Day', 'Camp Ramapo')


def test_match_camp_kids_returns_the_set():
    from attribution_rules import match_camp_kids
    kids = [{'name': 'Jack', 'camp': 'Camp Vega'}, {'name': 'Lucie', 'camp': 'Camp Vega'},
            {'name': 'Maya', 'camp': 'Other Camp'}]
    got = match_camp_kids(kids, sender='x@campvega.com', subject='', body='Camp Vega theme day')
    assert got == ['Jack', 'Lucie']        # the matched SET, Maya excluded
    assert match_camp_kids([{'name': 'A', 'camp': None}], sender='x@campvega.com') == []


def test_shared_camp_overrides_overspecific_tag():
    # The roulette killer: a GENERIC shared-camp item the parser over-tagged to
    # ONE kid is relabeled with the full shared set for consistency.
    from attribution_rules import apply_camp_routing
    kids = [{'name': 'Jack', 'camp': 'Camp Vega'}, {'name': 'Lucie', 'camp': 'Camp Vega'}]
    items = [{'title': 'Theme Day', 'date': '2026-07-15', 'child_name': 'Jack',
              'source_sender': 'noreply@campvega.com', 'source_subject': 'Week 3'}]
    apply_camp_routing(items, kids)
    assert items[0]['child_name'] == 'Jack,Lucie'              # consistent
    assert items[0]['title'] == 'Camp Vega Theme Day'         # qualified


def test_shared_camp_preserves_genuinely_specific_item():
    # An item that distinctively NAMES one kid is NOT clobbered.
    from attribution_rules import apply_camp_routing
    kids = [{'name': 'Jack', 'camp': 'Camp Vega'}, {'name': 'Lucie', 'camp': 'Camp Vega'}]
    items = [{'title': "Jack's session ends", 'date': '2026-07-30', 'child_name': 'Jack',
              'source_sender': 'noreply@campvega.com', 'source_subject': 'Week 5'}]
    apply_camp_routing(items, kids)
    assert items[0]['child_name'] == 'Jack'                   # kept, not relabeled


def test_shared_camp_corrects_wrong_specific_tag():
    # Item names Lucie but the parser tagged Jack -> corrected to the named kid.
    from attribution_rules import apply_camp_routing
    kids = [{'name': 'Jack', 'camp': 'Camp Vega'}, {'name': 'Lucie', 'camp': 'Camp Vega'}]
    items = [{'title': "Lucie's water day", 'date': '2026-07-22', 'child_name': 'Jack',
              'source_sender': 'noreply@campvega.com', 'source_subject': 'Week 4'}]
    apply_camp_routing(items, kids)
    assert items[0]['child_name'] == 'Lucie'


def test_apply_camp_routing_routes_and_titles():
    from attribution_rules import apply_camp_routing
    kids = [{'name': 'Addie', 'camp': 'Camp Vega'}]
    items = [
        {'title': 'Opening Day', 'date': '2026-06-27', 'child_name': 'Family',
         'source_sender': 'noreply@campvega.com', 'source_subject': 'Parent Guide'},
        {'title': 'Visiting Day', 'date': '2026-07-24', 'child_name': '',
         'source_sender': 'noreply@campvega.com', 'source_subject': 'Parent Guide'},
    ]
    assert apply_camp_routing(items, kids) == 2
    assert items[0]['child_name'] == 'Addie' and items[0]['title'] == 'First Day of Camp Vega'
    assert items[1]['child_name'] == 'Addie' and items[1]['title'] == 'Camp Vega Visiting Day'

def test_apply_camp_routing_skips_unrelated():
    from attribution_rules import apply_camp_routing
    items = [{'title': 'Soccer practice', 'child_name': 'Family',
              'source_sender': 'coach@soccerclub.com', 'source_subject': 'Practice'}]
    assert apply_camp_routing(items, [{'name': 'Addie', 'camp': 'Camp Vega'}]) == 0
    assert items[0]['child_name'] == 'Family'

def test_apply_camp_routing_multi_kid_names_both():
    # Both kids at the camp -> the shared camp item is named with BOTH kids
    # (renders as two pills) and given the camp-milestone title.
    from attribution_rules import apply_camp_routing
    kids = [{'name': 'Addie', 'camp': 'Camp Vega'}, {'name': 'Theo', 'camp': 'Camp Vega'}]
    items = [{'title': 'Opening Day', 'child_name': 'Family',
              'source_sender': 'x@campvega.com', 'source_subject': ''}]
    assert apply_camp_routing(items, kids) == 1
    assert items[0]['child_name'] == 'Addie,Theo'
    assert items[0]['title'] == 'First Day of Camp Vega'
