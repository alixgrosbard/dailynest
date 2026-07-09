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
    def ev(src, sender, title, child="Family"):
        return {"title": title, "description": "", "child": child,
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
        # The parser attributed both kids on the whole-camp packing email
        # (src 19dffc1398) — "Jack,Lucie". The card's pill must become the
        # UNION of its members' kids (FIX A), not the anchor's "Family".
        ev("19dffc1398", None,
           "Prepare first-day camp packing for Jack and Lucie: 2 towels, "
           "2 bathing suits", "Jack,Lucie"),
        ev("19eb251966", RAMAPO,
           "Ensure child's backpack (provided by Ramapo) is used all summer"),
        ev("19e93650cc", RAMAPO, "Ramapo Country Day Camp — Lucie", "Lucie"),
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

def test_gate_off_is_the_old_split_result(monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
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


def test_gate_off_canonical_render_is_a_split(temp_db, monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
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


def test_gate_helper_env_default_on_and_fail_open(monkeypatch):
    # FLEET-DEFAULT-ON as of 2026-06-29. The helper returns True for EVERYONE
    # by default; the env var is now the KILL SWITCH (returns False only on an
    # off-value). The allowlist is retired/reference-only.
    monkeypatch.delenv("CAMP_FIRSTDAY_SENDER_BUCKET", raising=False)
    assert _camp_firstday_sender_bucket_enabled(FOUNDER) is True
    assert _camp_firstday_sender_bucket_enabled("ALIXGROSBARD@GMAIL.COM ") is True
    assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is True
    assert _camp_firstday_sender_bucket_enabled(None) is True
    # Truthy / unrelated values keep it ON (default-on; only off-values flip it).
    for val in ("1", "true", "yes", "on", "ON", "anything"):
        monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", val)
        assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is True
    # The kill switch: any off-value disables it fleet-wide.
    for val in ("0", "false", "no", "off", "OFF"):
        monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", val)
        assert _camp_firstday_sender_bucket_enabled(NON_FOUNDER) is False
        assert _camp_firstday_sender_bucket_enabled(FOUNDER) is False

    # Fail-open to False (the byte-identical pre-fold path) on a thrown lookup.
    import digest_sender as _ds

    class _Boom:
        def get(self, *a, **k):
            raise RuntimeError("env blew up")
    _saved = _ds.os.environ
    try:
        _ds.os.environ = _Boom()
        assert _camp_firstday_sender_bucket_enabled(FOUNDER) is False
    finally:
        _ds.os.environ = _saved


# ===========================================================================
# Affordance regression: a folded DISTINCT dated EVENT sub-line keeps its OWN
# + Calendar (the parent's adds the umbrella first-day row, not the timed bus
# pickup). Red-team-found demotion; this is the blocker for flipping the fold
# fleet-wide. Behavior is keyed on BOTH the per-member marker the camp fold
# sets AND a live gate re-check, so honoree / same-source folds (which share
# _v2_event_subline_affordances, fleet blast radius) are untouched.
# ===========================================================================

def _aff_sender(email, db=None, uid="u-cal"):
    """A bare DigestSender wired only for _v2_*subline_affordances. Fix-It is
    OFF and db is None so Edit/Dismiss drop out — this ISOLATES the new
    + Calendar so an assertion can't be fooled by an Edit/Dismiss link."""
    s = DigestSender.__new__(DigestSender)
    s._cached_user_email = email
    s._fix_it_enabled = False
    s.base_url = "https://dailynest.io"
    s.user_id = uid
    s.db = db
    return s


def _bus_member(marker=True, dated=True):
    """The single most calendar-worthy first-day item: the 8:00 AM bus
    pickup, folded in as an EVENT sub-line under the umbrella first-day card."""
    m = {"event_id": "ev-bus", "child": "Family", "description": "",
         "title": ("Be at 79th St. & Columbus - NW Corner at approximately "
                   "8:00 AM (Bus #13)")}
    if dated:
        m["date"] = "2026-06-29 08:00"
    if marker:
        m["_camp_firstday_cal"] = True
    return m


def test_gate_on_folded_bus_event_subline_gets_own_calendar():
    s = _aff_sender(FOUNDER)
    html = s._v2_event_subline_affordances(_bus_member())
    assert "+ Calendar" in html
    assert "add_to_calendar" in html          # tracked add, not the parent's
    assert "/track?" in html


def test_env_var_ramps_calendar_for_non_founder(monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    s = _aff_sender(NON_FOUNDER)
    assert "+ Calendar" in s._v2_event_subline_affordances(_bus_member())


def test_gate_off_folded_event_subline_has_no_calendar(monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
    # Gate OFF -> byte-identical to the historical Edit/Dismiss-only sub-line.
    s = _aff_sender(NON_FOUNDER)
    html = s._v2_event_subline_affordances(_bus_member())
    assert "+ Calendar" not in html
    assert "add_to_calendar" not in html


def test_marker_required_non_camp_event_subline_unchanged():
    # An honoree / same-source folded event sub-line carries NO camp marker.
    # Even with the gate ON it must NOT gain + Calendar: the MARKER (set only
    # by the camp fold) is the discriminator, so the shared affordance fn's
    # other callers keep their exact current rendering.
    s = _aff_sender(FOUNDER)
    html = s._v2_event_subline_affordances(_bus_member(marker=False))
    assert "+ Calendar" not in html
    assert "add_to_calendar" not in html


def test_undated_camp_event_subline_gets_no_calendar():
    # A marked event sub-line with no usable date/time gets NO button — an add
    # that would resolve to nothing is worse than no add.
    s = _aff_sender(FOUNDER)
    html = s._v2_event_subline_affordances(_bus_member(dated=False))
    assert "+ Calendar" not in html


def test_action_subline_never_gets_calendar():
    # An action sub-line ("Store camp office number ...") routes through the
    # ACTION affordance path, never the event one: no + Calendar even with a
    # stray marker and the gate ON. Belongings/store-number aren't dated events.
    s = _aff_sender(FOUNDER)
    member = {"_action_id": "ac-office", "deadline": TODAY,
              "_camp_firstday_cal": True,
              "task": "Store camp office number 555-867-5309 in your phone"}
    html = s._v2_subline_affordances(member, "action")
    assert "+ Calendar" not in html
    assert "add_to_calendar" not in html


_SUBLINE_BULLET_RE = re.compile(
    r"font-size:14px;line-height:1\.5;color:#5a5a64;margin:5px 0 0 2px;\">"
    r"(.*?)</div>", re.S)


def _subline_bullets(html):
    """Each rendered sub-line bullet's inner HTML (text + its inline links)."""
    return _SUBLINE_BULLET_RE.findall(html)


def test_canonical_render_bus_subline_has_calendar_action_does_not(temp_db):
    # Full wiring through _v2_render_sorted_rows -> the camp fold -> sub-line
    # render: the bus-pickup EVENT sub-line carries + Calendar; the disposable-
    # bag ACTION sub-line does not.
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(temp_db, uid, FOUNDER)
    bullets = _subline_bullets(html)
    bus = [b for b in bullets if "79th St" in b]
    assert bus, "bus-pickup sub-line not rendered"
    assert "+ Calendar" in bus[0]
    bag = [b for b in bullets if "disposable bag" in b]
    assert bag, "disposable-bag action sub-line not rendered"
    assert "+ Calendar" not in bag[0]


# ===========================================================================
# FIX A — the card's kid pill is the UNION of its members' kids (roster
# order), not the elected anchor's tag. The founder's first-day card folds
# rows tagged "Jack,Lucie", "Lucie", and "Family" -> it must render two pills
# (Jack . Lucie), the whole-camp first day, not a single "Family" pill.
# ===========================================================================

def _fold_with_roster(temp_db, email=FOUNDER, kids=("Jack", "Lucie"),
                      events=None, actions=None):
    """Structural fold on a sender whose user has a real roster, so the union
    sorts into roster order (Jack before Lucie)."""
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    for k in kids:
        temp_db.add_child(uid, k)
    s = DigestSender(None, "https://dailynest.io", temp_db, user_id=uid)
    s._cached_user_email = email
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 29, 7, 0))
    return s._v2_fold_camp_firstday_cross_bin(
        list(actions if actions is not None else _actions()),
        list(events if events is not None else _events()),
        email)


def test_fix_a_card_kid_tag_is_union_of_member_kids(temp_db):
    _a, events = _fold_with_roster(temp_db)
    assert len(events) == 1
    # UNION of the members' kids, generics dropped, roster order.
    assert events[0]["child"] == "Jack,Lucie"


def test_fix_a_all_generic_members_keep_family(temp_db):
    # No member names a specific kid -> keep Family (never invent a kid).
    evs = _events()
    for e in evs:
        e["child"] = "Family"
    acts = _actions()
    for a in acts:
        a["child"] = "Family"
    _a, events = _fold_with_roster(temp_db, events=evs, actions=acts)
    assert events[0]["child"] == "Family"


def test_fix_a_union_does_not_invent_offmember_kids(temp_db):
    # The roster has a third kid (Mia) who is on NO folded member. The union
    # is over members only, so the card must NOT gain a Mia pill.
    _a, events = _fold_with_roster(temp_db, kids=("Jack", "Lucie", "Mia"))
    assert events[0]["child"] == "Jack,Lucie"
    assert "Mia" not in events[0]["child"]


def test_fix_a_gate_off_keeps_single_kid_else_family(temp_db, monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
    # Gate OFF: byte-identical to the honoree-fold rule. The lexically-admitted
    # partial card folds >1 specific kid -> "Family" (not a comma union).
    _a, events = _fold_with_roster(temp_db, email=NON_FOUNDER)
    card = [e for e in events
            if e.get("title") == "First day of camp at Ramapo Country Day Camp"]
    assert card and card[0]["child"] == "Family"
    assert "," not in (card[0]["child"] or "")


def test_fix_a_card_renders_two_kid_pills_not_family(temp_db):
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    temp_db.add_child(uid, "Jack")
    temp_db.add_child(uid, "Lucie")
    html = _render_today(temp_db, uid, FOUNDER)
    # The kid-pill span carries other CSS props (e.g. margin-right) between
    # border-radius and the closing '>', so match the pill class loosely rather
    # than pinning the exact property order.
    pills = re.findall(
        r'border-radius:100px;[^"]*">([^<]+)</span>', html)
    assert "Jack" in pills and "Lucie" in pills
    assert "Family" not in pills


# --- The PROD regression guard. The first cut passed a `child`-only fixture
# but prod renders the kid off `child` while store/DB rows carry it in
# `child_name` (child stays 'Family'). This fixture uses the production field
# shape and renders through _v2_render_sorted_rows; it FAILS on the
# `child`-only union and PASSES once the union reads BOTH fields. ----------

def _prod_shape_events():
    """Member event rows with the kid in `child_name` and child='Family' —
    the exact shape a store/DB-loaded camp row arrives in."""
    def ev(src, title, child_name, date=TODAY):
        return {"title": title, "description": "", "child": "Family",
                "child_name": child_name, "date": date,
                "gmail_id": src, "source_email_id": src,
                "event_id": f"pe-{src}-{abs(hash(title)) % 9999}",
                "source_sender": RAMAPO}
    return [
        ev("19e93650cc",
           "Be at 79th St. & Columbus - NW Corner at approximately 8:00 AM",
           "Jack,Lucie", date="2026-06-29 08:00"),
        ev("19dffc1398",
           "Prepare first-day camp packing for Jack and Lucie: 2 towels, "
           "2 bathing suits", "Jack,Lucie"),
        ev("19e93650cc", "Ramapo Country Day Camp — Lucie", "Lucie"),
        ev("19eb251966",
           "Ensure child's backpack (provided by Ramapo) is used all summer",
           "Family"),
    ]


def test_fix_a_prod_field_shape_renders_two_pills(temp_db):
    # Members carry the kid in child_name (child='Family') — the prod shape the
    # first cut missed. Render through the REAL path and assert the card's pill.
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    temp_db.add_child(uid, "Jack")
    temp_db.add_child(uid, "Lucie")
    html = _render_today(temp_db, uid, FOUNDER,
                         events=_prod_shape_events(), actions=[])
    rows = _row_titles(html)
    card = [r for r in rows if "First day of camp" in r]
    assert card, f"no first-day card rendered; rows={rows}"
    # The kid-pill span carries other CSS props (e.g. margin-right) between
    # border-radius and the closing '>', so match the pill class loosely rather
    # than pinning the exact property order.
    pills = re.findall(
        r'border-radius:100px;[^"]*">([^<]+)</span>', html)
    assert "Jack" in pills and "Lucie" in pills, pills
    assert "Family" not in pills, pills


def test_fix_a_union_reads_child_name_field_structural(temp_db):
    # Tight structural guard on the field-read bug: a member whose ONLY kid
    # signal is child_name must still count toward the union.
    _a, events = _fold_with_roster(temp_db, events=_prod_shape_events(),
                                   actions=[])
    card = [e for e in events if "First day of camp" in (e.get("title") or "")]
    assert card
    assert card[0]["child"] == "Jack,Lucie"
    assert card[0]["child_name"] == "Jack,Lucie"


# ===========================================================================
# FIX B — a keyless 'bring' logistics line ("Belongings in a disposable bag")
# that fails is_camp_firstday_prep, sharing a source email with a folded
# camp-prep ACTION ("Label all camp belongings", src 19f050e434) but NO
# camp-sender EVENT on that src, used to leak as a standalone Family row. It
# must absorb into the card instead. Root cause: camp_email_srcs was seeded
# from camp-sender EVENTS only, so an actions-only Ramapo email was invisible
# to _gate_admit.
# ===========================================================================

_LEAK_RAMAPO = "Ramapo Country Day Camp <office@ramapocamp.com>"


def _leak_events():
    def ev(src, sender, title, child="Family"):
        return {"title": title, "description": "", "child": child,
                "date": TODAY, "gmail_id": src, "source_email_id": src,
                "event_id": f"lev-{src}", "source_sender": sender}
    # NONE of these events is from src 19f050e434 (the actions' email).
    return [
        ev("19e93650cc", _LEAK_RAMAPO,
           "Be at 79th St. & Columbus - NW Corner at approximately 8:00 AM"),
        ev("19dffc1398", None,
           "Prepare first-day camp packing for Jack and Lucie: 2 towels, "
           "2 bathing suits", "Jack,Lucie"),
        ev("19e93650cc", _LEAK_RAMAPO, "Ramapo Country Day Camp — Lucie",
           "Lucie"),
    ]


def _leak_actions():
    def ac(task, itype="todo"):
        return {"task": task, "child": "Family", "deadline": TODAY,
                "gmail_id": "19f050e434", "source_email_id": "19f050e434",
                "_action_id": f"lac-{abs(hash(task)) % 9999}",
                "item_type": itype}
    return [
        # Lexically-admitted camp-prep action -> seeds 19f050e434 (FIX B).
        ac("Label all camp belongings (backpack, sunscreen, water bottle) "
           "with first and last names"),
        # The 'bring' line that leaked standalone before FIX B.
        ac("Belongings in a disposable bag (backpack will be provided at camp)",
           "bring"),
    ]


def test_fix_b_disposable_bag_absorbs_not_standalone():
    # Structural: the 'bring' action no longer survives as a top-level row.
    actions, events = _fold(FOUNDER, events=_leak_events(),
                            actions=_leak_actions())
    assert not any("disposable bag" in (a.get("task") or "") for a in actions)
    assert len(events) == 1
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    assert "disposable bag" in sub_texts


def test_fix_b_disposable_bag_renders_once_with_dismiss(temp_db):
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(temp_db, uid, FOUNDER, events=_leak_events(),
                         actions=_leak_actions())
    # Appears exactly ONCE in the rendered digest.
    assert html.count("disposable bag") == 1
    # Not a standalone top-level row.
    rows = _row_titles(html)
    assert not any("disposable bag" in r for r in rows)
    # It's a card sub-line and its Dismiss affordance survived.
    bag = [b for b in _subline_bullets(html) if "disposable bag" in b]
    assert len(bag) == 1
    assert "Dismiss" in bag[0]


def test_fix_b_gate_off_unchanged(temp_db, monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
    # Gate OFF: the keyless 'bring' line is NOT admitted (byte-identical to the
    # historical behavior) — it stays a standalone action, proving FIX B is
    # gate-scoped.
    actions, _events = _fold(NON_FOUNDER, events=_leak_events(),
                             actions=_leak_actions())
    assert any("disposable bag" in (a.get("task") or "") for a in actions)


# ===========================================================================
# GENERALIZATION (2026-06-29): decouple the TRIGGER (structural same-camp
# same-date cluster, >= 3 rows) from the CLAIM ("first day", only when explicit
# text proves it). The wall collapses for families beyond the founder without
# ever asserting a start date we can't know. All under the gate (env-ramped for
# non-founders here); gate-OFF stays byte-identical.
# ===========================================================================

PREP_SEP = ":"   # brand rule: no em-dashes in customer copy; colon separator


def _camp_cluster(sender, titles, date=TODAY, child="Family"):
    """N camp-sender EVENTS on one date with NO first-day text — a structural
    cluster (admitted via camp identity + the >= 3 same-camp-same-date rule,
    never via the lexical prep gate)."""
    out = []
    for i, t in enumerate(titles):
        src = f"{abs(hash((sender, t))) % 10**9:09d}"
        out.append({"title": t, "description": "", "child": child,
                    "date": date, "gmail_id": src, "source_email_id": src,
                    "event_id": f"ev-{src}-{i}", "source_sender": sender})
    return out


RAMAQUOIS = "Camp Ramaquois <info@campramaquois.com>"
SOUTHAMPTON = "Southampton Camp & Club <office@southamptoncampclub.com>"
WOODLANDS = "Woodlands Camp <camp@woodlandscamp.org>"

# Structural logistics titles: NO "first day"/"opening day"; NOT prep-verb
# shaped (so they enter ONLY via the structural cluster anchor, CHANGE A).
GRACE_TITLES = [
    "Complete the camper health form",
    "Submit the camper photo and emergency contact form",
    "Review the parent handbook",
]


def test_grace_shape_structural_cluster_titles_camp_prep_not_first_day(monkeypatch):
    # >= 3 same-camp logistics rows, NO first-day text -> ONE card titled
    # "{Camp} — camp prep" (NOT "First day of camp").
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    evs = _camp_cluster(RAMAQUOIS, GRACE_TITLES)
    actions, events = _fold(NON_FOUNDER, events=evs, actions=[])
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == f"Camp Ramaquois{PREP_SEP} camp prep"
    assert "First day of camp" not in events[0]["title"]
    # Every member folded into the one card.
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    for t in GRACE_TITLES:
        assert t in sub_texts


def test_grace_shape_canonical_render_one_card(temp_db, monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Grace")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(temp_db, uid, NON_FOUNDER,
                         events=_camp_cluster(RAMAQUOIS, GRACE_TITLES),
                         actions=[])
    rows = _row_titles(html)
    assert len(rows) == 1, rows
    assert "Camp Ramaquois" in rows[0]
    assert "camp prep" in rows[0]
    assert "First day of camp" not in rows[0]


def test_josh_shape_explicit_first_day_claims_first_day(monkeypatch):
    # Same cluster WITH an explicit "First Day" event -> "First day of camp
    # at {Camp}".
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    evs = _camp_cluster(RAMAQUOIS, GRACE_TITLES)
    evs.append({"title": "Camp Ramaquois: First Day", "description": "",
                "child": "Family", "date": TODAY, "gmail_id": "rq-fd",
                "source_email_id": "rq-fd", "event_id": "ev-rq-fd",
                "source_sender": RAMAQUOIS})
    actions, events = _fold(NON_FOUNDER, events=evs, actions=[])
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == "First day of camp at Camp Ramaquois"


def test_neha_shape_sender_display_name_over_verb_led_title(monkeypatch):
    # Sender display "Southampton Camp & Club" + a "Contact Southampton Camp
    # office..." title -> the card name is the SENDER DISPLAY (precedence 2),
    # never the verb-led title garble.
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    evs = _camp_cluster(SOUTHAMPTON, [
        "Contact Southampton Camp office to confirm enrollment",
        "Submit the camper medical form",
        "Review the welcome packet",
    ])
    actions, events = _fold(NON_FOUNDER, events=evs, actions=[])
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == \
        f"Southampton Camp & Club{PREP_SEP} camp prep"
    assert "Contact Southampton Camp" not in events[0]["title"]


# ---- carraway over-fold gate: a camp forms-cluster on a date that ALSO holds
# unrelated non-camp rows. The camp folds; the unrelated rows stay separate.
WOODLANDS_TITLES = [
    "Complete the Woodlands enrollment form",
    "Submit the health and immunization form",
    "Return the signed liability waiver",
]


def _unrelated_rows():
    def ev(src, sender, title):
        return {"title": title, "description": "", "child": "Family",
                "date": TODAY, "gmail_id": src, "source_email_id": src,
                "event_id": f"ev-{src}", "source_sender": sender}
    return [
        ev("u-school", "office@fultonschool.org", "Math worksheet due Friday"),
        ev("u-coupon", "deals@sportsmart.com", "20% off summer gear sitewide"),
        ev("u-tennis", "info@tennisclub.com", "Tennis lesson at the club"),
    ]


def test_carraway_shape_camp_folds_unrelated_rows_stay_separate(monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    evs = _camp_cluster(WOODLANDS, WOODLANDS_TITLES) + _unrelated_rows()
    actions, events = _fold(NON_FOUNDER, events=evs, actions=[])
    titles = [e.get("title") or "" for e in events]
    # Woodlands collapsed to ONE camp-prep card.
    card = [t for t in titles if "camp prep" in t]
    assert card == [f"Woodlands Camp{PREP_SEP} camp prep"], titles
    # The 3 unrelated rows are NOT absorbed — each stays a top-level row.
    assert "Math worksheet due Friday" in titles
    assert "20% off summer gear sitewide" in titles
    assert "Tennis lesson at the club" in titles
    assert len(events) == 4, titles


def test_carraway_shape_canonical_render_keeps_unrelated_top_level(
        temp_db, monkeypatch):
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    uid = temp_db.create_user(f"u-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Heather")
    temp_db.update_user(uid, timezone="America/New_York")
    html = _render_today(
        temp_db, uid, NON_FOUNDER,
        events=_camp_cluster(WOODLANDS, WOODLANDS_TITLES) + _unrelated_rows(),
        actions=[])
    rows = _row_titles(html)
    assert any("Woodlands Camp" in r and "camp prep" in r for r in rows), rows
    assert any("Math worksheet" in r for r in rows), rows
    assert any("summer gear" in r for r in rows), rows
    assert any("Tennis lesson" in r for r in rows), rows


def test_earliest_cluster_only_folds_first_date(monkeypatch):
    # A camp with cluster dates on TWO dates folds only the EARLIEST; the later
    # date's rows stay standalone (mid-season daily-update noise is excluded).
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "1")
    early = _camp_cluster(RAMAQUOIS, GRACE_TITLES, date="2026-06-29")
    later = _camp_cluster(RAMAQUOIS, [
        "Confirm the camper transportation choice",
        "Review the week-3 theme day schedule",
        "Submit the optional photo-day order",
    ], date="2026-07-13")
    actions, events = _fold(NON_FOUNDER, events=early + later, actions=[])
    titles = [e.get("title") or "" for e in events]
    # Exactly one folded card (the earliest date).
    assert sum("camp prep" in t for t in titles) == 1, titles
    # The later date's three rows survive standalone.
    assert "Confirm the camper transportation choice" in titles
    assert "Review the week-3 theme day schedule" in titles
    assert "Submit the optional photo-day order" in titles


def test_founder_explicit_first_day_byte_identical_title():
    # The founder's explicit-first-day Ramapo cluster is UNCHANGED by the
    # generalization: still one card titled "First day of camp at Ramapo
    # Country Day Camp" (her explicit-first-day path is the byte-identical
    # contract).
    actions, events = _fold(FOUNDER)
    assert len(events) == 1
    assert events[0]["title"] == "First day of camp at Ramapo Country Day Camp"
    assert actions == []


def test_gate_off_structural_cluster_does_not_fold(monkeypatch):
    # Gate OFF: a purely-structural cluster (no first-day text, not prep-shaped)
    # never enters the fold — the rows scatter exactly as before the
    # generalization. Proves CHANGE A is gate-scoped.
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")   # kill switch
    evs = _camp_cluster(RAMAQUOIS, GRACE_TITLES)
    actions, events = _fold(NON_FOUNDER, events=evs, actions=[])
    titles = sorted(e.get("title") or "" for e in events)
    assert titles == sorted(GRACE_TITLES)


def test_camp_display_name_hardening_units():
    # CHANGE 4 precedence-3 hardening (verb-led rejection + domain subset).
    import logistics_grouping as lg
    # Verb-led candidate is stripped, not kept whole.
    assert lg.camp_display_name("Contact Southampton Camp office") \
        == "Southampton Camp"
    # Domain subset preferred over the longer greedy match.
    assert lg.camp_display_name(
        "Contact Southampton Camp", "Southampton Camp",
        domain="southamptoncampclub.com") == "Southampton Camp"
    # Backward-compatible (no domain): longest still wins.
    assert lg.camp_display_name(
        "Summer camp at Ramapo Country Day Camp") == "Ramapo Country Day Camp"
    # clean_camp_display_name drops a trailing "office".
    assert lg.clean_camp_display_name("Camp Ramaquois office") \
        == "Camp Ramaquois"
    # is_first_day_claim accepts opening day; is_first_day_text does not.
    assert lg.is_first_day_claim("Opening Day at Camp Ramaquois") is True
    assert lg.is_first_day_text("Opening Day at Camp Ramaquois") is False


# ===========================================================================
# JOB 1 (2026-06-29 pm) — TO-DO-HEAVY CAMP FOLD (grace/josh). The structural
# cluster trigger counted only EVENT rows with a camp SENDER. grace's & josh's
# Camp Ramaquois logistics are TO-DOs (no source_sender -> _camp_sender_key is
# None), so they never reached the >= 3 trigger and the wall persisted. The fix
# counts a to-do toward a camp's same-date cluster when it DEMONSTRABLY belongs:
# (a) its source email is a camp email, OR (b) its text carries the camp's
# distinctive token. Over-fold guard: a to-do matching no camp is NEVER counted.
# All under the default-ON gate; gate-OFF stays byte-identical.
# ===========================================================================

# Camp-named to-dos with NO source_sender — grace's & josh's Ramaquois wall.
# The camp name in each task is the only camp signal (JOB 1 criterion (b)).
RAMAQUOIS_TODO_TASKS = [
    "Complete the Camp Ramaquois camper health form",
    "Submit the Camp Ramaquois photo and emergency contact form",
    "Review the Camp Ramaquois parent handbook",
]


def _camp_action_cluster(tasks, date=TODAY, child="Family", srcs=None):
    """N to-do ACTIONS (no source_sender) on one date. Each gets its own source
    email unless `srcs` pins one (used to exercise criterion (a))."""
    out = []
    for i, t in enumerate(tasks):
        src = (srcs[i] if srcs else
               f"{abs(hash((child, t))) % 10**9:09d}")
        out.append({"task": t, "child": child, "deadline": date,
                    "gmail_id": src, "source_email_id": src,
                    "_action_id": f"ac-{src}-{i}", "item_type": "todo"})
    return out


def _todo(task, src, child="Family", date=TODAY):
    return {"task": task, "child": child, "deadline": date, "gmail_id": src,
            "source_email_id": src, "_action_id": src, "item_type": "todo"}


def test_job1_grace_actions_only_folds_to_one_card():
    # >= 3 Camp Ramaquois to-dos, no source_sender, NO event rows, default gate
    # ON -> ONE "Camp Ramaquois: camp prep" card with the to-dos as sub-lines.
    actions, events = _fold(NON_FOUNDER, events=[],
                            actions=_camp_action_cluster(RAMAQUOIS_TODO_TASKS))
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == f"Camp Ramaquois{PREP_SEP} camp prep"
    assert actions == []
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    for t in RAMAQUOIS_TODO_TASKS:
        assert t in sub_texts, t


def test_job1_mixed_event_and_actions_one_card():
    # A camp-sender EVENT + to-dos that belong via BOTH paths: (a) one shares the
    # camp event's source email (no camp name in its text), (b) two name the camp
    # -> ONE card; all three to-dos fold in.
    ev_src = "rq-evt-1"
    evs = [{"title": "Camp Ramaquois 2026 welcome", "description": "",
            "child": "Family", "date": TODAY, "gmail_id": ev_src,
            "source_email_id": ev_src, "event_id": "ev-rq-1",
            "source_sender": RAMAQUOIS}]
    acts = [
        _todo("Bring the completed forms on the first morning", ev_src),   # (a)
        _todo("Submit the Camp Ramaquois camper health form", "rq-act-2"),  # (b)
        _todo("Review the Camp Ramaquois parent handbook", "rq-act-3"),     # (b)
    ]
    actions, events = _fold(NON_FOUNDER, events=evs, actions=acts)
    assert len(events) == 1, [e.get("title") for e in events]
    assert actions == []
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    assert "Bring the completed forms" in sub_texts                     # (a)
    assert "Submit the Camp Ramaquois camper health form" in sub_texts  # (b)
    assert "Review the Camp Ramaquois parent handbook" in sub_texts     # (b)


def test_job1_carraway_actions_unrelated_stay_separate():
    # carraway over-fold gate, ACTIONS edition: 3 Ramaquois to-dos fold; 3
    # unrelated to-dos (school worksheet / retail coupon / tennis) match no camp
    # token and share no camp email -> they stay separate top-level rows and are
    # NOT absorbed into the card.
    camp_acts = _camp_action_cluster([
        "Complete the Camp Ramaquois camper health form",
        "Submit the Camp Ramaquois photo and emergency contact form",
        "Return the Camp Ramaquois signed liability waiver",
    ])
    unrelated = [
        _todo("Finish the math worksheet due Friday", "ua-school"),
        _todo("Use the 20% off summer gear coupon", "ua-coupon"),
        _todo("Pack the tennis racket for the club lesson", "ua-tennis"),
    ]
    actions, events = _fold(NON_FOUNDER, events=[],
                            actions=camp_acts + unrelated)
    # Ramaquois collapsed to ONE card.
    assert len(events) == 1, [e.get("title") for e in events]
    assert events[0]["title"] == f"Camp Ramaquois{PREP_SEP} camp prep"
    # The 3 unrelated to-dos are NOT absorbed — each stays a top-level action.
    assert sorted(a.get("task") or "" for a in actions) == \
        sorted(u["task"] for u in unrelated)
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    for u in unrelated:
        assert u["task"] not in sub_texts, u["task"]


def test_job1_action_no_camp_match_never_folds():
    # A to-do that mentions NO camp and shares no camp email is never folded,
    # even next to a folding Ramaquois cluster.
    camp_acts = _camp_action_cluster(RAMAQUOIS_TODO_TASKS)
    stray = _todo("Renew the library books", "stray-1")
    actions, events = _fold(NON_FOUNDER, events=[],
                            actions=camp_acts + [stray])
    assert len(events) == 1, [e.get("title") for e in events]
    assert any("Renew the library books" in (a.get("task") or "")
               for a in actions)
    sub_texts = " || ".join(
        (s.get("text") or "") for s in (events[0].get("_sublines") or []))
    assert "library books" not in sub_texts


def test_job1_gate_off_actions_only_does_not_fold(monkeypatch):
    # Gate OFF (kill switch): the to-do-only camp wall never enters the fold —
    # the rows scatter exactly as before, proving JOB 1 is gate-scoped.
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")
    actions, events = _fold(NON_FOUNDER, events=[],
                            actions=_camp_action_cluster(RAMAQUOIS_TODO_TASKS))
    assert events == []
    assert sorted(a.get("task") or "" for a in actions) == \
        sorted(RAMAQUOIS_TODO_TASKS)
