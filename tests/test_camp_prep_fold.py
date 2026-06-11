"""Regression: tonight's (2026-06-10) production digest exploded Ramapo's
first-day packing list into 6+ near-identical MON, JUN 29 [Lucie] rows.

Display-time fold (same safety class as the party-logistics fold): when >=3
same-day, same-kid action rows share the same source (email / sender) and are
task-shaped camp-prep items (pack/label/wear/send-with patterns), fold into
ONE row with each task as a full-text sub-line carrying its own Edit/Dismiss
links. Distinctive-token guard lesson applies: NEVER folds across different
dates (theme days!) or different kids or different senders.
"""
from logistics_grouping import group_camp_prep, is_camp_prep_task
from digest_sender import DigestSender

# Tonight's six real rows (all MON JUN 29, all Lucie, all from Ramapo).
T1 = "Label ALL of your child's belongings before the first day of camp"
T2 = "Pack 2 towels in a disposable bag for your child's first day of camp"
T3 = "Pack 1 sweatshirt/pants in your child's backpack"
T4 = "Send child to camp on first day wearing a bathing suit under clothes"
T5 = "Send child to camp on first day with 1 pair of pool shoes"
T6 = "Ensure child's backpack (provided by Ramapo) is used for camp"

ALL_SIX = [T1, T2, T3, T4, T5, T6]
GMAIL_ID = "msg-ramapo-packing-1"
SENDER = "Ramapo Country Day Camp <office@ramapocountryday.org>"
DATE = "2026-06-29"


def _shaped(texts=ALL_SIX, date=DATE, kid="Lucie", src=GMAIL_ID):
    return [{"title": t, "date": date, "kid": kid, "source": src} for t in texts]


def test_all_six_are_camp_prep_shaped():
    for t in ALL_SIX:
        assert is_camp_prep_task(t), t


def test_tonights_six_rows_fold_into_one_group():
    groups = group_camp_prep(_shaped())
    assert len(groups) == 1 and len(groups[0]) == 6


def test_fewer_than_three_do_not_fold():
    groups = group_camp_prep(_shaped(texts=[T1, T2]))
    assert all(len(g) == 1 for g in groups)


def test_theme_days_on_different_dates_never_fold():
    items = _shaped(texts=[T1, T2, T4])
    items[1]["date"] = "2026-07-06"        # a different day -> different event
    groups = group_camp_prep(items)
    assert all(len(g) <= 2 for g in groups)


def test_different_kids_never_fold():
    items = _shaped(texts=[T1, T2, T4])
    items[2]["kid"] = "Jack"
    groups = group_camp_prep(items)
    assert all(len(g) <= 2 for g in groups)


def test_different_sources_never_fold():
    items = _shaped(texts=[T1, T2, T4])
    items[2]["source"] = "another-email-id"
    groups = group_camp_prep(items)
    assert all(len(g) <= 2 for g in groups)


def test_non_prep_task_in_same_bucket_stays_its_own_row():
    items = _shaped() + [{"title": "RSVP for Ramapo visiting day",
                          "date": DATE, "kid": "Lucie", "source": GMAIL_ID}]
    groups = group_camp_prep(items)
    folds = [g for g in groups if len(g) > 1]
    assert len(folds) == 1 and len(folds[0]) == 6
    assert any(len(g) == 1 and "RSVP" in g[0]["title"] for g in groups)


def test_undated_rows_never_fold():
    groups = group_camp_prep(_shaped(date=""))
    assert all(len(g) == 1 for g in groups)


# ---- digest_sender wiring ----

def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _actions():
    return [{"task": t, "child": "Lucie", "deadline": DATE,
             "gmail_id": GMAIL_ID, "source_sender": SENDER,
             "_action_id": f"a{i}"} for i, t in enumerate(ALL_SIX)]


def test_fold_camp_prep_produces_one_display_row():
    out = _sender()._v2_fold_camp_prep(_actions())
    assert len(out) == 1
    rep = out[0]
    low = rep["task"].lower()
    assert "prep" in low and "camp" in low
    assert "first day" in low                  # the shared anchor
    assert "Ramapo Country Day Camp" in rep["task"]   # the camp name
    assert "—" not in rep["task"] and "--" not in rep["task"]
    sub_texts = [s["text"] for s in rep["_sublines"]]
    assert sub_texts == ALL_SIX                # full text, input order, none dropped


def test_fold_camp_prep_keeps_kid_and_date():
    out = _sender()._v2_fold_camp_prep(_actions())
    assert out[0]["child"] == "Lucie"
    assert (out[0]["deadline"] or "")[:10] == DATE


def test_folded_row_renders_every_task_text():
    s = _sender()
    out = s._v2_fold_camp_prep(_actions())
    html = s._v2_render_sorted_rows(out, [])
    for t in ALL_SIX:
        # _esc() entity-encodes apostrophes; compare on a distinctive chunk.
        probe = t.split("'")[0].strip()
        assert probe in html, probe


def test_mixed_dates_render_as_separate_rows_not_one_fold():
    acts = _actions()
    acts[3]["deadline"] = "2026-07-06"
    acts[4]["deadline"] = "2026-07-06"
    acts[5]["deadline"] = "2026-07-06"
    out = _sender()._v2_fold_camp_prep(acts)
    assert len(out) == 2                        # one fold per date, no cross-date merge


def test_camp_prep_fold_is_wired_into_bucketing():
    """The live path: parsed_data -> _v2_bucket_items applies the camp fold."""
    s = _sender()
    parsed = {"action_items": _actions(), "events": [],
              "schedule_changes": [], "items_to_bring": []}
    _sc, actions, _tw, _cu = s._v2_bucket_items(parsed)
    prep_rows = [a for a in actions if "prep" in (a.get("task") or "").lower()]
    assert len(prep_rows) == 1
    assert len(prep_rows[0].get("_sublines") or []) == 6
