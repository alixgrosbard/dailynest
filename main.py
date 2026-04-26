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
import uuid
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

    if not emails and not use_test_emails:
        print("\nNo emails found. Sending 'all quiet' digest.")
        parsed_data = {
            'events': [],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'summary': 'No school emails in the past 24 hours. Enjoy the quiet!'
        }
    else:
        # Parse emails with Claude
        print("\nParsing emails with Claude...")
        user_email = config.get('user_email', '')
        user_name = user_email.split('@')[0].split('.')[0].capitalize() if user_email else None
        parser = ClaudeParser(
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514'),
            user_name=user_name
        )

        parsed_data = parser.parse_emails(emails)

        print(f"\nExtracted:")
        print(f"  - {len(parsed_data.get('events', []))} events")
        print(f"  - {len(parsed_data.get('action_items', []))} action items")
        print(f"  - {len(parsed_data.get('schedule_changes', []))} schedule changes")
        print(f"  - {len(parsed_data.get('items_to_bring', []))} items to bring")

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
            len(emails)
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
            len(emails)
        )

        print(f"Digest sent to {config.get('user_email')}")

    # Cleanup old records
    db.cleanup_old_records(days=30)

    print(f"\n{'='*50}")
    print("Digest run complete!")
    print(f"{'='*50}\n")

    return parsed_data


