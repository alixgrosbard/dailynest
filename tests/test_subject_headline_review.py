"""Tests for radar_critic.review_subject_headline — the pre-send AI sanity
check on the digest SUBJECT and HEADLINE (hero).

Founder directive (2026-06-13): "ensure review of subject line and headline
for now." These two strings are the most visible and drive opens, so a short
dedicated AI check verifies they actually name something in the digest, on the
right day, with no stale relative words / garble / em-dash / misleading claim.

Contract (mirrors review_things' injected-llm pattern: hermetic tests, the
caller injects llm_call(prompt) -> str):

    review_subject_headline(subject, headline, top_items, llm_call,
                            today=None)
      -> {'subject_ok': bool, 'headline_ok': bool, 'issues': [str, ...],
          'suggested_subject': str|None, 'suggested_headline': str|None,
          'error': None|str}

Fail-open: any llm error -> both ok=True, no issues, no suggestions.
"""

import json

import radar_critic


TODAY = '2026-06-13'

TOP_ITEMS = [
    {'title': "Benny's birthday party", 'date': '2026-06-13', 'kind': 'event'},
    {'title': 'Picture day', 'date': '2026-06-14', 'kind': 'event'},
    {'title': 'Camp forms due', 'date': '2026-06-16', 'kind': 'deadline'},
]


def _fake_review(payload):
    """An llm_call returning the given review payload as JSON, ignoring the
    prompt."""
    def _call(prompt):
        return json.dumps(payload)
    return _call


def _crash(prompt):
    raise RuntimeError('boom')


class TestFlagging:
    def test_subject_naming_absent_item_flagged(self):
        out = radar_critic.review_subject_headline(
            "Soccer tournament today + 2 more", "Benny's week.",
            TOP_ITEMS,
            llm_call=_fake_review({
                'subject_ok': False, 'headline_ok': True,
                'issues': ['subject names "Soccer tournament" which is not in '
                           'the digest'],
                'suggested_subject': "Benny's birthday party today + 2 more"}),
            today=TODAY)
        assert out['subject_ok'] is False
        assert out['headline_ok'] is True
        assert out['issues']
        assert out['suggested_subject']

    def test_stale_day_subject_flagged(self):
        out = radar_critic.review_subject_headline(
            "Picture day yesterday + 2 more", "Benny's week.", TOP_ITEMS,
            llm_call=_fake_review({
                'subject_ok': False, 'headline_ok': True,
                'issues': ['"yesterday" is a stale relative word'],
                'suggested_subject': 'Picture day tomorrow + 2 more'}),
            today=TODAY)
        assert out['subject_ok'] is False
        assert any('stale' in i or 'yesterday' in i for i in out['issues'])

    def test_clean_subject_ok(self):
        out = radar_critic.review_subject_headline(
            "Benny's birthday party today + 2 more", "Benny's week.", TOP_ITEMS,
            llm_call=_fake_review({
                'subject_ok': True, 'headline_ok': True, 'issues': []}),
            today=TODAY)
        assert out['subject_ok'] is True
        assert out['headline_ok'] is True
        assert out['issues'] == []
        assert out['suggested_subject'] is None

    def test_garble_headline_flagged(self):
        out = radar_critic.review_subject_headline(
            "Benny's birthday party today", "Charlie,louie&#x27;s &rarr; week",
            TOP_ITEMS,
            llm_call=_fake_review({
                'subject_ok': True, 'headline_ok': False,
                'issues': ['headline contains raw entities/garble'],
                'suggested_headline': "Your week."}),
            today=TODAY)
        assert out['headline_ok'] is False
        assert out['suggested_headline']


class TestFailOpen:
    def test_llm_crash_ships_original(self):
        out = radar_critic.review_subject_headline(
            "anything", "anything", TOP_ITEMS, llm_call=_crash, today=TODAY)
        assert out['subject_ok'] is True
        assert out['headline_ok'] is True
        assert out['issues'] == []
        assert out.get('error')

    def test_garbage_response_ships_original(self):
        out = radar_critic.review_subject_headline(
            "anything", "anything", TOP_ITEMS,
            llm_call=lambda p: 'not json at all', today=TODAY)
        assert out['subject_ok'] is True
        assert out['headline_ok'] is True

    def test_none_llm_ships_original(self):
        out = radar_critic.review_subject_headline(
            "anything", "anything", TOP_ITEMS, llm_call=None, today=TODAY)
        assert out['subject_ok'] is True
        assert out['headline_ok'] is True


class TestPrompt:
    def test_prompt_contains_subject_headline_and_items(self):
        prompt = radar_critic.build_subject_headline_prompt(
            "My subject", "My headline", TOP_ITEMS, today=TODAY)
        assert 'My subject' in prompt
        assert 'My headline' in prompt
        assert "Benny's birthday party" in prompt
        assert TODAY in prompt

    def test_digest_context_appears_in_prompt_when_provided(self):
        ctx = "Today has no events; items are all from tomorrow."
        prompt = radar_critic.build_subject_headline_prompt(
            "Water Day tomorrow", "Today's clear, Alix",
            [{'title': 'Water Day (Week 3)', 'date': '2026-07-15'}],
            today='2026-07-14',
            digest_context=ctx,
        )
        assert ctx in prompt

    def test_no_digest_context_absent_from_prompt(self):
        prompt = radar_critic.build_subject_headline_prompt(
            "Water Day tomorrow", "Today's clear, Alix",
            [{'title': 'Water Day (Week 3)', 'date': '2026-07-15'}],
            today='2026-07-14',
            digest_context=None,
        )
        assert 'DIGEST CONTEXT' not in prompt

    def test_digest_context_reaches_llm_call(self):
        seen_prompts = []

        def _capture(prompt):
            seen_prompts.append(prompt)
            return '{"subject_ok": true, "headline_ok": true, "issues": []}'

        ctx = "Today is empty; items dated tomorrow."
        radar_critic.review_subject_headline(
            "Water Day tomorrow", "Today's clear, Alix",
            [{'title': 'Water Day', 'date': '2026-07-15'}],
            llm_call=_capture,
            today='2026-07-14',
            digest_context=ctx,
        )
        assert seen_prompts, "llm_call should have been invoked"
        assert ctx in seen_prompts[0]

    def test_no_digest_context_leaves_prompt_unchanged(self):
        import json as _json
        seen_with = []
        seen_without = []

        def _cap_with(p):
            seen_with.append(p)
            return _json.dumps({'subject_ok': True, 'headline_ok': True,
                                'issues': []})

        def _cap_without(p):
            seen_without.append(p)
            return _json.dumps({'subject_ok': True, 'headline_ok': True,
                                'issues': []})

        kwargs = dict(subject="s", headline="h", top_items=[], today=TODAY)
        radar_critic.review_subject_headline(llm_call=_cap_with,
                                             digest_context="ctx note", **kwargs)
        radar_critic.review_subject_headline(llm_call=_cap_without,
                                             digest_context=None, **kwargs)
        assert 'ctx note' in seen_with[0]
        assert 'ctx note' not in seen_without[0]


class TestGating:
    def test_subject_review_enabled_default_founder_only(self, monkeypatch):
        monkeypatch.delenv('CRITIC_SUBJECT_REVIEW_ENABLED', raising=False)
        assert radar_critic.subject_review_enabled('alixgrosbard@gmail.com')
        assert not radar_critic.subject_review_enabled('someone@else.com')

    def test_kill_switch_off(self, monkeypatch):
        monkeypatch.setenv('CRITIC_SUBJECT_REVIEW_ENABLED', '0')
        assert not radar_critic.subject_review_enabled('alixgrosbard@gmail.com')
