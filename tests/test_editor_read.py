"""The editor's read: a smart look at the whole day, not one more category.

Alix 2026-10-05: "it should've noticed all of a sudden a ton of 'date to be
confirmed'. It can't be so prescriptive, it has to be smart."
"""

import importlib.util
import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editor_read as er  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'tls', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_letter_standard.py'))
tls = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tls)


def _letter(rows, day='Sat, Sep 26'):
    parts = [tls._section('Today')]
    for i, (title, dated) in enumerate(rows):
        parts.append(tls._row(title, day if dated else '', rid=f'r{i}',
                              detail='' if dated else 'Date to confirm'))
    return tls._letter(*parts)


class FakeDB:
    def __init__(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.executescript("""
            CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT);
            CREATE TABLE digest_history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT,
                sent_at TIMESTAMP, digest_content TEXT);
        """)
        for i in range(6):
            self.conn.execute("INSERT INTO users VALUES (?,?)", (f'u{i}', f'fam{i}@example.com'))
        self.conn.commit()

    @contextmanager
    def _connection(self):
        yield self.conn

    def add(self, user, day_utc: datetime, html):
        self.conn.execute("INSERT INTO digest_history (user_id, sent_at, digest_content) VALUES (?,?,?)",
                          (user, day_utc.strftime('%Y-%m-%d %H:%M:%S'), html))
        self.conn.commit()


def test_letter_counts_sees_rows_and_missing_dates():
    html = _letter([('Soccer practice', True), ('Breck fall break', False), ('Picture day', True)])
    c = er.letter_counts(html, datetime(2026, 9, 26, 11, 1, tzinfo=timezone.utc))
    assert c['rows'] == 3 and c['undated'] == 1 and c['events'] == 3


def test_jumps_name_a_sudden_wave_of_missing_dates_and_stay_quiet_on_a_flat_week():
    prior = [{'day': f'2026-09-2{i}', 'letters': 20, 'rows_per_letter': 18.0, 'undated_pct': 4.0,
              'hidden_per_letter': 1.0, 'todos_per_letter': 4.0, 'no_kid_pct': 20.0,
              'kb_per_letter': 40.0, 'empty_letters': 0, 'undated_rows': 14} for i in range(7)]
    bad = dict(prior[0], day='2026-10-04', undated_pct=31.0, undated_rows=112)
    lines = er.jumps(prior + [bad])
    assert any('rows with no date: 31% yesterday vs 4.0%' in ln for ln in lines)
    assert er.jumps(prior + [dict(prior[0], day='2026-10-04')]) == []


def test_verify_concerns_keeps_real_quotes_and_numbers_and_drops_invention():
    html = _letter([('Breck fall break', False)])
    samples = [({'email': 'a@x.com', 'user_id': 'u'}, {'visible': er._visible(html), 'rows': 1,
                                                        'undated': 1, 'bytes': 100})]
    table = [{'day': '2026-10-04', 'letters': 19, 'rows_per_letter': 17.2, 'undated_pct': 31.0,
              'hidden_per_letter': 1.0, 'todos_per_letter': 4.0, 'no_kid_pct': 20.0,
              'kb_per_letter': 40.0, 'empty_letters': 0, 'undated_rows': 87}]
    parsed = {'concerns': [
        {'severity': 'high', 'what': 'A real date went missing.',
         'evidence': 'Breck fall break Date to confirm', 'letter': 1},
        {'severity': 'high', 'what': 'Dates missing across the fleet.',
         'evidence': '31% of rows yesterday had no date', 'letter': None},
        {'severity': 'low', 'what': 'Invented.', 'evidence': 'the ski lesson moved to October', 'letter': 1},
        {'severity': 'low', 'what': 'No evidence.', 'evidence': '', 'letter': None},
    ]}
    out = er.verify_concerns(parsed, samples, table)
    assert [c['what'] for c in out['kept']] == ['A real date went missing.', 'Dates missing across the fleet.']
    assert out['dropped'] == 2


def test_a_number_proves_only_the_metric_it_names(monkeypatch):
    # PM review of PR 589: a made-up quote "School closed Friday, Oct 5" passed
    # because a 5 sat somewhere in the table, and printed as high severity.
    html = _letter([('Breck fall break', False)])
    samples = [({'email': 'a@x.com', 'user_id': 'u'}, {'visible': er._visible(html), 'rows': 1,
                                                        'undated': 1, 'bytes': 100})]
    table = [{'day': '2026-10-03', 'letters': 19, 'rows_per_letter': 17.2, 'undated_pct': 12.0,
              'hidden_per_letter': 1.0, 'todos_per_letter': 4.0, 'no_kid_pct': 20.0,
              'kb_per_letter': 40.0, 'empty_letters': 0, 'undated_rows': 30},
             {'day': '2026-10-04', 'letters': 5, 'rows_per_letter': 17.2, 'undated_pct': 31.0,
              'hidden_per_letter': 1.0, 'todos_per_letter': 4.0, 'no_kid_pct': 20.0,
              'kb_per_letter': 40.0, 'empty_letters': 0, 'undated_rows': 87}]
    parsed = {'concerns': [
        {'severity': 'high', 'what': 'Invented closure.', 'evidence': 'School closed Friday, Oct 5'},
        {'severity': 'high', 'what': 'Bare number.', 'evidence': 'there were 19 of them'},
        {'severity': 'high', 'what': 'Wrong metric.', 'evidence': '31% of letters were hidden'},
        {'severity': 'medium', 'what': 'Right metric, report day.',
         'evidence': '31% of rows had no date yesterday'},
        {'severity': 'medium', 'what': 'Right metric, named day.',
         'evidence': 'no-date rows were 12% on Oct 3'},
        {'severity': 'low', 'what': 'Letters count.', 'evidence': 'only 5 letters went out'},
    ]}
    out = er.verify_concerns(parsed, samples, table)
    assert [c['what'] for c in out['kept']] == ['Right metric, report day.', 'Right metric, named day.',
                                                 'Letters count.']
    assert out['dropped'] == 3
    # And the dropped count is said out loud, never "found nothing".
    lines = er.section_lines({'status': 'complete', 'jumps': [], 'concerns': [], 'unproven': 3,
                              'sampled': ['a']})
    assert any('3 concerns the editor raised were dropped' in ln for ln in lines)
    assert not any('found nothing' in ln for ln in lines)


def test_a_quote_must_sit_inside_one_letter():
    a = _letter([('Soccer practice', True)])
    b = _letter([('Band concert', True)])
    samples = [({'email': 'a@x.com', 'user_id': 'u'}, {'visible': er._visible(a)}),
               ({'email': 'b@x.com', 'user_id': 'v'}, {'visible': er._visible(b)})]
    assert er.quote_proves('Soccer practice', samples)
    joined_tail = er._norm(er._visible(a))[-10:] + ' ' + er._norm(er._visible(b))[:10]
    assert not er.quote_proves(joined_tail, samples)


def test_letters_that_cannot_be_read_are_not_a_quiet_day(monkeypatch):
    db = FakeDB()
    report_day = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    for u in range(3):
        db.add(f'u{u}', report_day, '<html><body>garbage</body></html>')
    monkeypatch.setattr(er, 'letter_counts', lambda html, sent: (_ for _ in ()).throw(ValueError('bad')))
    out = er.build_editor_read(db, '2026-10-04', reader=lambda p: '{}')
    assert out['status'] == 'unreadable' and out['letters'] == 3
    lines = er.section_lines(out)
    assert any('none could be read' in ln and 'Not a clean bill' in ln for ln in lines)
    # Not cached: the next send retries instead of remembering "no letters".
    store = {}
    import app_state
    monkeypatch.setattr(app_state, 'get_json', lambda k, default=None: store.get(k, default))
    monkeypatch.setattr(app_state, 'set_json', lambda k, v: store.__setitem__(k, v))
    er.read_or_build(db, '2026-10-04', reader=lambda p: '{}')
    assert store == {}


def test_build_reads_the_week_and_the_day_and_verifies_the_models_quotes():
    db = FakeDB()
    report_day = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    for back in range(1, 8):
        d = report_day - timedelta(days=back)
        for u in range(4):
            db.add(f'u{u}', d, _letter([('Soccer practice', True), ('Picture day', True),
                                        ('Band concert', True), ('Field trip form', True)]))
    for u in range(4):
        db.add(f'u{u}', report_day, _letter([('Soccer practice', True), ('Breck fall break', False),
                                             ('CGPS game', False), ('Aveanna nurse shift', False)]))
    prompts = []

    def reader(prompt):
        prompts.append(prompt)
        assert 'DAY TABLE' in prompt and 'LETTER 1' in prompt
        return json.dumps({'headline': 'Dozens of dates vanished yesterday.', 'systemic': True,
                           'concerns': [
                               {'severity': 'high', 'what': 'Real school days lost their dates.',
                                'evidence': 'Breck fall break Date to confirm', 'letter': 1},
                               {'severity': 'medium', 'what': 'Made up.',
                                'evidence': 'the nurse quit', 'letter': 2}]})
    out = er.build_editor_read(db, '2026-10-04', reader=reader, shipped=['The date check'])
    assert out['status'] == 'complete' and out['systemic']
    assert any('rows with no date' in j for j in out['jumps'])
    assert [c['what'] for c in out['concerns']] == ['Real school days lost their dates.']
    assert 'The date check' in prompts[0]
    lines = er.section_lines(out)
    assert lines[0] == 'Dozens of dates vanished yesterday.'
    assert any(ln.startswith('[high]') for ln in lines)
    assert any('systemic' in ln for ln in lines)


def test_a_read_that_could_not_run_never_reads_as_all_fine():
    for status in ('unavailable', 'counted_only'):
        lines = er.section_lines({'status': status, 'jumps': [], 'concerns': [], 'notes': ['x']})
        assert any('Not a clean bill' in ln for ln in lines)
        assert not any('found nothing' in ln for ln in lines)
    assert er.section_lines(None) == ["The editor's read could not run today."]


def test_read_or_build_caches_a_complete_read_per_day(monkeypatch):
    store = {}
    import app_state
    monkeypatch.setattr(app_state, 'get_json', lambda k, default=None: store.get(k, default))
    monkeypatch.setattr(app_state, 'set_json', lambda k, v: store.__setitem__(k, v))
    calls = []
    monkeypatch.setattr(er, 'build_editor_read',
                        lambda db, d, reader=None, shipped=None: (calls.append(d) or
                                                                   {'status': 'complete', 'jumps': []}))
    er.read_or_build(None, '2026-10-04')
    er.read_or_build(None, '2026-10-04')
    assert calls == ['2026-10-04']
