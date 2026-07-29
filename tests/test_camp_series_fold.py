"""CAMP_SERIES_FOLD (default-OFF): one recurring camp activity arriving across
separate emails on different days folds into ONE row that keeps every date
visible, instead of rendering once per session (Caroline's Ramapo swim class
shown 6-7x with dates Jul 28-31, the founder's top-flagged duplication class).

Hardened per red-team 2026-07-28:
- the wider (10-day) window requires the SAME single REGISTERED kid via
  _single_registered_kid, so Family/Unknown/blank/multi-kid whole-camp notices
  ('Early Dismissal', 'Camp Closed') can never series-fold;
- a reschedule signal anywhere in the group abstains from series semantics
  (resolve_event_date's reschedule logic wins);
- series semantics apply ONLY to groups formed by consolidate_event_lists
  (allow_series) — never to Tier B semantic-reconciliation merges;
- the survivor's title/description come from a row on the headline date;
- the legacy CAMP_THEME_DAY_COLLAPSE env name keeps ONLY its old 1-day drift
  semantics; it does not activate the series fold.
"""
import os
import pytest
import event_consolidation as ec

REG = frozenset({'caroline', 'jack', 'lucie'})
TODAY = '2026-06-01'
KIDS = [{'name': 'Caroline'}, {'name': 'Jack'}, {'name': 'Lucie'}]


def _row(title, date, child='Caroline', sender='Ramapo Camp <office@ramapocamp.com>',
         eid=None, desc='', subj=None):
    return {'title': title, 'start_time': f'{date} 00:00', 'child_name': child,
            'source_sender': sender, 'source_email_id': f'em-{date}',
            'source_subject': subj if subj is not None else f'{title} update',
            'id': eid or f'ev-{date}', 'activity_type': 'camp',
            'description': desc}


@pytest.fixture(autouse=True)
def _clean_env():
    for var in ('CAMP_SERIES_FOLD', 'CAMP_THEME_DAY_COLLAPSE'):
        os.environ.pop(var, None)
    yield
    for var in ('CAMP_SERIES_FOLD', 'CAMP_THEME_DAY_COLLAPSE'):
        os.environ.pop(var, None)


def _on():
    os.environ['CAMP_SERIES_FOLD'] = '1'


def _swim_week():
    return [_row("Caroline's Swim Class", f'2026-07-{d}') for d in (28, 29, 30, 31)]


def test_flag_off_is_byte_identical():
    assert len(ec.group_events(_swim_week(), REG)) == 4


def test_daily_series_folds_to_one_group():
    _on()
    assert len(ec.group_events(_swim_week(), REG)) == 1


