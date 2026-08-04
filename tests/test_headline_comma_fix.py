"""Tests for HEADLINE_COMMA_FIX_ENABLED — prevents comma-joined multi-kid
names ('Jack,Lucie') from leaking into visible hero headline text and
triggering the safety gate's _NAME_JAM_RE check.

Root cause (2026-07-22, recovered 2026-08-04 from commit 494a3a3 which was
never merged to main): _v2_compose_daily_headline embeds item.get('child')
directly into f-string coral templates ('Jack,Lucie: Soccer practice') when
marquee_count == 1, tomorrow_total == 1, or the sc_today fallback fires.
_v2_fold_kid_union may set child='Jack,Lucie' on shared events, so the comma
reaches the headline when both kids share exactly one today/tomorrow item.

Fix: _sanitize_kid_for_headline splits on comma and joins with ' & ';
_headline_comma_fix_enabled gates the sanitization (default OFF, fail-open).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import _headline_comma_fix_enabled, _sanitize_kid_for_headline


# ===== _sanitize_kid_for_headline unit tests =================================

class TestSanitizeKidForHeadline:
    def test_single_name_unchanged(self):
        assert _sanitize_kid_for_headline('Jack') == 'Jack'

    def test_two_names_joined_with_ampersand(self):
        assert _sanitize_kid_for_headline('Jack,Lucie') == 'Jack & Lucie'

    def test_three_names(self):
        assert _sanitize_kid_for_headline('Jack,Lucie,Sam') == 'Jack, Lucie & Sam'

    def test_names_with_spaces_after_comma(self):
        assert _sanitize_kid_for_headline('Jack, Lucie') == 'Jack & Lucie'

    def test_mixed_case_preserved(self):
        result = _sanitize_kid_for_headline('jack,lucie')
        assert result == 'jack & lucie'

    def test_empty_string_unchanged(self):
        assert _sanitize_kid_for_headline('') == ''

    def test_none_like_behavior(self):
        # None should return as-is (function guards against falsy)
        assert _sanitize_kid_for_headline(None) is None

    def test_no_comma_unchanged(self):
        assert _sanitize_kid_for_headline('Family') == 'Family'

    def test_only_first_token_per_part(self):
        # 'Jack Smith,Lucie Jones' -> 'Jack & Lucie'
        assert _sanitize_kid_for_headline('Jack Smith,Lucie Jones') == 'Jack & Lucie'

    def test_result_has_no_comma(self):
        result = _sanitize_kid_for_headline('Jack,Lucie')
        assert ',' not in result

    def test_empty_parts_skipped(self):
        # Extra commas shouldn't produce empty parts
        result = _sanitize_kid_for_headline('Jack,,Lucie')
        assert result == 'Jack & Lucie'


# ===== _headline_comma_fix_enabled unit tests ================================

class TestHeadlineCommaFixEnabled:
    def test_off_by_default(self, monkeypatch):
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        assert _headline_comma_fix_enabled() is False

    def test_on_with_1(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        assert _headline_comma_fix_enabled() is True

    def test_on_with_true(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', 'true')
        assert _headline_comma_fix_enabled() is True

    def test_on_with_yes(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', 'yes')
        assert _headline_comma_fix_enabled() is True

    def test_on_with_on(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', 'on')
        assert _headline_comma_fix_enabled() is True

    def test_off_with_empty_string(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '')
        assert _headline_comma_fix_enabled() is False

    def test_off_with_0(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '0')
        assert _headline_comma_fix_enabled() is False

    def test_off_with_false(self, monkeypatch):
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', 'false')
        assert _headline_comma_fix_enabled() is False


# ===== Simulated template output tests ======================================

class TestCommaJammedNamesInHeadlineTemplates:
    """Verify that the coral template strings produced by _v2_compose_daily_headline
    don't contain comma-jammed names when the fix is ON.

    We test the template logic directly (without a full DigestSender setup) by
    simulating what the three patched sites do after sanitization. The three
    sites (verified against the current digest_sender.py as of 2026-08-04):
      1. tomorrow_total == 1 fallback ("Tomorrow: {kid}'s day")
      2. sc_today fallback ("Schedule change for {kid}")
      3. marquee_count == 1 ("{kid}: {title}" / "{kid}'s day")
    """

    _NAME_JAM_RE = __import__('re').compile(r'\b[A-Z][a-z]+,[A-Za-z][a-z]+\b')

    def _no_jam(self, text):
        return not bool(self._NAME_JAM_RE.search(text))

    def _compose_today_single_item(self, raw_kid, title, fix_on):
        """Simulate the marquee_count==1 branch output."""
        kid = raw_kid
        if fix_on and ',' in kid:
            kid = _sanitize_kid_for_headline(kid)
        if kid and kid.lower() not in ('family', 'unknown', 'both'):
            coral = f"{kid}: {title}" if title else f"{kid}'s day"
        else:
            coral = title or "One on the calendar"
        return coral

    def _compose_tomorrow_single_item(self, raw_kid, title, fix_on):
        """Simulate the tomorrow_total==1 branch output."""
        kid = raw_kid
        if fix_on and ',' in kid:
            kid = _sanitize_kid_for_headline(kid)
        if title:
            coral = f"Tomorrow: {title}"
        elif kid and kid.lower() not in ('family', 'unknown', 'both'):
            coral = f"Tomorrow: {kid}'s day"
        else:
            coral = "Tomorrow: 1 item"
        return coral

    def _compose_sc_fallback(self, raw_sc_kid, change, fix_on):
        """Simulate the sc_today fallback branch output."""
        _sc_kid_hl = (_sanitize_kid_for_headline(raw_sc_kid)
                      if fix_on else raw_sc_kid)
        return f"{change}, today" if change else f"Schedule change for {_sc_kid_hl}"

    # --- Flag ON: comma-jammed names should not appear ---

    def test_today_with_title_flag_on(self):
        coral = self._compose_today_single_item('Jack,Lucie', 'Soccer practice', fix_on=True)
        assert self._no_jam(coral), f"Jam in: {coral!r}"
        assert ',' not in coral

    def test_today_without_title_flag_on(self):
        coral = self._compose_today_single_item('Jack,Lucie', '', fix_on=True)
        assert self._no_jam(coral), f"Jam in: {coral!r}"
        assert ',' not in coral

    def test_today_ampersand_join_in_output(self):
        coral = self._compose_today_single_item('Jack,Lucie', 'Soccer practice', fix_on=True)
        assert 'Jack & Lucie' in coral

    def test_tomorrow_with_title_flag_on(self):
        coral = self._compose_tomorrow_single_item('Jack,Lucie', 'Talent show', fix_on=True)
        assert self._no_jam(coral), f"Jam in: {coral!r}"
        assert ',' not in coral

    def test_tomorrow_without_title_flag_on(self):
        coral = self._compose_tomorrow_single_item('Jack,Lucie', '', fix_on=True)
        assert self._no_jam(coral), f"Jam in: {coral!r}"
        assert 'Jack & Lucie' in coral

    def test_sc_fallback_flag_on(self):
        coral = self._compose_sc_fallback('Jack,Lucie', '', fix_on=True)
        assert self._no_jam(coral), f"Jam in: {coral!r}"
        assert 'Jack & Lucie' in coral

    def test_sc_primary_path_unchanged(self):
        # When change text is present, sc_kid doesn't appear in the output at all
        coral = self._compose_sc_fallback('Jack,Lucie', 'Early dismissal at noon', fix_on=True)
        assert 'Jack' not in coral  # sc_kid not in primary path
        assert 'early dismissal' in coral.lower()

    # --- Flag OFF: raw comma-joined kid leaks (legacy behavior preserved) ---

    def test_today_with_title_flag_off_has_comma(self):
        coral = self._compose_today_single_item('Jack,Lucie', 'Soccer practice', fix_on=False)
        assert 'Jack,Lucie' in coral  # raw kid leaks as expected in legacy mode

    def test_tomorrow_without_title_flag_off_has_comma(self):
        coral = self._compose_tomorrow_single_item('Jack,Lucie', '', fix_on=False)
        assert 'Jack,Lucie' in coral

    def test_sc_fallback_flag_off_has_comma(self):
        coral = self._compose_sc_fallback('Jack,Lucie', '', fix_on=False)
        assert 'Jack,Lucie' in coral

    # --- Single-kid names: fix ON should not change anything ---

    def test_single_kid_unchanged_when_fix_on(self):
        coral_fix_on = self._compose_today_single_item('Jack', 'Soccer practice', fix_on=True)
        coral_fix_off = self._compose_today_single_item('Jack', 'Soccer practice', fix_on=False)
        assert coral_fix_on == coral_fix_off

    # --- Three kids ---

    def test_three_kids_flag_on(self):
        coral = self._compose_today_single_item('Jack,Lucie,Sam', 'School concert', fix_on=True)
        # 3-kid output is 'Jack, Lucie & Sam: School concert' — comma with
        # trailing space, which _NAME_JAM_RE does NOT match (requires no space).
        assert self._no_jam(coral), f"Comma jam in: {coral!r}"


# ===== End-to-end: real DigestSender._v2_compose_daily_headline ==============

class TestComposeDailyHeadlineEndToEnd:
    """Drive the real _v2_compose_daily_headline through the marquee_count==1,
    tomorrow_total==1, and sc_today code paths with a comma-joined child value,
    proving the flag is byte-identical when OFF and jam-free when ON.
    """

    @staticmethod
    def _make_sender():
        # Import lazily to avoid heavy module-level side effects at collection.
        from digest_sender import DigestSender
        sender = DigestSender.__new__(DigestSender)
        # _v2_compose_daily_headline only calls a handful of small helpers on
        # self; stub the ones unrelated to this fix so we can drive it without
        # a full app/db context.
        sender._cached_user_email = ''
        return sender

    def _now_stub(self):
        import datetime
        return datetime.datetime(2026, 8, 4, 8, 0, 0)

    def _patch_common(self, sender, monkeypatch, real_strip=False):
        monkeypatch.setattr(sender, '_v2_now_local', self._now_stub)
        monkeypatch.setattr(sender, '_v2_first_name', lambda: 'Alix')
        monkeypatch.setattr(sender, '_v2_marquee_time_aware', lambda: False)
        monkeypatch.setattr(sender, '_v2_hero_horizon',
                             lambda *a, **k: None)
        if real_strip:
            # Use the REAL _v2_strip_kid_prefix (principal review 2026-08-04:
            # stubbing it to identity hid an ordering bug where sanitizing kid
            # BEFORE the strip left a 'Jack,Lucie -- ' title prefix unmatched).
            # It only needs the roster cache; give it the two kids directly.
            sender._roster_prefix_list = ['Jack', 'Lucie']
        else:
            monkeypatch.setattr(sender, '_v2_strip_kid_prefix',
                                 lambda text, kid: text)
        monkeypatch.setattr(sender, '_v2_strip_trailing_date',
                             lambda text: text)
        monkeypatch.setattr(sender, '_v2_sanitize_title', lambda text: text)

    def test_marquee_single_item_flag_off_leaks_comma(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        events = [{'date': '2026-08-04', 'title': 'Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TODAY_POPULATED
            if hasattr(ds, 'DIGEST_STATE_TODAY_POPULATED') else None,
            coming_up=[])
        assert 'Jack,Lucie' in coral

    def test_marquee_single_item_flag_on_no_jam(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        events = [{'date': '2026-08-04', 'title': 'Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TODAY_POPULATED
            if hasattr(ds, 'DIGEST_STATE_TODAY_POPULATED') else None,
            coming_up=[])
        assert 'Jack,Lucie' not in coral
        assert 'Jack & Lucie' in coral

    def test_tomorrow_single_item_flag_off_leaks_comma(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        events = [{'date': '2026-08-05', 'title': '', 'task': '',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TOMORROW_POPULATED, coming_up=[])
        assert 'Jack,Lucie' in coral

    def test_tomorrow_single_item_flag_on_no_jam(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        events = [{'date': '2026-08-05', 'title': '', 'task': '',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TOMORROW_POPULATED, coming_up=[])
        assert 'Jack,Lucie' not in coral
        assert 'Jack & Lucie' in coral

    def test_sc_today_fallback_flag_off_leaks_comma(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        sc = [{'date': '2026-08-04', 'change': '', 'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=sc, actions=[], this_week=[],
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        assert 'Jack,Lucie' in coral

    def test_sc_today_fallback_flag_on_no_jam(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch_common(sender, monkeypatch)
        sc = [{'date': '2026-08-04', 'change': '', 'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=sc, actions=[], this_week=[],
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        assert 'Jack,Lucie' not in coral
        assert 'Jack & Lucie' in coral


class TestCommaKidIsTheTitlePrefix:
    """Principal-review regression (2026-08-04): with the REAL
    _v2_strip_kid_prefix (not the identity stub), a title prefixed with the
    raw comma-joined kid ('Jack,Lucie -- Soccer practice') must still have
    that prefix stripped when the flag is ON. The first cut sanitized `kid`
    BEFORE the strip, so the strip no longer matched the raw prefix and the
    jam survived into the coral text ('Jack & Lucie: Jack,Lucie -- Soccer
    practice' at the marquee site, a NEW jam at the tomorrow site).

    The fix follows the sc_today site's shape: strip with the RAW kid,
    sanitize into a separate variable only at the f-string embed.
    """

    _NAME_JAM_RE = __import__('re').compile(r'\b[A-Z][a-z]+,[A-Za-z][a-z]+\b')

    _make_sender = staticmethod(TestComposeDailyHeadlineEndToEnd._make_sender)

    def _patch(self, sender, monkeypatch):
        TestComposeDailyHeadlineEndToEnd._patch_common(
            TestComposeDailyHeadlineEndToEnd(), sender, monkeypatch,
            real_strip=True)

    # --- Site 3: marquee_count == 1 (today single item) ---

    def test_marquee_prefixed_title_flag_on(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        events = [{'date': '2026-08-04',
                   'title': 'Jack,Lucie -- Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        assert 'Jack,Lucie' not in coral, f"raw jam survived: {coral!r}"
        assert not self._NAME_JAM_RE.search(coral), f"jam: {coral!r}"
        assert coral == 'Jack & Lucie: Soccer practice'

    def test_marquee_prefixed_title_flag_off_byte_identical(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        events = [{'date': '2026-08-04',
                   'title': 'Jack,Lucie -- Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        # Legacy behavior: raw kid embeds (the known jam), but the strip
        # STILL works because it always saw the raw kid.
        assert coral == 'Jack,Lucie: Soccer practice'

    # --- Site 1: tomorrow_total == 1 ---

    def test_tomorrow_prefixed_title_flag_on(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        events = [{'date': '2026-08-05',
                   'title': 'Jack,Lucie -- Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TOMORROW_POPULATED, coming_up=[])
        assert 'Jack,Lucie' not in coral, f"raw jam survived: {coral!r}"
        assert not self._NAME_JAM_RE.search(coral), f"jam: {coral!r}"
        assert coral == 'Tomorrow: Soccer practice'

    def test_tomorrow_prefixed_title_flag_off_byte_identical(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        events = [{'date': '2026-08-05',
                   'title': 'Jack,Lucie -- Soccer practice',
                   'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=[], actions=[], this_week=events,
            state=ds.DIGEST_STATE_TOMORROW_POPULATED, coming_up=[])
        assert coral == 'Tomorrow: Soccer practice'

    # --- Site 2: sc_today (already correct shape; prove it stays so) ---

    def test_sc_prefixed_change_flag_on(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.setenv('HEADLINE_COMMA_FIX_ENABLED', '1')
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        sc = [{'date': '2026-08-04',
               'change': 'Jack,Lucie -- Early dismissal at noon',
               'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=sc, actions=[], this_week=[],
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        assert 'Jack,Lucie' not in coral, f"raw jam survived: {coral!r}"
        assert not self._NAME_JAM_RE.search(coral), f"jam: {coral!r}"
        assert coral == 'Early dismissal at noon, today'

    def test_sc_prefixed_change_flag_off_byte_identical(self, monkeypatch):
        import digest_sender as ds
        monkeypatch.delenv('HEADLINE_COMMA_FIX_ENABLED', raising=False)
        sender = self._make_sender()
        self._patch(sender, monkeypatch)
        sc = [{'date': '2026-08-04',
               'change': 'Jack,Lucie -- Early dismissal at noon',
               'child': 'Jack,Lucie'}]
        coral, _ = sender._v2_compose_daily_headline(
            schedule_changes=sc, actions=[], this_week=[],
            state=ds.DIGEST_STATE_TODAY_POPULATED, coming_up=[])
        assert coral == 'Early dismissal at noon, today'
