#!/usr/bin/env python3
"""Print frozen ledger rows for hand grading and compute the W3 gate.

The report owns ``rows_saved``. A human owns ``frozen_wrong``. First run
without ``--grades`` and copy the tab-separated rows into a file. Fill the
last column with 1 for a wrong frozen row or 0 for a correct one, then pass
that file back with ``--grades``. No mailbox, model, database, or write.
"""

import argparse
import csv
import json
import os
import sys


FIELDS = (
    'day', 'email', 'id', 'title', 'child', 'date', 'carried_days',
    'evidence_excerpt', 'frozen_wrong',
)


def _read_reports(runs_dir, days):
    reports = []
    for name in sorted(os.listdir(runs_dir)):
        if not name.endswith('.json'):
            continue
        path = os.path.join(runs_dir, name)
        try:
            with open(path, encoding='utf-8') as handle:
                report = json.load(handle)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(report, dict) or not report.get('day'):
            continue
        reports.append(report)
    recent_days = sorted({str(r.get('day') or '')[:10] for r in reports})[
        -max(1, int(days)):]
    return [r for r in reports if str(r.get('day') or '')[:10] in recent_days]


def _read_grades(path):
    if not path:
        return None
    grades = {}
    with open(path, encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle, delimiter='\t'):
            key = (
                str(row.get('day') or '')[:10],
                str(row.get('email') or '').strip().lower(),
                str(row.get('id') or '').strip(),
            )
            raw = str(row.get('frozen_wrong') or '').strip()
            if raw not in ('0', '1'):
                raise ValueError(
                    'every hand grade must be 0 or 1: ' + '|'.join(key))
            grades[key] = int(raw)
    return grades


def _sample_rows(reports, grades):
    rows = []
    for report in reports:
        day = str(report.get('day') or '')[:10]
        email = str(report.get('email') or '').strip().lower()
        diff = report.get('diff') or {}
        for sample in diff.get('carried_rows_sample') or []:
            if not isinstance(sample, dict):
                continue
            row_id = str(sample.get('id') or '')
            grade = '' if grades is None else grades.get(
                (day, email, row_id), '')
            rows.append({
                'day': day,
                'email': email,
                'id': row_id,
                'title': sample.get('title') or '',
                'child': sample.get('child') or '',
                'date': sample.get('date') or '',
                'carried_days': sample.get('carried_days') or '',
                'evidence_excerpt': sample.get('evidence_excerpt') or '',
                'frozen_wrong': grade,
            })
    return rows


def _rows_saved(reports):
    return sum(
        1
        for report in reports
        for row in ((report.get('diff') or {}).get('only_in_ledger') or [])
        if isinstance(row, dict) and row.get('expected') is True
    )


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--runs-dir', default='/var/data/letter_ledger/runs')
    parser.add_argument('--days', type=int, default=3)
    parser.add_argument('--grades')
    args = parser.parse_args(argv)

    try:
        reports = _read_reports(args.runs_dir, args.days)
        grades = _read_grades(args.grades)
        rows = _sample_rows(reports, grades)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    writer = csv.DictWriter(
        sys.stdout, fieldnames=FIELDS, delimiter='\t', lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)

    saved = _rows_saved(reports)
    print(f'rows_saved\t{saved}')
    if grades is None:
        print('frozen_wrong\tpending')
        print('rows_saved/frozen_wrong\tpending')
        return 0

    missing = [row for row in rows if row['frozen_wrong'] == '']
    if missing:
        print(f'frozen_wrong\tpending ({len(missing)} sample rows ungraded)')
        print('rows_saved/frozen_wrong\tpending')
        return 0
    wrong = sum(int(row['frozen_wrong']) for row in rows)
    ratio = 'inf' if wrong == 0 else f'{saved / wrong:.2f}'
    print(f'frozen_wrong\t{wrong}')
    print(f'rows_saved/frozen_wrong\t{ratio}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
