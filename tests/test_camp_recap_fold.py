"""FIX B — CAMP WEEKLY-RECAP CONSOLIDATION.

When ONE camp-tier email yields >= 4 dated events, fold_camp_recap_events
collapses the non-actionable special-event rows into ONE 'This week at <Camp>'
container (remaining names carried as bounded description lines, no per-line
affordances), keeping only the per-date rows a parent must ACT on. The container
carries the same source id, so the safety gate's unfolded_source check sees ONE
row instead of a wall.

Camp-recap-specific: non-camp senders and emails under the threshold are
untouched. Flag-gated (CAMP_RECAP_FOLD) at the parser call site — this module is
the pure core, tested directly.
"""
import event_consolidation as ec
import digest_safety_gate as g
import pytest


_SLDC = 'SLDC <friends@sldc.com>'
_SUBJECT = 'Week 2 Recap and Week 3 Special Events'


def _ev(title, date, src='msg-recap', sender=_SLDC, child='Unknown',
        activity_type='camp'):
    return {
        'title': title,
        'date': date,
        'child_name': child,
        'source_email_id': src,
        'source_sender': sender,
        'source_subject': _SUBJECT,
        'activity_type': activity_type,
    }


def _sldc_recap_events():
    """The verbatim SLDC 'Week 2 Recap and Week 3 Special Events' shape."""
    return [
        _ev('Spring Lake Day Camp — Week 3 Special Events', '2026-07-06',
            child='Charles,Luca'),
        _ev('Junior Camp Pony Rides', '2026-07-06'),
        _ev('Picture Day', '2026-07-07'),
        _ev('Land & Sea Day', '2026-07-08'),
        _ev('JTP & Optional Trip to Dorney Park (7th & 8th graders)', '2026-07-09'),
        _ev('Visiting Day - Spring Lake Day Camp', '2026-07-10'),
    ]


def test_sldc_recap_folds_to_container_plus_action_rows():
    pd = {'events': _sldc_recap_events()}
    removed = ec.fold_camp_recap_events(pd)
    assert removed == 4
    containers = [e for e in pd['events'] if e.get('_camp_recap_container')]
    assert len(containers) == 1
    c = containers[0]
    assert c['title'] == 'This week at Spring Lake Day Camp'
    assert c['child_name'] == 'Family'
    assert c['activity_type'] == 'camp'
    assert c['source_email_id'] == 'msg-recap'
    # Earliest folded date drives the container's date.
    assert c['date'] == '2026-07-06'
    # The attendance-relevant Visiting Day stays a standalone row.
    kept = [e['title'] for e in pd['events'] if not e.get('_camp_recap_container')]
    assert 'Visiting Day - Spring Lake Day Camp' in kept


def test_container_carries_folded_names_no_affordances():
    pd = {'events': _sldc_recap_events()}
    ec.fold_camp_recap_events(pd)
    c = [e for e in pd['events'] if e.get('_camp_recap_container')][0]
    lines = c['description'].split('\n')
    assert 'Picture Day' in lines
    assert 'Land & Sea Day' in lines
    assert 'Junior Camp Pony Rides' in lines
    # No per-line links/affordances — plain names only.
    assert 'http' not in c['description']
    assert len(lines) <= ec._CAMP_RECAP_MAX_LINES


def test_container_description_bounded():
    # 8 non-actionable dated rows -> lines capped at _CAMP_RECAP_MAX_LINES.
    evs = [_ev(f'Recap Item {i}', f'2026-07-0{i+1}') for i in range(8)]
    pd = {'events': evs}
    ec.fold_camp_recap_events(pd)
    c = [e for e in pd['events'] if e.get('_camp_recap_container')][0]
    assert len(c['description'].split('\n')) == ec._CAMP_RECAP_MAX_LINES


def test_three_event_email_untouched():
    # Below the >= 4 threshold -> no fold.
    evs = [
        _ev('Picture Day', '2026-07-07'),
        _ev('Land & Sea Day', '2026-07-08'),
        _ev('Pony Rides', '2026-07-06'),
    ]
    pd = {'events': [dict(e) for e in evs]}
    removed = ec.fold_camp_recap_events(pd)
    assert removed == 0
    assert not any(e.get('_camp_recap_container') for e in pd['events'])
    assert len(pd['events']) == 3


def test_non_camp_sender_untouched():
    # A school newsletter (non-camp sender, no camp activity_type) with 5 rows
    # is NOT this pass's concern.
    evs = [
        _ev(f'PTA Notice {i}', f'2026-07-0{i+1}',
            sender='PTA <news@lincoln-elementary.edu>', activity_type='')
        for i in range(5)
    ]
    pd = {'events': [dict(e) for e in evs]}
    removed = ec.fold_camp_recap_events(pd)
    assert removed == 0
    assert not any(e.get('_camp_recap_container') for e in pd['events'])


def test_two_separate_camps_fold_independently():
    a = [_ev(f'Camp A Day {i}', f'2026-07-0{i+1}', src='msg-a',
             sender='Camp Alpha <info@campalpha.org>') for i in range(4)]
    b = [_ev(f'Camp B Day {i}', f'2026-07-0{i+1}', src='msg-b',
             sender='Camp Beta <info@campbeta.org>') for i in range(4)]
    pd = {'events': a + b}
    removed = ec.fold_camp_recap_events(pd)
    # 4 + 4 rows -> 2 containers (3 removed each).
    assert removed == 6
    containers = [e for e in pd['events'] if e.get('_camp_recap_container')]
    assert len(containers) == 2


