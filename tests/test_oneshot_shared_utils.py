"""Codebase cleanup 2.6: the 4 small 2.0/1.0 shared utility pieces live in
one place, oneshot_shared_utils.py, so the 2.0 digest pipeline
(oneshot_digest.py, digest_sender.py) does not have to import the
12,000+/3,000+-line legacy files (claude_parser.py, smart_scanner.py) just
to reach a handful of small, genuinely-shared helpers.

Pure code movement, no behavior change. This file pins that BOTH the old
callers (ClaudeParser / SmartScanner staticmethods and classmethods) and
the new 2.0 callers (oneshot_digest.py, digest_sender.py) resolve to the
exact same function objects (or, where the old caller re-derives a bound
classmethod, produce byte-identical output) -- so there is exactly one
source of truth for each piece and the two pipelines can never silently
drift apart again.
"""
import re

import oneshot_shared_utils as osu
from claude_parser import ClaudeParser
import claude_parser
from smart_scanner import SmartScanner
import digest_sender


# ---------------------------------------------------------------------------
# 1. Grade-veto flag reader -- claude_parser.py re-import identity, and
#    oneshot_digest.py's import site resolves to the same module.
# ---------------------------------------------------------------------------

def test_grade_level_attribution_veto_enabled_is_one_function():
    assert claude_parser._grade_level_attribution_veto_enabled \
        is osu._grade_level_attribution_veto_enabled


def test_grade_level_attribution_veto_enabled_importable_from_shared_module():
    """oneshot_digest.py:_apply_oneshot_attribution_fixes imports this name
    from oneshot_shared_utils at call time -- confirm the import succeeds
    and is the same function claude_parser re-exports."""
    from oneshot_shared_utils import _grade_level_attribution_veto_enabled
    assert _grade_level_attribution_veto_enabled \
        is claude_parser._grade_level_attribution_veto_enabled


# ---------------------------------------------------------------------------
# 2. Theme-day occasion regex -- claude_parser.py re-import identity, and
#    digest_sender.py's import site resolves to the same compiled pattern.
# ---------------------------------------------------------------------------

def test_theme_occasion_re_is_one_compiled_pattern():
    assert claude_parser._THEME_OCCASION_RE is osu._THEME_OCCASION_RE
    assert isinstance(claude_parser._THEME_OCCASION_RE, re.Pattern)


def test_theme_occasion_re_importable_from_shared_module():
    """digest_sender.py's linked-attach nesting pass imports this name from
    oneshot_shared_utils at call time."""
    from oneshot_shared_utils import _THEME_OCCASION_RE
    assert _THEME_OCCASION_RE is claude_parser._THEME_OCCASION_RE
    assert _THEME_OCCASION_RE.search('Spirit Day is Friday')


# ---------------------------------------------------------------------------
# 3. Gmail scan-query builder -- SmartScanner classmethods wrap the shared
#    module-level functions (a lambda, not the bare function, since a
#    classmethod needs `cls`), so pin equal OUTPUT plus identical domain
#    tuples, not object identity of the classmethod itself.
# ---------------------------------------------------------------------------

def test_build_scan_query_output_matches_shared_module():
    after_ts = 1780000000
    assert SmartScanner._build_scan_query(after_ts) == osu._build_scan_query(after_ts)


def test_social_fetch_carveout_domains_matches_shared_module():
    assert SmartScanner._social_fetch_carveout_domains() \
        == osu._social_fetch_carveout_domains()


def test_invite_and_school_domain_tuples_are_the_shared_module_objects():
    """The class attributes are literally the same tuple objects re-exported
    from oneshot_shared_utils (not copies), so a future edit to one set is
    automatically visible to the other caller."""
    assert SmartScanner._INVITE_FETCH_DOMAINS is osu._INVITE_FETCH_DOMAINS
    assert SmartScanner._SCHOOL_SOCIAL_FETCH_DOMAINS is osu._SCHOOL_SOCIAL_FETCH_DOMAINS


def test_build_scan_query_importable_from_shared_module():
    """oneshot_digest.py:_fetch_window_emails imports this name from
    oneshot_shared_utils at call time to match the 1.0 fetch window."""
    from oneshot_shared_utils import _build_scan_query
    after_ts = 1780000000
    assert _build_scan_query(after_ts) == SmartScanner._build_scan_query(after_ts)


# ---------------------------------------------------------------------------
# 4. Quoted-reply stripper cluster -- claude_parser.py re-import identity
#    (staticmethods unwrap to the plain function via attribute access, so
#    these ARE the same function objects), and oneshot_digest.py's import
#    site resolves to the same functions.
# ---------------------------------------------------------------------------

def test_quote_strip_date_guard_enabled_is_one_function():
    assert ClaudeParser._quote_strip_date_guard_enabled \
        is osu._quote_strip_date_guard_enabled


def test_has_date_signal_is_one_function():
    assert ClaudeParser._has_date_signal is osu._has_date_signal


def test_reply_markers_is_the_shared_module_tuple():
    assert ClaudeParser._REPLY_MARKERS is osu._REPLY_MARKERS


def test_quoted_block_decision_is_one_function():
    assert ClaudeParser._quoted_block_decision is osu._quoted_block_decision


def test_strip_quoted_reply_is_one_function():
    assert ClaudeParser._strip_quoted_reply is osu._strip_quoted_reply


def test_strip_quoted_reply_importable_from_shared_module_and_matches_output():
    """oneshot_digest.py:_strip_quoted_tail imports this name from
    oneshot_shared_utils at call time, preferring it over its own local
    fallback regex."""
    from oneshot_shared_utils import _strip_quoted_reply
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026, at 9:00 AM, Samantha Rappaport <s@x.com> wrote:\n"
            "> Asian Night Market is June 7 at 5:30pm\n")
    assert _strip_quoted_reply(body) == ClaudeParser._strip_quoted_reply(body)
    assert 'Asian Night Market' not in _strip_quoted_reply(body)


def test_oneshot_digest_strip_quoted_tail_matches_claude_parser_output():
    """End-to-end: oneshot_digest.py's own public wrapper produces the exact
    same output as the legacy ClaudeParser path for the same input, proving
    the two pipelines have not drifted apart."""
    import oneshot_digest
    body = ("Yes! See you there.\n\n"
            "On Mon, Jun 1, 2026 at 9:00 AM Samantha <s@x.com> wrote:\n"
            "Camp Vega luggage pickup is June 5\n")
    assert oneshot_digest._strip_quoted_tail(body) \
        == ClaudeParser._strip_quoted_reply(body)


# ---------------------------------------------------------------------------
# Module hygiene: 2.0 does not have to import the legacy files for these.
# ---------------------------------------------------------------------------

def test_oneshot_digest_source_does_not_import_legacy_files_for_helpers():
    """Regression guard for the whole point of the extraction: oneshot_digest.py
    must not import claude_parser.py or smart_scanner.py anywhere in its own
    source to reach these 4 helpers."""
    with open('oneshot_digest.py') as f:
        src = f.read()
    assert 'from claude_parser import' not in src
    assert 'from smart_scanner import' not in src


def test_digest_sender_theme_occasion_import_is_from_shared_module():
    with open('digest_sender.py') as f:
        src = f.read()
    assert 'from oneshot_shared_utils import _THEME_OCCASION_RE' in src
    assert 'from claude_parser import _THEME_OCCASION_RE' not in src
