"""Imminence override (recital fix): an IMMINENT (today/tomorrow) dismissed
event resurfaces when it's a milestone or a registered activity — an old
dismiss must not bury Lucie's recital tomorrow. Un-hide only (can add a row,
never drop one)."""
import uuid

from canonical_assembly import should_resurface_dismissed
from digest_sender import DigestSender


def test_milestone_resurfaces():
    assert should_resurface_dismissed(
        {'title': 'Dance with Miss Rachel Adventures in Wonderland recital',
         'memory_type': 'milestone'}, [])


def test_registered_activity_keyword_resurfaces():
    assert should_resurface_dismissed(
        {'title': 'Ballet class showcase', 'memory_type': 'durable'},
        ['Ballet', 'soccer'])


def test_non_milestone_non_activity_does_not_resurface():
    assert not should_resurface_dismissed(
        {'title': 'Pizza Friday', 'memory_type': 'durable'}, ['ballet'])


def test_resurface_flag_renders_in_subtitle():
    html = DigestSender._v2_why_subtitle({'_resurfaced_dismissed': True})
    assert 'hidden this' in html.lower()
    # absent flag + no why -> byte-identical empty (no behavior change for others)
    assert DigestSender._v2_why_subtitle({}) == ''
    # flag + grounded why -> both render
    both = DigestSender._v2_why_subtitle(
        {'_resurfaced_dismissed': True, '_why': 'Starts 11:00 AM.'})
    assert 'hidden this' in both.lower() and 'Starts 11:00 AM.' in both


def test_get_imminent_dismissed_events(temp_db):
    uid = temp_db.create_user('rec@x.com', 'g-rec', 'Rec')
    dead = str(uuid.uuid4())
    live = str(uuid.uuid4())
    far = str(uuid.uuid4())
    temp_db.add_pending_event(dead, 'Recital', '2026-05-31 11:00', user_id=uid,
                              child_name='Lucie', memory_type='milestone')
    temp_db.add_pending_event(live, 'Live Event', '2026-05-31', user_id=uid,
                              child_name='Lucie')
    temp_db.add_pending_event(far, 'Far Recital', '2026-07-01', user_id=uid,
                              child_name='Lucie', memory_type='milestone')
    temp_db.dismiss_event(uid, dead)
    temp_db.dismiss_event(uid, far)
    rows = temp_db.get_imminent_dismissed_events(uid, '2026-05-30', '2026-05-31')
    titles = [r['title'] for r in rows]
    assert 'Recital' in titles          # dismissed + in window -> candidate
    assert 'Live Event' not in titles   # in window but NOT dismissed
    assert 'Far Recital' not in titles  # dismissed but out of window
