"""RELATIVE_DAY_NORMALIZATION (default OFF) — rewrite stale-prone relative-day
words in extracted text to absolute dates anchored to the EMAIL's send date.

Anchor (2026-07-17 spot check): jpkafenbaum's air-quality event description
said "Tomorrow (Fri Jul 17) is forecast to be a Red Day" — extracted from a
Thursday Jul 16 email, rendered in Friday Jul 17's digest, so a today-alert
read as a future one. The structured date on the row was correct; only the
copied prose went stale.
"""
import datetime

from claude_parser import (
    _normalize_relative_day_text,
    normalize_relative_day_words,
)

THU = datetime.date(2026, 7, 16)  # the anchor email's send date (a Thursday)


class TestNormalizeText:
    def test_founder_anchor_paren_form(self):
        # The exact incident text: relative word + date-bearing parenthetical.
        # The parenthetical is the truth — keep it, drop the stale word.
        out, n = _normalize_relative_day_text(
            "Tomorrow (Fri Jul 17) is forecast to be a Red Day (AQI 151-200) "
            "due to Canadian wildfire smoke.", THU)
        assert out.startswith("Fri Jul 17 is forecast to be a Red Day")
        assert 'Tomorrow' not in out
        assert n == 1

    def test_bare_tomorrow_becomes_weekday_date(self):
        out, n = _normalize_relative_day_text(
            "Camp picture day is tomorrow, wear the camp shirt.", THU)
        assert out == "Camp picture day is Friday, Jul 17, wear the camp shirt."
        assert n == 1

    def test_bare_today_becomes_weekday_date(self):
        out, n = _normalize_relative_day_text(
            "No outdoor play today due to heat.", THU)
        assert out == "No outdoor play Thursday, Jul 16 due to heat."
        assert n == 1

    def test_tonight_becomes_weekday_night(self):
        out, n = _normalize_relative_day_text(
            "Curriculum meeting tonight at 7pm.", THU)
        assert out == "Curriculum meeting Thursday night at 7pm."
        assert n == 1

    def test_usa_today_untouched(self):
        out, n = _normalize_relative_day_text(
            "Featured in USA Today this week.", THU)
        assert out == "Featured in USA Today this week."
        assert n == 0

    def test_today_show_untouched(self):
        out, n = _normalize_relative_day_text(
            "As seen on the Today Show.", THU)
        assert out == "As seen on the Today Show."
        assert n == 0

    def test_no_relative_words_untouched(self):
        text = "Field trip on Friday, July 24. Pack a lunch."
        out, n = _normalize_relative_day_text(text, THU)
        assert out == text and n == 0

    def test_no_anchor_untouched(self):
        text = "See you tomorrow!"
        out, n = _normalize_relative_day_text(text, None)
        assert out == text and n == 0

    def test_word_inside_another_word_untouched(self):
        # "todays"/"uptodate"-style substrings must never match.
        out, n = _normalize_relative_day_text(
            "Keep contact info uptodate in the portal.", THU)
        assert n == 0


class TestNormalizePass:
    def test_rewrites_all_field_kinds_with_anchor(self):
        parsed = {
            'events': [{'gmail_id': 'g1',
                        'title': 'Red Air Quality Day',
                        'description': 'Tomorrow (Fri Jul 17) is a Red Day.'}],
            'action_items': [{'gmail_id': 'g1',
                              'task': 'Send a water bottle tomorrow'}],
            'schedule_changes': [{'gmail_id': 'g1',
                                  'change': 'Camp moved indoors today'}],
            'items_to_bring': [],
        }
        lookup = {'g1': THU}
        n = normalize_relative_day_words(parsed, lookup)
        assert n == 3
        assert parsed['events'][0]['description'] == 'Fri Jul 17 is a Red Day.'
        assert parsed['action_items'][0]['task'] == \
            'Send a water bottle Friday, Jul 17'
        assert parsed['schedule_changes'][0]['change'] == \
            'Camp moved indoors Thursday, Jul 16'

    def test_item_without_lookup_entry_untouched(self):
        parsed = {'events': [{'gmail_id': 'unknown-id',
                              'title': 'Picnic tomorrow',
                              'description': ''}]}
        n = normalize_relative_day_words(parsed, {'g1': THU})
        assert n == 0
        assert parsed['events'][0]['title'] == 'Picnic tomorrow'

    def test_fail_open_on_garbage(self):
        assert normalize_relative_day_words(None, {}) == 0
