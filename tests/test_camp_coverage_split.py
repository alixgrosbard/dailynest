"""Coverage-check split: 'no mail' vs 'mail captured but nothing extracted'.

Before this change, check_camp_coverage flagged EVERY uncovered camp as
camp_coverage_missing ("no emails have come through — we may be missing that
camp's messages"). That mis-reported the Horace Mann state, where the camp's
mail IS captured (228 emails) but nothing extracted — a recognition claim for an
extraction problem. The split emits camp_extraction_gap when captured mail
matches the camp, camp_coverage_missing only when nothing matches.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_qa_checks import check_camp_coverage


def _kid(name, camp=""):
    return {"name": name, "camp": camp}


def test_no_mail_is_coverage_missing():
    # No captured mail evidence at all -> genuine recognition gap.
    findings = check_camp_coverage([_kid("Jack", "Ramapo")], [],
                                   user="alix@example.com")
    assert len(findings) == 1
    assert findings[0].check_id == "camp_coverage_missing"


def test_captured_mail_no_extraction_is_extraction_gap():
    # The Horace Mann state: mail from "Camp HMLD" was captured (its token
    # 'hmld' appears in a captured sender) but no event extracted.
    captured = [{"sender": "katie_diaz@hmld.horacemann.org",
                 "subject": "HMLD summer information"}]
    findings = check_camp_coverage(
        [_kid("Ari", "Camp HMLD")], ingested_events=[],
        user="jen@example.com", captured_camp_mail=captured)
    assert len(findings) == 1
    assert findings[0].check_id == "camp_extraction_gap"
    assert "Ari" in findings[0].message


def test_extraction_gap_and_coverage_missing_reported_distinctly():
    # Two kids: one camp has captured-but-unextracted mail, the other has none.
    kids = [_kid("Ari", "Camp HMLD"), _kid("Jack", "Ramapo")]
    captured = [{"sender": "office@hmld.org", "subject": "HMLD schedule"}]
    findings = check_camp_coverage(kids, ingested_events=[],
                                   user="jen@example.com",
                                   captured_camp_mail=captured)
    by_id = {f.check_id for f in findings}
    assert "camp_extraction_gap" in by_id      # Ari / HMLD (captured, no extract)
    assert "camp_coverage_missing" in by_id    # Jack / Ramapo (no mail)
    assert len(findings) == 2


def test_covered_camp_produces_no_finding_even_with_captured_mail():
    # An extracted event covers the camp -> no finding, regardless of captured mail.
    kids = [_kid("Ari", "Camp HMLD")]
    events = [{"kid_name": "Ari", "title": "HMLD camp first day",
               "source_sender": "office@hmld.org"}]
    captured = [{"sender": "office@hmld.org", "subject": "HMLD"}]
    assert check_camp_coverage(kids, events, captured_camp_mail=captured) == []


def test_default_no_captured_arg_is_byte_identical_to_legacy():
    # Omitting captured_camp_mail -> every uncovered camp is coverage_missing
    # (the pre-split behavior).
    findings = check_camp_coverage([_kid("Jack", "Ramapo")], [])
    assert len(findings) == 1
    assert findings[0].check_id == "camp_coverage_missing"


def test_unrelated_captured_mail_does_not_mask_as_extraction_gap():
    # Captured mail whose tokens don't match the camp -> still coverage_missing,
    # not a false extraction gap.
    captured = [{"sender": "news@school.edu", "subject": "PTA newsletter"}]
    findings = check_camp_coverage([_kid("Jack", "Ramapo")], [],
                                   captured_camp_mail=captured)
    assert len(findings) == 1
    assert findings[0].check_id == "camp_coverage_missing"
