"""The briefing has to say how to cancel, not only Unsubscribe.

Anne DiPiro (2026-08-20) replied to her daily briefing: "How do I cancel?"
The letter said Unsubscribe in 11px grey at the very bottom. That stops
emails. It does not stop billing. Cancel lives on /settings/account
(Cancel my subscription → Stripe). A co-parent must never get that link.
"""
from datetime import datetime, timedelta
import os

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _capture_sends(monkeypatch):
    import email_service
    sent = []

    def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                   from_email=None, from_name=None, idempotency_key=None):
        sent.append({'to': to, 'html': html_body, 'text': text_body})
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    return sent


def _parsed():
    # Tomorrow, so the past-dated filter cannot empty the briefing into
    # quiet-start (that letter has a different footer).
    day = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
    return {
        'summary': 'Picture day tomorrow.',
        'events': [{
            'title': 'Picture Day', 'date': day, 'child': 'Catherine',
            'location': 'OLA', 'all_day': True,
            'source_subject': 'Picture Day',
        }],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _run(db, uid, to_emails, monkeypatch):
    from digest_sender import DigestSender
    # A prior send keeps quiet-start from replacing this letter.
    db.log_digest(1, 1, 'prior digest', user_id=uid)
    sent = _capture_sends(monkeypatch)
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=db, user_id=uid)
    sender.generate_and_send(to_emails, _parsed(), 3)
    return sent


def _by_addr(sent, addr):
    for s in sent:
        if s['to'] == addr:
            return s
    raise AssertionError(f'no send for {addr}: {[s["to"] for s in sent]}')


class TestHolderBriefingNamesCancel:
    def test_holder_footer_says_cancel_anytime(self, temp_db, monkeypatch):
        uid = temp_db.create_user('anne@example.com', 'g-anne', 'Anne')
        sent = _run(temp_db, uid, ['anne@example.com'], monkeypatch)
        html = _by_addr(sent, 'anne@example.com')['html']
        assert '>Unsubscribe</a>' in html
        assert 'Cancel anytime' in html
        assert 'https://dailynest.io/settings/account' in html
        assert html.index('Unsubscribe') < html.index('Cancel anytime')

    def test_cancel_link_is_the_account_page_not_unsubscribe(self, temp_db,
                                                             monkeypatch):
        from digest_sender import cancel_anytime_footer_html
        uid = temp_db.create_user('anne2@example.com', 'g-anne2', 'Anne')
        sent = _run(temp_db, uid, ['anne2@example.com'], monkeypatch)
        html = _by_addr(sent, 'anne2@example.com')['html']
        snippet = cancel_anytime_footer_html('https://dailynest.io')
        assert snippet in html
        assert '/settings/account' in snippet
        assert '/unsubscribe' not in snippet


class TestRecipientCopyDoesNotOfferToCancel:
    def test_coparent_does_not_get_cancel_anytime(self, temp_db, monkeypatch):
        uid = temp_db.create_user('holder@example.com', 'g-h', 'Holder')
        temp_db.add_recipient(uid, 'coparent@example.com', 'Ricky')
        sent = _run(temp_db, uid,
                    ['holder@example.com', 'coparent@example.com'],
                    monkeypatch)
        holder = _by_addr(sent, 'holder@example.com')['html']
        recip = _by_addr(sent, 'coparent@example.com')['html']
        assert 'Cancel anytime' in holder
        assert 'Cancel anytime' not in recip
        assert '/settings/account' not in recip


class TestFaqAnswersHowToCancel:
    def test_question_is_on_the_page_and_in_jsonld(self):
        src = _read('templates/faq.html')
        assert src.count('How do I cancel?') >= 2
        assert 'Cancel my subscription' in src
        assert 'hi@dailynest.io' in src
        assert 'from your Settings' not in src
        assert 'from Settings' not in src
