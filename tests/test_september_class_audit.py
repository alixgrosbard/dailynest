"""Network-free tests for the September content-class audit harness
(september_class_audit.py, brief B8).

The deterministic scorer is tested pure (no I/O at all); the end-to-end run
injects every Gmail + AI seam, so nothing touches a real inbox or the
Anthropic API. The safety property (real DB state untouched) is asserted on
the offline run.
"""

import pytest

import september_class_audit as sca
from database import Database


# ---------------------------------------------------------------------------
# Pure scorer — score_email_class
# ---------------------------------------------------------------------------

def _extracted(**kw):
    base = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}
    base.update(kw)
    return base


def test_any_class_dropped_email_is_failed_capture():
    # The caller contract: without the exonerate-dropped mode
    # (CLASS_AUDIT_EXONERATE_DROPPED), run_class_audit passes demands=None
    # for every non-captured email, and the scorer's verdict is the
    # historical FAILED_CAPTURE. A demands DICT on a dropped email now
    # triggers the body-level exoneration check instead — that path is
    # covered in tests/test_class_audit_exonerate_dropped.py.
    for cls in sca.SEPTEMBER_CLASSES:
        r = sca.score_email_class(cls, None, {}, captured=False)
        assert r['verdict'] == 'FAILED_CAPTURE'


def test_any_class_missing_demands_is_demand_failed_not_zero():
    # A failed demand batch must read as UNMEASURED, never as a clean pass
    # or a failure.
    r = sca.score_email_class('closure', None, _extracted(), captured=True)
    assert r['verdict'] == 'DEMAND_FAILED'


# --- welcome_back -----------------------------------------------------------

