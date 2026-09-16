"""Every model call follows the vendor switch, and a slow vendor does not
silently eat a family's mail.

2026-08-30. The Anthropic organisation was disabled. The failover was done
file by file over the course of a day — scanner, then parser, then (only
after a founder screenshot) the photo reader — and each pass left the rest
of the codebase still calling a dead account. Every one of those failures is
silent by design: the callers are fail-open, so a total vendor outage renders
as a calm, well-branded "nothing needs you today."

Then the half-migrated state produced its own failure: the parser kept
Anthropic's 120-second ceiling while talking to a slower vendor and started
TIMING OUT on the big inbox prompt. Eight batches, 53 emails, in one day,
logged at level info.

These tests are the ratchet. They fail when someone adds a raw client back,
when a call site re-implements text extraction, or when the timeout stops
following the vendor.
"""

import ast
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import llm_client

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# llm_client is where the real client is built, so it is the one file allowed
# to name the SDK constructor. Tests may stub freely.
_CLIENT_EXEMPT = {'llm_client.py'}


def _tracked_py_files():
    out = subprocess.run(['git', 'ls-files', '*.py'], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout
    files = []
    for rel in out.split('\n'):
        rel = rel.strip()
        if not rel or rel.startswith('tests/') or rel.startswith('scripts/'):
            continue
        if not os.path.isfile(os.path.join(REPO, rel)):
            continue
        files.append(rel)
    return files


def _code_lines(rel):
    """Source lines with comments and docstrings removed, so a line ABOUT the
    old idiom (every failover note in this codebase quotes it) is not read as
    a use of it."""
    path = os.path.join(REPO, rel)
    with open(path, encoding='utf-8') as fh:
        src = fh.read()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    doc_spans = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            for ln in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                doc_spans.add(ln)
    out = []
    for i, line in enumerate(src.split('\n'), 1):
        if i in doc_spans:
            continue
        code = line.split('#', 1)[0]
        if code.strip():
            out.append((i, code))
    return out


_RAW_CLIENT = re.compile(r'\bAnthropic\s*\(')


def test_no_module_builds_its_own_anthropic_client():
    """The whole outage in one assertion.

    A new `anthropic.Anthropic()` anywhere is a call that will keep talking
    to whichever account is configured in code while the rest of the product
    has failed over — and it will fail SILENTLY, because these callers are
    all fail-open. Build clients with llm_client.make_client().
    """
    offenders = []
    for rel in _tracked_py_files():
        if rel in _CLIENT_EXEMPT:
            continue
        for lineno, code in _code_lines(rel):
            if 'RateLimitError' in code or 'APITimeoutError' in code:
                continue          # exception classes are fine to name
            if _RAW_CLIENT.search(code):
                offenders.append(f"{rel}:{lineno}: {code.strip()}")
    assert not offenders, (
        "these build a model client directly instead of going through "
        "llm_client.make_client(), so they will not follow a vendor "
        "failover:\n  " + "\n  ".join(offenders))


_FRAGILE_TEXT = re.compile(
    r'\.content\s*\[\s*0\s*\]\s*\.\s*text'
    r"|join\s*\(\s*getattr\s*\(\s*\w+\s*,\s*['\"]text['\"]")


def test_no_module_reimplements_response_text():
    """`content[0].text` is an AttributeError the moment a vendor leads with
    a thinking block, and the hand-rolled join quietly returns ''. Both have
    already cost this codebase a day. One helper: llm_client.response_text.
    """
    offenders = []
    for rel in _tracked_py_files():
        if rel in _CLIENT_EXEMPT:
            continue
        for lineno, code in _code_lines(rel):
            if _FRAGILE_TEXT.search(code):
                offenders.append(f"{rel}:{lineno}: {code.strip()}")
    assert not offenders, (
        "these pull text out of a model response by hand; use "
        "llm_client.response_text(resp):\n  " + "\n  ".join(offenders))


_ANTHROPIC_KEY_GATE = re.compile(
    r"(?:if\s+not\s+|if\s+)?\w*\.?environ\.get\(\s*['\"]ANTHROPIC_API_KEY['\"]")


def test_no_live_module_gates_availability_on_the_anthropic_key():
    """Asking "is ANTHROPIC_API_KEY set" is the wrong question in both
    directions once the switch exists: it reports no-AI when only XAI_API_KEY
    is set, and it hands an Anthropic key to a different vendor's endpoint.
    llm_client.active_vendor_key_present() asks about the live vendor."""
    offenders = []
    for rel in _tracked_py_files():
        if rel in _CLIENT_EXEMPT:
            continue
        for lineno, code in _code_lines(rel):
            if _ANTHROPIC_KEY_GATE.search(code):
                offenders.append(f"{rel}:{lineno}: {code.strip()}")
    assert not offenders, (
        "these read ANTHROPIC_API_KEY directly; ask "
        "llm_client.active_vendor_key_present() instead:\n  "
        + "\n  ".join(offenders))


# ---- the timeout follows the vendor -------------------------------------

def test_timeout_is_unchanged_when_the_switch_is_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert llm_client.client_timeout(120.0) == 120.0
    assert llm_client.client_timeout(30.0) == 30.0


def test_timeout_lengthens_for_the_slower_vendor(monkeypatch):
    """The 53 dropped emails in one line: 120s was tuned against Anthropic."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('XAI_TIMEOUT_SECONDS', raising=False)
    assert llm_client.client_timeout(120.0) == llm_client.DEFAULT_XAI_TIMEOUT
    assert llm_client.client_timeout(120.0) > 120.0


def test_timeout_never_shortens_a_caller_that_already_asked_for_longer(
        monkeypatch):
    """The blog drafter asks for 300s because its call is long. Failover must
    not quietly cut it down."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('XAI_TIMEOUT_SECONDS', raising=False)
    assert llm_client.client_timeout(600.0) == 600.0


def test_timeout_override_is_read_at_call_time(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_TIMEOUT_SECONDS', '450')
    assert llm_client.client_timeout(120.0) == 450.0
    monkeypatch.setenv('XAI_TIMEOUT_SECONDS', 'not-a-number')
    assert llm_client.client_timeout(120.0) == llm_client.DEFAULT_XAI_TIMEOUT


@pytest.mark.parametrize('exc,expected', [
    (TimeoutError('boom'), True),
    (Exception('Request timed out or interrupted.'), True),
    (Exception('This organization has been disabled.'), False),
    (ValueError('bad json'), False),
    (None, False),
])
def test_timeout_predicate(exc, expected):
    assert llm_client.is_timeout_error(exc) is expected


# ---- a slow vendor must not eat a family's mail --------------------------

def _parser(monkeypatch, responder):
    """A real ClaudeParser whose single model call is `responder(emails)`."""
    import types
    from claude_parser import ClaudeParser
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    p = ClaudeParser(user_name='Alix', known_children=[{'name': 'Lucie'}],
                     timezone='America/New_York')
    p.client = types.SimpleNamespace(messages=types.SimpleNamespace(
        create=lambda **kw: (_ for _ in ()).throw(AssertionError('unused'))))
    p._parse_batch_single = responder
    return p


_EMPTY = {'events': [], 'action_items': [], 'schedule_changes': [],
          'items_to_bring': [], 'entities': [], 'kid_profile_signals': [],
          'class_life': [], 'media_links': [], 'notable_announcements': [],
          'recap_magazine_headline': ''}


def _emails(n):
    return [{'id': f'g{i}', 'subject': f's{i}', 'body': 'b'} for i in range(n)]


def test_a_timed_out_batch_is_halved_and_retried(monkeypatch):
    """The 2026-08-30 defect: one timeout dropped ten emails outright. A
    timeout is an oversized ask, so it splits like an over-length response
    already does."""
    seen = []

    def responder(emails):
        seen.append(len(emails))
        if len(emails) > 4:
            raise TimeoutError('Request timed out or interrupted.')
        return dict(_EMPTY)

    p = _parser(monkeypatch, responder)
    out = p._parse_batch(_emails(10))

    assert out is not None
    assert seen[0] == 10                      # the big ask timed out
    assert max(seen[1:]) <= 5                 # and was broken up
    assert sum(s for s in seen[1:] if s <= 5) >= 10   # every email retried


def test_a_single_email_timeout_gets_one_retry(monkeypatch):
    """One flaky call should not cost a parent that email."""
    calls = []

    def responder(emails):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError('Request timed out or interrupted.')
        return dict(_EMPTY)

    p = _parser(monkeypatch, responder)
    assert p._parse_batch(_emails(1)) is not None
    assert len(calls) == 2


def test_a_non_timeout_error_still_reaches_the_caller(monkeypatch):
    """The DROPPED_BATCH path is unchanged for real errors — a disabled org
    must not be retried in a loop."""
    def responder(emails):
        raise RuntimeError('This organization has been disabled.')

    p = _parser(monkeypatch, responder)
    with pytest.raises(RuntimeError):
        p._parse_batch(_emails(10))


def test_an_over_length_response_still_splits(monkeypatch):
    """The pre-existing max_tokens retry must survive the new handler being
    added to the same try block — ordering these two excepts wrongly silently
    disables it."""
    from claude_parser import _BatchOverflow
    seen = []

    def responder(emails):
        seen.append(len(emails))
        if len(emails) > 4:
            raise _BatchOverflow()
        return dict(_EMPTY)

    p = _parser(monkeypatch, responder)
    assert p._parse_batch(_emails(10)) is not None
    assert seen[0] == 10 and max(seen[1:]) <= 5


def test_a_persistent_timeout_still_gives_up(monkeypatch):
    """It must not recurse forever on a genuinely dead vendor."""
    def responder(emails):
        raise TimeoutError('Request timed out or interrupted.')

    p = _parser(monkeypatch, responder)
    with pytest.raises(TimeoutError):
        p._parse_batch(_emails(8))


def test_dropped_batch_logs_at_error_volume():
    """It sat at level=info all of 2026-08-30 and no error filter showed it."""
    src = open(os.path.join(REPO, 'claude_parser.py'), encoding='utf-8').read()
    # The PRINT, not the failover comments that also quote the marker.
    idx = src.index('print(f"  [parser] ERROR DROPPED_BATCH')
    window = src[idx:idx + 200]
    assert 'ERROR' in window, (
        'the dropped-batch log must carry ERROR in its text; Render '
        'classifies a bare print as info')
