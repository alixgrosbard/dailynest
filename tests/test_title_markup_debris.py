"""HTML markup must never reach a parent's to-do list (2026-08-30).

Maisie's second-ever briefing was ONE row, and its entire title was
`target="_blank">RSVP Here` — the tail of an anchor tag the parser lifted
out of the source email's HTML. Caught frozen in review before it sent;
without the freeze that fragment would have been her whole letter, the
morning after an empty one.

Cleaning, not dropping: "RSVP Here" is a weak row but it is still hers,
and the north star is never to delete plausible kid content. The risk to
guard is the other direction — a rule loose enough to eat real titles —
so the untouched cases below matter as much as the cleaned ones.
"""

import pytest

from digest_sender import DigestSender

sanitize = DigestSender._v2_sanitize_title


class TestMarkupIsStripped:
    def test_the_real_title_that_shipped(self):
        assert sanitize('target="_blank">RSVP Here') == 'RSVP Here'

    @pytest.mark.parametrize('raw,clean', [
        ('<a href="http://x.com" target="_blank">RSVP Here</a>', 'RSVP Here'),
        ('href="https://forms.gle/a" target="_blank">Sign the permission slip',
         'Sign the permission slip'),
        ('class="btn" style="color:red">Pay camp balance', 'Pay camp balance'),
        ('<strong>Picture Day</strong>', 'Picture Day'),
    ])
    def test_tag_shapes(self, raw, clean):
        assert sanitize(raw) == clean


class TestRealTitlesSurvive:
    """False positives here would silently mangle every letter."""

    @pytest.mark.parametrize('title', [
        "Pick up Riott's birth certificate copy at Edgemont",
        'Get Edgemont school supplies from the posted lists',
        'Back-to-School Night 6 > 8 pm',
        'Register for "Little Kickers" soccer',
        'Grades 3-5 Field Day',
        'Adaleigh\'s Cocke County Middle FFA meeting',
        'Math homework due > check portal',
        "Bring a snack labelled with your child's name",
    ])
    def test_untouched(self, title):
        assert sanitize(title) == title


class TestNeverEmpty:
    def test_pure_markup_falls_back_rather_than_vanishing(self):
        """A row must not lose its title entirely — the never-empty guard
        at the end of the sanitizer owns this."""
        out = sanitize('<a href="x"></a>')
        assert out, 'sanitizer must never return an empty title'

    def test_empty_input_is_safe(self):
        assert sanitize('') == ''
        assert sanitize(None) is None
