"""FIX 2a/2c — preheader completeness (no ellipsis, no dangling connector, no
mid-list clip).

A real digest shipped a preheader that "trails off with '…' mid-sentence" and a
founder opener clipped mid-list ("Complete Jack's Over the Counter, Contact
Ramapo..."). preheader_clean fits the budget WITHOUT an ellipsis, drops a
dangling tail word, and retreats to the last WHOLE clause.
"""
from title_utils import preheader_clean


def test_fits_returned_unchanged():
    t = "Sign the permission slip."
    assert preheader_clean(t, 120) == t


def test_never_emits_ellipsis():
    t = ("Complete Jack's Over the Counter medication form and contact the "
         "camp office about the afternoon bus schedule and the pickup window")
    out = preheader_clean(t, 120)
    assert '…' not in out
    assert not out.endswith('...')
    assert len(out) <= 120


def test_no_dangling_connector_tail():
    # A plain word-boundary cut here would end on "and" / "to".
    t = "Sign the permission slip and return it to the front office by Friday"
    out = preheader_clean(t, 45)
    assert '…' not in out
    last = out.split()[-1].lower()
    assert last not in ('and', 'to', 'the', 'of', 'contact')


def test_retreats_to_whole_clause_not_half_named_item():
    # The real shape: mid-second-item cut retreats to the first whole clause.
    t = ("Complete Jack's Over the Counter form, Contact Ramapo Country Day "
         "Camp regarding the afternoon bus")
    out = preheader_clean(t, 90)
    assert '…' not in out
    # The clipped "regarding the afternoon bus" tail is dropped; the whole
    # "Contact Ramapo Country Day Camp" clause survives.
    assert out.endswith('Camp')
    assert 'regarding' not in out


def test_empty_input():
    assert preheader_clean('', 120) == ''
    assert preheader_clean(None, 120) == ''


def test_single_long_word_no_ellipsis():
    out = preheader_clean('Supercalifragilisticexpialidocious', 10)
    assert '…' not in out
