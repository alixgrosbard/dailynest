"""Meta Conversions API (CAPI) — server-side conversion events.

Covers meta_capi.send_event (token gating, email hashing, event_id, fail-open)
and the billing.py wiring that fires StartTrial on checkout and Subscribe when
a trial converts to paid.
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import billing
import meta_capi


class _FakeResponse:
    def __init__(self, status_code=200, text='{}'):
        self.status_code = status_code
        self.text = text


@pytest.fixture
def no_token(monkeypatch):
    monkeypatch.delenv('META_CAPI_ACCESS_TOKEN', raising=False)


@pytest.fixture
def with_token(monkeypatch):
    monkeypatch.setenv('META_CAPI_ACCESS_TOKEN', 'tok_test_123')


# ---- send_event: token gating -------------------------------------------

def test_token_unset_returns_false_no_http(no_token, monkeypatch):
    calls = []
    monkeypatch.setattr(meta_capi.requests, 'post',
                        lambda *a, **k: calls.append((a, k)))
    result = meta_capi.send_event('StartTrial', event_id='sess_1',
                                  email='a@b.com')
    assert result is False
    assert calls == []


def test_token_empty_string_returns_false_no_http(monkeypatch):
    monkeypatch.setenv('META_CAPI_ACCESS_TOKEN', '   ')
    calls = []
    monkeypatch.setattr(meta_capi.requests, 'post',
                        lambda *a, **k: calls.append((a, k)))
    result = meta_capi.send_event('StartTrial', event_id='sess_1')
    assert result is False
    assert calls == []


# ---- send_event: happy path ---------------------------------------------

def test_token_set_posts_correct_url_hashed_email_event_id(with_token, monkeypatch):
    captured = {}

    def fake_post(url, params=None, json=None, timeout=None):
        captured['url'] = url
        captured['params'] = params
        captured['json'] = json
        captured['timeout'] = timeout
        return _FakeResponse(200)

    monkeypatch.setattr(meta_capi.requests, 'post', fake_post)

    result = meta_capi.send_event('StartTrial', event_id='sess_abc',
                                  email='  Parent@Example.COM ')
    assert result is True

    assert captured['url'] == (
        f"https://graph.facebook.com/v21.0/{meta_capi.PIXEL_ID}/events")
    assert captured['params'] == {'access_token': 'tok_test_123'}

    event = captured['json']['data'][0]
    assert event['event_name'] == 'StartTrial'
    assert event['event_id'] == 'sess_abc'
    assert event['action_source'] == 'website'
    assert isinstance(event['event_time'], int)

    expected_hash = hashlib.sha256('parent@example.com'.encode('utf-8')).hexdigest()
    assert event['user_data']['em'] == expected_hash


def test_no_email_omits_em_field(with_token, monkeypatch):
    captured = {}
    monkeypatch.setattr(meta_capi.requests, 'post',
                        lambda url, params=None, json=None, timeout=None:
                        captured.update(json=json) or _FakeResponse(200))
    result = meta_capi.send_event('Subscribe', event_id='sub_1:activated')
    assert result is True
    event = captured['json']['data'][0]
    assert 'em' not in event['user_data']


def test_non_2xx_returns_false(with_token, monkeypatch):
    monkeypatch.setattr(meta_capi.requests, 'post',
                        lambda *a, **k: _FakeResponse(400, 'bad request'))
    assert meta_capi.send_event('StartTrial', event_id='x') is False


# ---- send_event: fail-open ----------------------------------------------

def test_http_exception_returns_false_no_raise(with_token, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('network down')

    monkeypatch.setattr(meta_capi.requests, 'post', boom)
    # Must not raise.
    assert meta_capi.send_event('StartTrial', event_id='x',
                                email='a@b.com') is False


# ---- billing wiring -----------------------------------------------------

class _FakeDB:
    def __init__(self, user=None):
        self._user = user

    def update_user_billing(self, *a, **k):
        pass

    def get_user(self, user_id):
        return self._user

    def get_user_by_stripe_customer(self, customer_id):
        return self._user


@pytest.fixture
def capi_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(billing.meta_capi, 'send_event',
                        lambda event_name, **k: calls.append((event_name, k)) or True)
    return calls


def test_checkout_completed_fires_start_trial(capi_calls, monkeypatch):
    user = {'id': 'u1', 'email': 'buyer@example.com'}
    monkeypatch.setattr(billing, 'Database', lambda: _FakeDB(user))
    # Referral flow off so it no-ops.
    monkeypatch.setattr(billing.referral_codes, 'referral_flow_enabled',
                        lambda: False)

    billing._on_checkout_completed({
        'id': 'cs_test_123',
        'client_reference_id': 'u1',
        'customer': 'cus_1',
        'subscription': 'sub_1',
    })

    start_trials = [c for c in capi_calls if c[0] == 'StartTrial']
    assert len(start_trials) == 1
    _, kwargs = start_trials[0]
    assert kwargs['event_id'] == 'cs_test_123'
    assert kwargs['email'] == 'buyer@example.com'


def test_subscription_trial_to_active_fires_subscribe_once(capi_calls, monkeypatch):
    user = {'id': 'u1', 'email': 'buyer@example.com'}
    monkeypatch.setattr(billing, 'Database', lambda: _FakeDB(user))

    billing._on_subscription_updated(
        {'id': 'sub_9', 'customer': 'cus_1', 'status': 'active'},
        previous_attributes={'status': 'trialing'},
    )

    subs = [c for c in capi_calls if c[0] == 'Subscribe']
    assert len(subs) == 1
    _, kwargs = subs[0]
    assert kwargs['event_id'] == 'sub_9:activated'
    assert kwargs['email'] == 'buyer@example.com'


def test_subscription_already_active_no_change_fires_nothing(capi_calls, monkeypatch):
    user = {'id': 'u1', 'email': 'buyer@example.com'}
    monkeypatch.setattr(billing, 'Database', lambda: _FakeDB(user))

    # Routine update on an already-active sub: no status transition in the diff.
    billing._on_subscription_updated(
        {'id': 'sub_9', 'customer': 'cus_1', 'status': 'active'},
        previous_attributes={'default_payment_method': 'pm_new'},
    )

    assert [c for c in capi_calls if c[0] == 'Subscribe'] == []


def test_subscription_no_previous_attributes_fires_nothing(capi_calls, monkeypatch):
    user = {'id': 'u1', 'email': 'buyer@example.com'}
    monkeypatch.setattr(billing, 'Database', lambda: _FakeDB(user))

    billing._on_subscription_updated(
        {'id': 'sub_9', 'customer': 'cus_1', 'status': 'active'})

    assert [c for c in capi_calls if c[0] == 'Subscribe'] == []
