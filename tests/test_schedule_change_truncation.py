"""Guard: check_schedule_change_truncation catches truncated 16px schedule-change rows.

Root: 2026-07-16 spot-check flagged three users (beckykatzdavis, jpkafenbaum,
anne.s.bruder) where the schedule-change 'change' text was cut off mid-sentence.
check_row_truncation (17px) missed them because schedule-change rows render at 16px.
"""

import html as html_mod
from digest_safety_gate import check_schedule_change_truncation


def _sc_row(change_text: str) -> str:
    """Minimal schedule-change row HTML (matches _v2_render_schedule_changes_block output)."""
    esc = html_mod.escape(change_text)
    return (
        '<div style="margin-bottom:14px;">'
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:16px;line-height:1.45;'
        'color:#1a1a1f;font-weight:500;">'
        f'{esc}'
        '</div>'
        '<div style="margin-top:4px;">FRI, JUL 18</div>'
        '</div>'
    )


def _event_row(title_text: str) -> str:
    """Minimal event row HTML (17px — should NOT match _SC_TITLE_RE)."""
    esc = html_mod.escape(title_text)
    return (
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.45;color:#1a1a1f;">'
        f'{esc}'
        '</div>'
    )


class TestCheckScheduleChangeTruncation:
    def test_trailing_dash_in_sc_row_fires(self):
        html = _sc_row("School closed for staff development —")
        findings = check_schedule_change_truncation(html)
        assert len(findings) == 1
        assert findings[0].check_id == 'schedule_change_truncated'
        assert findings[0].severity == 'alert'

    def test_trailing_comma_in_sc_row_fires(self):
        html = _sc_row("Dress Caroline in a wacky/zany,")
        findings = check_schedule_change_truncation(html)
        assert len(findings) == 1

    def test_dangling_word_in_sc_row_fires(self):
        html = _sc_row("Early dismissal at 12pm; remember to bring")
        findings = check_schedule_change_truncation(html)
        assert len(findings) == 1

    def test_complete_sc_row_is_clean(self):
        html = _sc_row("Early dismissal at 12:00pm on Friday.")
        findings = check_schedule_change_truncation(html)
        assert findings == []

    def test_complete_sc_row_no_punctuation_is_clean(self):
        html = _sc_row("Half day — pickup at noon")
        # trailing "noon" is not a dangling word; trailing dash is interior
        findings = check_schedule_change_truncation(html)
        assert findings == []

    def test_event_row_17px_does_not_fire(self):
        """17px event rows are check_row_truncation's domain; this check ignores them."""
        html = _event_row("Soccer practice canceled for")
        findings = check_schedule_change_truncation(html)
        assert findings == []

    def test_empty_html_is_safe(self):
        assert check_schedule_change_truncation('') == []
        assert check_schedule_change_truncation(None) == []

    def test_returns_at_most_one_finding(self):
        """First truncated row found is enough — we don't need all of them."""
        html = _sc_row("Dismissal at 1pm; please bring") + _sc_row("Also remember to")
        findings = check_schedule_change_truncation(html)
        assert len(findings) == 1
