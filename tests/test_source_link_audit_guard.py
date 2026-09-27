"""Heuristic audit flags cannot authorize writes through the old entrypoints."""
import importlib.util
from pathlib import Path

import pytest


def test_audit_api_refuses_execute_before_any_io(tmp_path):
    from source_link_release_audit import run_page
    with pytest.raises(ValueError, match='reviewed'):
        run_page(tmp_path / 'missing.db', tmp_path / 'unused-report',
                 lambda uid: pytest.fail('Reader accessed'), execute=True,
                 quiet=lambda: pytest.fail('Quiet check accessed'))
    assert not (tmp_path / 'unused-report').exists()


def test_audit_cli_refuses_execute_before_dispatch(tmp_path, monkeypatch, capsys):
    path = Path(__file__).resolve().parents[1] / 'scripts/audit_source_links_release.py'
    spec = importlib.util.spec_from_file_location('audit_cli', path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, 'run_page', lambda *a, **k: pytest.fail('Audit dispatched'))
    result = cli.main(['--database', str(tmp_path / 'absent.db'),
                       '--report-dir', str(tmp_path / 'unused-report'), '--execute'])
    assert result == 2
    assert 'reviewed' in capsys.readouterr().err.lower()
    assert not (tmp_path / 'unused-report').exists()
