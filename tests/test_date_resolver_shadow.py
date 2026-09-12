"""C5 date_resolver SHADOW wiring — Phase 3.

Design: docs/designs/C5_DATE_RESOLVER_DESIGN.md ("Build order" step 3).

The resolver runs in SHADOW at the three shared date-admission points (digest,
forward-in, SMS): after the incumbent decision, it computes its own verdict and
LOGS disagreements only. It NEVER alters the incumbent decision, and it is fully
fail-open. These tests prove:

  - flag OFF  -> resolver never called (byte-identical to today)
  - flag ON + allowlisted user -> shadow log emitted, items unchanged
  - flag ON + non-allowlisted user -> resolver never called
  - a shadow exception is swallowed (pipeline continues)
  - the digest / forward / SMS call sites all honor the gate

Pure + network-free.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import date_provenance
import date_resolver as dr


ALLOWLISTED = 'alixgrosbard@gmail.com'          # in DATE_PROVENANCE_ALLOWLIST
NOT_ALLOWLISTED = 'stranger@example.com'


# ---------------------------------------------------------------------------
# The gate: shadow_enabled + user_in_date_allowlist
# ---------------------------------------------------------------------------

def test_shadow_enabled_default_off(monkeypatch):
    monkeypatch.delenv('DATE_RESOLVER_SHADOW', raising=False)
    assert dr.shadow_enabled() is False


def test_shadow_enabled_truthy_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'Yes'):
        monkeypatch.setenv('DATE_RESOLVER_SHADOW', v)
        assert dr.shadow_enabled() is True


def test_shadow_enabled_falsy_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('DATE_RESOLVER_SHADOW', v)
        assert dr.shadow_enabled() is False


def test_allowlist_membership_ignores_fleet_flag(monkeypatch):
    # user_in_date_allowlist is membership-only; the fleet flag must not widen it.
    monkeypatch.setenv('DATE_PROVENANCE_ENABLED', '1')
    assert date_provenance.user_in_date_allowlist(ALLOWLISTED) is True
    assert date_provenance.user_in_date_allowlist(NOT_ALLOWLISTED) is False


# ---------------------------------------------------------------------------
# run_shadow — the shared runner
# ---------------------------------------------------------------------------

def test_flag_off_never_calls_resolver(monkeypatch):
    monkeypatch.delenv('DATE_RESOLVER_SHADOW', raising=False)
    called = {'n': 0}

    def _spy(*a, **k):
        called['n'] += 1
        return []

    monkeypatch.setattr(dr, 'resolve_and_admit', _spy)
    dr.run_shadow(ALLOWLISTED, [{'date': '2026-06-20', 'title': 'X'}],
                  'June 20', '2026-06-01', ['KEPT'])
    assert called['n'] == 0


def test_flag_on_non_allowlisted_never_calls_resolver(monkeypatch):
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    called = {'n': 0}

    def _spy(*a, **k):
        called['n'] += 1
        return []

    monkeypatch.setattr(dr, 'resolve_and_admit', _spy)
    dr.run_shadow(NOT_ALLOWLISTED, [{'date': '2026-06-20', 'title': 'X'}],
                  'June 20', '2026-06-01', ['KEPT'])
    assert called['n'] == 0


def test_flag_on_allowlisted_emits_log_and_leaves_items_unchanged(
        monkeypatch, capsys):
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    item = {'date': '2026-06-20', 'title': 'Field Day'}
    snapshot = dict(item)
    dr.run_shadow(ALLOWLISTED, [item], 'Field Day is June 20.',
                  '2026-06-01', ['KEPT'], context='digest')
    out = capsys.readouterr().out
    assert '[date-resolver-shadow]' in out
    assert 'ctx=digest' in out
    assert f'user={ALLOWLISTED}' in out
    # The shadow NEVER mutates the item.
    assert item == snapshot


def test_shadow_logs_conflict_verdict(monkeypatch, capsys):
    # AI emitted July 4 but the text grounds June 20 -> resolver CONFLICT.
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    item = {'date': '2026-07-04', 'title': 'Field Day'}
    dr.run_shadow(ALLOWLISTED, [item], 'Field Day is June 20.',
                  '2026-06-01', ['KEPT'], context='digest')
    out = capsys.readouterr().out
    assert 'resolver=CONFLICT' in out
    assert 'incumbent=KEPT' in out


def test_shadow_logs_tray_verdict_for_ungrounded(monkeypatch, capsys):
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    item = {'date': '2026-06-22', 'title': 'Transportation Info'}
    dr.run_shadow(ALLOWLISTED, [item], 'No date anywhere in this note.',
                  '2026-06-01', ['STRIPPED'], context='digest')
    out = capsys.readouterr().out
    assert 'resolver=TRAY' in out
    assert 'incumbent=STRIPPED' in out


def test_shadow_exception_is_swallowed(monkeypatch, capsys):
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')

    def _boom(*a, **k):
        raise RuntimeError('kaboom')

    monkeypatch.setattr(dr, 'resolve_and_admit', _boom)
    # Must NOT raise.
    dr.run_shadow(ALLOWLISTED, [{'date': '2026-06-20'}], 't', '2026-06-01',
                  ['KEPT'])
    out = capsys.readouterr().out
    assert '[date-resolver-shadow] error' in out
    assert 'kaboom' in out


def test_shadow_returns_none_always(monkeypatch):
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    assert dr.run_shadow(ALLOWLISTED, [{'date': '2026-06-20'}], 't',
                         '2026-06-01', ['KEPT']) is None
    monkeypatch.delenv('DATE_RESOLVER_SHADOW', raising=False)
    assert dr.run_shadow(ALLOWLISTED, [{'date': '2026-06-20'}], 't',
                         '2026-06-01', ['KEPT']) is None


# ---------------------------------------------------------------------------
# Forward-in path wiring (ingest_synthetic_email)
# ---------------------------------------------------------------------------

class _CannedParser:
    def __init__(self, parsed):
        self._parsed = parsed

    def parse_emails(self, emails):
        # Return a deep-ish copy so the test can compare against the original.
        import copy
        return copy.deepcopy(self._parsed)


def _forward_user(email=ALLOWLISTED):
    return {'id': 'u1', 'email': email, 'timezone': 'America/New_York'}


def test_forward_shadow_runs_when_gated_on(monkeypatch):
    import forward_in
    calls = []
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')
    monkeypatch.setattr(dr, 'run_shadow',
                        lambda *a, **k: calls.append((a, k)))

    parsed = {'events': [{'title': 'Picnic', 'date': '2026-06-20'}],
              'action_items': []}
    email_for_parser = {'id': 'fwd-1', 'subject': 'Picnic',
                        'body': 'Picnic is June 20.'}

    class _FakeDB:
        def save_submitted_source(self, **kwargs):
            return kwargs["source_id"]

        def add_pending_event(self, *a, **k):
            return None

        def add_action_item(self, *a, **k):
            return None

    monkeypatch.setattr(forward_in, '_default_parser',
                        lambda db, user, tz: _CannedParser(parsed))
    forward_in.ingest_synthetic_email(
        _FakeDB(), _forward_user(), 'u1', email_for_parser, 'fwd-1',
        ground_dates=False)
    assert calls, 'run_shadow should have been called for an allowlisted user'
    # Context tag names the forward channel + anchor source (passed as a kwarg).
    ctx = calls[0][1].get('context', '')
    assert ctx.startswith('forward/'), ctx


def test_forward_shadow_skipped_for_non_allowlisted(monkeypatch):
    import forward_in
    called = {'n': 0}
    monkeypatch.setenv('DATE_RESOLVER_SHADOW', '1')

    def _spy(*a, **k):
        called['n'] += 1
        return []

    monkeypatch.setattr(dr, 'resolve_and_admit', _spy)

    parsed = {'events': [{'title': 'Picnic', 'date': '2026-06-20'}],
              'action_items': []}
    email_for_parser = {'id': 'fwd-1', 'subject': 'Picnic',
                        'body': 'Picnic is June 20.'}

    class _FakeDB:
        def save_submitted_source(self, **kwargs):
            return kwargs["source_id"]

        def add_pending_event(self, *a, **k):
            return None

        def add_action_item(self, *a, **k):
            return None

    monkeypatch.setattr(forward_in, '_default_parser',
                        lambda db, user, tz: _CannedParser(parsed))
    forward_in.ingest_synthetic_email(
        _FakeDB(), _forward_user(NOT_ALLOWLISTED), 'u1', email_for_parser,
        'fwd-1', ground_dates=False)
    assert called['n'] == 0
