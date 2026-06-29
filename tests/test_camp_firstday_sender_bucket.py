"""Camp first-day SENDER-BUCKET fold gate (2026-06-29).

Root cause: ``_v2_fold_camp_firstday_cross_bin`` gated ENTRY on a lexical
prep-shape (``logistics_grouping.is_camp_firstday_prep`` — a verb/keyword
match) instead of camp identity. The founder's 10 first-day Ramapo events —
9 carrying ``source_sender=office@ramapocamp.com`` — mostly FAIL that keyword
gate (the bus pickup, "store office number", "set up Portal app", "call about
group leader", "ensure backpack used all summer", and the real camp event row
"Ramapo Country Day Camp — Lucie"). So they rendered as scattered standalone
rows while a random subset folded under the lone first-day-anchored event: a
split, incomplete mess on the first day of camp.

Fix (founder-scoped, behind ``CAMP_FIRSTDAY_SENDER_BUCKET`` gate):
  1. ENTRY widening — admit camp-IDENTITY rows (``_camp_sender_key`` domain)
     on first-day-anchored dates, plus keyless rows from the same source email.
  2. Local number-guard relaxation — strip bare digit-runs for same-camp
     same-date member-vs-parent ``distinctive_conflict`` checks (so "79th St",
     "8:00", "845-356-6440", "1 large bag" don't read as session numbers).
     Honoree + begins/ends arms stay intact.
  3. Keyless rescue — when exactly ONE camp cluster exists on the date, absorb
     the keyless camp-first-day rows into it.

This fold is DISPLAY-ONLY and RECOVERABLE — every member becomes a sub-line
with its own Edit/Dismiss link; nothing is dropped.

The 12-row dataset below reconstructs the founder's EXACT Mon Jun 29 inbox.
"""
import datetime
import re
import uuid

import pytz

from digest_sender import (
    DigestSender,
    _camp_firstday_sender_bucket_enabled,
    CAMP_FIRSTDAY_SENDER_BUCKET_ALLOWLIST,
)


TODAY = "2026-06-29"
NY = pytz.timezone("America/New_York")
FOUNDER = "alixgrosbard@gmail.com"
NON_FOUNDER = "someone.else@example.com"
RAMAPO = "Ramapo Country Day Camp <office@ramapocamp.com>"


# ---- The founder's EXACT 12-row Mon Jun 29 dataset -------------------------
# EVENTS (pending_events, date 2026-06-29). The 9 office@ramapocamp.com rows
# resolve _camp_sender_key=ramapocamp.com; row src 19dffc1398 has a NULL sender.
def _events():
    def ev(src, sender, title):
        return {"title": title, "description": "", "child": "Family",
                "date": TODAY, "gmail_id": src, "source_email_id": src,
                "event_id": f"ev-{src}", "source_sender": sender}
    return [
        ev("19e8dc9234", RAMAPO,
           "Send child to camp wearing a bathing suit under their clothes "
           "ready for first swim"),
        ev("19e8dc9234", RAMAPO,
           "Send child to camp on first day with 1 large labeled Ziploc bag "
           "filled with a full change of clothes"),
        ev("19e93650cc", RAMAPO,
           "Be at 79th St. & Columbus - NW Corner at approximately 8:00 AM"),
        ev("19e93650cc", RAMAPO,
           "Label all camp belongings (backpack, sunscreen, water bottle) "
           "with first and last names"),
        ev("19dffc1398", None,
           "Prepare first-day camp packing for Jack and Lucie: 2 towels, "
           "2 bathing suits"),
        ev("19eb251966", RAMAPO,
           "Ensure child's backpack (provided by Ramapo) is used all summer"),
        ev("19e93650cc", RAMAPO, "Ramapo Country Day Camp — Lucie"),
        ev("19f050e434", RAMAPO,
           "Store camp office number 555-867-5309 in your phone"),
        ev("19f050e434", RAMAPO,
           "Set up and save Ramapo Communication Portal app"),
        ev("19f0639924", RAMAPO,
           "Call Ramapo Camp office back to speak about group leader"),
    ]


# ACTIONS (action_items, deadline 2026-06-29) — NO source_sender field.
def _actions():
    def ac(src, task, itype="todo"):
        return {"task": task, "child": "Family", "deadline": TODAY,
                "gmail_id": src, "source_email_id": src,
                "_action_id": f"ac-{src}-{abs(hash(task)) % 9999}",
                "item_type": itype}
    return [
        ac("19f050e434",
           "Label all camp belongings (backpack, sunscreen, water bottle) "
           "with first and last names"),
        ac("19f050e434",
           "Belongings in a disposable bag (backpack will be provided at camp)",
           "bring"),
    ]


