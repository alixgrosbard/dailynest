"""CLASS_AUDIT_EXONERATE_DROPPED — the Tennis Innovators FAILED_CAPTURE was a
measurement artifact, and this flag lets the audit prove it per email.

THE TRACE (2026-07-30, receipts in the flag docstring,
september_class_audit._exonerate_dropped_enabled):

The post-YOUTH_SPORT_CLASSIFIER_FIX corpus run STILL scored
programs@tennisinnovators.com "You're all set" (gmail 19983543c7c012ed) as
activity_signup FAILED_CAPTURE. Fetching the actual body showed a Klaviyo
marketing blast for the provider's ADULT drop-in program ("COMMITTED TO YOUR
FLEXIBILITY", Calendly booking links, unsubscribe footer) — no kid, no
registration fact, no date. The household has NO tennis enrollment registered
(children.activities and kid_profiles.current_activities both checked in
prod). The AI classifier rejected it CORRECTLY, in both flag states.

The instrument bug: the tag pass reads a 300-char snippet and its own prompt
promises "a later full-body pass verifies" — but the demand pass only ever ran
on CAPTURED emails, and score_email_class condemned every tagged-but-dropped
email as FAILED_CAPTURE with detail {}. A correctly-dropped marketing blast
was therefore an unfixable capture failure on the scorecard.

What is guarded here: flag semantics; the scorer's new not-captured branch
(exonerate only with body-level proof, FAILED_CAPTURE stays the conservative
default AND the verdict for a drop that lost real facts); flag-off behavior
unchanged; scorecard math; the faithful tennis fixture flipping
FAILED_CAPTURE -> DROPPED_NO_DEMANDS end-to-end; and — through the audit's OWN
classify path — that YOUTH_SPORT_CLASSIFIER_FIX actually reaches the
classifier prompt during an audit run and that the shadow-DB seed carries the
registered activities into the prompt's USER CONTEXT block (the two
instrumentation questions this trace had to answer first).
"""

import json
import types

import pytest

import september_class_audit as sca
import smart_scanner as ss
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
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', None)
    assert sca._exonerate_dropped_enabled() is False
    for off in ('', '0', 'false', 'no', 'off', 'garbage'):
        _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', off)
        assert sca._exonerate_dropped_enabled() is False, off
    for on in ('1', 'true', 'yes', 'on'):
        _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', on)
        assert sca._exonerate_dropped_enabled() is True, on


# ---------------------------------------------------------------------------
# Pure scorer — the not-captured branch
# ---------------------------------------------------------------------------

def _extracted(**kw):
    base = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}
    base.update(kw)
    return base


_NULL_DEMANDS = {'teacher_names': [], 'kid_named_in_body': False,
                 'phase_in_dates': [], 'closure_dates': [],
                 'signup_deadline': None, 'season_start_date': None,
                 'recurring_slot': None, 'first_session_date': None}


def test_dropped_without_demands_dict_stays_failed_capture():
    """The conservative default (and the flag-off caller contract): no
    body-level ground truth -> FAILED_CAPTURE with empty detail, byte-for-byte
    the historical verdict."""
    for cls in sca.SEPTEMBER_CLASSES:
        r = sca.score_email_class(cls, None, {}, captured=False)
        assert r == {'verdict': 'FAILED_CAPTURE', 'detail': {}}


def test_dropped_with_empty_demands_is_exonerated():
    """The tennis shape: the full body demands nothing for the tagged class
    -> DROPPED_NO_DEMANDS, never FAILED_CAPTURE."""
    for cls in sca.SEPTEMBER_CLASSES:
        r = sca.score_email_class(cls, dict(_NULL_DEMANDS), {},
                                  captured=False)
        assert r['verdict'] == 'DROPPED_NO_DEMANDS', cls


def test_dropped_with_real_demands_stays_failed_capture_with_receipts():
    """A TRUE capture failure — the drop lost demanded facts — must not be
    exonerated, and the detail must now say what was lost."""
    demands = dict(_NULL_DEMANDS, signup_deadline='2025-09-05',
                   season_start_date='2025-09-13',
                   recurring_slot='Saturdays 9:00am')
    r = sca.score_email_class('activity_signup', demands, {}, captured=False)
    assert r['verdict'] == 'FAILED_CAPTURE'
    assert r['detail']['dropped_with_demands'] is True
    assert r['detail']['demanded'] == {'deadline': True, 'start': True,
                                       'slot': True}


