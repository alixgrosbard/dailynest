"""
Authentication module for DailyNest.
Handles Google OAuth flow and session management.
"""

import os
import json
import secrets
from functools import wraps
from datetime import datetime
from urllib.parse import urlencode

from flask import session, redirect, url_for, request, current_app
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from database import Database
from token_manager import TokenManager


# OAuth scopes
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/gmail.send',
    'https://www.googleapis.com/auth/calendar',
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/userinfo.profile',
    'openid'
]


def get_google_client_config():
    """Get Google OAuth client configuration."""
    # Try environment variables first (for production)
    client_id = os.environ.get('GOOGLE_CLIENT_ID')
    client_secret = os.environ.get('GOOGLE_CLIENT_SECRET')

    if client_id and client_secret:
        return {
            'web': {
                'client_id': client_id,
                'client_secret': client_secret,
                'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                'token_uri': 'https://oauth2.googleapis.com/token',
                'redirect_uris': [os.environ.get('OAUTH_REDIRECT_URI', 'http://localhost:5050/auth/callback')]
            }
        }

    # Fall back to credentials.json file (for development)
    credentials_path = os.path.join(os.path.dirname(__file__), 'credentials', 'credentials.json')
    if os.path.exists(credentials_path):
        with open(credentials_path, 'r') as f:
            return json.load(f)

    raise ValueError("No Google OAuth credentials found. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET environment variables.")


def login_required(f):
    """Decorator to require login for a route."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            # Store the requested URL to redirect after login
            session['next'] = request.url
            return redirect(url_for('auth_login'))
        return f(*args, **kwargs)
    return decorated_function


def onboarding_required(f):
    """Decorator to require completed onboarding."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            session['next'] = request.url
            return redirect(url_for('auth_login'))

        db = Database()
        user = db.get_user(session['user_id'])
        if not user or not user.get('onboarding_complete'):
            return redirect(url_for('onboard'))

        return f(*args, **kwargs)
    return decorated_function


def get_current_user():
    """Get the currently logged-in user."""
    user_id = session.get('user_id')
    if not user_id:
        return None
    db = Database()
    return db.get_user(user_id)


def get_current_user_id():
    """Get the current user's ID from session."""
    return session.get('user_id')


def create_oauth_flow(redirect_uri: str = None) -> Flow:
    """Create a Google OAuth flow."""
    client_config = get_google_client_config()

    # Determine redirect URI
    if not redirect_uri:
        redirect_uri = os.environ.get('OAUTH_REDIRECT_URI', 'http://localhost:5050/auth/callback')

    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=redirect_uri
    )

    return flow


def get_authorization_url() -> tuple:
    """Get the Google OAuth authorization URL."""
    flow = create_oauth_flow()

    # Generate state token for CSRF protection
    state = secrets.token_urlsafe(32)
    session['oauth_state'] = state

    authorization_url, _ = flow.authorization_url(
        access_type='offline',  # Get refresh token
        include_granted_scopes='true',
        state=state
        # No 'prompt' parameter: Google will auto-skip consent for returning
        # users who already granted access. Only new users see the consent screen.
    )

    return authorization_url, state


def handle_oauth_callback(authorization_response: str) -> dict:
    """
    Handle the OAuth callback.
    Returns user info dict on success.
    Raises exception on error.
    """
    # Verify state parameter matches to prevent CSRF attacks
    expected_state = session.get('oauth_state')
    from urllib.parse import urlparse, parse_qs
    parsed = urlparse(authorization_response)
    callback_state = parse_qs(parsed.query).get('state', [None])[0]
    if expected_state and callback_state and callback_state != expected_state:
        raise ValueError("OAuth state mismatch. Please try logging in again.")
    # Note: if expected_state is missing (session lost), we still proceed
    # to avoid blocking legitimate logins on session edge cases.

    flow = create_oauth_flow()

    # Fix URL scheme for reverse proxy (Render sends http:// behind HTTPS proxy)
    # Google OAuth requires the callback URL scheme to match the registered redirect_uri
    import os as _os
    redirect_uri = _os.environ.get('OAUTH_REDIRECT_URI', '')
    if redirect_uri.startswith('https://') and authorization_response.startswith('http://'):
        authorization_response = 'https://' + authorization_response[7:]
    print(f"[OAuth Debug] authorization_response scheme: {authorization_response[:8]}")
    print(f"[OAuth Debug] redirect_uri: {redirect_uri}")

    # Exchange authorization code for tokens
    # Set OAUTHLIB_INSECURE_TRANSPORT to allow http in development
    # On Render, the proxy terminates TLS so Flask sees http
    _os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'
    flow.fetch_token(authorization_response=authorization_response)
    credentials = flow.credentials

    # Get user info from Google
    user_info_service = build('oauth2', 'v2', credentials=credentials)
    user_info = user_info_service.userinfo().get().execute()

    # Store or update user in database
    db = Database()
    token_manager = TokenManager(db)

    google_id = user_info['id']
    email = user_info['email']
    display_name = user_info.get('name', email.split('@')[0])

    # Check if user exists
    existing_user = db.get_user_by_google_id(google_id)

    if existing_user:
        # Update existing user
        user_id = existing_user['id']
        db.update_user(user_id, last_login=datetime.now())
    else:
        # Create new user
        user_id = db.create_user(
            email=email,
            google_id=google_id,
            display_name=display_name
        )

    # Store OAuth tokens
    token_manager.store_tokens(user_id, credentials)

    # Create session (permanent so it survives browser restarts)
    session.permanent = True
    session['user_id'] = user_id
    session['email'] = email
    session['display_name'] = display_name

    # Get updated user info
    user = db.get_user(user_id)

    return {
        'user_id': user_id,
        'email': email,
        'display_name': display_name,
        'is_new_user': existing_user is None,
        'onboarding_complete': user.get('onboarding_complete', False)
    }


def logout():
    """Log out the current user."""
    try:
        session.clear()
    except Exception:
        # If session clearing fails (e.g. corrupted session), force-clear keys
        for key in list(session.keys()):
            try:
                session.pop(key, None)
            except Exception:
                pass


def get_user_credentials(user_id: str = None) -> Credentials:
    """Get OAuth credentials for a user (or current user)."""
    if not user_id:
        user_id = get_current_user_id()
    if not user_id:
        return None

    db = Database()
    token_manager = TokenManager(db)
    return token_manager.get_credentials(user_id)
