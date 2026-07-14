"""Tests for _dedup_doubled_title and its env-flag gate _title_dedup_enabled.

The guarded function _dedup_doubled_title is module-level in digest_sender.py
and importable directly; _title_dedup_enabled is tested via env-var monkeypatch.
"""

import os
import pytest
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import _dedup_doubled_title, _title_dedup_enabled


# ---------------------------------------------------------------------------
# _dedup_doubled_title unit tests
# ---------------------------------------------------------------------------

class TestDedupDoubledTitle:
    def test_spirit_day_exact_double(self):
        """Canonical anchor case: 'Spirit Day Opening Ceremonies' doubled."""
        inp = 'Spirit Day Opening Ceremonies Spirit Day Opening Ceremonies'
        assert _dedup_doubled_title(inp) == 'Spirit Day Opening Ceremonies'

    def test_four_word_exact_double(self):
        inp = 'Swim Meet Finals Swim Meet Finals'
        assert _dedup_doubled_title(inp) == 'Swim Meet Finals'

    def test_passthrough_different_halves(self):
        """Two different 4-word runs — must NOT collapse."""
        inp = 'Spring Concert May 10 Fall Concert November 5'
        assert _dedup_doubled_title(inp) == inp

    def test_passthrough_odd_word_count(self):
        """Odd word count — no fold possible."""
        inp = 'Spirit Day Opening Ceremonies Now'
        assert _dedup_doubled_title(inp) == inp

    def test_passthrough_fewer_than_4_words(self):
        """Short titles are left untouched even if they could 'fold'."""
        assert _dedup_doubled_title('Art Art') == 'Art Art'
        assert _dedup_doubled_title('Dance Dance Dance Dance') == 'Dance Dance'

    def test_passthrough_fewer_than_4_words_odd(self):
        assert _dedup_doubled_title('Art') == 'Art'

    def test_empty_string(self):
        assert _dedup_doubled_title('') == ''

    def test_none_returns_none(self):
        # function signature is str but call from _v2_sanitize_title passes
        # whatever 't' is; guard must not explode on None
        # The function has `if not title: return title` so None passes through
        assert _dedup_doubled_title(None) is None  # type: ignore[arg-type]

    def test_six_word_exact_double(self):
        inp = 'All School Spirit Day Opening Ceremonies All School Spirit Day Opening Ceremonies'
        assert _dedup_doubled_title(inp) == 'All School Spirit Day Opening Ceremonies'

    def test_passthrough_six_word_different(self):
        inp = 'All School Spirit Day Opening Ceremonies All School Spirit Day Closing Assembly'
        assert _dedup_doubled_title(inp) == inp

    def test_single_word_repeated(self):
        """2 words total — below the 4-word floor, must pass through."""
        assert _dedup_doubled_title('Dance Dance') == 'Dance Dance'

    def test_case_sensitive_no_fold(self):
        """Fold is case-sensitive — 'Spirit' != 'spirit'."""
        inp = 'Spirit Day Opening Ceremonies spirit day opening ceremonies'
        assert _dedup_doubled_title(inp) == inp

    def test_whitespace_preserved_on_passthrough(self):
        """Extra internal whitespace is not normalised by this function."""
        inp = 'Spirit Day  Opening Ceremonies Fall Concert'
        assert _dedup_doubled_title(inp) == inp


# ---------------------------------------------------------------------------
# _title_dedup_enabled env-flag tests
# ---------------------------------------------------------------------------

class TestTitleDedupEnabled:
    def test_off_by_default(self, monkeypatch):
        monkeypatch.delenv('TITLE_DEDUP', raising=False)
        assert _title_dedup_enabled() is False

    def test_empty_string_off(self, monkeypatch):
        monkeypatch.setenv('TITLE_DEDUP', '')
        assert _title_dedup_enabled() is False

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'YES', 'ON'])
    def test_truthy_values(self, monkeypatch, val):
        monkeypatch.setenv('TITLE_DEDUP', val)
        assert _title_dedup_enabled() is True

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', 'False'])
    def test_falsy_values(self, monkeypatch, val):
        monkeypatch.setenv('TITLE_DEDUP', val)
        assert _title_dedup_enabled() is False
