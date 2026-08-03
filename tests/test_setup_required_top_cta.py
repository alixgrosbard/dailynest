"""setup_required.html's CTA moved up (2026-08-03, founder: "button should be
at the top or more prominent. People are dropping off here"). The page's
only job is one tap; the button used to sit below two paragraphs of body
copy. A working form+button now also sits right after the top banner, ahead
of the explanatory copy. The bottom button stays for anyone who reads all
the way down first.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


def _render(app, **ctx):
    with app.test_request_context('/'):
        return ws.render_template('billing/setup_required.html', **ctx)


def test_card_required_top_button_precedes_body_copy(app):
    html = _render(app, card_free_on=False, trial_view=None)
    top_btn = html.find('Add card and keep my briefings')
    body_copy = html.find("Picture day, permission slips")
    assert top_btn != -1 and body_copy != -1
    assert top_btn < body_copy


def test_top_button_is_a_real_working_form(app):
    html = _render(app, card_free_on=False, trial_view=None)
    first_form_idx = html.find('<form action="/billing/checkout"')
    body_copy = html.find("Picture day, permission slips")
    assert first_form_idx != -1
    assert first_form_idx < body_copy


def test_two_buttons_total_top_and_bottom(app):
    html = _render(app, card_free_on=False, trial_view=None)
    assert html.count('Add card and keep my briefings') == 2


def test_card_free_active_top_button_precedes_body_copy(app):
    trial_view = {'state': 'active', 'days_left': 5, 'ends': 'Aug 20'}
    html = _render(app, card_free_on=True, trial_view=trial_view)
    top_btn = html.find('>Add card<')
    body_copy = html.find("Picture day, permission slips")
    assert top_btn != -1 and body_copy != -1
    assert top_btn < body_copy
