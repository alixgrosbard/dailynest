"""ADULT_GUESS_UNLABEL — the show-path over-blank narrowing (spec REV 2 §9.5).

The judge may blank a GUESSED prior kid when all three hold: the flag is on
(chained to JUDGE_RELEVANCE_RAILS_ENABLED — today's un-railed judge over-calls
audience=adult on parent-addressed kid content, so audience is only trustable
once the rails are live), the verdict audience is 'parent' or 'adult' (Rail
3's audience dimension is the ONLY adultness definition), and the row's
attribution evidence is 'inferred' (a guess).

THE SHAPE, and why (rewritten 2026-08-03 after adversarial review). The first
cut BLANKED item['child'] / ['child_name'] and claimed two safety properties.
BOTH WERE FALSE, and both failures were silent drops:

  (a) "in-memory only, never persisted" — FALSE. main.py:4067 hands the SAME
      mutated dicts to db.save_history_items; that reads
      item.get('child', 'Family') and the default only applies when the KEY IS
      ABSENT, so a present-but-empty key stored ''. child_history dedups on
      (user_id, source_email_id, title), so re-running with the correct label
      does NOT repair it — the kid's permanent timeline loses the item.
  (b) "this path can never hide" — FALSE. digest_sender._v2_effective_kid maps
      a blank child to 'family', putting the row in _v2_drop_dup_family's
      bucket, where a sibling row with the same date and >=75% title overlap
      removes a copy at render: no hidden_at, no footer, no Add button.

So the label is NEVER blanked. The consumer sets a render-only marker
`_attribution_unlabeled`; child/child_name keep their real value, and exactly
one place (digest_sender._v2_resolve_pill) suppresses the pill. Both failure
modes become structurally impossible, and both are pinned below against the
REAL functions rather than by argument.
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
def test_flag_on_marks_row_without_touching_the_label(monkeypatch, audience):
    _on(monkeypatch)
    db = _FakeDB()
    pd = _pd()
    s = jc.apply_judge(db, 'u1', pd, KIDS,
                       _SeqClient([_v(audience=audience)]), 'm', shadow=False)
    assert s['adult_unlabeled'] == 1
    assert s['blank_kept_prior'] == 0
    # Shown, and marked render-only. The STORED label is untouched.
    assert len(pd['events']) == 1
    assert pd['events'][0]['_attribution_unlabeled'] is True
    assert pd['events'][0]['child_name'] == 'Eddie'
    assert db.hidden == []                      # never hides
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
    assert '_attribution_unlabeled' not in pd['events'][0]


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
    assert pd['events'][0]['_attribution_unlabeled'] is True
    assert pd['events'][0]['child_name'] == 'Eddie'


# ---------------------------------------------------------------------------
# REGRESSION PINS — the two silent-drop paths the first cut opened. Both are
# checked against the REAL downstream readers, not by argument.
# ---------------------------------------------------------------------------

def test_permanent_timeline_still_sees_the_real_label(monkeypatch):
    """save_history_items reads item.get('child', 'Family'); a present-but-
    empty key stored '' into child_history PERMANENTLY (its dedup on
    (user_id, source_email_id, title) means a later correct run cannot repair
    the row). After apply_judge the persistence read must still be the kid."""
    _on(monkeypatch)
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': "Julietta's Bridal Shower",
                      'child': 'Eddie', 'child_name': 'Eddie',
                      'description': '', 'gmail_id': 'g1',
                      '_attribution_evidence': 'inferred'}]}
    jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(audience='adult')]),
                   'm', shadow=False)
    ev = pd['events'][0]
    # This is the EXACT expression save_history_items evaluates.
    assert ev.get('child', 'Family') == 'Eddie'
    assert ev.get('child_name', 'Family') == 'Eddie'


def test_unlabeled_row_stays_out_of_the_family_dedup_bucket(monkeypatch):
    """_v2_effective_kid maps a blank child to 'family', which feeds
    _v2_drop_dup_family — where a sibling row on the same date with >=75%
    title overlap deletes a copy at render with NO hidden_at, no footer, no
    Add button. Laura's two real Sapling consent-form rows are the live
    shape: both must survive."""
    import digest_sender as ds
    _on(monkeypatch)
    db = _FakeDB()
    kids = [{'name': 'Tatum', 'grade': '2', 'school': 'Sapling', 'camp': ''},
            {'name': 'Eleanor', 'grade': '4', 'school': 'Sapling',
             'camp': ''}]
    rows = [
        {'event_id': 'e1', 'title': 'Sapling Consent Forms Due',
         'child': 'Tatum', 'child_name': 'Tatum', 'date': '2026-09-04',
         'description': '', '_attribution_evidence': 'inferred'},
        {'event_id': 'e2', 'title': 'Sapling Consent Forms Due',
         'child': 'Eleanor', 'child_name': 'Eleanor', 'date': '2026-09-04',
         'description': '', '_attribution_evidence': 'named_in_source'},
    ]
    pd = {'events': rows}
    jc.apply_judge(db, 'u1', pd, kids,
                   _SeqClient([_v(audience='adult'), _v(audience='kid')]),
                   'm', shadow=False)
    # The unlabeled row keeps a NON-family dedup identity...
    assert ds.DigestSender._v2_effective_kid(pd['events'][0]) == 'tatum'
    # ...so the render-time family-dup collapse removes NEITHER row.
    sender = ds.DigestSender.__new__(ds.DigestSender)
    kept = sender._v2_drop_dup_family(list(pd['events']))
    assert len(kept) == 2, [e.get('child') for e in kept]


def test_renderer_suppresses_the_pill_but_only_with_the_flag_on(monkeypatch):
    """The one place the marker is honored. With the flag off a stale marker
    must not move a single byte."""
    import digest_sender as ds
    for f in ('PROGRAM_PREFIX_ENABLED', 'BLANK_ATTRIBUTION_ENABLED',
              'UNKNOWN_PILLLESS_ENFORCED'):
        monkeypatch.delenv(f, raising=False)
    sender = ds.DigestSender.__new__(ds.DigestSender)
    sender.db = None
    sender.user_id = 'u1'
    item = {'child': 'Eddie', '_attribution_unlabeled': True,
            '_attribution_evidence': 'inferred',
            'source_sender': 'invites@paperlesspost.com'}

    # Flag OFF -> the pill renders exactly as today.
    assert sender._v2_resolve_pill(dict(item), 'Bridal Shower')[0] == 'Eddie'
    # Flag ON -> the row is treated as Unknown and loses the kid pill.
    _on(monkeypatch)
    assert sender._v2_resolve_pill(dict(item), 'Bridal Shower')[0] != 'Eddie'


def test_renderer_untouched_for_rows_without_the_marker(monkeypatch):
    import digest_sender as ds
    _on(monkeypatch)
    sender = ds.DigestSender.__new__(ds.DigestSender)
    sender.db = None
    sender.user_id = 'u1'
    item = {'child': 'Eddie', '_attribution_evidence': 'inferred',
            'source_sender': 'invites@paperlesspost.com'}
    assert sender._v2_resolve_pill(item, 'Bridal Shower')[0] == 'Eddie'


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
    assert '_attribution_unlabeled' not in pd['events'][0]