# Distinctive substrings of the rows that historically scattered (they FAIL
# the lexical prep gate) — must end up as folded sub-lines, never standalone.
SCATTERED = [
    "79th St",                       # bus pickup
    "Store camp office number",      # office number
    "Communication Portal app",      # portal app
    "speak about group leader",      # call
    "used all summer",               # backpack
    "Ramapo Country Day Camp — Lucie",  # the real camp event row
]


def _sender(db, uid, email):
    s = DigestSender(None, "https://dailynest.io", db, user_id=uid)
    # The render path reads self._cached_user_email when calling the fold.
    s._cached_user_email = email
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 29, 7, 0))
    return s


def _fold(email, events=None, actions=None):
    """Direct structural call to the fold under test."""
    s = DigestSender.__new__(DigestSender)
    s._cached_user_email = email
    return s._v2_fold_camp_firstday_cross_bin(
        list(actions if actions is not None else _actions()),
        list(events if events is not None else _events()),
        email,
    )


def _row_titles(html):
    out = []
    for m in re.findall(r'letter-spacing:-0\.1px;">(.*?)</div>', html):
        out.append(re.sub(r"<[^>]+>", "", m))
    return out


def _render_today(db, uid, email, events=None, actions=None):
    """Canonical render path: _v2_render_sorted_rows internally invokes
    _v2_fold_camp_firstday_cross_bin (digest_sender.py:4140)."""
    s = _sender(db, uid, email)
    s._v2_active_section_label = "today"
    html = s._v2_render_sorted_rows(
        list(actions if actions is not None else _actions()),
        list(events if events is not None else _events()))
    s._v2_active_section_label = None
    return html


# ===========================================================================
# GATE ON (founder) — one clean first-day camp card
# ===========================================================================

def test_gate_on_structural_one_card_everything_folded():
    actions, events = _fold(FOUNDER)
    # Exactly ONE first-day camp event card survives in events.
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == "First day of camp at Ramapo Country Day Camp"
    # Nothing left standalone in either bin.
    assert actions == []
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    for needle in SCATTERED:
        assert needle in sub_texts, f"{needle!r} not folded into the card"


def test_gate_on_every_subline_keeps_its_affordance_data():
    _actions_out, events = _fold(FOUNDER)
    sublines = events[0].get("_sublines") or []
    linked = [s for s in sublines if s.get("action")]
    # Every linked member sub-line carries a source id so the renderer can
    # sign its own Edit/Dismiss (display-only fold never drops an affordance).
    assert linked, "expected linked member sub-lines"
    for s in linked:
        member = s["action"]
        has_id = bool(member.get("gmail_id") or member.get("source_email_id")
                      or member.get("event_id") or member.get("_action_id"))
        assert has_id, f"sub-line {s.get('text')!r} lost its affordance data"


def test_gate_on_label_belongings_not_standalone_no_dismiss_lost():
    # "Label all camp belongings" arrives as BOTH an event (src 19e93650cc)
    # and an action (src 19f050e434). Neither remains a top-level row; both
    # land as sub-lines, each retaining its own affordance data (the fold's
    # protected "two-linked-members-never-dedupe" rule keeps both Dismiss
    # links). The render-time twin-dedupe collapses the visible duplicate to
    # ONE line in the final HTML (asserted in the canonical-path test below).
    actions, events = _fold(FOUNDER)
    assert not any("Label all camp belongings" in (a.get("task") or "")
                   for a in actions)
    assert not any("Label all camp belongings" in (e.get("title") or "")
                   for e in events if e["title"] != events[0]["title"])
    label_subs = [s for s in (events[0].get("_sublines") or [])
                  if "Label all camp belongings" in (s.get("text") or "")]
    assert len(label_subs) == 2  # event + action, each keeps its Dismiss
    assert all(s.get("action") for s in label_subs)


