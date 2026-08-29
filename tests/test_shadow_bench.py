"""The overnight variant lab must never be able to change a real letter.

Most of these are refusals. The bench reads mail and writes files; the day it
can touch a customer is the day it stops being a lab.
"""
import copy
import os
import re

import pytest

import shadow_bench


# --- the boundary -----------------------------------------------------------

SEND_PATH_MODULES = (
    'main.py', 'digest_sender.py', 'oneshot_digest.py', 'scheduler.py',
    'email_service.py', 'digest_recovery.py', 'letter_ledger_engine.py',
)


def test_no_send_path_imports_the_bench():
    """OFF is byte-identical by construction, not by flag discipline."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in SEND_PATH_MODULES:
        path = os.path.join(root, name)
        if not os.path.exists(path):
            continue
        src = open(path).read()
        assert not re.search(r'^\s*(import|from)\s+shadow_bench', src,
                             re.M), (
            f'{name} imports shadow_bench; the lab must stay out of the '
            f'send path entirely')


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ENABLED', raising=False)
    assert shadow_bench.bench_enabled() is False


def test_tick_does_nothing_when_off(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ENABLED', raising=False)
    assert shadow_bench.daily_tick(db=None) == 'off'


def test_scope_can_only_narrow(monkeypatch):
    monkeypatch.setenv('SHADOW_BENCH_ACCOUNTS',
                       'alixgrosbard@gmail.com,a-stranger@example.com')
    allowed, refused = shadow_bench.bench_scope()
    assert allowed == ['alixgrosbard@gmail.com']
    assert refused == ['a-stranger@example.com'], (
        'an address outside the consent list must be NAMED, never silently '
        'dropped and never silently admitted')


def test_scope_default_is_the_consent_list(monkeypatch):
    monkeypatch.delenv('SHADOW_BENCH_ACCOUNTS', raising=False)
    allowed, refused = shadow_bench.bench_scope()
    assert refused == []
    assert set(allowed) <= set(shadow_bench.BENCH_ALLOWLIST)


def test_tick_refuses_outside_the_quiet_window(monkeypatch):
    monkeypatch.setenv('SHADOW_BENCH_ENABLED', '1')
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (False, 'it is the 7am wave'))
    reason = shadow_bench.daily_tick(db=None)
    assert 'quiet window' in reason


# --- the school guard -------------------------------------------------------

@pytest.mark.parametrize('text', [
    'First Day at Sacred Heart',
    'first day of school (PS 198)',
    'Breck School: First Day of School 2026-27',
    'Submit overdue health enrollment to Breck School',
    'Picture retake day',
    'Upload medication form to Magnus Health',
    'Parent-teacher conferences',
    'Kindergarten orientation',
])
def test_real_school_rows_are_protected(text):
    assert shadow_bench.looks_school_critical(text) is True


@pytest.mark.parametrize('text', [
    'Back to school sale, 40% off',
    'Shop our back to school deals',
    'Yankee Trails charter quote #39088',
    'Fwd: There is Still Time to Join Us This Summer',
    '',
])
def test_bulk_mail_is_not_a_school_row(text):
    """An instrument that lies in our favour is worse than no instrument:
    counting a sale flyer as a lost school row would make the shipped
    policy look worse than it is."""
    assert shadow_bench.looks_school_critical(text) is False


# --- the policies -----------------------------------------------------------

def _parsed():
    return {
        'events': [
            {'title': 'First Day of School', 'child': 'Jack',
             'date': '2026-09-08', 'description': ''},
            {'title': 'Back to school sale 40% off', 'child': '',
             'date': '', 'description': ''},
            {'title': 'Soccer practice', 'child': 'Lucie',
             'date': '2026-09-09', 'description': ''},
        ],
        'action_items': [
            {'title': 'Submit health form', 'child': 'Jack',
             'deadline': '2026-09-01', 'description': ''},
        ],
    }


def _flags():
    return [
        {'title': 'First Day of School', 'cls': 'stale', 'action': 'hide',
         'kind': 'event', 'idx': 0, 'reason': 'looks old'},
        {'title': 'Back to school sale 40% off', 'cls': 'marketing',
         'action': 'hide', 'kind': 'event', 'idx': 1, 'reason': 'bulk mail'},
        {'title': 'Soccer practice', 'cls': 'duplicate', 'action': 'fold',
         'kind': 'event', 'idx': 2, 'reason': 'twin'},
    ]


def test_raw_lets_nothing_act():
    assert shadow_bench.select_flags(_flags(), 'raw', _parsed()) == []


def test_shipped_lets_everything_act():
    assert len(shadow_bench.select_flags(_flags(), 'shipped', _parsed())) == 3


def test_junk_only_drops_the_judgment_calls():
    picked = shadow_bench.select_flags(_flags(), 'junk_only', _parsed())
    classes = {f['cls'] for f in picked}
    assert classes == {'marketing', 'duplicate'}
    assert 'stale' not in classes, (
        '"this looks old" is a judgment, not a shape test')


def test_keep_school_refuses_to_drop_the_first_day():
    picked = shadow_bench.select_flags(_flags(), 'keep_school', _parsed())
    titles = {f['title'] for f in picked}
    assert 'First Day of School' not in titles
    assert 'Back to school sale 40% off' in titles, (
        'the school guard must not become a blanket amnesty for bulk mail')


def test_keep_school_matches_by_row_not_just_title():
    """A finding with a vague title still points at a real school row."""
    parsed = _parsed()
    flags = [{'title': 'item 1', 'cls': 'stale', 'action': 'hide',
              'kind': 'event', 'idx': 0}]
    assert shadow_bench.select_flags(flags, 'keep_school', parsed) == []


def test_unknown_variant_is_an_error_not_a_silent_pass():
    with pytest.raises(ValueError):
        shadow_bench.select_flags(_flags(), 'made_up', _parsed())


# --- rendering + scoring ----------------------------------------------------

def test_variants_never_mutate_the_shared_letter():
    """Every variant must start from the same bytes, or the comparison is
    measuring the writer's wobble instead of the policy."""
    parsed = _parsed()
    before = copy.deepcopy(parsed)
    for v in shadow_bench.VARIANTS:
        shadow_bench.render_variant(parsed, _flags(), v)
    assert parsed == before


