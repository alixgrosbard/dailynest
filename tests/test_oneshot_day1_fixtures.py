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


def test_alix_7am_html_is_the_format_bar():
    """Alix 2026-08-14 7am scheduled digest (Resend fe79e8ed). ~80% excellent.

    Score 2.0 against this HTML, never the plaintext MIME
    (`alix_old_engine.txt` lists to-dos first; the email she reads does not).
    """
    html = (FIXTURE_DIR / 'alix_7am.html').read_text(encoding='utf-8')
    later = html.find('>Later<')
    todo = html.lower().find('>to do')
    assert later != -1 and todo != -1 and later < todo
    shana = html.find('Reply to Shana')
    faq = html.find('Registration FAQs.pdf')
    funday = html.find("Family Funday")
    assert later < funday < shana < todo
    assert todo < faq
    # Dated homework sits on the calendar as an action row with + Calendar.
    shana_block = html[shana:todo]
    assert 'kind=action' in shana_block
    assert '+ Calendar' in shana_block
    # Undated standing tasks: Open / Did it, no date eyebrow.
    todo_block = html[todo:]
    assert 'Grow With Beck' in todo_block
    assert 'Elliston Pediatrics' in todo_block
    assert 'Ramapo Country Day Camp Early Enrollment' in todo_block
    assert 'New York Empire Baseball' in todo_block
    assert 'Open' in todo_block
    assert 'Did it' in todo_block
    assert '+ Calendar' not in todo_block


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