def test_gate_on_canonical_render_one_card_dup_collapsed(temp_db):
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(temp_db, uid, FOUNDER)
    rows = _row_titles(html)
    # ONE top-level row in the rendered digest.
    assert len(rows) == 1, rows
    assert "First day of camp" in rows[0]
    assert "Ramapo Country Day Camp" in rows[0]
    # The scattered rows are NOT top-level titles.
    for needle in SCATTERED:
        assert not any(needle in r for r in rows), needle
    # Render-time twin dedupe collapses the event+action duplicate to ONE
    # visible "Label all camp belongings" line.
    assert html.count("Label all camp belongings") == 1
    # Folded sub-lines still carry Dismiss affordances.
    assert "Dismiss" in html


# ===========================================================================
# GATE OFF — byte-identical to the historical (split) behavior
# ===========================================================================

def test_gate_off_is_the_old_split_result():
    actions, events = _fold(NON_FOUNDER)
    # Old lexical behavior: only is_camp_firstday_prep rows ever entered, so a
    # partial card forms and the camp-identity-only rows scatter. This is the
    # exact split the fix targets — and must be byte-identical when the gate is
    # OFF. Top-level event titles (one partial card + the scattered rows):
    titles = sorted(e.get("title") or "" for e in events)
    assert titles == sorted([
        # The partial card built only from the lexically-admitted rows.
        "First day of camp at Ramapo Country Day Camp",
        "Be at 79th St. & Columbus - NW Corner at approximately 8:00 AM",
        "Prepare first-day camp packing for Jack and Lucie: 2 towels, "
        "2 bathing suits",
        "Ensure child's backpack (provided by Ramapo) is used all summer",
        "Ramapo Country Day Camp — Lucie",
        "Store camp office number 555-867-5309 in your phone",
        "Set up and save Ramapo Communication Portal app",
        "Call Ramapo Camp office back to speak about group leader",
    ])
    # Both ACTION rows scatter as standalone (the split mess).
    assert len(actions) == 2


def test_gate_off_canonical_render_is_a_split(temp_db):
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(temp_db, uid, NON_FOUNDER)
    rows = _row_titles(html)
    # The gate-OFF digest is the scattered mess (many top-level rows).
    assert len(rows) > 1
    assert any("79th St" in r for r in rows)


# ===========================================================================
# Guards
# ===========================================================================

def test_guard_same_date_birthday_is_not_absorbed():
    # A non-camp-sender honoree event (a birthday) on the SAME date must NOT be
    # eaten by the camp bucket — honoree precedence (cross_bin_event_key) skips
    # it at entry.
    bday = {"title": "Mia's 7th Birthday Party", "description": "",
            "child": "Mia", "date": TODAY, "gmail_id": "bday-1",
            "source_email_id": "bday-1", "event_id": "ev-bday",
            "source_sender": "evite@evite.com"}
    actions, events = _fold(FOUNDER, events=_events() + [bday])
    titles = [e.get("title") or "" for e in events]
    assert "Mia's 7th Birthday Party" in titles
    # Still exactly one camp card.
    assert sum("First day of camp" in t for t in titles) == 1


def test_guard_camp_sender_row_on_non_firstday_date_is_not_folded():
    # A camp-sender logistics row on a DIFFERENT date with NO first-day anchor
    # must stay standalone (prevents folding random mid-summer camp items).
    other_day = {"title": "Pizza Friday signup form due",
                 "description": "", "child": "Family", "date": "2026-07-17",
                 "gmail_id": "mid-1", "source_email_id": "mid-1",
                 "event_id": "ev-mid", "source_sender": RAMAPO}
    actions, events = _fold(FOUNDER, events=_events() + [other_day])
    assert any(e.get("title") == "Pizza Friday signup form due"
               for e in events)


# ===========================================================================
# Fleet-ramp lever + gate helper
# ===========================================================================

def test_env_var_ramps_a_non_founder(monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    actions, events = _fold(NON_FOUNDER)
    assert len(events) == 1
    assert events[0]["title"] == "First day of camp at Ramapo Country Day Camp"


def test_gate_helper_allowlist_env_and_fail_open(monkeypatch):
    monkeypatch.delenv("CAMP_FIRSTDAY_SENDER_BUCKET", raising=False)
    assert FOUNDER in CAMP_FIRSTDAY_SENDER_BUCKET_ALLOWLIST
    assert _camp_firstday_sender_bucket_enabled(FOUNDER) is True
    assert _camp_firstday_sender_bucket_enabled("ALIXGROSBARD@GMAIL.COM ") is True
    assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is False
    assert _camp_firstday_sender_bucket_enabled(None) is False
    for val in ("1", "true", "yes", "on", "ON"):
        monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", val)
        assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is True
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")
    assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is False
