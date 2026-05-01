"""
Gmail API client for reading emails and sending the digest.
Handles OAuth2 authentication and email operations.
"""

import os
import base64
import json
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from typing import List, Dict, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import html2text
from bs4 import BeautifulSoup


# Gmail API scopes needed
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',  # Read emails
    'https://www.googleapis.com/auth/gmail.send',       # Send digest
    'https://www.googleapis.com/auth/calendar'          # Add calendar events
]


class GmailClient:
    def __init__(self, credentials_dir: str = None, credentials: Credentials = None):
        """Initialize GmailClient. If credentials are provided directly, skip the
        file-based authentication flow and use them as-is."""
        if credentials is not None:
            self.credentials_dir = None
            self.creds = credentials
            self.service = build('gmail', 'v1', credentials=self.creds)
            return

        if credentials_dir is None:
            credentials_dir = Path(__file__).parent / "credentials"
        self.credentials_dir = Path(credentials_dir)
        self.credentials_dir.mkdir(parents=True, exist_ok=True)
        self.creds = None
        self.service = None
        self._authenticate()

    def _authenticate(self):
        """Authenticate with Gmail API using OAuth2."""
        token_path = self.credentials_dir / "token.json"
        credentials_path = self.credentials_dir / "credentials.json"

        # Check for credentials in environment variable (for server deployment)
        google_token_json = os.environ.get('GOOGLE_TOKEN_JSON')
        if google_token_json:
            token_data = json.loads(google_token_json)
            self.creds = Credentials.from_authorized_user_info(token_data, SCOPES)
        # Load existing credentials from file if available
        elif token_path.exists():
            self.creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

        # If no valid credentials, run OAuth flow
        if not self.creds or not self.creds.valid:
            if self.creds and self.creds.expired and self.creds.refresh_token:
                self.creds.refresh(Request())
                # Save refreshed token back to env-compatible format
                if google_token_json:
                    print("Note: Token refreshed. Update GOOGLE_TOKEN_JSON env var with new token.")
            else:
                if not credentials_path.exists():
                    raise FileNotFoundError(
                        f"credentials.json not found at {credentials_path}\n"
                        "Please download it from Google Cloud Console.\n"
                        "See README.md for setup instructions."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(credentials_path), SCOPES
                )
                self.creds = flow.run_local_server(port=0)

            # Save credentials for next run (if using file-based auth)
            if not google_token_json:
                with open(token_path, 'w') as token:
                    token.write(self.creds.to_json())

        self.service = build('gmail', 'v1', credentials=self.creds)

    def get_credentials(self) -> Credentials:
        """Return the authenticated credentials (useful for Calendar API)."""
        return self.creds

    def fetch_emails(self, hours_back: int = 24,
                     watched_senders: List[str] = None,
                     watched_subjects: List[str] = None,
                     watched_body_phrases: List[str] = None,
                     subject_keywords: List[str] = None) -> List[Dict]:
        """
        Fetch relevant emails from the past N hours.

        Emails are captured if they match ANY of these criteria:
        1. From a watched sender
        2. Subject contains a watched subject phrase
        3. Body contains a watched body phrase
        """
        emails = []
        after_time = datetime.now() - timedelta(hours=hours_back)
        after_timestamp = int(after_time.timestamp())

        try:
            # Build Gmail search query
            # We'll fetch recent emails and filter locally for more flexibility
            query = f"after:{after_timestamp}"

            results = self.service.users().messages().list(
                userId='me',
                q=query,
                maxResults=100  # Reasonable limit
            ).execute()

            messages = results.get('messages', [])

            for msg in messages:
                email_data = self._get_email_details(msg['id'])
                if email_data and self._should_capture_email(
                    email_data,
                    watched_senders or [],
                    watched_subjects or [],
                    watched_body_phrases or [],
                    subject_keywords or []
                ):
                    emails.append(email_data)

        except HttpError as error:
            print(f"Gmail API error: {error}")
            raise

        return emails

    def _get_email_details(self, message_id: str) -> Optional[Dict]:
        """Get full details of an email by ID.

        For PDF attachments (school weekly newsletters routinely deliver
        90% of their content this way), extracts the PDF text and appends
        it to the body so the parser sees it as part of the email content.
        See parser_diagnostic_2026_04_27.md, Build #1.
        """
        try:
            message = self.service.users().messages().get(
                userId='me',
                id=message_id,
                format='full'
            ).execute()

            headers = message.get('payload', {}).get('headers', [])

            # Extract header values
            subject = ''
            sender = ''
            date = ''

            for header in headers:
                name = header.get('name', '').lower()
                if name == 'subject':
                    subject = header.get('value', '')
                elif name == 'from':
                    sender = header.get('value', '')
                elif name == 'date':
                    date = header.get('value', '')

            # Extract body and any PDF attachments
            payload = message.get('payload', {})
            body = self._extract_body(payload)
            pdf_text = self._extract_pdf_attachments(payload, message_id)

            # If the email had a PDF, append its text so the parser sees it
            # as part of the email content. Marker line lets the parser
            # (and humans debugging) tell where the PDF content begins.
            if pdf_text:
                if body:
                    body = body + '\n\n--- PDF ATTACHMENT TEXT ---\n\n' + pdf_text
                else:
                    body = pdf_text

            return {
                'id': message_id,
                'subject': subject,
                'sender': sender,
                'date': date,
                'body': body,
                'snippet': message.get('snippet', ''),
                'has_pdf': bool(pdf_text),
            }

        except HttpError as error:
            print(f"Error fetching email {message_id}: {error}")
            return None

    def _extract_pdf_attachments(self, payload: Dict, message_id: str) -> str:
        """Walk MIME parts and pull text out of any PDF attachments.

        Returns the concatenated text of all PDFs in the message. Empty
        string if no PDFs or all extractions failed. Fails open — a bad
        PDF doesn't drop the email.
        """
        try:
            from pypdf import PdfReader
        except ImportError:
            print("[Gmail] pypdf not available — skipping PDF attachment extraction")
            return ''

        import io

        pdf_parts = []
        self._collect_pdf_parts(payload, pdf_parts)
        if not pdf_parts:
            return ''

        chunks = []
        for part in pdf_parts:
            try:
                body = part.get('body', {}) or {}
                attachment_id = body.get('attachmentId')
                data = body.get('data')
                if attachment_id and not data:
                    # Inline body data wasn't included with format=full when
                    # the attachment is large; fetch it explicitly.
                    att = self.service.users().messages().attachments().get(
                        userId='me',
                        messageId=message_id,
                        id=attachment_id,
                    ).execute()
                    data = att.get('data')
                if not data:
                    continue
                pdf_bytes = base64.urlsafe_b64decode(data)
                reader = PdfReader(io.BytesIO(pdf_bytes))
                pages_text = []
                for page in reader.pages:
                    try:
                        t = page.extract_text() or ''
                    except Exception:
                        t = ''
                    if t.strip():
                        pages_text.append(t.strip())
                if pages_text:
                    filename = part.get('filename') or 'attachment.pdf'
                    chunks.append(f"[{filename}]\n" + '\n\n'.join(pages_text))
            except Exception as e:
                print(f"[Gmail] PDF extraction failed for one part: {e}")
                continue

        if not chunks:
            return ''
        combined = '\n\n'.join(chunks)
        # Normalize whitespace. pypdf often returns text with a newline
        # between every word (because it's reconstructing positioned text
        # runs into a stream). Collapse all whitespace to single spaces so
        # the parser sees readable prose. Section headings like "Reading:"
        # remain anchors that Claude can detect for class-life extraction.
        # Preserve hard paragraph breaks (already double-newline) by
        # inserting a sentinel before collapsing.
        import re
        SENTINEL = '\x1f'  # ASCII unit-separator — never appears in text
        combined = combined.replace('\f', '\n\n')
        combined = re.sub(r'\n{2,}', SENTINEL, combined)
        combined = re.sub(r'\s+', ' ', combined)
        combined = combined.replace(SENTINEL, '\n\n')
        return combined.strip()

    def _collect_pdf_parts(self, payload: Dict, out: List[Dict]):
        """Recursively walk MIME parts collecting any application/pdf.

        Mutates `out` in place. School newsletters typically ship as
        multipart/mixed → text/* + application/pdf, but some clients
        nest deeper.
        """
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        if mime_type == 'application/pdf' or filename.endswith('.pdf'):
            out.append(payload)
            return
        for part in payload.get('parts', []) or []:
            self._collect_pdf_parts(part, out)

    def _extract_body(self, payload: Dict) -> str:
        """Extract and clean the email body text."""
        body = ''

        if 'body' in payload and payload['body'].get('data'):
            body = base64.urlsafe_b64decode(payload['body']['data']).decode('utf-8')
        elif 'parts' in payload:
            for part in payload['parts']:
                mime_type = part.get('mimeType', '')
                if mime_type == 'text/plain':
                    if part.get('body', {}).get('data'):
                        body = base64.urlsafe_b64decode(
                            part['body']['data']
                        ).decode('utf-8')
                        break
                elif mime_type == 'text/html':
                    if part.get('body', {}).get('data'):
                        html_body = base64.urlsafe_b64decode(
                            part['body']['data']
                        ).decode('utf-8')
                        # Convert HTML to plain text
                        h = html2text.HTML2Text()
                        h.ignore_links = False
                        h.ignore_images = True
                        body = h.handle(html_body)
                        break
                elif 'parts' in part:
                    # Nested multipart
                    body = self._extract_body(part)
                    if body:
                        break

        return body.strip()

    def _should_capture_email(self, email: Dict,
                               watched_senders: List[str],
                               watched_subjects: List[str],
                               watched_body_phrases: List[str],
                               subject_keywords: List[str]) -> bool:
        """Determine if an email should be captured based on filters."""
        sender = email.get('sender', '').lower()
        subject = email.get('subject', '').lower()
        body = email.get('body', '').lower()

        # Check if from a watched sender
        for ws in watched_senders:
            if ws.lower() in sender:
                return True

        # Check if subject matches watched subjects (exact phrase)
        for ws in watched_subjects:
            if ws.lower() in subject:
                return True

        # Check if body contains watched phrases
        for phrase in watched_body_phrases:
            if phrase.lower() in body:
                return True

        # Check subject keywords (only if from a semi-relevant sender)
        # This catches emails that might be from school-related senders
        # even if not in our explicit watch list
        for kw in subject_keywords:
            if kw.lower() in subject:
                # Additional check: body should mention school-related terms
                if any(phrase.lower() in body for phrase in watched_body_phrases):
                    return True

        return False

    def send_email(self, to: str, subject: str, html_body: str, text_body: str = None, extra_headers: dict = None):
        """Send an email (used for the digest)."""
        try:
            message = MIMEMultipart('alternative')
            message['to'] = to
            message['subject'] = subject

            # Add any extra headers (e.g. List-Unsubscribe)
            if extra_headers:
                for header_name, header_value in extra_headers.items():
                    message[header_name] = header_value

            # Plain text version
            if text_body:
                part1 = MIMEText(text_body, 'plain')
                message.attach(part1)

            # HTML version
            part2 = MIMEText(html_body, 'html')
            message.attach(part2)

            # Encode the message
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

            # Send
            self.service.users().messages().send(
                userId='me',
                body={'raw': raw}
            ).execute()

            print(f"Digest email sent to {to}")

        except HttpError as error:
            print(f"Error sending email: {error}")
            raise
