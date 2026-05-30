"""Canonical assembly: collect_facets + build_canonical_bundles.

Proves the engine groups one real thing ACROSS parsed_data's separate lists
(events / items_to_bring / schedule_changes / coming_up) and across the
this-run vs DB-resurfaced split — and gathers every source email so context
can ladder up to the one thing.
"""
from canonical_assembly import build_canonical_bundles, apply_canonical_collapse


def test_pajama_collapses_across_three_lists():
    parsed = {
        'events': [{'title': 'Oak Room pajama party', 'date': '2026-06-02',
                    'child': 'Lucie', 'thread_id': 'PJ', 'gmail_id': 'm1',
                    'event_id': 'ev1'}],
        'items_to_bring': [{'item': 'Coziest pajamas', 'date_needed': '2026-06-02',
                            'child': 'Lucie', 'thread_id': 'PJ', 'gmail_id': 'm1'}],
        'schedule_changes': [{'change': 'Early dismissal pajama day',
                              'date': '2026-06-02', 'child': 'Lucie',
                              'thread_id': 'PJ', 'gmail_id': 'm2'}],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'lucie', 'jack'})
    assert len(bundles) == 1
    b = bundles[0]
    assert len(b['member_facets']) == 3
    assert {r[0] for r in b['src_refs']} == {'events', 'items_to_bring', 'schedule_changes'}
    assert b['representative']['facet_type'] == 'event'
    # context ladders up: every source email of the one thing is gathered
    assert set(b['source_email_ids']) == {'m1', 'm2'}


def test_resurfaced_duplicate_merges_with_this_run_event():
    # The same event extracted this run AND resurfaced from the DB (different
    # threads) collapses to one thing via the event<->event title+date merge.
    parsed = {
        'events': [{'title': 'Closing Assembly', 'date': '2026-06-09',
                    'child': 'Jack', 'thread_id': 'T1', 'gmail_id': 'm1',
                    'event_id': 'ev1'}],
        'coming_up': [{'title': 'Closing Assembly', 'start_time': '2026-06-09',
                       'child_name': 'Jack', 'thread_id': 'T2',
                       'event_id': 'ev-old'}],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'jack'})
    assert len(bundles) == 1
    assert len(bundles[0]['member_facets']) == 2


def test_dismiss_propagates_to_the_whole_thing():
    parsed = {
        'events': [{'title': 'X Party', 'date': '2026-06-05', 'child': 'Lucie',
                    'thread_id': 'TX', 'gmail_id': 'm'}],
        'items_to_bring': [{'item': 'snacks', 'date_needed': '2026-06-05',
                            'child': 'Lucie', 'thread_id': 'TX', 'gmail_id': 'm'}],
    }
    bundles = build_canonical_bundles(
        parsed, registered_kids={'lucie'},
        dismissed_fn=lambda it: it.get('item') == 'snacks',
    )
    assert len(bundles) == 1
    assert bundles[0]['dismissed'] is True


def test_distinct_same_day_things_stay_separate_bundles():
    parsed = {
        'events': [
            {'title': "Aurora's party", 'date': '2026-06-06', 'child': 'Lucie',
             'thread_id': 'A', 'gmail_id': 'a'},
            {'title': "Charlie's party", 'date': '2026-06-06', 'child': 'Lucie',
             'thread_id': 'B', 'gmail_id': 'b'},
        ],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'lucie'})
    assert len(bundles) == 2


# ---- collapse: parsed_data renders each thing once ----

def test_collapse_pajama_to_one_row_with_laddered_emails():
    parsed = {
        'events': [{'title': 'Oak Room pajama party', 'date': '2026-06-02',
                    'child': 'Lucie', 'thread_id': 'PJ', 'gmail_id': 'm1'}],
        'items_to_bring': [{'item': 'Coziest pajamas', 'date_needed': '2026-06-02',
                            'child': 'Lucie', 'thread_id': 'PJ', 'gmail_id': 'm1'}],
        'schedule_changes': [{'change': 'Early dismissal pajama day',
                              'date': '2026-06-02', 'child': 'Lucie',
                              'thread_id': 'PJ', 'gmail_id': 'm2'}],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'lucie'})
    summary = apply_canonical_collapse(parsed, bundles)
    # one event survives; the bring + schedule_change rows are gone
    assert len(parsed['events']) == 1
    assert parsed['items_to_bring'] == []
    assert parsed['schedule_changes'] == []
    assert summary['collapsed'] == 1
    # context ladders up onto the survivor: BOTH source emails are attached
    assert set(parsed['events'][0]['_canonical_source_email_ids']) == {'m1', 'm2'}