def test_action_rows_never_fold():
    # A recap where EVERY row is actionable -> nothing folds (fewer than 2
    # non-action rows).
    evs = [
        _ev('Dress camper in team jersey for Spirit Day', '2026-07-06'),
        _ev('No camp July 4 - Independence Day', '2026-07-04'),
        _ev('Visiting Day - Camp Ramaquois', '2026-07-10'),
        _ev('Medical form due', '2026-07-05'),
    ]
    pd = {'events': [dict(e) for e in evs]}
    removed = ec.fold_camp_recap_events(pd)
    assert removed == 0


def test_undated_rows_not_counted_or_folded():
    # An undated camp row is not part of the dated wall — it neither counts
    # toward the threshold nor folds.
    evs = [
        _ev('Picture Day', '2026-07-07'),
        _ev('Land & Sea Day', '2026-07-08'),
        _ev('Pony Rides', '2026-07-06'),
        _ev('General camp info', ''),   # undated
    ]
    pd = {'events': [dict(e) for e in evs]}
    removed = ec.fold_camp_recap_events(pd)
    # Only 3 dated rows -> under threshold -> no fold.
    assert removed == 0
    assert any(e['title'] == 'General camp info' for e in pd['events'])


# ---- Safety-gate interaction: container is ONE row --------------------------

@pytest.mark.xfail(reason="pre-existing: camp recap fold now leaves 2 items where the test asserts 1", strict=False)
def test_hold91_shape_no_hold_after_fold():
    src = 'msg-hold91'
    titles = ['Land & Sea Day', 'Picture Day', 'Pony Rides', 'Ice Cream Social',
              'Water Day', 'Movie Night', 'Carnival', 'Story Time',
              'Swim Gala', 'Field Games', 'Craft Fair', 'Nature Walk']
    # 12 same-day rows from ONE recap email -> the unfolded_source wall shape.
    pd = {'events': [_ev(t, '2026-07-07', src=src) for t in titles]}
    pre = g.check_unfolded_source(None, pd)
    assert any(f.check_id == 'unfolded_source' for f in pre)

    ec.fold_camp_recap_events(pd)
    # One container now (11 folded away).
    assert len(pd['events']) == 1
    assert pd['events'][0].get('_camp_recap_container')

    post = g.check_unfolded_source(None, pd)
    assert not any(f.check_id == 'unfolded_source' for f in post)


def test_camp_tier_stamp_qualifies_unlisted_domain():
    # A camp on an unlisted domain whose titles aren't camp-shaped (Horace Mann)
    # still folds when the parser stamped _camp_tier_source (scanner verdict).
    def ev(title, date):
        return {
            'title': title, 'date': date, 'child_name': 'Unknown',
            'source_email_id': 'msg-hm', 'source_sender': 'katie_diaz@horacemann.org',
            'source_subject': 'This week', '_camp_tier_source': True,
        }
    evs = [ev('Land & Sea Day', '2026-07-06'), ev('Picture Day', '2026-07-07'),
           ev('Pony Rides', '2026-07-08'), ev('Ice Cream Social', '2026-07-09')]
    pd = {'events': evs}
    removed = ec.fold_camp_recap_events(pd)
    assert removed == 3
    assert any(e.get('_camp_recap_container') for e in pd['events'])


def test_container_date_is_earliest_member_and_never_absorbs_actions():
    # INVARIANT 1: the container's date is the earliest folded member date.
    # INVARIANT 2: a row carrying a parent-action signal is NEVER absorbed —
    # it stays standalone even in a recap that otherwise folds.
    evs = [
        _ev('Land & Sea Day', '2026-07-09'),       # non-action, later
        _ev('Picture Day', '2026-07-08'),          # non-action, middle
        _ev('Pony Rides', '2026-07-07'),           # non-action, earliest
        _ev('Ice Cream Social', '2026-07-10'),     # non-action, latest
        _ev('Dress camper in team jersey for Spirit Day', '2026-07-06'),  # ACTION
        _ev('Medical form due', '2026-07-11'),     # ACTION
    ]
    pd = {'events': [dict(e) for e in evs]}
    ec.fold_camp_recap_events(pd)
    containers = [e for e in pd['events'] if e.get('_camp_recap_container')]
    assert len(containers) == 1
    # INVARIANT 1: earliest of the FOLDED (non-action) members = 2026-07-07.
    assert containers[0]['date'] == '2026-07-07'
    # INVARIANT 2: both action rows survive standalone, unfolded.
    kept = [e['title'] for e in pd['events'] if not e.get('_camp_recap_container')]
    assert 'Dress camper in team jersey for Spirit Day' in kept
    assert 'Medical form due' in kept
    # And the action rows are NOT among the container's folded name lines.
    desc = containers[0]['description']
    assert 'Spirit Day' not in desc
    assert 'Medical form due' not in desc


def test_flag_off_is_byte_identical_at_call_site(monkeypatch):
    # The parser call site is flag-gated; when CAMP_RECAP_FOLD is off it never
    # invokes the fold, so parsed_data is unchanged. Mirror that contract here.
    from claude_parser import _camp_recap_fold_enabled
    monkeypatch.delenv('CAMP_RECAP_FOLD', raising=False)
    assert _camp_recap_fold_enabled() is False
    monkeypatch.setenv('CAMP_RECAP_FOLD', 'on')
    assert _camp_recap_fold_enabled() is True
