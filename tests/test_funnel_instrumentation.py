"""The signup funnel must emit a checkpoint at each real step.

2026-07-29: every Meta conversion event fired on /billing/success, i.e.
after Gmail consent, onboarding AND the card. With 99 ad visitors and no
event until the finish line we could not tell whether someone left at the
hero, the Google consent screen or the payment step, so no homepage claim
was falsifiable. Worse, the ad set optimised toward StartTrial, which real
traffic had never once produced, so Meta had nothing to learn from.

Checkpoints, in the order a visitor reaches them:
  PageView         base.html, every render
  Lead             auth.handle_oauth_callback, Google consent granted
  InitiateCheckout onboard_plan GET, last screen before Stripe (lived on
                   onboard_schedule GET until the 2026-08-03 two-screen split)
  StartTrial       /billing/success, unchanged
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def test_oauth_callback_queues_lead():
    src = _read('auth.py')
    assert "'Lead'" in src, (
        'auth.py no longer queues a Lead event; the Google-consent checkpoint '
        'is the only way to see visitors who never reach onboarding')


def test_schedule_step_queues_initiate_checkout():
    src = _read('web_server.py')
    assert "'InitiateCheckout'" in src, (
        'the onboarding schedule step no longer queues InitiateCheckout; '
        'without it, balking at the consent screen and balking at the card '
        'are indistinguishable')


def test_billing_success_still_fires_start_trial():
    src = _read('web_server.py')
    assert 'StartTrial' in src


def test_queued_events_dedupe_rather_than_stack():
    """A reload must not double-count. Both call sites check membership
    before appending."""
    for rel, ev in (('auth.py', 'Lead'), ('web_server.py', 'InitiateCheckout')):
        src = _read(rel)
        assert re.search(r"if '%s' not in " % ev, src), (
            '%s appends %s without a membership check, so a refresh inflates '
            'the funnel' % (rel, ev))


def test_base_template_still_drains_the_queue():
    """The queue is only useful if base.html pops and fires it."""
    src = _read('templates/base.html')
    assert "session.pop('fb_events'" in src
    assert "fbq('track'" in src
