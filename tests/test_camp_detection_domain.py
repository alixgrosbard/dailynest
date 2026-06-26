"""Camp must be picked up even from a custom .com domain (office@ramapocamp.com)
— the original regex's leading \b failed to match 'camp' as a domain suffix.
'campaign'/'campus' must stay excluded."""
import link_fetcher

def test_camp_domains_detected():
    for s in ['office@ramapocamp.com', 'info@campvega.com', 'x@brooklyncamp.org',
              'hello@campminder.com']:
        assert link_fetcher._looks_like_camp(s, '', ''), s

def test_non_camp_domains_excluded():
    for s in ['team@campaign-monitor.com', 'alerts@campus.edu', 'news@ecfs.org',
              'deals@amazon.com']:
        assert not link_fetcher._looks_like_camp(s, '', ''), s

def test_camp_language_in_subject_detected():
    assert link_fetcher._looks_like_camp('office@somecamp.org', '2026 Parent Guide', '')
    assert link_fetcher._looks_like_camp('x@y.com', 'Bunk Assignment + Session Dates', '')

def test_camp_in_display_name_detected():
    # Spring Lake fix (2026-06-26): camp-token-free domain (sldc.com) but the
    # display name announces a camp -> must be recognized from the full sender.
    assert link_fetcher._looks_like_camp(
        'Spring Lake Day Camp <friends@sldc.com>', 'Hello', '')
    assert link_fetcher._looks_like_camp(
        'Awosting Sleepaway Camp <info@awosting.com>', '', '')

def test_display_name_campaign_campus_not_tripped():
    # the display-name match must keep excluding campaign/campus.
    assert not link_fetcher._looks_like_camp(
        'Campaign Monitor <news@cmail.com>', '', '')
    assert not link_fetcher._looks_like_camp(
        'Campus Bookstore <store@university.edu>', '', '')
