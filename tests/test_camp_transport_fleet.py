"""Safe fleet ramp of the camp-transportation backstop (2026-06-07).

Blair's "Ramapo bus pickup begins" was dated June 8 (camp starts June 29). The
backstop fixes it by anchoring to the camp's first day — but ramping it fleet-wide
needs two safety changes the senior review required:
  - NARROW DROP: only drop the parser's HALLUCINATED same-email event (date not in
    the body), never a legit dated line (orientation/deadline) in a combined email.
  - AUTHORITATIVE-ONLY anchors on the fleet path: only date a bus to a verified
    _KNOWN_CAMP_FIRST_DAY anchor, not an arbitrary extracted opener (avoids a
    later-session kid getting Week-1's date).
"""
from claude_parser import recover_camp_transportation_events, _build_camp_anchors


RAMAPO_BODY = ("Your Bus #11 pickup is 8:15am at 79th St. & Columbus. "
               "Mini-Day #1 applies. See you soon!")


def _email(body, subject="Transportation Information", sender="office@ramapocamp.com", gid="g1"):
    return {'id': gid, 'subject': subject, 'sender': sender, 'body': body}


def _anchors_known():
    # authoritative Ramapo anchor (source='known')
    return _build_camp_anchors(None, [])


def test_known_camp_anchors_carry_source_known():
    a = _anchors_known().get('ramapocamp.com')
    assert a and a['date'] == '2026-06-29' and a.get('source') == 'known'


