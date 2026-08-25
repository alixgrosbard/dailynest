"""Replay Erin / Samantha / Jordan weeks as titles-only golden letters.

No real PII bodies. Conserving open homework must keep named-kid
homework and must not re-admit confirmation blobs or leftover catalog.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import oneshot_digest


_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "golden_letters"


def _load_pack(name: str) -> dict:
    return json.loads((_FIXTURES / f"{name}.json").read_text())


@pytest.mark.parametrize("pack_name", ["erin_sunday", "samantha_week", "jordan_week"])
def test_golden_letter_conserve_keeps_homework_drops_blobs(pack_name):
    pack = _load_pack(pack_name)
    out = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=pack.get('open_actions') or [],
        open_events=pack.get('open_events') or [],
        as_of=pack.get('as_of'),
        children=pack.get('children') or [],
    )
    tasks = [a.get('task') or '' for a in out.get('action_items') or []]
    stored = [(a.get('_store_title') or a.get('task') or '')
              for a in out.get('action_items') or []]
    blob = ' '.join(stored + tasks).lower()
    for needle in pack['must_keep']:
        assert needle.lower() in blob, (
            f'{pack_name} dropped homework {needle!r}; kept={stored}')
    for needle in pack['must_drop']:
        assert needle.lower() not in blob, (
            f'{pack_name} re-admitted {needle!r}; kept={stored}')
    for title in stored + tasks:
        low = title.lower()
        assert 'confirmation' not in low, (
            f'{pack_name} kept confirmation blob: {title}')
        assert 'leftover' not in low, (
            f'{pack_name} kept leftover catalog: {title}')
