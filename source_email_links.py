"""Item-bound source capabilities. No subject guessing or cross-row redirects."""
import hashlib
import hmac
import json
import os
import re
from urllib.parse import quote, urlencode


def native_gmail_id(value):
    """Exclude known synthetic IDs and RFC headers from Gmail API lookup.

    Gmail message/thread identity comes from intake, not from this syntax check.
    This deliberately does not attempt to distinguish opaque thread IDs.
    """
    value = str(value or '').strip()
    return bool(value and value.lower() not in ('null', 'none', 'unknown', 'n/a')
                and not re.fullmatch(r'(email|msg|message)\d+', value, re.I)
                and re.fullmatch(r'[A-Za-z0-9_-]+', value)
                and not value.lower().startswith(('sms-', 'fwd-')))


def _token(user_id, kind, item_id, source):
    secret = os.environ.get('SECRET_KEY', '').encode()
    if not secret:
        return ''
    payload = json.dumps(['item-email-v1', user_id, kind, item_id, source],
                         separators=(',', ':'), ensure_ascii=True).encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]


def signed_item_email_url(base_url, user_id, kind, item_id, source):
    if not all((user_id, kind, item_id, source)):
        return ''
    token = _token(user_id, kind, item_id, source)
    if not token:
        return ''
    params = urlencode({'u': user_id, 's': source,
                        't': token})
    return (f'{base_url.rstrip("/")}/email/item/{quote(kind, safe="")}/'
            f'{quote(str(item_id), safe="")}?{params}')


def verify_item_email_token(user_id, kind, item_id, source, token):
    expected = _token(user_id, kind, item_id, source)
    return bool(kind in ('event', 'action') and all((user_id, item_id, source, token))
                and isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token)
                and expected and hmac.compare_digest(expected, token))


def _attachment_locator(part_id):
    """Encode Gmail's immutable MIME partId, including the valid root value."""
    return '__root__' if part_id == '' else str(part_id)


def signed_item_attachment_url(base_url, user_id, kind, item_id, source,
                               attachment_id, part_id=None):
    """Bind one attachment capability to the exact saved item and message."""
    if not all((user_id, kind, item_id, source, attachment_id)):
        return ''
    locator = _attachment_locator(part_id) if part_id is not None else attachment_id
    token = _token(user_id, kind, item_id,
                   f'{source}:attachment:{locator}:v2' if part_id is not None
                   else f'{source}:attachment:{attachment_id}')
    if not token:
        return ''
    params = {'u': user_id, 's': source, 't': token}
    if part_id is None:
        params['a'] = attachment_id
    else:
        params['p'] = locator
    return (f'{base_url.rstrip("/")}/email/item/{quote(kind, safe="")}/'
            f'{quote(str(item_id), safe="")}/attachment/{quote(str(locator), safe="")}'
            f'?{urlencode(params)}')


def verify_item_attachment_token(user_id, kind, item_id, source,
                                 attachment_id, token, part_id=None):
    locator = _attachment_locator(part_id) if part_id is not None else attachment_id
    expected = _token(user_id, kind, item_id,
                      f'{source}:attachment:{locator}:v2' if part_id is not None
                      else f'{source}:attachment:{attachment_id}')
    return bool(kind in ('event', 'action') and all(
        (user_id, item_id, source, attachment_id, token))
        and isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token)
        and expected and hmac.compare_digest(expected, token))


def _message_attachment_token(user_id, message_id, attachment_id, part_id=None):
    secret = os.environ.get('SECRET_KEY', '').encode()
    if not secret:
        return ''
    payload = json.dumps(['message-attachment-v2' if part_id is not None
                          else 'message-attachment-v1', user_id, message_id,
                          _attachment_locator(part_id) if part_id is not None
                          else attachment_id], separators=(',', ':'),
                         ensure_ascii=True).encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]


def signed_email_attachment_url(base_url, user_id, message_id, attachment_id,
                                part_id=None):
    if not all((user_id, message_id, attachment_id)):
        return ''
    locator = _attachment_locator(part_id) if part_id is not None else attachment_id
    token = _message_attachment_token(user_id, message_id, attachment_id, part_id)
    if not token:
        return ''
    params = {'u': user_id, 't': token}
    if part_id is None:
        params['a'] = attachment_id
    else:
        params['p'] = locator
    return (f'{base_url.rstrip("/")}/email/{quote(str(message_id), safe="")}'
            f'/attachment/{quote(str(locator), safe="")}?{urlencode(params)}')


def verify_email_attachment_token(user_id, message_id, attachment_id, token,
                                  part_id=None):
    expected = _message_attachment_token(user_id, message_id, attachment_id,
                                          part_id)
    return bool(all((user_id, message_id, attachment_id, token))
                and isinstance(token, str)
                and re.fullmatch(r'[0-9a-f]{32}', token)
                and expected and hmac.compare_digest(expected, token))


def _upload_token(user_id, kind, item_id, source):
    secret = os.environ.get('SECRET_KEY', '').encode()
    if not secret:
        return ''
    payload = json.dumps(['upload-source-v1', user_id, kind, item_id, source],
                         separators=(',', ':'), ensure_ascii=True).encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]


