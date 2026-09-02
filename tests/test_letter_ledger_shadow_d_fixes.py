"""What the 2026-09-02 founder shadow (graded D) taught the ledger.

Five leaks, each pinned here:
  1. "due" meant "open" -- 14 school-calendar rows through June 2027
     rendered in one morning. Now the letter shows a 60-day window and
     memory keeps the tail.
  2. an overdue to-do never aged -- an OTC form and a reading task
     rendered weeks past their dates.
  3. a parent's own admin (a delivery, a rental, onboarding swag) had no
     deterministic floor.
  4. our own letters counted as primary evidence for HIGH rows.
  5. the engine never folds, and conservation forbids the renderer's own
     fold, so a same-email same-kid same-date twin rendered twice.
Plus the two-day memory: a run that missed a night lost that night's
mail, and a shadow seeded from two days never learned the season.
"""

import json
import os

import pytest

import letter_ledger as ll
import letter_ledger_engine as e
import letter_ledger_live as live


DAY = '2026-09-03'
ALIX = 'alixgrosbard@gmail.com'


@pytest.fixture(autouse=True)
def _on(monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'letter_ledger'))


def mail(body, gmail_id='g1', subject='From school',
         sender='office@school.org'):
    return {'gmail_id': gmail_id, 'subject': subject, 'sender': sender,
            'date': DAY, 'body': body}


def seeded(rows, day='2026-09-01'):
    state = e.blank_state(ALIX)
    for i, r in enumerate(rows, 1):
        rid = f'r{i}'
        state['rows'][rid] = e.new_row(
            rid, r, day, evidence=r.get('_evidence', ''),
            confidence=r.get('_confidence', e.LOW))
        for key in ('gmail_id', 'source_thread_id'):
            if r.get(key):
                state['rows'][rid][key] = r[key]
    return state


KIDS = [{'name': 'Jack', 'grade': '2nd', 'school': 'ECFS'},
        {'name': 'Lucie', 'grade': 'Pre-K', 'school': 'ECFS'}]


# ---------------------------------------------------------------------------
# 1. The letter shows what is due; memory keeps the rest
# ---------------------------------------------------------------------------

def test_a_row_beyond_the_window_is_carried_not_rendered():
    state = seeded([
        {'kind': 'event', 'title': 'Last day of school', 'date': '2027-06-10'},
        {'kind': 'event', 'title': 'Picture day', 'date': '2026-09-20'},
        {'kind': 'action', 'title': 'Return the form'},          # undated
    ])
    parsed = e.to_parsed(state, day=DAY)
    assert parsed['_letter_ledger_due_ids'] == ['r2', 'r3']
    assert parsed['_letter_ledger_carried_ids'] == ['r1']
    assert [ev['title'] for ev in parsed['events']] == ['Picture day']
    # Still open on the ledger: not lost, just not today's.
    assert [r['id'] for r in e.open_entries(state)] == ['r1', 'r2', 'r3']


def test_the_window_is_the_sixty_days_coming_up_already_uses():
    assert e.DUE_HORIZON_DAYS == 60
    assert e.row_is_due({'date': '2026-11-02'}, DAY)       # day 60
    assert not e.row_is_due({'date': '2026-11-03'}, DAY)   # day 61
    assert e.row_is_due({'date': ''}, DAY)


def test_a_carried_row_becomes_due_when_the_window_reaches_it():
    state = seeded([{'kind': 'event', 'title': 'Winter concert',
                     'date': '2026-12-15'}])
    assert e.to_parsed(state, day='2026-09-03')['_letter_ledger_due_ids'] == []
    assert e.to_parsed(state, day='2026-10-20')['_letter_ledger_due_ids'] == ['r1']


def test_the_comparison_never_counts_a_carried_row_as_a_loss():
    state = seeded([
        {'kind': 'event', 'title': 'Last day of school', 'date': '2027-06-10'},
        {'kind': 'event', 'title': 'Picture day', 'date': '2026-09-20'},
    ])
    diff = e.compare_to_shipped(state, '', day=DAY)
    assert diff['ledger_rows'] == 1
    assert diff['carried_beyond_window'] == 1
    assert [r['title'] for r in diff['only_in_ledger']] == ['Picture day']


