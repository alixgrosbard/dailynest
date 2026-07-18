"""FIX 2 (September audit finding #2) — Tier 2.05 transactional-subject
demotion.

The retail order/shipping/receipt regex (Tier 2.05) historically outranked
every positive tier, so a September school/aftercare bill dressed in commerce
phrasing ('Your invoice - Fall tuition due Sept 5', 'Payment received - Fall
aftercare deposit') was dropped BEFORE Tier 3/3.5/4 could rescue it — even from
the family's own school domain.

Fix: before dropping on the transactional regex, exempt when the email carries
a positive school/kid/keyword signal:
  (a) sender domain matches a registered school / trust-floor (program) token,
  (b) a registered kid's name appears in sender/subject/snippet,
  (c) an AUTO_INCLUDE keyword ('tuition', 'aftercare', ...) is in subject/snippet.
For no-info families (a)+(b) are empty, so (c) is the one that protects them.
Pure commerce ('Your order confirmation' from amazon) has none and still drops.
"""
import re
from unittest.mock import MagicMock, patch

from smart_scanner import SmartScanner


def _scanner():
    gmail = MagicMock(); gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail)
        s.client = MagicMock()
    s.user_id = 'u-1'
    db = MagicMock()
    db.list_learned_senders.return_value = []
    db.get_blocked_senders.return_value = []
    db.get_blocked_domains.return_value = []
    db.get_user_children.return_value = []
    s.db = db
    return s


def _compile_kid(name):
    return re.compile(r'\b' + re.escape(name.lower()) + r'\b', re.I)


_CTX_EMPTY = {
    'school_compressed_forms': [], 'trust_floor_forms': [],
    'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
    'school_strings_raw': [], 'activities': [],
}
_CTX_SCHOOL = {
    'school_compressed_forms': ['brooklynfriends'],
    'trust_floor_forms': ['brooklynfriends'],
    'safe_kid_name_pattern': None, 'common_kid_name_pattern': None,
    'school_strings_raw': ['Brooklyn Friends School'], 'activities': [],
}
_CTX_KID = dict(_CTX_EMPTY, safe_kid_name_pattern=_compile_kid('margot'))


def _run(email, ctx):
    s = _scanner()
    with patch.object(SmartScanner, '_load_user_context', return_value=ctx):
        auto, needs = s._keyword_pre_filter([email])
    return s, auto, needs


# ---------------------------------------------------------------------------
# (c) keyword exemption — the no-info-family protection.
# ---------------------------------------------------------------------------
def test_tuition_invoice_survives_transactional_drop_for_no_info_family():
    """'Your invoice - Fall tuition due Sept 5' from a family with NO kid info:
    the transactional regex matches 'your invoice', but 'tuition' is an
    AUTO_INCLUDE keyword, so it is EXEMPTED from the drop. It then rescues at
    Tier 4 (auto-include keyword) rather than being lost — the key guarantee is
    it is NOT dropped at Tier 2.05."""
    email = {'id': 't1', 'sender': 'Billing <billing@newschool.org>',
             'subject': 'Your invoice - Fall tuition due Sept 5',
             'snippet': 'Fall tuition is due September 5.', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_EMPTY)
    # Reached the digest one way or the other (auto-include or AI), never dropped.
    assert 't1' in auto or email in needs
    assert s._capture_verdicts.get('t1', (None,))[0] != 'dropped'


def test_aftercare_payment_survives_transactional_drop_for_no_info_family():
    """'Payment received - Fall aftercare deposit': 'aftercare' is AUTO_INCLUDE,
    so the transactional drop is exempted; it survives (Tier 4 auto-include)."""
    email = {'id': 't2', 'sender': 'Program <office@enrichment.org>',
             'subject': 'Payment received - Fall aftercare deposit',
             'snippet': 'Your aftercare schedule is attached.', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_EMPTY)
    assert 't2' in auto or email in needs
    assert s._capture_verdicts.get('t2', (None,))[0] != 'dropped'


# ---------------------------------------------------------------------------
# Pure commerce still drops.
# ---------------------------------------------------------------------------
def test_order_confirmation_no_signal_still_drops():
    """No school/kid/keyword signal -> the transactional drop still fires. Uses
    a non-denylisted retailer so the drop is attributed to Tier 2.05 (amazon.com
    would drop one tier earlier at the vendor denylist)."""
    email = {'id': 't3', 'sender': 'Shop <auto-confirm@shopmart.com>',
             'subject': 'Your order confirmation',
             'snippet': 'Thanks for your order. It will arrive soon.',
             'labelIds': []}
    s, auto, needs = _run(email, _CTX_EMPTY)
    assert email not in needs
    assert 't3' not in auto
    assert s._capture_verdicts['t3'][1] == 'transactional_subject'


def test_retail_receipt_no_signal_still_drops():
    email = {'id': 't4', 'sender': 'Theory <receipts@theory.com>',
             'subject': 'Your receipt from Theory',
             'snippet': 'Your order total was $180.', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_EMPTY)
    assert email not in needs
    assert s._capture_verdicts['t4'][1] == 'transactional_subject'


# ---------------------------------------------------------------------------
# (a) school-token exemption and (b) kid-name exemption.
# ---------------------------------------------------------------------------
def test_school_domain_invoice_exempted_by_token():
    """A commerce-phrased invoice FROM the family's own registered school domain
    is exempted via the school token even with no keyword in the subject. It then
    auto-includes at Tier 3 (school domain) — the point is it is NOT dropped."""
    email = {'id': 't5',
             'sender': 'Business Office <office@brooklynfriends.org>',
             'subject': 'Your invoice is ready',
             'snippet': 'Please review your statement.', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_SCHOOL)
    assert 't5' in auto
    assert s._capture_verdicts['t5'][1] == 'school_token'


def test_kid_name_in_subject_exempts_transactional():
    """A registered kid's name in the subject exempts the transactional drop;
    the email then auto-includes at Tier 3.5 (kid name)."""
    email = {'id': 't6', 'sender': 'Studio <hi@somestudio.com>',
             'subject': "Your receipt - Margot's fall session",
             'snippet': 'Thanks!', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_KID)
    assert 't6' in auto
    assert s._capture_verdicts['t6'][1] == 'kid_name'


def test_kid_name_retail_receipt_no_kid_still_drops():
    """Same shape but the family has no kid named in it -> still drops."""
    email = {'id': 't7', 'sender': 'Studio <hi@somestudio.com>',
             'subject': 'Your receipt from the studio',
             'snippet': 'Thanks!', 'labelIds': []}
    s, auto, needs = _run(email, _CTX_KID)
    assert email not in needs
    assert s._capture_verdicts['t7'][1] == 'transactional_subject'
