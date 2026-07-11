"""CLASS 6 (2026-07-10, anne.s.bruder spot-check): no raw URLs in titles.

The parser bakes a raw URL into a title/task ("Fill out waiver form before the
party at https://roller.app/s/...") and the render clips it mid-URL. The link is
preserved in the source ("See email" carries it), so a title never needs it.
Stripped at the universal sanitize chokepoint behind CONTENT_QUALITY_FIXES.
"""
from digest_sender import _strip_urls_from_title


def test_waiver_trailing_url_stripped():
    t = 'Fill out waiver form before the party at https://roller.app/s/v4rdxdckr'
    assert _strip_urls_from_title(t) == 'Fill out waiver form before the party'


def test_completeplayground_waiver_stripped():
    t = ('Fill out the venue waiver for the party on Saturday at '
         'https://book.completeplayground.org/x/details-form')
    assert _strip_urls_from_title(t) == \
        'Fill out the venue waiver for the party on Saturday'


def test_www_url_stripped():
    assert _strip_urls_from_title('RSVP here: www.evite.com/abc123') == 'RSVP'


def test_no_url_byte_identical():
    for t in ('Pack a nut-free lunch',
              'Piano recital cancelled at Carnegie',
              'Lesson cancelled',
              'Confirm attendance for Sunday July 12th at 10:15'):
        assert _strip_urls_from_title(t) == t


def test_mid_sentence_bare_url_stripped():
    t = 'Register at https://signup.example.com/x for the fall session'
    out = _strip_urls_from_title(t)
    assert 'http' not in out
    assert 'Register' in out and 'fall session' in out


def test_url_only_keeps_pre_url_clause_never_empty():
    # A title that is ONLY a URL -> stripping would empty it -> keep original.
    t = 'https://roller.app/s/v4rdxdckr'
    assert _strip_urls_from_title(t) == t  # never empty


def test_parenthesized_url_stripped():
    t = 'Complete the form (https://forms.gle/abc)'
    out = _strip_urls_from_title(t)
    assert 'http' not in out
    assert out.startswith('Complete the form')


def test_fail_open_on_none():
    assert _strip_urls_from_title(None) is None
    assert _strip_urls_from_title('') == ''
