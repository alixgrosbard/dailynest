"""Identical flash messages must render once, not stack.

Founder-directed audit, 2026-07-29. A stuck OAuth silent-reauth loop
(web_server.py auth_callback) flashed "Login failed. Please try again." on
every pass before the visitor escaped -- ten identical banners stacked above
all real dashboard content by the time they got through. The loop itself is
fixed (see test_auth_callback_error_loop.py), but the flash-rendering
chokepoint in base.html is shared by every page in the app, so deduping
there is a general defense against any OTHER future bug that flashes the
same (category, message) more than once, not just this one loop.

This exercises the exact Jinja construct added to base.html --
`messages | unique` applied to the (category, message) tuple list
get_flashed_messages() returns -- via render_template_string, rather than
routing through get_flashed_messages()/session cookies. That's a deliberate
choice: this test suite's client/session_transaction fixture pairing has a
documented pre-existing flakiness ("session_transaction not sticking", see
the xfail markers throughout test_web.py) unrelated to this fix. Rendering
the identical filter expression directly tests the actual change without
depending on that known-flaky harness.
"""
from flask import render_template_string


_FLASH_BLOCK = (
    "{% with messages = messages | unique %}"
    "{% for category, message in messages %}"
    '<div class="alert alert-{{ category }}">{{ message }}</div>'
    "{% endfor %}"
    "{% endwith %}"
)


class TestDuplicateFlashesCollapseToOne:
    def test_ten_identical_flashes_render_as_one_banner(self, app):
        messages = [('error', 'Login failed. Please try again.')] * 10
        with app.app_context():
            html = render_template_string(_FLASH_BLOCK, messages=messages)
        assert html.count('Login failed. Please try again.') == 1

    def test_distinct_messages_are_not_collapsed(self, app):
        messages = [
            ('success', 'Welcome back!'),
            ('error', 'Login failed. Please try again.'),
        ]
        with app.app_context():
            html = render_template_string(_FLASH_BLOCK, messages=messages)
        assert 'Welcome back!' in html
        assert 'Login failed. Please try again.' in html
        assert html.count('class="alert') == 2

    def test_same_text_different_category_is_not_collapsed(self, app):
        # (category, message) is the dedupe key, not message alone -- a
        # legitimate case where the same text is flashed under two
        # different severities must still show both.
        messages = [('success', 'Saved.'), ('info', 'Saved.')]
        with app.app_context():
            html = render_template_string(_FLASH_BLOCK, messages=messages)
        assert html.count('Saved.') == 2
        assert 'alert-success' in html
        assert 'alert-info' in html

    def test_first_occurrence_order_is_preserved(self, app):
        messages = [
            ('info', 'First.'),
            ('error', 'Second.'),
            ('info', 'First.'),
        ]
        with app.app_context():
            html = render_template_string(_FLASH_BLOCK, messages=messages)
        assert html.index('First.') < html.index('Second.')
        assert html.count('First.') == 1

    def test_no_messages_renders_nothing(self, app):
        with app.app_context():
            html = render_template_string(_FLASH_BLOCK, messages=[])
        assert html.strip() == ''


class TestBaseHtmlActuallyUsesTheDedupeFilter:
    """Confirms the real template file carries the fix, not just this
    test's reimplementation of it."""

    def test_base_html_pipes_flashed_messages_through_unique(self):
        import os
        path = os.path.join(os.path.dirname(__file__), '..',
                            'templates', 'base.html')
        with open(path, encoding='utf-8') as fh:
            src = fh.read()
        assert 'get_flashed_messages(with_categories=true) | unique' in src
