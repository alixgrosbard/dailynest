"""QUOTE_STRIP_DATE_GUARD attribution containment.

When the quote-strip guard KEEPS a quoted block (dateless top, dated quote), an
item extracted from that quote must NOT inherit the reply SENDER as the kid -- the
2026-06-02 phantom-attribution class, where the replier is not the subject of the
quoted school newsletter, and downstream dedup never corrects child_name (keeps
whichever row inserted first; in the quoted-only shape there's no standalone to
dedup against). Containment ships INSIDE the same flag so guard + containment flip
as one unit.

Conservative house rule (blank pill when kid unknown; a kid only when the kid's
own name appears in the email text): for a kept-quote email, any extracted item
whose kid does not appear BY NAME in the email text goes blank; a kid named in the
quoted schedule sticks. Top-portion items on a kept-quote email are unaffected.
Flag OFF is byte-identical.

Network-free: _parse_batch is stubbed so no Anthropic call happens; the stitch +
containment loop in parse_emails runs against real dicts.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from claude_parser import ClaudeParser


def _parser(children=None):
    p = ClaudeParser(model='claude-sonnet-4-6', known_children=children or [])
    p.as_of_date = '2026-09-01'
    return p


def _empty():
    return {'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []}


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv('QUOTE_STRIP_DATE_GUARD', '1')


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('QUOTE_STRIP_DATE_GUARD', raising=False)


# The Central Park quoted-only shape: a dateless reply top, the real trip dates
# only in the quoted room-parent email. The replier is Dana (not a kid).
_CENTRAL_PARK_BODY = (
    "Sure, I can chaperone! Let me know what else you need.\n\n"
    "On Jun 2, 2026 at 8:00 AM, Room Parent <rp@ps6.org> wrote:\n"
    "> Central Park trip chaperone slots:\n"
    "> Group A: September 14\n"
    "> Group B: September 21\n"
)


def _cp_email():
    return {'id': 'm-cp', 'subject': 'Re: Central Park Chaperones',
            'sender': 'Dana Levin <dana@gmail.com>', 'body': _CENTRAL_PARK_BODY}


# ---------------------------------------------------------------------------
# 1. quoted-only shape: item kid never becomes the replier
# ---------------------------------------------------------------------------

def test_quoted_only_event_not_attributed_to_replier(guard_on, monkeypatch):
    p = _parser(children=[{'name': 'Amelia'}])

    def fake_batch(batch):
        r = _empty()
        # The model wrongly hangs the quoted trip on the replier ("Dana").
        r['events'] = [{'title': 'Central Park trip Group A',
                        'date': '2026-09-14', 'child': 'Dana',
                        'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([_cp_email()])
    ev = out['events'][0]
    # Kid must NOT be the replier; unknown -> blank, never "Dana".
    assert (ev.get('child') or '') == ''
    assert ev.get('_kept_quote_contained') is True


def test_quoted_only_event_blank_when_kid_absent(guard_on, monkeypatch):
    p = _parser(children=[{'name': 'Amelia'}])

    def fake_batch(batch):
        r = _empty()
        # Even a registered kid name that does NOT appear in this email's text
        # must not be attached (the quote names no kid).
        r['events'] = [{'title': 'Central Park trip', 'date': '2026-09-14',
                        'child': 'Amelia', 'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([_cp_email()])
    assert (out['events'][0].get('child') or '') == ''


# ---------------------------------------------------------------------------
# 2. kid named IN the quoted schedule -> that kid sticks
# ---------------------------------------------------------------------------

def test_kid_named_in_quote_sticks(guard_on, monkeypatch):
    body = (
        "Thanks, works for us!\n\n"
        "On Jun 2, 2026 at 8:00 AM, Room Parent <rp@ps6.org> wrote:\n"
        "> Amelia is in Group A: September 14\n"
        "> Noah is in Group B: September 21\n"
    )
    p = _parser(children=[{'name': 'Amelia'}, {'name': 'Noah'}])

    def fake_batch(batch):
        r = _empty()
        r['events'] = [{'title': 'Central Park Group A', 'date': '2026-09-14',
                        'child': 'Amelia', 'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([{'id': 'm2', 'subject': 'Re: Central Park',
                           'sender': 'Dana <dana@gmail.com>', 'body': body}])
    # Amelia is named in the quoted schedule -> keep the pill.
    assert out['events'][0].get('child') == 'Amelia'


# ---------------------------------------------------------------------------
# 3. top-portion item on a kept-quote email is unaffected
# ---------------------------------------------------------------------------

def test_top_portion_item_unaffected_on_kept_quote_email(guard_on, monkeypatch):
    # Top text is dateless (so the guard keeps the quote) but names a kid; a top
    # item genuinely about that kid keeps its pill because the kid is in the text.
    body = (
        "Quick note: Amelia forgot her lunchbox, can you check lost and found?\n\n"
        "On Jun 2, 2026 at 8:00 AM, Room Parent <rp@ps6.org> wrote:\n"
        "> Field trip Group A: September 14\n"
    )
    p = _parser(children=[{'name': 'Amelia'}])

    def fake_batch(batch):
        r = _empty()
        r['action_items'] = [{'task': 'Check lost and found for lunchbox',
                              'child': 'Amelia', 'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([{'id': 'm3', 'subject': 'Re: note',
                           'sender': 'Dana <dana@gmail.com>', 'body': body}])
    # Amelia is named in the email text -> pill kept.
    assert out['action_items'][0].get('child') == 'Amelia'


# ---------------------------------------------------------------------------
# 4. flag OFF: byte-identical, no containment, no marker
# ---------------------------------------------------------------------------

def test_flag_off_no_containment(guard_off, monkeypatch):
    p = _parser(children=[{'name': 'Amelia'}])

    def fake_batch(batch):
        r = _empty()
        r['events'] = [{'title': 'Central Park Group A', 'date': '2026-09-14',
                        'child': 'Dana', 'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([_cp_email()])
    ev = out['events'][0]
    # OFF: the guard never kept the quote, so no marker + no containment.
    assert ev.get('child') == 'Dana'
    assert ev.get('_kept_quote_contained') is None
    assert _cp_email().get('_kept_quoted_block') is None


# ---------------------------------------------------------------------------
# 5. containment only fires on kept-quote emails, not ordinary ones
# ---------------------------------------------------------------------------

def test_ordinary_email_not_contained(guard_on, monkeypatch):
    # A plain newsletter (no reply marker, dates in the body itself) is never a
    # kept-quote email, so a legitimately-attributed kid is untouched.
    p = _parser(children=[{'name': 'Amelia'}])

    def fake_batch(batch):
        r = _empty()
        r['events'] = [{'title': 'Amelia field trip', 'date': '2026-09-14',
                        'child': 'Amelia', 'source_email_num': 1}]
        return r

    monkeypatch.setattr(p, '_parse_batch', fake_batch)
    out = p.parse_emails([{'id': 'm4', 'subject': 'Field trip',
                           'sender': 'rp@ps6.org',
                           'body': 'Amelia has a field trip September 14.'}])
    assert out['events'][0].get('child') == 'Amelia'


# ---------------------------------------------------------------------------
# 6. the containment helper in isolation
# ---------------------------------------------------------------------------

def test_containment_helper_blanks_unnamed_kid():
    p = _parser(children=[{'name': 'Amelia'}])
    src = {'subject': 'Re: trip', 'body': '> Group A September 14',
           '_kept_quoted_block': True}
    item = {'title': 'Group A', 'child': 'Dana'}
    assert p._contain_kept_quote_attribution(item, src) is True
    assert item['child'] == ''


def test_containment_helper_keeps_named_kid():
    p = _parser(children=[{'name': 'Amelia'}])
    src = {'subject': 'Re: trip', 'body': '> Amelia is in Group A September 14',
           '_kept_quoted_block': True}
    item = {'title': 'Group A', 'child': 'Amelia'}
    assert p._contain_kept_quote_attribution(item, src) is False
    assert item['child'] == 'Amelia'


def test_containment_helper_noop_when_not_kept_quote():
    p = _parser(children=[{'name': 'Amelia'}])
    src = {'subject': 'x', 'body': 'y'}   # no _kept_quoted_block
    item = {'title': 'z', 'child': 'Dana'}
    assert p._contain_kept_quote_attribution(item, src) is False
    assert item['child'] == 'Dana'


def test_containment_helper_leaves_family_alone():
    p = _parser(children=[{'name': 'Amelia'}])
    src = {'subject': 'x', 'body': 'y', '_kept_quoted_block': True}
    item = {'title': 'z', 'child': 'Family'}
    assert p._contain_kept_quote_attribution(item, src) is False
    assert item['child'] == 'Family'
