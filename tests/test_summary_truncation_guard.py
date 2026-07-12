"""Summary truncation guard — preheader and plaintext (2026-07-11 spot-check).

Root incident: Becky's inbox preview showed 'making sure Oliver has a REAL'
because the AI summary hit its token ceiling mid-sentence. The HTML body
already guards itself (first-sentence split + terminal-punct check), but the
preheader fallback and the plaintext text-part used the raw summary with no
truncation check.

The fix: _drop_trailing_incomplete_sentence() strips the fragment tail, applied
in both unprotected paths when SUMMARY_TRUNCATION_GUARD_ENABLED=1.
"""
import os

from digest_sender import _drop_trailing_incomplete_sentence, _summary_truncation_guard_enabled


# ---------------------------------------------------------------------------
# _drop_trailing_incomplete_sentence
# ---------------------------------------------------------------------------

def test_strips_trailing_fragment():
    s = "Sentence A. Making sure Oliver has a REAL"
    assert _drop_trailing_incomplete_sentence(s) == "Sentence A."


def test_strips_trailing_fragment_exclamation():
    s = "Great news! Truncated frag"
    assert _drop_trailing_incomplete_sentence(s) == "Great news!"


def test_multi_sentence_trims_last_incomplete():
    s = "Jack has soccer tonight. Lucie has dance on Thursday. Making sure"
    assert _drop_trailing_incomplete_sentence(s) == "Jack has soccer tonight. Lucie has dance on Thursday."


def test_already_complete_unchanged():
    s = "Jack has soccer tonight. Lucie has dance on Thursday."
    assert _drop_trailing_incomplete_sentence(s) == s


def test_single_complete_sentence_unchanged():
    s = "Everything looks good this week."
    assert _drop_trailing_incomplete_sentence(s) == s


def test_only_fragment_returns_empty():
    s = "Making sure Oliver has a REAL"
    assert _drop_trailing_incomplete_sentence(s) == ''


def test_empty_returns_empty():
    assert _drop_trailing_incomplete_sentence('') == ''


def test_question_mark_terminator():
    s = "Did you sign the form? Check the portal"
    assert _drop_trailing_incomplete_sentence(s) == "Did you sign the form?"


def test_ellipsis_terminator():
    s = "One more thing… Truncated"
    assert _drop_trailing_incomplete_sentence(s) == "One more thing…"


def test_period_followed_by_space_counts_as_terminator():
    # A period followed by a space is treated as a sentence end (the safe
    # approximation for AI summary text, which rarely uses mid-sentence
    # abbreviations). "Mrs. Smith" -> function sees 'Mrs.' as a complete sentence.
    # This is an accepted limitation; in practice AI summaries don't have "Mrs."
    # followed immediately by more text in a single sentence.
    s = "Mrs. Smith will call"
    # Period at index 3 is followed by space -> counts as sentence end.
    assert _drop_trailing_incomplete_sentence(s) == 'Mrs.'


def test_period_at_end_of_string():
    s = "Everything looks good."
    assert _drop_trailing_incomplete_sentence(s) == "Everything looks good."


# ---------------------------------------------------------------------------
# gate function: off by default
# ---------------------------------------------------------------------------

def test_guard_disabled_by_default(monkeypatch):
    monkeypatch.delenv('SUMMARY_TRUNCATION_GUARD_ENABLED', raising=False)
    assert _summary_truncation_guard_enabled() is False


def test_guard_enabled_on_flag(monkeypatch):
    for val in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv('SUMMARY_TRUNCATION_GUARD_ENABLED', val)
        assert _summary_truncation_guard_enabled() is True


def test_guard_off_explicit(monkeypatch):
    for val in ('0', 'false', 'off', ''):
        monkeypatch.setenv('SUMMARY_TRUNCATION_GUARD_ENABLED', val)
        assert _summary_truncation_guard_enabled() is False
