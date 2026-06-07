"""
Tests for classify_finding — deterministic tagging of an AI review finding
as a KNOWN recurring issue (matches the catalogue) or NOVEL (look here first).

This is the post-processing step the prompt rule said stays deterministic:
the AI returns plain English; the code decides known vs novel.
"""

from digest_qa_checks import classify_finding


class TestClassifier:
    def test_camp_label_loss_is_known(self):
        bucket, issue = classify_finding(
            "Ramapo brings rendered as orphan rows with no camp label"
        )
        assert bucket == "known"
        assert issue is not None

    def test_marketing_leakage_is_known(self):
        bucket, issue = classify_finding(
            "A promotional sale email showed up as a kid item"
        )
        assert bucket == "known"

    def test_todo_overflow_cap_is_known(self):
        bucket, issue = classify_finding(
            "The to-do list shows 8 items with no '+N more' link"
        )
        assert bucket == "known"

    def test_unrecognized_finding_is_novel(self):
        bucket, issue = classify_finding(
            "Spirit Week shows Monday to Friday but the Wednesday row is blank"
        )
        assert bucket == "novel"
        assert issue is None

    def test_wrong_kid_is_known(self):
        bucket, _ = classify_finding(
            "An item for Leo's soccer is attributed to the wrong kid (Maya)"
        )
        assert bucket == "known"

    def test_match_is_case_insensitive(self):
        bucket, _ = classify_finding("DIGEST IS CLIPPED — OVER THE GMAIL LIMIT")
        assert bucket == "known"

    def test_empty_message_is_novel(self):
        assert classify_finding("") == ("novel", None)

    # Expanded catalogue: issues we've fought before must read as KNOWN so they
    # don't pollute the "look here first" novel bucket.
    def test_forwarded_content_stripped_is_known(self):
        bucket, _ = classify_finding(
            "A forwarded school newsletter had its events stripped as a reply quote"
        )
        assert bucket == "known"

    def test_reschedule_twin_is_known(self):
        bucket, _ = classify_finding(
            "The recital shows both dates — the old date and new date as two rows"
        )
        assert bucket == "known"

    def test_empty_digest_is_known(self):
        bucket, _ = classify_finding("This is an empty digest but the kid has events")
        assert bucket == "known"

    def test_genuinely_new_problem_still_novel(self):
        bucket, issue = classify_finding(
            "The weather emoji in the header renders as a broken box on mobile"
        )
        assert bucket == "novel"
        assert issue is None
