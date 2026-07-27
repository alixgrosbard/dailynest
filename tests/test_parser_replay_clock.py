"""Replay clock seam (as_of_date) — Amendment B6 extended to the parser's own
"today" (2026-07-27).

The September replay feeds 2025 mail into the parser while the machine clock
says 2026. Left alone, the prompt's TODAY'S DATE reads the real clock, so an
undated relative phrase ("October 5") resolves FORWARD to the next October
(2026) — a YEAR error that CANNOT happen in production (mail is parsed within
days of arrival). The fix is a test-seam `as_of_date` attribute on ClaudeParser
that anchors the prompt's TODAY'S DATE to the mail's own era.

These tests assert on the ASSEMBLED PROMPT's date line, never on a live model
call. The bedrock assertion is byte-identity of the production path (as_of_date
unset), so this seam can never change what customers get.
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser
from time_utils import today_iso, local_now


_EMAIL = {
    'id': 'm1',
    'sender': 'Temple Israel <office@templeisrael.org>',
    'subject': 'Fall happenings',
    'body': 'Sukkot on the Farm is October 5. Register by then.',
    'date': 'Mon, 15 Sep 2025 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(
            text='{"events": [], "action_items": [], '
                 '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_batch_prompt(as_of=None, email=None):
    """Assemble the main batch prompt (site 5492) with the client mocked to
    record it; return the prompt string."""
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Bodie'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    if as_of is not None:
        parser.as_of_date = as_of
    parser._parse_batch([dict(email or _EMAIL)])
    return captured['prompt']


def _capture_chunk_dates_prompt(as_of=None, email=None):
    """Assemble the newsletter dated-bullet chunk prompt (site 5022)."""
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(timezone='America/New_York')
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    if as_of is not None:
        parser.as_of_date = as_of
    parser._extract_dates_from_chunk((email or _EMAIL)['body'], dict(email or _EMAIL))
    return captured['prompt']


def _capture_completeness_prompt(as_of=None, email=None):
    """Assemble the completeness chunk prompt (site 5218)."""
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(timezone='America/New_York')
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    if as_of is not None:
        parser.as_of_date = as_of
    parser._extract_completeness_from_chunk(
        (email or _EMAIL)['body'], dict(email or _EMAIL))
    return captured['prompt']


# ---- Production path: as_of unset -> real clock, byte-identical --------------

def test_batch_prompt_unset_uses_real_clock():
    prompt = _capture_batch_prompt(as_of=None)
    real_iso = today_iso('America/New_York')
    real_display = local_now('America/New_York').strftime('%A, %B %d, %Y')
    assert f"TODAY'S DATE: {real_display}" in prompt
    assert f"TODAY'S DATE (ISO): {real_iso}" in prompt
    # The 2025 send date must NOT have leaked into the prompt's own clock.
    assert "TODAY'S DATE (ISO): 2025-" not in prompt


def test_prompt_today_iso_default_matches_today_iso():
    """The seam helper with nothing set is exactly today_iso(tz)."""
    parser = ClaudeParser(timezone='America/New_York')
    assert parser._prompt_today_iso() == today_iso('America/New_York')
    assert parser._prompt_today_iso(None) == today_iso('America/New_York')


def test_prompt_today_display_default_matches_local_now():
    parser = ClaudeParser(timezone='America/New_York')
    assert (parser._prompt_today_display()
            == local_now('America/New_York').strftime('%A, %B %d, %Y'))


# ---- as_of set -> renders at all three sites --------------------------------

def test_batch_prompt_honors_as_of_at_both_lines():
    prompt = _capture_batch_prompt(as_of='2025-09-15')
    assert "TODAY'S DATE (ISO): 2025-09-15" in prompt
    # Human-readable line: 2025-09-15 is a Monday.
    assert "TODAY'S DATE: Monday, September 15, 2025" in prompt


def test_batch_prompt_rule6_today_honors_as_of():
    """Rule 6 ('Today is ... Only extract items for today or the future.')
    shares the replay clock — otherwise replay drops in-window September items
    as 'past' against the real 2026 clock."""
    prompt = _capture_batch_prompt(as_of='2025-09-15')
    assert "6. Today is Monday, September 15, 2025." in prompt
    unset = _capture_batch_prompt(as_of=None)
    real_display = local_now('America/New_York').strftime('%A, %B %d, %Y')
    assert f"6. Today is {real_display}." in unset


def test_dates_chunk_prompt_renders_as_of_era():
    # The chunk site derives the email's own date first (per-email fidelity);
    # with the September email that is 2025-09-15, never the real 2026 clock.
    prompt = _capture_chunk_dates_prompt(as_of='2025-09-15')
    assert "TODAY'S DATE: 2025-09-15" in prompt
    assert "TODAY'S DATE: 2026-" not in prompt


def test_completeness_chunk_prompt_renders_as_of_era():
    prompt = _capture_completeness_prompt(as_of='2025-09-15')
    assert "TODAY'S DATE: 2025-09-15" in prompt
    assert "TODAY'S DATE: 2026-" not in prompt


# ---- The replay bug this fixes: undated October in Sept-2025 mail -----------

def test_september_replay_anchors_to_2025_not_2026():
    """Regression: the parser's TODAY'S DATE must be the 2025 era so the model
    resolves an undated 'October 5' to 2025, not forward to 2026. We assert on
    the assembled clock line (not a model call) — the model's own resolution is
    downstream, but it can only be right if the anchor it reads is 2025."""
    prompt = _capture_batch_prompt(as_of='2025-09-15')
    assert "TODAY'S DATE (ISO): 2025-09-15" in prompt
    # Sanity: without the seam the same replay reads the real clock's year.
    unset = _capture_batch_prompt(as_of=None)
    assert "TODAY'S DATE (ISO): 2025-09-15" not in unset


def test_bad_as_of_display_falls_back_to_real_clock():
    """A malformed as_of_date must not crash the display line; it falls back to
    the real clock rather than raising into the pipeline."""
    prompt = _capture_batch_prompt(as_of='not-a-date')
    real_display = local_now('America/New_York').strftime('%A, %B %d, %Y')
    assert f"TODAY'S DATE: {real_display}" in prompt
    # The ISO line takes the raw string through _prompt_today_iso (no parse).
    assert "TODAY'S DATE (ISO): not-a-date" in prompt
