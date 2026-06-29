"""Part 2 — reversible retroactive cleanup added to /admin/reattribute, gated on
the EXISTING SHARED_CAMP_FANOUT flag.

Two stored-data corrections over a user's pending_events:
  (a) shared-camp fan-out: a stored whole-camp camp event ('Water Day') from a
      camp 2+ registered kids attend gets ALL attending kids comma-joined.
  (b) ±1-day same-theme-day de-dup: the SAME camp theme day stored on two dates
      within 1 calendar day -> keep the EARLIEST start_time, union the kids,
      DISMISS (reversible dismissed_at) the later duplicate.

Anchored on the founder's real Camp Ramapo bug: Jack + Lucie both attend; a bad
June-10 re-scan fabricated a 'Jul 16 Water Day' alongside the real 'Jul 15'.
"""
import sqlite3

RAMAPO_SENDER = "Ramapo Country Day Camp <office@ramapocamp.com>"


def _seed(db):
    """A user with Lucie + Jack both at Camp Ramapo, plus stored camp events:
      - Jul 15 'Water Day (Week 3)' tagged only Lucie (real, whole-camp)
      - Jul 16 'Water Day (Week 3)' tagged only Jack (fabricated dup, +1 day)
      - Jul 20 "Lucie's group leader meeting" tagged Lucie (kid-named, untouched)
    Returns (user_id, {label: event_id}).
    """
    user_id = db.create_user("alixgrosbard@gmail.com", "g-1", "Alix")
    db.add_child(user_id, "Lucie", camp="Camp Ramapo")
    db.add_child(user_id, "Jack", camp="Camp Ramapo")

    ids = {
        "water_jul15": "ev-water-15",
        "water_jul16": "ev-water-16",
        "kid_named": "ev-lucie-leader",
    }
    rows = [
        (ids["water_jul15"], "Water Day (Week 3)", "2026-07-15 10:00:00", "Lucie"),
        (ids["water_jul16"], "Water Day (Week 3)", "2026-07-16 10:00:00", "Jack"),
        (ids["kid_named"], "Lucie's group leader meeting",
         "2026-07-20 09:00:00", "Lucie"),
    ]
    with db._connection() as conn:
        cur = conn.cursor()
        for eid, title, start, kid in rows:
            cur.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, child_name,
                    source_sender, source_subject, activity_type, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'camp', CURRENT_TIMESTAMP)""",
                (eid, user_id, title, start, kid, RAMAPO_SENDER, title),
            )
        conn.commit()
    return user_id, ids


def _kid_of(db, event_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT child_name, dismissed_at FROM pending_events WHERE event_id = ?",
            (event_id,),
        )
        r = cur.fetchone()
        return (r["child_name"], r["dismissed_at"]) if r else (None, None)


def test_requires_admin_key(client, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    resp = client.get("/admin/reattribute?key=wrong&user=a@e.com&dry=1")
    assert resp.status_code == 404


def test_flag_off_skips_camp_corrections(client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    monkeypatch.delenv("SHARED_CAMP_FANOUT", raising=False)
    _seed(temp_db)
    resp = client.get(
        "/admin/reattribute?key=secret&user=alixgrosbard@gmail.com&dry=1")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["summary"]["shared_camp_corrections_enabled"] is False
    assert data["summary"]["camp_fanout_found"] == 0
    assert data["summary"]["camp_dedup_found"] == 0


def test_dry_run_finds_changes_but_mutates_nothing(client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    monkeypatch.setenv("SHARED_CAMP_FANOUT", "on")
    user_id, ids = _seed(temp_db)

    resp = client.get(
        "/admin/reattribute?key=secret&user=alixgrosbard@gmail.com&dry=1")
    data = resp.get_json()
    assert resp.status_code == 200
    s = data["summary"]
    assert s["shared_camp_corrections_enabled"] is True
    # Both Water Day rows are single-kid whole-camp -> fan-out found for each.
    assert s["camp_fanout_found"] >= 1
    # Jul 16 is +1 day from Jul 15 with same normalized title -> one fold.
    assert s["camp_dedup_found"] == 1
    # Nothing applied on a dry run.
    assert s["camp_child_names_updated"] == 0
    assert s["camp_duplicates_dismissed"] == 0

    # The de-dup row reads keeper=Jul15, dismiss=Jul16, union Lucie+Jack.
    dd = data["camp_dedup_sample"][0]
    assert dd["keeper_event_id"] == ids["water_jul15"]
    assert dd["dismiss_event_id"] == ids["water_jul16"]
    assert dd["keeper_date"] == "2026-07-15"
    assert dd["dismiss_date"] == "2026-07-16"
    assert set(dd["keeper_kid_after"].split(",")) == {"Lucie", "Jack"}

    # DB untouched.
    assert _kid_of(temp_db, ids["water_jul15"]) == ("Lucie", None)
    assert _kid_of(temp_db, ids["water_jul16"]) == ("Jack", None)
    assert _kid_of(temp_db, ids["kid_named"]) == ("Lucie", None)


def test_execute_fans_out_dedups_and_dismisses(client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    monkeypatch.setenv("SHARED_CAMP_FANOUT", "on")
    user_id, ids = _seed(temp_db)

    resp = client.get(
        "/admin/reattribute?key=secret&user=alixgrosbard@gmail.com&execute=1")
    data = resp.get_json()
    assert resp.status_code == 200
    s = data["summary"]
    assert s["camp_duplicates_dismissed"] == 1
    assert s["camp_child_names_updated"] >= 1

    # Jul 15 keeper: now both kids, NOT dismissed.
    kid15, dis15 = _kid_of(temp_db, ids["water_jul15"])
    assert set(kid15.split(",")) == {"Lucie", "Jack"}
    assert dis15 is None

    # Jul 16 fabricated dup: reversibly dismissed (dismissed_at set, not deleted).
    kid16, dis16 = _kid_of(temp_db, ids["water_jul16"])
    assert dis16 is not None  # soft-dismiss, row still present

    # Kid-named row is authoritative -> never fanned, never dismissed.
    assert _kid_of(temp_db, ids["kid_named"]) == ("Lucie", None)


def test_execute_is_reversible_via_undismiss(client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    monkeypatch.setenv("SHARED_CAMP_FANOUT", "on")
    user_id, ids = _seed(temp_db)
    client.get(
        "/admin/reattribute?key=secret&user=alixgrosbard@gmail.com&execute=1")
    # The dismiss used the standard CRUD, so undismiss restores it.
    assert temp_db.undismiss_event(user_id, ids["water_jul16"]) is True
    _, dis16 = _kid_of(temp_db, ids["water_jul16"])
    assert dis16 is None


# ---- CRITICAL: two different camps must NOT cross-dismiss --------------------
# Real fleet shape (user 0ddd62f8): Oliver@Mohawk + Cody@Rodeph Sholom Camp.
# Both camps can run a "Water Day" within a day of each other. The group key
# includes camp identity (sender domain), so neither row is dismissed and no
# wrong-sibling union happens.

def _seed_two_camps(db):
    user_id = db.create_user("multi@example.com", "g-2", "Multi")
    db.add_child(user_id, "Oliver", camp="Mohawk")
    db.add_child(user_id, "Cody", camp="Rodeph Sholom Camp")
    rows = [
        # Same normalized title "water day", 1 day apart, DIFFERENT camps.
        ("ev-mohawk-15", "Water Day", "2026-07-15 10:00:00", "Oliver",
         "Camp Mohawk <office@campmohawk.com>"),
        ("ev-rodeph-16", "Water Day", "2026-07-16 10:00:00", "Cody",
         "Rodeph Sholom Camp <camp@rodephsholomcamp.org>"),
    ]
    with db._connection() as conn:
        cur = conn.cursor()
        for eid, title, start, kid, sender in rows:
            cur.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, child_name,
                    source_sender, source_subject, activity_type, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'camp', CURRENT_TIMESTAMP)""",
                (eid, user_id, title, start, kid, sender, title),
            )
        conn.commit()
    return user_id, [r[0] for r in rows]


def test_different_camps_same_title_one_day_apart_both_survive(
        client, temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "secret")
    monkeypatch.setenv("SHARED_CAMP_FANOUT", "on")
    user_id, (mohawk_id, rodeph_id) = _seed_two_camps(temp_db)

    resp = client.get(
        "/admin/reattribute?key=secret&user=multi@example.com&execute=1")
    data = resp.get_json()
    assert resp.status_code == 200
    # No cross-camp fold: nothing dismissed.
    assert data["summary"]["camp_dedup_found"] == 0
    assert data["summary"]["camp_duplicates_dismissed"] == 0

    # Both rows still active, neither sibling unioned onto the other.
    kid_m, dis_m = _kid_of(temp_db, mohawk_id)
    kid_r, dis_r = _kid_of(temp_db, rodeph_id)
    assert dis_m is None and dis_r is None
    assert kid_m == "Oliver"
    assert kid_r == "Cody"
