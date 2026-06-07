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


def test_fleet_authoritative_only_skips_unknown_camp_opener_anchor():
    # A non-known camp with only an EXTRACTED opener anchor must NOT date a bus on
    # the fleet path (authoritative_only=True) — avoids new wrong dates.
    anchors = {'unknowncamp.com': {'date': '2026-07-01', 'source': 'opener'}}
    all_results = {'events': [
        {'title': 'bus pickup begins', 'date': '2026-06-08',
         'source_email_id': 'g2', 'source_sender': 'info@unknowncamp.com'},
    ]}
    recover_camp_transportation_events(
        all_results, [_email("Bus #3 pickup 8:00am.", sender="info@unknowncamp.com", gid="g2")],
        known_children=[{'name': 'Kid', 'camp': 'Unknown Camp'}],
        camp_anchors=anchors, authoritative_only=True)
    # nothing anchored; the original (wrong) event is left untouched (not made worse)
    assert all(e.get('_recovered_from') != 'camp_transportation'
               for e in all_results['events'])