# ---------------------------------------------------------------------------
# 2. An overdue to-do ages after the same grace row hygiene gives it
# ---------------------------------------------------------------------------

def test_a_todo_well_past_its_date_ages_but_a_fresh_one_stays():
    state = seeded([
        {'kind': 'action', 'title': "Lucie's OTC medication form",
         'date': '2026-08-20'},
        {'kind': 'action', 'title': 'Return the field trip form',
         'date': '2026-09-01'},
        {'kind': 'event', 'title': 'Back to School Night', 'date': '2026-09-10'},
    ])
    changed = e.advance_and_age_rows(state, DAY)
    assert changed == ['r1']
    assert state['rows']['r1']['status'] == 'aged'
    assert [r['id'] for r in e.open_entries(state)] == ['r2', 'r3']


def test_the_grace_is_row_hygienes_grace_not_a_second_number():
    from row_hygiene import STALE_TODO_GRACE_DAYS
    assert e._stale_todo_grace_days() == STALE_TODO_GRACE_DAYS


# ---------------------------------------------------------------------------
# 3. A parent's own admin hits a deterministic floor
# ---------------------------------------------------------------------------

def _parsed(*rows):
    events, actions = [], []
    for r in rows:
        if r.get('kind') == 'action':
            actions.append({'task': r['title'], 'description': r.get('description', ''),
                            'source_subject': r.get('source_subject', '')})
        else:
            events.append({'title': r['title'], 'description': r.get('description', ''),
                           'source_subject': r.get('source_subject', '')})
    return {'events': events, 'action_items': actions}


def test_delivery_rental_and_swag_rows_are_floored():
    parsed = _parsed(
        {'title': 'H&M delivery estimate', 'kind': 'action'},
        {'title': 'Moke rental confirmation'},
        {'title': 'Complete Cocoon swag and profile tasks', 'kind': 'action'},
        {'title': 'GOAT order: your package has shipped', 'kind': 'action'},
    )
    hits = e.parent_life_findings(parsed, KIDS)
    assert sorted(f['title'] for f in hits) == sorted([
        'H&M delivery estimate', 'Moke rental confirmation',
        'Complete Cocoon swag and profile tasks',
        'GOAT order: your package has shipped'])
    assert {f['cls'] for f in hits} == {'parent_life'}
    assert {f['action'] for f in hits} == {'hide'}


def test_kid_gear_a_named_kid_and_school_rows_are_never_floored():
    parsed = _parsed(
        {'title': 'Soccer cleats order has shipped', 'kind': 'action'},
        {'title': "Jack's camp swag order confirmation", 'kind': 'action'},
        {'title': 'ECFS school supplies delivery estimate', 'kind': 'action'},
        {'title': 'Your package: Pre-K uniform', 'kind': 'action'},
    )
    assert e.parent_life_findings(parsed, KIDS) == []


def test_the_floor_persists_on_the_row_and_parent_undo_immunizes_it():
    state = seeded([{'kind': 'action', 'title': 'H&M delivery estimate'}])
    state, log = e.apply_render_floors(state, DAY, children=KIDS)
    assert state['rows']['r1']['status'] == 'floor_hidden'
    assert state['rows']['r1']['floor_name'] == 'parent_life'
    assert log[0]['floor'] == 'parent_life'
    assert e.to_parsed(state, day=DAY)['action_items'] == []
    # It is in the hidden footer, with its id, so Undo can name it.
    assert e.to_parsed(state, day=DAY)['_letter_ledger_floor_hidden'][0]['id'] == 'r1'

    assert e.parent_undismiss(state, 'r1', day=DAY)
    state, again = e.apply_render_floors(state, '2026-09-04', children=KIDS)
    assert again == []
    assert state['rows']['r1']['status'] == 'open'


# ---------------------------------------------------------------------------
# 4. Our own letters are never evidence
# ---------------------------------------------------------------------------

OWN_LETTER = (
    'Your daily briefing. One thing today: Sign Lucie\'s form. '
    'See email https://dailynest.io/digest/abc  Hide https://dailynest.io/h/1')


