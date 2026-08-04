"""JUDGE_KEEPFLOOR_PAYMENT_MEDICAL — keep-only sweep floor for the two
wrong-hide classes the 2026-08-03 sweep retest found (43 accounts, 2,101
stored items, 315 would-hides hand-reviewed, ~5 wrong, 2 classes):

  1. PAYMENT OBLIGATIONS for enrolled programs.
  2. MEDICAL APPOINTMENTS for kids (incl. satellite rows: send records
     ahead, cancellation-notice window).

Positive cases use the real wrong-hide specimen titles. Negative cases pin
the conservative line: pet/vet medical, flights/travel (standing founder
rule: always stay hidden), retail promos, and open-invitation
register-and-pay marketing must NOT be floored. Flag OFF = behavior
identical to before (exact summary-dict assertion).

Deterministic — the judge is injected (judge_fn), no LLM.
"""
import uuid

import pytest

from database import Database
import judge_sweep as js


FOUNDER = 'alixgrosbard@gmail.com'

# The real wrong-hide specimens from the 2026-08-03 retest. The first three
# titles are verbatim; the two dermatology satellite rows are representative
# of the reviewed set (send-records-ahead + cancellation-notice window).
PAYMENT_SPECIMENS = [
    "Pay Caroline's Dynamo Girl installment of $1,002 to ECFS via Sawyer",
    "Enroll and pay for Sky Rink Fall scholarship by last eligible date",
]
MEDICAL_SPECIMENS = [
    "Isabel's appointment at Pediatric & Adolescent Med NYC",
    "Send records ahead of Isabel's dermatology appointment",
    "Give 24 hours cancellation notice for dermatology appointment",
]
ALL_SPECIMENS = PAYMENT_SPECIMENS + MEDICAL_SPECIMENS

# Corpus-backed negatives: the floor must NOT fire on any of these.
NEGATIVES = [
    # Molly is a dog — vet/pet medical is not kid medical (corpus specimen).
    "Proof of vaccinations for Molly (Parvo-Distemper, Bordetella, Rabies)",
    # Standing founder rule: flights/travel always stay hidden.
    "Emirates Flight DXB to JFK",
    # Correctly-hidden marketing (corpus specimen).
    "Purchase the Kids Bowl Free Family Pass at 51% off",
    # Plain retail promo.
    "Back to school sale: 30% off kids sneakers at the Nike store",
    # Open-invitation register-and-pay (corpus borderline, correctly hidden).
    "Register and pay $500 deposit for Ramah Berkshires Family Camp",
]


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'pmfloor.db'))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # The sibling floors + scope must not interfere with these assertions.
    for var in ('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', 'JUDGE_PARTICIPANT_FLOOR',
                'JUDGE_ACTIONABLE_FLOOR', 'JUDGE_FULFILL_FLOOR',
                'JUDGE_SWEEP_SCOPE', 'DURABLE_JUDGMENT_ENABLED'):
        monkeypatch.delenv(var, raising=False)


def _mk_user(db, kids=('Isabel', 'Caroline')):
    uid = db.create_user(FOUNDER, 'g-' + uuid.uuid4().hex[:8])
    for k in kids:
        db.add_child(uid, k)
    return uid


def _event(db, uid, title, child='Family', sender='office@example.org'):
    eid = str(uuid.uuid4())
    return db.add_pending_event(
        event_id=eid, title=title, start_time='2026-08-20',
        child_name=child, user_id=uid, source_sender=sender,
        source_email_id='src-' + eid[:6]) or eid


def _action(db, uid, task, child='Family'):
    iid = str(uuid.uuid4())
    return db.add_action_item(
        item_id=iid, task=task, user_id=uid, deadline='2026-08-20',
        child_name=child, source_email_id='srca-' + iid[:6]) or iid


def _drop_judge():
    def _fn(ent, kids, source_fetcher):
        return {'relevance': 'drop', 'self_sufficient': True}
    return _fn


def _hidden_titles(db, uid):
    return {r.get('title') or r.get('task')
            for r in (db.get_hidden_judge_relevance_rows(user_id=uid) or [])}


# ------------------------------------------------- unit: the reason function

def test_reason_fn_floors_all_specimens():
    for t in PAYMENT_SPECIMENS:
        assert js.payment_medical_keep_reason(
            t, kid_names=['Isabel', 'Caroline']) == 'payment_obligation', t
    for t in MEDICAL_SPECIMENS:
        assert js.payment_medical_keep_reason(
            t, kid_names=['Isabel', 'Caroline']) == 'medical_appointment', t


def test_reason_fn_refuses_all_negatives():
    for t in NEGATIVES:
        assert js.payment_medical_keep_reason(
            t, kid_names=['Isabel', 'Caroline']) == '', t


