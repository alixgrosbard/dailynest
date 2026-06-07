"""
Tests for the camp/summer-program coverage check.

Contract: the caller passes `ingested_events` already filtered to
camp-candidate items for the household (camp senders / camp-ish titles).
The check decides, per registered kid with a camp on file, whether any of
those events covers that kid's camp — using token overlap so word-order
variants still match ("Camp Ramapo" vs "Ramapo Country Day Camp").
"""

from digest_qa_checks import (
    check_camp_coverage,
    count_kids_without_camp,
    is_camp_candidate_event,
)


def _kid(name, camp=""):
    return {"name": name, "camp": camp}


class TestCampCoverage:
    def test_covered_camp_produces_no_finding(self):
        kids = [_kid("Lucie", "Ramapo Country Day Camp")]
        events = [{"kid_name": "Lucie", "camp_label": "Ramapo Camp",
                   "title": "Ramapo Camp starts", "source_sender": "info@ramapo.com"}]
        assert check_camp_coverage(kids, events) == []

    def test_missing_camp_is_flagged(self):
        kids = [_kid("Jack", "Ramapo")]
        events = []  # nothing ingested for this household
        findings = check_camp_coverage(kids, events, user="alix@example.com")
        assert len(findings) == 1
        f = findings[0]
        assert f.check_id == "camp_coverage_missing"
        assert f.layer == "coverage"
        assert "Jack" in f.message
        assert "Ramapo" in f.message
        assert f.user == "alix@example.com"

    def test_word_order_variant_still_matches(self):
        # The brittleness bug: substring match fails on reordered names.
        # Token overlap must still treat these as the same camp.
        kids = [_kid("Mila", "Camp Ramapo")]
        events = [{"kid_name": "Mila", "camp_label": "",
                   "title": "Ramapo Country Day Camp — first day",
                   "source_sender": "hello@ramapo.org"}]
        assert check_camp_coverage(kids, events) == []

    def test_multi_kid_same_camp_flags_only_the_uncovered_kid(self):
        kids = [_kid("Lucie", "Ramapo"), _kid("Jack", "Ramapo")]
        events = [{"kid_name": "Lucie", "camp_label": "Ramapo Camp",
                   "title": "Ramapo session", "source_sender": "info@ramapo.com"}]
        findings = check_camp_coverage(kids, events)
        missing = [f for f in findings if f.check_id == "camp_coverage_missing"]
        assert len(missing) == 1
        assert "Jack" in missing[0].message

    def test_no_camp_on_file_does_not_emit_a_per_kid_finding(self):
        # Most parents never fill the structured camp field. Emitting one
        # finding per such kid, fleet-wide, would bury the real signal.
        kids = [_kid("Sam", "")]  # no camp registered
        findings = check_camp_coverage(kids, [], user="p@example.com")
        assert findings == []


class TestCampCandidate:
    def test_camp_title_is_candidate(self):
        assert is_camp_candidate_event({"title": "Ramapo Camp session starts"})

    def test_non_camp_event_is_not_candidate(self):
        assert not is_camp_candidate_event({"title": "Math test on Tuesday"})

    def test_known_camp_sender_domain_is_candidate(self):
        assert is_camp_candidate_event(
            {"title": "Welcome!", "source_sender": "hi@steveandkate.com"},
            camp_sender_domains={"steveandkate.com"},
        )


class TestShortAndRobustMatching:
    def test_short_camp_name_matches(self):
        # 3-letter proper nouns (JCC, 92Y) must still match.
        kids = [_kid("Theo", "JCC")]
        events = [{"kid_name": "Theo", "camp_label": "JCC Day Camp",
                   "title": "JCC", "source_sender": "info@jcc.org"}]
        assert check_camp_coverage(kids, events) == []

    def test_unrelated_event_does_not_falsely_cover(self):
        # "Central Park field trip" must NOT cover camp "Park Slope Day Camp"
        # even though both share "park" — it isn't a camp-candidate event.
        kids = [_kid("Ivy", "Park Slope Day Camp")]
        events = [{"kid_name": "Ivy", "title": "Central Park field trip",
                   "source_sender": "school@dalton.org"}]
        findings = check_camp_coverage(kids, events)
        assert any(f.check_id == "camp_coverage_missing" for f in findings)


class TestCountKidsWithoutCamp:
    def test_counts_kids_missing_a_camp(self):
        kids = [_kid("Sam", ""), _kid("Mia", "Ramapo"), _kid("Ada", "  ")]
        assert count_kids_without_camp(kids) == 2  # Sam + Ada

    def test_all_have_camps(self):
        assert count_kids_without_camp([_kid("Mia", "Ramapo")]) == 0

    def test_empty_roster(self):
        assert count_kids_without_camp([]) == 0

    def test_distinctive_token_required_not_generic_words(self):
        # A kid's camp "Sunshine Day Camp" should NOT be marked covered by an
        # event that only shares the generic word "day"/"camp".
        kids = [_kid("Ivy", "Sunshine Day Camp")]
        events = [{"kid_name": "Ivy", "camp_label": "",
                   "title": "Field Day", "source_sender": "school@dalton.org"}]
        findings = check_camp_coverage(kids, events)
        assert any(f.check_id == "camp_coverage_missing" for f in findings)

    def test_comma_split_multiple_camps_each_checked(self):
        kids = [_kid("Ada", "Ramapo, Steve and Kate")]
        events = [{"kid_name": "Ada", "camp_label": "Ramapo Camp",
                   "title": "Ramapo", "source_sender": "info@ramapo.com"}]
        # Ramapo covered, Steve & Kate not -> one missing finding.
        findings = check_camp_coverage(kids, events)
        missing = [f for f in findings if f.check_id == "camp_coverage_missing"]
        assert len(missing) == 1
        assert "Steve" in missing[0].message
