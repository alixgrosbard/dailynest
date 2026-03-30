#!/usr/bin/env python3
"""
Scan Gmail for potential kid-related senders.
"""

import re
from collections import defaultdict
from gmail_client import GmailClient

# Keywords that suggest kid-related emails
KID_KEYWORDS = [
    # Schools
    'school', 'academy', 'elementary', 'preschool', 'kindergarten', 'class',
    'teacher', 'principal', 'education', 'learning', 'student',
    # Activities
    'baseball', 'soccer', 'basketball', 'football', 'sports', 'league',
    'dance', 'ballet', 'gymnastics', 'swim', 'tennis', 'karate', 'martial',
    'music', 'piano', 'violin', 'guitar', 'art', 'camp', 'summer',
    'scouts', 'troop', 'ymca', 'jcc',
    # Childcare
    'daycare', 'childcare', 'caregiver', 'babysit', 'afterschool', 'after-school',
    'cocoon', 'enrichment', 'tutor',
    # Kid services
    'pediatric', 'children', 'kids', 'child', 'family', 'families',
    'parent', 'mom', 'dad', 'birthday', 'party',
    # Platforms
    'konstella', 'bloomz', 'classdojo', 'remind', 'brightwheel', 'seesaw',
    'signupgenius', 'evite', 'paperless post',
]

# Already configured senders (to exclude)
ALREADY_CONFIGURED = [
    'brownstoneschool.org',
    'ecfs.org',
    'empirebaseballny',
    'missrachel',
    'cocoon',
]

def scan_for_kid_senders():
    print("Connecting to Gmail...")
    client = GmailClient()

    print("Scanning past 30 days of emails...")

    # Fetch recent emails (broader search)
    emails = client.fetch_emails(
        hours_back=720,  # 30 days
        watched_senders=[],  # No filter - get everything
        watched_subjects=[],
        watched_body_phrases=[],
        subject_keywords=[]
    )

    # Actually, we need a broader fetch. Let me use the raw API.
    from googleapiclient.discovery import build

    service = client.service

    # Get emails from past 30 days
    import time
    after_timestamp = int(time.time()) - (30 * 24 * 60 * 60)
    query = f"after:{after_timestamp}"

    results = service.users().messages().list(
        userId='me',
        q=query,
        maxResults=500
    ).execute()

    messages = results.get('messages', [])
    print(f"Found {len(messages)} emails in past 30 days")

    # Analyze senders
    sender_info = defaultdict(lambda: {'count': 0, 'subjects': [], 'matched_keywords': set()})

    for i, msg in enumerate(messages):
        if i % 50 == 0:
            print(f"  Analyzing email {i+1}/{len(messages)}...")

        try:
            message = service.users().messages().get(
                userId='me',
                id=msg['id'],
                format='metadata',
                metadataHeaders=['From', 'Subject']
            ).execute()

            headers = message.get('payload', {}).get('headers', [])
            sender = ''
            subject = ''

            for header in headers:
                if header['name'].lower() == 'from':
                    sender = header['value']
                elif header['name'].lower() == 'subject':
                    subject = header['value']

            if not sender:
                continue

            # Extract email domain
            email_match = re.search(r'<([^>]+)>', sender)
            if email_match:
                email = email_match.group(1).lower()
            else:
                email = sender.lower()

            # Check for kid-related keywords
            text_to_check = (sender + ' ' + subject).lower()
            matched = []
            for kw in KID_KEYWORDS:
                if kw in text_to_check:
                    matched.append(kw)

            if matched:
                # Skip already configured
                skip = False
                for configured in ALREADY_CONFIGURED:
                    if configured.lower() in email.lower():
                        skip = True
                        break

                if not skip:
                    sender_info[sender]['count'] += 1
                    if len(sender_info[sender]['subjects']) < 3:
                        sender_info[sender]['subjects'].append(subject)
                    sender_info[sender]['matched_keywords'].update(matched)

        except Exception as e:
            continue

    # Sort by count and filter to those with 2+ emails
    potential_senders = [
        (sender, info) for sender, info in sender_info.items()
        if info['count'] >= 2
    ]
    potential_senders.sort(key=lambda x: x[1]['count'], reverse=True)

    print("\n" + "="*60)
    print("POTENTIAL KID-RELATED SENDERS (not yet configured)")
    print("="*60 + "\n")

    for sender, info in potential_senders[:25]:  # Top 25
        print(f"📧 {sender}")
        print(f"   Emails: {info['count']}")
        print(f"   Keywords: {', '.join(list(info['matched_keywords'])[:5])}")
        print(f"   Sample subjects:")
        for subj in info['subjects'][:2]:
            print(f"      - {subj[:60]}...")
        print()

    return potential_senders

if __name__ == '__main__':
    scan_for_kid_senders()
