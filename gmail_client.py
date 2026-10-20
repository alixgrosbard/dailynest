"""
Gmail API client for reading emails and sending the digest.
Handles OAuth2 authentication and email operations.
"""

import os
import base64
import json
from datetime import datetime, timedelta, timezone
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

from attachment_text import (
    PDF_MARKER, ICS_MARKER, DOCX_MARKER, XLSX_MARKER, IMAGE_MARKER,
)


# Gmail API scopes needed
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',  # Read emails
    'https://www.googleapis.com/auth/gmail.send',       # Send digest
    'https://www.googleapis.com/auth/calendar'          # Add calendar events
]



# Gmail READ calls (list / get / attachments.get) retry a dropped connection.
# 2026-09-20, Karyn Marciniak's 2:22pm ET pre-build: the gather read a
# four-page scanned PDF (four vision calls, minutes of silence on the Gmail
# socket), Google closed the idle keep-alive connection, and the very next
# Gmail call died with BrokenPipeError [Errno 32]. Nothing retried it, the
# 2.0 engine failed closed, and the founder got the "could not prepare a
# briefing" alert. The Google client already knows how to retry exactly
# this class (EPIPE / ECONNRESET / ECONNABORTED / ETIMEDOUT, plus 5xx and
# 429, with a short random backoff) but only when asked via num_retries.
# Reads only: a retried SEND could double-send if the request reached
# Google and only the response was lost, so messages.send() stays as is.
GMAIL_READ_RETRIES = 3


def _execute_read(request):
    """execute() a Gmail read with the client library's own retry.

    Falls back to a bare execute() when the request object does not take
    num_retries (test fakes; same idiom as oneshot_digest._messages_create
    dropping temperature). The real HttpRequest.execute has accepted
    num_retries in every release this project has used.
    """
    try:
        return request.execute(num_retries=GMAIL_READ_RETRIES)
    except TypeError as e:
        msg = str(e)
        if 'num_retries' not in msg or 'unexpected keyword' not in msg:
            raise
        return request.execute()

