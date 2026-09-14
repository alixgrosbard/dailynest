"""The mid-word-truncation auto-fix must never AMPUTATE a trailing date/time/amount.

Real prod row d0efca19 (joshgold): a COMPLETE title
"...before 11:00 a.m. Central on 7/14/2026" rendered as "...Central on…". Cause:
eval.text_quality.looks_truncated false-flags it (last ALPHABETIC word is the
preposition "on"; the real last token is the numeric date, which carries no
terminal punctuation), and _trim_truncated_text drops the last whitespace word
(the date) + "…". Fixed under FACT_PRESERVING_TRUNCATION: if the node ends on an
actionable fact, it is not truncated -> leave it. OFF is byte-identical.
"""
import pytest

import digest_autofix as af
from title_utils import ends_with_actionable_fact


PROD_STR = 'Pay the deposit before 11:00 a.m. Central on 7/14/2026'


@pytest.fixture(autouse=True)
def _clear_flag(monkeypatch):
    monkeypatch.delenv('FACT_PRESERVING_TRUNCATION', raising=False)


# ---- ends_with_actionable_fact --------------------------------------------

def test_ends_with_fact_numeric_date():
    assert ends_with_actionable_fact('Pay by 7/14/2026') is True
    assert ends_with_actionable_fact('Pay by 7/14/2026.') is True  # trailing period


def test_ends_with_fact_time_and_amount_and_monthday():
    assert ends_with_actionable_fact('Drop-off before 11:00 a.m.') is True
    assert ends_with_actionable_fact('Chip in around $40') is True
    assert ends_with_actionable_fact('RSVP by July 11') is True


def test_ends_with_fact_false_for_genuine_truncation():
    assert ends_with_actionable_fact('bottle and') is False
    assert ends_with_actionable_fact('the school pickup is for') is False
    assert ends_with_actionable_fact('') is False


# ---- _trim_truncated_text flag behavior -----------------------------------

def test_prod_string_preserved_regardless_of_flag(monkeypatch):
    # Post-P-1: eval.text_quality.looks_truncated no longer flags a fact-ending
    # string as truncated, so _trim_truncated_text returns early (before the
    # FACT_PRESERVING_TRUNCATION guard even runs). The date is therefore
    # preserved in BOTH flag states — P-1 fixed the root cause upstream; the
    # autofix guard remains as defense-in-depth for any other caller.
    for v in ('0', '1'):
        monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', v)
        assert af._trim_truncated_text(PROD_STR) == PROD_STR


def test_flag_on_preserves_trailing_date(monkeypatch):
    monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', '1')
    out = af._trim_truncated_text(PROD_STR)
    assert out == PROD_STR            # untouched: it was never truncated
    assert 'on…' not in out


def test_flag_on_still_trims_genuine_truncation(monkeypatch):
    monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', '1')
    # A real mid-thought cut (hard evidence: unresolved fragment tail, not just
    # a dangling function word — see tests/test_autofix_truncation_hard_evidence.py
    # for why a dangling word alone is no longer sufficient) is still repaired.
    out = af._trim_truncated_text(
        "Children's Place free shipping offer -- just mak")
    assert out.endswith('…')


def test_short_title_byte_identical_both_states(monkeypatch):
    short = 'Field day'
    for v in ('0', '1'):
        monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', v)
        assert af._trim_truncated_text(short) == short


# ---- through the HTML text-node walk --------------------------------------

def test_html_node_date_preserved_flag_on(monkeypatch):
    monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', '1')
    html = f'<h2>{PROD_STR}</h2>'
    out, n = af._edit_text_nodes(html, af._trim_truncated_text)
    assert out == html and n == 0
    assert '7/14/2026' in out and 'on…' not in out


def test_html_node_date_preserved_flag_off(monkeypatch):
    # Post-P-1 the node is preserved even with the autofix flag off, because the
    # detector no longer classifies the fact-ending title as truncated.
    monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', '0')
    html = f'<h2>{PROD_STR}</h2>'
    out, n = af._edit_text_nodes(html, af._trim_truncated_text)
    assert out == html and n == 0
    assert '7/14/2026' in out and 'on…' not in out
