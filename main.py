#!/usr/bin/env python3
"""
DailyNest - Your Family Command Center
Main orchestrator that coordinates all components.

Usage:
    python main.py                  # Run the full digest workflow once
    python main.py --test           # Run with sample emails (no Gmail)
    python main.py --schedule       # Run scheduler (daily at configured time)
    python main.py --server         # Run web server only
    python main.py --server-bg      # Run scheduler + web server together
"""

import argparse
import sys
import threading
from datetime import datetime
from pathlib import Path

import yaml
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

from database import Database
from gmail_client import GmailClient
from claude_parser import ClaudeParser
from calendar_client import CalendarClient
from digest_sender import DigestSender
from smart_scanner import SmartScanner


def load_config():
    """Load configuration from config.yaml."""
    config_path = Path(__file__).parent / "config.yaml"
    if not config_path.exists():
        print(f"Error: config.yaml not found at {config_path}")
        print("Please copy config.yaml.example to config.yaml and edit it.")
        sys.exit(1)

    with open(config_path) as f:
        return yaml.safe_load(f)


def run_digest(config: dict, use_test_emails: bool = False, smart_mode: bool = True):
    """
    Run the full digest workflow:
    1. Fetch emails from Gmail (or use test data)
    2. Filter for unprocessed emails (or use AI to identify kid-related)
    3. Parse with Claude
    4. Send digest email
    """
    print(f"\n{'='*50}")
    print(f"DailyNest Digest Run - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}\n")

    db = Database()

    if use_test_emails:
        print("Using test emails (not connecting to Gmail)...")
        from sample_emails import get_sample_emails
        emails = get_sample_emails()
        gmail_client = None
    elif smart_mode:
        print("Smart Mode: AI will auto-detect kid-related emails...")
        gmail_client = GmailClient()
        scanner = SmartScanner(
            gmail_client=gmail_client,
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514')
        )
        emails = scanner.scan(hours_back=config.get('scan_hours', 24))
    else:
        print("Connecting to Gmail...")
        gmail_client = GmailClient()
        print("Fetching emails from the past", config.get('scan_hours', 24), "hours...")

        emails = gmail_client.fetch_emails(
            hours_back=config.get('scan_hours', 24),
            watched_senders=config.get('watched_senders', []),
            watched_subjects=config.get('watched_subjects', []),
            watched_body_phrases=config.get('watched_body_phrases', []),
            subject_keywords=config.get('subject_keywords', [])
        )

    print(f"Found {len(emails)} matching emails")

    # Filter out already-processed emails
    new_emails = []
    for email in emails:
        if not db.is_email_processed(email['id']):
            new_emails.append(email)
        else:
            print(f"  Skipping already-processed: {email.get('subject', 'No subject')[:50]}")

    print(f"{len(new_emails)} new emails to process")

    if not new_emails and not use_test_emails:
        print("\nNo new emails to process. Sending 'all quiet' digest.")
        # Still send a digest even if no new emails
        parsed_data = {
            'events': [],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'summary': 'No new school emails in the past 24 hours. Enjoy the quiet!'
        }
    else:
        # Parse emails with Claude
        print("\nParsing emails with Claude...")
        # Extract first name from email for personalized greeting
        user_email = config.get('user_email', '')
        user_name = user_email.split('@')[0].split('.')[0].capitalize() if user_email else None
        parser = ClaudeParser(
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514'),
            user_name=user_name
        )

        emails_to_parse = new_emails if new_emails else emails
        parsed_data = parser.parse_emails(emails_to_parse)

        print(f"\nExtracted:")
        print(f"  - {len(parsed_data.get('events', []))} events")
        print(f"  - {len(parsed_data.get('action_items', []))} action items")
        print(f"  - {len(parsed_data.get('schedule_changes', []))} schedule changes")
        print(f"  - {len(parsed_data.get('items_to_bring', []))} items to bring")

    # Mark emails as processed
    for email in new_emails:
        db.mark_email_processed(
            email['id'],
            email.get('subject', ''),
            email.get('sender', '')
        )

    # Send digest email
    print("\nPreparing digest email...")

    if use_test_emails and gmail_client is None:
        print("\n[TEST MODE] Would send digest email to:", config.get('user_email'))
        print("\nDigest Summary:")
        print(parsed_data.get('summary', 'No summary'))
        print("\nTo test with real email sending, run without --test flag")

        # Still save the HTML for preview
        preview_path = Path(__file__).parent / "data" / "digest_preview.html"
        # Create a mock sender just to generate HTML

        class MockGmail:
            def send_email(self, to, subject, html_body, text_body=None):
                with open(preview_path, 'w') as f:
                    f.write(html_body)
                print(f"\nDigest preview saved to: {preview_path}")

        mock_sender = DigestSender(
            MockGmail(),
            config.get('web_server', {}).get('base_url', 'http://localhost:5000'),
            db
        )
        mock_sender.generate_and_send(
            config.get('user_email', 'test@example.com'),
            parsed_data,
            len(emails_to_parse)
        )
    else:
        if gmail_client is None:
            gmail_client = GmailClient()

        sender = DigestSender(
            gmail_client,
            config.get('web_server', {}).get('base_url', 'http://localhost:5000'),
            db
        )

        sender.generate_and_send(
            config.get('user_email'),
            parsed_data,
            len(new_emails) if new_emails else len(emails)
        )

        print(f"Digest sent to {config.get('user_email')}")

    # Cleanup old records
    db.cleanup_old_records(days=30)

    print(f"\n{'='*50}")
    print("Digest run complete!")
    print(f"{'='*50}\n")

    return parsed_data


