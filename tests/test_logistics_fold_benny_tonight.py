"""Regression: tonight's (2026-06-10) PRODUCTION digest showed Benny's-party
logistics as THREE loose rows in Tomorrow — the exact class the honoree fold
was built for. Two verified defeaters in the live wiring:

  1. The middle row ("Note: siblings cannot be accommodated at the party ...")
     never names the honoree, so event_key() returns None and it could never
     bucket. Fix: keyless logistics from the SAME source email that reference
     the event generically ("the party", "birthday", ...) absorb into the
     unique honoree bucket from that email.
  2. Curly apostrophes (U+2019, "Benny’s") defeat the ASCII-only
     possessive regex, so NONE of the rows got a key and nothing folded at
     all. Fix: normalize quotes before matching.

Plus: mixed Family+Jack attribution must prefer the specific kid on the folded
row, and the headline must come from an honoree-NAMED member (not blindly
members[0]). Never drops any text — every member becomes a sub-line.
"""
import datetime as _dt

from logistics_grouping import group_logistics, event_key
from digest_sender import DigestSender

# Tonight's three real rows (same invite email, same party date).
ROW_KNICKS = ("Have child wear Knicks gear to Benny's birthday party "
              "(special request from the birthday boy)")
ROW_SIBLINGS = ("Note: siblings cannot be accommodated at the party due to "
                "class size constraints — do not bring siblings")
ROW_DROPOFF = ("Decide whether to use drop-off option at Benny's birthday "
               "party (drop off is optional)")

GMAIL_ID = "msg-benny-invite-1"
PARTY_DATE = "2026-06-11"


def _items(curly=False):
    def t(s):
        return s.replace("Benny's", "Benny’s") if curly else s
    return [
        {"title": t(ROW_KNICKS), "source_email_id": GMAIL_ID, "date": PARTY_DATE},
        {"title": t(ROW_SIBLINGS), "source_email_id": GMAIL_ID, "date": PARTY_DATE},
        {"title": t(ROW_DROPOFF), "source_email_id": GMAIL_ID, "date": PARTY_DATE},
    ]


def test_tonights_three_rows_fold_into_one_group():
    groups = group_logistics(_items())
    assert len(groups) == 1, f"expected ONE fold, got {len(groups)} groups"
    assert len(groups[0]) == 3


def test_curly_apostrophe_does_not_defeat_the_honoree_key():
    assert event_key("Wear Knicks gear to Benny’s birthday party") == "benny"
    groups = group_logistics(_items(curly=True))
    assert len(groups) == 1 and len(groups[0]) == 3


def test_html_entity_apostrophe_does_not_defeat_the_honoree_key():
    # Same defeat class as the curly quote: stored rows sometimes carry the
    # source email's HTML entities verbatim ("Benny&#x27;s").
    assert event_key("Wear Knicks gear to Benny&#x27;s birthday party") == "benny"
    assert event_key("Wear Knicks gear to Benny&rsquo;s birthday party") == "benny"


def test_keyless_row_from_a_DIFFERENT_email_is_not_absorbed():
    items = _items()
    items[1]["source_email_id"] = "some-other-email"
    groups = group_logistics(items)
    folds = [g for g in groups if len(g) > 1]
    assert len(folds) == 1 and len(folds[0]) == 2          # knicks + dropoff
    assert any(len(g) == 1 and "siblings" in g[0]["title"] for g in groups)


def test_keyless_row_without_event_reference_is_not_absorbed():
    # Same email, but an unrelated to-do (no party/birthday mention) must NOT
    # be folded under Benny's party.
    items = _items()
    items[1] = {"title": "Sign the field trip permission form",
                "source_email_id": GMAIL_ID, "date": PARTY_DATE}
    groups = group_logistics(items)
    assert any(len(g) == 1 and "field trip" in g[0]["title"] for g in groups)


def test_ambiguous_two_honorees_in_one_email_leaves_keyless_row_loose():
    items = [
        {"title": "Bring a gift to Mia's birthday party", "source_email_id": "e9", "date": None},
        {"title": "Bring a gift to Charlie's birthday party", "source_email_id": "e9", "date": None},
        {"title": "Note: siblings cannot be accommodated at the party",
         "source_email_id": "e9", "date": None},
    ]
    groups = group_logistics(items)
    assert all(len(g) == 1 for g in groups)


# ---- the live digest_sender wiring ----

def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _actions(curly=False):
    def t(s):
        return s.replace("Benny's", "Benny’s") if curly else s
    return [
        {"task": t(ROW_KNICKS), "child": "Family", "deadline": PARTY_DATE,
         "gmail_id": GMAIL_ID, "_action_id": "a1"},
        {"task": t(ROW_SIBLINGS), "child": "Family", "deadline": PARTY_DATE,
         "gmail_id": GMAIL_ID, "_action_id": "a2"},
        {"task": t(ROW_DROPOFF), "child": "Jack", "deadline": PARTY_DATE,
         "gmail_id": GMAIL_ID, "_action_id": "a3"},
    ]


def test_fold_logistics_produces_one_display_row():
    out = _sender()._v2_fold_logistics(_actions())
    assert len(out) == 1
    rep = out[0]
    assert "Benny's birthday party" in rep["task"]
    sub_texts = " | ".join(
        (s["text"] if isinstance(s, dict) else s) for s in rep["_sublines"])
    assert "Knicks gear" in sub_texts
    assert "siblings" in sub_texts
    assert "drop-off" in sub_texts or "drop off" in sub_texts


def test_fold_prefers_the_specific_kid_over_family():
    out = _sender()._v2_fold_logistics(_actions())
    assert out[0]["child"] == "Jack"


def test_fold_headline_comes_from_an_honoree_named_member_even_if_keyless_is_first():
    acts = _actions()
    acts.insert(0, acts.pop(1))          # keyless "Note: siblings..." first
    out = _sender()._v2_fold_logistics(acts)
    assert len(out) == 1
    assert "Benny" in out[0]["task"]


def test_folded_row_renders_every_text_and_no_member_is_dropped():
    s = _sender()
    out = s._v2_fold_logistics(_actions())
    html = s._v2_render_sorted_rows(out, [])
    assert "Knicks gear" in html
    assert "siblings" in html
    assert "drop off is optional" in html or "drop-off" in html


def test_two_distinct_kids_union_pill():
    """Two distinct kids on the folded rows -> the UNION pill (both kids), never
    a Family fallback that drops a real co-attendee (2026-07-09 fix). First-seen
    order on a bare sender with no roster: Lucie (a1) before Jack (a3)."""
    acts = _actions()
    acts[0]["child"] = "Lucie"           # Lucie + Family + Jack -> union pill
    out = _sender()._v2_fold_logistics(acts)
    assert len(out) == 1
    assert out[0]["child"] == "Lucie,Jack"
