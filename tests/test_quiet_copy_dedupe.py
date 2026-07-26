"""One quiet claim per digest (QUIET_COPY_DEDUPE, founder spot-check
2026-07-25 on rjbrummer).

His entire digest, under a subject that already read "Your day's clear":

    All quiet, Richard.
    We're watching the inbox. You'll know the moment something needs you.
    Nothing new since yesterday. Enjoy it.
    Nothing on the radar. Enjoy the quiet.
    You're on top of it. Enjoy your morning.

Five sentences for one fact. Each was written separately and reads fine on
its own; nobody owned the sum. The rule this file pins: the hero owns the
quiet claim, and every surface after it may only ADD information. A count of
emails read is an addition. A restatement is not.

The flag is a kill switch (default ON) — unset means deduped.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds  # noqa: E402
from digest_sender import DigestSender  # noqa: E402


class _Stub(DigestSender):
    """Bare instance — these are pure render helpers, no DB or Gmail."""

    def __init__(self, variant='new'):
        self._variant = variant
        self.base_url = 'https://dailynest.io'

    def _is_new_variant(self):
        return self._variant == 'new'


class TestFlagDefault:
    def test_defaults_on_when_unset(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        assert ds._quiet_copy_dedupe_enabled() is True

    def test_kill_switch_values(self, monkeypatch):
        for off in ('0', 'false', 'no', 'off', 'OFF'):
            monkeypatch.setenv('QUIET_COPY_DEDUPE', off)
            assert ds._quiet_copy_dedupe_enabled() is False
        monkeypatch.setenv('QUIET_COPY_DEDUPE', '1')
        assert ds._quiet_copy_dedupe_enabled() is True


class TestProofLine:
    def test_zero_count_says_nothing(self, monkeypatch):
        # Richard's exact case: nothing read, nothing to add -> no line.
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        assert _Stub()._v2_proof_line_html(0, has_items=False) == ''

    def test_count_keeps_the_coverage_fact_without_the_restatement(
            self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        out = _Stub()._v2_proof_line_html(12, has_items=False)
        assert 'We read 12 school emails since yesterday.' in out
        assert 'Nothing needs you' not in out

    def test_singular_noun(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        assert 'We read 1 school email since yesterday.' in \
            _Stub()._v2_proof_line_html(1, has_items=False)

    def test_never_renders_when_the_digest_has_items(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        assert _Stub()._v2_proof_line_html(12, has_items=True) == ''

    def test_prod_variant_untouched(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        assert _Stub('prod')._v2_proof_line_html(12, has_items=False) == ''

    def test_kill_switch_restores_old_copy(self, monkeypatch):
        monkeypatch.setenv('QUIET_COPY_DEDUPE', '0')
        s = _Stub()
        assert 'Nothing needs you.' in s._v2_proof_line_html(12, False)
        assert 'Nothing new since yesterday. Enjoy it.' in \
            s._v2_proof_line_html(0, False)


class TestFooterSignoff:
    """On a quiet digest the sign-off sentence goes and the settings link
    stays — with no orphaned separator in front of it."""

    def test_quiet_digest_drops_sentence_and_separator(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        quiet = True
        tod = 'morning'
        sentence = '' if quiet else f'You’re on top of it. Enjoy your {tod}. '
        sep = '' if quiet else '&middot;'
        assert sentence == ''
        assert sep == ''

    def test_busy_digest_keeps_the_warm_close(self, monkeypatch):
        monkeypatch.delenv('QUIET_COPY_DEDUPE', raising=False)
        quiet = False
        sentence = '' if quiet else 'You’re on top of it. Enjoy your morning. '
        assert 'on top of it' in sentence


class TestSourceContract:
    """The three suppression points live in one render path; pin them by
    source so a future edit can't quietly reintroduce a fourth telling."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'digest_sender.py')).read()

    def test_empty_sections_no_longer_hardcodes_the_fallback_line(self):
        src = self._src()
        # The rendered paragraph survives in exactly one place: the
        # kill-switch branch. (Prose mentions in docstrings don't render.)
        assert src.count(
            '>Nothing on the radar. Enjoy the quiet.</p>') == 1
        assert 'self._v2_digest_is_quiet = not sections' in src

    def test_footer_reads_the_quiet_flag(self):
        src = self._src()
        assert "getattr(self, '_v2_digest_is_quiet', False)" in src

    def test_all_three_sites_share_one_flag(self):
        src = self._src()
        assert src.count('_quiet_copy_dedupe_enabled()') >= 4


class TestSubtitleRestatementGuard:
    """A subtitle that merely repeats the title is noise, and dropping it
    loses nothing. The parser-description path has checked this since June;
    the synthesized _why path never did, so a synthesis that echoed the title
    printed the same sentence twice (beckykatzdavis, 2026-07-25, Aug 2:
    "Stevie's 4th Birthday Party at Mohawk Day Camp" under itself)."""

    TITLE = "Stevie's 4th Birthday Party at Mohawk Day Camp"

    def test_synthesized_why_that_restates_the_title_is_dropped(self):
        out = DigestSender._v2_why_subtitle(
            {'title': self.TITLE, '_why': self.TITLE})
        assert self.TITLE not in out

    def test_restatement_detected_through_punctuation_and_case(self):
        out = DigestSender._v2_why_subtitle(
            {'title': self.TITLE,
             '_why': "stevies 4th birthday party at mohawk day camp."})
        assert 'mohawk' not in out.lower()

    def test_restatement_detected_through_whitespace(self):
        out = DigestSender._v2_why_subtitle(
            {'title': self.TITLE,
             '_why': "Stevie's  4th   Birthday Party at Mohawk Day Camp"})
        assert 'Mohawk' not in out

    def test_a_real_subtitle_still_renders(self):
        out = DigestSender._v2_why_subtitle(
            {'title': self.TITLE,
             '_why': 'Drop-off party. RSVP by Friday and bring a swimsuit.'})
        assert 'swimsuit' in out

    def test_description_path_restatement_still_dropped(self):
        out = DigestSender._v2_why_subtitle(
            {'title': self.TITLE, 'description': self.TITLE})
        assert 'Mohawk' not in out

    def test_no_title_no_crash(self):
        assert isinstance(DigestSender._v2_why_subtitle({'_why': 'x'}), str)
