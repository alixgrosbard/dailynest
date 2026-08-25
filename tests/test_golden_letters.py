"""Frozen real-week letters. Conserve is a net, not a second writer.

Erin / Samantha / Jordan weeks: named-kid homework stays. Confirmation
blobs and leftover catalog do not come back. No live mail. No new hide list.
"""
import json
from pathlib import Path

import pytest

import oneshot_digest


FIXTURES = Path(__file__).parent / 'fixtures' / 'golden_letters'


def _cases():
    return sorted(FIXTURES.glob('*.json'))


@pytest.mark.parametrize('path', _cases(), ids=lambda p: p.stem)
def test_golden_letter_conserve_net(path):
    data = json.loads(path.read_text())
    parsed = oneshot_digest.conserve_open_items(
        data.get('parsed') or {'events': [], 'action_items': []},
        open_actions=data.get('open_actions') or [],
        open_events=data.get('open_events') or [],
        as_of=data['as_of'],
        children=data.get('children') or [],
    )
    visible = []
    for a in parsed.get('action_items') or []:
        if a.get('_check_hidden'):
            continue
        visible.append(a.get('task') or '')
    for e in parsed.get('events') or []:
        if e.get('_check_hidden'):
            continue
        visible.append(e.get('title') or '')
    joined = ' '.join(visible)
    low = joined.lower()
    for needle in data.get('must_keep') or []:
        assert needle.lower() in low, (
            f"{data['id']}: missing {needle!r} in {visible!r}")
    for needle in data.get('must_drop') or []:
        assert needle.lower() not in low, (
            f"{data['id']}: re-admitted {needle!r} in {visible!r}")
