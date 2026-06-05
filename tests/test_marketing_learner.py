"""Learned marketing-sender candidate computation. The 'smarter than a hand list'
core: aggregate per-sender stats across the base, apply the enrolled-program
INTERLOCK, then a cheap candidate pre-filter. Pure + unit-testable."""
from marketing_learner import compute_marketing_candidates


def _stat(domain, **kw):
    base = dict(domain=domain, family_events=0, named_kid_events=0, user_count=1,
                has_school_binding=False, has_enrolled_tie=False,
                skip_user_count=0, dismiss_count=0, max_events_per_email=1)
    base.update(kw)
    return base


def _domains(cands):
    return {c['domain'] for c in cands}


def test_venue_with_family_only_and_skip_is_candidate():
    # NYBG-style: all Family, classified skip by a couple users.
    stats = [_stat('nybg.org', family_events=10, user_count=1, skip_user_count=2)]
    assert _domains(compute_marketing_candidates(stats)) == {'nybg.org'}


def test_multi_listing_corroborator_is_candidate():
    # Museum blast: many events from one email, no other corroborator needed.
    stats = [_stat('cmom.org', family_events=4, max_events_per_email=4)]
    assert 'cmom.org' in _domains(compute_marketing_candidates(stats))


def test_interlock_excludes_named_kid_sender():
    # membershiptoolkit (PS 267): has named-kid events -> NEVER a candidate.
    stats = [_stat('membershiptoolkit.com', family_events=25, named_kid_events=3,
                   skip_user_count=5, max_events_per_email=5)]
    assert compute_marketing_candidates(stats) == []


def test_interlock_excludes_school_binding():
    stats = [_stat('parentsquare.com', family_events=7, has_school_binding=True,
                   skip_user_count=3)]
    assert compute_marketing_candidates(stats) == []


def test_interlock_excludes_enrolled_tie_guggenheim():
    # Guggenheim runs a day camp a kid is enrolled in -> excluded.
    stats = [_stat('emails.guggenheim.org', family_events=6, has_enrolled_tie=True,
                   max_events_per_email=6)]
    assert compute_marketing_candidates(stats) == []


def test_family_only_but_no_corroborator_is_not_candidate():
    # All Family, but nothing says it's noise (no skip, no dismiss, single events).
    stats = [_stat('someorg.org', family_events=5)]
    assert compute_marketing_candidates(stats) == []


def test_below_min_family_not_candidate():
    stats = [_stat('tiny.org', family_events=1, skip_user_count=2)]
    assert compute_marketing_candidates(stats) == []


def test_already_listed_or_cleared_excluded():
    stats = [_stat('brooklynkids.org', family_events=9, skip_user_count=3)]
    assert compute_marketing_candidates(
        stats, already_listed={'brooklynkids.org'}) == []
    stats2 = [_stat('x.org', family_events=9, skip_user_count=3)]
    assert compute_marketing_candidates(
        stats2, cleared={'x.org'}) == []


def test_camp_platform_root_excluded():
    # iclasspro etc. carry real enrolled-camp content.
    stats = [_stat('ses.iclasspro.com', family_events=9, skip_user_count=3)]
    assert compute_marketing_candidates(stats) == []


def test_dismiss_signal_is_a_corroborator():
    stats = [_stat('blast.org', family_events=4, dismiss_count=2)]
    assert 'blast.org' in _domains(compute_marketing_candidates(stats))
