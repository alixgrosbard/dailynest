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


TOKEN_REFRESH_TIMEOUT_SECONDS = 30


class OAuthReauthRequired(ValueError):
    """A verified missing or revoked grant that requires reconnection."""

    requires_missing_tokens = True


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

    def __init__(self, db: Database, refresh_timeout_seconds=None):
        self.db = db
        self._client_id = os.environ.get('GOOGLE_CLIENT_ID')
        self._client_secret = os.environ.get('GOOGLE_CLIENT_SECRET')
        self._refresh_timeout_seconds = (
            TOKEN_REFRESH_TIMEOUT_SECONDS if refresh_timeout_seconds is None
            else float(refresh_timeout_seconds))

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
            raise OAuthReauthRequired(
                f"No OAuth tokens found for user {user_id}. Please re-authenticate.")

        return self._credentials_from_snapshot(user_id, token_data,
                                               allow_reread=True)

    def _refresh_request(self):
        """Keep google-auth's retries while bounding each HTTP attempt."""
        transport = Request()

        def request(*args, **kwargs):
            kwargs.setdefault('timeout', self._refresh_timeout_seconds)
            return transport(*args, **kwargs)

        return request

    def _credentials_from_snapshot(self, user_id, token_data, allow_reread):
        """Build and, if needed, refresh one exact stored-token snapshot."""

        # Decrypt tokens
        try:
            access_token = decrypt_token(token_data['access_token']) if token_data.get('access_token') else None
            refresh_token = decrypt_token(token_data['refresh_token']) if token_data.get('refresh_token') else None
        except Exception as e:
            raise ValueError(
                f"OAuth token decryption failed for user {user_id}; "
                "check the server encryption configuration.") from e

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
                creds.refresh(self._refresh_request())
            except Exception as e:
                return self._handle_refresh_error(
                    user_id, token_data, allow_reread, e)

            access_token = encrypt_token(creds.token) if creds.token else None
            refresh_token = (encrypt_token(creds.refresh_token)
                             if creds.refresh_token else None)
            scopes = merge_stored_scopes(creds.scopes, token_data.get('scopes'))
            saved = self.db.upsert_user_tokens_if_matches(
                user_id, access_token, refresh_token, creds.expiry, scopes,
                token_data)
            if not saved and allow_reread:
                newer = self.db.get_user_tokens(user_id)
                if newer and newer != token_data:
                    return self._credentials_from_snapshot(
                        user_id, newer, allow_reread=False)
            if not saved:
                raise ValueError(
                    f"OAuth credentials changed during refresh for user "
                    f"{user_id}; retry later.")

        return creds

    def _handle_refresh_error(self, user_id, token_data, allow_reread, error):
        print(f"Error refreshing token for user {user_id}: {error}")
        error_str = str(error).lower()
        structured_code = next((
            arg.get('error') for arg in getattr(error, 'args', ())
            if isinstance(arg, dict) and arg.get('error')), None)
        is_invalid_grant = (
            str(structured_code or '').lower() == 'invalid_grant'
            or error_str.strip().startswith('invalid_grant'))
        is_invalid_scope = (
            str(structured_code or '').lower() == 'invalid_scope'
            or error_str.strip().startswith('invalid_scope'))
        if is_invalid_grant:
            deleted = self.db.delete_user_tokens_if_matches(user_id, token_data)
            if not deleted and allow_reread:
                newer = self.db.get_user_tokens(user_id)
                if newer and newer != token_data:
                    return self._credentials_from_snapshot(
                        user_id, newer, allow_reread=False)
            raise OAuthReauthRequired(
                f"OAuth token expired or revoked for user {user_id}. "
                "Please re-authenticate.") from error
        if is_invalid_scope:
            raise ValueError(
                f"OAuth scope refresh rejected for user {user_id}; "
                "stored credentials were preserved.") from error
        if 'necessary fields need to refresh' in error_str:
            raise ValueError(
                f"OAuth client configuration cannot refresh tokens for user "
                f"{user_id}; stored credentials were preserved.") from error
        raise ValueError(
            f"Transient token refresh error for user {user_id}; retry later.") from error

    def has_valid_tokens(self, user_id: str) -> bool:
        """Check if a user has valid tokens stored."""
        try:
            creds = self.get_credentials(user_id)
            return creds is not None and creds.valid
        except Exception:
            return False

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
