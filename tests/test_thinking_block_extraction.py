"""A thinking block must never cost us a batch of real school mail.

THE OUTAGE THAT ENDED TWICE (2026-08-30). The Anthropic org was disabled
at 23:00 UTC on 2026-08-26 and every live-path call returned 400 until the
vendor swap. The swap moved the parser onto Grok -- and the parser kept
dropping every batch, now on
`AttributeError: 'ThinkingBlock' object has no attribute 'text'`, because
`content[0].text` assumes the first content block is prose. Grok leads
with a thinking block.

A DROPPED BATCH IS NOT A RETRY. The gmail ids are already written to
`processed_emails`, so a normal rescan skips them forever -- the exact
silent-loss class the north star forbids. That is why this is pinned at
the extractor rather than left to the caller.
"""

import llm_client


class _Block:
    def __init__(self, btype, text=None):
        self.type = btype
        if text is not None:
            self.text = text


class _Resp:
    def __init__(self, blocks):
        self.content = blocks


def test_thinking_block_first_still_yields_the_text():
    """The Grok/Sonnet-5 shape: think, then answer."""
    resp = _Resp([_Block('thinking'), _Block('text', '{"events": []}')])
    assert llm_client.response_text(resp) == '{"events": []}'


def test_text_only_shape_is_unchanged():
    """4.6 and every pre-swap reply: byte-identical to content[0].text."""
    resp = _Resp([_Block('text', 'hello')])
    assert llm_client.response_text(resp) == 'hello'


def test_redacted_thinking_is_skipped_too():
    resp = _Resp([_Block('redacted_thinking'), _Block('text', 'ok')])
    assert llm_client.response_text(resp) == 'ok'


def test_multiple_text_blocks_are_joined_in_order():
    resp = _Resp([_Block('thinking'), _Block('text', '{"a":'),
                  _Block('text', '1}')])
    assert llm_client.response_text(resp) == '{"a":1}'


def test_empty_and_missing_content_return_empty_string_not_raise():
    """Fail-open: '' takes the caller's empty-response branch, which is a
    recoverable skip. An exception here is a dropped batch nobody re-reads."""
    assert llm_client.response_text(_Resp([])) == ''
    assert llm_client.response_text(_Resp(None)) == ''
    assert llm_client.response_text(object()) == ''
    assert llm_client.response_text(None) == ''


def test_thinking_only_reply_returns_empty_rather_than_raising():
    assert llm_client.response_text(_Resp([_Block('thinking')])) == ''


def test_live_path_callers_do_not_read_content_zero_text():
    """The regression that actually bit: one hardened helper is worthless
    if a live-path caller still indexes content[0]. Measurement tools are
    deliberately exempt -- they stay on the pinned vendor so their
    comparisons remain valid (see commit cba8251)."""
    import glob
    import os
    import re

    exempt = {'sim_september.py', 'resend_grader.py',
              'september_class_audit.py', 'qc_quality_review.py',
              'marketing_learner.py', 'llm_client.py'}
    offenders = []
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in glob.glob(os.path.join(root, '*.py')):
        name = os.path.basename(path)
        if name in exempt:
            continue
        with open(path, encoding='utf-8') as fh:
            for num, line in enumerate(fh, 1):
                if re.search(r'\.content\[0\]\.text', line) and '#' not in line.split('.content')[0]:
                    offenders.append('%s:%d' % (name, num))
    assert not offenders, 'content[0].text on the live path: %s' % offenders
