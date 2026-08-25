"""
Token Manager for secure OAuth token storage.
Encrypts tokens at rest using Fernet symmetric encryption.
"""

import os
import json
from datetime import datetime
from typing import Optional

from cryptography.fernet import Fernet
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

from database import Database


def get_encryption_key() -> bytes:
    """Get or generate the encryption key."""
    key = os.environ.get('ENCRYPTION_KEY')
    if key:
        return key.encode() if isinstance(key, str) else key

    # For development, use a default key (NOT for production!)
    # In production, set ENCRYPTION_KEY environment variable
    default_key = b'development-key-not-for-production-use!!'
    # Fernet requires a 32-byte base64-encoded key
    # Generate a proper one if the default isn't valid
    try:
        Fernet(default_key)
        return default_key
    except Exception:
        # Generate a new key for development
        print("WARNING: ENCRYPTION_KEY not set and default key invalid. Generating a random key. Tokens will not survive restarts.")
        return Fernet.generate_key()


def encrypt_token(token: str) -> str:
    """Encrypt a token string."""
    if not token:
        return token
    key = get_encryption_key()
    f = Fernet(key)
    return f.encrypt(token.encode()).decode()


def decrypt_token(encrypted: str) -> str:
    """Decrypt an encrypted token string."""
    if not encrypted:
        return encrypted
    key = get_encryption_key()
    f = Fernet(key)
    return f.decrypt(encrypted.encode()).decode()


def _parse_scope_list(raw):
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(s).strip() for s in raw if str(s).strip()]
    text = str(raw).strip()
    if text.startswith('['):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(s).strip() for s in parsed if str(s).strip()]
        except Exception:
            pass
    return [s for s in text.replace(',', ' ').split() if s]


def merge_stored_scopes(incoming, existing_raw):
    """Never forget a previously stored scope.

    A Gmail re-login / silent recovery builds credentials with the
    Gmail-only list. Writing that list as-is would erase Calendar
    even though Google still has the grant. Union incoming with
    what we already stored. Incoming empty (token refresh) keeps
    the stored list.
    """
    incoming_list = _parse_scope_list(incoming)
    existing_list = _parse_scope_list(existing_raw)
    if not incoming_list:
        return json.dumps(existing_list) if existing_list else None
    seen = set()
    out = []
    for s in incoming_list + existing_list:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return json.dumps(out)


