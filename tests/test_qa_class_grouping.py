"""QA_CLASS_GROUPING — group morning-report findings by ROOT CAUSE, not family.

The defect this closes: `_finding_fingerprint` signs a finding as
`user_email | normalized text`, so one root cause hitting nine families
produces nine unrelated fingerprints and nine scattered lines, none of them
urgent-looking. Blast radius is the fact that makes a class obviously worth
fixing and the per-user signature cannot express it.

The real specimen behind these tests: one unyeared "July 5" line in a camp
guide seeded a phantom 2027-07-05 event in nine separate accounts.

Covers:
  - nine accounts, one root cause -> ONE class, family_count 9
  - the per-user fingerprint is UNCHANGED (sighting history must not move)
  - ranking is severity FIRST, blast radius second
  - a class with a built-but-OFF flag names the flag and its live state
  - an unmapped class says so loudly rather than implying no fix exists
  - flag OFF -> the report is byte-identical to the pre-change build
"""
import importlib

import pytest


class _FpDB:
    """Minimal db double: enough surface for build_morning_report to run."""

    def __init__(self, findings=None, history=None, fix_signals=None):
        self._findings = findings or []
        self._history = history or {}
        self._fix_signals = fix_signals or []

    def get_recent_qa_findings(self, hours=30):
        return list(self._findings)

    def record_finding_sighting(self, fp, user_email=None, text=None,
                                digest_date=None, run_date=None):
        return True

    def get_finding_sighting_history(self, fingerprints=None, lookback_days=45):
        if fingerprints is None:
            return dict(self._history)
        want = set(fingerprints)
        return {fp: v for fp, v in self._history.items() if fp in want}

    def finding_fix_signals_since(self, lookback_days=45):
        return list(self._fix_signals)

    def gate_day_stats(self, day):
        return {'sent': 5, 'alerted': 0, 'held': 0, 'released': 0}

    def quality_events_summary(self, s, e):
        return {'held': 0, 'auto_fixed': 0, 'hidden': 0, 'flagged': 0,
                'flagged_by_type': {}, 'auto_fixed_by_type': {}}

    def _connection(self):
        raise RuntimeError("no db")


def _finding(user, msg, bucket='novel', severity='high', digest_date='Aug 9'):
    return {'user_email': user, 'message': msg, 'bucket': bucket,
            'severity': severity, 'digest_date': digest_date, 'check_id': 'x'}


# The nine-account specimen. Same root cause, nine families, and the date
# token differs per account exactly as it does in real findings.
_NINE = [
    _finding(f'parent{i}@example.com',
             f'A phantom event dated July 5 2027 appears in Coming Up, '
             f'sourced from an unyeared line in the camp guide (row {i})')
    for i in range(9)
]


def _fresh(monkeypatch):
    monkeypatch.delenv('QA_CLASS_GROUPING', raising=False)
    import morning_report
    importlib.reload(morning_report)
    return morning_report


# --------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------
def test_nine_accounts_one_root_cause_group_as_one_class(monkeypatch):
    mr = _fresh(monkeypatch)
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in _NINE]
    groups = mr.group_findings_by_class(annotated)

    assert len(groups) == 1, "nine families of one root cause must be ONE class"
    assert groups[0]['family_count'] == 9


def test_per_user_fingerprint_is_untouched(monkeypatch):
    """Sighting history, the age suffix and repaired-marking all key off the
    per-user fingerprint. Grouping must not have moved it."""
    mr = _fresh(monkeypatch)
    a, b = _NINE[0], _NINE[1]
    assert mr._finding_fingerprint(a) != mr._finding_fingerprint(b)
    assert mr._finding_fingerprint(a).startswith('parent0@example.com|')
    # ...while the class signature drops the user and collapses them.
    assert mr._class_fingerprint(a) == mr._class_fingerprint(b)
    assert '@' not in mr._class_fingerprint(a)


