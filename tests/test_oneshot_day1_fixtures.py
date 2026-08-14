"""Day-1 fixture: conservation P1 drops Lauren's Berkeley FAQ dump."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from tests.oneshot_day1_score import (
    FIXTURE_DIR, parse_shadow_rows, score_rows, load_store,
    net_injected_titles, drop_net_past_horizon,
)


def test_alix_useful_digest_is_homework_then_kids_programs():
    """Founder bar 2026-08-14: her real digest is 6 to-dos, then camp/school."""
    text = (FIXTURE_DIR / 'alix_old_engine.txt').read_text(encoding='utf-8')
    assert text.index('Reply to Shana') < text.index('COMING UP')
    for needle in (
        'Reply to Shana',
        'Registration FAQs.pdf',
        'Grow With Beck',
        'Ramapo Country Day Camp Early Enrollment',
        'New York Empire Baseball',
        'Elliston Pediatrics',
        'Twinkle Toes',
        'Family Funday',
    ):
        assert needle in text


def test_lauren_sept30_faqs_are_old_store_rows_not_fresh_mint():
    store = load_store('lauren_store_events.json')
    faqs = [e for e in store if e['start_time'] == '2026-09-30']
    assert len(faqs) == 12
    assert all(e['created_at'].startswith('2026-06-08') for e in faqs)
    assert any('Add-On activity is only selected once' in e['title'] for e in faqs)
    assert any('swimming and archery' in e['title'].lower() for e in faqs)


def test_lauren_unbounded_net_past_remember_cap_is_the_dump():
    store = load_store('lauren_store_events.json')
    assert len(store) == 72
    net = net_injected_titles(store, remember_cap=40)
    assert len(net) == 32
    net_titles = ' '.join(e['title'] for e in net)
    assert 'Add-On activity is only selected once' in net_titles
    assert 'Gabriel Iglesias' in net_titles


def test_p1_conserve_injects_no_stored_events():
    store = load_store('lauren_store_events.json')
    open_events = [{'title': e['title'], 'start_time': e['start_time'],
                    'child_name': 'Family'} for e in store]
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[],
        open_events=open_events,
        as_of='2026-08-14',
    )
    assert out['events'] == []
    assert out['_conserved'] == []


def test_p1_drops_berkeley_from_this_morning_shadow_text():
    shadow = (FIXTURE_DIR / 'lauren_shadow.txt').read_text(encoding='utf-8')
    store = load_store('lauren_store_events.json')
    before = score_rows(parse_shadow_rows(shadow))
    # Honest P1: drop the rows the unbounded net pasted after Remember's cap.
    far = net_injected_titles(store, remember_cap=40)
    after_text = drop_net_past_horizon(shadow, far)
    after = score_rows(parse_shadow_rows(after_text))
    assert before['berkeley_faq'] >= 10
    assert after['berkeley_faq'] == 0
    assert after['instruction_row'] < before['instruction_row']
    assert after['adult_content'] < before['adult_content']
    # Conservation must not invent a missing-item count; we cannot
    # gold-set the Gmail window. The counter stays 0 either side.
    assert after['missing_real_item'] == before['missing_real_item'] == 0


def test_jordan_store_fits_remember_so_net_added_few_events():
    store = load_store('jordan_store_events.json')
    assert len(store) == 22
    net = net_injected_titles(store, remember_cap=40)
    assert net == []


def test_conserve_open_items_replays_lauren_store():
    store = load_store('lauren_store_events.json')
    open_events = [{'title': e['title'], 'start_time': e['start_time'],
                    'child_name': 'Family'} for e in store]
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[],
        open_events=open_events,
        as_of='2026-08-14',
    )
    assert out['events'] == []
    assert not any('Add-On' in (e.get('title') or '') for e in out['events'])
