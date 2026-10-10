"""Meta Pixel signup checkpoints: queued once, fired once, with a stable id.

templates/base.html pops session['fb_events'] on the next HTML render and
fires each entry with fbq. Every route that marks a funnel step goes through
queue() so the rules live in one place (2026-10-09, tracking card):

  Lead              a NEW account exists (Google door or email door), once.
                    A returning customer signing in is not a lead.
  InitiateCheckout  the plan screen, the last step before a card or trial,
                    once per account. Not on the homepage button (a click is
                    not a checkout) and not again on a refresh.
  CompleteRegistration / StartTrial
                    the trial actually started: after Stripe for the card
                    path, at the finish line for the no-card path.

Each event carries a deterministic eventID built from the account id, so
Meta folds repeats of the same step into one, and a future server-side
(Conversions API) twin of the same step dedupes against the browser event.
"""

from typing import Optional

SESSION_KEY = 'fb_events'
SENT_KEY = 'fb_events_sent'

LEAD = 'Lead'
INITIATE_CHECKOUT = 'InitiateCheckout'
COMPLETE_REGISTRATION = 'CompleteRegistration'
START_TRIAL = 'StartTrial'

_PREFIX = {
    LEAD: 'lead',
    INITIATE_CHECKOUT: 'ic',
    COMPLETE_REGISTRATION: 'reg',
    START_TRIAL: 'trial',
}


def event_id(name: str, user_id) -> Optional[str]:
    """Stable id for one account's one step, or None without an account."""
    if not user_id or name not in _PREFIX:
        return None
    return f"{_PREFIX[name]}-{user_id}"


def _entry_name(entry) -> str:
    if isinstance(entry, dict):
        return entry.get('name') or ''
    return entry or ''


def queue(session, name: str, user_id=None, *, event_id_override=None,
          once_per_account: bool = False) -> bool:
    """Queue one Meta event for the next render. Returns True if queued.

    Never queues the same event name twice in one pending batch. With
    once_per_account, an event already fired for this account in this
    browser is not queued again (a refresh of the plan screen is not a
    second checkout).
    """
    try:
        if once_per_account and user_id:
            sent = session.get(SENT_KEY) or {}
            if user_id in (sent.get(name) or []):
                return False
        queued = list(session.get(SESSION_KEY) or [])
        if any(_entry_name(e) == name for e in queued):
            return False
        eid = event_id_override or event_id(name, user_id)
        queued.append({'name': name, 'event_id': eid} if eid else name)
        session[SESSION_KEY] = queued
        if once_per_account and user_id:
            sent = dict(session.get(SENT_KEY) or {})
            ids = list(sent.get(name) or [])
            ids.append(user_id)
            sent[name] = ids[-5:]
            session[SENT_KEY] = sent
        return True
    except Exception as e:  # tracking must never break signup
        print(f"[funnel-events] could not queue {name}: {e!r}")
        return False


def queue_trial_started(session, user_id, start_trial: bool, *,
                        start_trial_event_id=None) -> None:
    """The finish line: CompleteRegistration, plus StartTrial when the trial
    really started now (not a no-card subject adding a card weeks later)."""
    queue(session, COMPLETE_REGISTRATION, user_id, once_per_account=True)
    if start_trial:
        queue(session, START_TRIAL, user_id,
              event_id_override=start_trial_event_id)