def test_reason_fn_bnpl_installment_marketing_not_floored():
    # Retail "pay in N interest-free installments" must not ride the strong
    # 'installment' token into a keep.
    assert js.payment_medical_keep_reason(
        "Pay in 4 interest-free installments on your camp store order") == ''


def test_reason_fn_boarding_school_not_travel_vetoed():
    # 'boarding pass' is the travel tell, not bare 'boarding'.
    assert js.payment_medical_keep_reason(
        "Pay boarding school tuition installment of $2,000") \
        == 'payment_obligation'


def test_reason_fn_provider_marketing_not_floored():
    assert js.payment_medical_keep_reason(
        "Book your child's dentist appointment today - new patients welcome") \
        == ''


def test_reason_fn_flight_never_floored_even_with_payment_words():
    # Tightened on purpose: a payment shape riding travel text stays unfloored.
    assert js.payment_medical_keep_reason(
        "Pay $1,200 balance due for Emirates flight to camp") == ''


def test_reason_fn_fail_open_on_garbage():
    assert js.payment_medical_keep_reason(None) == ''
    assert js.payment_medical_keep_reason(12345, description=object()) == ''


def test_flag_parse(monkeypatch):
    assert js._payment_medical_floor_enabled() is False
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', '1')
    assert js._payment_medical_floor_enabled() is True
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', 'off')
    assert js._payment_medical_floor_enabled() is False


# ------------------------------------------------- sweep end-to-end, flag ON

def test_flag_on_specimens_floored_not_hidden(db, monkeypatch):
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', '1')
    uid = _mk_user(db)
    for t in ALL_SPECIMENS:
        _event(db, uid, t)
    s = js.sweep_user(db, uid, FOUNDER, judge_fn=_drop_judge())
    assert s['reviewed'] == 5
    assert s['hidden'] == 0 and s['would_hide'] == 0
    assert s['payment_medical_floor_kept'] == 5
    assert s['kept'] == 5
    assert _hidden_titles(db, uid) == set()


def test_flag_on_action_kind_floored(db, monkeypatch):
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', '1')
    uid = _mk_user(db)
    _action(db, uid, PAYMENT_SPECIMENS[0])
    s = js.sweep_user(db, uid, FOUNDER, judge_fn=_drop_judge())
    assert s['hidden'] == 0 and s['payment_medical_floor_kept'] == 1


def test_flag_on_negatives_still_hidden(db, monkeypatch):
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', '1')
    uid = _mk_user(db)
    for t in NEGATIVES:
        _event(db, uid, t)
    s = js.sweep_user(db, uid, FOUNDER, judge_fn=_drop_judge())
    assert s['payment_medical_floor_kept'] == 0
    assert s['hidden'] == len(NEGATIVES)
    assert _hidden_titles(db, uid) == set(NEGATIVES)


def test_floor_never_creates_a_drop(db, monkeypatch):
    # Keep-only: a 'show' verdict on a specimen stays a plain keep, the floor
    # counter does not move (it is only consulted on a drop).
    monkeypatch.setenv('JUDGE_KEEPFLOOR_PAYMENT_MEDICAL', '1')
    uid = _mk_user(db)
    _event(db, uid, ALL_SPECIMENS[0])

    def _show(ent, kids, source_fetcher):
        return {'relevance': 'show', 'self_sufficient': True}
    s = js.sweep_user(db, uid, FOUNDER, judge_fn=_show)
    assert s['hidden'] == 0 and s['kept'] == 1
    assert s['payment_medical_floor_kept'] == 0


# ------------------------------------------------ sweep end-to-end, flag OFF

def test_flag_off_summary_identical_to_before(db):
    # Fixed input set, flag unset: every specimen is hidden exactly as before
    # the floor existed, and the summary dict is exactly the pre-change values
    # (the new counter exists and is 0, mirroring the sibling floor counters).
    uid = _mk_user(db)
    for t in ALL_SPECIMENS:
        _event(db, uid, t)
    s = js.sweep_user(db, uid, FOUNDER, judge_fn=_drop_judge())
    hide_items = s.pop('hide_items')
    assert s == {'reviewed': 5, 'hidden': 5, 'kept': 0, 'errors': 0,
                 'would_hide': 5, 'fulfill_floor_kept': 0,
                 'actionable_floor_kept': 0, 'participant_floor_kept': 0,
                 'payment_medical_floor_kept': 0,
                 'registered_kid_kept': 0, 'no_body_kept': 0}
    # hide_items order is thread-pool nondeterministic; compare as a set.
    assert {h['title'] for h in hide_items} == set(ALL_SPECIMENS)
    assert _hidden_titles(db, uid) == set(ALL_SPECIMENS)
