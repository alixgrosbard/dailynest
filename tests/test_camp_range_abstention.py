"""Rule 2h cross-month range: ABSTAIN, never guess the end (task #30).

Rule 2h used to GUESS an unverifiable end month/day ("June 25 - 14" -> forced
"July 14"; "June 25 - August" -> invented "Aug 31"). strip_guessed_dates only
grounded the START, so those fabricated ends sailed through. The prompt now
instructs the model to ABSTAIN: resolve each endpoint only from what the source
states, emit start-only when the end is a bare day or bare month.

We can't unit-test the model. We CAN assert the prompt no longer carries the
guessing instructions and now carries the abstention rules. The deterministic
net for a model that ignores the instruction is tested in
test_date_provenance.py (end_date grounding).
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser


_EMAIL = {
    'id': 'm1',
    'sender': 'Camp Walden <info@campwalden.org>',
    'subject': 'Summer at Camp Walden',
    'body': 'Camp runs June 25 - August.',
    'date': 'Mon, 15 Jun 2026 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(text='{"events": [], "action_items": [], '
                                           '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_prompt():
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
    parser._parse_batch([dict(_EMAIL)])
    return captured['prompt']


def test_abstention_text_present():
    p = _capture_prompt()
    assert 'ABSTAIN, NEVER GUESS THE END' in p
    assert 'emit the START event ONLY' in p
    assert 'Never invent a day' in p
    # Full-form cross-month still sets end_date.
    assert "'June 25 - August 14' -> date='June 25', end_date='Aug 14'" in p \
        or "June 25 - August 14" in p


def test_old_guessing_instructions_removed():
    p = _capture_prompt()
    # The month-guessing heuristics are gone.
    assert 'Use the LATER month for the end' not in p
    assert 'last day of that month as the end_date' not in p
    assert "end_date='July 14'" not in p       # the old bare-day guess


def test_abstention_still_emits_start():
    p = _capture_prompt()
    assert 'ALWAYS still emit the start event' in p


def test_named_theme_days_never_fold_into_week_card():
    """Founder decision A (2026-07-13): Water Day stands alone even with no
    parent action; only non-theme filler folds."""
    from event_consolidation import fold_camp_recap_events, _THEME_DAY_TITLE_RE
    assert _THEME_DAY_TITLE_RE.search('Water Day')
    assert _THEME_DAY_TITLE_RE.search('Green Day at Ramapo')
    assert not _THEME_DAY_TITLE_RE.search('Lunch Menu for the week')
    base = {'source_email_id': 'g1', '_camp_tier_source': True}
    parsed = {'events': [
        dict(base, title='Water Day', date='2026-07-15'),
        dict(base, title='Wacky Day', date='2026-07-16'),
        dict(base, title='Lunch Menu Update', date='2026-07-13'),
        dict(base, title='Pool Maintenance Notice', date='2026-07-14'),
        dict(base, title='Camp Photos Posted', date='2026-07-14'),
    ]}
    fold_camp_recap_events(parsed)
    titles = [e.get('title') for e in parsed['events']]
    assert 'Water Day' in titles
    assert 'Wacky Day' in titles
