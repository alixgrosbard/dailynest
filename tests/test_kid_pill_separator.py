"""P-4 + P-6 — adjacent kid pills must read as TWO names in text extraction.

HTML pills for a multi-kid value ('Chloe,Daniel') rendered side by side joined
by only a space, so the spot-check AI and any text-extraction client read
'Chloe Daniel' as one name. A hairline mute-dot separator (P-6, superseding the
P-4 hidden separator) now sits between the pills — visible AND text-extractable,
so extraction reads 'Chloe · Daniel'. Each pill also gets margin-right so titles
don't butt against the edge. The plaintext label (P-4) joins with ' & '.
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
    assert '·' in txt                                # mute-dot separator extractable
    # The two names are separated by the dot, not the ambiguous bare space.
    assert 'Chloe · Daniel' in txt
    assert not re.search(r'Chloe\s+Daniel', txt)     # never a bare "Chloe Daniel"


def test_separator_is_the_mute_dot():
    html = _pill('Chloe,Daniel')
    assert '#C9C2B5' in html            # hairline mute-dot color
    assert '·' in html


def test_pills_have_right_margin():
    # P-6: titles must not butt against the pill edge.
    assert 'margin-right:6px' in _pill('Chloe')
    assert 'margin-right:6px' in _pill('Chloe,Daniel')


def test_single_pill_unchanged():
    html = _pill('Chloe')
    assert html.count('border-radius:100px') == 1
    assert '#C9C2B5' not in html                     # no separator dot for one kid
    assert 'Chloe' in _text(html)


def test_three_kids_get_two_separators():
    html = _pill('Chloe,Daniel,Mia')
    assert html.count('border-radius:100px') == 3
    assert html.count('#C9C2B5') == 2


def test_family_value_is_single_pill():
    html = _pill('Family')
    assert html.count('border-radius:100px') == 1
    assert '#C9C2B5' not in html


# ---- plaintext label ------------------------------------------------------

def test_plaintext_label_joins_with_ampersand():
    assert DigestSender._text_kid_label('Chloe,Daniel') == 'Chloe & Daniel'
    assert DigestSender._text_kid_label('Chloe,Daniel,Mia') == 'Chloe & Daniel & Mia'


def test_plaintext_label_drops_generic_part():
    assert DigestSender._text_kid_label('Chloe,Family') == 'Chloe'
    assert DigestSender._text_kid_label('Family,Both') == ''
