"""Guard for the truncation detector — built from the real 2026-06-08 Spot-Check flags."""

from eval.text_quality import looks_truncated, truncation_flags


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

    # P-2: trailing comma = open enumeration cut off mid-list
    # (2026-07-16 spot-check: "Dress Caroline in a wacky/zany,")
    def test_trailing_comma_is_truncated(self):
        assert looks_truncated("Dress Caroline in a wacky/zany,")
        assert looks_truncated("Please bring the following items,")

    def test_internal_comma_sentence_is_clean(self):
        assert not looks_truncated("Wear red, white, and blue on Friday.")
        assert not looks_truncated("Drop off at school, pick up at 3pm.")


class TestTruncationFlags:
    def test_flags_only_truncated_items(self):
        items = [
            {"kid": "Theo", "title": "Picture Day", "description": "Wear your class color."},
            {"kid": "Theo", "title": "Field Day", "description": "dressed for"},
        ]
        flags = truncation_flags(items)
        assert len(flags) == 1 and flags[0]["kid"] == "Theo" and flags[0]["field"] == "description"
