"""September audit Wave-2 FIX 6 (composition pair / finding #7):

_exclude_own_emails
  (a) whitelists a parent's self-forwarded flyer (subject starts 'Fwd:'/'FW:')
      past the SENT-label / self-sender drop — the parent's explicit hand-off; and
  (b) records EVERY own-email exclusion into capture_log via
      self._own_email_verdicts (verdict 'dropped', tier 'own_email') so a dropped
      self-send is visible to the recall net + watchdog instead of zero-trace.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner


def _scanner(self_email='parent@gmail.com'):
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail, user_id='u1', db=MagicMock())
        s.client = MagicMock()
    s._self_email_cache = self_email  # skip DB
    return s


def _email(eid, sender, subject, labels=None):
    return {'id': eid, 'sender': sender, 'subject': subject,
            'labelIds': labels or []}


def test_self_forward_via_sent_label_is_kept():
    s = _scanner()
    e = _email('f1', 'parent@gmail.com', 'Fwd: PTA Fall Picnic flyer',
               labels=['SENT'])
    kept = s._exclude_own_emails([e])
    assert e in kept
    # And it was NOT recorded as a drop.
    assert 'f1' not in getattr(s, '_own_email_verdicts', {})


def test_self_forward_case_and_fw_prefix_kept():
    s = _scanner()
    e1 = _email('f2', 'parent@gmail.com', 'FW: school calendar', labels=['SENT'])
    e2 = _email('f3', 'parent@gmail.com', 'fwd: order form', labels=['SENT'])
    kept = s._exclude_own_emails([e1, e2])
    assert e1 in kept and e2 in kept


def test_plain_self_send_without_fwd_still_excluded_and_logged():
    """A non-forward self-send (no Fwd:/FW:) is still a feedback-loop drop, now
    with a capture_log trace."""
    s = _scanner()
    e = _email('f4', 'parent@gmail.com', 'grocery list', labels=['SENT'])
    kept = s._exclude_own_emails([e])
    assert e not in kept
    v = s._own_email_verdicts.get('f4')
    assert v is not None
    assert v[0] == 'dropped' and v[1] == 'own_email'
    assert v[2] == 'sent_label'


def test_dailynest_brand_send_excluded_even_if_forwarded():
    """A DailyNest digest we forwarded to ourselves is still our own send — the
    brand marker wins over the Fwd: whitelist to avoid a feedback loop."""
    s = _scanner()
    e = _email('f5', 'digest@dailynest.io', 'Fwd: Your DailyNest digest',
               labels=['SENT'])
    kept = s._exclude_own_emails([e])
    assert e not in kept
    assert s._own_email_verdicts['f5'][1] == 'own_email'


def test_normal_school_email_untouched():
    s = _scanner()
    e = _email('f6', 'office@school.org', 'Picture Day is Sept 12', labels=[])
    kept = s._exclude_own_emails([e])
    assert e in kept
    assert 'f6' not in getattr(s, '_own_email_verdicts', {})