def test_welcome_back_full_when_teacher_signal_writable():
    demands = {'teacher_names': ['Ms. Chen'], 'kid_named_in_body': True}
    extracted = _extracted(kid_profile_signals=[
        {'child': 'Jack', 'teacher': 'Ms. Chen', 'gmail_id': 'x'}])
    r = sca.score_email_class('welcome_back', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'
    assert r['detail']['teacher_signal_would_write'] is True


def test_welcome_back_partial_when_write_gate_blocks_unknown_child():
    # The GAP 1a receipt: teacher extracted, but child=Unknown means the
    # main.py persist loop silently discards it.
    demands = {'teacher_names': ['Ms. Chen'], 'kid_named_in_body': False}
    extracted = _extracted(kid_profile_signals=[
        {'child': 'Unknown', 'teacher': 'Ms. Chen', 'gmail_id': 'x'}])
    r = sca.score_email_class('welcome_back', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert r['detail']['write_gate_blocked'] is True


def test_welcome_back_surname_match_tolerates_honorific_variants():
    demands = {'teacher_names': ['Mrs. Sarah Shugar']}
    extracted = _extracted(kid_profile_signals=[
        {'child': 'Lucie', 'teacher': 'Shugar'}])
    r = sca.score_email_class('welcome_back', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'


def test_welcome_back_none_when_no_teacher_signal():
    demands = {'teacher_names': ['Ms. Chen']}
    r = sca.score_email_class('welcome_back', demands, _extracted(), True)
    assert r['verdict'] == 'EXTRACTED_NONE'


def test_welcome_back_no_teacher_demanded_is_no_demands():
    r = sca.score_email_class('welcome_back', {'teacher_names': []},
                              _extracted(), True)
    assert r['verdict'] == 'NO_DEMANDS'


# --- phase_in ---------------------------------------------------------------

def test_phase_in_full_partial_none():
    demands = {'phase_in_dates': ['2025-09-03', '2025-09-04', '2025-09-05']}
    ev = lambda d: {'title': 'Phase-in', 'date': d}
    full = _extracted(events=[ev('2025-09-03'), ev('2025-09-04')],
                      schedule_changes=[{'change': 'half day',
                                         'date': '2025-09-05'}])
    assert sca.score_email_class('phase_in', demands, full,
                                 True)['verdict'] == 'EXTRACTED_FULL'
    partial = _extracted(events=[ev('2025-09-03')])
    r = sca.score_email_class('phase_in', demands, partial, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    # The dangerous case: partial ramp reads complete to the parent — the
    # detail must name exactly which days are missing.
    assert r['detail']['dates_missing'] == ['2025-09-04', '2025-09-05']
    assert sca.score_email_class('phase_in', demands, _extracted(),
                                 True)['verdict'] == 'EXTRACTED_NONE'


def test_phase_in_single_date_is_not_a_ramp():
    demands = {'phase_in_dates': ['2025-09-03']}
    r = sca.score_email_class('phase_in', demands, _extracted(), True)
    assert r['verdict'] == 'NO_DEMANDS'


# --- closure ----------------------------------------------------------------

def test_closure_full_only_when_rendered_as_schedule_change():
    demands = {'closure_dates': ['2025-09-25']}
    as_change = _extracted(schedule_changes=[
        {'change': 'No school — Rosh Hashanah', 'date': '2025-09-25'}])
    assert sca.score_email_class('closure', demands, as_change,
                                 True)['verdict'] == 'EXTRACTED_FULL'


def test_closure_event_only_is_partial_with_gap3a_receipt():
    # Extracted as a generic event: visible but no red-flag treatment.
    demands = {'closure_dates': ['2025-09-25']}
    as_event = _extracted(events=[
        {'title': 'Rosh Hashanah — No School', 'date': '2025-09-25'}])
    r = sca.score_email_class('closure', demands, as_event, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert r['detail']['as_event_only'] == ['2025-09-25']


def test_closure_missed_entirely_is_none():
    demands = {'closure_dates': ['2025-09-25', '2025-10-02']}
    r = sca.score_email_class('closure', demands, _extracted(), True)
    assert r['verdict'] == 'EXTRACTED_NONE'
    assert r['detail']['dates_missing'] == ['2025-09-25', '2025-10-02']


# --- activity_signup --------------------------------------------------------

def _signup_demands():
    return {'signup_deadline': '2025-09-05',
            'season_start_date': '2025-09-14',
            'recurring_slot': 'Mondays 3:30pm'}


def test_activity_signup_full_triple():
    extracted = _extracted(
        action_items=[{'task': 'Register for fall baseball',
                       'deadline': '2025-09-05'}],
        events=[{'title': 'Baseball season starts', 'date': '2025-09-14',
                 'description': 'games Mondays 3:30pm at Field 2'}])
    r = sca.score_email_class('activity_signup', _signup_demands(),
                              extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'
    assert r['detail']['extracted'] == {'deadline': True, 'start': True,
                                        'slot': True}


def test_activity_signup_partial_when_slot_lost():
    # The GAP 4a receipt: deadline + start extracted, weekly slot nowhere.
    extracted = _extracted(
        action_items=[{'task': 'Register', 'deadline': '2025-09-05'}],
        events=[{'title': 'Season starts', 'date': '2025-09-14'}])
    r = sca.score_email_class('activity_signup', _signup_demands(),
                              extracted, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert r['detail']['extracted']['slot'] is False


def test_activity_signup_only_demanded_parts_scored():
    # An email announcing just a season start (no deadline, no slot) is FULL
    # when the start event extracts.
    demands = {'signup_deadline': None, 'season_start_date': '2025-09-14',
               'recurring_slot': None}
    extracted = _extracted(events=[{'title': 'Season starts',
                                    'date': '2025-09-14'}])
    r = sca.score_email_class('activity_signup', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'
    assert r['detail']['demanded'] == {'deadline': False, 'start': True,
                                       'slot': False}


def test_activity_signup_nothing_demanded_is_no_demands():
    demands = {'signup_deadline': None, 'season_start_date': None,
               'recurring_slot': None}
    r = sca.score_email_class('activity_signup', demands, _extracted(), True)
    assert r['verdict'] == 'NO_DEMANDS'


# --- first_session ----------------------------------------------------------

def test_first_session_full_when_title_says_first():
    demands = {'first_session_date': '2025-10-06'}
    extracted = _extracted(events=[{'title': 'First ballet class',
                                    'date': '2025-10-06'}])
    r = sca.score_email_class('first_session', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'


def test_first_session_full_when_milestone_flag_marks_it():
    demands = {'first_session_date': '2025-10-06'}
    extracted = _extracted(events=[{'title': 'Ballet class',
                                    'date': '2025-10-06',
                                    'memory_type': 'milestone'}])
    r = sca.score_email_class('first_session', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_FULL'


def test_first_session_unmarked_event_is_partial():
    # The GAP 5a receipt: the event exists but nothing tells the parent
    # it's the FIRST one.
    demands = {'first_session_date': '2025-10-06'}
    extracted = _extracted(events=[{'title': 'Ballet class',
                                    'date': '2025-10-06',
                                    'memory_type': 'durable'}])
    r = sca.score_email_class('first_session', demands, extracted, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert r['detail']['marked_as_first'] is False


def test_first_session_missing_event_is_none():
    demands = {'first_session_date': '2025-10-06'}
    r = sca.score_email_class('first_session', demands, _extracted(), True)
    assert r['verdict'] == 'EXTRACTED_NONE'


# ---------------------------------------------------------------------------
# Scorecard aggregation
# ---------------------------------------------------------------------------

def test_build_scorecard_counts_and_full_rate():
    rows = [
        {'id': 'a', 'subject': 'Welcome back', 'sender': 's@x.org',
         'results': {'welcome_back': {'verdict': 'EXTRACTED_FULL',
                                      'detail': {}}}},
        {'id': 'b', 'subject': 'Teacher assignment', 'sender': 's@x.org',
         'results': {'welcome_back': {'verdict': 'EXTRACTED_PARTIAL',
                                      'detail': {'write_gate_blocked': True}}}},
        {'id': 'c', 'subject': 'Meet the teacher', 'sender': 's@x.org',
         'results': {'welcome_back': {'verdict': 'FAILED_CAPTURE',
                                      'detail': {}}}},
        {'id': 'd', 'subject': 'PTA news', 'sender': 's@x.org',
         'results': {'welcome_back': {'verdict': 'NO_DEMANDS',
                                      'detail': {}}}},
    ]
    card = sca.build_scorecard(rows)
    wb = card['welcome_back']
    assert wb['tagged'] == 4
    # NO_DEMANDS excluded from the measurable denominator.
    assert wb['measurable'] == 3
    assert wb['full_rate'] == round(1 / 3, 4)
    assert wb['counts']['FAILED_CAPTURE'] == 1
    # Failure receipts carry the subject so the report has real examples.
    assert wb['examples']['FAILED_CAPTURE'][0]['subject'] == 'Meet the teacher'
    assert wb['examples']['EXTRACTED_PARTIAL'][0]['detail'][
        'write_gate_blocked'] is True
    # Untagged classes report zero, not KeyError.
    assert card['closure']['tagged'] == 0
    assert card['closure']['full_rate'] is None


# ---------------------------------------------------------------------------
# Source-id stamping covers kid_profile_signals
# ---------------------------------------------------------------------------

def test_stamp_ids_all_stamps_profile_signals():
    batch = [{'id': 'g1', 'subject': 'A'}, {'id': 'g2', 'subject': 'B'}]
    result = {
        'events': [{'title': 'E', 'source_email_num': 2}],
        'kid_profile_signals': [
            {'child': 'Jack', 'teacher': 'Ms. Chen', 'source_email_num': 1},
            {'child': 'Lucie', 'teacher': 'Mr. Diaz', 'source_email_num': 2},
        ],
    }
    sca._stamp_ids_all(result, batch)
    assert result['events'][0]['gmail_id'] == 'g2'
    assert result['kid_profile_signals'][0]['gmail_id'] == 'g1'
    assert result['kid_profile_signals'][1]['gmail_id'] == 'g2'


# ---------------------------------------------------------------------------
# End-to-end offline run (all seams injected)
# ---------------------------------------------------------------------------

_META = [
    {'id': 'w1', 'sender': 'office@dalton.org',
     'subject': 'Welcome back! Class assignments inside',
     'snippet': 'Your child\'s teacher this year', 'date': 'Mon, 1 Sep 2025 09:00:00 -0400'},
    {'id': 'c1', 'sender': 'office@dalton.org',
     'subject': 'No school Sept 25', 'snippet': 'Rosh Hashanah closure',
     'date': 'Tue, 2 Sep 2025 09:00:00 -0400'},
    {'id': 's1', 'sender': 'signup@littleleague.org',
     'subject': 'Fall baseball — register by 9/5',
     'snippet': 'Season starts Sep 14, games Mondays',
     'date': 'Tue, 2 Sep 2025 10:00:00 -0400'},
    {'id': 'noise', 'sender': 'promo@toysrus.com',
     'subject': 'Back to school SALE', 'snippet': '50% off',
     'date': 'Wed, 3 Sep 2025 10:00:00 -0400'},
]

_FULL = {
    'w1': {'id': 'w1', 'sender': 'office@dalton.org',
           'subject': 'Welcome back! Class assignments inside',
           'body': "Welcome back! Your child's teacher is Ms. Chen, Room 12.",
           'date': 'Mon, 1 Sep 2025 09:00:00 -0400'},
    'c1': {'id': 'c1', 'sender': 'office@dalton.org',
           'subject': 'No school Sept 25',
           'body': 'School is closed Thursday September 25 for Rosh Hashanah.',
           'date': 'Tue, 2 Sep 2025 09:00:00 -0400'},
}


def _fetch_metadata(query, cap):
    return list(_META)[:cap]


def _fetch_full(scanner, ids):
    return [_FULL[i] for i in ids if i in _FULL]


def _classify(scanner, meta):
    # Capture the two school emails; DROP the baseball signup (the capture
    # failure the audit exists to expose) and the retail noise.
    auto = [m['id'] for m in meta if 'dalton.org' in (m.get('sender') or '')]
    return auto, [], {}


def _parse(parser, chunk):
    out = {'events': [], 'action_items': [], 'schedule_changes': [],
           'items_to_bring': [], 'kid_profile_signals': []}
    for i, em in enumerate(chunk, 1):
        if em['id'] == 'w1':
            # Teacher extracted but child=Unknown -> the write gate drops it.
            out['kid_profile_signals'].append(
                {'child': 'Unknown', 'teacher': 'Ms. Chen',
                 'classroom': 'Room 12', 'source_email_num': i})
        if em['id'] == 'c1':
            # Extracted as a generic EVENT, not a schedule_change (GAP 3a).
            out['events'].append(
                {'title': 'Rosh Hashanah — No School', 'date': '2025-09-25',
                 'source_email_num': i})
    return out


def _tag(entries, model):
    rows = []
    for i, e in enumerate(entries, 1):
        subj = (e.get('subject') or '').lower()
        classes = []
        if 'welcome back' in subj:
            classes = ['welcome_back']
        elif 'no school' in subj:
            classes = ['closure']
        elif 'register' in subj:
            classes = ['activity_signup']
        rows.append({'email_index': i, 'classes': classes})
    return {'emails': rows}


def _demand(entries, model):
    rows = []
    for i, e in enumerate(entries, 1):
        row = {'email_index': i, 'teacher_names': [],
               'kid_named_in_body': False, 'phase_in_dates': [],
               'closure_dates': [], 'signup_deadline': None,
               'season_start_date': None, 'recurring_slot': None,
               'first_session_date': None}
        subj = (e.get('subject') or '').lower()
        if 'welcome back' in subj:
            row['teacher_names'] = ['Ms. Chen']
        if 'no school' in subj:
            row['closure_dates'] = ['2025-09-25']
        rows.append(row)
    return {'emails': rows}


@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.add_child(uid, name='Jack', school='Dalton School', grade=3)
    return db, uid


def _run(real_db_tuple, tmp_path, **overrides):
    db, uid = real_db_tuple
    kwargs = dict(
        real_db=db,
        fetch_metadata=_fetch_metadata,
        fetch_full=_fetch_full,
        classify_fn=_classify,
        parse_fn=_parse,
        tag_batch=_tag,
        demand_batch=_demand,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    kwargs.update(overrides)
    (tmp_path / 'shadow').mkdir(exist_ok=True)
    return sca.run_class_audit(uid, '2025-09-01', '2025-10-01', **kwargs)


def test_end_to_end_scorecard(real_db, tmp_path):
    result = _run(real_db, tmp_path)
    card = result['scorecard']

    # welcome_back: teacher extracted. Which verdict is correct depends on
    # the resolution flag, so this asserts the CURRENT behaviour of the code
    # under test rather than pinning the defect: flag OFF, the write gate
    # blocks the signal (PARTIAL, the 2026-07-29 corpus finding); flag ON,
    # the kid resolves from the sender's school and the profile writes
    # (FULL). Pinning PARTIAL unconditionally would have made the fix look
    # like a regression.
    from attribution_rules import profile_signal_resolution_enabled
    wb = card['welcome_back']
    assert wb['tagged'] == 1
    if profile_signal_resolution_enabled():
        assert wb['counts'].get('EXTRACTED_FULL') == 1
        assert wb['counts'].get('EXTRACTED_PARTIAL', 0) == 0
    else:
        assert wb['counts']['EXTRACTED_PARTIAL'] == 1
        assert wb['examples']['EXTRACTED_PARTIAL'][0]['detail'][
            'write_gate_blocked'] is True

    # closure: extracted as event-only -> PARTIAL, receipt names the date.
    cl = card['closure']
    assert cl['counts']['EXTRACTED_PARTIAL'] == 1
    assert cl['examples']['EXTRACTED_PARTIAL'][0]['detail'][
        'as_event_only'] == ['2025-09-25']

    # activity_signup: scanner DROPPED it -> FAILED_CAPTURE with receipt.
    asu = card['activity_signup']
    assert asu['counts']['FAILED_CAPTURE'] == 1
    assert asu['examples']['FAILED_CAPTURE'][0]['id'] == 's1'

    # Untagged retail noise appears nowhere.
    assert all(r['id'] != 'noise' for r in result['emails'])

    assert result['audit_status'] == 'ok'
    assert result['counts']['tagged'] == 3
    assert result['counts']['captured'] == 2


def test_end_to_end_real_db_state_untouched(real_db, tmp_path):
    result = _run(real_db, tmp_path)
    assert result['safety']['state_untouched'] is True


def test_tag_batch_failure_degrades_not_crashes(real_db, tmp_path):
    def _boom(entries, model):
        raise RuntimeError('AI down')
    result = _run(real_db, tmp_path, tag_batch=_boom)
    assert result['audit_status'] == 'degraded'
    assert result['counts']['tag_batch_failures'] >= 1
    # No tags -> no rows, but the run completes and says so loudly.
    assert result['counts']['tagged'] == 0


def test_demand_batch_failure_marks_demand_failed(real_db, tmp_path):
    def _boom(entries, model):
        raise RuntimeError('AI down')
    result = _run(real_db, tmp_path, demand_batch=_boom)
    assert result['audit_status'] == 'degraded'
    wb = result['scorecard']['welcome_back']
    # Unmeasured, not a fake zero or a fake pass.
    assert wb['counts']['DEMAND_FAILED'] == 1
    assert wb['measurable'] == 0
    assert wb['full_rate'] is None


# ---------------------------------------------------------------------------
# The audit runs the SAME post-extraction pipeline production runs
# (2026-07-30 instrument fix). Before this, the audit scored raw
# _parse_batch output, so every parse_emails-only pass — completeness,
# party/camp/FIRST-SESSION backstops, routing, validators, dedup — was
# invisible to it: first_session read 0% on the corpus while the marking
# pass was live and proven in production. These fixtures mirror the two
# real corpus receipts (NYC Elite Oct 1 gymnastics: no event at all;
# Empire Sep 23: an event, nothing marked it FIRST).
# ---------------------------------------------------------------------------

_FS_ELITE_SENDER = 'NYC Elite Gymnastics <info@nycelitegymnastics.com>'
_FS_EMPIRE_SENDER = 'New York Empire Baseball <mailer@leagueapps.com>'

_FS_META = [
    {'id': 'e1', 'sender': _FS_ELITE_SENDER,
     'subject': 'Fall gymnastics classes begin next week',
     'snippet': 'classes begin Wednesday, October 1st',
     'date': 'Wed, 17 Sep 2025 09:00:00 -0400'},
    {'id': 'b1', 'sender': _FS_EMPIRE_SENDER,
     'subject': 'Event Reminder: After School Practice on Tuesday at 3:30 PM',
     'snippet': 'first practice of the season',
     'date': 'Tue, 16 Sep 2025 10:00:00 -0400'},
]

_FS_FULL = {
    'e1': {'id': 'e1', 'sender': _FS_ELITE_SENDER,
           'subject': 'Fall gymnastics classes begin next week',
           'body': ("We can't wait to see everyone back in the gym. "
                    "Fall gymnastics classes begin Wednesday, October 1st. "
                    "See you there!"),
           'date': 'Wed, 17 Sep 2025 09:00:00 -0400'},
    'b1': {'id': 'b1', 'sender': _FS_EMPIRE_SENDER,
           'subject': ('Event Reminder: After School Practice on Tuesday '
                       'at 3:30 PM'),
           'body': ('Our first practice of the season is Tuesday, '
                    'September 23 at 3:30 PM at Field 2.'),
           'date': 'Tue, 16 Sep 2025 10:00:00 -0400'},
}


def _fs_fetch_metadata(query, cap):
    return list(_FS_META)[:cap]


def _fs_fetch_full(scanner, ids):
    return [_FS_FULL[i] for i in ids if i in _FS_FULL]


def _fs_classify(scanner, meta):
    return [m['id'] for m in meta], [], {}


def _fs_parse(parser, chunk):
    # Mirrors the corpus shape: NO event for the Elite email (was
    # EXTRACTED_NONE), a plain unmarked event for Empire (was
    # EXTRACTED_PARTIAL). The pipeline's first-session pass must repair both.
    out = {'events': [], 'action_items': [], 'schedule_changes': [],
           'items_to_bring': [], 'kid_profile_signals': []}
    for i, em in enumerate(chunk, 1):
        if em['id'] == 'b1':
            out['events'].append({'title': 'After School Practice',
                                  'date': '2025-09-23',
                                  'source_email_num': i})
    return out


def _fs_tag(entries, model):
    return {'emails': [{'email_index': i, 'classes': ['first_session']}
                       for i, _ in enumerate(entries, 1)]}


def _fs_demand(entries, model):
    rows = []
    for i, e in enumerate(entries, 1):
        subj = (e.get('subject') or '').lower()
        rows.append({'email_index': i, 'teacher_names': [],
                     'kid_named_in_body': False, 'phase_in_dates': [],
                     'closure_dates': [], 'signup_deadline': None,
                     'season_start_date': None, 'recurring_slot': None,
                     'first_session_date': ('2025-10-01'
                                            if 'gymnastics' in subj
                                            else '2025-09-23')})
    return {'emails': rows}


def _fs_run(real_db_tuple, tmp_path):
    return _run(real_db_tuple, tmp_path,
                fetch_metadata=_fs_fetch_metadata,
                fetch_full=_fs_fetch_full,
                classify_fn=_fs_classify,
                parse_fn=_fs_parse,
                tag_batch=_fs_tag,
                demand_batch=_fs_demand)


def test_first_session_scores_full_through_the_audit_path(
        real_db, tmp_path, monkeypatch):
    """With FIRST_SESSION_MARKING on (prod state), BOTH corpus shapes now
    score EXTRACTED_FULL through the audit path — the mint (Elite) and the
    mark (Empire) happen in the shared pipeline the audit now runs. The Oct 1
    minted event also proves the replay clock: the pipeline's past-date
    filter ran in the corpus's own era instead of dropping every 2025 row."""
    monkeypatch.setenv('FIRST_SESSION_MARKING', '1')
    result = _fs_run(real_db, tmp_path)
    fs = result['scorecard']['first_session']
    assert fs['tagged'] == 2
    assert fs['counts']['EXTRACTED_FULL'] == 2, fs
    assert fs['full_rate'] == 1.0
    # Provenance: the run says which pipeline it measured.
    assert result['pipeline']['post_extraction'] == 'production'
    assert result['pipeline']['as_of_date'] == '2025-09-17'


def test_first_session_flag_off_still_reads_the_gap(
        real_db, tmp_path, monkeypatch):
    """Flag OFF: the audit honestly reports what production would ship —
    the Elite email extracts nothing (NONE) and the Empire event exists but
    is unmarked (PARTIAL). Same fixtures, only the flag differs."""
    monkeypatch.delenv('FIRST_SESSION_MARKING', raising=False)
    result = _fs_run(real_db, tmp_path)
    fs = result['scorecard']['first_session']
    assert fs['counts']['EXTRACTED_NONE'] == 1
    assert fs['counts']['EXTRACTED_PARTIAL'] == 1
    assert fs['counts']['EXTRACTED_FULL'] == 0


def test_audit_real_db_untouched_with_pipeline(real_db, tmp_path,
                                               monkeypatch):
    """The shared pipeline (which can touch learned-sender tables etc.)
    still only ever writes to the SHADOW db — the read-only contract holds."""
    monkeypatch.setenv('FIRST_SESSION_MARKING', '1')
    result = _fs_run(real_db, tmp_path)
    assert result['safety']['state_untouched'] is True


# 2026-07-30 instrument-gap regression: the scorer's resolver reads REAL-db
# binding stores.
#
# _seed_shadow_db copies children/watched_senders/priorities but NEVER
# sender_kid_bindings or learned_senders, so a shadow-backed resolver
# structurally abstains on any sender whose domain does not literally name
# the kid's school. That is the real ECFS shape (sshugar@ecfs.org vs
# school='Ethical Culture Fieldston School'): the live GAP 1a fix resolves it
# via the learned school binding in the customer's real DB, but the audit
# scored it write_gate_blocked and reported welcome_back 0% — while the
# pre-existing e2e fixture kept passing because its office@dalton.org sender
# resolves via the school-NAME-in-sender path, which needs no stores at all.
# These tests pin the ECFS shape: bindings live ONLY in the real DB, and the
# audit must still see the resolution.
# ---------------------------------------------------------------------------

_ECFS_META = [
    {'id': 'wb-ecfs', 'sender': 'Sarah Shugar <sshugar@ecfs.org>',
     'subject': '1S Update — welcome back!',
     'snippet': 'Welcome to 1S! A note from your class teacher',
     'date': 'Fri, 5 Sep 2025 09:00:00 -0400'},
]

_ECFS_FULL = {
    'wb-ecfs': {'id': 'wb-ecfs',
                'sender': 'Sarah Shugar <sshugar@ecfs.org>',
                'subject': '1S Update — welcome back!',
                'body': "Welcome back! Your child's teacher is Ms. Shugar.",
                'date': 'Fri, 5 Sep 2025 09:00:00 -0400'},
}


def _ecfs_parse(parser, chunk):
    out = {'events': [], 'action_items': [], 'schedule_changes': [],
           'items_to_bring': [], 'kid_profile_signals': []}
    for i, em in enumerate(chunk, 1):
        if em['id'] == 'wb-ecfs':
            # The mail-merged shape: teacher extracted, kid never named.
            out['kid_profile_signals'].append(
                {'child': 'Unknown', 'teacher': 'Ms. Shugar',
                 'source_email_num': i})
    return out


def _ecfs_demand(entries, model):
    rows = []
    for i, e in enumerate(entries, 1):
        rows.append({'email_index': i, 'teacher_names': ['Sarah Shugar'],
                     'kid_named_in_body': False, 'phase_in_dates': [],
                     'closure_dates': [], 'signup_deadline': None,
                     'season_start_date': None, 'recurring_slot': None,
                     'first_session_date': None})
    return {'emails': rows}


@pytest.fixture
def ecfs_real_db(tmp_path):
    """SINGLE kid at ECFS — the shape where the resolver CAN fire (mechanism
    proof). Fact-corrected 2026-07-30: Shugar teaches Jack, not Lucie."""
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-2',
                         display_name='Sam Parent')
    # School name shares NO token with the sender domain, so the
    # school-name-in-sender path cannot fire. Only the learned binding can.
    db.add_child(uid, name='Jack',
                 school='Ethical Culture Fieldston School', grade=1)
    db.upsert_learned_sender(
        uid, 'ecfs.org', 'school:Ethical Culture Fieldston School')
    return db, uid


@pytest.fixture
def ecfs_two_kid_db(tmp_path):
    """The founder's REAL household shape (prod-verified 2026-07-30): BOTH
    kids at ECFS (Jack grade 1, Lucie Pre-K grade -1), learned school binding
    present. The exactly-one rule abstains here BY DESIGN, so the audit must
    report write_gate_blocked even with the flag on and the instrument fixed.
    Grade-scoped resolution (proposed, unbuilt) is what would resolve it."""
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-3',
                         display_name='Sam Parent')
    db.add_child(uid, name='Jack',
                 school='Ethical Culture Fieldston School', grade=1)
    db.add_child(uid, name='Lucie',
                 school='Ethical Culture Fieldston School', grade=-1)
    db.upsert_learned_sender(
        uid, 'ecfs.org', 'school:Ethical Culture Fieldston School')
    return db, uid


def _run_ecfs(real_db_tuple, tmp_path):
    db, uid = real_db_tuple
    (tmp_path / 'shadow').mkdir(exist_ok=True)
    return sca.run_class_audit(
        uid, '2025-09-01', '2025-10-01',
        real_db=db,
        fetch_metadata=lambda q, cap: list(_ECFS_META)[:cap],
        fetch_full=lambda sc, ids: [_ECFS_FULL[i] for i in ids
                                    if i in _ECFS_FULL],
        classify_fn=lambda sc, meta: ([m['id'] for m in meta], [], {}),
        parse_fn=_ecfs_parse,
        tag_batch=lambda entries, mdl: {'emails': [
            {'email_index': i, 'classes': ['welcome_back']}
            for i in range(1, len(entries) + 1)]},
        demand_batch=_ecfs_demand,
        shadow_dir=str(tmp_path / 'shadow'),
    )


def test_resolver_reads_real_db_bindings_flag_on(ecfs_real_db, tmp_path,
                                                 monkeypatch):
    monkeypatch.setenv('PROFILE_SIGNAL_KID_RESOLUTION_ENABLED', '1')
    result = _run_ecfs(ecfs_real_db, tmp_path)
    wb = result['scorecard']['welcome_back']
    assert wb['counts']['EXTRACTED_FULL'] == 1, wb
    assert wb['full_rate'] == 1.0
    # Receipts: extracted, writable, and resolved (unknown child -> kid).
    row = result['emails'][0]['results']['welcome_back']['detail']
    assert row['teacher_signal_extracted'] is True
    assert row['teacher_signal_would_write'] is True
    assert row['teacher_signal_kid_resolved'] is True
    # The run must SAY which stores it measured against.
    assert result['flags']['profile_signal_kid_resolution'] is True
    assert result['flags']['profile_resolver_reads'] == 'real_db'
    # Read-only: two SELECTs per signal, real DB untouched.
    assert result['safety']['state_untouched'] is True


def test_resolver_flag_off_still_reports_write_gate_blocked(
        ecfs_real_db, tmp_path, monkeypatch):
    monkeypatch.delenv('PROFILE_SIGNAL_KID_RESOLUTION_ENABLED',
                       raising=False)
    result = _run_ecfs(ecfs_real_db, tmp_path)
    wb = result['scorecard']['welcome_back']
    assert wb['counts']['EXTRACTED_PARTIAL'] == 1
    detail = wb['examples']['EXTRACTED_PARTIAL'][0]['detail']
    assert detail['write_gate_blocked'] is True
    assert result['flags']['profile_signal_kid_resolution'] is False


def test_two_kids_same_school_abstains_even_with_flag_and_fixed_instrument(
        ecfs_two_kid_db, tmp_path, monkeypatch):
    """The truth the corpus re-run will show for the founder's household:
    instrument fixed AND flag on AND binding present, the resolver still
    abstains (two kids, one school -> multi_kid_school). welcome_back stays
    PARTIAL / write_gate_blocked. Pinned so nobody 'fixes' the audit into
    overclaiming, and so the abstain shows up as a receipt, not a mystery."""
    monkeypatch.setenv('PROFILE_SIGNAL_KID_RESOLUTION_ENABLED', '1')
    result = _run_ecfs(ecfs_two_kid_db, tmp_path)
    wb = result['scorecard']['welcome_back']
    assert wb['counts']['EXTRACTED_FULL'] == 0
    assert wb['counts']['EXTRACTED_PARTIAL'] == 1
    detail = wb['examples']['EXTRACTED_PARTIAL'][0]['detail']
    assert detail['teacher_signal_extracted'] is True
    assert detail['teacher_signal_would_write'] is False
    assert detail['write_gate_blocked'] is True
    assert result['flags']['profile_signal_kid_resolution'] is True
    assert result['flags']['profile_resolver_reads'] == 'real_db'