def test_our_letter_is_recognised_by_sender_or_by_shape():
    assert e.is_own_letter(mail('anything', sender='digest@dailynest.io'))
    assert e.is_own_letter(mail(OWN_LETTER, subject='Fwd: Your daily briefing',
                                sender=ALIX))
    assert not e.is_own_letter(mail('Picture day is Sep 20.'))
    assert not e.is_own_letter(mail(
        'Sign up at https://dailynest.io/join if you like it',
        sender='friend@gmail.com'))


def test_our_letter_is_not_primary_and_cannot_add_a_row():
    state = seeded([])
    ours = mail(OWN_LETTER, gmail_id='fwd1', subject='Fwd: Your daily briefing',
                sender=ALIX)
    assert not e.is_primary(ours, ALIX)
    state, log = e.apply_ops(state, [{
        'op': 'add', 'kind': 'action', 'title': "Sign Lucie's form",
        'child': 'Lucie', 'date': '', 'email': 1,
        'quote': "Sign Lucie's form"}], [ours], DAY, self_email=ALIX,
        children=KIDS)
    assert state['rows'] == {}
    assert log[0]['verdict'] == 'skipped'
    assert 'round-up' in log[0]['reason']


def test_legacy_rows_whose_evidence_is_our_letter_drop_to_low_and_stay():
    state = seeded([{'kind': 'event', 'title': 'Picture day',
                     'date': '2026-09-20', '_evidence': OWN_LETTER,
                     '_confidence': e.HIGH},
                    {'kind': 'event', 'title': 'Field day',
                     'date': '2026-09-22', '_evidence': 'Field day is Sep 22.',
                     '_confidence': e.HIGH}])
    assert e.demote_own_letter_evidence(state, DAY) == ['r1']
    assert state['rows']['r1']['confidence'] == e.LOW
    assert state['rows']['r1']['evidence'] == ''
    assert state['rows']['r1']['status'] == 'open'
    assert state['rows']['r2']['confidence'] == e.HIGH
    # Idempotent: the second morning finds nothing to do.
    assert e.demote_own_letter_evidence(state, '2026-09-04') == []


def test_a_run_drops_our_own_letters_before_reading_the_window(tmp_path):
    p = str(tmp_path / 's.json')
    seen_by_brief = {}

    def brief():
        return {'events': [{'title': 'Picnic', 'child': 'Lucie',
                            'date': '2026-09-08', 'gmail_id': 'g1'}],
                'action_items': []}

    out = e.run_shadow_day(
        None, 'u1', ALIX, day=DAY,
        emails=[mail('Picnic on the 8th.', gmail_id='g1'),
                mail(OWN_LETTER, gmail_id='fwd1',
                     subject='Fwd: Your daily briefing', sender=ALIX)],
        full_brief=brief, render=lambda parsed: ('<html/>', '', 's'),
        shipped_html='', path=p)
    assert out['ok']
    assert out['own_letters_excluded'] == 1
    assert e.load_state(ALIX, path=p)['seen_gmail_ids'] == ['g1']


# ---------------------------------------------------------------------------
# 5. One fold, and only the provable one
# ---------------------------------------------------------------------------

def test_same_email_same_kid_same_date_twin_is_floored_with_a_survivor():
    state = seeded([
        {'kind': 'event', 'title': 'NY Empire baseball pickup at 5:30',
         'child': 'Jack', 'date': '2026-09-09', 'gmail_id': 'm1'},
        {'kind': 'event', 'title': 'NY Empire baseball pickup',
         'child': 'Jack', 'date': '2026-09-09', 'gmail_id': 'm1'},
    ])
    assert e.same_source_twins(state, DAY) == [('r1', 'r2')]
    state, log = e.apply_render_floors(state, DAY, children=KIDS,
                                       findings=[])
    assert state['rows']['r2']['status'] == 'floor_hidden'
    assert state['rows']['r2']['floor_name'] == 'duplicate_same_source'
    assert 'r1' in state['rows']['r2']['floor_reason']
    assert state['rows']['r1']['status'] == 'open'
    assert log == [{'op': 'floor_hide', 'id': 'r2',
                    'floor': 'duplicate_same_source',
                    'reason': state['rows']['r2']['floor_reason'],
                    'survivor': 'r1'}]
    # Undo brings the twin back and the fold never fires on it again.
    assert e.parent_undismiss(state, 'r2', day=DAY)
    state, again = e.apply_render_floors(state, '2026-09-04', children=KIDS,
                                         findings=[])
    assert again == []
    assert state['rows']['r2']['status'] == 'open'