def test_dropped_demand_thresholds_mirror_the_captured_branches():
    """_class_demanded must apply the SAME bars the captured branches do —
    a single phase-in date is not a ramp on either path."""
    one_date = dict(_NULL_DEMANDS, phase_in_dates=['2025-09-03'])
    r = sca.score_email_class('phase_in', one_date, {}, captured=False)
    assert r['verdict'] == 'DROPPED_NO_DEMANDS'
    two_dates = dict(_NULL_DEMANDS,
                     phase_in_dates=['2025-09-03', '2025-09-04'])
    r = sca.score_email_class('phase_in', two_dates, {}, captured=False)
    assert r['verdict'] == 'FAILED_CAPTURE'
    assert r['detail']['dates_demanded'] == ['2025-09-03', '2025-09-04']
    # closure: one date IS a demand (same as the captured branch).
    one_closure = dict(_NULL_DEMANDS, closure_dates=['2025-09-25'])
    r = sca.score_email_class('closure', one_closure, {}, captured=False)
    assert r['verdict'] == 'FAILED_CAPTURE'


def test_captured_paths_are_untouched():
    """The captured-side verdicts must not move at all."""
    r = sca.score_email_class('closure', None, _extracted(), captured=True)
    assert r['verdict'] == 'DEMAND_FAILED'
    r = sca.score_email_class('activity_signup', dict(_NULL_DEMANDS),
                              _extracted(), captured=True)
    assert r['verdict'] == 'NO_DEMANDS'


# ---------------------------------------------------------------------------
# Scorecard math
# ---------------------------------------------------------------------------

def test_scorecard_excludes_exonerated_from_measurable_and_keeps_receipts():
    rows = [
        {'id': 'a', 'subject': 'Register by 9/5', 'sender': 'x@y.org',
         'results': {'activity_signup': {'verdict': 'EXTRACTED_FULL',
                                         'detail': {}}}},
        {'id': 'tennis', 'subject': "You're all set",
         'sender': 'programs@tennisinnovators.com',
         'results': {'activity_signup': {
             'verdict': 'DROPPED_NO_DEMANDS',
             'detail': {'demanded': {'deadline': False, 'start': False,
                                     'slot': False}}}}},
    ]
    card = sca.build_scorecard(rows)
    asu = card['activity_signup']
    assert asu['tagged'] == 2
    assert asu['counts']['DROPPED_NO_DEMANDS'] == 1
    # Exonerated emails leave the denominator: 1 measurable, 1 full.
    assert asu['measurable'] == 1
    assert asu['full_rate'] == 1.0
    # The exoneration is eyeball-checkable, not silent.
    ex = asu['examples']['DROPPED_NO_DEMANDS']
    assert ex and ex[0]['id'] == 'tennis'


# ---------------------------------------------------------------------------
# End-to-end offline run — the faithful tennis fixture, both flag states
# ---------------------------------------------------------------------------
#
# Metadata/body reproduce the REAL failing email (gmail 19983543c7c012ed):
# a Klaviyo adult-program marketing blast. Beside it, a genuine dropped
# confirmation (kid session with a start date) proves exoneration cannot
# clear a true miss.

_TENNIS_BODY = (
    "Can't see this email? [View in Your Browser](https://manage.kmail-lists"
    ".com/subscriptions/web-view?a=x)\r\n\r\n[Tennis Innovators HITT]"
    "(https://www.tennisinnovators.com/hitt/)\r\n\r\nCOMMITTED TO YOUR "
    "FLEXIBILITY.\r\n\r\nBook your spot up to 5 minutes before class. Over "
    "20 weekly classes, 7 days a week.\r\n\r\n[LEARN ABOUT HITT]"
    "(https://www.tennisinnovators.com/hitt/)\r\n\r\n[BOOK IT]"
    "(https://calendly.com/tidropin)\r\n\r\nNo longer want to receive these "
    "emails? [Unsubscribe](https://manage.kmail-lists.com/subscriptions/"
    "unsubscribe?a=x)")

_META = [
    {'id': 'tennis1', 'sender':
        'Tennis Innovators NYC <programs@tennisinnovators.com>',
     'subject': "You're all set",
     'snippet': ("Can't see this email? View in Your Browser Tennis "
                 "Innovators HITT COMMITTED TO YOUR FLEXIBILITY. Book your "
                 "spot up to 5 minutes before"),
     'date': 'Fri, 26 Sep 2025 00:02:39 +0000', 'labelIds': []},
    {'id': 'real1', 'sender': 'Hoops Academy <office@hoopsacademy.org>',
     'subject': 'Your registration is confirmed',
     'snippet': 'Your child is registered. First session Sep 13.',
     'date': 'Tue, 2 Sep 2025 10:00:00 -0400', 'labelIds': []},
]