class ImageReadFailed(RuntimeError):
    """An image read that did not happen (provider / transport), raised
    only on the `_raise_errors=True` path so a checkpointed build records
    it as pending instead of as an empty picture."""

    def __init__(self, reason='', error_type=''):
        self.reason = reason or 'call_failed'
        self.error_type = error_type or ''
        super().__init__(f'image read failed ({self.reason}'
                         f'{": " + self.error_type if self.error_type else ""})')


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

            results = _execute_read(self.service.users().messages().list(
                userId='me',
                q=query,
                maxResults=100  # Reasonable limit
            ))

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

    def _get_email_details(self, message_id: str,
                           include_source_parts: bool = False) -> Optional[Dict]:
        """Get full details of an email by ID.

        For PDF attachments (school weekly newsletters routinely deliver
        90% of their content this way), extracts the PDF text and appends
        it to the body so the parser sees it as part of the email content.
        See parser_diagnostic_2026_04_27.md, Build #1.
        """
        try:
            message = _execute_read(self.service.users().messages().get(
                userId='me',
                id=message_id,
                format='full'
            ))

            headers = message.get('payload', {}).get('headers', [])

            # Extract header values
            subject = ''
            sender = ''
            date = ''
            # Gmail/provider-returned transport metadata. RFC header values
            # are sender-authored and are never treated as independent proof.
            message_id_header = ''
            in_reply_to = ''
            references = ''
            # `To` is carried so the scanner can tell a real hand-off (a parent
            # forwarding a flyer TO HERSELF) from ordinary work mail she
            # forwarded to a colleague, which also lands in SENT with a 'Fwd:'
            # subject. Without a recipient there is no way to distinguish them.
            recipient = ''

            for header in headers:
                name = header.get('name', '').lower()
                if name == 'subject':
                    subject = header.get('value', '')
                elif name == 'from':
                    sender = header.get('value', '')
                elif name == 'date':
                    date = header.get('value', '')
                elif name == 'to':
                    recipient = header.get('value', '')
                elif name == 'message-id':
                    message_id_header = header.get('value', '')
                elif name == 'in-reply-to':
                    in_reply_to = header.get('value', '')
                elif name == 'references':
                    references = header.get('value', '')

            # Keep the unaugmented email body. The live parser still receives
            # the historical flattened body below, while the shadow journal can
            # request inspectable child source records for extracted material.
            payload = message.get('payload', {})
            body = self._extract_body(payload)
            email_body = body
            if getattr(self, '_briefing_checkpoint_context', None) is None:
                pdf_status = self._extract_pdf_text_with_status(payload, message_id)
                ics_text = self._extract_ics_attachments(payload, message_id)
                pdf_complete = ics_complete = True
            else:
                pdf_status, pdf_complete = self._extract_pdf_parts_checkpointed(
                    payload, message_id)
                ics_text, ics_complete = self._extract_ics_parts_checkpointed(
                    payload, message_id)
            pdf_text = pdf_status['text']

            # If the email had a PDF, append its text so the parser sees it
            # as part of the email content. Marker line lets the parser
            # (and humans debugging) tell where the PDF content begins.
            if pdf_text:
                if body:
                    body = body + '\n\n' + PDF_MARKER + '\n\n' + pdf_text
                else:
                    body = pdf_text

            # B-27: same for .ics calendar invites. Camp confirmations,
            # sports schedules, doctor appointments routinely ship as
            # .ics — without this the date+time are entirely invisible
            # to the parser even though they're the most authoritative
            # source.
            if ics_text:
                if body:
                    body = body + '\n\n' + ICS_MARKER + '\n\n' + ics_text
                else:
                    body = ics_text

            # B-28: .docx Word documents (camp packing lists, registration
            # forms, school handbooks).
            if getattr(self, '_briefing_checkpoint_context', None) is None:
                docx_text = self._extract_docx_attachments(payload, message_id)
                docx_complete = True
            else:
                docx_text, docx_complete = self._extract_text_parts_checkpointed(
                    'docx', payload, message_id, 'python-docx-v1',
                    self._collect_docx_parts,
                    lambda part, mid: self._extract_docx_attachments(
                        part, mid, _raise_errors=True))
            if docx_text:
                if body:
                    body = body + '\n\n' + DOCX_MARKER + '\n\n' + docx_text
                else:
                    body = docx_text

            # B-29: .xlsx spreadsheets (camp/sports schedules,
            # registration rosters).
            if getattr(self, '_briefing_checkpoint_context', None) is None:
                xlsx_text = self._extract_xlsx_attachments(payload, message_id)
                xlsx_complete = True
            else:
                xlsx_text, xlsx_complete = self._extract_text_parts_checkpointed(
                    'xlsx', payload, message_id, 'openpyxl-v1',
                    self._collect_xlsx_parts,
                    lambda part, mid: self._extract_xlsx_attachments(
                        part, mid, _raise_errors=True))
            if xlsx_text:
                if body:
                    body = body + '\n\n' + XLSX_MARKER + '\n\n' + xlsx_text
                else:
                    body = xlsx_text

            # B-30: image attachments (schedule screenshots, flyers).
            # Uses OCR via pytesseract. Best-effort: low-quality OCR
            # output still beats invisibility.
            if getattr(self, '_briefing_checkpoint_context', None) is None:
                image_text = self._extract_image_attachments(payload, message_id)
                image_complete = True
            else:
                image_text, image_complete = self._extract_image_parts_checkpointed(
                    payload, message_id)
            if image_text:
                if body:
                    body = body + '\n\n' + IMAGE_MARKER + '\n\n' + image_text
                else:
                    body = image_text

            # RAW text/html part (un-converted anchors). Needed by the camp
            # link-reader AND the enrolled-newsletter link-follow (both select
            # links from real <a href>, which the html2text `body` flattens to
            # markdown the anchor regex can't see). Extracted once here and also
            # returned on the dict so the enrollment-aware smart_scanner seam can
            # reuse it without a second decode. Fail-open to ''.
            try:
                raw_html = self._extract_raw_html(payload)
            except Exception:
                raw_html = ''

            # B-37/38: camp link-reader. When a camp email links its guide
            # (rather than attaching it), fetch + read that linked content so
            # the parser sees the dates. Flag-gated (CAMP_LINK_FETCH_ENABLED)
            # and fail-open — returns the body unchanged on any error.
            linked_text = ''
            link_outcomes = []
            try:
                import link_fetcher
                if link_fetcher._camp_link_fetch_enabled() and raw_html:
                    _appended, _oc = link_fetcher.fetch_linked_camp_content(
                        raw_html, sender, subject,
                        http_get=link_fetcher._urllib_http_get)
                    if _appended:
                        body = (body or '') + _appended
                        linked_text = _appended
                    link_outcomes = list(_oc or [])
                    # The outcomes were previously DISCARDED, so a camp email
                    # whose whole newsletter sits behind a click-through could
                    # fetch ZERO chars with no trace anywhere (Ramapo Week 6,
                    # 2026-08-03: scanner passed it, parser got an empty shell,
                    # digest showed nothing, and the only way to find out was
                    # re-running the pipeline by hand). One line per email,
                    # only when the reader ENGAGED (outcomes non-empty) and
                    # something fetched empty or errored — a quiet no-link
                    # email logs nothing.
                    if _oc and (not _appended or any(
                            o.get('reason') == 'fetch_error' or not o.get('chars')
                            for o in _oc)):
                        print(f"[CampLinkReader] {message_id} "
                              f"from={sender[:40]!r} subj={subject[:40]!r} "
                              f"appended={len(_appended or '')} "
                              f"outcomes={[(o.get('reason'), o.get('chars')) for o in _oc]}")
            except Exception as _camp_e:
                print(f"[CampLinkReader] augment skipped (non-fatal): {_camp_e}")

            result = {
                'id': message_id,
                'threadId': message.get('threadId', ''),
                'message_id': message_id_header,
                'in_reply_to': in_reply_to,
                'references': references,
                # Gmail-owned receipt clock. The Date header below is sender
                # controlled; freshness-sensitive consumers must use this.
                'received_at': message.get('internalDate', ''),
                'subject': subject,
                'sender': sender,
                'to': recipient,
                'date': date,
                'body': body,
                # Unaugmented Gmail body for optional, encrypted selected-row
                # retention. Never shown to the writer or persisted directly.
                '_source_archive_body': email_body,
                # Raw HTML for the enrolled-newsletter link-follow seam
                # (smart_scanner). Empty for text-only messages.
                'raw_html': raw_html,
                'snippet': message.get('snippet', ''),
                'has_pdf': bool(pdf_text),
                'has_ics': bool(ics_text),
                # Converted .ics only. calendar_alert reads this instead
                # of scanning HTML notes for the attachment marker.
                'ics_prose': ics_text or '',
                'has_docx': bool(docx_text),
                'has_xlsx': bool(xlsx_text),
                'has_image': bool(image_text),
                # A PDF part existed but we couldn't fetch/read it (after
                # retries). Surfaced so the scan can retry on a later run
                # instead of burying a newsletter whose substance is the PDF.
                'pdf_extraction_failed': bool(pdf_status['errored']),
                # PDF returned bytes but no text (image-only — would need OCR).
                'pdf_no_text': bool(pdf_status['empty']),
                # Filenames of the image-only PDFs, so the parser can emit a
                # deterministic 'open the attached <filename>' pointer.
                'pdf_no_text_filenames': list(pdf_status.get('empty_filenames') or []),
                'attachment_extraction_status': (
                    'completed' if all((pdf_complete, ics_complete, docx_complete,
                                        xlsx_complete, image_complete))
                    else 'pending'),
            }
            if include_source_parts:
                parts = []
                from letter_ledger_sources import (
                    html_link_inventory, ics_event_inventory, mime_source_inventory,
                    split_extracted_chunks)
                inventory = mime_source_inventory(payload)
                def extraction_metadata(title, extracted, outcome=None,
                                        mime_type=''):
                    lower = (title or '').lower()
                    mime = (mime_type or '').lower()
                    limits = ({'max_text_chars': 60_000}
                              if outcome is not None else {})
                    if lower.endswith('.xlsx') or 'spreadsheetml' in mime:
                        limits = {'max_rows_per_sheet': 100}
                    elif lower.endswith('.pdf') or 'pdf' in mime:
                        if outcome is not None:
                            limits = {'max_pdf_pages': 50,
                                      'max_text_chars': 60_000}
                        else:
                            limits = {'max_ocr_pages': self._PDF_OCR_MAX_PAGES,
                                      'max_ocr_images': self._PDF_OCR_MAX_IMAGES}
                    coverage = 'unknown'
                    if ('[truncated ' in (extracted or '').lower() or
                            (outcome or {}).get('coverage') == 'partial' or
                            (outcome is not None and
                             len(extracted or '') >= 60_000)):
                        coverage = 'partial'
                    return {
                        'representation': 'extracted_text',
                        'original_source_archived': False,
                        'coverage': coverage,
                        'extraction_limits': limits,
                    }
                for kind, text, version, fallback in (
                    ('attachment', pdf_text, 'pypdf+ocr-v1', 'attachment.pdf'),
                    ('attachment', docx_text, 'python-docx-v1', 'document.docx'),
                    ('attachment', xlsx_text, 'openpyxl-v1', 'spreadsheet.xlsx'),
                    ('attachment', image_text, 'image-ocr-v1', 'image'),
                ):
                    for index, (title, extracted) in enumerate(
                            split_extracted_chunks(text, fallback)):
                        actual_kind = kind
                        inventory_item = next((item for item in inventory
                                               if item['title'] == title and
                                               (item['kind'] == kind or
                                                {item['kind'], kind} == {
                                                    'ics', 'invitation_card'})), None)
                        if inventory_item:
                            inventory.remove(inventory_item)
                            actual_kind = inventory_item['kind']
                        parts.append({
                            'kind': actual_kind,
                            'locator': (inventory_item['locator'] if inventory_item
                                        else f'{actual_kind}:{title}:{index}'),
                            'title': title,
                            'body': extracted,
                            'extraction_status': 'extracted',
                            'extractor_version': version,
                            'source_url': None,
                            'metadata': extraction_metadata(title, extracted),
                        })
                for raw_part in getattr(self, '_last_ics_raw_parts', []):
                    locator = raw_part['locator']
                    inventory_item = next((item for item in inventory
                                           if item['locator'] == locator), None)
                    if inventory_item:
                        inventory.remove(inventory_item)
                    parts.append({
                        'kind': 'ics', 'locator': locator,
                        'title': raw_part['title'], 'body': raw_part['body'],
                        'extraction_status': 'extracted',
                        'extractor_version': 'ics-raw-v2', 'source_url': None,
                        'metadata': {'locator': locator, 'format': 'raw-ics'},
                    })
                    for event in ics_event_inventory(raw_part['body'], locator):
                        parts.append({
                            'kind': 'ics_event', 'locator': event['locator'],
                            'title': event['summary'], 'body': event['raw'],
                            'extraction_status': 'extracted',
                            'extractor_version': 'ics-vevent-v2',
                            'source_url': None,
                            'metadata': event,
                        })
                # Extraction failure is itself durable information. Ensure
                # every supported MIME child has a row even if its extractor
                # produced no text.
                for item in inventory:
                    parts.append({
                        'kind': item['kind'], 'locator': item['locator'],
                        'title': item['title'], 'body': '',
                        'extraction_status': 'failed',
                        'extractor_version': 'gmail-attachment-inventory-v1',
                        'source_url': None,
                        'metadata': dict(
                            extraction_metadata(item['title'], '',
                                                mime_type=item['mime_type']),
                            mime_type=item['mime_type']),
                    })
                if link_outcomes:
                    for index, outcome in enumerate(link_outcomes):
                        if outcome.get('url'):
                            parts.append({
                                'kind': 'linked_page',
                                'locator': outcome.get('url') or f'link:{index}',
                                'title': outcome.get('url') or 'Linked page',
                                'body': outcome.get('text') or '',
                                'extraction_status': (
                                    'extracted' if outcome.get('text') else
                                    ('unsupported' if 'unsupported' in str(
                                        outcome.get('reason') or '') else 'failed')),
                                'extractor_version': 'camp-link-fetcher-v1',
                                'source_url': outcome.get('url'),
                                'metadata': dict(
                                    extraction_metadata(
                                        outcome.get('url') or 'Linked page',
                                        outcome.get('text') or '', outcome),
                                    outcome={
                                        key: value for key, value in outcome.items()
                                        if key != 'text'}),
                            })
                recorded_urls = {part.get('source_url') for part in parts
                                 if part.get('source_url')}
                # An unapproved HTML URL is useful audit information, but it
                # is not a source the writer can read.  Newsletters commonly
                # have thousands of tracking pixels and icon links; making
                # each one a journal record starves actual email intake.
                unfetched_links = [url for url in html_link_inventory(raw_html)
                                   if url not in recorded_urls]
                if unfetched_links:
                    result['source_link_inventory'] = {
                        'unfetched_count': len(unfetched_links),
                        'unfetched_urls': unfetched_links,
                    }
                result['source_body'] = email_body
                result['source_parts'] = parts
            # Complete source capture (source_capture.py, default OFF): only a
            # build that bound a collector on this client stores anything.
            capture = getattr(self, '_source_capture', None)
            if capture is not None:
                capture.capture_message(
                    message_id, message, body=email_body, raw_html=raw_html,
                    transcripts={'pdf': pdf_text, 'ics': ics_text,
                                 'docx': docx_text, 'xlsx': xlsx_text,
                                 'image': image_text},
                    owner_id=(getattr(self, '_source_capture_owner', None)
                              or getattr(self, '_mailbox_user_id', None)),
                    linked_pages=sum(1 for o in link_outcomes
                                     if o.get('chars')) if linked_text else 0,
                    linked_outcomes=link_outcomes,
                    linked_text_chars=len(linked_text or ''),
                    extraction={
                        'status': result.get('attachment_extraction_status'),
                        'pdf_failed': bool(result.get('pdf_extraction_failed')),
                        'pdf_unread': int(pdf_status.get('empty') or 0),
                        'pdf_partial': int(pdf_status.get('partial') or 0),
                    },
                    extractor_versions={
                        'pdf': 'pypdf+ocr-v1', 'ics': 'ics-v1',
                        'docx': 'python-docx-v1', 'xlsx': 'openpyxl-v1',
                        'image': self._IMAGE_OCR_EXTRACTOR_VERSION},
                    writer_body=result.get('body'))
            return result

        except HttpError as error:
            print(f"Error fetching email {message_id}: {error}")
            return None

    # Large attachments (school newsletter PDFs are routinely 1-5 MB) aren't
    # inlined with format=full and need an explicit fetch — historically the
    # fragile step that, when it hiccupped, silently lost the whole newsletter.
    _PDF_FETCH_MAX_ATTEMPTS = 3

    @staticmethod
    def _attachment_part_id(part, index):
        body = part.get('body', {}) or {}
        attachment_id = body.get('attachmentId')
        if attachment_id:
            return str(attachment_id)
        raw = json.dumps(part, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False).encode('utf-8')
        import hashlib
        return f'inline-{index}-{hashlib.sha256(raw).hexdigest()}'

    def _checkpoint_attachment_part(
            self, kind, message_id, part, index, extractor_version,
            producer, completed_when):
        """Return one extraction and whether it has a typed completion."""
        checkpoint = getattr(self, '_briefing_checkpoint_context', None)
        part_id = self._attachment_part_id(part, index)
        if checkpoint is None:
            value = producer(part)
            return value, bool(completed_when(value))
        inputs = {
            'provider': 'gmail', 'message_id': str(message_id),
            'kind': str(kind), 'attachment_id': part_id,
            'source_version': part,
            'extractor_version': str(extractor_version),
        }
        stage = f'gmail-extraction:{message_id}:{kind}:{part_id}'
        saved = checkpoint.load(stage, inputs)
        if (isinstance(saved, dict)
                and saved.get('status') in {'completed', 'empty'}):
            return saved.get('value'), True
        value = producer(part)
        completed = bool(completed_when(value))
        if completed:
            status = 'empty' if value in ('', None, [], {}) else 'completed'
            checkpoint.save(
                stage, inputs, {'status': status, 'value': value})
        return value, completed

    def _checkpoint_attachment_parts(
            self, kind, message_id, parts, extractor_version, producer):
        """Checkpoint parts independently and return values in MIME order."""
        values = []
        all_complete = True
        for index, part in enumerate(parts):
            checkpoint = getattr(self, '_briefing_checkpoint_context', None)
            part_id = self._attachment_part_id(part, index)
            inputs = {
                'provider': 'gmail', 'message_id': str(message_id),
                'kind': str(kind), 'attachment_id': part_id,
                'source_version': part,
                'extractor_version': str(extractor_version),
            }
            stage = f'gmail-extraction:{message_id}:{kind}:{part_id}'
            saved = checkpoint.load(stage, inputs) if checkpoint else None
            if (isinstance(saved, dict)
                    and saved.get('status') in {'completed', 'empty'}):
                value, completed = saved.get('value'), True
            else:
                value, outcome = producer(part)
                if outcome is True:
                    outcome = 'empty' if value in ('', None, [], {}) else 'completed'
                elif outcome is False:
                    outcome = 'failed'
                completed = outcome in {'completed', 'empty'}
                if checkpoint is not None and completed:
                    checkpoint.save(
                        stage, inputs,
                        {'status': outcome, 'value': value})
            values.append(value)
            all_complete = all_complete and completed
        return values, all_complete

    def _extract_pdf_parts_checkpointed(self, payload, message_id):
        parts = []
        self._collect_pdf_parts(payload, parts)
        empty = {'text': '', 'parts': 0, 'errored': 0, 'empty': 0,
                 'ocred': 0, 'partial': 0, 'empty_filenames': []}
        if not parts:
            return empty, True
        def produce(part):
            value = self._extract_pdf_text_with_status(part, message_id)
            if bool(value.get('errored')) or int(value.get('parts') or 0) != 1:
                return value, 'failed'
            return value, ('completed' if value.get('text') else 'empty')
        values, complete = self._checkpoint_attachment_parts(
            'pdf', message_id, parts, 'pypdf+ocr-v1', produce)
        combined = dict(empty)
        combined['parts'] = len(parts)
        combined['text'] = '\n\n'.join(
            value.get('text') or '' for value in values
            if value.get('text')).strip()
        for key in ('errored', 'empty', 'ocred', 'partial'):
            combined[key] = sum(int(value.get(key) or 0) for value in values)
        combined['empty_filenames'] = [
            name for value in values
            for name in (value.get('empty_filenames') or [])]
        return combined, complete

    def _extract_ics_parts_checkpointed(self, payload, message_id):
        parts = []
        self._collect_ics_parts(payload, parts)
        self._last_ics_raw_parts = []
        if not parts:
            return '', True

        def produce(part):
            text = self._extract_ics_attachments(part, message_id)
            raw_parts = list(getattr(self, '_last_ics_raw_parts', []) or [])
            size = int((part.get('body', {}) or {}).get('size') or 0)
            if bool(raw_parts) or size > 2 * 1024 * 1024:
                outcome = 'completed' if text else 'empty'
            else:
                outcome = 'failed'
            return {'text': text, 'raw_parts': raw_parts}, outcome

        values, complete = self._checkpoint_attachment_parts(
            'ics', message_id, parts, 'ics-prose-v1', produce)
        self._last_ics_raw_parts = [
            raw for value in values for raw in (value.get('raw_parts') or [])]
        text = '\n\n'.join(
            value.get('text') or '' for value in values
            if value.get('text')).strip()
        return text, complete

    def _extract_text_parts_checkpointed(
            self, kind, payload, message_id, extractor_version,
            collector, extractor):
        parts = []
        collector(payload, parts)
        if not parts:
            return '', True
        def produce(part):
            body = part.get('body', {}) or {}
            if body.get('attachmentId') and not body.get('data'):
                try:
                    if self._fetch_part_attachment_data(
                            message_id, body['attachmentId'], part) is None:
                        return '', 'failed'
                except Exception:
                    return '', 'failed'
            value = extractor(part, message_id)
            # Empty text is a valid completed extraction when the MIME bytes
            # were present. Only an explicit fetch/producer failure is pending.
            return value, ('completed' if value else 'empty')
        values, complete = self._checkpoint_attachment_parts(
            kind, message_id, parts, extractor_version,
            produce)
        return '\n\n'.join(value for value in values if value), complete

    # Image reads keep a per-JOB attempt budget (sms_media.MAX_ATTEMPTS). A
    # build that restarts finds the spent count in its checkpoint and does
    # not buy three more paid tries. Once the budget is gone the part stays
    # pending; only a resume this long after the last failure is a
    # deliberate recovery and gets a fresh budget — never an immediate loop.
    _IMAGE_OCR_RECOVERY_COOLDOWN_SECONDS = 15 * 60
    _IMAGE_OCR_EXTRACTOR_VERSION = 'image-ocr-v2'

    def _image_parts_for_ocr(self, payload):
        """Attached images, then gated inline images, in MIME order."""
        parts = []
        self._collect_image_parts(payload, parts)
        attached = list(parts)
        inline = []
        if self._inline_image_ocr_enabled():
            inline_parts = []
            self._collect_inline_image_parts(payload, inline_parts)
            candidates = inline_parts[:self._INLINE_IMG_MAX_PER_EMAIL]
            inline = [part for part in candidates if not (
                (part.get('body', {}) or {}).get('size') and (
                    int((part.get('body', {}) or {}).get('size'))
                    < self._INLINE_IMG_MIN_BYTES or
                    int((part.get('body', {}) or {}).get('size'))
                    > self._INLINE_IMG_MAX_BYTES))]
        return ([(part, False) for part in attached]
                + [(part, True) for part in inline])

    def _extract_image_parts_checkpointed(self, payload, message_id):
        """Checkpointed image OCR with TYPED outcomes.

        Saved states per part:
          completed  — text; the value is the labelled transcription
          empty      — the model read the picture and found no text
          unreadable — the provider will never accept this request as sent
                       (e.g. xAI rejects a 23x19 signature logo); terminal,
                       no text, never reused as "no text" by anything
          failed     — a read that did not happen (timeout, 429, auth), or a
                       transcription still cut off after the escalated
                       re-read. NOT completed: the build stays pending and
                       the existing recovery path retries it. `attempts`
                       carries the spent budget across a restart.
          partial    — cut-off text KEPT for this render, NOT complete: the
                       part stays pending so a later read (at the bigger
                       token cap) can finish the transcription.
        """
        import sms_media
        pairs = self._image_parts_for_ocr(payload)
        if not pairs:
            return '', True
        checkpoint = getattr(self, '_briefing_checkpoint_context', None)
        values = []
        all_complete = True
        for index, (part, inline) in enumerate(pairs):
            part_id = self._attachment_part_id(part, index)
            inputs = {
                'provider': 'gmail', 'message_id': str(message_id),
                'kind': 'image', 'attachment_id': part_id,
                'source_version': part,
                'extractor_version': self._IMAGE_OCR_EXTRACTOR_VERSION,
            }
            stage = f'gmail-extraction:{message_id}:image:{part_id}'
            saved = checkpoint.load(stage, inputs) if checkpoint else None
            attempts_used = 0
            resume_max_tokens = None
            if isinstance(saved, dict):
                status = saved.get('status')
                if status in {'completed', 'empty', 'unreadable'}:
                    values.append(saved.get('value') or '')
                    continue
                if status in {'failed', 'partial'}:
                    attempts_used = int(saved.get('attempts') or 0)
                    if attempts_used >= sms_media.MAX_ATTEMPTS:
                        if self._image_ocr_recovery_due(saved):
                            print(f"[image-ocr] deliberate recovery of "
                                  f"{message_id}:{part_id} after a spent "
                                  f"budget; granting a fresh one")
                            attempts_used = 0
                        else:
                            print(f"[image-ocr] {message_id}:{part_id} budget "
                                  f"spent ({attempts_used}/"
                                  f"{sms_media.MAX_ATTEMPTS}); leaving pending "
                                  f"for later recovery")
                            # A cut-off flyer's text is kept for this render
                            # even while the transcription stays incomplete.
                            values.append(saved.get('value') or '')
                            all_complete = False
                            continue
                    if status == 'partial':
                        # Do not waste the resumed attempt re-truncating at
                        # the small cap that already failed once.
                        resume_max_tokens = sms_media.MAX_OCR_TOKENS_RETRY
            # A killed-mid-flight or killed-during-backoff attempt must stay
            # accounted for, so the reservation lands on disk BEFORE the
            # provider is ever called — a restart then spends only the
            # budget that is actually left.
            on_attempt = None
            if checkpoint is not None:
                reservation_value = (
                    saved.get('value') or ''
                    if isinstance(saved, dict) and saved.get('status') == 'partial'
                    else '')

                def on_attempt(attempt_number, event, error_class='',
                               _stage=stage, _inputs=inputs,
                               _value=reservation_value):
                    checkpoint.save(_stage, _inputs, {
                        'status': 'partial' if _value else 'failed',
                        'value': _value,
                        'outcome': ('in_flight' if event == 'reserved'
                                    else event),
                        'reason': event, 'attempts': attempt_number,
                        'error_type': error_class,
                        'failed_at': self._image_ocr_now_iso()})
            label, outcome = self._image_part_outcome(
                part, message_id, inline=inline, attempts_used=attempts_used,
                on_attempt=on_attempt, max_tokens=resume_max_tokens)
            value = f'{label}\n{outcome.text}' if outcome.text else ''
            if outcome.status in (sms_media.STATUS_TEXT,
                                  sms_media.STATUS_NO_TEXT,
                                  sms_media.STATUS_SKIPPED):
                record = {
                    'status': 'completed' if outcome.text else 'empty',
                    'value': value, 'outcome': outcome.status,
                    'reason': outcome.reason,
                }
                completed = True
            elif (outcome.status == sms_media.STATUS_FAILED
                    and not outcome.retryable):
                print(f"[image-ocr] {message_id}:{part_id} unreadable by the "
                      f"provider ({outcome.reason}: {outcome.error_type}); "
                      f"not retrying in any build")
                record = {'status': 'unreadable', 'value': '',
                          'outcome': outcome.status, 'reason': outcome.reason,
                          'error_type': outcome.error_type}
                completed = True
            elif (outcome.status == sms_media.STATUS_UNCERTAIN
                    and outcome.reason == 'truncated' and outcome.text):
                # The read escalated the cap and is still cut off (or the
                # escalation attempt itself failed) — the text is kept for
                # this render, but the part stays pending so a later read
                # can finish the transcription.
                print(f"[image-ocr] {message_id}:{part_id} transcription "
                      f"still cut off at {outcome.max_tokens} tokens; "
                      f"keeping partial text, left pending for recovery")
                record = {'status': 'partial', 'value': value,
                          'outcome': outcome.status, 'reason': outcome.reason,
                          'attempts': int(outcome.attempts or 0),
                          'failed_at': self._image_ocr_now_iso()}
                completed = False
            else:
                # failed-retryable or uncertain: keep the partial text for
                # THIS render (a cut-off flyer beats an invisible one) but
                # do not call the part complete.
                total = int(outcome.attempts or 0)
                record = {'status': 'failed', 'value': value,
                          'outcome': outcome.status, 'reason': outcome.reason,
                          'attempts': total,
                          'error_type': outcome.error_type,
                          'failed_at': self._image_ocr_now_iso()}
                completed = False
                print(f"[image-ocr] {message_id}:{part_id} {outcome.status} "
                      f"({outcome.reason}) after {total}/"
                      f"{sms_media.MAX_ATTEMPTS} attempt(s); left retryable")
            if checkpoint is not None:
                checkpoint.save(stage, inputs, record)
            values.append(value)
            all_complete = all_complete and completed
        return '\n\n'.join(v for v in values if v), all_complete

    @staticmethod
    def _image_ocr_now_iso():
        return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    def _image_ocr_recovery_due(self, saved) -> bool:
        """A spent budget may be renewed only after the cooldown."""
        stamp = (saved or {}).get('failed_at') or ''
        try:
            failed_at = datetime.strptime(
                stamp, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return False
        age = (datetime.now(timezone.utc) - failed_at).total_seconds()
        return age >= self._IMAGE_OCR_RECOVERY_COOLDOWN_SECONDS

    def _image_part_outcome(self, part, message_id, inline=False,
                            attempts_used=0, on_attempt=None,
                            max_tokens=None):
        """`(label, OcrOutcome)` for one image MIME part.

        Fetch problems are a retryable failure (the bytes never arrived), a
        size-window miss is `skipped`, and everything else is whatever the
        vision reader says.
        """
        import sms_media
        body = part.get('body', {}) or {}
        size = body.get('size') or 0
        label = ('[inline image]' if inline
                 else f"[{part.get('filename') or 'image.png'}]")
        if inline:
            if size and (size < self._INLINE_IMG_MIN_BYTES
                         or size > self._INLINE_IMG_MAX_BYTES):
                return label, sms_media.OcrOutcome(
                    sms_media.STATUS_SKIPPED, reason='size_window')
            allow_vision = self._inline_image_ocr_enabled()
        else:
            if size and size > 20 * 1024 * 1024:
                return label, sms_media.OcrOutcome(
                    sms_media.STATUS_SKIPPED, reason='too_large')
            allow_vision = self._pdf_picture_ocr_enabled()
        try:
            data = self._part_image_data(part, message_id)
        except Exception as e:                        # noqa: BLE001
            return label, sms_media.OcrOutcome(
                sms_media.STATUS_FAILED, reason='fetch_failed',
                retryable=True, error_type=type(e).__name__)
        if not data:
            return label, sms_media.OcrOutcome(
                sms_media.STATUS_FAILED, reason='fetch_failed',
                retryable=True)
        try:
            raw = base64.urlsafe_b64decode(data)
        except Exception as e:                        # noqa: BLE001
            return label, sms_media.OcrOutcome(
                sms_media.STATUS_FAILED, reason='decode_failed',
                retryable=False, error_type=type(e).__name__)
        if inline and (len(raw) < self._INLINE_IMG_MIN_BYTES
                       or len(raw) > self._INLINE_IMG_MAX_BYTES):
            return label, sms_media.OcrOutcome(
                sms_media.STATUS_SKIPPED, reason='size_window')
        ctype = (part.get('mimeType') or 'image/png').lower()
        return label, self._ocr_image_outcome(
            raw, ctype, allow_vision=allow_vision,
            attempts_used=attempts_used, message_id=str(message_id or ''),
            on_attempt=on_attempt, max_tokens=max_tokens)

    def _pdf_fetch_sleep(self, seconds):
        """Backoff between attachment-fetch retries. Isolated as a method so
        tests can stub it out (no real sleeping)."""
        import time
        time.sleep(seconds)

    def _fetch_attachment_data(self, message_id: str, attachment_id: str,
                               source_version=None):
        """Fetch one attachment's base64 data, retrying transient errors.
        Raises the last exception if every attempt fails (the caller counts
        that as an errored part rather than swallowing it silently)."""
        checkpoint = getattr(self, '_briefing_checkpoint_context', None)
        inputs = {
            'provider': 'gmail', 'message_id': str(message_id),
            'attachment_id': str(attachment_id),
            'source_version': source_version,
            'payload_version': 1,
        }
        if checkpoint is not None:
            saved = checkpoint.load(
                f'gmail-attachment:{message_id}:{attachment_id}', inputs)
            if (isinstance(saved, dict) and saved.get('status') == 'completed'
                    and saved.get('data')):
                self._remember_capture_bytes(
                    message_id, attachment_id, saved.get('data'))
                return saved.get('data')
        last_exc = None
        for attempt in range(self._PDF_FETCH_MAX_ATTEMPTS):
            try:
                att = _execute_read(
                    self.service.users().messages().attachments().get(
                        userId='me',
                        messageId=message_id,
                        id=attachment_id,
                    ))
                data = att.get('data')
                if checkpoint is not None and data:
                    checkpoint.save(
                        f'gmail-attachment:{message_id}:{attachment_id}',
                        inputs, {'status': 'completed', 'data': data})
                self._remember_capture_bytes(message_id, attachment_id, data)
                return data or None
            except Exception as e:
                last_exc = e
                if attempt < self._PDF_FETCH_MAX_ATTEMPTS - 1:
                    self._pdf_fetch_sleep(0.5 * (attempt + 1))
        raise last_exc

    def _note_capture_gap(self, message_id, kind, status, part):
        """Source capture (off by default): a part this reader skipped is
        not a complete read. No collector bound: no-op."""
        if getattr(self, '_source_capture', None) is not None:
            import source_capture
            source_capture.note_extraction(self, message_id, kind, status,
                                           part=part)

    def _note_missing_reader(self, payload, message_id, kind, collect):
        """The library that reads this kind of file is not installed: every
        such part went unread."""
        if getattr(self, '_source_capture', None) is None:
            return
        parts = []
        try:
            collect(payload, parts)
        except Exception:                                   # noqa: BLE001
            return
        for part in parts:
            self._note_capture_gap(message_id, kind, 'reader_missing', part)

    def _remember_capture_bytes(self, message_id, attachment_id, data):
        """Hand the bytes this build just fetched to source capture, so it
        never fetches them a second time. No collector bound: no-op."""
        capture = getattr(self, '_source_capture', None)
        if capture is not None and data:
            capture.remember_bytes(message_id, attachment_id, data)

    def _fetch_part_attachment_data(self, message_id, attachment_id, part):
        """Include MIME metadata in live checkpoint identity."""
        if getattr(self, '_briefing_checkpoint_context', None) is not None:
            return self._fetch_attachment_data(
                message_id, attachment_id, source_version=part)
        return self._fetch_attachment_data(message_id, attachment_id)

    def _extract_pdf_text_with_status(self, payload: Dict, message_id: str) -> Dict:
        """Walk MIME parts, pull text from PDFs, and report what happened.

        Returns {'text': str, 'parts': int, 'errored': int, 'empty': int}:
          parts   — number of PDF parts found
          errored — parts whose fetch/parse threw (after retries) or returned
                    no bytes; RETRYABLE (usually a transient fetch error)
          empty   — parts that returned bytes and yielded no text even after
                    OCR (a picture PDF we still could not read; not retryable)
          ocred   — parts that had no text layer but DID give up text once the
                    page pictures were read

        A school calendar exported as a picture has no text layer at all, so
        `extract_text` returns nothing for every page and the dates a parent
        needs are invisible. Those pages are read by OCR before a part is
        called empty (2026-08-31) — see `_ocr_pdf_page_images`.

        Still fails open on `text` (a bad PDF never drops the email), but the
        counts let the caller distinguish "no PDF" from "a PDF we failed to
        read" — the distinction that was missing when school newsletters
        silently vanished (Sarah Shugar 1S Update, 2026-06-07).
        """
        # `partial` counts parts read only in part (a page whose text layer
        # threw, a picture read that left pages out). Source capture reads
        # it; the letter does not.
        result = {'text': '', 'parts': 0, 'errored': 0, 'empty': 0,
                  'ocred': 0, 'partial': 0, 'empty_filenames': []}
        try:
            from pypdf import PdfReader
        except ImportError:
            print("[Gmail] pypdf not available — skipping PDF attachment extraction")
            return result

        import io

        pdf_parts = []
        self._collect_pdf_parts(payload, pdf_parts)
        result['parts'] = len(pdf_parts)
        if not pdf_parts:
            return result

        chunks = []
        for part in pdf_parts:
            try:
                body = part.get('body', {}) or {}
                attachment_id = body.get('attachmentId')
                data = body.get('data')
                if attachment_id and not data:
                    data = self._fetch_part_attachment_data(
                        message_id, attachment_id, part)
                if not data:
                    result['errored'] += 1
                    continue
                pdf_bytes = base64.urlsafe_b64decode(data)
                reader = PdfReader(io.BytesIO(pdf_bytes))
                pages_text = []
                page_errors = 0
                pages_without_text = 0
                for page in reader.pages:
                    try:
                        t = page.extract_text() or ''
                    except Exception:
                        t = ''
                        page_errors += 1
                    if t.strip():
                        pages_text.append(t.strip())
                    else:
                        # A page with no text layer beside pages that have
                        # one (a typed cover plus a scanned calendar) was
                        # not read. Only source capture looks at this.
                        pages_without_text += 1
                filename = part.get('filename') or 'attachment.pdf'
                if pages_text and (page_errors or pages_without_text):
                    result['partial'] += 1
                if pages_text:
                    chunks.append(f"[{filename}]\n" + '\n\n'.join(pages_text))
                else:
                    # No text layer: the calendar is a picture. Read the page
                    # pictures rather than reporting nothing.
                    self._pdf_ocr_gaps = []
                    ocr_text = self._ocr_pdf_page_images(reader, filename)
                    if ocr_text:
                        result['ocred'] += 1
                        if getattr(self, '_pdf_ocr_gaps', None):
                            result['partial'] += 1
                        chunks.append(f"[{filename}]\n{ocr_text}")
                    else:
                        result['empty'] += 1
                        # Remember the filename of a picture PDF we still could
                        # not read so the parser can emit a deterministic 'open
                        # the attached <filename>' pointer (finding #11)
                        # instead of nothing.
                        result['empty_filenames'].append(filename)
            except Exception as e:
                print(f"[Gmail] PDF extraction failed for one part: {e}")
                result['errored'] += 1
                continue

        if chunks:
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
            result['text'] = combined.strip()
        return result

    def _extract_pdf_attachments(self, payload: Dict, message_id: str) -> str:
        """Back-compat thin wrapper — just the concatenated PDF text. Prefer
        _extract_pdf_text_with_status when you need the failure signal."""
        return self._extract_pdf_text_with_status(payload, message_id)['text']

    # A picture PDF is a handful of full-page scans, so these caps are
    # generous for a real school calendar and still bound the cost of a
    # pathological 200-page attachment.
    _PDF_OCR_MAX_PAGES = 6
    _PDF_OCR_MAX_IMAGES = 8
    # A full page scan is hundreds of pixels on a side. Anything smaller is a
    # crest or a signature, and OCRing it buys nothing.
    _PDF_OCR_MIN_PIXELS = 400

    @staticmethod
    def _pdf_picture_ocr_enabled() -> bool:
        """Reading a picture PDF costs one vision call per page, so keep an
        emergency brake — but ON by default. A school calendar exported as a
        picture is the ONLY copy of those dates a parent has; shipping this
        off by default would ship nothing (founder, 2026-08-31: "it must read
        dates even if the PDF is a picture with no real text").

        Set PDF_PICTURE_OCR_ENABLED=0 to stop the spend. Read at call time so
        a Render env flip takes effect on the next scan, no redeploy."""
        v = (os.environ.get('PDF_PICTURE_OCR_ENABLED') or '').strip().lower()
        if v in ('0', 'false', 'no', 'off'):
            return False
        return True

    def _ocr_pdf_page_images(self, reader, filename: str = '') -> str:
        """Read the dates off a PDF that has no text layer.

        A calendar exported to PDF as an image gives `extract_text` nothing on
        every page, so before 2026-08-31 the whole attachment reported empty
        and first day / orientation were invisible. Each page of a scan is one
        big embedded raster, which pypdf hands over directly — no rasterizer
        and no system binary, which matters because Render's Python runtime has
        neither poppler nor tesseract.

        OCR runs through the vision engine (`_ocr_image_bytes`) because that is
        the one that actually works in prod. Fail-open to '' throughout: a
        picture we cannot read must never drop the email.
        """
        # What this read could not cover (pages past the cap, a page whose
        # pictures could not be opened, a read that failed or came back
        # empty). Only source capture looks at it; the letter is unchanged.
        gaps = self._pdf_ocr_gaps = []
        if not self._pdf_picture_ocr_enabled():
            gaps.append('picture_ocr_off')
            return ''
        try:
            from PIL import Image
        except Exception:
            gaps.append('image_library_missing')
            return ''
        import io as _io

        texts = []
        seen_images = 0
        try:
            all_pages = list(reader.pages)
        except Exception:
            gaps.append('pages_unreadable')
            return ''
        if len(all_pages) > self._PDF_OCR_MAX_PAGES:
            gaps.append('pages_over_cap')
        pages = all_pages[:self._PDF_OCR_MAX_PAGES]

        for page_no, page in enumerate(pages):
            if seen_images >= self._PDF_OCR_MAX_IMAGES:
                gaps.append('images_over_cap')
                break
            try:
                images = list(page.images)
            except Exception:
                gaps.append('page_images_unreadable')
                continue
            for embedded in images:
                if seen_images >= self._PDF_OCR_MAX_IMAGES:
                    gaps.append('images_over_cap')
                    break
                try:
                    raw = getattr(embedded, 'data', None) or b''
                    if not raw:
                        continue
                    try:
                        pil = Image.open(_io.BytesIO(raw))
                    except Exception:
                        continue
                    w, h = pil.size
                    if (w < self._PDF_OCR_MIN_PIXELS
                            or h < self._PDF_OCR_MIN_PIXELS):
                        continue
                    raw, ctype = self._pdf_image_for_ocr(pil, raw)
                    if not raw:
                        continue
                    seen_images += 1
                    text = self._ocr_image_bytes(raw, ctype, allow_vision=True,
                                                 caller='gmail_pdf_ocr')
                    if text:
                        texts.append(text.strip())
                    else:
                        gaps.append('page_read_no_text')
                except Exception as e:
                    print(f"[Gmail] picture-PDF OCR failed on page "
                          f"{page_no + 1}: {type(e).__name__}")
                    gaps.append('page_read_failed')
                    continue

        if not texts:
            if seen_images:
                print(f"[Gmail] picture-PDF OCR read {seen_images} page image(s) "
                      f"of {filename or 'attachment.pdf'} and got no text")
            return ''
        print(f"[Gmail] picture-PDF OCR recovered text from "
              f"{filename or 'attachment.pdf'} ({seen_images} page image(s))")
        return '\n\n'.join(texts)

    @staticmethod
    def _pdf_image_for_ocr(pil, raw: bytes):
        """`(bytes, content_type)` the vision OCR will accept.

        A page raster inside a PDF is usually already JPEG or PNG and rides
        through untouched. Anything else (CCITT/TIFF fax scans, which is how
        some school offices' copiers export) is re-encoded to PNG rather than
        dropped — those are exactly the scans whose dates we want. ('', '')
        when it cannot be made usable."""
        fmt = (getattr(pil, 'format', '') or '').upper()
        direct = {'JPEG': 'image/jpeg', 'PNG': 'image/png',
                  'GIF': 'image/gif', 'WEBP': 'image/webp'}
        if fmt in direct:
            return raw, direct[fmt]
        try:
            import io as _io
            buf = _io.BytesIO()
            pil.convert('RGB').save(buf, format='PNG')
            return buf.getvalue(), 'image/png'
        except Exception:
            return b'', ''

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

    def _extract_ics_attachments(self, payload: Dict, message_id: str) -> str:
        """B-27: walk MIME parts and pull text out of any .ics calendar
        attachments. Returns the concatenated prose of all .ics files
        in the message. Empty string if none or all extractions failed.
        Fails open — a bad .ics doesn't drop the email.

        Camp confirmations, doctor appointments, sports schedules
        routinely include .ics. Without this the only signal would be
        whatever the human-readable email body says — often just
        'See attached invite.'
        """
        self._last_ics_raw_parts = []
        try:
            from ics_parser import parse_ics_to_prose
        except ImportError as e:
            print(f"[Gmail] ics_parser not available: {e}")
            return ''

        ics_parts: List[Dict] = []
        self._collect_ics_parts(payload, ics_parts)
        if not ics_parts:
            return ''

        chunks: List[str] = []
        # .ics is plain text; even a large recurring calendar is well under
        # this. Cap before decode (mirrors the image path) so a pathological
        # multi-MB attachment can't blow up memory / the hand-rolled parser.
        MAX_ICS_SIZE = 2 * 1024 * 1024  # 2 MB — anything larger we skip
        for index, part in enumerate(ics_parts):
            try:
                body = part.get('body', {}) or {}
                size = body.get('size') or 0
                if size and size > MAX_ICS_SIZE:
                    print(f"[Gmail] .ics part skipped: {size} bytes > cap")
                    self._note_capture_gap(message_id, 'calendar_invite',
                                           'over_size_cap', part)
                    continue
                attachment_id = body.get('attachmentId')
                data = body.get('data')
                if attachment_id and not data:
                    data = self._fetch_part_attachment_data(
                        message_id, attachment_id, part)
                if not data:
                    continue
                raw_bytes = base64.urlsafe_b64decode(data)
                # Belt-and-suspenders: Gmail's size metadata can be absent on
                # inline parts, so re-check the actual decoded length.
                if len(raw_bytes) > MAX_ICS_SIZE:
                    print(f"[Gmail] .ics part skipped post-decode: "
                          f"{len(raw_bytes)} bytes > cap")
                    self._note_capture_gap(message_id, 'calendar_invite',
                                           'over_size_cap', part)
                    continue
                try:
                    ics_text = raw_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    ics_text = raw_bytes.decode('utf-8', errors='replace')
                filename = part.get('filename') or 'invite.ics'
                locator = (body.get('attachmentId') or
                           f"ics:{filename}:{index}")
                self._last_ics_raw_parts.append({
                    'locator': locator, 'title': filename, 'body': ics_text})
                prose = parse_ics_to_prose(ics_text)
                if prose:
                    chunks.append(f'[{filename}]\n{prose}')
            except Exception as e:
                print(f"[Gmail] .ics extraction failed for one part: {e}")
                # Source capture (off by default): a part we could not read
                # is never a complete read, checkpoint or not.
                if getattr(self, '_source_capture', None) is not None:
                    import source_capture
                    source_capture.note_extraction(
                        self, message_id, 'calendar_invite', 'failed',
                        type(e).__name__, part=part)
                continue

        if not chunks:
            return ''
        return '\n\n'.join(chunks)

    def _extract_docx_attachments(self, payload: Dict, message_id: str,
                                  _raise_errors: bool = False) -> str:
        """B-28: extract text from .docx Word attachments. Camp emails
        often ship packing lists, registration forms, and parent
        handbooks as .docx. Fails open."""
        try:
            from docx import Document  # python-docx
        except ImportError:
            self._note_missing_reader(payload, message_id, 'docx',
                                      self._collect_docx_parts)
            return ''
        import io
        parts: List[Dict] = []
        self._collect_docx_parts(payload, parts)
        if not parts:
            return ''
        chunks: List[str] = []
        for part in parts:
            try:
                body = part.get('body', {}) or {}
                attachment_id = body.get('attachmentId')
                data = body.get('data')
                if attachment_id and not data:
                    data = self._fetch_part_attachment_data(
                        message_id, attachment_id, part)
                if not data:
                    continue
                raw = base64.urlsafe_b64decode(data)
                doc = Document(io.BytesIO(raw))
                paragraphs = [p.text for p in doc.paragraphs if p.text]
                # Tables — flatten as 'col1 | col2 | col3' per row
                for table in doc.tables:
                    for row in table.rows:
                        cells = [c.text.strip() for c in row.cells]
                        if any(cells):
                            paragraphs.append(' | '.join(cells))
                if paragraphs:
                    filename = part.get('filename') or 'document.docx'
                    chunks.append(f"[{filename}]\n" + '\n'.join(paragraphs))
            except Exception as e:
                print(f"[Gmail] .docx extraction failed for one part: {e}")
                if getattr(self, '_source_capture', None) is not None:
                    import source_capture
                    source_capture.note_extraction(
                        self, message_id, 'docx', 'failed', type(e).__name__,
                        part=part)
                if _raise_errors:
                    raise
                continue
        return '\n\n'.join(chunks)

    def _collect_docx_parts(self, payload: Dict, out: List[Dict]):
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        if 'wordprocessingml' in mime_type or filename.endswith('.docx'):
            out.append(payload)
            return
        for part in payload.get('parts', []) or []:
            self._collect_docx_parts(part, out)

    def _extract_xlsx_attachments(self, payload: Dict, message_id: str,
                                  _raise_errors: bool = False) -> str:
        """B-29: extract text from .xlsx Excel attachments. Camp /
        sports schedules + class rosters often ship as .xlsx. Fails
        open. Output is row-by-row tab-separated, capped per sheet to
        keep token budget bounded."""
        try:
            from openpyxl import load_workbook
        except ImportError:
            self._note_missing_reader(payload, message_id, 'xlsx',
                                      self._collect_xlsx_parts)
            return ''
        import io
        parts: List[Dict] = []
        self._collect_xlsx_parts(payload, parts)
        if not parts:
            return ''
        chunks: List[str] = []
        MAX_ROWS_PER_SHEET = 100  # cap to bound token cost
        for part in parts:
            try:
                body = part.get('body', {}) or {}
                attachment_id = body.get('attachmentId')
                data = body.get('data')
                if attachment_id and not data:
                    data = self._fetch_part_attachment_data(
                        message_id, attachment_id, part)
                if not data:
                    continue
                raw = base64.urlsafe_b64decode(data)
                wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
                sheet_chunks = []
                for ws in wb.worksheets:
                    rows = []
                    for i, row in enumerate(ws.iter_rows(values_only=True)):
                        if i >= MAX_ROWS_PER_SHEET:
                            rows.append(f'[truncated after {MAX_ROWS_PER_SHEET} rows]')
                            break
                        cells = [
                            (str(c).strip() if c is not None else '')
                            for c in row
                        ]
                        if any(cells):
                            rows.append('\t'.join(cells))
                    if rows:
                        sheet_chunks.append(f"[Sheet: {ws.title}]\n" + '\n'.join(rows))
                wb.close()
                if sheet_chunks:
                    filename = part.get('filename') or 'spreadsheet.xlsx'
                    chunks.append(f"[{filename}]\n" + '\n\n'.join(sheet_chunks))
            except Exception as e:
                print(f"[Gmail] .xlsx extraction failed for one part: {e}")
                if getattr(self, '_source_capture', None) is not None:
                    import source_capture
                    source_capture.note_extraction(
                        self, message_id, 'xlsx', 'failed', type(e).__name__,
                        part=part)
                if _raise_errors:
                    raise
                continue
        return '\n\n'.join(chunks)

    def _collect_xlsx_parts(self, payload: Dict, out: List[Dict]):
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        if 'spreadsheetml' in mime_type or filename.endswith('.xlsx'):
            out.append(payload)
            return
        for part in payload.get('parts', []) or []:
            self._collect_xlsx_parts(part, out)

    # Size window for inline-image OCR. Below 30KB is almost always a logo,
    # tracking pixel, social icon or signature glyph — never a flyer worth an
    # OCR call. Above 5MB is a photo attachment territory we don't want to pay
    # vision tokens on inline. Cap the number of inline images per email so a
    # gallery-style newsletter can't fan out into many vision calls.
    _INLINE_IMG_MIN_BYTES = 30 * 1024
    _INLINE_IMG_MAX_BYTES = 5 * 1024 * 1024
    _INLINE_IMG_MAX_PER_EMAIL = 2
    _INLINE_OCR_MIME = ('image/jpeg', 'image/png')

    @staticmethod
    def _inline_image_ocr_enabled() -> bool:
        """OFF by default. Inline-image OCR routes each qualifying body image
        through a Claude vision call (sms_media.ocr_image) — a real token cost
        per scanned image — so it ships dark. Flip on with
        GMAIL_INLINE_IMAGE_OCR_ENABLED=1/true/yes/on. Read at call time so a
        Render env flip takes effect on the next scan, no redeploy."""
        v = os.environ.get('GMAIL_INLINE_IMAGE_OCR_ENABLED', '')
        return v.strip().lower() in ('1', 'true', 'yes', 'on')

    def _ocr_image_bytes(self, raw: bytes, content_type: str,
                         allow_vision: bool = False,
                         _raise_errors: bool = False,
                         caller: str = 'gmail_image_ocr') -> str:
        """OCR raw image bytes to text, fail-open to '' on any error.

        A local tesseract is always tried first as a free fast path (dev boxes /
        CI). It is a no-op in prod: Render's pip-only Python runtime does not
        ship the tesseract system binary, so image OCR has silently returned ''
        there (confirmed: docs/CODE_QUALITY_AUDIT_2026-05-29.md, render.yaml).

        Claude vision (sms_media.ocr_image) is the engine that DOES run on
        Render, but it costs tokens per image, so it only runs when
        allow_vision=True — which the callers set from
        GMAIL_INLINE_IMAGE_OCR_ENABLED. With the flag OFF, behavior and cost are
        byte-identical to today's prod (tesseract-only → '' when absent). The
        vision flip is a deliberate, cost-estimated decision, not a side effect
        of this bugfix."""
        import sms_media
        outcome = self._ocr_image_outcome(raw, content_type,
                                          allow_vision=allow_vision,
                                          caller=caller)
        if (_raise_errors and outcome.status == sms_media.STATUS_FAILED
                and outcome.retryable):
            raise ImageReadFailed(outcome.reason, outcome.error_type)
        return (outcome.text or '').strip()

    # The mailbox this client is scanning (users.id). Set by the scan
    # builders (main._build_gmail_client_from_creds, the 2.0 gather); when it
    # is absent no cross-day transcript reuse happens, by construction, so an
    # unattributed client can never read or write another account's rows.
    _mailbox_user_id = None

    def _transcript_store(self):
        """`attachment_transcripts.TranscriptStore` for this mailbox, or None
        (switch off, mailbox unknown, or the store cannot be opened).
        Resolved once per client so a 400-email gather asks once."""
        cached = getattr(self, '_transcript_store_cache', None)
        if cached is not None:
            return cached[0]
        store = None
        user_id = getattr(self, '_mailbox_user_id', None)
        if user_id:
            try:
                import attachment_transcripts
                store = attachment_transcripts.store_for(user_id)
            except Exception as e:                    # noqa: BLE001
                print(f"[attachment-reuse] disabled for this scan: "
                      f"{type(e).__name__}")
                store = None
        self._transcript_store_cache = (store,)
        return store

    def _ocr_image_outcome(self, raw: bytes, content_type: str,
                           allow_vision: bool = False,
                           attempts_used: int = 0,
                           caller: str = 'gmail_image_ocr',
                           message_id: str = '',
                           on_attempt=None, max_tokens=None):
        """Typed image read: tesseract fast path, then the vision engine.

        Returns an `sms_media.OcrOutcome`. A vision read that is switched
        off is `skipped`, never `no_text` — nobody looked. Never raises.

        Between the free path and the paid one sits the cross-day memory
        (`attachment_transcripts.read_with_reuse`): the same bytes this
        mailbox already paid to transcribe come back as `text` with
        reason `reused` and no provider call. Only applies when vision is
        allowed, so a picture policy says not to read is not read from
        memory either.
        """
        import sms_media
        raw = raw or b''
        if not raw:
            return sms_media.OcrOutcome(sms_media.STATUS_SKIPPED,
                                        reason='empty_bytes')
        # Free local fast path when tesseract actually exists (always tried).
        try:
            import pytesseract
            from PIL import Image
            import io as _io
            img = Image.open(_io.BytesIO(raw))
            text = (pytesseract.image_to_string(img) or '').strip()
            if text:
                return sms_media.OcrOutcome(sms_media.STATUS_TEXT, text=text,
                                            reason='tesseract')
        except Exception:
            pass  # not installed / failed → maybe fall through to vision
        # Vision path (works on Render) — gated so prod cost is opt-in.
        if not allow_vision:
            return sms_media.OcrOutcome(sms_media.STATUS_SKIPPED,
                                        reason='vision_disabled')

        def _paid_read(bytes_, ctype):
            return sms_media.ocr_image_outcome(
                bytes_, ctype or 'image/png',
                attempts_used=attempts_used, caller=caller,
                on_attempt=on_attempt, max_tokens=max_tokens)

        try:
            store = self._transcript_store()
            if store is not None:
                import attachment_transcripts
                outcome = attachment_transcripts.read_with_reuse(
                    getattr(self, '_mailbox_user_id', None), raw,
                    content_type or 'image/png', _paid_read,
                    caller=caller, message_id=message_id, store=store)
            else:
                outcome = _paid_read(raw, content_type)
        except Exception as e:                        # noqa: BLE001
            print(f"[Gmail] vision OCR failed for one part: {type(e).__name__}")
            return sms_media.OcrOutcome(
                sms_media.STATUS_FAILED, reason='call_failed',
                retryable=True, error_type=type(e).__name__)
        if outcome.status == sms_media.STATUS_FAILED:
            print(f"[Gmail] vision OCR {outcome.reason} for one part "
                  f"({outcome.error_type or 'no exception'}, "
                  f"{outcome.attempts} attempt(s))")
        return outcome

    def _extract_image_attachments(self, payload: Dict, message_id: str,
                                   _raise_errors: bool = False) -> str:
        """B-30: OCR text from image attachments (schedule screenshots, flyers,
        registration forms). Plus, when GMAIL_INLINE_IMAGE_OCR_ENABLED is on,
        inline body <img> flyers (a Meet-the-Teacher flyer whose date lives only
        inside the image). OCR is best-effort — empty result is fine, we degrade
        gracefully. Every per-part failure is logged and skipped so one bad part
        never swallows the rest.
        """
        import io  # noqa: F401 (kept for parity / any downstream use)
        # Two different questions, so two different switches.
        #
        # An ATTACHED image is something a person deliberately attached — a
        # photographed calendar, a schedule screenshot. Its dates are often the
        # only copy the parent has, so it reads by default, on the same switch
        # as a picture PDF (founder, 2026-08-31). Tesseract is absent on
        # Render, so vision is the only engine that can answer at all.
        #
        # An INLINE body image is usually a logo or a banner, arrives on nearly
        # every marketing email, and stays behind its own opt-in flag: that is
        # the high-volume, low-value spend the flag was created to hold back.
        import sms_media
        pairs = self._image_parts_for_ocr(payload)
        if not pairs:
            return ''

        chunks: List[str] = []
        # Attachments first, then inline flyers (same order as the
        # checkpointed path so a restart renders the same body).
        for part, inline in pairs:
            try:
                label, outcome = self._image_part_outcome(
                    part, message_id, inline=inline)
            except Exception as e:                    # noqa: BLE001
                print(f"[Gmail] image OCR failed for one part: {e}")
                if getattr(self, '_source_capture', None) is not None:
                    import source_capture
                    source_capture.note_extraction(
                        self, message_id, 'image', 'failed',
                        type(e).__name__, part=part)
                if _raise_errors:
                    raise
                continue
            if outcome.text:
                chunks.append(f'{label}\n{outcome.text}')
            if getattr(self, '_source_capture', None) is not None:
                import source_capture
                source_capture.note_extraction(
                    self, message_id, 'image',
                    ('unreadable' if (outcome.status == sms_media.STATUS_FAILED
                                      and not outcome.retryable)
                     else outcome.status), outcome.reason, part=part)
            if outcome.status == sms_media.STATUS_FAILED:
                # Loud, typed, and never mistaken for an empty picture. The
                # non-checkpointed scan has no retry ledger, so the read is
                # simply missing from this pass; the next scan of this
                # email tries again.
                print(f"[Gmail] image read FAILED for one part "
                      f"({outcome.reason}; retryable={outcome.retryable}); "
                      f"no text from it this pass")
                if _raise_errors and outcome.retryable:
                    raise ImageReadFailed(outcome.reason, outcome.error_type)

        return '\n\n'.join(chunks)

    def _part_image_data(self, part: Dict, message_id: str):
        """Return base64 image data for a part, fetching the attachment body
        when only an attachmentId is present. Fail-open to None."""
        try:
            body = part.get('body', {}) or {}
            data = body.get('data')
            attachment_id = body.get('attachmentId')
            if attachment_id and not data:
                data = self._fetch_part_attachment_data(
                    message_id, attachment_id, part)
            return data
        except Exception as e:
            print(f"[Gmail] image data fetch failed for one part: {e}")
            return None

    def _collect_image_parts(self, payload: Dict, out: List[Dict]):
        """Match image/* MIME types. Skips inline images (those carry
        a Content-ID header and are typically logos/signatures, not
        the attachment we care about)."""
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        # Skip parts without a filename (likely inline body images)
        is_image = mime_type.startswith('image/') or any(
            filename.endswith(ext) for ext in (
                '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff', '.webp'
            )
        )
        if is_image and filename:
            out.append(payload)
            return
        for part in payload.get('parts', []) or []:
            self._collect_image_parts(part, out)

    def _collect_inline_image_parts(self, payload: Dict, out: List[Dict]):
        """Collect INLINE body image parts — the ones _collect_image_parts
        deliberately skips (no filename, embedded in the HTML). These are the
        image-only flyers where the date lives inside the image. Restricted to
        image/jpeg|png so we don't OCR gifs/logos, and to parts that carry
        actual bytes (a data blob or an attachmentId). Size gating happens at
        OCR time so this stays a cheap structural walk."""
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        if mime_type in self._INLINE_OCR_MIME and not filename:
            body = payload.get('body', {}) or {}
            if body.get('data') or body.get('attachmentId'):
                out.append(payload)
                return
        for part in payload.get('parts', []) or []:
            self._collect_inline_image_parts(part, out)

    def _collect_ics_parts(self, payload: Dict, out: List[Dict]):
        """B-27: recursively walk MIME parts collecting any
        text/calendar or .ics-named attachments. Mirrors
        _collect_pdf_parts. Two MIME-type variants seen in the wild:
          text/calendar           — Google Calendar / Outlook invites
          application/ics         — some clients
          application/octet-stream + .ics filename — generic file attach
        """
        if not isinstance(payload, dict):
            return
        mime_type = (payload.get('mimeType') or '').lower()
        filename = (payload.get('filename') or '').lower()
        if mime_type in ('text/calendar', 'application/ics') \
                or filename.endswith('.ics') or filename.endswith('.ical'):
            out.append(payload)
            return
        for part in payload.get('parts', []) or []:
            self._collect_ics_parts(part, out)

    def _html_to_text(self, html_body: str) -> str:
        """Convert an email's HTML part to plain text for the parser.

        body_width=0 disables html2text's default 78-char line wrap, which
        shreds week-grid calendar tables: a single "Tuesday | September 9 |
        Back-to-School Night..." row wraps mid-cell so the date lands lines
        away from its event text, and the parser then either drops the date
        or mis-dates the event. pad_tables keeps each row a coherent
        pipe-delimited line so day/date/event stay associated.

        pad_tables has a crash bug (#270): html2text's pad_tables_in_text →
        reformat_table reads lines[0] of an empty table buffer and raises
        IndexError on some nested-table layouts — the standard
        Mailchimp/Constant Contact skeleton. Verified against both the
        pinned 2024.2.26 and current releases. Nothing above this call
        catches non-HttpError, so before this fallback ONE such email
        aborted the user's whole scan run and 500'd /admin/email-body.
        Degrade instead: retry without pad_tables (loses row alignment for
        that email only), and as a last resort strip tags with BeautifulSoup
        so the text still reaches the parser.
        """
        def _converter(pad_tables: bool) -> 'html2text.HTML2Text':
            h = html2text.HTML2Text()
            h.ignore_links = False
            h.ignore_images = True
            h.body_width = 0
            h.pad_tables = pad_tables
            return h

        try:
            return _converter(True).handle(html_body)
        except Exception as e:
            print(f"[extract-body] html2text pad_tables crashed "
                  f"({type(e).__name__}: {e}); retrying without pad_tables")
        try:
            return _converter(False).handle(html_body)
        except Exception as e:
            print(f"[extract-body] html2text crashed without pad_tables too "
                  f"({type(e).__name__}: {e}); falling back to tag strip")
            return BeautifulSoup(html_body, 'html.parser').get_text(' ')

    def _extract_body(self, payload: Dict) -> str:
        """Extract and clean the email body text.

        Reads the RICHER of the text/plain vs text/html alternatives rather
        than blindly taking text/plain first. Bulk-email platforms
        (Blackbaud/myschoolemails, Mailchimp, etc.) send multipart/alternative
        where the text/plain part is a stripped teaser ("Having trouble
        viewing this email? Click here") and the real content lives in
        text/html. Taking text/plain first meant we ingested the teaser and
        extracted ZERO events from newsletters that actually listed dozens of
        dated items (Samantha R. / Dalton, 2026-05-31). We now keep both
        candidates and use the html when the plain part is a thin teaser (or
        the html is dramatically richer); otherwise we keep the plain text
        (cleaner) so normal emails are unaffected.
        """
        if 'body' in payload and payload['body'].get('data'):
            return base64.urlsafe_b64decode(
                payload['body']['data']
            ).decode('utf-8', 'replace').strip()

        plain_text = ''
        html_text = ''
        for part in payload.get('parts', []):
            mime_type = part.get('mimeType', '')
            data = part.get('body', {}).get('data')
            if mime_type == 'text/plain' and data and not plain_text:
                plain_text = base64.urlsafe_b64decode(data).decode('utf-8', 'replace')
            elif mime_type == 'text/html' and data and not html_text:
                html_body = base64.urlsafe_b64decode(data).decode('utf-8', 'replace')
                html_text = self._html_to_text(html_body)
            elif 'parts' in part:
                # Nested multipart — recurse and treat the result as an
                # html-grade candidate (it already chose its own richer part).
                nested = self._extract_body(part)
                if len(nested) > len(html_text):
                    html_text = nested

        # A bulk-mail teaser text/plain is short; the real content is in the
        # html. Use the html when the plain part is a thin teaser (< 600 chars)
        # OR the html is dramatically richer (> 3x); otherwise keep the plain.
        TEASER_MAX = 600
        if html_text and (len(plain_text) < TEASER_MAX or len(html_text) > 3 * len(plain_text)):
            body = html_text
        else:
            body = plain_text or html_text

        return body.strip()

    def _extract_raw_html(self, payload: Dict) -> str:
        """Return the RAW text/html part (un-converted), recursing into
        multipart. The camp link-reader needs real <a href> anchors, which
        _extract_body's html2text pass flattens to markdown. Returns '' if the
        message has no html part."""
        try:
            if payload.get('mimeType') == 'text/html':
                data = payload.get('body', {}).get('data')
                if data:
                    return base64.urlsafe_b64decode(data).decode('utf-8', 'replace')
            for part in payload.get('parts', []) or []:
                mt = part.get('mimeType', '')
                if mt == 'text/html':
                    data = part.get('body', {}).get('data')
                    if data:
                        return base64.urlsafe_b64decode(data).decode('utf-8', 'replace')
                if 'parts' in part:
                    nested = self._extract_raw_html(part)
                    if nested:
                        return nested
        except Exception:
            pass
        return ''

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
        from delivery_guard import assert_delivery_allowed
        assert_delivery_allowed()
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
