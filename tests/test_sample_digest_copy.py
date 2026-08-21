"""/sample-digest must not claim to be real, complete, or carry an emoji.

Founder-directed audit, 2026-07-29. This page is live and indexed
(sitemap entry in web_server.py). It said "This is a real daily briefing"
directly above fictional names (Sarah, Ethan, Lily) -- a claim of realism
over a mockup. It also said "everything about your kids' week" and "every
school update, kid event... and to-do" -- completeness claims, the same
class the founder has banned elsewhere in the funnel. The footer line
closed with a heart emoji, the one place on the whole site that had one,
against CLAUDE.md's own "no emojis in body copy" rule. The post-demo
callout asserted a precise, unsubstantiated "47 emails / 45 minutes"
comparison for what is explicitly a fictional example.

The fix touched SIX places carrying variants of the same claim: the visible
hero, the visible footer, the visible callout, and three metadata blocks
(meta_description, og_description, twitter_description) plus the JSON-LD
WebPage description -- search engines and shared-link previews surface
those independently of the on-page copy, so fixing only the hero would
have left the exact same claim live in a Google result or an iMessage
link preview.
"""
import os

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


class TestNoRealnessOrCompletenessClaim:
    def _src(self):
        return _read('templates/sample_digest.html')

    def test_does_not_call_itself_real(self):
        text = self._src().lower()
        assert 'a real daily briefing' not in text
        assert 'a real dailynest' not in text
        assert 'a real example' not in text

    def test_does_not_claim_completeness(self):
        text = self._src().lower()
        assert 'everything about your kids' not in text
        assert 'every school update' not in text

    def test_hero_reads_as_an_example_not_a_claim_of_realism(self):
        assert 'An example digest' in self._src()

    def test_no_emoji_in_footer_message(self):
        # The old copy: "You're on top of it. Go enjoy your evening. 💛"
        text = self._src()
        assert '\U0001F49B' not in text
        assert '&#x1F49B;' not in text
        # Sentence updated 2026-07-29 when the mockup was rebuilt in the
        # current digest format; the emoji assertions above are the real
        # guard. The live digest signoff is time-of-day aware
        # ("...your morning/afternoon/evening"); a static sample page has no
        # time of day, so it uses the design system's "Enjoy your day."
        assert "You're on top of it." in text
        assert "Enjoy your day." in text

    def test_no_fabricated_precision_stat(self):
        text = self._src()
        assert '47 emails' not in text
        assert '45 minutes' not in text


class TestMetadataSurfacesFixedToo:
    """Search results and shared-link previews read these blocks
    independently of the visible page -- all three plus the JSON-LD
    description needed the same fix, not just the hero."""

    def _src(self):
        return _read('templates/sample_digest.html')

    def test_meta_description_no_longer_claims_real_or_every(self):
        text = self._src().lower()
        assert 'see a real dailynest' not in text
        assert 'every school update, kid event, medical' not in text

    def test_og_and_twitter_descriptions_both_fixed(self):
        text = self._src()
        assert text.count('most likely to need your attention') >= 2

    def test_jsonld_webpage_description_fixed(self):
        text = self._src().lower()
        assert '"description": "see a real example' not in text
        assert 'most likely to need your attention' in text


class TestSampleControlsShowTheyAreADemo:
    """The + Calendar / Hide / See email controls are inert on this
    page. Hover + title have to say so, or the sample promises
    interactivity it does not have."""

    def test_controls_have_sample_tooltips(self):
        text = _read('templates/sample_digest.html')
        assert text.count('This is a sample. In your briefing, this adds the event to your calendar.') == 4
        assert text.count('This is a sample. In your briefing, this hides the item.') == 4
        assert text.count('This is a sample. In your briefing, this opens the original email.') == 4
        assert '.sdn-cal:hover' in text
        assert 'cursor: help' in text