def test_series_survivor_keeps_every_date_visible():
    _on()
    survivor = ec.select_survivor(_swim_week(), allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert survivor['start_time'][:10] == '2026-07-28'
    assert survivor['date'][:10] == '2026-07-28'
    assert survivor['_folded_lines'][0] == 'Runs daily through Fri Jul 31'


def test_sparse_series_names_later_dates():
    _on()
    rows = [_row("Caroline's Swim Class", d)
            for d in ('2026-07-28', '2026-07-30', '2026-08-01')]
    assert len(ec.group_events(rows, REG)) == 1
    survivor = ec.select_survivor(rows, allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert survivor['start_time'][:10] == '2026-07-28'
    assert survivor['_folded_lines'][0] == 'Also Jul 30, Aug 1'


def test_long_sparse_series_caps_named_dates():
    _on()
    rows = [_row("Caroline's Swim Class", f'2026-08-{d:02d}')
            for d in (3, 5, 7, 10, 12, 14, 17)]
    survivor = ec.select_survivor(rows, allow_series=True, reg_lowers=REG, today_iso=TODAY)
    line = survivor['_folded_lines'][0]
    assert line.startswith('Also Aug 5, Aug 7, Aug 10, Aug 12')
    assert line.endswith('+2 more')


def test_series_survivor_carries_member_ids_for_dismiss():
    _on()
    survivor = ec.select_survivor(_swim_week(), allow_series=True, reg_lowers=REG, today_iso=TODAY)
    member_ids = survivor['_series_member_event_ids']
    assert len(member_ids) == 3
    assert 'ev-2026-07-28' not in member_ids  # the base row is not a member


def test_weekly_series_chains_across_10_day_gaps():
    _on()
    rows = [_row("Caroline's Swim Class", d)
            for d in ('2026-07-28', '2026-08-04', '2026-08-11')]
    assert len(ec.group_events(rows, REG)) == 1


def test_gap_beyond_10_days_does_not_chain():
    _on()
    rows = [_row('First Day of Camp', '2026-06-22'),
            _row('First Day of Camp', '2026-08-10')]
    assert len(ec.group_events(rows, REG)) == 2


# --- red-team break 1: whole-camp notices must never series-fold ---------------

@pytest.mark.parametrize('label', ['Family', 'Unknown', '', 'Jack,Lucie'])
def test_non_single_registered_kid_never_series_folds(label):
    _on()
    a = _row('Early Dismissal', '2026-07-29', child=label)
    b = _row('Early Dismissal', '2026-08-05', child=label)
    assert ec._same_event(a, b, REG) is False


def test_unregistered_kid_label_never_series_folds():
    _on()
    a = _row('Swim Class', '2026-07-28', child='Zora')  # not on roster
    b = _row('Swim Class', '2026-08-03', child='Zora')
    assert ec._same_event(a, b, REG) is False


def test_no_roster_disables_series_fold():
    # Sparse series (gaps > 1 day, so the drift path can't chain it): with no
    # roster, _single_registered_kid can't validate the kid and the wider
    # window stays closed.
    _on()
    rows = [_row("Caroline's Swim Class", d)
            for d in ('2026-07-28', '2026-07-30', '2026-08-01')]
    assert len(ec.group_events(rows, frozenset())) == 3


def test_cross_kid_identical_titles_beyond_1_day_stay_separate():
    _on()
    a = _row('Swim Class', '2026-07-28', child='Jack')
    b = _row('Swim Class', '2026-08-03', child='Lucie')
    assert ec._same_event(a, b, REG) is False


# --- drift (1-day) semantics and the legacy flag -------------------------------

def test_cross_kid_within_1_day_still_folds_drift():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', child='Lucie')
    b = _row('Water Day (Week 3)', '2026-07-16', child='Jack')
    assert ec._same_event(a, b, REG) is True


def test_drift_span_keeps_single_resolved_date_no_series_line():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', child='Lucie')
    b = _row('Water Day (Week 3)', '2026-07-16', child='Jack')
    survivor = ec.select_survivor([a, b], allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert survivor['start_time'][:10] in ('2026-07-15', '2026-07-16')
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])
    assert '_series_member_event_ids' not in survivor


def test_legacy_env_keeps_drift_only():
    os.environ['CAMP_THEME_DAY_COLLAPSE'] = '1'
    # Adjacent-day drift still folds under the legacy name...
    a = _row('Water Day (Week 3)', '2026-07-15', child='Lucie')
    b = _row('Water Day (Week 3)', '2026-07-16', child='Jack')
    assert ec._same_event(a, b, REG) is True
    # ...but the 10-day series window does NOT activate (no scope-widening
    # from a stale prod value of the old flag).
    c = _row("Caroline's Swim Class", '2026-07-28')
    d = _row("Caroline's Swim Class", '2026-08-02')
    assert ec._same_event(c, d, REG) is False
    # And a daily chain folded via 1-day drift links gets NO series display.
    survivor = ec.select_survivor(_swim_week(), allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])
    assert '_series_member_event_ids' not in survivor


# --- red-team break 3: reschedules and non-grouper callers ---------------------

def test_reschedule_in_group_abstains_from_series():
    _on()
    a = _row('Swim Class', '2026-07-28', subj='Swim class this week')
    b = _row('Swim Class', '2026-08-03',
             subj='Swim class rescheduled to Aug 3')
    a['created_at'] = '2026-07-20 08:00:00'
    b['created_at'] = '2026-07-25 08:00:00'
    survivor = ec.select_survivor([a, b], allow_series=True, reg_lowers=REG, today_iso=TODAY)
    # resolve_event_date's reschedule branch wins: the NEW date, one row,
    # no 'Also <cancelled date>' line.
    assert survivor['start_time'][:10] == '2026-08-03'
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])


def test_series_semantics_require_allow_series():
    _on()
    survivor = ec.select_survivor(_swim_week())  # default: not the grouper
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])
    assert '_series_member_event_ids' not in survivor


def test_apply_groups_default_never_applies_series():
    _on()
    rows = _swim_week()
    parsed = {'events': rows[:1], 'coming_up': rows[1:]}
    ec.apply_groups(parsed, [rows])  # the Tier B call shape
    remaining = parsed['events'] + parsed['coming_up']
    assert len(remaining) == 1
    assert '_series_member_event_ids' not in remaining[0]


# --- headline-date content integrity -------------------------------------------

