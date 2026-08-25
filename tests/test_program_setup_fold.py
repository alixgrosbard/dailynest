"""PROGRAM_SETUP_FOLD_ENABLED (default OFF) — founder ask 2026-08-14:
"package related information together."

One digest listed essentially the same TeamSideline instruction three times
("Download the TeamSideline app", "Sign in using the registration email",
"Use TeamSideline for team communication") as three separate to-do rows.
The fold packages them into ONE card ("Nash's TeamSideline setup") with each
step as a full-text sub-line keeping its own signed affordances.

The founder's combine rule is the trigger, verbatim: same child + same
program + same deadline. Separate events remain separate. Program identity
must be provable: a shared CamelCase product token in every member title
(Trigger A), or the same source email for steps with no deadline (Trigger B).
"""
import os

from logistics_grouping import (group_program_steps, is_program_step,
                                program_tokens)
from digest_sender import DigestSender

S1 = "Download the TeamSideline app"
S2 = "Sign in to TeamSideline using the registration email"
S3 = "Use TeamSideline for team communication"
TRIO = [S1, S2, S3]


def _shaped(texts=TRIO, date="", kid="Nash", src="msg-bluejays-1"):
    return [{"title": t, "date": date, "kid": kid, "source": src}
            for t in texts]


def _folds(groups):
    return [g for g in groups if len(g["items"]) > 1]


# ---- helpers ----------------------------------------------------------------

def test_trio_is_step_shaped():
    for t in TRIO:
        assert is_program_step(t), t


def test_named_events_are_not_step_shaped():
    assert not is_program_step("Blue Jays T-ball Championship Game")
    assert not is_program_step("Spring Concert at Gray Middle School")


def test_program_tokens_extracts_camelcase_brands():
    assert program_tokens(S1) == {"teamsideline": "TeamSideline"}
    assert "classdojo" in program_tokens("Create your ClassDojo account")


def test_surname_camelcase_is_never_a_program():
    assert program_tokens("Register McKenna for soccer") == {}
    assert program_tokens("Pay MacAllister's dance fee") == {}


# ---- group_program_steps: Trigger A (shared program token) ------------------

def test_teamsideline_trio_folds_into_one_group():
    groups = group_program_steps(_shaped())
    folds = _folds(groups)
    assert len(folds) == 1
    assert len(folds[0]["items"]) == 3
    assert folds[0]["program"] == "TeamSideline"


def test_token_fold_works_across_different_source_emails():
    items = _shaped()
    for i, it in enumerate(items):
        it["source"] = f"msg-{i}"
    folds = _folds(group_program_steps(items))
    assert len(folds) == 1 and len(folds[0]["items"]) == 3


def test_different_kids_never_fold():
    items = _shaped()
    items[2]["kid"] = "Emmy"
    assert _folds(group_program_steps(items)) == [] or all(
        len(g["items"]) == 2 for g in _folds(group_program_steps(items)))
    # The two Nash steps may still fold; the Emmy step never joins them.
    for g in _folds(group_program_steps(items)):
        kids = {(m.get("kid") or "").lower() for m in g["items"]}
        assert len(kids) == 1


def test_different_deadline_days_never_fold():
    items = _shaped(date="2026-08-20")
    items[2]["date"] = "2026-08-27"
    for g in _folds(group_program_steps(items)):
        days = {(m.get("date") or "")[:10] for m in g["items"]}
        assert len(days) == 1


def test_dated_and_undated_never_fold_together():
    items = _shaped()
    items[0]["date"] = "2026-08-20"
    for g in _folds(group_program_steps(items)):
        assert len({(m.get("date") or "")[:10] for m in g["items"]}) == 1


def test_two_real_events_naming_a_platform_stay_separate():
    items = _shaped(texts=["TeamSideline Photo Day at Field 3",
                           "TeamSideline End-of-Season Party"])
    assert _folds(group_program_steps(items)) == []


def test_mckenna_steps_never_mint_a_program_card():
    items = _shaped(texts=["Register McKenna for soccer",
                           "Pay McKenna's dance fee"],
                    kid="McKenna", src="")
    assert _folds(group_program_steps(items)) == []


def test_single_step_stays_a_singleton():
    groups = group_program_steps(_shaped(texts=[S1]))
    assert len(groups) == 1 and len(groups[0]["items"]) == 1


# ---- group_program_steps: Trigger B (same source email, undated) ------------

def test_undated_same_source_steps_fold_without_a_brand_token():
    items = _shaped(texts=["Complete the medical form",
                           "Upload the immunization record",
                           "Sign the photo release"])
    folds = _folds(group_program_steps(items))
    assert len(folds) == 1 and len(folds[0]["items"]) == 3
    assert folds[0]["program"] == ""


def test_dated_same_source_steps_are_not_trigger_b():
    # Dated same-source piles belong to the existing same-source-day fold.
    items = _shaped(texts=["Complete the medical form",
                           "Upload the immunization record"],
                    date="2026-08-20")
    assert _folds(group_program_steps(items)) == []


