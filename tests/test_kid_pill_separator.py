"""P-4 — adjacent kid pills must read as TWO names in text extraction.

HTML pills for a multi-kid value ('Chloe,Daniel') rendered side by side joined
by only a space, so the spot-check AI and any text-extraction client read
'Chloe Daniel' as one name. A visually-hidden ' and ' separator now sits between
the pills (pills look byte-identical), and the plaintext label joins with ' & '.
"""
import re

from digest_sender import DigestSender


def _pill(value):
    s = DigestSender.__new__(DigestSender)
    return s._v2_kid_pill(value)


def _text(html):
    # Naive tag-strip, the way a spot-check extractor reads it.
    return re.sub(r'<[^>]+>', '', html)


# ---- HTML pills -----------------------------------------------------------

def test_two_pills_extract_as_two_names():
    html = _pill('Chloe,Daniel')
    assert html.count('border-radius:100px') == 2   # still two visual pills
    txt = _text(html)
    assert 'Chloe' in txt and 'Daniel' in txt
    assert 'and' in txt                              # separator is extractable
    # The two names are not adjacent bare tokens ("Chloe Daniel").
    assert not re.search(r'Chloe\s+Daniel', txt)
    assert 'ChloeDaniel' not in txt.replace(' ', '')  # never fused


def test_separator_is_visually_hidden():
    html = _pill('Chloe,Daniel')
    # The separator carries font-size:0 so it adds no visible glyph.
    assert 'font-size:0' in html
    assert 'mso-hide:all' in html


def test_single_pill_unchanged():
    html = _pill('Chloe')
    assert html.count('border-radius:100px') == 1
    assert 'mso-hide:all' not in html                # no separator for one kid
    assert 'Chloe' in _text(html)


def test_three_kids_get_two_separators():
    html = _pill('Chloe,Daniel,Mia')
    assert html.count('border-radius:100px') == 3
    assert html.count('mso-hide:all') == 2


def test_family_value_is_single_pill():
    html = _pill('Family')
    assert html.count('border-radius:100px') == 1
    assert 'mso-hide:all' not in html


# ---- plaintext label ------------------------------------------------------

def test_plaintext_label_joins_with_ampersand():
    assert DigestSender._text_kid_label('Chloe,Daniel') == 'Chloe & Daniel'
    assert DigestSender._text_kid_label('Chloe,Daniel,Mia') == 'Chloe & Daniel & Mia'


def test_plaintext_label_drops_generic_part():
    assert DigestSender._text_kid_label('Chloe,Family') == 'Chloe'
    assert DigestSender._text_kid_label('Family,Both') == ''
