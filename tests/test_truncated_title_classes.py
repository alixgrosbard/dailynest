"""#267 TRUNCATED TITLE — the three classes, pinned apart by RENDERED BYTES.

Written after the 2026-07-28 repair queue showed 34 of 275 open findings
mentioning truncation / cut-off / mid-sentence, on FUTURE-dated rows (i.e. in
customers' upcoming digests). Every prior attempt at this class failed the same
way: the fix was aimed one layer from where the bytes are produced. So every
assertion here reads the ACTUAL RENDERED TITLE TEXT out of
DigestSender.generate_and_send(dry_run=True) at variant='new' — the shipping
layout for the whole fleet (resolve_render_variant) — not a parser dict and not
a helper called in isolation.

THE DISCRIMINATOR, and its third case:

  CLASS A  renderer cut, row title. digest_sender._v2_new_title_cap (280
           chars as of 2026-08-31; was 120), boundary-aware via
           preheader_clean, ALWAYS appends "...". A rendered row title
           ending in "..." was cut by the renderer.
  CLASS B  renderer cut, description ("why") line. 180 chars, truncate_clean,
           ends in the "…" character. Not this file's subject; covered by
           tests/test_fact_preserving_truncation.py + test_truncate_clean.py.
  CLASS C  PARSER stored an incomplete title. The renderer passes any title
           within the row cap through UNCHANGED, so a short rendered title
           that stops mid-phrase carries NO ellipsis and no render guard can
           recover the missing words. Fix lives in the extraction prompt
           (claude_parser._TITLE_COMPLETENESS_RULE).
  CLASS A' the case that breaks the naive discriminator: the countdown hero
           labels the item with subject_voice._short_thing, a 34-char cut that
           appends NOTHING. Its output is a RENDERER cut that looks exactly like
           CLASS C. subject_voice.short_thing_was_cut() names it; the dark
           HERO_LABEL_CUT_ELLIPSIS flag marks it.

Conflating A and C is how this class survived. The tests below pin the ellipsis
contract in BOTH directions so the two can never be merged again.
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from digest_sender import DigestSender, resolve_render_variant


# --- the real repair-queue shapes (titles only; no customer identifiers) -----

# CLASS C anchors — both rendered VERBATIM in the artifact below, both well
# under the row cap, neither carrying an ellipsis.
PARSER_CUT_CAMP_NURSE = 'Check in with Camp Nurse with child'
PARSER_CUT_SCHOOLDOC = 'Return to SchoolDoc account to update any health'

# A complete title of the same family — must be byte-identical after render.
COMPLETE_TITLE = 'Complete Over the Counter Medication Form'

# CLASS A anchors — over the row cap (DigestSender._NEW_TITLE_SOFT_CAP).
LONG_OTC = (
    'Complete the Over the Counter Medication Form and return it to the '
    'camp nurse before the first day of camp so every medication can be '
    'administered plus the signed physician authorization for each '
    'as-needed inhaler, EpiPen, and prescription listed on the camper '
    'health form before drop-off so the nurse can match every bottle to '
    'the right child on the roster'
)
LONG_RILEY = (
    'Confirm which weeks Riley is attending Camp Ramaquois and whether '
    'the bus option applies to the extended-day session this summer and '
    'whether the Friday early-dismissal van still stops at the rec center '
    'when the after-care building is closed for staff training that week '
    'plus the packing list for swim days'
)
# A single unbroken run longer than the cap: the only shape where a word
# boundary does not exist inside the budget.
LONG_ONE_WORD = 'Kindergarten' + ('supercalifragilistic' * 15)


# ---------------------------------------------------------------------------
# Render harness — the canonical path, at the variant the fleet actually gets.
# ---------------------------------------------------------------------------

def _render(text, kind='action', days=8, email='probe@example.com'):
    """Render ONE item through generate_and_send(dry_run=True) and return the
    HTML. dry_run returns the fully assembled base_html the send loop would
    mail, before any send / history write."""
    from database import Database
    tmp = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(tmp, 't.db'))
        uid = db.create_user(email, 'g-trunc-1', 'Probe Parent')
        day = (datetime.date.today() + datetime.timedelta(days=days)).isoformat()
        common = dict(child='Lucie', gmail_id='trunc-src-1',
                      source_email_id='trunc-src-1',
                      source_subject='Camp health forms',
                      source_sender='Camp Nurse <nurse@example.org>')
        parsed = {'events': [], 'coming_up': [], 'action_items': [],
                  'items_to_bring': [], 'schedule_changes': []}
        if kind == 'event':
            parsed['coming_up'] = [dict(title=text, date=f'{day} 09:00',
                                        start_time=f'{day} 09:00', **common)]
        else:
            parsed['action_items'] = [dict(task=text, deadline=f'{day} 23:59',
                                           urgency='medium', **common)]
        s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
        s._render_variant = resolve_render_variant(email, None)
        assert s._render_variant == 'new', (
            'fixture must exercise the SHIPPING layout; got '
            f'{s._render_variant!r}')
        out = s.generate_and_send([email], parsed, 1, dry_run=True) or {}
        return out.get('html') or ''
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _text_nodes(html):
    """Every distinct reader-visible text node, whitespace-collapsed."""
    txt = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', html or '',
                 flags=re.S | re.I)
    txt = re.sub(r'<[^>]+>', '\x00', txt)
    out, seen = [], set()
    for chunk in txt.split('\x00'):
        c = re.sub(r'(&nbsp;|\s)+', ' ', chunk).strip()
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _rendered_row_title(html, stored):
    """The ROW title text a parent reads as the item's name.

    Identified as the longest node carrying the stored title's opening words,
    excluding the hero ("Next up: ...") and preheader ("Also: ...") label slots.
    An EVENT row prefixes the source org onto the same node ("Camp Nurse Confirm
    which weeks ..."), which is a render ADDITION and not part of this class, so
    the returned string starts at the title itself.
    """
    head = ' '.join(stored.split()[:3])[:28]
    cands = [n for n in _text_nodes(html)
             if head in n and not n.startswith(('Next up:', 'Also:'))]
    assert cands, f'no rendered node carries {head!r}'
    node = max(cands, key=len)
    return node[node.index(head):]


def _hero_label_node(html):
    """The countdown hero narrative ("Next up: ... Nothing needs you before
    then."), or None when this digest state didn't produce one."""
    for n in _text_nodes(html):
        if n.startswith('Next up:'):
            return n
    return None


# ---------------------------------------------------------------------------
# CLASS C — the parser stored it incomplete. The renderer must NOT touch it,
# and must NOT dress it up with an ellipsis it did not earn.
# ---------------------------------------------------------------------------

class TestClassCParserStoredIncomplete:
    @pytest.mark.parametrize('stored', [PARSER_CUT_CAMP_NURSE,
                                        PARSER_CUT_SCHOOLDOC])
    @pytest.mark.parametrize('kind', ['action', 'event'])
    def test_short_incomplete_title_renders_verbatim(self, stored, kind):
        """ARTIFACT: the bytes a parent reads are exactly what was stored.

        Both anchors are under the row cap, so no render path shortens
        them. That is the proof these two repair-queue findings are CLASS C: the
        missing words were never in the database, so no renderer change can fix
        them.
        """
        got = _rendered_row_title(_render(stored, kind=kind), stored)
        assert got == stored

    @pytest.mark.parametrize('stored', [PARSER_CUT_CAMP_NURSE,
                                       PARSER_CUT_SCHOOLDOC])
    def test_class_c_carries_no_ellipsis(self, stored):
        """THE DISCRIMINATOR, direction 1: no ellipsis => not a renderer cut.

        If this ever fails, the renderer started shortening titles below the
        row cap and the classification of every truncation finding has to
        be redone.
        """
        got = _rendered_row_title(_render(stored), stored)
        assert not got.endswith('...')
        assert not got.endswith('…')

    def test_complete_title_is_byte_identical(self):
        got = _rendered_row_title(_render(COMPLETE_TITLE), COMPLETE_TITLE)
        assert got == COMPLETE_TITLE


# ---------------------------------------------------------------------------
# CLASS A — the renderer cut the row title. Boundary-aware + always ellipsed.
# ---------------------------------------------------------------------------

class TestClassARowTitleCap:
    @pytest.mark.parametrize('stored', [LONG_OTC, LONG_RILEY])
    @pytest.mark.parametrize('kind', ['action', 'event'])
    def test_over_cap_title_is_cut_and_says_so(self, stored, kind):
        """THE DISCRIMINATOR, direction 2: a renderer cut ALWAYS ends '...'."""
        cap = DigestSender._NEW_TITLE_SOFT_CAP
        assert len(stored) > cap, 'fixture must exceed the row cap'
        got = _rendered_row_title(_render(stored, kind=kind), stored)
        assert got != stored, 'a title over the row cap must be shortened'
        assert got.endswith('...'), f'renderer cut must be visible: {got!r}'

    @pytest.mark.parametrize('stored', [LONG_OTC, LONG_RILEY])
    def test_cut_lands_on_a_word_boundary_never_mid_word(self, stored):
        """No dangling fragment: every rendered word is a WHOLE stored word."""
        got = _rendered_row_title(_render(stored), stored)
        body = got[:-3] if got.endswith('...') else got
        stored_words = set(stored.split())
        for w in body.split():
            assert w in stored_words, f'mid-word fragment {w!r} in {got!r}'

    @pytest.mark.parametrize('stored', [LONG_OTC, LONG_RILEY])
    def test_cut_is_a_prefix_of_the_stored_title(self, stored):
        """The renderer may only DROP a tail — never reorder or invent words."""
        got = _rendered_row_title(_render(stored), stored)
        body = got[:-3] if got.endswith('...') else got
        assert stored.startswith(body.rstrip(' ,;:-'))

    def test_unbreakable_single_word_still_signals_the_cut(self):
        """A run with no space inside the budget is the one shape where a word
        boundary does not exist. It must still admit the cut rather than ship a
        silently amputated word."""
        got = _rendered_row_title(_render(LONG_ONE_WORD), LONG_ONE_WORD)
        assert got != LONG_ONE_WORD
        assert got.endswith('...')


# ---------------------------------------------------------------------------
# CLASS A' — the hero label: a RENDERER cut that wears CLASS C's clothes.
# This is the case the naive discriminator gets wrong; pin both flag states.
# ---------------------------------------------------------------------------

class TestClassAPrimeHeroLabel:
    def test_predicate_reports_the_cut_and_the_non_cut(self):
        from subject_voice import short_thing_was_cut, _short_thing
        assert short_thing_was_cut(LONG_RILEY) is True
        assert short_thing_was_cut(LONG_OTC) is True
        # A label that fits is not a cut, and _short_thing left it whole.
        assert short_thing_was_cut('Soccer practice') is False
        assert _short_thing('Soccer practice') == 'Soccer practice'
        # Never raises on junk.
        assert short_thing_was_cut(None) is False
        assert short_thing_was_cut('') is False

    def test_flag_off_hero_label_is_byte_identical(self, monkeypatch):
        """Default OFF: the hero narrative keeps today's exact bytes — a cut
        label with NO ellipsis. Documented, not endorsed."""
        monkeypatch.delenv('HERO_LABEL_CUT_ELLIPSIS', raising=False)
        node = _hero_label_node(_render(LONG_RILEY))
        assert node is not None, 'fixture must produce the countdown hero'
        assert 'Confirm which weeks Riley on ' in node
        assert '…' not in node

    def test_flag_on_marks_the_cut_in_the_rendered_bytes(self, monkeypatch):
        monkeypatch.setenv('HERO_LABEL_CUT_ELLIPSIS', '1')
        node = _hero_label_node(_render(LONG_RILEY))
        assert node is not None
        assert 'Confirm which weeks Riley… on ' in node

    def test_flag_on_leaves_a_fitting_label_alone(self, monkeypatch):
        """A label short enough to survive _short_thing whole gets no ellipsis
        even with the flag on — the mark tracks the CUT, not the flag."""
        monkeypatch.setenv('HERO_LABEL_CUT_ELLIPSIS', '1')
        node = _hero_label_node(_render('Soccer practice'))
        assert node is not None
        assert 'Soccer practice on ' in node
        assert '…' not in node

    def test_flag_on_never_touches_the_row_title(self, monkeypatch):
        """The hero mark is narrative-only: the row title keeps the CLASS A
        '...' contract, so the discriminator still separates the classes."""
        monkeypatch.setenv('HERO_LABEL_CUT_ELLIPSIS', '1')
        html = _render(LONG_RILEY)
        got = _rendered_row_title(html, LONG_RILEY)
        assert got.endswith('...')
        assert not got.endswith('…')

    def test_flag_on_fails_open_when_the_predicate_raises(self, monkeypatch):
        """An error in the mark must keep the label, never drop the narrative."""
        monkeypatch.setenv('HERO_LABEL_CUT_ELLIPSIS', '1')
        import subject_voice as sv

        def boom(_):
            raise RuntimeError('predicate exploded')

        monkeypatch.setattr(sv, 'short_thing_was_cut', boom)
        node = _hero_label_node(_render(LONG_RILEY))
        assert node is not None
        assert 'Confirm which weeks Riley on ' in node


# ---------------------------------------------------------------------------
# CLASS C fix — the extraction prompt. Gating + off-path byte identity.
# ---------------------------------------------------------------------------

class TestTitleCompletenessPrompt:
    def _prompt(self, user_email='probe@example.com'):
        import types
        from claude_parser import ClaudeParser
        captured = {}

        class _Resp:
            stop_reason = 'end_turn'

            def __init__(self):
                self.content = [types.SimpleNamespace(
                    text='{"events": [], "action_items": [], '
                         '"schedule_changes": [], "items_to_bring": []}')]

        class _Messages:
            def create(self, **kwargs):
                captured['prompt'] = kwargs['messages'][0]['content']
                return _Resp()

        p = ClaudeParser(user_name='Probe',
                         known_children=[{'name': 'Lucie'}],
                         user_email=user_email,
                         timezone='America/New_York')
        p.client = types.SimpleNamespace(messages=_Messages())
        p._parse_batch([{
            'id': 'm1',
            'sender': 'Camp Nurse <nurse@example.org>',
            'subject': 'Camp health forms',
            'body': 'Return to your SchoolDoc account to update health info.',
            'date': 'Mon, 27 Jul 2026 09:00:00 -0400',
        }])
        return captured.get('prompt') or ''

    def test_flag_off_prompt_has_no_block(self, monkeypatch):
        monkeypatch.delenv('TITLE_COMPLETENESS_PROMPT', raising=False)
        assert 'TITLE COMPLETENESS rule' not in self._prompt()

    def test_flag_on_adds_the_rule_verbatim(self, monkeypatch):
        from claude_parser import _TITLE_COMPLETENESS_RULE
        monkeypatch.setenv('TITLE_COMPLETENESS_PROMPT', '1')
        prompt = self._prompt()
        assert _TITLE_COMPLETENESS_RULE in prompt
        # Both real repair-queue anchors are taught by name.
        assert PARSER_CUT_SCHOOLDOC in prompt
        assert PARSER_CUT_CAMP_NURSE in prompt

    def test_off_prompt_is_byte_identical_to_on_prompt_minus_the_block(
            self, monkeypatch):
        """The bedrock assertion: flipping the flag adds the block and changes
        NOTHING else in a prompt that touches every extraction."""
        from claude_parser import _TITLE_COMPLETENESS_RULE
        monkeypatch.delenv('TITLE_COMPLETENESS_PROMPT', raising=False)
        off = self._prompt()
        monkeypatch.setenv('TITLE_COMPLETENESS_PROMPT', '1')
        on = self._prompt()
        assert on != off
        assert on.replace(_TITLE_COMPLETENESS_RULE, '') == off

    def test_block_slots_in_with_a_blank_line_either_side(self, monkeypatch):
        monkeypatch.setenv('TITLE_COMPLETENESS_PROMPT', '1')
        prompt = self._prompt()
        assert '\n\nTITLE COMPLETENESS rule' in prompt
        assert 'longer cut one.\n\nACTION-EVENT LINKING rules:' in prompt

    def test_rule_forbids_a_parser_supplied_ellipsis(self):
        """A parser-emitted "..." would be indistinguishable from the CLASS A
        renderer marker, which is exactly what makes the classes conflatable."""
        from claude_parser import _TITLE_COMPLETENESS_RULE
        assert 'Never signal incompleteness with punctuation' in \
            _TITLE_COMPLETENESS_RULE
