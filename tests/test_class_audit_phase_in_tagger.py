"""CLASS_AUDIT_PHASE_IN_FLOOR — the ~0% phase_in fleet number was a broken
RULER, not a broken pipeline.

THE TRACE (2026-08-02; receipts in september_class_audit._phase_in_floor_
enabled). The 46-user fleet run over 2026-07-01..07-31
reported phase_in tagged=6, measurable=2, EXTRACTED_FULL=0 across the ENTIRE
fleet. For ONE PAYING HOUSEHOLD it reported phase_in tagged=0 — while the
digest census for that same window carries that household's Kindergarten
phase-in schedule as real dated rows ("Review Kindergarten 2026 transition schedule attachment
and arrange pick-up/drop-off for Sept 10-16"). The email was in the window,
captured, and extracted. The TAGGER never put it in the class, so the grader
had nothing to grade and the denominator stayed empty.

Two mechanisms, both in the tagging stage:

  1. The tag pass is ONE snippet-only model call with no deterministic floor,
     and its phase_in bullet names only "staggered-start / phase-in" — two
     phrases schools rarely write. The anchor specimen's own words are
     "Transition Schedule".
  2. A tag batch that raises `continue`s, so 20 emails get no tags at all
     (the anchor run: "tag_batch_14: JSONDecodeError"), and build_scorecard
     still prints a confident tagged=0 for every class.

What is guarded here: flag semantics; the widened prompt bullet reaching the
real API seam; the pure floor comparator in BOTH directions (the real
Kindergarten specimen and the full vocabulary tag; a welcome-back letter, a
snow-day closure and a sports registration do NOT); the end-to-end flip on a
model that returns no classes; floor recovery of a FAILED tag batch plus the
new unmeasured-email count; and the instrument boundary — no production
module imports this file.
"""

import types

import pytest

import september_class_audit as sca
from database import Database


def _set_flag(monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)


# ---------------------------------------------------------------------------
# Flag semantics (house env_flag idiom)
# ---------------------------------------------------------------------------

def test_flag_env_semantics(monkeypatch):
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', None)
    assert sca._phase_in_floor_enabled() is False
    for off in ('', '0', 'false', 'no', 'off', 'garbage'):
        _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', off)
        assert sca._phase_in_floor_enabled() is False, off
    for on in ('1', 'true', 'yes', 'on'):
        _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', on)
        assert sca._phase_in_floor_enabled() is True, on


# ---------------------------------------------------------------------------
# The prompt half of the fix
# ---------------------------------------------------------------------------

def test_flag_off_sends_the_historical_prompt_bytes(monkeypatch):
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', None)
    assert sca._tag_system() == sca._TAG_SYSTEM


def test_flag_on_widens_only_the_phase_in_bullet(monkeypatch):
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    prompt = sca._tag_system()
    assert prompt != sca._TAG_SYSTEM
    low = prompt.lower()
    for phrase in ('transition schedule', 'staggered entry', 'gradual entry',
                   'soft start', 'ramp-up week', 'orientation week',
                   'first-week schedule'):
        assert phrase in low, phrase
    # The other four class definitions must be untouched — this is a recall
    # fix for one class, not a rewrite of the taxonomy.
    def _bullet(text, name):
        i = text.index(name)
        j = text.find('\n- ', i)
        return text[i:(j if j > 0 else text.index('\n\n', i))]

    for bullet in ('- welcome_back:', '- closure:', '- activity_signup:',
                   '- first_session:'):
        assert _bullet(sca._TAG_SYSTEM, bullet) == _bullet(prompt, bullet)


class _PromptCapture:
    def __init__(self, seen):
        self.seen = seen
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.seen.append(kwargs['messages'][0]['content'])
        return types.SimpleNamespace(content=[types.SimpleNamespace(
            text='{"emails": []}')])


def test_widened_prompt_reaches_the_real_api_seam(monkeypatch):
    """The prompt is selected at CALL time inside _default_tag_batch, so a
    Render env flip works without a redeploy — same contract as every other
    flag in the file."""
    seen = []
    entries = [{'subject': 'Kindergarten 2026 Transition Schedule',
                'sender': 'Riverbend Elementary <office@riverbendelementary.org>',
                'snippet': 'Attached please find the schedule.'}]
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', None)
    sca._default_tag_batch(entries, 'm', client=_PromptCapture(seen))
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    sca._default_tag_batch(entries, 'm', client=_PromptCapture(seen))
    # A marker from the widened bullet that the fixture email cannot supply.
    assert 'ramp-up week' not in seen[0].lower()
    assert 'ramp-up week' in seen[1].lower()


