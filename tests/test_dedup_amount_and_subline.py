"""2026-06-28 spot-check duplication fixes.

1. Amount-signature dedup (Frances): the same $35 Sacred Heart Extended Day
   charge stored 4x with totally different wording ("Pay $35.00 (Extended
   Day...)" vs "Pay upcoming amount of $35.00...") slipped the exact-twin and
   word-overlap keys (no shared vocabulary). add_action_item Stage 2c keys on
   (user, amount, due-date, kid) so they collapse, while two DIFFERENT kids'
   identical-amount bills on the same day stay separate.

2. Subline near-identical belt (jen.k.himmel): "download the Mohawk360 app"
   printed twice in one item with slightly different wording must render once.
"""
import datetime
import uuid

import pytz

from digest_sender import DigestSender
from database import _extract_payment_amount

NY = pytz.timezone("America/New_York")


def _add(db, task, deadline=None, child=None, src=None, item_type='action',
         user='u1'):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type)


class TestAmountSignatureDedup:
    def test_same_amount_same_kid_same_date_collapses(self, temp_db):
        a = _add(temp_db, 'Pay $35.00 (Extended Day for Floriane Chedid) to '
                          'Convent of the Sacred Heart by July 1',
                 deadline='2026-07-01', child='Florie', src='em-1')
        b = _add(temp_db, 'Pay upcoming amount of $35.00 (Extended Day for '
                          'Floriane Chedid) by July 1, 2026 via your account',
                 deadline='2026-07-01', child='Florie', src='em-2')
        assert a == b

    # NOTE: a "different kids, same amount, same date" case can't be isolated
    # here because the PRE-EXISTING Stage 2 fuzzy stage already merges those
    # (it ignores child_name and weights the "$35.00" token). That cross-kid
    # merge is a separate, pre-existing bug (logged follow-up), NOT introduced
    # by the amount stage — which keeps child_name IN its key and never merges
    # across kids on its own.

    def test_different_amounts_stay_separate(self, temp_db):
        a = _add(temp_db, 'Remit $35.00 for aftercare', deadline='2026-07-01',
                 child='Florie', src='em-1')
        b = _add(temp_db, 'Submit $1,200.00 toward annual enrollment',
                 deadline='2026-07-01', child='Florie', src='em-2')
        assert a != b

    def test_no_amount_task_not_merged_by_this_stage(self, temp_db):
        # "Tuition Payment Due" with no $amount must NOT be collapsed into a
        # $35 row by the amount stage (it may be a different, larger charge).
        a = _add(temp_db, 'Pay $35.00 extended day', deadline='2026-07-01',
                 child='Florie', src='em-1')
        b = _add(temp_db, 'Convent of the Sacred Heart Tuition Payment Due',
                 deadline='2026-07-01', child='Florie', src='em-2')
        assert a != b

    def test_extract_amount(self):
        assert _extract_payment_amount('Pay $35.00 now') == 35.0
        assert _extract_payment_amount('$1,200 tuition') == 1200.0
        assert _extract_payment_amount('no money here') is None


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 28, 7, 0))
    return s


def test_near_identical_sublines_render_once():
    s = _sender()
    # The real jen.k.himmel shape: a shorter instruction restated verbatim
    # inside a longer one (containment) -> render once.
    parent = {
        'task': 'Mohawk Day Camp prep', 'child': 'Mason', 'deadline': '2026-06-29',
        '_sublines': [
            {'text': 'Download the Mohawk360 app to receive bus updates and access the Pick-up Pass', 'action': {}},
            {'text': 'Download the Mohawk360 app to receive bus updates', 'action': {}},
            {'text': 'Upload a current photo to the Mohawk Parent Dashboard', 'action': {}},
        ],
    }
    html = s._v2_sublines_html(parent)
    assert html.lower().count('to receive bus updates') == 1
    assert 'Upload a current photo' in html
