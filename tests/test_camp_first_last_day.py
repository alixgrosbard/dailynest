"""Deterministic first/last-day extraction from a camp guide (2026-06-07).

"First Day of Camp" / "Last Day of Camp" have NO distinctive title tokens, so the
LLM pairing guard can't validate them — and the sampler swapped them (First Day
stamped on Aug 21, the real last day). This reads each milestone with its date
bound to the SAME source line, so a swap is impossible. If a line has no parseable
date, nothing is emitted (never a guess).
"""
from claude_parser import _extract_camp_first_last_day


GUIDE = (
    "Important Dates:\n"
    "New Camper Orientation-Parents Only-Saturday, June 20 (9:00am-9:45am)\n"
    "Bus Dry Run-Saturday, June 27 (10:15-12:45)\n"
    "First Day of Camp-Monday, June 29th\n"
    "Last Day of Camp-Friday, August 21st\n"
    "July 4th Holiday (Friday, July 3rd)-Closed\n"
)


def test_first_and_last_day_bound_to_their_own_lines():
    out = _extract_camp_first_last_day(GUIDE, year=2026)
    by_title = {o['title'].lower(): o['date'] for o in out}
    assert by_title.get('first day of camp') == '2026-06-29'
    assert by_title.get('last day of camp') == '2026-08-21'


def test_no_emit_when_no_parseable_date_on_line():
    # A first-day line with no month/day -> emit nothing (never guess).
    out = _extract_camp_first_last_day("First Day of Camp - TBD, check back soon\n", year=2026)
    assert out == []


def test_handles_only_first_day_present():
    out = _extract_camp_first_last_day("First Day of Camp: Monday, June 29\n", year=2026)
    assert len(out) == 1 and out[0]['date'] == '2026-06-29'


def test_both_milestones_on_one_line():
    out = _extract_camp_first_last_day(
        "Week 1 first day of camp June 29 last day of camp August 1\n", year=2026)
    by = {o['which']: o['date'] for o in out}
    assert by == {'first': '2026-06-29', 'last': '2026-08-01'}


def test_empty_content():
    assert _extract_camp_first_last_day('', year=2026) == []


def test_recovery_fixes_swapped_first_last_day_end_to_end(monkeypatch):
    """Allison's case: a camp .docx where the sampler put 'First Day of Camp' on
    Aug 21 (the real last day). A (docx routing) + B (line-bound first/last) must
    replace it with First=June 29 and add Last=Aug 21."""
    import claude_parser as cp
    monkeypatch.setattr(cp, '_focused_guide_extract', lambda *a, **k: [])
    all_results = {'events': [
        {'title': 'First Day of Camp', 'date': '2026-08-21', 'source_email_id': 'g1'},
    ]}
    emails = [{
        'id': 'g1',
        'sender': 'Barbara Marder <marderbarbara@gmail.com>',
        'subject': 'Things to Know About Camp',
        'body': ('Hi once again!\n\n--- DOCX ATTACHMENT ---\n\nImportant Dates:\n'
                 'First Day of Camp-Monday, June 29th\n'
                 'Last Day of Camp-Friday, August 21st\n'),
    }]
    cp.recover_camp_guide_events(all_results, emails, client=object())
    pairs = {(e['title'].lower(), (e.get('date') or '')[:10]) for e in all_results['events']}
    assert ('first day of camp', '2026-06-29') in pairs   # corrected
    assert ('last day of camp', '2026-08-21') in pairs    # recovered
    assert ('first day of camp', '2026-08-21') not in pairs  # the swap is gone


def test_asymmetric_does_not_drop_the_unparseable_side(monkeypatch):
    """Guide yields only a parseable FIRST day; the LLM's real LAST-day event must
    NOT be silently deleted (the reviewer's blocker)."""
    import claude_parser as cp
    monkeypatch.setattr(cp, '_focused_guide_extract', lambda *a, **k: [])
    all_results = {'events': [
        {'title': 'First Day of Camp', 'date': '2026-08-21', 'source_email_id': 'g1'},
        {'title': 'Last Day of Camp', 'date': '2026-08-21', 'source_email_id': 'g1'},
    ]}
    emails = [{
        'id': 'g1', 'sender': 'Barbara Marder <marderbarbara@gmail.com>',
        'subject': 'Things to Know About Camp',
        # only the FIRST-day line carries a parseable date; last day is vague
        'body': ('--- DOCX ATTACHMENT ---\nFirst Day of Camp-Monday, June 29th\n'
                 'Last day of camp - see the week grid\n'),
    }]
    cp.recover_camp_guide_events(all_results, emails, client=object())
    titles = [(e['title'].lower(), (e.get('date') or '')[:10]) for e in all_results['events']]
    assert ('first day of camp', '2026-06-29') in titles   # corrected
    assert any(t == 'last day of camp' for t, _ in titles)  # NOT dropped
