"""B2 relational date-ownership grounding — date_span_admission.

Convergence Plan Amendment B2's own acceptance check: "a fixture where the
correct date sits in a different sentence/row from the event is NOT admitted
on that date." date_resolver.resolve_and_admit already does deterministic
date math (C5); what it lacked was a way to know which sentence in a
multi-item email actually belongs to a GIVEN item. This module closes that
by requiring — and mechanically verifying — a literal quoted span before
narrowing the resolver to it.

These tests are pure + network-free: no API calls, no Anthropic client.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import date_span_admission as dsa
import date_resolver as dr


ALLOWLISTED = 'alixgrosbard@gmail.com'          # in DATE_PROVENANCE_ALLOWLIST
NOT_ALLOWLISTED = 'stranger@example.com'


# ---------------------------------------------------------------------------
# verify_span — the mechanical hallucination check
# ---------------------------------------------------------------------------

def test_verify_span_real_quote_matches():
    body = "Please join us on Wednesday, August 12 for the fall musical auditions."
    span = "Wednesday, August 12 for the fall musical auditions"
    assert dsa.verify_span(span, body) is True


def test_verify_span_rejects_hallucinated_quote():
    # A model can invent a plausible-sounding "quote" that never actually
    # appears in the email. This is the defense against exactly that.
    body = "Please join us on Wednesday, August 12 for the fall musical auditions."
    span = "Sign up by Friday, August 14 to reserve a spot"
    assert dsa.verify_span(span, body) is False


def test_verify_span_rejects_too_short():
    # A short, generic phrase ("Friday", "this week") could accidentally
    # appear elsewhere for reasons unrelated to the date being checked.
    body = "Come to the picnic on Friday. Also, this week is spirit week."
    assert dsa.verify_span("Friday", body) is False
    assert dsa.verify_span("", body) is False


def test_verify_span_tolerates_smart_punctuation_and_whitespace():
    body = "The trip is confirmed for Saturday—August 15, weather permitting."
    span = "confirmed for Saturday  -  August 15"     # curly dash + extra spaces
    assert dsa.verify_span(span, body) is True


def test_verify_span_case_insensitive():
    body = "REGISTER BY AUGUST 10 FOR THE FALL SESSION."
    span = "register by august 10 for the fall session"
    assert dsa.verify_span(span, body) is True


def test_verify_span_no_body():
    assert dsa.verify_span("a real enough quote here", '') is False
    assert dsa.verify_span("a real enough quote here", None) is False


# ---------------------------------------------------------------------------
# local_admit — the actual B2 fixture: date bleed between two items in the
# same email
# ---------------------------------------------------------------------------

_MULTI_ITEM_BODY = (
    "CAMP NEWSLETTER\n\n"
    "August Mini Camp session runs Monday, August 17.\n\n"
    "A separate second session, also called August Mini Camp, runs "
    "Monday, August 24.\n"
)


def test_local_admit_returns_none_without_a_span():
    item = {'title': 'August Mini Camp', 'date': '2026-08-17'}
    res = dsa.local_admit(item, _MULTI_ITEM_BODY, '2026-08-01')
    assert res is None


def test_local_admit_returns_none_for_unverifiable_span():
    item = {'title': 'August Mini Camp', 'date': '2026-08-17',
            'date_span': 'runs sometime in late September, TBD'}
    res = dsa.local_admit(item, _MULTI_ITEM_BODY, '2026-08-01')
    assert res is None


def test_local_admit_admits_when_span_matches_its_own_sentence():
    item = {'title': 'August Mini Camp (week 1)', 'date': '2026-08-17',
            'date_span': 'August Mini Camp session runs Monday, August 17'}
    res = dsa.local_admit(item, _MULTI_ITEM_BODY, '2026-08-01')
    assert res is not None
    assert res.admitted is True
    assert res.resolved_iso == '2026-08-17'


def test_local_admit_rejects_when_span_names_a_different_date_than_parsed():
    # B2's own acceptance shape: the AI-emitted date (08-17) doesn't match
    # the date named in ITS OWN quoted span (08-24) — a real wrong-date bug,
    # not a cross-item bleed. resolve_and_admit's reconciliation must catch
    # this even when narrowed to one sentence.
    item = {'title': 'August Mini Camp (week 1)', 'date': '2026-08-17',
            'date_span': ('A separate second session, also called August '
                          'Mini Camp, runs Monday, August 24')}
    res = dsa.local_admit(item, _MULTI_ITEM_BODY, '2026-08-01')
    assert res is not None
    assert res.admitted is False
    assert res.reason == 'resolver_conflict'


def test_local_admit_ignores_non_dict_item():
    assert dsa.local_admit('not a dict', _MULTI_ITEM_BODY, '2026-08-01') is None


# ---------------------------------------------------------------------------
# The real Piedmont Exedra specimen (2026-08-08 production incident) — a
# town news bulletin item whose date came from a DIFFERENT sentence in the
# same email than the one actually about that item.
# ---------------------------------------------------------------------------

_PIEDMONT_BODY = (
    "HEADLINES FROM THE PIEDMONT EXEDRA\n\n"
    "CIVIC CENTER CONSTRUCTION CHANGES DROP-OFF ROUTES\n"
    "The Civic Center project has changed traffic patterns starting "
    "Tuesday, August 11.\n\n"
    "PMS AND PHS ANNOUNCE FALL MUSICALS\n"
    "Piedmont Middle School will stage Frozen JR. Online audition "
    "materials are due September 9.\n"
)


def test_piedmont_specimen_hallucinated_span_not_admitted():
    # Production actually stamped this a deadline of 2026-08-10, which
    # appears NOWHERE in the email at all — neither sentence names it.
    item = {'task': 'Review Civic Center travel routes before school starts',
            'deadline': '2026-08-10',
            'date_span': 'plan for new traffic patterns before school starts Aug 10'}
    assert dsa.verify_span(item['date_span'], _PIEDMONT_BODY) is False
    assert dsa.local_admit(item, _PIEDMONT_BODY, '2026-08-08') is None


def test_piedmont_specimen_real_span_resolves_to_its_own_date():
    item = {'task': 'Review Civic Center travel routes',
            'deadline': '2026-08-11',
            'date_span': 'changed traffic patterns starting Tuesday, August 11'}
    res = dsa.local_admit(item, _PIEDMONT_BODY, '2026-08-08')
    assert res is not None
    assert res.admitted is True
    assert res.resolved_iso == '2026-08-11'


# ---------------------------------------------------------------------------
# Shadow gate — OFF is a true no-op, ON is scoped to the allowlist, and it
# never raises out to the caller.
# ---------------------------------------------------------------------------

def test_shadow_enabled_default_off(monkeypatch):
    monkeypatch.delenv('DATE_SPAN_ADMISSION_SHADOW', raising=False)
    assert dsa.shadow_enabled() is False


def test_shadow_enabled_truthy_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON'):
        monkeypatch.setenv('DATE_SPAN_ADMISSION_SHADOW', v)
        assert dsa.shadow_enabled() is True


def test_run_shadow_noop_when_flag_off(monkeypatch, capsys):
    monkeypatch.delenv('DATE_SPAN_ADMISSION_SHADOW', raising=False)
    item = {'title': 'x', 'date': '2026-08-17',
            'date_span': 'August Mini Camp session runs Monday, August 17'}
    out = dsa.run_shadow(ALLOWLISTED, [item], _MULTI_ITEM_BODY, '2026-08-01',
                         [None])
    assert out is None
    assert capsys.readouterr().out == ''


def test_run_shadow_noop_for_non_allowlisted_user(monkeypatch, capsys):
    monkeypatch.setenv('DATE_SPAN_ADMISSION_SHADOW', '1')
    item = {'title': 'x', 'date': '2026-08-17',
            'date_span': 'August Mini Camp session runs Monday, August 17'}
    out = dsa.run_shadow(NOT_ALLOWLISTED, [item], _MULTI_ITEM_BODY,
                         '2026-08-01', [None])
    assert out is None
    assert capsys.readouterr().out == ''


def test_run_shadow_logs_when_on_and_allowlisted(monkeypatch, capsys):
    monkeypatch.setenv('DATE_SPAN_ADMISSION_SHADOW', '1')
    item = {'title': 'August Mini Camp (week 1)', 'date': '2026-08-17',
            'date_span': 'August Mini Camp session runs Monday, August 17'}
    global_res = dr.resolve_and_admit([item], _MULTI_ITEM_BODY, '2026-08-01')
    out_before = capsys.readouterr()
    dsa.run_shadow(ALLOWLISTED, [item], _MULTI_ITEM_BODY, '2026-08-01',
                   global_res)
    out = capsys.readouterr().out
    assert '[date-span-admission-shadow]' in out
    assert 'local=ADMIT' in out


def test_run_shadow_never_raises_on_malformed_input(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_ADMISSION_SHADOW', '1')
    # Deliberately malformed: items and global_resolutions mismatched length,
    # a non-dict item mixed in.
    out = dsa.run_shadow(ALLOWLISTED, ['not-a-dict', {'title': 'ok'}],
                         _MULTI_ITEM_BODY, '2026-08-01', [])
    assert out is None
