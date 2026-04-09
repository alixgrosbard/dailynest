"""
Email sending service for DailyNest.
Uses Resend API to send digest emails instead of user's Gmail.
"""

import os
import requests


RESEND_API_URL = 'https://api.resend.com/emails'
FROM_EMAIL = os.environ.get('FROM_EMAIL', 'digest@dailynest.io')
FROM_NAME = os.environ.get('FROM_NAME', 'DailyNest')


def send_email(to: str, subject: str, html_body: str, text_body: str = None,
               extra_headers: dict = None):
    """Send an email via Resend API.

    Raises an exception if the send fails so callers can handle/log it.
    """
    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        raise RuntimeError(
            "RESEND_API_KEY not set. Cannot send email. "
            "Set this environment variable on Render."
        )

    payload = {
        'from': f'{FROM_NAME} <{FROM_EMAIL}>',
        'to': [to],
        'subject': subject,
        'html': html_body,
        'reply_to': 'hi@dailynest.io',
    }

    if text_body:
        payload['text'] = text_body

    if extra_headers:
        payload['headers'] = extra_headers

    response = requests.post(
        RESEND_API_URL,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        json=payload,
        timeout=30,
    )

    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"Resend API error {response.status_code}: {response.text}"
        )

    print(f"Email sent to {to} via Resend (subject: {subject[:50]})")