def test_fixed_findings_are_excluded_from_classes(monkeypatch):
    mr = _fresh(monkeypatch)
    annotated = [(r, mr._finding_fingerprint(r), 3, True) for r in _NINE]
    assert mr.group_findings_by_class(annotated) == []


# --------------------------------------------------------------------------
# Ranking: severity first, blast radius second
# --------------------------------------------------------------------------
def test_severity_outranks_family_count(monkeypatch):
    """A fabricated date reaching 3 families outranks a cosmetic repeat
    reaching 12. Ranking on family count alone inverts this, which is the
    whole reason severity leads the sort key."""
    mr = _fresh(monkeypatch)
    severe = [_finding(f'a{i}@x.com', 'Event shows a fabricated date not in '
                                      'the source email', severity='catastrophic')
              for i in range(3)]
    cosmetic = [_finding(f'b{i}@x.com', 'The detail line repeats the title of '
                                        'its own row', severity='low')
                for i in range(12)]
    annotated = [(r, mr._finding_fingerprint(r), 1, False)
                 for r in cosmetic + severe]

    groups = mr.group_findings_by_class(annotated)
    assert groups[0]['severity'] == 'catastrophic'
    assert groups[0]['family_count'] == 3
    assert groups[1]['family_count'] == 12


def test_blast_radius_breaks_ties_within_a_severity_band(monkeypatch):
    mr = _fresh(monkeypatch)
    big = [_finding(f'a{i}@x.com', 'Wrong kid on a community item',
                    severity='high') for i in range(7)]
    small = [_finding(f'b{i}@x.com', 'Registration task stops mid sentence',
                      severity='high') for i in range(2)]
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in small + big]

    groups = mr.group_findings_by_class(annotated)
    assert groups[0]['family_count'] == 7
    assert groups[1]['family_count'] == 2


# --------------------------------------------------------------------------
# Dark-flag lookup — the failure this exists to prevent
# --------------------------------------------------------------------------
def test_mapped_class_names_the_existing_flag_and_its_live_state(monkeypatch):
    """For three nights the nightly run filed adult-content-on-a-kid as new
    work while ACTIVITY_ROUTING_AGE_BOUND, a built fix for exactly that class,
    sat dark and unmentioned."""
    mr = _fresh(monkeypatch)
    monkeypatch.delenv('ACTIVITY_ROUTING_AGE_BOUND', raising=False)
    rows = [_finding(f'p{i}@x.com',
                     "An adult women's Bible study is assigned to a child")
            for i in range(3)]
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in rows]

    text = '\n'.join(mr.defect_class_lines(annotated))
    assert 'ACTIVITY_ROUTING_AGE_BOUND' in text
    assert 'NOT SET' in text
    assert '/admin/flags' in text


def test_mapped_class_reports_a_set_flag_verbatim(monkeypatch):
    """Bool and kill-switch flags read the same string with opposite meanings,
    so the report prints the raw value rather than interpreting it."""
    mr = _fresh(monkeypatch)
    monkeypatch.setenv('ACTIVITY_ROUTING_AGE_BOUND', '1')
    rows = [_finding('p@x.com',
                     "An adult women's Bible study is assigned to a child")]
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in rows]

    text = '\n'.join(mr.defect_class_lines(annotated))
    assert 'ACTIVITY_ROUTING_AGE_BOUND=1' in text


def test_unmapped_class_fails_loud(monkeypatch):
    """A stale map fails in the direction that hurts: silence implies no fix
    exists. An unmapped class must say so and point at /admin/flags."""
    mr = _fresh(monkeypatch)
    rows = [_finding('p@x.com', 'Some entirely novel shape nobody mapped yet')]
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in rows]

    text = '\n'.join(mr.defect_class_lines(annotated))
    assert 'No flag mapped for this class' in text
    assert '/admin/flags' in text