def test_narrowed_drop_keeps_a_body_corroborated_event():
    # Combined email: a hallucinated bus event (June 8, NOT in body) + a legit
    # orientation dated June 24 (IS in the body). Only the hallucination drops.
    body = RAMAPO_BODY + " Parent orientation is June 24 at 7pm."
    all_results = {'events': [
        {'title': 'Ramapo bus pickup begins', 'date': '2026-06-08',
         'source_email_id': 'g1', 'source_sender': 'office@ramapocamp.com'},
        {'title': 'Parent Orientation', 'date': '2026-06-24',
         'source_email_id': 'g1', 'source_sender': 'office@ramapocamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email(body)],
        known_children=[{'name': 'Reid', 'camp': 'Ramapo Country Day Camp'}],
        camp_anchors=_anchors_known())
    titles = {(e['title'], (e.get('date') or '')[:10]) for e in all_results['events']}
    assert ('Parent Orientation', '2026-06-24') in titles          # legit kept
    assert ('Ramapo bus pickup begins', '2026-06-08') not in titles  # hallucination dropped
    assert any('bus' in t.lower() and d == '2026-06-29' for t, d in titles)  # anchored reminder


def test_fleet_authoritative_only_does_not_synthesize_for_unknown_camp_opener():
    # A non-known camp with only an EXTRACTED opener anchor must NOT synthesize a
    # dated bus reminder on the fleet path (authoritative_only=True) — an arbitrary
    # opener could mis-date it.
    anchors = {'unknowncamp.com': {'date': '2026-07-01', 'source': 'opener'}}
    all_results = {'events': [
        {'title': 'bus pickup begins', 'date': '2026-06-08',
         'source_email_id': 'g2', 'source_sender': 'info@unknowncamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email("Bus #3 pickup 8:00am.", sender="info@unknowncamp.com", gid="g2")],
        known_children=[{'name': 'Kid', 'camp': 'Unknown Camp'}],
        camp_anchors=anchors, authoritative_only=True)
    # no synthesized camp_transportation reminder (we don't trust the opener date)
    assert all(e.get('_recovered_from') != 'camp_transportation'
               for e in all_results['events'])


def test_fleet_unknown_camp_strips_fabricated_date_not_left_wrong():
    """Part 2 (structural): when we can't anchor a bus to a VERIFIED first day, we
    must never leave the parser's HALLUCINATED date on the same-email event. The
    transport email has no calendar date, so June 8 here is fabricated — strip it
    to undated ('Date to confirm') rather than showing the wrong day."""
    anchors = {'unknowncamp.com': {'date': '2026-07-01', 'source': 'opener'}}
    all_results = {'events': [
        {'title': 'bus pickup begins', 'date': '2026-06-08',
         'source_email_id': 'g2', 'source_sender': 'info@unknowncamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email("Bus #3 pickup 8:00am.", sender="info@unknowncamp.com", gid="g2")],
        known_children=[{'name': 'Kid', 'camp': 'Unknown Camp'}],
        camp_anchors=anchors, authoritative_only=True)
    ev = next(e for e in all_results['events'] if e['title'] == 'bus pickup begins')
    assert (ev.get('date') or '') == ''          # fabricated date removed
    assert ev.get('_date_stripped') is True        # renders in "Date to confirm"
    assert ev.get('all_day') is True


def test_no_anchor_at_all_strips_fabricated_date():
    """Even with NO anchor for the camp's domain (nothing known, no opener), a
    detected transport email's fabricated same-email date is stripped — never
    shown wrong. (A bare known-camp anchor is always present, so use a domain with
    none.)"""
    anchors = {'someothercamp.com': {'date': '2026-07-01', 'source': 'known'}}
    all_results = {'events': [
        {'title': 'Sunshine bus pickup', 'date': '2026-06-10',
         'source_email_id': 'g7', 'source_sender': 'hi@sunshinecamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email("Bus #2 pickup 9:00am.", sender="hi@sunshinecamp.com", gid="g7")],
        known_children=[{'name': 'Kid', 'camp': 'Sunshine Camp'}],
        camp_anchors=anchors, authoritative_only=True)
    ev = next(e for e in all_results['events'] if e['title'] == 'Sunshine bus pickup')
    assert (ev.get('date') or '') == ''
    assert ev.get('_date_stripped') is True


def test_strip_preserves_body_corroborated_date():
    """The strip must NOT touch a same-email event whose date is genuinely in the
    body (a real orientation/deadline line) — only fabricated dates are removed."""
    body = "Bus #4 pickup 8:30am. Parent orientation is June 24 at 7pm."
    anchors = {'someothercamp.com': {'date': '2026-07-01', 'source': 'known'}}
    all_results = {'events': [
        {'title': 'Maple bus pickup', 'date': '2026-06-10',
         'source_email_id': 'g8', 'source_sender': 'hi@maplecamp.com'},
        {'title': 'Parent Orientation', 'date': '2026-06-24',
         'source_email_id': 'g8', 'source_sender': 'hi@maplecamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email(body, sender="hi@maplecamp.com", gid="g8")],
        known_children=[{'name': 'Kid', 'camp': 'Maple Camp'}],
        camp_anchors=anchors, authoritative_only=True)
    bus = next(e for e in all_results['events'] if e['title'] == 'Maple bus pickup')
    orient = next(e for e in all_results['events'] if e['title'] == 'Parent Orientation')
    assert (bus.get('date') or '') == ''                 # fabricated -> stripped
    assert orient.get('date') == '2026-06-24'            # corroborated -> kept
    assert not orient.get('_date_stripped')


def test_fleet_known_camp_still_synthesizes_correct_date():
    """Regression: a VERIFIED known camp (Ramapo) still synthesizes the correctly
    dated bus reminder on the fleet path — the strip path must not shadow it."""
    all_results = {'events': [
        {'title': 'Ramapo bus pickup begins', 'date': '2026-06-08',
         'source_email_id': 'g9', 'source_sender': 'office@ramapocamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email(RAMAPO_BODY, sender="office@ramapocamp.com", gid="g9")],
        known_children=[{'name': 'Reid', 'camp': 'Ramapo Country Day Camp'}],
        camp_anchors=_anchors_known(), authoritative_only=True)
    titles = {(e['title'], (e.get('date') or '')[:10]) for e in all_results['events']}
    assert any('bus' in t.lower() and d == '2026-06-29' for t, d in titles)
    assert ('Ramapo bus pickup begins', '2026-06-08') not in titles