def test_scores_name_the_school_row_each_policy_would_lose():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    scores = shadow_bench.score_variants(rendered, flags)

    assert scores['raw']['rows'] == 4
    assert scores['raw']['school_lost'] == 0
    assert scores['shipped']['school_lost'] == 1
    assert scores['shipped']['school_lost_rows'][0]['title'] \
        == 'First Day of School'
    assert scores['junk_only']['school_lost'] == 0
    assert scores['keep_school']['school_lost'] == 0


def test_recommendation_prefers_a_policy_that_loses_no_school_row():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    result = {'status': 'ok', 'email': 'alixgrosbard@gmail.com',
              'scores': shadow_bench.score_variants(rendered, flags)}
    rec = shadow_bench.recommend([result])
    assert rec['winner'] in ('junk_only', 'keep_school')
    assert rec['totals'][rec['winner']]['school_lost'] == 0


def test_recommendation_says_so_when_every_policy_loses_a_school_row():
    scores = {v: {'rows': 1, 'removed': 1, 'school_lost': 1,
                  'junk_kept': 0, 'school_lost_rows': [
                      {'kind': 'event', 'idx': 0, 'title': 'First Day',
                       'child': 'Jack', 'date': '', 'description': ''}]}
              for v in shadow_bench.VARIANTS}
    rec = shadow_bench.recommend([{'status': 'ok', 'email': 'x@y.com',
                                   'scores': scores}])
    assert rec.get('all_unsafe') is True
    assert 'built to protect' in rec['why']


def test_recommendation_with_nothing_to_compare():
    rec = shadow_bench.recommend([{'status': 'failed', 'email': 'x@y.com'}])
    assert rec['winner'] is None


def test_report_is_plain_english_with_no_flag_names():
    parsed = _parsed()
    flags = _flags()
    rendered = [shadow_bench.render_variant(parsed, flags, v)
                for v in shadow_bench.VARIANTS]
    result = {'status': 'ok', 'email': 'alixgrosbard@gmail.com',
              'emails_read': 61, 'findings': 3,
              'finding_classes': {'stale': 1, 'marketing': 1, 'duplicate': 1},
              'scores': shadow_bench.score_variants(rendered, flags)}
    rec = shadow_bench.recommend([result])
    body = shadow_bench._plain_report([result], rec, 'run-1')
    assert 'Nothing was sent.' in body
    assert 'First Day of School' in body
    for shouty in ('SHADOW_BENCH_ENABLED', 'CHECK_RUBRIC_ENABLED',
                   'oneshot_digest', '.py'):
        assert shouty not in body, f'{shouty} is not something Alix says'
