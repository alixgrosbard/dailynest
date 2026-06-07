"""S2 — general completeness second-pass.

Real customer issue (Sarah Shugar "1S Update 6/5", 2026-06-07): a multi-item
teacher email listed "Take-Home Folder back on Monday", "send a reusable bag
Monday", and "6/9 last day of school". The first parse pass grabbed ONE
representative line (the optional math packet) and dropped the rest. The
existing exhaustive second pass (_extract_newsletter_dates) didn't help because
it (a) only fires on 5+ Month-Day phrases AND >2000 chars — this email is short
and uses relative dates ("Monday") — and (b) recovers dated EVENTS only, never
imperative ACTION items.

This pins the generalization:
  1. Trigger broadens: _looks_like_multi_item = date-dense (old newsletter) OR
     instruction-dense (multiple imperatives / relative-date phrases).
  2. The completeness pass recovers EVENTS *and* ACTION ITEMS, chunked over the
     whole body, merged + deduped.
  3. The old newsletter-dates behavior is preserved (no regression).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from claude_parser import ClaudeParser


def _p():
    return ClaudeParser(model='claude-sonnet-4-6')


SARAH_BODY = (
    "Dear 1S Families,\n\n"
    "It was so nice seeing many of you this morning at our final Family Friday.\n\n"
    "Today we sent home:\n"
    " - Summer math packets (optional)\n"
    " - Summer Journals\n"
    " - Take Home Folder (please send back on Monday!)\n"
    " - Data Poster\n\n"
    "Please find a safe place for summer work (math packet and summer journal).\n\n"
    "Important for Monday:\n"
    " - Please send your child to school with a reusable bag. We will be sending "
    "home a LOT of work on Monday!\n\n"
    "Important Dates:\n"
    " - 6/9 -- Last day of school, dismissal after the assembly (around 11:30)\n\n"
    "Have a wonderful weekend!\nWarmly, Sarah and Phoebe"
)


def test_instruction_dense_triggers_on_short_teacher_email():
    """The Sarah email is SHORT and uses relative dates — the old newsletter
    gate misses it, but the broadened multi-item gate must catch it."""
    p = _p()
    email = {'id': 'm', 'subject': '1S Update 6/5',
             'sender': 'Sarah Shugar <sshugar@ecfs.org>', 'body': SARAH_BODY}
    assert p._looks_like_newsletter(email) is False     # old gate: misses it
    assert p._looks_like_multi_item(email) is True       # new gate: catches it


def test_date_dense_long_newsletter_still_triggers():
    """No regression: a long, date-dense newsletter still triggers."""
    p = _p()
    body = ("Upcoming dates: Field Day on Friday, June 5. Chess Social June 6. "
            "PA Breakfast June 2. Concert May 30. Picnic May 28. Gala June 10. "
            + ("school life filler. " * 200))
    email = {'id': 'm', 'subject': 'Sunday Blast', 'sender': 'x', 'body': body}
    assert p._looks_like_newsletter(email) is True
    assert p._looks_like_multi_item(email) is True


def test_trivial_email_does_not_trigger():
    p = _p()
    email = {'id': 'm', 'subject': 'hi', 'sender': 'x',
             'body': "Hi! Just wanted to say it was lovely to see you. Have a great weekend."}
    assert p._looks_like_multi_item(email) is False


def test_single_instruction_short_email_does_not_trigger():
    """One instruction in a short note is the FIRST pass's job — the completeness
    pass is for multi-item density, so a single ask must not trip it."""
    p = _p()
    email = {'id': 'm', 'subject': 'tomorrow', 'sender': 'x',
             'body': "Please bring a jacket tomorrow, it will be chilly at recess."}
    assert p._looks_like_multi_item(email) is False


def test_chunk_body_covers_whole_long_body():
    p = _p()
    body = ("HEAD content here. " + ("filler sentence about school. " * 700)
            + " TAIL content here.")
    assert len(body) > p.max_body_length
    chunks = p._chunk_body(body)
    assert len(chunks) >= 2
    assert 'TAIL content here.' in chunks[-1]
    assert 'TAIL content here.' not in chunks[0]


def test_short_body_is_single_chunk():
    p = _p()
    chunks = p._chunk_body("short body")
    assert len(chunks) == 1


def test_completeness_items_merges_events_and_actions(monkeypatch):
    """The pass returns BOTH events and action_items, merged across chunks and
    deduped — the action item is the part the old dates-only pass dropped."""
    p = _p()
    # force >1 chunk so we exercise the merge path
    body = "A " * 9000
    email = {'id': 'm', 'subject': '1S Update', 'sender': 'x', 'body': body}

    def fake_chunk(chunk, em):
        return {
            'events': [{'title': 'Last Day of School', 'date': '2026-06-09',
                        'all_day': True}],
            'action_items': [{'task': 'Send a reusable bag to school',
                              'deadline': '2026-06-08', 'urgency': 'medium'}],
        }

    monkeypatch.setattr(p, '_extract_completeness_from_chunk', fake_chunk)
    out = p._extract_completeness_items(email)
    titles = {e['title'] for e in out['events']}
    tasks = {a['task'] for a in out['action_items']}
    assert 'Last Day of School' in titles
    assert 'Send a reusable bag to school' in tasks
    # deduped across the 2 overlapping chunks
    assert len(out['events']) == 1
    assert len(out['action_items']) == 1
    # action deadline preserved (relative-date resolution is the prompt's job)
    assert out['action_items'][0]['deadline'] == '2026-06-08'


def test_completeness_items_empty_when_nothing_found(monkeypatch):
    p = _p()
    email = {'id': 'm', 'subject': 's', 'sender': 'x', 'body': SARAH_BODY}
    monkeypatch.setattr(p, '_extract_completeness_from_chunk',
                        lambda c, e: {'events': [], 'action_items': []})
    out = p._extract_completeness_items(email)
    assert out == {'events': [], 'action_items': []}


CHATTY_NO_ACTION = (
    "Dear 1S Families, what a joy this week has been. Please know how much we "
    "have loved watching your children grow this year. Please feel free to "
    "reach out anytime with questions, or just to say hello. Please remember "
    "that you are always welcome in our classroom community. It was so "
    "wonderful to see so many of you this Monday morning at the assembly, and "
    "we are grateful for your warmth and partnership all year long."
)


def test_strong_verb_gate_rejects_chatty_no_action_email():
    """3+ 'please' + a relative day, but nothing to actually DO -> must NOT
    fire the completeness pass (precision guard from the S2 review)."""
    p = _p()
    assert len(CHATTY_NO_ACTION) >= 400
    email = {'id': 'm', 'subject': 'thank you', 'sender': 'x',
             'body': CHATTY_NO_ACTION}
    assert p._looks_like_multi_item(email) is False


def test_completeness_drops_action_that_duplicates_event(monkeypatch):
    """When the model emits the same thing as BOTH an event and an action,
    keep only the action-free event side... actually keep the action and drop
    the duplicate-event collision: exact normalized title match collapses."""
    p = _p()
    email = {'id': 'm', 'subject': 's', 'sender': 'x', 'body': SARAH_BODY}

    def fake_chunk(chunk, em):
        return {
            'events': [{'title': 'Return the folder', 'date': '2026-06-08',
                        'all_day': True}],
            'action_items': [
                {'task': 'Return the folder', 'deadline': '2026-06-08'},
                {'task': 'Pack a lunch for the field trip', 'deadline': '2026-06-09'},
            ],
        }

    monkeypatch.setattr(p, '_extract_completeness_from_chunk', fake_chunk)
    out = p._extract_completeness_items(email)
    tasks = {a['task'] for a in out['action_items']}
    # the literal event/action double-emit collapsed (event kept), but the
    # genuinely-different action survived
    assert 'Return the folder' not in tasks
    assert 'Pack a lunch for the field trip' in tasks
    assert {e['title'] for e in out['events']} == {'Return the folder'}


def test_verifier_keeps_completeness_items_with_resolved_dates():
    """The completeness pass resolves relative dates ('Monday' -> 2026-06-08),
    so the resolved date is NOT verbatim in the body. The verifier must skip
    the truncated date-check for completeness_pass items (as it does for
    newsletter_pass) or it would drop every recovered item. No LLM call."""
    p = _p()
    email = {'id': 'm', 'subject': '1S Update 6/5',
             'sender': 'Sarah Shugar <sshugar@ecfs.org>', 'body': SARAH_BODY}
    parsed = {
        'events': [{'title': 'Last Day of School', 'date': '2026-06-09',
                    'gmail_id': 'm', 'child': 'Family',
                    '_extracted_via': 'completeness_pass'}],
        'action_items': [{'task': 'Send a reusable bag to school',
                          'deadline': '2026-06-08', 'gmail_id': 'm',
                          'child': 'Family', '_extracted_via': 'completeness_pass'}],
        'schedule_changes': [], 'items_to_bring': [],
    }
    out = p.verify_extractions(parsed, [email])
    assert any(e['title'] == 'Last Day of School' for e in out['events'])
    assert any(a['task'] == 'Send a reusable bag to school'
               for a in out['action_items'])
