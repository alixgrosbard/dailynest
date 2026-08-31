"""ONESHOT_PROMPT_VARIANT — the 2026-08-24 two-rules prompt experiment.

Pins: OFF = byte-identical current prompt; `slim`/`rules_first` apply to
the founder allowlist only; ONESHOT_PROMPT_VARIANT_ACCOUNTS narrows and
never widens; rules_first inserts exactly once; slim keeps the JSON
schema keys the downstream normalizer reads.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import oneshot_digest as od
import oneshot_prompt_variants as opv

FOUNDER = 'alixgrosbard@gmail.com'
OTHER = 'someone.else@gmail.com'

PROFILE = {'display_name': 'Alix Anfang Grosbard', 'email': FOUNDER}
KIDS = [
    {'name': 'Jack', 'grade': 2, 'school': 'Fieldston', 'camp': 'Camp Ramapo'},
    {'name': 'Lucie', 'grade': -1, 'school': 'Fieldston', 'camp': 'Camp Ramapo'},
]
EMAILS = [{
    'sender': 'Fieldston Lower School <lowerschool@ecfs.org>',
    'subject': '2nd Grade Curriculum Night',
    'date': '2026-08-23T18:30:00Z',
    'body': 'Dear 2nd Grade Families, join us Thursday, September 10 at 6pm.',
}]
TODAY = '2026-08-24'


@pytest.fixture
def variants_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT', raising=False)
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', raising=False)


@pytest.fixture
def slim_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'slim')
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', raising=False)


def _build(profile=PROFILE):
    return od.build_oneshot_prompt(profile, KIDS, EMAILS, TODAY,
                                   remember_block='', extra_rules='')


def test_off_is_current_prompt(variants_off):
    p = _build()
    assert 'THE TWO RULES ABOVE ALL OTHERS' not in p
    assert 'The rest of the rules:' not in p
    assert 'Read every email below and produce' in p


def test_off_apply_variant_returns_same_object(variants_off):
    base = 'BASE PROMPT'
    out = opv.apply_variant(base, PROFILE, KIDS, EMAILS, TODAY)
    assert out is base


def test_slim_applies_to_founder(slim_on):
    p = _build()
    assert 'THE TWO RULES ABOVE ALL OTHERS' in p
    assert 'The rest of the rules:' in p
    # Schema keys the normalizer reads must survive the rewrite.
    for key in ('"summary"', '"events"', '"action_items"',
                '"source_email_num"', '"source_subject"',
                '"child"', '"deadline"', '"urgency"'):
        assert key in p, key
    # Roster and emails still ride along.
    assert 'Jack' in p and 'Lucie' in p
    assert '2nd Grade Curriculum Night' in p


def test_slim_ignores_non_allowlisted(slim_on):
    p = _build({'display_name': 'Someone', 'email': OTHER})
    assert 'THE TWO RULES ABOVE ALL OTHERS' not in p
    assert 'Read every email below and produce' in p


def test_kid_week_inserts_job_and_two_rules(monkeypatch):
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'kid_week')
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', raising=False)
    p = _build()
    assert 'YOUR JOB:' in p
    assert 'THE TWO RULES ABOVE ALL OTHERS' in p
    assert p.index('YOUR JOB:') < p.index('THE TWO RULES ABOVE ALL OTHERS')
    assert p.index('THE TWO RULES ABOVE ALL OTHERS') < p.index(
        'Read every email below and produce')
    assert p.count('YOUR JOB:') == 1
    assert opv._insert_kid_week(p) == p


def test_kid_week_override_any_account(variants_off):
    p = od.build_oneshot_prompt(
        {'display_name': 'Someone', 'email': OTHER}, KIDS, EMAILS, TODAY,
        remember_block='', extra_rules='', variant_override='kid_week')
    assert 'YOUR JOB:' in p
    assert 'THE TWO RULES ABOVE ALL OTHERS' in p


def test_rules_first_inserts_exactly_once(monkeypatch):
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'rules_first')
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', raising=False)
    p = _build()
    assert p.count('THE TWO RULES ABOVE ALL OTHERS') == 1
    # The block sits before the reading instruction, and everything else
    # from the current prompt survives.
    assert p.index('THE TWO RULES ABOVE ALL OTHERS') < p.index(
        'Read every email below and produce')
    assert 'Return STRICT JSON' in p
    # Idempotent: re-applying cannot double-insert.
    assert opv._insert_two_rules(p) == p


def test_accounts_env_narrows_not_widens(monkeypatch):
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'slim')
    # Narrow to someone else: founder no longer gets the variant.
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', OTHER)
    assert opv.prompt_variant_for(FOUNDER) is None
    # And the named non-allowlisted account is NOT widened in.
    assert opv.prompt_variant_for(OTHER) is None
    # Narrowed to the founder herself still works.
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', FOUNDER)
    assert opv.prompt_variant_for(FOUNDER) == 'slim'


def test_unknown_variant_value_is_off(monkeypatch):
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'banana')
    assert opv.prompt_variant_for(FOUNDER) is None
    p = _build()
    assert 'THE TWO RULES ABOVE ALL OTHERS' not in p


def test_slim_keeps_conflicts_schema_when_enabled(slim_on, monkeypatch):
    import conflict_heads_up
    monkeypatch.setattr(conflict_heads_up, 'enabled_for', lambda e: True)
    p = _build()
    assert '"conflicts"' in p


def test_slim_prompt_is_meaningfully_shorter(slim_on, variants_off_later=None):
    slim = opv.build_slim_prompt(PROFILE, KIDS, EMAILS, TODAY,
                                 remember_block='', extra_rules='')
    os.environ.pop('ONESHOT_PROMPT_VARIANT', None)
    current = _build()
    assert len(slim) < len(current)


def test_slim_prompt_carries_calendar_facts():
    """Slim rebuilds the rulebook; calendar facts still have to ride."""
    import calendar_alert as ca
    em = {
        'sender': 'Google Calendar <calendar-notification@google.com>',
        'subject': 'Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
        'date': '2026-08-31',
        'body': 'portal chrome\n' * 400,
    }
    p = od.build_oneshot_prompt(
        {'display_name': 'Someone', 'email': OTHER}, KIDS, [em],
        '2026-08-31', remember_block='', extra_rules='',
        variant_override='slim')
    assert ca.WRITER_RULE in p
    assert '2026-09-01' in p
    assert 'THE TWO RULES ABOVE ALL OTHERS' in p


# ------------------------------------------------- admin bench override

def test_override_applies_to_any_account_env_off(variants_off):
    """The preview bench passes variant_override explicitly: it works for a
    NON-allowlisted account with the env unset, because nothing on that
    surface persists or sends."""
    p = od.build_oneshot_prompt(
        {'display_name': 'Someone', 'email': OTHER}, KIDS, EMAILS, TODAY,
        remember_block='', extra_rules='', variant_override='slim')
    assert 'THE TWO RULES ABOVE ALL OTHERS' in p
    assert 'The rest of the rules:' in p


def test_override_rules_first_for_any_account(variants_off):
    p = od.build_oneshot_prompt(
        {'display_name': 'Someone', 'email': OTHER}, KIDS, EMAILS, TODAY,
        remember_block='', extra_rules='', variant_override='rules_first')
    assert p.count('THE TWO RULES ABOVE ALL OTHERS') == 1
    assert 'Read every email below and produce' in p


def test_override_bogus_value_falls_back_to_env_path(variants_off):
    p = od.build_oneshot_prompt(
        PROFILE, KIDS, EMAILS, TODAY,
        remember_block='', extra_rules='', variant_override='banana')
    assert 'THE TWO RULES ABOVE ALL OTHERS' not in p


def test_run_oneshot_stamps_variant_marker(variants_off):
    """run_oneshot(variant_override=...) records which prompt ran so bench
    artifacts are self-describing."""
    class _Msg:
        content = [type('B', (), {
            'type': 'text',
            'text': '{"summary": "s", "events": [], "action_items": []}',
        })()]
        usage = None

    class _Client:
        class messages:
            @staticmethod
            def create(**kw):
                return _Msg()

    class _Db:
        def get_user(self, uid):
            return {'id': uid, 'email': OTHER, 'display_name': 'Someone'}

        def get_user_children(self, uid):
            return KIDS

    r = od.run_oneshot(_Db(), 'u1', days=2, model='test-model',
                       client=_Client(), emails=EMAILS,
                       variant_override='slim')
    assert 'error' not in r
    assert r.get('_prompt_variant') == 'slim'
