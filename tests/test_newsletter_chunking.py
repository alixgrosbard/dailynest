"""The newsletter pass must cover the WHOLE body, not just the first 12K.

Real customer issue (Samantha R. / Dalton, 2026-05-31): the weekly "Sunday
Blast" is an 18-23K Blackbaud newsletter. _extract_newsletter_dates used to
truncate head-only (body[:12000]); the upcoming-dates calendar lives near the
BOTTOM, so it was cut and only top-of-issue recap (past) dates survived ->
0 future events in the digest. Fix: chunk the whole body and extract per chunk.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from claude_parser import ClaudeParser


def test_newsletter_pass_covers_bottom_of_long_blast(monkeypatch):
    p = ClaudeParser(model='claude-sonnet-4-6')
    top = "Top recap: Girls Chess Festival was a success last week. "
    filler = "filler sentence about school life. " * 600  # ~21K of body
    bottom = " UPCOMING DATES: Field Day on Friday, June 5. "
    body = top + filler + bottom
    assert len(body) > p.max_body_length, "test body must exceed one chunk (bottom event past the head)"
    email = {'id': 'm1', 'subject': 'Dalton Sunday Blast',
             'sender': 'dalton@myschoolemails.com', 'body': body}

    seen = []

    def fake_chunk(chunk, em):
        seen.append(chunk)
        evs = []
        if 'Girls Chess Festival' in chunk:
            evs.append({'title': 'Girls Chess Festival', 'date': '2026-05-15'})
        if 'Field Day' in chunk:
            evs.append({'title': 'Field Day', 'date': '2026-06-05'})
        return evs

    monkeypatch.setattr(p, '_extract_dates_from_chunk', fake_chunk)
    out = p._extract_newsletter_dates(email)
    titles = {e['title'] for e in out}

    assert 'Field Day' in titles                 # the BOTTOM event — the fix
    assert len(seen) >= 2                         # whole body covered by >1 chunk
    assert 'Field Day' not in seen[0]             # not in the head (old code's only view)
    assert any('Field Day' in c for c in seen[1:])  # it's in a later chunk


def test_short_newsletter_is_single_chunk(monkeypatch):
    p = ClaudeParser(model='claude-sonnet-4-6')
    body = "Event: Spring Picnic on Friday, June 5. " + ("x" * 500)
    email = {'id': 'm2', 'subject': 's', 'sender': 'x', 'body': body}
    seen = []
    monkeypatch.setattr(p, '_extract_dates_from_chunk',
                        lambda c, e: seen.append(c) or [{'title': 'Spring Picnic', 'date': '2026-06-05'}])
    out = p._extract_newsletter_dates(email)
    assert len(seen) == 1
    assert {e['title'] for e in out} == {'Spring Picnic'}


def test_overlap_duplicates_are_deduped(monkeypatch):
    p = ClaudeParser(model='claude-sonnet-4-6')
    body = "A " * 8000  # ~16K -> 2 chunks
    email = {'id': 'm3', 'subject': 's', 'sender': 'x', 'body': body}
    monkeypatch.setattr(p, '_extract_dates_from_chunk',
                        lambda c, e: [{'title': 'Spring Gala', 'date': '2026-06-10'}])
    out = p._extract_newsletter_dates(email)
    assert len([e for e in out if e['title'] == 'Spring Gala']) == 1
