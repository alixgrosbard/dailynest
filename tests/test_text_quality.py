"""Guard for the truncation detector — built from the real 2026-06-08 Spot-Check flags."""

from eval.text_quality import looks_truncated, truncation_flags, looks_truncated_narrative


class TestLooksTruncated:
    def test_trailing_dash(self):
        # The real flag: "...name and class for Fi —"
        assert looks_truncated("Send child with a water bottle labeled with their name and class for Fi —")

    def test_dangling_function_word(self):
        assert looks_truncated("Send child to Field Day wearing their t-shirt and sneakers, dressed for")

    def test_double_dash_short_fragment(self):
        # "...free shipping offer -- just mak"
        assert looks_truncated("Children's Place free shipping offer -- just mak")

    def test_complete_sentence_is_clean(self):
        assert not looks_truncated("Send child to school with a labeled water bottle for first grade.")

    def test_normal_short_title_clean(self):
        assert not looks_truncated("Picture Day")
        assert not looks_truncated("Soccer practice at 4pm")

    def test_empty_is_not_truncated(self):
        assert not looks_truncated("") and not looks_truncated(None)

    # P-1: a text ending on a date/time/amount/bare-number is COMPLETE, even
    # when its last ALPHABETIC word is a dangling preposition. These used to
    # false-flag (root cause behind the b3813b4 date amputation + inflated
    # safety-gate 'truncation' counts).
    def test_trailing_numeric_date_is_complete(self):
        assert not looks_truncated(
            "Pay the deposit before 11:00 a.m. Central on 7/14/2026")
        assert not looks_truncated("Return the form by 7/14")

    def test_trailing_time_is_complete(self):
        assert not looks_truncated("Drop-off is before 11:00 a.m.")
        assert not looks_truncated("Pickup moved to 3:30")

    def test_trailing_amount_is_complete(self):
        assert not looks_truncated("Class gift: chip in around $40")

    def test_trailing_bare_number_is_complete(self):
        assert not looks_truncated("New room assignment is room 12")
        assert not looks_truncated("Meet at gate 3")

    def test_trailing_monthday_is_complete(self):
        assert not looks_truncated("Book fair volunteers needed on July 11")

    # Genuine dangling-function-word truncation must STILL flag, even when a
    # number appears earlier in the sentence.
    def test_dangling_word_after_earlier_number_still_flags(self):
        assert looks_truncated("You owe $40 for the trip, so please pay by")
        assert looks_truncated("Send child to school with a water bottle and")


class TestLooksTruncatedNarrative:
    """The schedule-change banner's `change` text is LLM-authored full-
    sentence prose, not a short title — anchored to the 4 real QA-flagged
    banners from 2026-07-16 that looks_truncated() (built for titles) let
    through untouched."""

    def test_anne_bruder_dress_caroline(self):
        assert looks_truncated_narrative(
            "Dress Caroline in a wacky/zany,")

    def test_becky_katzdavis_mohawk_camp(self):
        assert looks_truncated_narrative(
            "if Millie isn't heading to Mohawk Day Camp this Thursday, "
            "July 16, make sure you")

    def test_jpkafenbaum_mason_camp(self):
        assert looks_truncated_narrative(
            "if Mason will not attend camp today due")

    def test_joshgold_wildfire_smoke(self):
        assert looks_truncated_narrative(
            "camp moved indoors due to poor air quality from wildfire "
            "smoke, so make sure")

    def test_complete_sentence_is_clean(self):
        assert not looks_truncated_narrative(
            "Camp is closed today due to weather. Please arrange alternate care.")

    def test_short_label_without_period_is_clean(self):
        # Legitimate short change descriptions aren't always full sentences —
        # must not false-flag these the way a naive "require terminal
        # punctuation" rule would.
        assert not looks_truncated_narrative("Half day")
        assert not looks_truncated_narrative("Early dismissal")
        assert not looks_truncated_narrative("Picture Day moved to Friday")

    def test_still_catches_original_looks_truncated_cases(self):
        # Sibling function must be a strict superset, not a replacement.
        assert looks_truncated_narrative(
            "Send child with a water bottle labeled with their name and class for Fi —")

    def test_trailing_fact_still_complete(self):
        assert not looks_truncated_narrative(
            "Pickup moved to 3:30 due to the early dismissal on 7/14/2026")

    def test_empty_is_not_truncated(self):
        assert not looks_truncated_narrative("") and not looks_truncated_narrative(None)


class TestTruncationFlags:
    def test_flags_only_truncated_items(self):
        items = [
            {"kid": "Theo", "title": "Picture Day", "description": "Wear your class color."},
            {"kid": "Theo", "title": "Field Day", "description": "dressed for"},
        ]
        flags = truncation_flags(items)
        assert len(flags) == 1 and flags[0]["kid"] == "Theo" and flags[0]["field"] == "description"