# ---------------------------------------------------------------------------
# The pure floor comparator — RECALL
# ---------------------------------------------------------------------------
#
# THE ANCHOR SPECIMEN, de-identified (public repo). One paying household,
# July 2026 window: her child's Kindergarten phase-in schedule from the
# school, with the day grid in a PDF and only a cover note in the body.
# Production extracted it correctly; the audit tagged it phase_in zero times.
# Only the SUBJECT SHAPE is load-bearing and it is reproduced verbatim.

_KINDERGARTEN_SUBJECT = 'Kindergarten 2026 Transition Schedule'
_KINDERGARTEN_SENDER = 'Riverbend Elementary <office@riverbendelementary.org>'
_KINDERGARTEN_SNIPPET = (
    'Dear Kindergarten Families, We are looking forward to welcoming your '
    'child in September. Attached is the transition schedule for the start '
    'of the school year, along with drop-off and pick-up times for each day.')


def test_the_real_kindergarten_specimen_tags():
    sigs = sca.phase_in_floor_signals(
        _KINDERGARTEN_SUBJECT, _KINDERGARTEN_SNIPPET, _KINDERGARTEN_SENDER)
    assert 'transition_schedule' in sigs


def test_the_subject_alone_is_enough_for_the_specimen():
    """An attachment-borne grid can leave the snippet almost empty; the class
    still has to be recognized from the subject line."""
    assert sca.phase_in_floor_signals(_KINDERGARTEN_SUBJECT, '',
                                      _KINDERGARTEN_SENDER)


def test_founder_pre_k_specimen_tags():
    # "Pre-K Group A Transition 2026 Schedule" — the OTHER real phase-in email
    # in the corpus (the founder's own, sender de-identified). The model DID
    # tag this one; the floor must reach it independently, or the floor is
    # tuned to a single specimen.
    assert sca.phase_in_floor_signals(
        'Pre-K Group A Transition 2026 Schedule',
        'Your child is in GROUP A.',
        'Pre-K Office <prek@riverbendelementary.org>')


@pytest.mark.parametrize('subject,snippet', [
    ('Kindergarten Staggered Start', 'Please see the dates below.'),
    ('Staggered entry information', 'for our new kindergarten students.'),
    ('Gradual Entry Schedule', 'Your child will attend as follows.'),
    ('Phase-In Schedule 2026', 'For the first two weeks of school.'),
    ('Phase in schedule', 'for our incoming preschool students.'),
    ('Phased start for Pre-K', 'Details for our new families.'),
    ('Soft start week', 'A gentle beginning for our kindergarteners.'),
    ('Ramp-up week details', 'For students new to the school.'),
    ('Orientation Week for New Students', 'School begins the week after.'),
    ('First week schedule', 'Kindergarten families, please note the times.'),
    ('Easing into Kindergarten', 'How the first days will work.'),
    ('Welcome to Pre-K',
     'Half days for the first week of school, then full days.'),
    ('September start',
     'Your child attends on these days during the first week; students come '
     'in small groups.'),
    ('K start dates',
     'Students will attend on their assigned days for the first few days.'),
])
def test_the_real_linguistic_surface_of_phase_in_tags(subject, snippet):
    assert sca.phase_in_floor_signals(subject, snippet,
                                      'office@somewhereschool.org'), subject


# ---------------------------------------------------------------------------
# The pure floor comparator — PRECISION
# ---------------------------------------------------------------------------
#
# An over-tagging ruler is exactly as useless as an under-tagging one: it pads
# the denominator with mail that was never phase_in and the class score goes
# wrong in the other direction.

_WELCOME_BACK = (
    'Welcome Back to Oak Elementary!',
    "We can't wait to see everyone on Tuesday, September 8. Your child's "
    "teacher this year is Ms. Chen in Room 12. The supply list is attached; "
    "please send it in on the first day of school.",
    'Oak Elementary <office@oakelementary.org>')

