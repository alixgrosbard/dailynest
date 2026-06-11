"""Fix 2 (2026-06-11 QA, beckykatzdavis): garbage action row — no title or a
mid-sentence fragment with a raw payment link, no kid, no event context.

Real finding: a Today row showing only a Stripe payment link and instructions
starting mid-sentence, with no kid pill context and no event linkage. A row
like that is parser shrapnel (a leftover fragment of a larger instruction),
and rendering it raw is worse than routing it to the recoverable Hidden box.

The gate: ``_v2_render_sanity_filter`` runs at the top of
``_v2_render_sorted_rows`` (the single chokepoint every digest action row
flows through; the /digest/hidden recovery page calls ``_v2_render_action_row``
directly and is deliberately NOT gated, so recovery still renders the row).
A row is routed to the Hidden mechanism when:

  * its DISPLAY title is empty after the render strips, OR
  * it starts lowercase mid-sentence AND contains a bare URL AND has no
    specific kid AND no event linkage (all four required — conservative).

NEVER a silent drop: the row is marked hidden in the DB
(``mark_action_hidden``, ``hidden_reason='render_sanity'``) so it shows in the
Hidden footer count and the /digest/hidden one-tap-recovery page; when the DB
mark isn't possible (no db / no id) it's folded into ``self._qc_hidden``,
which the Hidden footer already renders. Greppable ``[render-sanity]`` log.
"""

import datetime

import pytz

from digest_sender import DigestSender


NY = pytz.timezone("America/New_York")

STRIPE_FRAGMENT = ("use the Stripe payment link to complete your enrollment "
                   "payment https://pay.stripe.com/abc123XYZ before the link "
                   "expires")


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
    return s


class _StubDB:
    def __init__(self):
        self.hidden_calls = []

    def mark_action_hidden(self, user_id, item_id, reason):
        self.hidden_calls.append((user_id, item_id, reason))
        return True

    def get_item_assignment(self, *a, **k):
        return None


# ---- the predicate -----------------------------------------------------------

def test_stripe_fragment_shape_flagged():
    s = _sender()
    a = {"task": STRIPE_FRAGMENT, "child": "", "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == "orphan_link_fragment"


def test_empty_display_title_flagged():
    s = _sender()
    a = {"task": "   ", "child": "", "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == "empty_title"


def test_normal_terse_task_not_touched():
    s = _sender()
    a = {"task": "Bring snacks", "child": "", "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == ""


def test_url_with_proper_sentence_and_kid_not_touched():
    # Conservative: a real task that happens to carry a URL keeps rendering.
    s = _sender()
    a = {"task": "Pay the camp deposit at https://pay.stripe.com/xyz",
         "child": "Benny", "deadline": "2026-06-12"}
    assert s._v2_action_render_sanity_reason(a) == ""


def test_lowercase_url_fragment_with_kid_not_touched():
    # A kid attribution is context — only orphan fragments get hidden.
    s = _sender()
    a = {"task": STRIPE_FRAGMENT, "child": "Benny", "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == ""


def test_lowercase_url_fragment_with_event_link_not_touched():
    s = _sender()
    a = {"task": STRIPE_FRAGMENT, "child": "",
         "related_event_title": "Summer Camp Enrollment",
         "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == ""


def test_lowercase_task_without_url_not_touched():
    s = _sender()
    a = {"task": "pack a change of clothes for the water party",
         "child": "", "deadline": "2026-06-11"}
    assert s._v2_action_render_sanity_reason(a) == ""


# ---- the filter: hide via the DB Hidden mechanism -----------------------------

def test_filter_hides_fragment_and_marks_db():
    db = _StubDB()
    s = _sender(db=db, user_id="u1")
    bad = {"task": STRIPE_FRAGMENT, "child": "", "deadline": "2026-06-11",
           "_action_id": "act-bad"}
    good = {"task": "Bring snacks", "child": "Benny",
            "deadline": "2026-06-11", "_action_id": "act-good"}
    kept = s._v2_render_sanity_filter([bad, good])
    assert kept == [good]
    assert db.hidden_calls == [("u1", "act-bad", "render_sanity")]
    # Marked durably in the DB -> the Hidden footer's 25h query picks it up;
    # no duplicate copy in the in-memory fold list.
    assert not getattr(s, "_qc_hidden", None)


def test_filter_falls_back_to_qc_hidden_without_db():
    # No db / no id -> never a silent drop: folded into _qc_hidden, which the
    # Hidden footer renders.
    s = _sender()
    bad = {"task": STRIPE_FRAGMENT, "child": "", "deadline": "2026-06-11",
           "_action_id": "act-bad"}
    kept = s._v2_render_sanity_filter([bad])
    assert kept == []
    qc = getattr(s, "_qc_hidden", None) or []
    assert any(it.get("_action_id") == "act-bad" for it in qc)


def test_filter_does_not_double_count_on_rerender():
    # The layout fallback paths can render the same section twice; the
    # in-memory fold list must not double-count one hidden row.
    s = _sender()
    bad = {"task": STRIPE_FRAGMENT, "child": "", "deadline": "2026-06-11",
           "_action_id": "act-bad"}
    s._v2_render_sanity_filter([bad])
    s._v2_render_sanity_filter([bad])
    qc = [it for it in (getattr(s, "_qc_hidden", None) or [])
          if it.get("_action_id") == "act-bad"]
    assert len(qc) == 1


# ---- integration: the digest row stream --------------------------------------

def test_sorted_rows_hide_fragment_but_render_good_rows():
    s = _sender()
    actions = [
        {"task": STRIPE_FRAGMENT, "child": "", "deadline": "2026-06-11",
         "_action_id": "act-bad", "gmail_id": ""},
        {"task": "Bring snacks", "child": "Benny", "deadline": "2026-06-11",
         "_action_id": "act-good", "gmail_id": ""},
    ]
    html = s._v2_render_sorted_rows(actions, [])
    assert "pay.stripe.com" not in html
    assert "Bring snacks" in html
    qc = getattr(s, "_qc_hidden", None) or []
    assert any(it.get("_action_id") == "act-bad" for it in qc)