def run_digest_for_user(user_id: str, recipient_emails: list = None, job_id: str = None):
    """
    Run the digest workflow for a specific multi-user platform user.
    Uses their OAuth credentials and recipients from the database.

    If job_id is provided, updates the digest_jobs table with success/failure status.
    """
    from auth import get_user_credentials
    from token_manager import TokenManager

    config = load_config()
    db = Database()

    # If no job_id provided, create one so errors are always tracked
    if not job_id:
        job_id = db.create_digest_job(user_id, trigger_source='direct')

    try:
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
        gmail_client = GmailClient.__new__(GmailClient)
        gmail_client.credentials_dir = None
        gmail_client.creds = creds
        from google.auth.transport.requests import Request as AuthRequest
        import google_auth_httplib2, httplib2
        http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
        gmail_client.service = build('gmail', 'v1', http=http)

        # Smart scan
        scanner = SmartScanner(
            gmail_client=gmail_client,
            model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514')
        )
        emails = scanner.scan(hours_back=config.get('scan_hours', 24))
        print(f"Found {len(emails)} kid-related emails for user {user.get('email')}")

        if not emails:
            parsed_data = {
                'events': [], 'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
                'summary': 'No school emails in the past 24 hours. Enjoy the quiet!'
            }
        else:
            user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
            prefs = db.get_user_priorities(user_id)
            # Pass full child dicts (name + school + class + keywords) so the
            # parser can route school newsletters to the correct kid instead
            # of guessing.
            known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
            parser = ClaudeParser(
                model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514'),
                user_name=user_name,
                priorities=prefs.get('priorities'),
                watch_keywords=prefs.get('watch_keywords'),
                skip_topics=prefs.get('skip_topics'),
                known_children=known_children,
            )
            parsed_data = parser.parse_emails(emails)

            # Auto-discovery, three paths:
            #   1. PARSER-PROMOTED: any child name the parser already assigned
            #      to an event/action/item that's NOT in the registered list.
            #      Highest signal — the parser already saw context and decided.
            #   2. CLAUDE DISCOVERY: separate Claude call against institutional
            #      emails for names that even the parser didn't surface (rare).
            #   3. HISTORICAL: pending_events from past runs.
            # Before any of those, expire stale pending suggestions so a name
            # that's been ignored for 2+ weeks stops sitting at the top of
            # every digest.
            try:
                expired_count = db.expire_old_discovered_kids(user_id, days=14)
                if expired_count:
                    print(f"[Discovery] Auto-expired {expired_count} stale pending suggestion(s) for {user.get('email')}")
            except Exception as e:
                print(f"[Discovery] Expiry skipped (non-fatal): {e}")
            existing_names_lower = {(c['name'] or '').strip().lower()
                                    for c in known_children if c.get('name')}
            # Also skip the parent's OWN first name — they're the user, not a
            # kid. Without this, "Alix" mentions in inbox emails ("Hi Alix")
            # surfaced as a discovery suggestion for the parent's own account.
            user_first_name = (user.get('display_name') or '').strip().split()[0:1]
            if user_first_name:
                existing_names_lower.add(user_first_name[0].lower())
            try:
                from collections import Counter, defaultdict
                # Path 1 — promote parser-assigned names
                promoted_counts = Counter()
                promoted_subjects = defaultdict(list)
                promoted_schools = {}  # name -> first non-empty school inference
                bucket = (
                    parsed_data.get('events', [])
                    + parsed_data.get('action_items', [])
                    + parsed_data.get('schedule_changes', [])
                    + parsed_data.get('items_to_bring', [])
                )
                # Defensive: only promote names that came from institutional
                # source emails. If the parser ever misattributes an event
                # to a classmate's name (despite prompt rules saying not to),
                # we don't want that name surfacing as a child suggestion.
                from kid_discovery import PERSONAL_DOMAINS, INVITATION_DOMAINS
                import re as _re_inst
                def _source_is_institutional(it):
                    sender = (it.get('source_sender') or '').lower()
                    if not sender:
                        # No sender info — be conservative, don't promote
                        return False
                    m = _re_inst.search(r'@([\w.-]+)', sender)
                    if not m:
                        return False
                    domain = m.group(1).strip('>').strip()
                    if domain in PERSONAL_DOMAINS:
                        return False
                    if any(domain == d or domain.endswith('.' + d) for d in INVITATION_DOMAINS):
                        return False
                    return True

                for item in bucket:
                    raw = (item.get('child') or '').strip()
                    if not raw:
                        continue
                    if raw.lower() in ('family', 'both', 'unknown', ''):
                        continue
                    if raw.lower() in existing_names_lower:
                        continue
                    if not _source_is_institutional(item):
                        continue
                    promoted_counts[raw] += 1
                    subj = (item.get('source_subject_full')
                            or item.get('source_subject')
                            or item.get('title')
                            or item.get('task')
                            or '').strip()
                    if subj and subj not in promoted_subjects[raw]:
                        promoted_subjects[raw].append(subj)
                    # Cheap school inference from sender domain when available.
                    # SKIP personal email domains — a parent forwarding a school
                    # email from their gmail.com isn't telling us the kid goes
                    # to "Gmail". Better to leave inferred_school empty than to
                    # show meaningless labels like "from Gmail" in the digest.
                    sender = (item.get('source_sender') or '').lower()
                    if raw not in promoted_schools and sender:
                        from kid_discovery import PERSONAL_DOMAINS, INVITATION_DOMAINS
                        import re as _re
                        m = _re.search(r'@([\w.-]+)', sender)
                        if m:
                            domain = m.group(1).strip('>').strip()
                            is_personal = domain in PERSONAL_DOMAINS or any(
                                domain == d or domain.endswith('.' + d) for d in INVITATION_DOMAINS
                            )
                            if not is_personal:
                                # Pull the domain root word as a coarse label
                                label = domain.split('.')[0]
                                if label and label not in ('mail', 'no', 'noreply', 'info', 'admin'):
                                    promoted_schools[raw] = label.replace('-', ' ').title()

                for name, count in promoted_counts.items():
                    db.upsert_discovered_kid(
                        user_id=user_id,
                        name=name,
                        inferred_school=promoted_schools.get(name),
                        sample_subjects=promoted_subjects[name][:3],
                    )
                if promoted_counts:
                    print(f"[Discovery] Promoted {len(promoted_counts)} parser-assigned kid name(s) for {user.get('email')}: {list(promoted_counts.keys())}")

                # Path 2 — Claude discovery on institutional emails (covers
                # cases where the parser didn't pull out a kid name itself).
                # SKIP this path when Path 1 already produced suggestions:
                # in practice Path 1 covers the vast majority of cases, and
                # avoiding the extra Claude call (~30s) keeps the per-digest
                # latency safely under gunicorn's 240s worker timeout.
                discoveries = []
                if not promoted_counts:
                    from kid_discovery import discover_kids_from_emails
                    skip_set = existing_names_lower
                    discoveries = discover_kids_from_emails(emails, skip_set)
                    for d in discoveries:
                        db.upsert_discovered_kid(
                            user_id=user_id,
                            name=d['name'],
                            inferred_school=d.get('inferred_school'),
                            sample_subjects=d.get('sample_subjects') or [],
                        )
                    if discoveries:
                        print(f"[Discovery] Claude-found {len(discoveries)} additional suggestion(s) for {user.get('email')}")
                else:
                    print(f"[Discovery] Path 2 skipped (Path 1 already produced {len(promoted_counts)} suggestion(s))")

                # Path 3 — historical pending_events. Catches kids whose
                # names appeared in events from previous digest runs but
                # not in this 24h window. Without this path, a kid only
                # surfaces in suggestions if their name happens to land
                # in the most recent 24h of email.
                already_known = (
                    existing_names_lower
                    | {n.lower() for n in promoted_counts}
                    | {(d.get('name') or '').lower() for d in discoveries if d.get('name')}
                )
                historical_names = db.get_distinct_pending_child_names(user_id)
                historical_added = []
                for name in historical_names:
                    if name.lower() in already_known:
                        continue
                    # Pass empty sample_subjects so the settings UI doesn't
                    # render a fake "Past event: X's activities" line as if
                    # it were a real email subject. Mention_count starts at
                    # 1 (from the upsert default) which understates the
                    # historical evidence — the existence of the suggestion
                    # is signal enough.
                    db.upsert_discovered_kid(
                        user_id=user_id,
                        name=name,
                        inferred_school=None,  # we don't keep school context on pending_events
                        sample_subjects=[],
                    )
                    historical_added.append(name)
                if historical_added:
                    print(f"[Discovery] Historical pending_events surfaced {len(historical_added)} kid(s) for {user.get('email')}: {historical_added}")
            except Exception as e:
                print(f"[Discovery] Skipped (non-fatal): {e}")

        # Persist action items and filter out done ones (before summary generation)
        base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')
        try:
            filtered_actions = []
            for item in parsed_data.get('action_items', []):
                task = (item.get('task') or '').strip()
                if not task:
                    continue
                action_id = db.add_action_item(
                    item_id=str(uuid.uuid4()),
                    task=task,
                    user_id=user_id,
                    deadline=item.get('deadline'),
                    urgency=item.get('urgency', 'low'),
                    child_name=item.get('child'),
                    source_email_id=item.get('gmail_id') or '',
                    source_subject=item.get('source_subject_full') or '',
                    item_type='action',
                )
                if not db.is_action_done(action_id):
                    item['_action_id'] = action_id
                    item['_done_url'] = f"{base_url}/done/{action_id}"
                    filtered_actions.append(item)
            parsed_data['action_items'] = filtered_actions

            filtered_bring = []
            for item in parsed_data.get('items_to_bring', []):
                text = (item.get('item') or '').strip()
                if not text:
                    continue
                action_id = db.add_action_item(
                    item_id=str(uuid.uuid4()),
                    task=text,
                    user_id=user_id,
                    deadline=item.get('date_needed'),
                    urgency='low',
                    child_name=item.get('child'),
                    source_email_id=item.get('gmail_id') or '',
                    source_subject=item.get('source_subject_full') or '',
                    item_type='bring',
                )
                if not db.is_action_done(action_id):
                    item['_action_id'] = action_id
                    item['_done_url'] = f"{base_url}/done/{action_id}"
                    filtered_bring.append(item)
            parsed_data['items_to_bring'] = filtered_bring
        except Exception as e:
            print(f"[Digest] Warning: could not filter done actions: {e}")

        # Fetch upcoming events from pending_events for "Coming Up" section
        try:
            upcoming = db.get_week_ahead_events(user_id)
            # Build per-date sets of normalized titles + word-sets for today's
            # events so we can suppress fuzzy duplicates in Coming Up. The old
            # version used strict-string match, which let "VV's 8th Birthday
            # Party" and "VV's 8th Birthday at climbing gym" both render on
            # the same day. Now we collapse anything with substring or 60%+
            # word-overlap on the same date.
            from database import _normalize_event_title
            stop = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}
            today_by_date = {}  # date -> list of (norm_title, word_set)
            for e in parsed_data.get('events', []):
                date = (e.get('date') or '').strip()[:10]
                norm = _normalize_event_title(e.get('title') or '')
                words = set(norm.split()) - stop
                today_by_date.setdefault(date, []).append((norm, words))

            def _is_dup_of_today(upcoming_event):
                date = (upcoming_event.get('start_time') or '').strip()[:10]
                if date not in today_by_date:
                    return False
                norm = _normalize_event_title(upcoming_event.get('title') or '')
                words = set(norm.split()) - stop
                for tnorm, twords in today_by_date[date]:
                    if not tnorm or not norm:
                        continue
                    if tnorm in norm or norm in tnorm:
                        return True
                    if not words or not twords:
                        continue
                    shorter = min(len(words), len(twords))
                    if len(words & twords) >= max(2, shorter * 0.6):
                        return True
                return False

            coming_up = [e for e in upcoming if not _is_dup_of_today(e)]

            # Re-apply school routing to Coming Up. Old pending_events rows
            # may have been tagged for the wrong kid back when the parser
            # wasn't strict about cross-school routing — this catches them
            # at display time using the persisted source_subject /
            # source_sender (newly-saved rows have these; legacy rows are
            # left alone since the validator can't second-guess without
            # source data). Works even on quiet days when the main parser
            # never instantiated, by creating a lightweight validator
            # instance on demand.
            try:
                kids_for_validator = [c for c in db.get_user_children(user_id) if c.get('name')]
                if kids_for_validator and any(
                    (e.get('source_subject') or e.get('source_sender')) for e in coming_up
                ):
                    validator = ClaudeParser(known_children=kids_for_validator)
                    coming_up = validator._enforce_school_routing(coming_up)
            except Exception as e:
                print(f"[Digest] Coming Up school-routing skipped: {e}")

            coming_up.sort(key=lambda e: e.get('start_time') or '')
            parsed_data['coming_up'] = coming_up[:10]
        except Exception as e:
            print(f"[Digest] Warning: could not fetch upcoming events: {e}")
            parsed_data['coming_up'] = []

        # Send digest
        sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
        success = sender.generate_and_send(recipient_emails, parsed_data, len(emails))

        if not success:
            raise ValueError(f"Failed to send digest email to any recipient ({recipient_emails})")

        print(f"Digest sent to {recipient_emails}")

        # Save parsed items to child history timeline
        try:
            db.save_history_items(user_id, parsed_data)
        except Exception as e:
            print(f"[History] Warning: failed to save history items: {e}")

        db.complete_digest_job(job_id, status='success')
        db.cleanup_old_records(days=30)
        return parsed_data

    except Exception as e:
        import traceback
        error_msg = f"{type(e).__name__}: {e}"
        full_tb = traceback.format_exc()
        print(f"[Digest] FAILED for user {user_id}: {error_msg}")
        print(full_tb)
        db.complete_digest_job(job_id, status='failed', error=error_msg)

        # Alert admin about the failure
        try:
            user_email = user.get('email', user_id) if user else user_id
            from web_server import _send_admin_alert
            _send_admin_alert(
                f"Digest failed for {user_email}",
                f"User: {user_email}\nJob ID: {job_id}\n\n{full_tb}"
            )
        except Exception:
            pass  # Don't let alert failure mask the original error

        raise


