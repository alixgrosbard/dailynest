"""ADULT_GUESS_UNLABEL — the show-path over-blank narrowing (spec REV 2 §9.5).

The judge may blank a GUESSED prior kid when all three hold: the flag is on
(chained to JUDGE_RELEVANCE_RAILS_ENABLED — today's un-railed judge over-calls
audience=adult on parent-addressed kid content, so audience is only trustable
once the rails are live), the verdict audience is 'parent' or 'adult' (Rail
3's audience dimension is the ONLY adultness definition), and the row's
attribution evidence is 'inferred' (a guess).

Hard properties pinned here:
- Relabels only, NEVER hides: the branch lives in the show/compress arm, after
  the drop decision has already been survived in the same pass.
- The blank is IN-MEMORY ONLY. apply_judge never persists attribution to the
  DB — the stored label / rescue credential survives for future runs.
- ''/NULL evidence is grandfathered; grounded evidence keeps the prior.
- OFF = byte-identical (the over-blank guard keeps the prior, as always).
- shadow=True mutates nothing even with the flag on.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import judge_consumer as jc
from test_judge_consumer import _FakeDB, _SeqClient


ALL_FLAGS = ('GUESS_NOT_A_CREDENTIAL', 'ADULT_GUESS_UNLABEL',
             'JUDGE_PARTICIPANT_FLOOR', 'JUDGE_RELEVANCE_RAILS_ENABLED')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for f in ALL_FLAGS:
        monkeypatch.delenv(f, raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')


# ---------------------------------------------------------------------------
# The flag — default OFF, chained to the rails at runtime
# ---------------------------------------------------------------------------

def test_flag_default_off():
    assert jc.adult_guess_unlabel_enabled() is False


def test_flag_alone_is_not_effective_without_rails(monkeypatch):
    monkeypatch.setenv('ADULT_GUESS_UNLABEL', '1')
    assert jc.adult_guess_unlabel_enabled() is False


def test_flag_effective_with_rails(monkeypatch):
    _on(monkeypatch)
    assert jc.adult_guess_unlabel_enabled() is True


def test_rails_alone_do_nothing(monkeypatch):
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    assert jc.adult_guess_unlabel_enabled() is False


# ---------------------------------------------------------------------------
# apply_judge — the over-blank guard narrowing
# ---------------------------------------------------------------------------

KIDS = [{'name': 'Eddie', 'grade': '6', 'school': 'Fieldston Middle',
         'camp': ''}]


def _v(rel='show', audience='adult', kids=None):
    return {'relevance': rel, 'audience': audience,
            'kids': [{'name': k, 'confidence': 0.95} for k in (kids or [])],
            'self_sufficient': True, 'privacy_sensitive': False}


def _pd(evidence='inferred', title="Julietta's Bridal Shower"):
    it = {'event_id': 'e1', 'title': title, 'child_name': 'Eddie',
          'description': ''}
    if evidence is not None:
        it['_attribution_evidence'] = evidence
    return {'events': [it]}


def test_flag_off_keeps_prior_byte_identical():
    db = _FakeDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    assert s['blank_kept_prior'] == 1
    assert s['adult_unlabeled'] == 0
    assert pd['events'][0]['child_name'] == 'Eddie'


@pytest.mark.parametrize('audience', ['adult', 'parent'])
def test_flag_on_blanks_guessed_prior(monkeypatch, audience):
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience=audience)]), 'm', shadow=False)
    assert s['adult_unlabeled'] == 1
    assert s['blank_kept_prior'] == 0
    # Shown, unlabelled — kept in the render list, label blanked in memory.
    assert len(pd['events']) == 1
    assert pd['events'][0]['child_name'] == ''
    assert pd['events'][0]['child'] == ''
    assert db.hidden == []                      # relabels only, never hides
    assert s['items'][0]['attr'] == 'adult_unlabel:Eddie(inferred)'


def test_flag_on_kid_audience_keeps_prior(monkeypatch):
    # audience='kid' + no confident kids -> attribution_blank, but the
    # narrowing never opens: the over-blank guard keeps the prior.
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='kid')]), 'm', shadow=False)
    assert s['blank_kept_prior'] == 1
    assert s['adult_unlabeled'] == 0
    assert pd['events'][0]['child_name'] == 'Eddie'


@pytest.mark.parametrize('evidence', [None, ''])
def test_flag_on_null_evidence_grandfathered(monkeypatch, evidence):
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd(evidence=evidence)
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    assert s['blank_kept_prior'] == 1
    assert s['adult_unlabeled'] == 0
    assert pd['events'][0]['child_name'] == 'Eddie'


@pytest.mark.parametrize('evidence', ['named_in_source', 'enrolled_program',
                                      'user_binding', 'single_kid_household'])
def test_flag_on_grounded_evidence_keeps_prior(monkeypatch, evidence):
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd(evidence=evidence)
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    assert s['blank_kept_prior'] == 1
    assert pd['events'][0]['child_name'] == 'Eddie'


def test_shadow_mode_mutates_nothing_even_with_flag_on(monkeypatch):
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=True)
    # The would-do is recorded, the item is untouched.
    assert s['adult_unlabeled'] == 1
    assert pd['events'][0]['child_name'] == 'Eddie'
    assert 'child' not in pd['events'][0] or pd['events'][0].get('child') != ''


def test_dual_key_db_loaded_rows_covered(monkeypatch):
    # DB-loaded coming_up rows carry 'attribution_evidence' (no underscore).
    _on(monkeypatch)
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': "Julietta's Bridal Shower",
                      'child_name': 'Eddie', 'description': '',
                      'attribution_evidence': 'inferred'}]}
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    assert s['adult_unlabeled'] == 1
    assert pd['events'][0]['child_name'] == ''


def test_blank_is_never_persisted_to_the_db(monkeypatch):
    """THE EXPLICIT NON-GOAL (spec §2): apply_judge must not write attribution
    back to the DB. The blank is a presentation decision taken fresh every
    render; the stored label / rescue credential survives. A DB double that
    records every attempted attribute proves no update-shaped call happens."""
    _on(monkeypatch)

    class _RecordingDB(_FakeDB):
        def __init__(self):
            super().__init__()
            self.attempted = []

        def __getattr__(self, name):
            # Undefined attribute lookups land here — record and refuse.
            self.attempted.append(name)
            raise AttributeError(name)

    db = _RecordingDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    assert s['adult_unlabeled'] == 1
    assert pd['events'][0]['child_name'] == ''   # mutated in memory...
    # ...but no persistence-shaped db call was even attempted.
    assert not any(('update' in n.lower() or 'child' in n.lower()
                    or 'attribut' in n.lower()) for n in db.attempted), \
        db.attempted


def test_off_state_shadow_counter_logs_would_unlabel(capsys):
    class _QDB(_FakeDB):
        def __init__(self):
            super().__init__()
            self.quality = []

        def log_quality_event(self, **kw):
            self.quality.append(kw)

    db = _QDB()
    pd = _pd()
    jc.apply_judge(db, 'u1', pd, KIDS,
                   _SeqClient([_v(audience='adult')]), 'm', shadow=False)
    out = capsys.readouterr().out
    assert 'would-unlabel' in out
    assert any(q.get('detail') == 'would-unlabel:adult' for q in db.quality)
    assert pd['events'][0]['child_name'] == 'Eddie'   # nothing moved
