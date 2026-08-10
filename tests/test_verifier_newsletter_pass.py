"""Audit #22: a real dated event extracted by the chunked NEWSLETTER PASS can
live past the verifier's 6000-char body window. Re-running the LLM date-check
against the truncated head answers "can't find it" and re-drops exactly what the
newsletter pass exists to rescue (the "Last Day of School - June 10" at char
9000 case). The verifier must skip the truncated date-check for newsletter-pass
events (mirroring the _recovered_from skip) while STILL applying the cheap,
full-body proper-noun guard against hallucinated kid names.
"""
import claude_parser


def _p():
    return claude_parser.ClaudeParser.__new__(claude_parser.ClaudeParser)


def _boom(*a, **k):
    raise AssertionError("LLM date-grounding must be skipped for newsletter-pass events")


def test_newsletter_pass_event_survives_truncation():
    # No leading possessor → proper-noun guard passes trivially. The event was
    # pulled from deep in a long newsletter; the truncated LLM check must not run.
    p = _p()
    p._verify_grounding = _boom
    parsed = {
        'events': [{'title': 'Last Day of School', 'date': '2026-06-10',
                    'gmail_id': 'N1', '_extracted_via': 'newsletter_pass'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    body = ('Welcome back! ' * 700) + ' Last Day of School - June 10.'  # event past 6000 chars
    out = p.verify_extractions(parsed, emails=[{'id': 'N1', 'body': body}])
    assert len(out['events']) == 1


def test_newsletter_pass_event_with_hallucinated_possessor_still_drops():
    # Leading possessor "Aurora" is NOT in the source → the cheap full-body
    # proper-noun guard must still drop it, without ever calling the LLM check.
    p = _p()
    p._verify_grounding = _boom
    parsed = {
        'events': [{'title': "Aurora's Recital", 'date': '2026-06-10',
                    'gmail_id': 'N2', '_extracted_via': 'newsletter_pass'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    out = p.verify_extractions(
        parsed, emails=[{'id': 'N2', 'body': 'Spring concert is June 10 in the gym.'}])
    assert out['events'] == []


def test_normal_pass_event_still_verified():
    # Regression: a NON-newsletter event with a date still goes through the
    # normal LLM grounding path (so this one DOES call _verify_grounding).
    p = _p()
    calls = []
    p._verify_grounding = lambda title, date_str, src, item=None: (calls.append(title) or True)
    parsed = {
        'events': [{'title': 'Field Trip', 'date': '2026-06-10', 'gmail_id': 'N3'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    out = p.verify_extractions(parsed, emails=[{'id': 'N3', 'body': 'Field Trip June 10.'}])
    assert len(out['events']) == 1
    assert calls == ['Field Trip']