def signed_item_upload_url(base_url, user_id, kind, item_id, source):
    if not all((user_id, kind, item_id, source)) or not str(source).startswith('upload-'):
        return ''
    token = _upload_token(user_id, kind, item_id, source)
    if not token:
        return ''
    params = urlencode({'u': user_id, 's': source, 't': token})
    return (f'{base_url.rstrip("/")}/upload/source/{quote(kind, safe="")}/'
            f'{quote(str(item_id), safe="")}?{params}')


def verify_item_upload_token(user_id, kind, item_id, source, token):
    expected = _upload_token(user_id, kind, item_id, source)
    return bool(kind in ('event', 'action') and str(source).startswith('upload-')
                and all((user_id, item_id, source, token))
                and isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token)
                and expected and hmac.compare_digest(expected, token))


def owned_source_row(db, user_id, kind, item_id):
    """The row's immutable durable ID and exact owner are the authority."""
    if kind == 'event':
        row = db.get_pending_event(item_id)
    elif kind == 'action':
        row = db.get_action_item(item_id)
    else:
        return None
    if not isinstance(row, dict) or row.get('user_id') != user_id:
        return None
    return row


def authorized_mailbox(db, user_id, mailbox_id):
    """A saved field cannot grant access outside the current household."""
    owner = db.get_user(user_id)
    mailbox = owner if mailbox_id == user_id else db.get_user(mailbox_id)
    if not isinstance(owner, dict) or not isinstance(mailbox, dict):
        return False
    if owner.get('is_active') not in (None, 1) or mailbox.get('is_active') not in (None, 1):
        return False
    if mailbox_id == user_id:
        return True
    household_id = owner.get('household_id')
    if not household_id or mailbox.get('household_id') != household_id:
        return False
    household = db.fetch_household(household_id)
    return isinstance(household, dict) and household.get('primary_user_id') == user_id


def rendered_item_identity(item):
    if not isinstance(item, dict) or item.get('_ledger_id'):
        return None
    event_id = item.get('event_id') or item.get('_event_id')
    action_id = item.get('_action_id') or item.get('item_id')
    if event_id and not action_id:
        return 'event', str(event_id)
    if action_id and not event_id:
        return 'action', str(action_id)
    return None


# "See email" when no exact Gmail id survived. A raw mail.google.com search
# link opens the inbox on a phone (the #search fragment is dropped), so the
# letter links here instead and the server runs the search in the family's
# own Gmail, then opens the email it found. The HMAC binds the owner, the
# mailbox and the exact query, so a link can never search anything else.
MAX_FIND_QUERY_CHARS = 500


def _find_token(user_id, mailbox_id, query):
    # Fail closed like the item tokens: with no configured secret the key
    # would be public, and this capability runs a search in a mailbox.
    secret = os.environ.get('SECRET_KEY', '').encode()
    if not secret:
        return ''
    payload = json.dumps(['email-find-v1', user_id, mailbox_id, query],
                         separators=(',', ':'), ensure_ascii=True).encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]


def signed_email_find_url(base_url, user_id, mailbox_id, query):
    query = str(query or '').strip()
    if (not user_id or not mailbox_id or not query
            or len(query) > MAX_FIND_QUERY_CHARS
            or any(ord(char) < 32 for char in query)):
        return ''
    token = _find_token(user_id, mailbox_id, query)
    if not token:
        return ''
    params = {'u': user_id, 'q': query, 't': token}
    if mailbox_id != user_id:
        params['m'] = mailbox_id
    return f'{base_url.rstrip("/")}/find-email?{urlencode(params)}'


def verify_email_find_token(user_id, mailbox_id, query, token):
    expected = _find_token(user_id, mailbox_id, query)
    return bool(all((user_id, mailbox_id, query, token, expected))
                and isinstance(token, str) and re.fullmatch(r'[0-9a-f]{32}', token)
                and len(query) <= MAX_FIND_QUERY_CHARS
                and hmac.compare_digest(expected, token))


def find_subject_key(value):
    """Compare a found subject to the searched one, keeping every character.

    Only what the search itself dropped is set aside: a leading Re:/Fw:/Fwd:,
    the ( ) " characters removed when the query was built, letter case and
    runs of spaces. "Pickup 3:30" and "Pickup 3 30" stay different.
    """
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    while True:
        stripped = re.sub(r'^(?:re|fw|fwd)\s*:\s*', '', text, flags=re.I)
        if stripped == text:
            break
        text = stripped
    text = re.sub(r'[()"]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip().casefold()


def email_find_query(item):
    """The Gmail query for a row: its email's subject, else its own title."""
    if not isinstance(item, dict):
        return ''
    subject = re.sub(r'\s+', ' ', str(item.get('source_subject') or '')).strip()
    if subject:
        # Gmail's subject: operator is word-based; quotes and parentheses in
        # a subject would break the operator, so drop them.
        clean = re.sub(r'[()"]', ' ', subject)
        clean = re.sub(r'\s+', ' ', clean).strip()
        return f'subject:({clean})' if clean else ''
    title = re.sub(r'\s+', ' ', str(item.get('title') or item.get('task') or '')).strip()
    return re.sub(r'["]', ' ', title).strip()
