"""Bounded Gmail provider work for customer-facing source routes.

The request thread performs authorization and rendering.  Only the provider
phase runs in the bounded pool, so a slow credential refresh or HTTP request
cannot hold a Flask worker indefinitely.
"""

import base64
import re
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError


PROVIDER_TIMEOUT_SECONDS = 15.0
PROVIDER_HTTP_TIMEOUT_SECONDS = 3
PROVIDER_MAX_REFRESH_ATTEMPTS = 1
PROVIDER_MAX_IN_FLIGHT = 2
PROVIDER_MAX_INLINE_BYTES = 10 * 1024 * 1024


class ProviderBusy(RuntimeError):
    """All provider slots are occupied by work that is still running."""


class ProviderTimedOut(TimeoutError):
    """The provider phase exceeded its total request deadline."""


_provider_slots = threading.BoundedSemaphore(PROVIDER_MAX_IN_FLIGHT)
_provider_executor = ThreadPoolExecutor(
    max_workers=PROVIDER_MAX_IN_FLIGHT,
    thread_name_prefix='source-provider',
)


def _provider_modules():
    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build
    return google_auth_httplib2.AuthorizedHttp, httplib2.Http, build


def build_gmail_service(credentials):
    """Build Gmail transport with bounded refresh and API retry settings."""
    authorized_http, http_factory, build = _provider_modules()
    transport = authorized_http(
        credentials,
        http=http_factory(timeout=PROVIDER_HTTP_TIMEOUT_SECONDS),
        max_refresh_attempts=PROVIDER_MAX_REFRESH_ATTEMPTS,
    )
    # When http is supplied, googleapiclient requires credentials to be
    # carried by AuthorizedHttp and rejects a second credentials kwarg.
    return build(
        'gmail', 'v1',
        http=transport,
        num_retries=0,
        static_discovery=True,
    )


def start_provider_phase(work):
    """Start provider work after a non-blocking slot acquisition.

    The slot is released by the worker's finally block, including when the
    request thread has already timed out.  This prevents timed-out calls from
    being replaced by an unbounded queue of new calls.
    """
    if not _provider_slots.acquire(blocking=False):
        raise ProviderBusy('provider capacity is busy')

    def run_and_release():
        try:
            return work()
        finally:
            _provider_slots.release()

    try:
        return _provider_executor.submit(run_and_release)
    except BaseException:
        _provider_slots.release()
        raise


def run_provider_phase(work, timeout=PROVIDER_TIMEOUT_SECONDS):
    future = start_provider_phase(work)
    try:
        return future.result(timeout=timeout)
    except TimeoutError as exc:
        raise ProviderTimedOut('provider phase exceeded its deadline') from exc


def execute_request(request):
    """Execute one Gmail request with API retries disabled."""
    return request.execute(num_retries=0)