def test_bettys_three_forms_and_alixs_four_pre_k_days_are_not_twins():
    state = seeded([
        {'kind': 'action', 'title': 'Breck health form', 'child': 'Mary',
         'date': '2026-09-15', 'gmail_id': 'b1'},
        {'kind': 'action', 'title': 'Breck health form', 'child': 'John',
         'date': '2026-09-15', 'gmail_id': 'b1'},
        {'kind': 'action', 'title': 'Breck health form', 'child': 'Anne',
         'date': '2026-09-15', 'gmail_id': 'b1'},
        {'kind': 'event', 'title': 'Pre-K Transition, Whole Group',
         'child': 'Lucie', 'date': '2026-09-14', 'gmail_id': 'a1'},
        {'kind': 'event', 'title': 'Pre-K Transition, Whole Group',
         'child': 'Lucie', 'date': '2026-09-16', 'gmail_id': 'a1'},
        {'kind': 'event', 'title': 'Pre-K Transition, Whole Group',
         'child': 'Lucie', 'date': '2026-09-17', 'gmail_id': 'a1'},
        {'kind': 'event', 'title': 'Pre-K Transition, Whole Group',
         'child': 'Lucie', 'date': '2026-09-18', 'gmail_id': 'a1'},
    ])
    assert e.same_source_twins(state, DAY) == []
    state, log = e.apply_render_floors(state, DAY, children=KIDS, findings=[])
    assert log == []
    assert len(e.open_entries(state)) == 7


def test_a_todo_about_an_event_two_emails_or_an_unnamed_kid_are_not_twins():
    state = seeded([
        {'kind': 'event', 'title': 'Welcome Picnic', 'child': 'Lucie',
         'date': '2026-09-08', 'gmail_id': 'p1'},
        {'kind': 'event', 'title': 'RSVP for the Welcome Picnic',
         'child': 'Lucie', 'date': '2026-09-08', 'gmail_id': 'p1'},
        {'kind': 'event', 'title': 'Welcome Picnic', 'child': 'Lucie',
         'date': '2026-09-08', 'gmail_id': 'p2'},
        {'kind': 'event', 'title': 'Welcome Picnic', 'child': '',
         'date': '2026-09-08', 'gmail_id': 'p1'},
    ])
    assert e.same_source_twins(state, DAY) == []


# ---------------------------------------------------------------------------
# Memory wider than two days, and a rebuild that sets the old list aside
# ---------------------------------------------------------------------------

def test_the_window_covers_every_night_since_the_last_run():
    state = e.blank_state(ALIX)
    state['history'] = [{'day': '2026-08-24', 'mode': 'ops'}]
    assert e.incremental_fetch_days(state, DAY, minimum=2) == 12   # 10 + 2
    state['history'] = [{'day': '2026-09-02', 'mode': 'quiet'}]
    assert e.incremental_fetch_days(state, DAY, minimum=7) == 7
    assert live._incremental_fetch_days(state, DAY, minimum=7) == 7


