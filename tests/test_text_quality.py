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


class TestTruncationFlags:
    def test_flags_only_truncated_items(self):
        items = [
            {"kid": "Theo", "title": "Picture Day", "description": "Wear your class color."},
            {"kid": "Theo", "title": "Field Day", "description": "dressed for"},
        ]
        flags = truncation_flags(items)
        assert len(flags) == 1 and flags[0]["kid"] == "Theo" and flags[0]["field"] == "description"