class TokenManager:
    """Manages per-user OAuth tokens with encryption."""

    # Google OAuth scopes needed for DailyNest
    SCOPES = [
        'https://www.googleapis.com/auth/gmail.readonly',
        'https://www.googleapis.com/auth/userinfo.email',
        'https://www.googleapis.com/auth/userinfo.profile',
        'openid'
    ]

    def __init__(self, db: Database):
        self.db = db
        self._client_id = os.environ.get('GOOGLE_CLIENT_ID')
        self._client_secret = os.environ.get('GOOGLE_CLIENT_SECRET')

    def store_tokens(self, user_id: str, credentials: Credentials):
        """Store OAuth tokens for a user (encrypted).

        Critical safety: never overwrite an existing refresh_token with
        None. Google only returns a refresh_token on the consent screen
        (prompt='consent') OR the very first authorization. On returning
        logins where we use prompt='select_account' for a smoother UX,
        Google ships back an access_token only — no refresh_token.

        Without this safety, every smooth re-login would wipe the user's
        long-lived credential and break their digest pipeline silently
        within an hour. The check below preserves the existing
        refresh_token whenever the new login didn't bring one.
        """
        access_token = encrypt_token(credentials.token) if credentials.token else None
        refresh_token = encrypt_token(credentials.refresh_token) if credentials.refresh_token else None
        existing = self.db.get_user_tokens(user_id)
        scopes = merge_stored_scopes(
            credentials.scopes,
            (existing or {}).get('scopes'),
        )

        if not refresh_token:
            if existing and existing.get('refresh_token'):
                # Keep the existing encrypted refresh_token rather than
                # nulling it out. The new access_token still updates.
                refresh_token = existing['refresh_token']

        self.db.upsert_user_tokens(
            user_id=user_id,
            access_token=access_token,
            refresh_token=refresh_token,
            token_expiry=credentials.expiry,
            scopes=scopes
        )

    def get_credentials(self, user_id: str) -> Optional[Credentials]:
        """Get OAuth credentials for a user, refreshing if needed."""
        token_data = self.db.get_user_tokens(user_id)
        if not token_data:
            raise ValueError(f"No OAuth tokens found for user {user_id}. Please re-authenticate.")

        # Decrypt tokens
        try:
            access_token = decrypt_token(token_data['access_token']) if token_data.get('access_token') else None
            refresh_token = decrypt_token(token_data['refresh_token']) if token_data.get('refresh_token') else None
        except Exception as e:
            raise ValueError(f"Failed to decrypt tokens for user {user_id}. The encryption key may have changed. Please re-authenticate.") from e

        if not access_token and not refresh_token:
            raise ValueError(f"No valid tokens found for user {user_id}. Please re-authenticate.")

        # Parse token expiry from database (may be stored as string)
        expiry = None
        if token_data.get('token_expiry'):
            raw_expiry = token_data['token_expiry']
            if isinstance(raw_expiry, str):
                try:
                    expiry = datetime.fromisoformat(raw_expiry)
                except (ValueError, TypeError):
                    pass
            elif isinstance(raw_expiry, datetime):
                expiry = raw_expiry

        # Build credentials object WITHOUT passing scopes. Google's OAuth
        # refresh endpoint rejects the request with 'invalid_scope' when the
        # scope list sent doesn't match the one originally granted (Google
        # normalizes 'https://www.googleapis.com/auth/userinfo.email' to
        # 'email' internally, so the canonical URIs never match). Omitting
        # scopes tells google-auth not to include a scope parameter in the
        # refresh request, which makes Google use the originally-granted
        # scopes — exactly what we want.
        creds = Credentials(
            token=access_token,
            refresh_token=refresh_token,
            token_uri='https://oauth2.googleapis.com/token',
            client_id=self._client_id,
            client_secret=self._client_secret,
            scopes=None,
            expiry=expiry
        )

        # Refresh if expired or if expiry is unknown and we have a refresh token
        needs_refresh = creds.expired or (expiry is None and creds.refresh_token)
        if needs_refresh and creds.refresh_token:
            try:
                creds.refresh(Request())
                self.store_tokens(user_id, creds)  # Save refreshed tokens
            except Exception as e:
                print(f"Error refreshing token for user {user_id}: {e}")
                # ONLY a genuinely revoked/invalid grant is a re-auth condition.
                # A transient blip (network error, Google 5xx, timeout) must NOT
                # classify as re-auth — otherwise a healthy customer gets paused
                # for a momentary outage with no self-heal. Split the two:
                #   invalid_grant/invalid_scope -> delete tokens + notify + raise
                #     the 're-authenticate'/'revoked' wording that _is_reauth_error
                #     matches (the digest pipeline PAUSES the user).
                #   anything else -> raise a DISTINCT 'Transient token refresh
                #     error' that does NOT match _is_reauth_error, so it flows to
                #     the normal failed-job path and self-heals on the next run.
                error_str = str(e).lower()
                if 'invalid_grant' in error_str or 'invalid_scope' in error_str:
                    self.db.delete_user_tokens(user_id)
                    # Notify the user so they know their digests have stopped
                    self._notify_broken_tokens(user_id)
                    raise ValueError(f"OAuth token expired or revoked for user {user_id}. Please re-authenticate.") from e
                raise ValueError(f"Transient token refresh error for user {user_id}: {e}") from e

        return creds

    def has_valid_tokens(self, user_id: str) -> bool:
        """Check if a user has valid tokens stored."""
        try:
            creds = self.get_credentials(user_id)
            return creds is not None and creds.valid
        except Exception:
            return False

    def _notify_broken_tokens(self, user_id: str):
        """Send the user an email letting them know their Google connection broke."""
        try:
            user = self.db.get_user(user_id)
            if not user or not user.get('email'):
                return
            from email_service import send_email
            email = user['email']
            name = (user.get('display_name') or '').split()[0] or 'there'
            send_email(
                to=email,
                subject='Action needed: reconnect your Gmail to DailyNest',
                html_body=f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:20px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;font-size:15px;line-height:1.6;color:#333;">
Hi {name},<br><br>
Your Google connection to DailyNest has expired, so your daily digest is currently paused.<br><br>
This usually happens when Google revokes access after a period of inactivity, or if you recently changed your Google password.<br><br>
To fix it, just sign in again:<br>
<a href="https://dailynest.io" style="color:#E8726A;">https://dailynest.io</a><br><br>
Once you sign in, your digests will resume automatically.<br><br>
Alix<br><br>
--<br>
Alix at DailyNest
</body></html>""",
                text_body=f"Hi {name},\n\nYour Google connection to DailyNest has expired, so your daily digest is currently paused.\n\nTo fix it, just sign in again at https://dailynest.io\n\nOnce you sign in, your digests will resume automatically.\n\nAlix\n\n--\nAlix at DailyNest",
            )
            print(f"[TokenManager] Sent broken-token notification to {email}")
        except Exception as notify_err:
            print(f"[TokenManager] Failed to send broken-token notification for {user_id}: {notify_err}")

    def delete_tokens(self, user_id: str):
        """Delete tokens for a user (e.g., on logout or revocation)."""
        self.db.delete_user_tokens(user_id)


def generate_encryption_key():
    """Generate a new Fernet encryption key. Run this once for production setup."""
    key = Fernet.generate_key()
    print(f"Generated encryption key: {key.decode()}")
    print("Set this as your ENCRYPTION_KEY environment variable")
    return key


if __name__ == '__main__':
    # Run this script directly to generate a new encryption key
    generate_encryption_key()