def test_sourceless_undated_steps_never_fold():
    items = _shaped(texts=["Complete the medical form",
                           "Upload the immunization record"], src="")
    assert _folds(group_program_steps(items)) == []


# ---- digest_sender wiring ----------------------------------------------------

SENDER = "Blue Jays T-ball <coach@bluejaystball.org>"


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _actions(texts=TRIO, kid="Nash", deadline="", src="msg-bluejays-1"):
    return [{"task": t, "child": kid, "deadline": deadline,
             "gmail_id": src, "source_sender": SENDER,
             "_action_id": f"a{i}"} for i, t in enumerate(texts)]


def test_flag_off_is_byte_identical(monkeypatch):
    monkeypatch.delenv("PROGRAM_SETUP_FOLD_ENABLED", raising=False)
    acts = _actions()
    assert _sender()._v2_fold_program_steps(acts) is acts


def test_kill_switch_wins_even_when_enabled(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    acts = _actions()
    assert _sender()._v2_fold_program_steps(acts) is acts


def test_fold_produces_one_card_with_possessive_title(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    monkeypatch.delenv("LOGISTICS_FOLD_DISABLED", raising=False)
    out = _sender()._v2_fold_program_steps(_actions())
    assert len(out) == 1
    rep = out[0]
    assert rep["task"] == "Nash's TeamSideline setup"
    assert rep["child"] == "Nash"
    sub_texts = [s["text"] for s in rep["_sublines"]]
    assert sub_texts == TRIO           # full text, input order, none dropped
    # Every sub-line keeps its member action (signed affordances survive).
    assert all(s.get("action") for s in rep["_sublines"])


def test_s_ending_kid_gets_bare_apostrophe(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    out = _sender()._v2_fold_program_steps(_actions(kid="James"))
    assert out[0]["task"] == "James' TeamSideline setup"


def test_generic_kid_gets_program_only_title(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    out = _sender()._v2_fold_program_steps(_actions(kid="Family"))
    assert out[0]["task"] == "TeamSideline setup"


def test_trigger_b_card_is_labeled_from_the_org(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    out = _sender()._v2_fold_program_steps(
        _actions(texts=["Complete the medical form",
                        "Upload the immunization record",
                        "Sign the photo release"]))
    assert len(out) == 1
    task = out[0]["task"]
    assert "Setup steps" not in task
    assert "medical form" in task.lower()
    assert len(out[0]["_sublines"]) == 3


def test_trigger_b_jordan_swim_form_is_the_headline(monkeypatch):
    """Live 2026-08-25: Mason's swim form sat under Setup steps."""
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    out = _sender()._v2_fold_program_steps(_actions(
        texts=["Complete and submit the swim lesson registration form",
               "Complete student enrollment form via parent portal"],
        kid="Mason"))
    task = out[0]["task"]
    assert "Setup steps" not in task
    assert "swim" in task.lower()
    assert len(out[0]["_sublines"]) == 2
    promoted = _sender()._v2_promote_blob_action_titles(out)
    assert "Setup steps" not in promoted[0]["task"]
    assert "swim" in promoted[0]["task"].lower()


def test_trigger_b_samantha_health_packet_is_the_headline(monkeypatch):
    """Live 2026-08-25: Benny's Dalton packet sat under Setup steps."""
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    out = _sender()._v2_fold_program_steps(_actions(
        texts=["Complete Benjamin Rappaport's August Schools Health Packet "
               "(2026-27) for Dalton School",
               "Complete child(ren)'s August Schools Health Packet",
               "Upload physician-signed forms to August Schools annually"],
        kid="Benny"))
    task = out[0]["task"]
    assert "Setup steps" not in task
    assert "health packet" in task.lower() or "dalton" in task.lower()
    assert len(out[0]["_sublines"]) == 3


def test_earlier_fold_parents_are_exempt(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    acts = _actions()
    acts[0]["_sublines"] = [{"text": "already folded", "action": {}}]
    out = _sender()._v2_fold_program_steps(acts)
    # The parent passes through untouched; the other two may fold together.
    assert any(a.get("_sublines") and a["_sublines"][0]["text"]
               == "already folded" for a in out)


def test_fold_is_wired_into_bucketing(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    s = _sender()
    parsed = {"action_items": _actions(), "events": [],
              "schedule_changes": [], "items_to_bring": []}
    _sc, actions, _tw, _cu = s._v2_bucket_items(parsed)
    cards = [a for a in actions
             if (a.get("task") or "") == "Nash's TeamSideline setup"]
    assert len(cards) == 1
    assert len(cards[0].get("_sublines") or []) == 3


def test_folded_row_renders_every_step(monkeypatch):
    monkeypatch.setenv("PROGRAM_SETUP_FOLD_ENABLED", "1")
    s = _sender()
    out = s._v2_fold_program_steps(_actions())
    html = s._v2_render_sorted_rows(out, [])
    for t in TRIO:
        assert t.split("'")[0].strip() in html, t
