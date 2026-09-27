"""Safety checks for the few generic helpers retained after deleting 1.0."""

import delivered_letter_history as history
from model_capabilities import model_accepts_temperature


def test_opus_omits_temperature_but_other_models_keep_it():
    assert model_accepts_temperature('claude-opus-4-7') is False
    assert model_accepts_temperature('CLAUDE-OPUS-5') is False
    assert model_accepts_temperature('claude-sonnet-4-6') is True


def test_delivered_html_retries_resend_before_using_stored_copy():
    calls = []

    def fetch(message_id):
        calls.append(message_id)
        return None if len(calls) == 1 else '<p>delivered</p>'

    assert history.fetch_delivered_html(
        're_123', '<p>stored</p>', fetch_resend_fn=fetch
    ) == ('<p>delivered</p>', 'resend')
    assert calls == ['re_123', 're_123']


def test_delivered_html_fallback_and_missing_are_explicit():
    assert history.fetch_delivered_html(
        '', '<p>stored</p>', fetch_resend_fn=lambda _: None
    ) == ('<p>stored</p>', 'stored_fallback')
    assert history.fetch_delivered_html(
        '', '', fetch_resend_fn=lambda _: None
    ) == ('', 'missing')
