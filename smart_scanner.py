"""
Smart email scanner that uses AI to automatically detect kid-related emails.
No whitelist needed - Claude figures out what's relevant.
"""

import json
from datetime import datetime, timedelta
from typing import List, Dict, Any

import anthropic
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from gmail_client import GmailClient


class SmartScanner:
    """
    Scans ALL emails and uses AI to identify kid-related ones.
    No configuration needed - it just figures it out.
    """

    def __init__(self, gmail_client: GmailClient, children: List[Dict], model: str = "claude-sonnet-4-20250514"):
        self.gmail = gmail_client
        self.service = gmail_client.service
        self.children = children
        self.client = anthropic.Anthropic()
        self.model = model
        self.batch_size = 50  # Emails to classify at once

    def scan(self, hours_back: int = 24) -> List[Dict]:
        """
        Scan emails and return only kid-related ones.

        1. Fetches all emails from the time window
        2. Uses Claude to classify which are kid-related
        3. Returns full content of kid-related emails
        """
        print(f"Smart scanning past {hours_back} hours of email...")

        # Fetch email metadata (not full content yet - that's expensive)
        emails_metadata = self._fetch_email_metadata(hours_back)
        print(f"  Found {len(emails_metadata)} total emails")

        if not emails_metadata:
            return []

        # Use Claude to classify which are kid-related
        kid_related_ids = self._classify_emails(emails_metadata)
        print(f"  Identified {len(kid_related_ids)} kid-related emails")

        # Fetch full content of kid-related emails
        kid_emails = self._fetch_full_emails(kid_related_ids)

        return kid_emails

    def _fetch_email_metadata(self, hours_back: int) -> List[Dict]:
        """Fetch just metadata (sender, subject, snippet) for classification."""
        after_time = datetime.now() - timedelta(hours=hours_back)
        after_timestamp = int(after_time.timestamp())

        results = self.service.users().messages().list(
            userId='me',
            q=f"after:{after_timestamp}",
            maxResults=200
        ).execute()

        messages = results.get('messages', [])
        metadata = []

        for msg in messages:
            try:
                message = self.service.users().messages().get(
                    userId='me',
                    id=msg['id'],
                    format='metadata',
                    metadataHeaders=['From', 'Subject', 'Date']
                ).execute()

                headers = message.get('payload', {}).get('headers', [])
                sender = ''
                subject = ''
                date = ''

                for header in headers:
                    name = header.get('name', '').lower()
                    if name == 'from':
                        sender = header.get('value', '')
                    elif name == 'subject':
                        subject = header.get('value', '')
                    elif name == 'date':
                        date = header.get('value', '')

                metadata.append({
                    'id': msg['id'],
                    'sender': sender,
                    'subject': subject,
                    'date': date,
                    'snippet': message.get('snippet', '')[:200]
                })
            except Exception as e:
                continue

        return metadata

    def _classify_emails(self, emails: List[Dict]) -> List[str]:
        """Use Claude to classify which emails are kid-related."""
        kid_related_ids = []

        # Process in batches
        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            total_batches = (len(emails) + self.batch_size - 1) // self.batch_size
            print(f"  Classifying batch {batch_num}/{total_batches}...")

            # Format emails for classification
            emails_text = self._format_for_classification(batch)
            children_info = self._format_children_info()

            prompt = f"""You are helping a parent filter their emails to find kid-related items.

CHILDREN IN THE FAMILY:
{children_info}

Here are email summaries. For each one, decide if it's KID-RELATED or NOT.

An email is KID-RELATED if it's about:
- Schools, teachers, classes, grades, homework, school events
- Kids' activities: sports, dance, music, art, camps, lessons, classes
- Childcare: daycare, nanny, babysitter, afterschool programs
- Kids' health: pediatrician, dentist, therapy, vaccinations
- Kids' social: playdates, birthday parties, invitations
- Family events involving the kids
- Anything mentioning the children by name (Jack or Lucie)
- School platforms: Konstella, ClassDojo, Remind, Brightwheel, etc.

An email is NOT kid-related if it's:
- Work/professional emails
- Shopping/retail (unless clearly for kids)
- News/newsletters (unless school newsletters)
- Social media notifications
- Financial/banking
- Personal appointments for the parent (not kids)

EMAILS TO CLASSIFY:
{emails_text}

Return a JSON object with this exact structure:
{{
    "kid_related": ["id1", "id2", "id3"],
    "reasoning": "Brief explanation of what you found"
}}

Only include IDs of emails that ARE kid-related. Return ONLY the JSON, no other text."""

            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=2048,
                    messages=[{"role": "user", "content": prompt}]
                )

                response_text = response.content[0].text.strip()

                # Handle markdown code blocks
                if response_text.startswith('```'):
                    lines = response_text.split('\n')
                    end_idx = -1
                    for j, line in enumerate(lines[1:], 1):
                        if line.strip() == '```':
                            end_idx = j
                            break
                    if end_idx > 0:
                        response_text = '\n'.join(lines[1:end_idx])
                    else:
                        response_text = '\n'.join(lines[1:])

                result = json.loads(response_text)
                kid_related_ids.extend(result.get('kid_related', []))

            except Exception as e:
                print(f"    Classification error: {e}")
                continue

        return kid_related_ids

    def _fetch_full_emails(self, email_ids: List[str]) -> List[Dict]:
        """Fetch full content of specified emails."""
        emails = []

        for email_id in email_ids:
            try:
                email_data = self.gmail._get_email_details(email_id)
                if email_data:
                    emails.append(email_data)
            except Exception as e:
                continue

        return emails

    def _format_for_classification(self, emails: List[Dict]) -> str:
        """Format emails for the classification prompt."""
        lines = []
        for email in emails:
            lines.append(f"""
ID: {email['id']}
From: {email['sender']}
Subject: {email['subject']}
Preview: {email['snippet']}
---""")
        return '\n'.join(lines)

    def _format_children_info(self) -> str:
        """Format children info for the prompt."""
        if not self.children:
            return "No children configured"

        lines = []
        for child in self.children:
            lines.append(
                f"- {child['name']}: {child.get('school', 'Unknown school')}, "
                f"Class/Room: {child.get('class_identifier', 'Unknown')}"
            )
        return '\n'.join(lines)


def test_smart_scanner():
    """Test the smart scanner."""
    from gmail_client import GmailClient

    gmail = GmailClient()
    scanner = SmartScanner(
        gmail_client=gmail,
        children=[
            {'name': 'Jack', 'school': 'Ethical Culture Fieldston', 'class_identifier': '1S'},
            {'name': 'Lucie', 'school': 'Brownstone', 'class_identifier': 'Oak Room'}
        ]
    )

    emails = scanner.scan(hours_back=48)
    print(f"\nFound {len(emails)} kid-related emails:")
    for email in emails:
        print(f"  - {email.get('subject', 'No subject')}")


if __name__ == '__main__':
    test_smart_scanner()
