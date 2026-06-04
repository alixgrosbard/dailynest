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
