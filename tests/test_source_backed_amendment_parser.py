import pytest


AMENDMENT = (
    'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
    'The game is on 9/18.'
)


@pytest.mark.parametrize('body', [
    'Harbor Girls Soccer might have an amended kick off time of 5pm - not 7pm. '
    'The game is on 9/18.',
    'Has Harbor Girls Soccer changed kick off time to 5pm - not 7pm? '
    'The game is on 9/18.',
])
def test_explicit_old_to_new_rejects_unconfirmed_amendment_sentences(body):
    """Removing the sentence-level certainty guard would admit speculation."""
    from source_backed_amendments import explicit_old_to_new

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_ignores_html_quoted_old_amendment():
    """Removing HTML quote stripping would revive an obsolete message tail."""
    from source_backed_amendments import explicit_old_to_new

    body = (
        'Please disregard the message below.<blockquote>'
        'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
        'The game is on 9/18.</blockquote>'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_ignores_nested_html_quoted_amendment():
    """Stopping at an inner quote close would revive the outer quoted reply."""
    from source_backed_amendments import explicit_old_to_new

    body = (
        '<p>Ignore old reply.</p><blockquote>old <blockquote>older text'
        '</blockquote> Harbor Girls Soccer has an amended kick off time of '
        '5pm - not 7pm on 9/18.</blockquote>'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_rejects_reply_tail_when_quote_guard_is_enabled(monkeypatch):
    """A reply-strip feature flag must not turn quoted evidence into a correction."""
    from source_backed_amendments import explicit_old_to_new

    monkeypatch.setenv('QUOTE_STRIP_DATE_GUARD', '1')
    body = (
        'Please ignore the old message below.\n'
        'On Tuesday, September 16, 2026, someone wrote:\n'
        'Harbor Girls Soccer has an amended kick off time of 5pm - not 7pm. '
        'The game is on 9/18.'
    )

    assert explicit_old_to_new(body) is None


def test_explicit_old_to_new_keeps_later_unrelated_conditional_prose():
    """A whole-body tentative-word scan would discard a confirmed update."""
    from source_backed_amendments import explicit_old_to_new

    body = AMENDMENT + ' GHS Girls would love a big crowd.'

    assert explicit_old_to_new(body) == ('19:00', '17:00', body)


@pytest.mark.parametrize('body, expected', [
    ('The game is September 18, 2026.', True),
    ('The game is September 18, 2025.', False),
    ('The game is September 18, 1999.', False),
    ('The game is 9/18/2026.', True),
    ('The game is 9/18/25.', False),
    ('The game is 2026-09-18.', True),
    ('The game is September 18, 2026 and 9/19.', False),
])
def test_names_day_respects_explicit_years_and_rejects_conflicting_dates(body, expected):
    """Dropping an explicit year or extra date would bind an amendment to the wrong day."""
    from source_backed_amendments import names_day

    assert names_day(body, '2026-09-18') is expected
