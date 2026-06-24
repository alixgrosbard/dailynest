"""CAMP_GUIDE_V2 table-robust pairing — the gated same-line guard that catches a
flattened-table date<->event mis-alignment (the Water Day mis-date class).

The whole point of V2 is to be INERT until the env flag is flipped, and when
armed, to drop ONLY a provable mis-alignment (explicit same-line False) while
never over-dropping generic-but-real rows (None). These tests lock both.
"""
import os
import importlib

import claude_parser as cp


# A flattened camp-schedule table: each row survives as its OWN line even though
# the columns ran together — exactly what PDF/HTML table extraction produces.
GUIDE = (
    "Summer 2026 Special Days\n"
    "July 9   Water Day - campers wear bathing suits\n"
    "July 15  Carnival and color war finale\n"
    "July 22  Visiting Day for families\n"
)


def test_v2_flag_defaults_off():
    """Default OFF -> the focused extractor + pairing behave exactly as before."""
    os.environ.pop('CAMP_GUIDE_V2', None)
    assert cp._camp_guide_v2_enabled() is False


def test_v2_flag_reads_truthy_values():
    for v in ('1', 'true', 'YES', 'on'):
        os.environ['CAMP_GUIDE_V2'] = v
        assert cp._camp_guide_v2_enabled() is True
    for v in ('0', 'false', 'no', 'off', ''):
        os.environ['CAMP_GUIDE_V2'] = v
        assert cp._camp_guide_v2_enabled() is False
    os.environ.pop('CAMP_GUIDE_V2', None)


def test_correct_pairing_is_same_line():
    # Water Day genuinely belongs to July 9 -> 'water' shares that line.
    assert cp._date_title_same_line('2026-07-09', 'Water Day', GUIDE) is True


def test_table_misalignment_is_caught():
    # The bug: the model stamps Water Day on July 15 (Carnival's row). 'water'
    # never shares the July 15 line -> explicit False -> V2 drops it.
    assert cp._date_title_same_line('2026-07-15', 'Water Day', GUIDE) is False


def test_generic_title_is_undecidable_never_dropped():
    # No distinctive token -> None, so the caller must NOT drop (protects real
    # but generic rows like 'First Day of Camp').
    assert cp._date_title_same_line('2026-07-09', 'First Day of Camp', GUIDE) is None


def test_absent_date_is_undecidable():
    # Date isn't in the guide at all -> None (can't judge from this content).
    assert cp._date_title_same_line('2026-08-30', 'Water Day', GUIDE) is None


def test_focused_extract_picks_v2_prompt_when_armed(monkeypatch):
    """When armed, the focused extractor sends the table-aware V2 prompt."""
    sent = {}

    class _Resp:
        content = []

    class _Msgs:
        def create(self, **kw):
            sent['prompt'] = kw['messages'][0]['content']
            return _Resp()

    class _Client:
        messages = _Msgs()

    monkeypatch.setenv('CAMP_GUIDE_V2', '1')
    cp._focused_guide_extract('July 9 Water Day', _Client(), 'm')
    assert 'flattened' in sent['prompt'].lower()
    assert 'omit' in sent['prompt'].lower()

    monkeypatch.delenv('CAMP_GUIDE_V2', raising=False)
    cp._focused_guide_extract('July 9 Water Day', _Client(), 'm')
    assert 'flattened' not in sent['prompt'].lower()