def test_collapse_suppresses_a_dismissed_thing_entirely():
    parsed = {
        'events': [{'title': 'X Party', 'date': '2026-06-05', 'child': 'Lucie',
                    'thread_id': 'TX', 'gmail_id': 'm'}],
        'items_to_bring': [{'item': 'snacks', 'date_needed': '2026-06-05',
                            'child': 'Lucie', 'thread_id': 'TX', 'gmail_id': 'm'}],
    }
    bundles = build_canonical_bundles(
        parsed, registered_kids={'lucie'},
        dismissed_fn=lambda it: it.get('title') == 'X Party',  # event dismissed
    )
    summary = apply_canonical_collapse(parsed, bundles)
    assert parsed['events'] == []          # the thing is gone, in every form
    assert parsed['items_to_bring'] == []
    assert summary['suppressed'] == 1


def test_collapse_leaves_distinct_things_untouched():
    parsed = {
        'events': [
            {'title': "Aurora's party", 'date': '2026-06-06', 'child': 'Lucie',
             'thread_id': 'A', 'gmail_id': 'a'},
            {'title': "Charlie's party", 'date': '2026-06-06', 'child': 'Lucie',
             'thread_id': 'B', 'gmail_id': 'b'},
        ],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'lucie'})
    summary = apply_canonical_collapse(parsed, bundles)
    assert len(parsed['events']) == 2     # nothing collapsed or removed
    assert summary['collapsed'] == 0
    assert summary['suppressed'] == 0
    assert summary['members_removed'] == 0
    assert summary['dropped_event_ids'] == []
    assert summary['dropped_action_ids'] == []


def test_collapse_reports_dropped_event_id_for_safety_net():
    # this-run copy + resurfaced copy of the same event collapse to one; the
    # removed copy's event_id must be reported so the TODAY safety net won't
    # re-inject it.
    parsed = {
        'events': [{'title': 'Spring Concert', 'date': '2026-06-09', 'child': 'Jack',
                    'thread_id': 'T1', 'gmail_id': 'm1', 'event_id': 'ev-fresh'}],
        'coming_up': [{'title': 'Spring Concert', 'start_time': '2026-06-09',
                       'child_name': 'Jack', 'thread_id': 'T2',
                       'event_id': 'ev-resurfaced'}],
    }
    bundles = build_canonical_bundles(parsed, registered_kids={'jack'})
    summary = apply_canonical_collapse(parsed, bundles)
    assert summary['collapsed'] == 1
    assert len(summary['dropped_event_ids']) == 1
    assert summary['dropped_event_ids'][0] in ('ev-fresh', 'ev-resurfaced')


def test_collapse_reports_dropped_ids_when_suppressed():
    parsed = {
        'events': [{'title': 'X Party', 'date': '2026-06-05', 'child': 'Lucie',
                    'thread_id': 'TX', 'gmail_id': 'm', 'event_id': 'ev-x'}],
        'items_to_bring': [{'item': 'snacks', 'date_needed': '2026-06-05',
                            'child': 'Lucie', 'thread_id': 'TX', 'gmail_id': 'm',
                            'item_id': 'ai-snacks'}],
    }
    bundles = build_canonical_bundles(
        parsed, registered_kids={'lucie'},
        dismissed_fn=lambda it: it.get('title') == 'X Party')
    summary = apply_canonical_collapse(parsed, bundles)
    assert summary['suppressed'] == 1
    assert 'ev-x' in summary['dropped_event_ids']
    assert 'ai-snacks' in summary['dropped_action_ids']