def test_rebuild_sets_the_old_ledger_aside_and_opens_a_fresh_one(tmp_path):
    p = str(tmp_path / 's.json')
    old = seeded([{'kind': 'event', 'title': 'Stale seed', 'date': '2026-09-20'}])
    e.save_state(old, ALIX, path=p)

    out = e.run_shadow_day(
        None, 'u1', ALIX, day=DAY, rebuild=True,
        emails=[mail('Homecoming is Oct 3.', gmail_id='h1')],
        full_brief=lambda: {'events': [{'title': 'Homecoming', 'child': 'Jack',
                                        'date': '2026-10-03', 'gmail_id': 'h1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'),
        shipped_html='', path=p)
    assert out['ok'] and out['mode'] == 'seed'
    assert out['rebuilt_from'].startswith(p + '.rebuilt-' + DAY)
    assert os.path.exists(out['rebuilt_from'])          # renamed, not deleted
    fresh = e.load_state(ALIX, path=p)
    assert [r['title'] for r in e.open_entries(fresh)] == ['Homecoming']
    old_rows = json.load(open(out['rebuilt_from']))['rows']
    assert old_rows['r1']['title'] == 'Stale seed'


def test_rebuild_with_nothing_saved_is_just_a_first_letter(tmp_path):
    p = str(tmp_path / 's.json')
    out = e.run_shadow_day(
        None, 'u1', ALIX, day=DAY, rebuild=True,
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08', 'gmail_id': 'g1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'),
        shipped_html='', path=p)
    assert out['ok'] and out['mode'] == 'seed'
    assert out['rebuilt_from'] == ''


def test_the_report_says_how_many_rows_were_due_and_how_many_carried(tmp_path):
    p = str(tmp_path / 's.json')
    out = e.run_shadow_day(
        None, 'u1', ALIX, day=DAY,
        emails=[mail('Dates for the year.', gmail_id='g1')],
        full_brief=lambda: {
            'events': [
                {'title': 'Picnic', 'child': 'Lucie', 'date': '2026-09-08',
                 'gmail_id': 'g1'},
                {'title': 'Last day of school', 'child': '',
                 'date': '2027-06-10', 'gmail_id': 'g1'}],
            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'),
        shipped_html='', path=p)
    assert out['ok']
    assert out['rows'] == 2
    assert out['due'] == 1
    assert out['carried_beyond_window'] == 1


# ---------------------------------------------------------------------------
# What the code review of this change caught
# ---------------------------------------------------------------------------

def test_a_kid_named_in_the_description_keeps_a_delivery_row():
    parsed = _parsed(
        {'title': 'Your order has shipped', 'kind': 'action',
         'description': 'Books for Jack', 'source_subject': 'Amazon order'},
        {'title': 'Your order has shipped', 'kind': 'action',
         'description': 'Scholastic book fair order'},
        {'title': 'Order confirmation', 'kind': 'action',
         'description': 'Yearbook orders close Friday'},
    )
    assert e.parent_life_findings(parsed, KIDS) == []


def test_a_folded_twin_is_never_named_as_a_survivor():
    # Containment is not transitive: A within B, C within B, A and C apart.
    state = seeded([
        {'kind': 'event', 'title': 'Baseball pickup', 'child': 'Jack',
         'date': '2026-09-09', 'gmail_id': 'm1'},
        {'kind': 'event', 'title': 'Baseball pickup at Field 3 today',
         'child': 'Jack', 'date': '2026-09-09', 'gmail_id': 'm1'},
        {'kind': 'event', 'title': 'Pickup at Field 3', 'child': 'Jack',
         'date': '2026-09-09', 'gmail_id': 'm1'},
    ])
    pairs = e.same_source_twins(state, DAY)
    survivors = {a for a, _ in pairs}
    folded = {b for _, b in pairs}
    assert not (survivors & folded)
    state, _log = e.apply_render_floors(state, DAY, children=KIDS, findings=[])
    for row in state['rows'].values():
        if row['status'] == 'floor_hidden':
            named = row['floor_reason'].split(':')[0].split()[-1]
            assert state['rows'][named]['status'] == 'open'


def test_rebuild_is_deliberate_and_bypasses_the_day_claim(monkeypatch):
    calls = {}
    monkeypatch.setattr(e, 'run_shadow_day',
                        lambda *a, **k: calls.setdefault('kw', k) or {'mode': 'seed'})
    monkeypatch.setattr(e, 'claim_day', lambda *a: False)   # tick already ran
    import types
    monkeypatch.setitem(__import__('sys').modules, 'first_letter_freeze',
                        types.SimpleNamespace(build_in_flight=lambda: False))
    monkeypatch.setitem(__import__('sys').modules, 'database',
                        types.SimpleNamespace(Database=lambda: None))
    thread = e.spawn_shadow_day('u1', ALIX, day=DAY, rebuild=True)
    assert thread is not None
    thread.join(5)
    assert calls['kw']['rebuild'] is True


def test_the_live_build_demotes_our_letter_evidence_too():
    import inspect
    src = inspect.getsource(live.build_letter)
    assert 'demote_own_letter_evidence' in src