_CLOSURE = (
    'School Closed Tomorrow - Snow Day',
    'Due to the forecast, Oak Elementary will be closed on Wednesday, '
    'January 8. All after-school activities are cancelled and there will be '
    'an early dismissal today at noon.',
    'Oak Elementary <office@oakelementary.org>')

_SPORTS_SIGNUP = (
    'Fall Soccer Registration Now Open',
    'Register your player for the fall season. The season starts Saturday, '
    'September 13 and teams practice Tuesdays at 4pm. Registration closes '
    'September 5.', 'Riverside Youth Soccer <info@riversidesoccer.org>')


@pytest.mark.parametrize('case', [_WELCOME_BACK, _CLOSURE, _SPORTS_SIGNUP],
                         ids=['welcome_back', 'closure', 'activity_signup'])
def test_the_three_negatives_do_not_tag(case):
    subject, snippet, sender = case
    assert sca.phase_in_floor_signals(subject, snippet, sender) == []


@pytest.mark.parametrize('subject,snippet', [
    # A ramp word with no first-week context is ordinary school mail.
    ('Half day Friday', 'Dismissal for all students is at 12:00pm.'),
    ('Modified schedule Thursday', 'Parent-teacher conferences.'),
    # A first-week word with no ramp is welcome_back, not phase_in.
    ('First day of school is September 8', 'We can\'t wait to see you.'),
    ('Beginning of the school year', 'A note from the principal.'),
    # "Transition" without a schedule noun beside it is not the class.
    ('Transition to Middle School', 'An evening for 5th grade families.'),
    ('Kindergarten Transition Meeting', 'Join us in the auditorium.'),
    # Group language alone (classroom groups) is not a ramp calendar.
    ('Reading groups', 'Students will work in small groups this term.'),
])
def test_near_misses_do_not_tag(subject, snippet):
    assert sca.phase_in_floor_signals(subject, snippet,
                                      'office@oakelementary.org') == []


def test_context_gate_keeps_non_school_mail_out():
    """The vocabulary is generic English; without school/child context a
    vendor email would pad the denominator."""
    assert sca.phase_in_floor_signals(
        'Billing update', 'We will phase in the new invoicing system in '
        'October.', 'Acme Billing <billing@acmecorp.com>') == []


def test_floor_is_pure_and_never_raises_on_junk():
    for args in ((None, None, None), ('', '', ''), (123, [], {})):
        assert sca.phase_in_floor_signals(*args) == []


# ---------------------------------------------------------------------------
# End-to-end offline run — the measured failure, then the flip
# ---------------------------------------------------------------------------

_META = [
    {'id': 'k1', 'sender': _KINDERGARTEN_SENDER,
     'subject': _KINDERGARTEN_SUBJECT, 'snippet': _KINDERGARTEN_SNIPPET,
     'date': 'Wed, 16 Jul 2026 09:00:00 -0400', 'labelIds': []},
    {'id': 'wb', 'sender': _WELCOME_BACK[2], 'subject': _WELCOME_BACK[0],
     'snippet': _WELCOME_BACK[1],
     'date': 'Thu, 17 Jul 2026 09:00:00 -0400', 'labelIds': []},
    {'id': 'cl', 'sender': _CLOSURE[2], 'subject': _CLOSURE[0],
     'snippet': _CLOSURE[1],
     'date': 'Fri, 18 Jul 2026 09:00:00 -0400', 'labelIds': []},
    {'id': 'sp', 'sender': _SPORTS_SIGNUP[2], 'subject': _SPORTS_SIGNUP[0],
     'snippet': _SPORTS_SIGNUP[1],
     'date': 'Sat, 19 Jul 2026 09:00:00 -0400', 'labelIds': []},
]

# The five ramp days production actually returned, with the day-distinct
# titles the real specimen carries. Titles are deliberately NOT
# "Transition Day 1..5": the shared post-extraction pipeline's title dedup
# folds that shape into one row, which is a real (separately tracked) grid
# defect and would make this a test about dedup instead of about tagging.
_RAMP = [
    ('2026-09-10', 'Kindergarten Transition - Group A morning session'),
    ('2026-09-11', 'Kindergarten Transition - Whole Group with lunch'),
    ('2026-09-14', 'Kindergarten Orientation for Parents'),
    ('2026-09-15', 'Kindergarten shortened day, no lunch'),
    ('2026-09-16', 'Kindergarten first full day of school'),
]
_RAMP_DATES = [d for d, _t in _RAMP]