def fetch_attachment_pair(service, message_id, attachment_id, preflight=None,
                          max_bytes=10 * 1024 * 1024):
    """Fetch exactly the source message and one validated attachment body.

    MIME membership and size checks remain in the caller's existing route
    helper.  This function only owns the two provider calls and byte decode.
    """
    message = execute_request(service.users().messages().get(
        userId='me', id=message_id, format='full'))
    if preflight is not None:
        resolved_attachment_id = preflight(message, attachment_id)
        # Stable MIME-part preflights return the current ephemeral Gmail
        # attachmentId. Legacy preflights return the validated part object.
        if isinstance(resolved_attachment_id, str):
            attachment_id = resolved_attachment_id
    payload = execute_request(service.users().messages().attachments().get(
        userId='me', messageId=message_id, id=attachment_id))
    encoded = str((payload or {}).get('data') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]*={0,2}', encoded):
        raise ValueError('attachment data is malformed')
    if len(encoded) > (max_bytes * 4 // 3 + 8):
        raise OverflowError('attachment is too large')
    decoded = base64.b64decode(
        (encoded + '=' * (-len(encoded) % 4)).encode('ascii'),
        altchars=b'-_',
        validate=True,
    )
    if len(decoded) > max_bytes:
        raise OverflowError('attachment is too large')
    return message, decoded


class ProviderCredentialsMissing(RuntimeError):
    """The requested mailbox has no usable credentials."""


class InlineProviderUnavailable(RuntimeError):
    """One selected inline body could not be fetched or exceeded the cap."""


def fetch_message_with_inline_attachments(
        credential_loader, mailbox_id, message_id, inline_ids_from_message,
        max_inline=2, render_message=None):
    """Build a service and fetch one message plus bounded inline bodies."""
    credentials = credential_loader(mailbox_id)
    if not credentials:
        raise ProviderCredentialsMissing('mailbox credentials unavailable')
    service = build_gmail_service(credentials)
    message = execute_request(service.users().messages().get(
        userId='me', id=message_id, format='full'))
    if render_message is not None:
        inline_data = {}
        attempted_ids = set()

        def load_inline_body(attachment_id):
            attachment_id = str(attachment_id or '').strip()
            if attachment_id in inline_data:
                return inline_data[attachment_id]
            if attachment_id in attempted_ids:
                raise InlineProviderUnavailable('inline attachment unavailable')
            if len(attempted_ids) >= max_inline:
                raise InlineProviderUnavailable('inline attachment cap reached')
            attempted_ids.add(attachment_id)
            try:
                payload = execute_request(service.users().messages().attachments().get(
                    userId='me', messageId=message_id, id=attachment_id))
                encoded = str((payload or {}).get('data') or '')
                if (not re.fullmatch(r'[A-Za-z0-9_-]*={0,2}', encoded)
                        or len(encoded) > (PROVIDER_MAX_INLINE_BYTES * 4 // 3 + 8)):
                    raise InlineProviderUnavailable('inline attachment unavailable')
                inline_data[attachment_id] = encoded
                return encoded
            except InlineProviderUnavailable:
                raise
            except Exception as exc:
                raise InlineProviderUnavailable('inline attachment unavailable') from exc

        rendered = render_message(message, load_inline_body)
        return message, inline_data, rendered

    requested_ids = []
    for attachment_id in inline_ids_from_message(message):
        attachment_id = str(attachment_id or '').strip()
        if attachment_id and attachment_id not in requested_ids:
            requested_ids.append(attachment_id)
        if len(requested_ids) >= max_inline:
            break
    inline_data = {}
    for attachment_id in requested_ids:
        try:
            payload = execute_request(service.users().messages().attachments().get(
                userId='me', messageId=message_id, id=attachment_id))
            encoded = str((payload or {}).get('data') or '')
            if (not re.fullmatch(r'[A-Za-z0-9_-]*={0,2}', encoded)
                    or len(encoded) > (PROVIDER_MAX_INLINE_BYTES * 4 // 3 + 8)):
                continue
            inline_data[attachment_id] = encoded
        except Exception:
            # The main message remains renderable when one inline body is
            # unavailable. The MIME renderer will select its normal fallback.
            continue
    return message, inline_data


def find_messages(credential_loader, mailbox_id, query, max_results=5):
    """Search one mailbox; return ([{id, subject, sender, date}], more).

    `more` is True when Gmail says results exist past this page, so a caller
    never treats the first page as the whole answer.
    """
    credentials = credential_loader(mailbox_id)
    if not credentials:
        raise ProviderCredentialsMissing('mailbox credentials unavailable')
    service = build_gmail_service(credentials)
    listing = execute_request(service.users().messages().list(
        userId='me', q=query, maxResults=max_results,
        includeSpamTrash=False)) or {}
    found = []
    for ref in (listing.get('messages') or [])[:max_results]:
        message_id = str((ref or {}).get('id') or '')
        if not message_id:
            continue
        meta = execute_request(service.users().messages().get(
            userId='me', id=message_id, format='metadata',
            metadataHeaders=['Subject', 'From', 'Date'])) or {}
        headers = {str(h.get('name') or '').lower(): str(h.get('value') or '')
                   for h in (meta.get('payload') or {}).get('headers') or []}
        found.append({'id': message_id,
                      'subject': headers.get('subject', ''),
                      'sender': headers.get('from', ''),
                      'date': headers.get('date', '')})
    more = bool(listing.get('nextPageToken')) or len(
        listing.get('messages') or []) > max_results
    return found, more
