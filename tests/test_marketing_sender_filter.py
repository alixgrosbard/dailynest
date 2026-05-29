"""Tests for _is_marketing_sender_domain in web_server.py.

Heather 2026-05-28: oes.bloomingdales.com proposed as Charles binding
with share=1.0, distinct_emails=5. False positive — the "oes." prefix
marks Bloomingdale's transactional/marketing subdomain. Auto-binding
would have routed ALL future Bloomingdale's emails to Charles.

These tests lock the prefix + commercial-domain rejections.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from web_server import _is_marketing_sender_domain


# ----- Heather's exact case ---------------------------------------

def test_oes_bloomingdales_rejected():
    """The exact false positive from Heather's aggregator dry-run."""
    assert _is_marketing_sender_domain('oes.bloomingdales.com') is True


# ----- Subdomain prefix patterns ----------------------------------

def test_email_prefix_rejected():
    assert _is_marketing_sender_domain('email.target.com') is True
    assert _is_marketing_sender_domain('email.example-shop.com') is True


def test_mail_prefix_rejected():
    assert _is_marketing_sender_domain('mail.amazon.com') is True


def test_noreply_prefix_rejected():
    assert _is_marketing_sender_domain('noreply.amazonses.com') is True
    assert _is_marketing_sender_domain('no-reply.example.com') is True


def test_newsletter_prefix_rejected():
    assert _is_marketing_sender_domain('newsletter.somecompany.com') is True


def test_promo_prefix_rejected():
    assert _is_marketing_sender_domain('promo.target.com') is True
    assert _is_marketing_sender_domain('promotions.example.com') is True


# ----- Commercial domain match (root) -----------------------------

def test_amazon_rejected_root():
    assert _is_marketing_sender_domain('amazon.com') is True


def test_amazonses_rejected_root():
    assert _is_marketing_sender_domain('amazonses.com') is True


def test_paperlesspost_rejected_root():
    """Per-host invite platforms — actual content is from the named
    party (e.g. 'Farah Khan via paperlesspost.com'), so binding the
    domain itself is meaningless."""
    assert _is_marketing_sender_domain('paperlesspost.com') is True


def test_commercial_subdomain_rejected():
    """*.amazon.com should also be rejected via root-match."""
    assert _is_marketing_sender_domain('marketing.amazon.com') is True
    assert _is_marketing_sender_domain('foo.bar.amazon.com') is True


# ----- Real institutional senders pass ----------------------------

def test_ecfs_org_accepted():
    """School institutional senders MUST pass — these are exactly
    what we want to auto-bind."""
    assert _is_marketing_sender_domain('ecfs.org') is False


def test_brearley_org_accepted():
    assert _is_marketing_sender_domain('brearley.org') is False


def test_personal_gmail_accepted():
    """gmail.com is rejected separately via SENDER_BINDING_PERSONAL_
    DOMAINS — the marketing function itself just returns False here."""
    assert _is_marketing_sender_domain('gmail.com') is False


# ----- Edge cases -------------------------------------------------

def test_empty_input_returns_false():
    assert _is_marketing_sender_domain('') is False
    assert _is_marketing_sender_domain(None) is False


def test_case_insensitive():
    """Domains stored lowercase by extract_sender_domain, but defense
    in depth — function must handle uppercase input too."""
    assert _is_marketing_sender_domain('OES.BLOOMINGDALES.COM') is True
    assert _is_marketing_sender_domain('Mail.Amazon.Com') is True