def _fetch_metadata(query, cap):
    return [dict(m) for m in _META][:cap]


def _fetch_full(scanner, ids):
    by_id = {m['id']: m for m in _META}
    return [{'id': i, 'sender': by_id[i]['sender'],
             'subject': by_id[i]['subject'], 'body': by_id[i]['snippet'],
             'date': by_id[i]['date']} for i in ids if i in by_id]


def _classify_keep_all(scanner, meta):
    return [m['id'] for m in meta], [], {}


def _parse_the_ramp(parser, chunk):
    """Production's real behavior on the specimen: the ramp days come back as
    dated events. The pipeline is NOT the thing under test here — the tagger
    is — so this is pinned rather than modelled."""
    events = []
    num = next((i for i, e in enumerate(chunk, 1) if e.get('id') == 'k1'), 0)
    if num:
        events = [{'title': t, 'date': d, 'source_email_num': num}
                  for d, t in _RAMP]
    return {'events': events, 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}


def _tag_model_says_nothing(entries, model):
    """The OBSERVED tagger behavior on the anchor corpus: the snippet-only
    model returned no classes for the Kindergarten transition email."""
    return {'emails': [{'email_index': i, 'classes': []}
                       for i in range(1, len(entries) + 1)]}


def _tag_batch_explodes(entries, model):
    raise ValueError('Expecting value: line 1 column 1 (char 0)')


_NULL_DEMANDS = {'teacher_names': [], 'kid_named_in_body': False,
                 'phase_in_dates': [], 'family_group': None,
                 'phase_in_grid': [], 'closure_dates': [],
                 'signup_deadline': None, 'season_start_date': None,
                 'recurring_slot': None, 'first_session_date': None}


def _demand_from_body(entries, model):
    rows = []
    for i, e in enumerate(entries, 1):
        row = dict(_NULL_DEMANDS, email_index=i)
        if 'Transition Schedule' in (e.get('subject') or ''):
            row['phase_in_dates'] = list(_RAMP_DATES)
        rows.append(row)
    return {'emails': rows}


@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    db.add_child(uid, name='Robin', school='Riverbend Elementary', grade=0)
    return db, uid


