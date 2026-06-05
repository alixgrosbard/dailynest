"""Enrich a bare generic event title ("Class", "Camp") with NUANCE: prefer what
we know about the kid (their registered camp), use the subject only when it's
genuinely descriptive, else keep the plain title. ENRICH-ONLY (never drops,
never touches a well-formed title). Spot-check: allison's "Class"/"Class - June"
and jpkafenbaum's "Camp"."""
from digest_sender import DigestSender


def _ds():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def test_camp_uses_registered_camp_when_known():
    ds = _ds()
    ds._kid_camp_cache = {'daniel': 'Hampton Country Day Camp'}
    ev = {'title': 'Camp', 'child': 'Daniel', 'source_subject': 'MDH Summer Camp 26'}
    assert ds._v2_enrich_generic_title(ev) == 'Hampton Country Day Camp'


def test_keeps_camp_when_no_registered_camp_and_weak_subject():
    ds = _ds()
    ds._kid_camp_cache = {}
    # No registered camp + a thin subject (one real word) -> keep the plain title
    # rather than force a misleading one.
    ev = {'title': 'Camp', 'child': 'Family', 'source_subject': 'MDH 26 Update'}
    assert ds._v2_enrich_generic_title(ev) == 'Camp'


def test_enriches_bare_class_from_descriptive_subject():
    ev = {'title': 'Class - June',
          'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm"}
    assert _ds()._v2_enrich_generic_title(ev) == 'Multi Sport (3-4yo)'


def test_does_not_touch_wellformed_titles():
    for t in ('Picture Day', 'Recital', 'Field Day', 'Spring Concert'):
        ev = {'title': t, 'source_subject': 'Weekly Newsletter - Fri'}
        assert _ds()._v2_enrich_generic_title(ev) == t


def test_keeps_when_subject_has_no_clean_phrase():
    ev = {'title': 'Class', 'source_subject': 'Reminder - Fri 1:00pm'}
    assert _ds()._v2_enrich_generic_title(ev) == 'Class'


def test_integration_collapsed_row_gets_enriched():
    events = [
        {'title': 'Class', 'child': 'Family', 'date': '2026-06-12 13:00',
         'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm"},
        {'title': 'Class - June', 'child': 'Chloe', 'date': '2026-06-12 13:00',
         'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm"},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 1
    assert out[0]['title'] == 'Multi Sport (3-4yo)'
