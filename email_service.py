"""
Email sending service for DailyNest.
Uses SendGrid API to send digest emails instead of user's Gmail.
"""

import os
import requests


SENDGRID_API_URL = 'https://api.sendgrid.com/v3/mail/send'
FROM_EMAIL = os.environ.get('FROM_EMAIL', 'digest@dailynest.io')
FROM_NAME = os.environ.get('FROM_NAME', 'DailyNest')


def send_email(to: str, subject: str, html_body: str, text_body: str = None,
               extra_headers: dict = None):
    """Send an email via SendGrid API.

    Raises an exception if the send fails so callers can handle/log it.
    """
    api_key = os.environ.get('SENDGRID_API_KEY')
    if not api_key:
        raise RuntimeError(
            "SENDGRID_API_KEY not set. Cannot send email. "
            "Set this environment variable on Render."
        )

    # Build the mail payload
    payload = {
        'personalizations': [{'to': [{'email': to}]}],
        'from': {'email': FROM_EMAIL, 'name': FROM_NAME},
        'subject': subject,
        'content': [],
    }

    if text_body:
        payload['content'].append({'type': 'text/plain', 'value': text_body})
    payload['content'].append({'type': 'text/html', 'value': html_body})

    # Add custom headers (List-Unsubscribe, etc.)
    if extra_headers:
        headers_list = [{'key': k, 'value': v} for k, v in extra_headers.items()]
        payload['headers'] = {k: v for k, v in extra_headers.items()}

    # Reply-to so users can respond
    payload['reply_to'] = {'email': 'hi@dailynest.io', 'name': 'DailyNest Support'}

    response = requests.post(
        SENDGRID_API_URL,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        json=payload,
        timeout=30,
    )

    if response.status_code not in (200, 201, 202):
        raise RuntimeError(
            f"SendGrid API error {response.status_code}: {response.text}"
        )

    print(f"Email sent to {to} via SendGrid (subject: {subject[:50]})")