def run_digest_for_user(user_id: str, recipient_emails: list = None):
    """
    Run the digest workflow for a specific multi-user platform user.
    Uses their OAuth credentials and recipients from the database.
    """
    from auth import get_user_credentials
    from token_manager import TokenManager

    config = load_config()
    db = Database()

    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")

    # Build recipient list
    if not recipient_emails:
        recipients = db.get_user_recipients(user_id)
        recipient_emails = [r['email'] for r in recipients]
        user_email = user.get('email')
        if user_email and user_email not in recipient_emails:
            recipient_emails.insert(0, user_email)

    if not recipient_emails:
        raise ValueError("No recipients configured")

    # Get user's Gmail client with their OAuth credentials
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f"Could not load OAuth credentials for user {user_id}. Please re-authenticate.")

    from googleapiclient.discovery import build
    from gmail_client import GmailClient

    # Build a GmailClient without running __init__ (which tries file-based auth).
    # Set every attribute that __init__ normally sets so downstream code never
    # hits an AttributeError.
    gmail_client = GmailClient.__new__(GmailClient)
    gmail_client.credentials_dir = None
    gmail_client.creds = creds
    gmail_client.service = build('gmail', 'v1', credentials=creds)

    # Smart scan
    scanner = SmartScanner(
        gmail_client=gmail_client,
        model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514')
    )
    emails = scanner.scan(hours_back=config.get('scan_hours', 24))
    print(f"Found {len(emails)} kid-related emails for user {user.get('email')}")

    # Filter already-processed
    new_emails = [e for e in emails if not db.is_email_processed(e['id'], user_id)]
    print(f"{len(new_emails)} new emails to process")

    if not new_emails:
        parsed_data = {
            'events': [], 'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
            'summary': 'No new school emails in the past 24 hours. Enjoy the quiet!'
        }
    else:
        user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
        parser = ClaudeParser(
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514'),
            user_name=user_name
        )
        parsed_data = parser.parse_emails(new_emails)

    # Mark as processed
    for email in new_emails:
        db.mark_email_processed(email['id'], email.get('subject', ''), email.get('sender', ''), user_id)

    # Send digest
    base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')
    sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
    sender.generate_and_send(recipient_emails, parsed_data, len(new_emails))

    print(f"Digest sent to {recipient_emails}")
    db.cleanup_old_records(days=30)
    return parsed_data


def run_scheduler(config: dict):
    """Run the scheduler to send digests at the configured time."""
    digest_config = config.get('digest', {})
    send_time = digest_config.get('send_time', '19:00')
    timezone_str = digest_config.get('timezone', 'America/New_York')

    hour, minute = map(int, send_time.split(':'))
    tz = pytz.timezone(timezone_str)

    scheduler = BackgroundScheduler(timezone=tz)

    scheduler.add_job(
        func=lambda: run_digest(config),
        trigger=CronTrigger(hour=hour, minute=minute, timezone=tz),
        id='daily_digest',
        name='Daily DailyNest Digest',
        replace_existing=True
    )

    scheduler.start()

    print(f"Scheduler started!")
    print(f"Daily digest will be sent at {send_time} {timezone_str}")
    print("Press Ctrl+C to stop\n")

    return scheduler


def run_server(config: dict):
    """Run the web server for calendar confirmations."""
    from web_server import run_server as start_flask
    web_config = config.get('web_server', {})
    start_flask(
        host=web_config.get('host', '0.0.0.0'),
        port=web_config.get('port', 5000),
        debug=False
    )


def run_server_with_scheduler(config: dict):
    """Run both web server and scheduler together."""
    # Start scheduler in background
    scheduler = run_scheduler(config)

    # Run web server in main thread
    try:
        run_server(config)
    except KeyboardInterrupt:
        scheduler.shutdown()
        print("\nShutdown complete.")


def main():
    parser = argparse.ArgumentParser(
        description='DailyNest - Your Family Command Center',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                # Run digest once (now)
  python main.py --test         # Test with sample emails
  python main.py --schedule     # Run scheduler only
  python main.py --server       # Run web server only
  python main.py --server-bg    # Run both scheduler and server
        """
    )

    parser.add_argument(
        '--test',
        action='store_true',
        help='Use sample test emails instead of connecting to Gmail'
    )
    parser.add_argument(
        '--schedule',
        action='store_true',
        help='Run the scheduler (sends digest at configured time daily)'
    )
    parser.add_argument(
        '--server',
        action='store_true',
        help='Run the web server only (for calendar confirmations)'
    )
    parser.add_argument(
        '--server-bg',
        action='store_true',
        help='Run web server and scheduler together'
    )
    parser.add_argument(
        '--no-smart',
        action='store_true',
        help='Disable smart mode (use whitelist filtering instead of AI detection)'
    )

    args = parser.parse_args()
    config = load_config()

    # Validate config
    if not config.get('user_email') or config.get('user_email') == 'your-email@gmail.com':
        print("Error: Please set your email address in config.yaml")
        sys.exit(1)

    if args.server_bg:
        run_server_with_scheduler(config)
    elif args.schedule:
        scheduler = run_scheduler(config)
        try:
            # Keep the main thread alive
            import time
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            scheduler.shutdown()
            print("\nScheduler stopped.")
    elif args.server:
        run_server(config)
    else:
        # Run digest once
        smart_mode = not args.no_smart
        run_digest(config, use_test_emails=args.test, smart_mode=smart_mode)


if __name__ == '__main__':
    main()
