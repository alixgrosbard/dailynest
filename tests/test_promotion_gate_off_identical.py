"""OFF-state byte-identity proof for PROMOTION_RESPECTS_ABSTENTION and
SHARED_PROGRAM_CONTEXT.

House precedent: a false byte-identical claim once hid 336 diffs. So the proof
is a DIFF test, and it is on the RENDERED digest and on a snapshot captured
from the PRE-CHANGE code path — not on the item dicts alone, which legitimately
change (they gain `_child_model_raw`).

`tests/fixtures/promotion_gate_prechange_snapshot.json` was produced by running
`tests/fixture_attr_case.py` through `run_post_extraction_pipeline` on commit
4de23ce (the tree immediately before this change), with every underscore key
stripped. Regenerating it requires exporting that commit; do not "fix" a
failure here by re-baselining against the branch — that is the exact move the
336-diff incident was.
"""
import copy
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

from fixture_attr_case import build_case, KIDS, AS_OF        # noqa: E402
from claude_parser import ClaudeParser                       # noqa: E402

FLAGS = ('PROMOTION_RESPECTS_ABSTENTION', 'SHARED_PROGRAM_CONTEXT')
SNAPSHOT = (Path(__file__).parent / 'fixtures'
            / 'promotion_gate_prechange_snapshot.json')


def _strip(o):
    """Drop every underscore-prefixed key at every depth. Underscore keys are
    in-memory breadcrumbs: no persistence writer names them and no renderer
    reads them."""
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in sorted(o.items())
                if not k.startswith('_')}
    if isinstance(o, list):
        return [_strip(v) for v in o]
    return o


def _run():
    all_results, emails = build_case()
    p = ClaudeParser(user_name='Tester', known_children=copy.deepcopy(KIDS))
    p.as_of_date = AS_OF          # pin the clock so the snapshot cannot rot
    return p.run_post_extraction_pipeline(all_results, emails)


@pytest.fixture
def flags_unset(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)


@pytest.fixture
def flags_explicit_off(monkeypatch):
    for f in FLAGS:
        monkeypatch.setenv(f, '0')


# ---- step 1+2: unset vs explicit-0 -----------------------------------------

def test_unset_equals_explicit_zero(flags_unset):
    a = _strip(_run())
    for f in FLAGS:
        os.environ[f] = '0'
    try:
        b = _strip(_run())
    finally:
        for f in FLAGS:
            os.environ.pop(f, None)
    assert a == b


# ---- step 3: equality against the PRE-CHANGE snapshot ----------------------

def test_matches_prechange_snapshot(flags_unset):
    """The real proof: the marker's INSERTION did not perturb any existing
    branch of the pipeline."""
    expected = json.loads(SNAPSHOT.read_text())
    actual = json.loads(json.dumps(_strip(_run()), sort_keys=True))
    assert actual == expected


def test_matches_prechange_snapshot_explicit_off(flags_explicit_off):
    expected = json.loads(SNAPSHOT.read_text())
    actual = json.loads(json.dumps(_strip(_run()), sort_keys=True))
    assert actual == expected


def test_snapshot_is_not_empty():
    """Guards against a vacuous pass: the fixture must actually carry items
    through all four kid-bearing kinds."""
    expected = json.loads(SNAPSHOT.read_text())
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring'):
        assert expected.get(key), key


# ---- step 4: the RENDERED digest -------------------------------------------

def _render(parsed, tmp_path):
    from database import Database
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'render.db'))
    s = DigestSender(None, 'https://dailynest.io', db, user_id='u-render')
    s._cached_user_email = 'tester@example.com'
    s._use_v2_layout = True
    n = len(parsed.get('events') or []) + len(parsed.get('action_items') or [])
    return s._generate_html_v2(copy.deepcopy(parsed), n)


def test_rendered_html_is_byte_identical_unset_vs_off(tmp_path, flags_unset):
    a = _render(_run(), tmp_path)
    for f in FLAGS:
        os.environ[f] = '0'
    try:
        b = _render(_run(), tmp_path)
    finally:
        for f in FLAGS:
            os.environ.pop(f, None)
    assert a == b
    assert len(a) > 1000, 'renderer produced a suspiciously short body'


def test_rendered_html_matches_the_prechange_items(tmp_path, flags_unset):
    """Render the CHECKED-IN pre-change items and the branch's items through
    the same renderer. Byte-equal HTML is the customer-visible claim."""
    expected_items = json.loads(SNAPSHOT.read_text())
    a = _render(expected_items, tmp_path)
    b = _render(_strip(_run()), tmp_path)
    assert a == b


# ---- the flags really do something when ON ---------------------------------

def test_gate_on_actually_diverges(monkeypatch):
    """Non-vacuity: if the ON path produced the same output, every test above
    would prove nothing."""
    monkeypatch.delenv('PROMOTION_RESPECTS_ABSTENTION', raising=False)
    off = _strip(_run())
    monkeypatch.setenv('PROMOTION_RESPECTS_ABSTENTION', '1')
    on = _strip(_run())
    assert off != on


def test_shared_program_context_on_changes_the_prompt_block(monkeypatch):
    """The SHARED_PROGRAM_CONTEXT half is prompt-only, so its non-vacuity
    check is on the child-assignment block, not on the pipeline."""
    p = ClaudeParser(user_name='Tester', known_children=copy.deepcopy(KIDS))
    monkeypatch.delenv('SHARED_PROGRAM_CONTEXT', raising=False)
    _, off_block = p._build_child_assignment_block()
    monkeypatch.setenv('SHARED_PROGRAM_CONTEXT', '1')
    _, on_block = p._build_child_assignment_block()
    assert off_block != on_block
    assert 'camp/programs: Camp Birchwood' in on_block
    assert 'camp/programs' not in off_block
