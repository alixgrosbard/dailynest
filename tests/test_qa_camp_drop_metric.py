"""FIX 5 (2026-07-08) — digest_qa camp DROP-layer metric.

'N detected, 0 gaps' measured the detection layer (which was fine). The layer
that was silently breaking was the DROP layer: dated camp logistics hidden as
marketing (campsite-mail). build_qa_report now renders, in the camp section,
'dated camp items last 7d: X reached a digest, Y hidden as marketing, Z detected
camps extracted nothing' — with the hidden senders listed. Reporting-only.
"""
from digest_qa import build_qa_report


def _rev(user, item_count, findings):
    return {"user": user, "item_count": item_count, "findings": findings}


USAGE = {"input_tokens": 40000, "output_tokens": 6000}


def test_drop_metric_renders_with_numbers():
    dcs = {
        "detected": 3,
        "gaps": 0,
        "names_by_user": {"alix@e.com": ["Mohawk Day Camp"]},
        "dated_reached": 12,
        "dated_hidden_marketing": 5,
        "extracted_nothing": 1,
        "dated_hidden_senders": [
            {"sender": "camp@mail.campsite-mail.com", "n": 5}],
    }
    _, body = build_qa_report(
        "2026-07-08", reviewed=[_rev("alix@e.com", 4, [])],
        coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE,
        detected_camps_summary=dcs)
    assert "12 reached a digest" in body
    assert "5 hidden as marketing" in body
    assert "1 detected camp(s) extracted nothing" in body
    # the offending sender is named so the founder knows what's dropping
    assert "campsite-mail.com" in body


def test_drop_metric_absent_when_no_data():
    """Old-shape summary (no dated_* keys) must not crash or emit the new line."""
    dcs = {"detected": 2, "gaps": 0, "names_by_user": {}}
    _, body = build_qa_report(
        "2026-07-08", reviewed=[_rev("a@e.com", 4, [])],
        coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE,
        detected_camps_summary=dcs)
    assert "reached a digest" not in body


def test_hidden_senders_line_omitted_when_sender_list_empty():
    # hidden>0 (so the section + metric render) but no sender detail available:
    # the 'hidden senders:' sub-line is omitted rather than rendered empty.
    dcs = {
        "detected": 1, "gaps": 0, "names_by_user": {},
        "dated_reached": 8, "dated_hidden_marketing": 2,
        "extracted_nothing": 0, "dated_hidden_senders": [],
    }
    _, body = build_qa_report(
        "2026-07-08", reviewed=[_rev("a@e.com", 4, [])],
        coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE,
        detected_camps_summary=dcs)
    assert "8 reached a digest" in body
    assert "2 hidden as marketing" in body
    assert "hidden senders:" not in body


def test_clean_day_with_no_hidden_camp_items_stays_short():
    # No hidden camp items = no drop-layer alert = the minimal-Details
    # short-circuit still wins (the metric doesn't force noise onto a
    # genuinely clean day). Subject wording changed 2026-07-31 from
    # "all clear" to "nothing needs you"; the "stays short" behavior this
    # test actually pins is unchanged.
    dcs = {
        "detected": 2, "gaps": 0, "names_by_user": {},
        "dated_reached": 8, "dated_hidden_marketing": 0,
        "extracted_nothing": 0, "dated_hidden_senders": [],
    }
    subject, body = build_qa_report(
        "2026-07-08", reviewed=[_rev("a@e.com", 4, [])],
        coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE,
        detected_camps_summary=dcs)
    assert subject == "Digest check: review summary"
    assert "reached a digest" not in body