def _run(real_db_tuple, tmp_path, **overrides):
    db, uid = real_db_tuple
    kwargs = dict(
        real_db=db,
        fetch_metadata=_fetch_metadata,
        fetch_full=_fetch_full,
        classify_fn=_classify_keep_all,
        parse_fn=_parse_the_ramp,
        tag_batch=_tag_model_says_nothing,
        demand_batch=_demand_from_body,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    kwargs.update(overrides)
    (tmp_path / 'shadow').mkdir(exist_ok=True)
    return sca.run_class_audit(uid, '2026-07-01', '2026-07-31', **kwargs)


def _row(result, gmail_id):
    for row in result['emails']:
        if row['id'] == gmail_id:
            return row
    return None


def test_flag_off_pins_the_measurement_failure(real_db, tmp_path, monkeypatch):
    """Today's number, reproduced: the extraction is RIGHT (five dated ramp
    days) and phase_in still reads tagged=0 with a null rate. This is the
    fleet's ~0% — nothing was graded because nothing was tagged."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', None)
    result = _run(real_db, tmp_path)
    assert len(result['emails']) == 0
    card = result['scorecard']['phase_in']
    assert card['tagged'] == 0
    assert card['measurable'] == 0
    assert card['full_rate'] is None
    assert result['counts']['extracted_events'] == len(_RAMP_DATES)
    assert result['counts']['phase_in_floor_added'] == 0
    assert result['flags']['class_audit_phase_in_floor'] is False


def test_flag_on_tags_and_grades_the_real_specimen(real_db, tmp_path,
                                                   monkeypatch):
    """THE FLIP. Same corpus, same extraction, same model answer: the class is
    now recognized, so the grader can finally see that production got it
    right."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    result = _run(real_db, tmp_path)
    card = result['scorecard']['phase_in']
    assert card['tagged'] == 1
    assert card['measurable'] == 1
    assert card['counts']['EXTRACTED_FULL'] == 1
    assert card['full_rate'] == 1.0
    assert result['counts']['phase_in_floor_added'] == 1
    assert result['flags']['class_audit_phase_in_floor'] is True
    # Receipts: WHY this email is in the denominator.
    assert _row(result, 'k1')['phase_in_floor_signals'] == [
        'transition_schedule']


def test_flag_on_leaves_the_three_negatives_untagged(real_db, tmp_path,
                                                     monkeypatch):
    """Precision, end to end: the welcome-back letter, the snow-day closure
    and the soccer registration must not enter the phase_in denominator."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    result = _run(real_db, tmp_path)
    assert [r['id'] for r in result['emails']] == ['k1']
    for gid in ('wb', 'cl', 'sp'):
        assert _row(result, gid) is None, gid
    assert result['scorecard']['totals']['emails_tagged_any_class'] == 1


def test_floor_never_overrides_what_the_model_tagged(real_db, tmp_path,
                                                     monkeypatch):
    """Recall only. A model tag is never dropped or reordered by the floor;
    phase_in is appended, and only when the signals are there."""
    def _tag_everything_closure(entries, model):
        return {'emails': [{'email_index': i, 'classes': ['closure']}
                           for i in range(1, len(entries) + 1)]}

    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    result = _run(real_db, tmp_path, tag_batch=_tag_everything_closure)
    assert _row(result, 'k1')['classes'] == ['closure', 'phase_in']
    for gid in ('wb', 'cl', 'sp'):
        assert _row(result, gid)['classes'] == ['closure'], gid
    assert result['counts']['phase_in_floor_added'] == 1


def test_failed_tag_batch_is_counted_not_silently_zero(real_db, tmp_path,
                                                       monkeypatch):
    """The anchor run died on tag_batch_14 and still published a per-class
    scorecard. tagged=0 beside a positive tag_unmeasured_emails is UNMEASURED,
    and the payload now says so."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', None)
    result = _run(real_db, tmp_path, tag_batch=_tag_batch_explodes)
    assert result['audit_status'] == 'degraded'
    assert result['counts']['tag_batch_failures'] == 1
    assert result['counts']['tag_unmeasured_emails'] == len(_META)
    assert result['scorecard']['phase_in']['tagged'] == 0


def test_floor_recovers_emails_a_failed_tag_batch_dropped(real_db, tmp_path,
                                                          monkeypatch):
    """The floor runs over ALL in-window mail after the batch loop, so a dead
    batch no longer exempts a phase-in email from the audit entirely."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    result = _run(real_db, tmp_path, tag_batch=_tag_batch_explodes)
    assert result['counts']['tag_unmeasured_emails'] == len(_META)
    assert result['scorecard']['phase_in']['tagged'] == 1
    assert result['counts']['phase_in_floor_added'] == 1


def test_floor_failure_is_fail_open(real_db, tmp_path, monkeypatch):
    """A broken comparator must degrade to today's tagger, never crash a run
    that is already the only honest number we have."""
    def _boom(*a, **kw):
        raise RuntimeError('regex exploded')

    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    monkeypatch.setattr(sca, 'phase_in_floor_signals', _boom)
    result = _run(real_db, tmp_path)
    assert result['scorecard']['phase_in']['tagged'] == 0
    assert result['counts']['phase_in_floor_added'] == 0


def test_real_db_state_untouched(real_db, tmp_path, monkeypatch):
    _set_flag(monkeypatch, 'CLASS_AUDIT_PHASE_IN_FLOOR', '1')
    assert _run(real_db, tmp_path)['safety']['state_untouched'] is True


# ---------------------------------------------------------------------------
# The instrument boundary
# ---------------------------------------------------------------------------

def test_no_production_module_imports_the_audit_harness():
    """This file is a RULER. Nothing on the path that builds a customer's
    digest may import it, so a tagger change can never move a delivered byte.
    web_server.py is allowed (the /admin route), and it imports lazily inside
    the admin handlers."""
    import os
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rx = re.compile(r'^\s*(?:import|from)\s+september_class_audit\b', re.M)
    offenders = []
    for name in sorted(os.listdir(root)):
        if not name.endswith('.py') or name in ('september_class_audit.py',
                                                'web_server.py'):
            continue
        with open(os.path.join(root, name), encoding='utf-8',
                  errors='replace') as fh:
            if rx.search(fh.read()):
                offenders.append(name)
    assert offenders == []
