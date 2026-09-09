from datetime import date

import week_view


ROWS = [
    ('event', {
        'title': 'Soccer practice', 'date': '2026-09-08 15:00:00',
        '_state_status': 'canceled',
    }),
    ('action', {
        'task': 'Return permission slip', 'deadline': '2026-09-09',
        '_state_status': 'completed',
    }),
]


def test_terminal_rows_are_retained_and_labeled_without_active_due_copy():
    days = week_view.build_week(
        ROWS, date(2026, 9, 6), terminal_states=True)

    html = week_view.render_week_html(days)
    text = '\n'.join(week_view.render_week_text(days))

    assert 'Soccer practice' in html and '>canceled</span>' in html
    assert 'Return permission slip' in html and '>completed</span>' in html
    assert 'Canceled: 3 pm Soccer practice' in text
    assert 'Completed: Return permission slip' in text
    assert 'Due' not in html
    assert 'Due:' not in text


def test_terminal_fields_do_not_change_default_week_output():
    with_status = week_view.build_week(ROWS, date(2026, 9, 6))
    without_status = week_view.build_week([
        (kind, {key: value for key, value in item.items()
                if key != '_state_status'})
        for kind, item in ROWS
    ], date(2026, 9, 6))

    assert week_view.render_week_html(with_status) == \
        week_view.render_week_html(without_status)
    assert week_view.render_week_text(with_status) == \
        week_view.render_week_text(without_status)
