"""The no-network old-versus-new replay tool (scripts/date_proof_replay.py)."""
import json
import os

import pytest

from scripts import date_proof_replay as replay_tool

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   'fixtures', 'date_proof_replay')
OLD = os.path.join(FIX, 'date_proof_before_2026_10_05.py')
LETTERS = os.path.join(FIX, 'letters.json')


@pytest.fixture(autouse=True)
def _quiet_env(monkeypatch):
    monkeypatch.delenv('LETTER_DATE_PROOF', raising=False)


def test_replay_names_exactly_the_rows_the_new_rules_treat_differently():
    old = replay_tool.load_module(OLD, 'date_proof_old_for_test')
    import date_proof as new
    letters = json.load(open(LETTERS))
    diffs = replay_tool.replay(letters, old, new)
    by_title = {d['title']: d for d in diffs}
    assert set(by_title) == {
        'Windham Mountain Kids: 3yr full-day ski lesson',
        'Windham Mountain Kids: 3yr half-day ski lesson',
        'Spring concert'}
    half = by_title['Windham Mountain Kids: 3yr half-day ski lesson']
    assert half['old']['after'] == '2026-10-02'      # the old move
    assert half['new']['after'] == '2027-01-18'      # now left alone
    full = by_title['Windham Mountain Kids: 3yr full-day ski lesson']
    assert full['old']['after'] == ''                # the old erase
    assert full['new']['after'] == '2027-01-17'
    # Rows both rule sets agree on are not reported.
    assert 'Picture Day' not in by_title and 'Book fair' not in by_title
    # The replay never touches its input.
    assert letters[0]['rows'][0]['date'] == '2027-01-17'


def test_command_line_prints_plain_english(capsys):
    assert replay_tool.main([LETTERS, '--old-file', OLD]) == 0
    out = capsys.readouterr().out
    assert '1 letters replayed; 3 rows come out differently' in out
    assert 'old rules: moved it to 2026-10-02' in out
    assert 'new rules: left the date alone (target day already past)' in out
    assert 'erased the date ("date to confirm")' in out


def test_old_rules_can_be_read_from_git(monkeypatch):
    # No git history in some checkouts: the tool must say so, not crash
    # silently, so only the happy path is pinned when a ref exists.
    import subprocess
    try:
        subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=replay_tool.ROOT,
                       check=True, capture_output=True)
    except Exception:
        pytest.skip('no git history here')
    mod = replay_tool.load_old_from_git('HEAD')
    assert hasattr(mod, 'prove_letter_dates')