def test_series_base_content_comes_from_headline_date_row():
    _on()
    a = _row('Field Trip', '2026-07-08', desc='Bronx Zoo, bring lunch')
    b = _row('Field Trip', '2026-07-15',
             desc='Liberty Science Center, permission slip required by Monday')
    survivor = ec.select_survivor([a, b], allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert survivor['start_time'][:10] == '2026-07-08'
    assert survivor['description'] == 'Bronx Zoo, bring lunch'


def test_distinct_titles_never_fold():
    _on()
    a = _row('Visiting Day', '2026-07-10')
    b = _row('Color War', '2026-07-15')
    assert ec._same_event(a, b, REG) is False


def test_different_camps_never_fold():
    _on()
    a = _row("Caroline's Swim Class", '2026-07-28')
    b = _row("Caroline's Swim Class", '2026-07-29',
             sender='Other Camp <office@othercamp.com>')
    assert ec._same_event(a, b, REG) is False


def test_consolidate_event_lists_end_to_end():
    _on()
    rows = _swim_week()
    parsed = {'events': rows[:1], 'coming_up': rows[1:]}
    removed = ec.consolidate_event_lists(parsed, known_children=KIDS, today_iso=TODAY)
    assert removed == 3
    remaining = parsed['events'] + parsed['coming_up']
    assert len(remaining) == 1
    survivor = remaining[0]
    assert survivor['start_time'][:10] == '2026-07-28'
    assert survivor['_folded_lines'][0] == 'Runs daily through Fri Jul 31'
    assert len(survivor['_series_member_event_ids']) == 3


def test_series_keeps_clock_time_of_soonest_session():
    _on()
    rows = _swim_week()
    rows[0]['start_time'] = '2026-07-28 15:30'
    survivor = ec.select_survivor(rows, allow_series=True, reg_lowers=REG, today_iso=TODAY)
    assert survivor['start_time'] == '2026-07-28 15:30'


def test_non_camp_rows_unaffected_by_flag():
    _on()
    rows = [dict(_row('Book Fair', f'2026-07-{d}',
                      sender='PTA <pta@ps87.org>'), activity_type=None)
            for d in (28, 30)]
    on_groups = ec.group_events(rows, REG)
    os.environ.pop('CAMP_SERIES_FOLD', None)
    off_groups = ec.group_events(rows, REG)
    assert len(on_groups) == len(off_groups)


# --- principal blocker 2: consecutive-day chains must not bypass the kid gate --

@pytest.mark.parametrize('title,label,dates', [
    ('Early Dismissal', 'Family', ('2026-07-28', '2026-07-29', '2026-07-30')),
    ('Camp Closed', 'Unknown', ('2026-08-03', '2026-08-04', '2026-08-05')),
])
def test_generic_kid_consecutive_chain_gets_no_series_semantics(title, label, dates):
    # The 1-day drift branch is any-kid, so consecutive days union-find into
    # one group spanning >1 day. The GROUP-level kid gate in select_survivor
    # must refuse series semantics for Family/Unknown chains.
    _on()
    rows = [_row(title, d, child=label) for d in dates]
    groups = ec.group_events(rows, REG)
    assert len(groups) == 1  # drift chaining is pre-existing behavior
    survivor = ec.select_survivor(groups[0], allow_series=True,
                                  reg_lowers=REG, today_iso=TODAY)
    assert '_series_member_event_ids' not in survivor
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])


def test_mixed_kid_consecutive_chain_gets_no_series_semantics():
    # Jack 7/28 + Lucie 7/29 + Lucie 8/5 chain via drift + same-kid links;
    # the group resolves to TWO registered kids, so no series semantics.
    _on()
    rows = [_row('Swim Class', '2026-07-28', child='Jack'),
            _row('Swim Class', '2026-07-29', child='Lucie'),
            _row('Swim Class', '2026-08-05', child='Lucie')]
    groups = ec.group_events(rows, REG)
    if len(groups) == 1:
        survivor = ec.select_survivor(groups[0], allow_series=True,
                                      reg_lowers=REG, today_iso=TODAY)
        assert '_series_member_event_ids' not in survivor
        assert not any((ln or '').startswith(('Runs daily', 'Also '))
                       for ln in survivor.get('_folded_lines') or [])


# --- principal blocker 1: past-dated members must not sink the series ----------

def test_past_member_does_not_become_the_display_date():
    _on()
    rows = [_row("Caroline's Swim Class", d)
            for d in ('2026-07-26', '2026-07-28', '2026-07-29')]
    survivor = ec.select_survivor(rows, allow_series=True, reg_lowers=REG,
                                  today_iso='2026-07-28')
    assert survivor['start_time'][:10] == '2026-07-28'
    assert survivor['_folded_lines'][0] == 'Runs daily through Wed Jul 29'


def test_all_past_series_abstains():
    _on()
    rows = [_row("Caroline's Swim Class", d)
            for d in ('2026-07-20', '2026-07-22', '2026-07-24')]
    survivor = ec.select_survivor(rows, allow_series=True, reg_lowers=REG,
                                  today_iso='2026-07-28')
    assert '_series_member_event_ids' not in survivor
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])


def test_no_today_iso_disables_series_semantics():
    _on()
    survivor = ec.select_survivor(_swim_week(), allow_series=True,
                                  reg_lowers=REG)  # no today_iso
    assert '_series_member_event_ids' not in survivor
    assert not any((ln or '').startswith(('Runs daily', 'Also '))
                   for ln in survivor.get('_folded_lines') or [])


# --- principal item 3: no title echo below the dates line ----------------------

def test_series_folded_lines_do_not_echo_the_title():
    _on()
    survivor = ec.select_survivor(_swim_week(), allow_series=True,
                                  reg_lowers=REG, today_iso=TODAY)
    title_norm = ' '.join(survivor['title'].split()).lower()
    for ln in survivor['_folded_lines']:
        assert ' '.join((ln or '').split()).lower() != title_norm