def run_week_ahead_for_user(user_id: str, job_id: str = None, test_mode: bool = False):
    """
    Run the Week Ahead workflow for a specific user.
    Pulls upcoming events from the pending_events table for the next 7 days,
    and re-scans recent emails for action items, then sends a Week Ahead email.
    """
    from auth import get_user_credentials

    config = load_config()
    db = Database()

    if not job_id:
        job_id = db.create_digest_job(user_id, trigger_source='week_ahead')

    try:
        user = db.get_user(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")

        # Build recipient list
        recipients = db.get_user_recipients(user_id)
        recipient_emails = [r['email'] for r in recipients]
        user_email = user.get('email')
        if user_email and user_email not in recipient_emails:
            recipient_emails.insert(0, user_email)

        if not recipient_emails:
            raise ValueError("No recipients configured")

        # Get upcoming events from the database (next 7 days)
        events = db.get_week_ahead_events(user_id)
        print(f"[WeekAhead] Found {len(events)} upcoming events for user {user.get('email')}")

        # Re-scan recent emails to find action items with upcoming deadlines
        action_items = []
        gmail_client = None
        try:
            creds = get_user_credentials(user_id)
            if creds:
                from googleapiclient.discovery import build
                from gmail_client import GmailClient
                import httplib2

                gmail_client = GmailClient.__new__(GmailClient)
                gmail_client.credentials_dir = None
                gmail_client.creds = creds
                http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
                gmail_client.service = build('gmail', 'v1', http=http)

                scanner = SmartScanner(
                    gmail_client=gmail_client,
                    model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514')
                )
                emails = scanner.scan(hours_back=168)  # 7 days back

                if emails:
                    user_name = user.get('display_name', '').split()[0] if user.get('display_name') else None
                    prefs = db.get_user_priorities(user_id)
                    # Pass full child dicts so the parser uses school + keywords for routing.
                    known_children_full = [c for c in db.get_user_children(user_id) if c.get('name')]
                    parser = ClaudeParser(
                        model=config.get('claude', {}).get('model', 'claude-sonnet-4-20250514'),
                        user_name=user_name,
                        priorities=prefs.get('priorities'),
                        watch_keywords=prefs.get('watch_keywords'),
                        skip_topics=prefs.get('skip_topics'),
                        known_children=known_children_full,
                    )
                    parsed_data = parser.parse_emails(emails)
                    action_items = parsed_data.get('action_items', [])
                    print(f"[WeekAhead] Found {len(action_items)} action items from email scan")
        except Exception as e:
            print(f"[WeekAhead] Email scan for action items failed (continuing with events only): {e}")

        # Filter action items by user's known children (if any added)
        known_children = db.get_user_children(user_id)
        if known_children and action_items:
            known_names = {c['name'].strip().lower() for c in known_children if c.get('name')}

            def action_matches_user_kids(item):
                child = (item.get('child') or '').strip().lower()
                if not child or child in ('family', 'both', 'unknown'):
                    return True
                return child in known_names

            before_count = len(action_items)
            action_items = [a for a in action_items if action_matches_user_kids(a)]
            print(f"[WeekAhead] Filtered action items to known kids: {before_count} -> {len(action_items)}")

        # Filter out done action items and add done URLs
        base_url = config.get('web_server', {}).get('base_url', 'https://dailynest.io')
        try:
            filtered = []
            for item in action_items:
                task = (item.get('task') or '').strip()
                if not task:
                    continue
                action_id = db.add_action_item(
                    item_id=str(uuid.uuid4()),
                    task=task,
                    user_id=user_id,
                    deadline=item.get('deadline'),
                    urgency=item.get('urgency', 'low'),
                    child_name=item.get('child'),
                    source_email_id=item.get('gmail_id') or '',
                    source_subject=item.get('source_subject_full') or '',
                    item_type='action',
                )
                if not db.is_action_done(action_id):
                    item['_action_id'] = action_id
                    item['_done_url'] = f"{base_url}/done/{action_id}"
                    filtered.append(item)
            action_items = filtered
        except Exception as e:
            print(f"[WeekAhead] Warning: could not filter done actions: {e}")

        # Send the Week Ahead email
        sender = DigestSender(gmail_client, base_url, db, user_id=user_id)
        success = sender.send_week_ahead(recipient_emails, events, action_items, test_mode=test_mode)

        if not success:
            raise ValueError(f"Failed to send week ahead email to any recipient ({recipient_emails})")

        print(f"[WeekAhead] Sent to {recipient_emails}")
        db.complete_digest_job(job_id, status='success')
        return {'events': events, 'action_items': action_items}

    except Exception as e:
        import traceback
        error_msg = f"{type(e).__name__}: {e}"
        full_tb = traceback.format_exc()
        print(f"[WeekAhead] FAILED for user {user_id}: {error_msg}")
        print(full_tb)
        db.complete_digest_job(job_id, status='failed', error=error_msg)

        try:
            user_email = user.get('email', user_id) if user else user_id
            from web_server import _send_admin_alert
            _send_admin_alert(
                f"Week Ahead failed for {user_email}",
                f"User: {user_email}\nJob ID: {job_id}\n\n{full_tb}"
            )
        except Exception:
            pass

        raise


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
