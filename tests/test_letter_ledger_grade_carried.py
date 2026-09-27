import json
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / 'scripts' / 'letter_ledger_grade_carried.py'


def _report(folder, day, email, row_id, saved):
    body = {
        'day': day,
        'email': email,
        'diff': {
            'only_in_ledger': [
                {'id': f'saved-{index}', 'expected': True}
                for index in range(saved)
            ],
            'carried_rows_sample': [{
                'id': row_id, 'title': f'Carried {row_id}', 'child': 'Jack',
                'date': '2026-09-20', 'carried_days': 4,
                'evidence_excerpt': f'Proof for {row_id}',
            }],
        },
    }
    path = folder / f'{day}_010000_{email.split("@", 1)[0]}.json'
    path.write_text(json.dumps(body), encoding='utf-8')


def test_script_prints_recent_carried_rows_and_a_pending_grade_column(tmp_path):
    _report(tmp_path, '2026-08-30', 'old@example.com', 'old', 9)
    _report(tmp_path, '2026-08-31', 'one@example.com', 'r1', 1)
    _report(tmp_path, '2026-09-01', 'two@example.com', 'r2', 2)

    run = subprocess.run(
        [sys.executable, str(SCRIPT), '--runs-dir', str(tmp_path),
         '--days', '2'], text=True, capture_output=True, check=False)

    assert run.returncode == 0, run.stderr
    assert 'day\temail\tid\ttitle\tchild\tdate\tcarried_days\t' \
           'evidence_excerpt\tfrozen_wrong' in run.stdout
    assert 'r1\tCarried r1' in run.stdout
    assert 'r2\tCarried r2' in run.stdout
    assert '\told\t' not in run.stdout
    assert 'rows_saved\t3' in run.stdout
    assert 'frozen_wrong\tpending' in run.stdout
    assert 'rows_saved/frozen_wrong\tpending' in run.stdout


def test_script_reads_hand_grades_and_returns_the_gate_ratio(tmp_path):
    _report(tmp_path, '2026-08-31', 'one@example.com', 'r1', 1)
    _report(tmp_path, '2026-09-01', 'two@example.com', 'r2', 2)
    grades = tmp_path / 'grades.tsv'
    grades.write_text(
        'day\temail\tid\tfrozen_wrong\n'
        '2026-08-31\tone@example.com\tr1\t1\n'
        '2026-09-01\ttwo@example.com\tr2\t0\n',
        encoding='utf-8')

    run = subprocess.run(
        [sys.executable, str(SCRIPT), '--runs-dir', str(tmp_path),
         '--days', '2', '--grades', str(grades)],
        text=True, capture_output=True, check=False)

    assert run.returncode == 0, run.stderr
    assert 'frozen_wrong\t1' in run.stdout
    assert 'rows_saved/frozen_wrong\t3.00' in run.stdout
