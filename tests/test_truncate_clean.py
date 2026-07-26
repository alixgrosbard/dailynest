"""Descriptions must not end on a dangling connector.

Founder spot-check 2026-07-25 (joshgold). His digest carried:

    "Therapy call rescheduled to Monday 7/27 at 1:15 PM (moved from Wednesday
     7/29 because Erica is traveling that week; Tuesday 7/28 was unavailable
     due to campers being at a…"

The cut landed on a word boundary, so truncate_at_word was satisfied. But
"at a…" promises a noun the reader will never see, which reads like the
product broke mid-sentence. The preheader has retreated over these tails
since June; the description path never did.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from title_utils import truncate_at_word, truncate_clean  # noqa: E402


class TestNeverEndsOnADanglingWord:
    def test_founder_anchor_drops_the_trailing_article(self):
        src = ('Therapy call rescheduled to Monday 7/27 at 1:15 PM (moved '
               'from Wednesday 7/29 because Erica is traveling that week; '
               'Tuesday 7/28 was unavailable due to campers being at a '
               'field trip that afternoon.')

        def _tail(s):
            return s.rstrip('…').rstrip().rsplit(' ', 1)[-1].lower()

        # Find the cut width that reproduces the founder's exact output
        # ("...campers being at a…") rather than hardcoding a char count that
        # depends on the fixture's wording.
        bad = [n for n in range(60, len(src))
               if _tail(truncate_at_word(src, n)) == 'a']
        assert bad, 'fixture never reproduces the dangling-article cut'

        for n in bad:
            assert _tail(truncate_at_word(src, n)) == 'a'   # the bug
            assert _tail(truncate_clean(src, n)) not in ('a', 'at')  # fixed

    def test_retreats_over_a_trailing_preposition(self):
        src = 'Bring a water bottle and a labelled towel for the trip to ' + \
              'the aquarium with the rest of the group and also with'
        out = truncate_clean(src, 100)
        assert not out.rstrip('…').rstrip().endswith('with')

    def test_keeps_the_ellipsis_so_truncation_is_visible(self):
        src = 'x' * 50 + ' and then a great deal more text follows here ' * 5
        assert truncate_clean(src, 80).endswith('…')

    def test_short_text_is_returned_whole_without_an_ellipsis(self):
        assert truncate_clean('All set for Friday.', 180) == \
            'All set for Friday.'

    def test_unclosed_parenthetical_is_dropped(self):
        src = ('Dress camper in pajamas for the morning assembly (and '
               'optionally bring a stuffed animal from home for the reading '
               'corner activity)')
        out = truncate_clean(src, 70)
        assert '(' not in out


class TestFailOpen:
    def test_empty_and_none(self):
        assert truncate_clean('', 180) == ''
        assert truncate_clean(None, 180) == ''

    def test_zero_and_negative_limit(self):
        assert truncate_clean('anything', 0) == ''
        assert truncate_clean('anything', -5) == ''

    def test_non_string_input_does_not_raise(self):
        assert isinstance(truncate_clean(12345, 180), str)


class TestWiredIntoTheDescriptionPath:
    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'digest_sender.py')).read()

    def test_description_truncation_uses_the_clean_variant(self):
        src = self._src()
        assert 'why = truncate_clean(_lead_text, 180)' in src
        assert 'truncate_clean' in src.split('from title_utils import')[1][:200]


class TestEndMarkerReadsAsWords:
    """The parser marks the closing occurrence of a multi-day range "(end)".
    That is its shorthand, not language a parent knows. Founder spot-check
    2026-07-25 (allisonrothbart): "Fall 2026 Athletics Preseason Schedule
    (end)" read as a stray fragment."""

    def _clean(self, t):
        from digest_sender import DigestSender
        return DigestSender._v2_sanitize_title(t)

    def test_founder_anchor(self):
        out = self._clean('Fall 2026 Athletics Preseason Schedule (end)')
        assert '(end)' not in out.lower()
        assert 'last day' in out.lower()

    def test_capitalised_variant(self):
        assert 'last day' in self._clean(
            'Summer 2026 Camp Dates - June 15th - August 28th (End)').lower()

    def test_inner_whitespace_variant(self):
        assert 'last day' in self._clean('Camp Carnival Weeks ( end )').lower()

    def test_midtitle_occurrence_also_converted(self):
        out = self._clean('Automate the World (end) / App Design Studio')
        assert '(end)' not in out.lower()
        assert 'App Design Studio' in out

    def test_the_word_end_alone_is_untouched(self):
        assert 'Weekend' in self._clean('Labor Day Weekend Trip')
        assert 'last day' not in self._clean('Book End Club').lower()

    def test_empty_title_unchanged(self):
        assert self._clean('') == ''