# --------------------------------------------------------------------------
# The section leads with blast radius
# --------------------------------------------------------------------------
def test_section_leads_with_the_top_class_and_its_family_count(monkeypatch):
    mr = _fresh(monkeypatch)
    annotated = [(r, mr._finding_fingerprint(r), 1, False) for r in _NINE]
    lines = mr.defect_class_lines(annotated)
    assert lines[0].startswith('DEFECT CLASSES')
    assert '9 families affected' in lines[1]
    assert lines[1].lstrip().startswith('TOP CLASS')


# --------------------------------------------------------------------------
# OFF is byte-identical
# --------------------------------------------------------------------------
def _report_text(monkeypatch, findings, history):
    import morning_report
    importlib.reload(morning_report)
    db = _FpDB(findings=findings, history=history)
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-08-10', needs_founder_path='/nonexistent')
    return text


def test_flag_off_is_byte_identical(monkeypatch, tmp_path):
    history = {}
    import morning_report
    importlib.reload(morning_report)
    for r in _NINE:
        history[morning_report._finding_fingerprint(r)] = {
            'first_seen': '2026-08-08', 'last_seen': '2026-08-10',
            'days': 3, 'text': 'x'}

    monkeypatch.delenv('QA_CLASS_GROUPING', raising=False)
    off_unset = _report_text(monkeypatch, _NINE, history)

    monkeypatch.setenv('QA_CLASS_GROUPING', '0')
    off_zero = _report_text(monkeypatch, _NINE, history)

    assert off_unset == off_zero
    assert 'DEFECT CLASSES' not in off_unset
    assert 'Work these at' not in off_unset

    monkeypatch.setenv('QA_CLASS_GROUPING', '1')
    on = _report_text(monkeypatch, _NINE, history)
    assert 'DEFECT CLASSES' in on
    assert '9 families affected' in on
    assert on != off_unset


def test_garbage_flag_value_is_off(monkeypatch):
    """House env_flag semantics: a default-OFF flag is ON only for
    {1,true,yes,on}. Anything else, including garbage, stays OFF."""
    import morning_report
    importlib.reload(morning_report)
    monkeypatch.setenv('QA_CLASS_GROUPING', 'garbage')
    assert morning_report._class_grouping_enabled() is False


# --------------------------------------------------------------------------
# The markdown fix-brief queue is gone for good
# --------------------------------------------------------------------------
def test_no_markdown_brief_is_ever_written(monkeypatch, tmp_path):
    """The escalation wrote to the web service's disposable disk and never
    reached git, so the fixer's queue read empty for its whole life. It was
    deleted, not repaired: the findings table already is the queue."""
    import morning_report
    importlib.reload(morning_report)
    assert not hasattr(morning_report, 'write_fix_briefs')
    assert not hasattr(morning_report, 'REPEAT_OFFENDERS_PATH')

    ro = tmp_path / 'REPEAT_OFFENDERS.md'
    history = {}
    for r in _NINE:
        history[morning_report._finding_fingerprint(r)] = {
            'first_seen': '2026-08-08', 'last_seen': '2026-08-10',
            'days': 3, 'text': 'x'}
    db = _FpDB(findings=_NINE, history=history)
    # The deprecated kwarg is still accepted so existing callers keep working.
    morning_report.build_morning_report(
        db, None, today_iso='2026-08-10', needs_founder_path='/nonexistent',
        repeat_offenders_path=str(ro))
    assert not ro.exists()


def test_repeat_offender_section_names_the_real_queue_when_on(monkeypatch):
    import morning_report
    importlib.reload(morning_report)
    monkeypatch.setenv('QA_CLASS_GROUPING', '1')
    history = {}
    for r in _NINE:
        history[morning_report._finding_fingerprint(r)] = {
            'first_seen': '2026-08-08', 'last_seen': '2026-08-10',
            'days': 3, 'text': 'x'}
    db = _FpDB(findings=_NINE, history=history)
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-08-10', needs_founder_path='/nonexistent')
    assert 'REPEAT OFFENDERS' in text
    assert '/admin/qa/findings' in text
