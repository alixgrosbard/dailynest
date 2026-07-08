"""Wiring of the digest editor into DigestSender: the SURFACE application point
(_apply_editor_surface_verdicts) and the mode-off byte-identity guarantee.

The row-verdict application (inside _generate_html_v2) is covered structurally by
test_digest_editor + test_qc_quality_review against apply_qc_decisions; here we
prove the second application point (surfaces) does what the fixed enum says and
never mutates in shadow.
"""
import datetime

import pytz

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id="u1")
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
    s._cached_user_email = "alixgrosbard@gmail.com"
    return s


def test_no_verdicts_is_byte_identical():
    s = _sender()
    s._editor_surface_verdicts = {}
    s._editor_shadow = False
    subj, html = s._apply_editor_surface_verdicts("Original subject", "<html>x</html>")
    assert subj == "Original subject" and html == "<html>x</html>"


def test_shadow_never_mutates_surfaces():
    s = _sender()
    s._editor_surface_verdicts = {"subject": "rewrite_fallback",
                                  "preheader": "replace"}
    s._editor_shadow = True         # shadow: apply nothing
    subj, html = s._apply_editor_surface_verdicts("Original subject", "<html>x</html>")
    assert subj == "Original subject" and html == "<html>x</html>"


def test_subject_rewrite_fallback_is_deterministic():
    s = _sender()
    s._editor_surface_verdicts = {"subject": "rewrite_fallback"}
    s._editor_shadow = False
    subj, _ = s._apply_editor_surface_verdicts("Jack has a recital + 3 more",
                                               "<html>x</html>")
    # The deterministic fallback — never model-authored copy.
    assert subj == s._contract_fallback_subject()
    assert "recital" not in subj.lower()


def test_opener_rewrite_fallback_swaps_hero():
    s = _sender()
    hero = ('<h1 class="dn-headline">Jack has a busy week.</h1>')
    s._contract_hero_html = hero
    s._editor_surface_verdicts = {"opener": "rewrite_fallback"}
    s._editor_shadow = False
    _, html = s._apply_editor_surface_verdicts("Subj", f"<body>{hero}</body>")
    assert hero not in html                       # original hero removed
    assert s._contract_fallback_hero_html() in html   # deterministic swap in


def test_preheader_replace_removes_it():
    s = _sender()
    s._v2_voice_preheader = "Also: Lucie's dentist Thursday"
    s._editor_surface_verdicts = {"preheader": "replace"}
    s._editor_shadow = False
    _, html = s._apply_editor_surface_verdicts(
        "Subj", "<span>Also: Lucie's dentist Thursday</span>")
    assert "dentist" not in html


def test_surface_ok_verdict_leaves_everything():
    s = _sender()
    s._editor_surface_verdicts = {"subject": "ok", "opener": "ok",
                                  "preheader": "ok"}
    s._editor_shadow = False
    subj, html = s._apply_editor_surface_verdicts("Keep me", "<html>keep</html>")
    assert subj == "Keep me" and html == "<html>keep</html>"


def test_contract_check_runs_after_editor_surface_application():
    # The assembly contract must validate the FINAL, post-editor surfaces, so the
    # editor surface application point must appear BEFORE the contract check in
    # the send path. Guard the ordering structurally.
    import digest_sender
    src = open(digest_sender.__file__).read()
    i_editor = src.index("_apply_editor_surface_verdicts(")
    i_contract = src.index("self._assembly_contract_check(")
    assert i_editor < i_contract
