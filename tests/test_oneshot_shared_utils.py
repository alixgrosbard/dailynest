"""Focused checks for helpers shared by the active Digest 2.0 path."""

import re

import digest_sender
import oneshot_digest
import oneshot_shared_utils as osu


def test_shared_flags_and_patterns_are_importable():
    assert callable(osu._grade_level_attribution_veto_enabled)
    assert isinstance(osu._THEME_OCCASION_RE, re.Pattern)
    assert osu._THEME_OCCASION_RE.search('Spirit Day is Friday')


def test_scan_query_keeps_invite_and_school_social_carveouts():
    query = osu._build_scan_query(1780000000)
    assert 'after:1780000000' in query
    for domain in osu._social_fetch_carveout_domains():
        assert domain in query


def test_shared_quote_stripper_removes_a_quoted_reply():
    body = (
        "Got it, thanks!\n\n"
        "On Jun 1, 2026, at 9:00 AM, Samantha Rappaport <s@x.com> wrote:\n"
        "> Asian Night Market is June 7 at 5:30pm\n"
    )
    stripped = osu._strip_quoted_reply(body)
    assert stripped == 'Got it, thanks!'
    assert 'Asian Night Market' not in stripped


def test_oneshot_digest_uses_the_shared_quote_stripper():
    body = (
        "Yes! See you there.\n\n"
        "On Mon, Jun 1, 2026 at 9:00 AM Samantha <s@x.com> wrote:\n"
        "Camp Vega luggage pickup is June 5\n"
    )
    assert oneshot_digest._strip_quoted_tail(body) == osu._strip_quoted_reply(body)


def test_active_callers_do_not_import_retired_engines():
    for path in ('oneshot_digest.py', 'digest_sender.py'):
        with open(path) as handle:
            source = handle.read()
        assert 'from claude_parser import' not in source
        assert 'from smart_scanner import' not in source
        assert 'import claude_parser' not in source
        assert 'import smart_scanner' not in source


def test_digest_sender_theme_pattern_comes_from_shared_module():
    with open(digest_sender.__file__) as handle:
        source = handle.read()
    assert 'from oneshot_shared_utils import _THEME_OCCASION_RE' in source
