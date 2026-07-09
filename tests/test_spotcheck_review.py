"""
Tests for the AI review layer (digest_spotcheck.review_digest).

It must: build a rubric prompt, call the model once, parse JSON findings,
tag each known/novel, and — critically — FAIL OPEN: any error/timeout/bad
JSON returns no findings and never raises, because the review must never be
able to affect a digest.
"""

import pytest

from digest_spotcheck import review_digest


class _FakeMsg:
    def __init__(self, text, in_tok=1000, out_tok=200):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": in_tok,
                                    "output_tokens": out_tok})()


class _FakeClient:
    """Stands in for anthropic.Anthropic(). Records the last create() kwargs."""
    def __init__(self, text="", raise_exc=None):
        self._text = text
        self._raise = raise_exc
        self.last_kwargs = None
        self.messages = self

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        if self._raise:
            raise self._raise
        return _FakeMsg(self._text)


class TestReviewDigest:
    def test_parses_and_classifies_findings(self):
        text = ('{"findings": ['
                '{"severity": "high", "message": "Ramapo brings have no camp label"},'
                '{"severity": "medium", "message": "Wednesday row is blank in Spirit Week"}'
                ']}')
        findings, usage = review_digest(_FakeClient(text), "digest text", user="x@e.com")
        assert len(findings) == 2
        assert all(f.layer == "review" for f in findings)
        assert all(f.user == "x@e.com" for f in findings)
        buckets = {f.bucket for f in findings}
        assert "known" in buckets and "novel" in buckets

    def test_clean_digest_returns_no_findings(self):
        findings, _ = review_digest(_FakeClient('{"findings": []}'), "digest")
        assert findings == []

    def test_fails_open_on_exception(self):
        findings, usage = review_digest(
            _FakeClient(raise_exc=RuntimeError("API down")), "digest")
        assert findings == []                 # never raises
        assert usage["input_tokens"] == 0

    def test_fails_open_on_bad_json(self):
        findings, _ = review_digest(_FakeClient("sorry, I can't do that"), "digest")
        assert findings == []

    def test_tolerates_markdown_fenced_json(self):
        text = '```json\n{"findings": [{"severity": "low", "message": "subject line doesn\'t match contents"}]}\n```'
        findings, _ = review_digest(_FakeClient(text), "digest")
        assert len(findings) == 1

    def test_bad_severity_defaults_to_medium(self):
        text = '{"findings": [{"severity": "apocalyptic", "message": "weird new thing"}]}'
        findings, _ = review_digest(_FakeClient(text), "digest")
        assert findings[0].severity == "medium"

    def test_returns_token_usage(self):
        findings, usage = review_digest(_FakeClient('{"findings": []}'), "digest")
        assert usage["input_tokens"] == 1000
        assert usage["output_tokens"] == 200

    def test_sends_digest_text_and_model_to_the_api(self):
        client = _FakeClient('{"findings": []}')
        review_digest(client, "UNIQUE_DIGEST_BODY_123", model="claude-sonnet-4-6")
        assert client.last_kwargs["model"] == "claude-sonnet-4-6"
        sent = str(client.last_kwargs)
        assert "UNIQUE_DIGEST_BODY_123" in sent


class TestDateAnchor:
    """CASE 4 (2026-07-08): the reviewer had no idea what today was, so it
    flagged 'balance due by August 1, 2026' (24 days out) as 'nearly a year
    away'. The run date is now injected into the prompt."""

    def _prompt(self, client):
        return client.last_kwargs["messages"][0]["content"]

    def test_today_string_injected_prominently(self):
        client = _FakeClient('{"findings": []}')
        review_digest(client, "digest", today="2026-07-08")
        prompt = self._prompt(client)
        assert "Today is Wednesday, 2026-07-08." in prompt
        # Anchor leads the prompt so it's the first thing the model reads.
        assert prompt.startswith("Today is Wednesday, 2026-07-08.")

    def test_no_today_is_byte_identical_to_rubric(self):
        from digest_spotcheck import RUBRIC
        client = _FakeClient('{"findings": []}')
        review_digest(client, "BODY", today=None)
        prompt = self._prompt(client)
        # No anchor prepended when no date is given.
        assert prompt.startswith(RUBRIC)
        assert "Today is" not in prompt.split("--- DIGEST")[0]

    def test_accepts_date_and_datetime_objects(self):
        from datetime import date, datetime
        for val, expect in ((date(2026, 8, 1), "2026-08-01"),
                            (datetime(2026, 8, 1, 9), "2026-08-01")):
            client = _FakeClient('{"findings": []}')
            review_digest(client, "d", today=val)
            assert f"Today is Saturday, {expect}." in self._prompt(client)

    def test_garbage_date_falls_back_to_no_anchor(self):
        client = _FakeClient('{"findings": []}')
        review_digest(client, "d", today="not-a-date")
        assert "Today is" not in self._prompt(client).split("--- DIGEST")[0]

    def test_anchor_does_not_break_fail_open(self):
        findings, usage = review_digest(
            _FakeClient(raise_exc=RuntimeError("down")), "d", today="2026-07-08")
        assert findings == []
        assert usage["input_tokens"] == 0