_FULL = {
    'tennis1': {'id': 'tennis1',
                'sender':
                    'Tennis Innovators NYC <programs@tennisinnovators.com>',
                'subject': "You're all set", 'body': _TENNIS_BODY,
                'date': 'Fri, 26 Sep 2025 00:02:39 +0000'},
    'real1': {'id': 'real1',
              'sender': 'Hoops Academy <office@hoopsacademy.org>',
              'subject': 'Your registration is confirmed',
              'body': ('Your child is registered for fall basketball. The '
                       'season starts Saturday, September 13, and meets '
                       'every Saturday at 9:00am.'),
              'date': 'Tue, 2 Sep 2025 10:00:00 -0400'},
}


def _fetch_metadata(query, cap):
    return [dict(m) for m in _META][:cap]


def _fetch_full(scanner, ids):
    return [dict(_FULL[i]) for i in ids if i in _FULL]


def _classify_drop_all(scanner, meta):
    # The traced behavior: the AI rejects both (the marketing blast
    # correctly, the confirmation as the capture failure under audit).
    return [], [], {}


def _parse_empty(parser, chunk):
    return {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}


def _tag_both_signup(entries, model):
    return {'emails': [{'email_index': i, 'classes': ['activity_signup']}
                       for i in range(1, len(entries) + 1)]}


def _demand_from_body(entries, model):
    """Deterministic stand-in for the demand AI: reads the ACTUAL body text
    the harness fetched, so the tennis exoneration rests on the same evidence
    the real pass would see."""
    rows = []
    for i, e in enumerate(entries, 1):
        row = dict(_NULL_DEMANDS, email_index=i)
        body = e.get('body') or ''
        if 'season starts Saturday, September 13' in body:
            row['season_start_date'] = '2025-09-13'
            row['recurring_slot'] = 'Saturdays at 9:00am'
        rows.append(row)
    return {'emails': rows}


@pytest.fixture
def real_db(tmp_path):
    db = Database(db_path=str(tmp_path / 'real.db'))
    uid = db.create_user(email='parent@example.com', google_id='g-1',
                         display_name='Sam Parent')
    # Mirrors the founder household: activities registered, NONE of them
    # tennis — proving no enrollment signal was withheld from the run.
    db.add_child(uid, name='Jack', school='Ethical Culture Fieldston School',
                 grade=2, activities=['chess', 'baseball'])
    return db, uid


def _run(real_db_tuple, tmp_path, **overrides):
    db, uid = real_db_tuple
    kwargs = dict(
        real_db=db,
        fetch_metadata=_fetch_metadata,
        fetch_full=_fetch_full,
        classify_fn=_classify_drop_all,
        parse_fn=_parse_empty,
        tag_batch=_tag_both_signup,
        demand_batch=_demand_from_body,
        shadow_dir=str(tmp_path / 'shadow'),
    )
    kwargs.update(overrides)
    (tmp_path / 'shadow').mkdir(exist_ok=True)
    return sca.run_class_audit(uid, '2025-09-01', '2025-10-01', **kwargs)


def _verdict(result, gmail_id, cls='activity_signup'):
    for row in result['emails']:
        if row['id'] == gmail_id:
            return row['results'][cls]
    raise AssertionError(f'{gmail_id} not in audit rows')


def test_flag_off_pins_the_measured_failure(real_db, tmp_path, monkeypatch):
    """Today's behavior, unchanged: both dropped emails read FAILED_CAPTURE
    with empty detail — including the marketing blast (the artifact this
    change exists to fix, pinned here so the flip below means something)."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', None)
    result = _run(real_db, tmp_path)
    assert _verdict(result, 'tennis1') == {'verdict': 'FAILED_CAPTURE',
                                           'detail': {}}
    assert _verdict(result, 'real1') == {'verdict': 'FAILED_CAPTURE',
                                         'detail': {}}
    card = result['scorecard']['activity_signup']
    assert card['counts']['FAILED_CAPTURE'] == 2
    assert card['measurable'] == 2
    assert result['flags']['class_audit_exonerate_dropped'] is False


def test_flag_on_exonerates_marketing_but_not_the_true_miss(
        real_db, tmp_path, monkeypatch):
    """THE FIXTURE FLIP. Flag ON: the tennis marketing blast is exonerated by
    its own body (DROPPED_NO_DEMANDS); the genuine dropped confirmation stays
    FAILED_CAPTURE and now names the facts the drop lost."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', '1')
    result = _run(real_db, tmp_path)

    tennis = _verdict(result, 'tennis1')
    assert tennis['verdict'] == 'DROPPED_NO_DEMANDS'
    assert tennis['detail']['demanded'] == {'deadline': False,
                                            'start': False, 'slot': False}

    real = _verdict(result, 'real1')
    assert real['verdict'] == 'FAILED_CAPTURE'
    assert real['detail']['dropped_with_demands'] is True
    assert real['detail']['demanded']['start'] is True

    card = result['scorecard']['activity_signup']
    assert card['counts']['DROPPED_NO_DEMANDS'] == 1
    assert card['counts']['FAILED_CAPTURE'] == 1
    assert card['measurable'] == 1
    assert card['examples']['DROPPED_NO_DEMANDS'][0]['id'] == 'tennis1'
    assert result['flags']['class_audit_exonerate_dropped'] is True


