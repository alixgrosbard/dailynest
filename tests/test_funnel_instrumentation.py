"""The signup funnel must emit a checkpoint at each real step.

2026-07-29: every Meta conversion event fired on /billing/success, i.e.
after Gmail consent, onboarding AND the card. With 99 ad visitors and no
event until the finish line we could not tell whether someone left at the
hero, the Google consent screen or the payment step, so no homepage claim
was falsifiable. Worse, the ad set optimised toward StartTrial, which real
traffic had never once produced, so Meta had nothing to learn from.

Checkpoints, in the order a visitor reaches them:
  PageView         base.html, every render
  Lead             a NEW account: auth.handle_oauth_callback (Google door)
                   and /start (email door). Not a returning sign-in.
                   (2026-10-09; it used to fire on every Google consent.)
  InitiateCheckout onboard_plan GET, once per account (lived on
                   onboard_schedule GET until the 2026-08-03 two-screen split)
  CompleteRegistration / StartTrial
                   /billing/success, and the no-card finish (2026-10-09)

All of them go through funnel_events.queue, which de-dupes and stamps a
stable per-account eventID. Behaviour is pinned in test_tracking_truth.py.
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def test_oauth_callback_queues_lead():
    src = _read('auth.py')
    assert "funnel_events.LEAD" in src, (
        'auth.py no longer queues a Lead event; the Google-consent checkpoint '
        'is the only way to see visitors who never reach onboarding')


def test_schedule_step_queues_initiate_checkout():
    src = _read('web_server.py')
    assert "funnel_events.INITIATE_CHECKOUT" in src, (
        'the onboarding schedule step no longer queues InitiateCheckout; '
        'without it, balking at the consent screen and balking at the card '
        'are indistinguishable')


def test_billing_success_still_fires_start_trial():
    src = _read('web_server.py')
    assert 'StartTrial' in src


def test_queued_events_dedupe_rather_than_stack():
    """A reload must not double-count: every call site goes through the one
    helper that checks membership before appending."""
    src = _read('funnel_events.py')
    assert "any(_entry_name(e) == name for e in queued)" in src
    for rel in ('auth.py', 'web_server.py'):
        assert "session['fb_events'] = " not in _read(rel), (
            '%s writes the Meta queue directly instead of through '
            'funnel_events.queue' % rel)


def test_base_template_still_drains_the_queue():
    """The queue is only useful if base.html pops and fires it."""
    src = _read('templates/base.html')
    assert "session.pop('fb_events'" in src
    assert "fbq('track'" in src
