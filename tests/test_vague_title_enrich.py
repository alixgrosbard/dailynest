"""Enrich a bare generic event title ("Class", "Camp") from its source subject,
ENRICH-ONLY (never drops, never touches a well-formed title). Spot-check:
allison's "Class"/"Class - June" and jpkafenbaum's "Camp"."""
from digest_sender import DigestSender


def _ds():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def test_enriches_bare_class_from_subject():
    ev = {'title': 'Class - June',
          'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm"}
    assert _ds()._v2_enrich_generic_title(ev) == 'Multi Sport (3-4yo)'


def test_enriches_bare_camp_from_subject():
    ev = {'title': 'Camp', 'source_subject': 'MDH Summer Camp 26'}
    assert _ds()._v2_enrich_generic_title(ev) == 'MDH Summer Camp 26'


def test_keeps_camp_when_no_usable_subject():
    assert _ds()._v2_enrich_generic_title({'title': 'Camp', 'source_subject': ''}) == 'Camp'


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