def test_flag_on_body_fetch_failure_stays_failed_capture(
        real_db, tmp_path, monkeypatch):
    """Fail-conservative: if the dropped-body fetch dies, nothing is
    exonerated — an unverifiable drop keeps counting against capture."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', '1')

    def _boom(scanner, ids):
        if not ids:
            return []          # the captured-side fetch (nothing captured)
        raise RuntimeError('gmail down')
    result = _run(real_db, tmp_path, fetch_full=_boom)
    assert _verdict(result, 'tennis1')['verdict'] == 'FAILED_CAPTURE'
    assert _verdict(result, 'real1')['verdict'] == 'FAILED_CAPTURE'


def test_flag_on_real_db_state_untouched(real_db, tmp_path, monkeypatch):
    """The extra fetch + demand pass must not weaken the audit's safety
    contract."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', '1')
    result = _run(real_db, tmp_path)
    assert result['safety']['state_untouched'] is True


# ---------------------------------------------------------------------------
# Instrumentation receipts — the audit's OWN classify path applies the
# youth-sport flag, and the shadow seed carries activities into the prompt
# ---------------------------------------------------------------------------

class _FakeClassifyClient:
    """Stands in for the scanner's Anthropic client inside run_class_audit's
    DEFAULT classify_fn. Captures every prompt; rejects every email (the
    traced AI verdict for the tennis shape)."""

    def __init__(self, captured):
        self._captured = captured
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self._captured.append(kwargs['messages'][0]['content'])
        return types.SimpleNamespace(content=[types.SimpleNamespace(
            text=json.dumps({'kid_related': [], 'reasoning': 'rejected'}))])


def _run_with_real_classify(real_db_tuple, tmp_path, monkeypatch):
    captured = []
    monkeypatch.setattr(ss.anthropic, 'Anthropic',
                        lambda **kw: _FakeClassifyClient(captured))
    result = _run(real_db_tuple, tmp_path, classify_fn=None)
    return result, captured


def test_audit_classify_path_applies_the_youth_sport_flag(
        real_db, tmp_path, monkeypatch):
    """Question 1 of the trace, answered as a guard: when
    YOUTH_SPORT_CLASSIFIER_FIX is on, the prompt the AUDIT's own classify
    seam assembles contains the symmetric youth-sport lines. The flag is env,
    read at call time, so this is the same code path a prod audit runs."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', None)
    _set_flag(monkeypatch, 'YOUTH_SPORT_CLASSIFIER_FIX', '1')
    result, captured = _run_with_real_classify(real_db, tmp_path, monkeypatch)
    assert captured, 'classifier prompt was never assembled'
    prompt = captured[0]
    assert ss._YOUTH_SPORT_INCLUDE_LINE.strip() in prompt
    assert ss._ADULT_SPORTS_EXCLUSION_NARROWED in prompt
    # And the run's result now SAYS so — no more attributing scorecards to
    # flag states by hand.
    assert result['flags']['youth_sport_classifier_fix'] is True


def test_audit_classify_path_flag_off_is_the_historical_prompt(
        real_db, tmp_path, monkeypatch):
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', None)
    _set_flag(monkeypatch, 'YOUTH_SPORT_CLASSIFIER_FIX', None)
    result, captured = _run_with_real_classify(real_db, tmp_path, monkeypatch)
    prompt = captured[0]
    assert ss._YOUTH_SPORT_INCLUDE_LINE.strip() not in prompt
    assert ss._ADULT_SPORTS_EXCLUSION_BASE in prompt
    assert result['flags']['youth_sport_classifier_fix'] is False


def test_shadow_seed_carries_activities_into_the_classifier_context(
        real_db, tmp_path, monkeypatch):
    """Question 2 of the trace: the audit's shadow DB does NOT strip the
    context the classifier needs — registered activities reach the prompt's
    USER CONTEXT block through the seed."""
    _set_flag(monkeypatch, 'CLASS_AUDIT_EXONERATE_DROPPED', None)
    _set_flag(monkeypatch, 'YOUTH_SPORT_CLASSIFIER_FIX', None)
    _result, captured = _run_with_real_classify(real_db, tmp_path,
                                                monkeypatch)
    prompt = captured[0]
    assert 'USER CONTEXT for this batch:' in prompt
    assert 'Jack' in prompt
    assert '"chess"' in prompt and '"baseball"' in prompt
