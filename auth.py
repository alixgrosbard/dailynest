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
import referral_codes
import partner_deals


# OAuth scopes
# `openid` was removed 2026-05-02. It was triggering the "Google hasn't
# verified this app" warning because it wasn't listed on the OAuth
# consent screen, even though gmail.readonly + userinfo.email +
# userinfo.profile all are. The app uses the /userinfo endpoint (not the
# id_token) for identity, so openid was redundant — the userinfo.* scopes
# alone provide id, email, and name. Don't add openid back without also
# adding it to the consent screen Data Access page.
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/userinfo.profile',
]
# Calendar write is a SECOND ask (calendar_connect.py), founder-only.
# Do not add it here until she has seen Google's screen and Google has
# verified the scope. Adding it here puts an unverified warning on
# every new signup. login.html must change in the same commit.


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


def _stash_post_for_replay():
    """If the current request is a POST with form data, stash the form
    body in pending_form_submissions so it can be replayed after re-auth.

    Used by login_required / onboarding_required when a session is
    missing — typical cause is Safari ITP evicting the Flask session
    cookie while the user has a tab open. Without preservation, the
    user re-auths and lands on an empty form, losing their work.

    Sets session['pending_post_token'] on success. Caller continues
    with the normal redirect-to-login flow either way.
    """
    if request.method != 'POST':
        return
    # Only a form that positively came from our own pages is worth replaying.
    # A cross-site (or header-less) POST must not be saved and re-submitted
    # from our origin with the parent's session after sign-in.
    try:
        import request_origin
        if not request_origin.positively_same_site(
                request.headers, request.host, request.method):
            print(f"[Auth] not stashing POST {request.path}: not provably same-site")
            return
    except Exception as e:
        print(f"[Auth] _stash_post_for_replay origin check failed (not stashing): {e}")
        return
    try:
        # Capture form fields. multi=True preserves duplicate keys
        # (e.g. checkbox arrays). request.form may be empty for JSON
        # POSTs or file uploads — both unlikely on protected routes,
        # but guard anyway.
        form_data = {}
        if request.form:
            for key in request.form.keys():
                values = request.form.getlist(key)
                form_data[key] = values[0] if len(values) == 1 else values
        if not form_data:
            return  # nothing to preserve
        import uuid as _uuid
        token = _uuid.uuid4().hex
        db = Database()
        # Opportunistic GC of expired stashes — keeps the table tiny.
        db.cleanup_expired_pending_forms()
        ok = db.stash_pending_form(token, request.url, form_data)
        if ok:
            session['pending_post_token'] = token
    except Exception as e:
        # Never let preservation failure block the auth bounce. If we
        # can't stash, the user just loses their form data — same as
        # before this fix shipped.
        print(f"[Auth] _stash_post_for_replay failed (non-fatal): {e}")


def _no_card_trial_open(user) -> bool:
    """True while this user's trial may run WITHOUT a card on file.

    Two doors into the no-card state, one predicate: the fleet-wide
    CARD_FREE_TRIAL_ENABLED flag (founder 2026-07-30, still dark) and the
    trial_card_required experiment's no_card arm (2026-08-21). Both read at
    call time, so a Render flip changes the answer on the next request.

    False the second trial_ends_at passes — an expired no-card trial hits
    the billing gate and lands on /billing/setup-required, which is the
    day-30 card ask. Fails CLOSED (to the card wall) on any error, which is
    today's behavior for everyone.
    """
    try:
        from billing import card_free_trial_enabled
        import trial_experiment
        if not (card_free_trial_enabled()
                or trial_experiment.user_skips_card(user)):
            return False
        raw = user.get('trial_ends_at')
        if not raw:
            return False
        end = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
        if not isinstance(end, datetime):
            return False
        return datetime.now() < end
    except Exception as e:
        print(f"[Auth] _no_card_trial_open failed (fail-closed): {e}")
        return False


def login_required(f):
    """Decorator to require login for a route."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            _stash_post_for_replay()
            # Store the requested URL to redirect after login
            session['next'] = request.url
            return redirect(url_for('auth_login'))
        return f(*args, **kwargs)
    return decorated_function


def household_pays_for(db, user) -> bool:
    """True when another active member of this user's household passes the
    billing gate, so this user is covered by the family's plan.

    Nov 3 code review, 2026-11-12: a partner who joins by invite is created
    with no Stripe customer and is not grandfathered, so the gate sent them
    to "set up billing", and a partner who paid there made the family pay
    twice. One plan covers both parents. The other member must pass the
    exact test the gate applies to everyone (grandfathered, a Stripe
    customer, or a no-card trial still running). A cancelled household is
    switched off as a whole, so its members are not active and cover
    nobody. Fails closed (not covered) on any error.
    """
    try:
        hh_id = (user or {}).get('household_id')
        if not hh_id:
            return False
        for member in db.fetch_active_users_for_household(hh_id) or []:
            if member.get('id') == user.get('id'):
                continue
            if (member.get('grandfathered')
                    or member.get('stripe_customer_id')
                    or _no_card_trial_open(member)):
                return True
    except Exception as e:
        print(f"[Auth] household_pays_for failed (fail-closed): {e}")
    return False


def onboarding_required(f):
    """
    Decorator to require completed onboarding AND completed billing setup.

    Billing gate (added Apr 28, 2026): users who finished Step 4 of
    onboarding but bailed on Stripe Checkout are not grandfathered and have
    no stripe_customer_id. They get redirected to /billing/setup-required
    until they complete payment. /billing/* routes are exempt from the gate
    so they can complete or retry checkout.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            _stash_post_for_replay()
            session['next'] = request.url
            return redirect(url_for('auth_login'))

        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if not user:
                # User in session but not in DB, clear stale session
                session.clear()
                return redirect(url_for('index'))
            if not user.get('onboarding_complete'):
                return redirect(url_for('onboard'))

            # Billing gate. Skip for grandfathered users and for any
            # request to a /billing/* route (so Checkout retry, success
            # callback, portal, etc. can still complete).
            needs_billing = (
                not user.get('grandfathered')
                and not user.get('stripe_customer_id')
                and not request.path.startswith('/billing/')
            )
            # A no-card trial that is still RUNNING is entitled to the
            # dashboard — that is the whole point of the trial_card_required
            # no_card arm (and of CARD_FREE_TRIAL_ENABLED). The moment
            # trial_ends_at passes, this exemption stops applying and the
            # gate walls them at /billing/setup-required: that IS the
            # "day 30, now the card" ask. Kill switch honored inside
            # _no_card_trial_open — flipping the experiment off re-walls
            # every no_card user with no deploy.
            if needs_billing and _no_card_trial_open(user):
                needs_billing = False
            # A partner is covered by the plan the other parent pays for.
            if needs_billing and household_pays_for(db, user):
                needs_billing = False
            if needs_billing:
                return redirect(url_for('billing_setup_required'))
        except Exception:
            # DB error, clear session to prevent loops
            session.clear()
            return redirect(url_for('index'))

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


def create_oauth_flow(redirect_uri: str = None, scopes=None) -> Flow:
    """Create a Google OAuth flow."""
    client_config = get_google_client_config()

    # Determine redirect URI
    if not redirect_uri:
        redirect_uri = os.environ.get('OAUTH_REDIRECT_URI', 'http://localhost:5050/auth/callback')

    flow = Flow.from_client_config(
        client_config,
        scopes=list(scopes) if scopes is not None else SCOPES,
        redirect_uri=redirect_uri
    )

    return flow


def get_calendar_authorization_url(login_hint: str = '') -> tuple:
    """Second Google ask: Calendar write, on top of the Gmail we already have.

    Connect Gmail (SCOPES) is unchanged. This URL is only used by the
    founder guinea-pig button. prompt=consent so she actually sees the
    new permission. We request the union of current SCOPES plus Calendar
    so a new refresh token cannot wipe Gmail.
    """
    import calendar_connect as cc

    flow = create_oauth_flow(scopes=cc.calendar_connect_scopes(SCOPES))
    state = secrets.token_urlsafe(32)
    session['oauth_state'] = state
    session['oauth_intent'] = 'calendar_connect'
    auth_params = {
        'access_type': 'offline',
        'prompt': 'consent',
        'state': state,
    }
    hint = (login_hint or session.get('oauth_login_hint') or '').strip()
    if hint:
        auth_params['login_hint'] = hint
    authorization_url, _ = flow.authorization_url(**auth_params)
    return authorization_url, state


def handle_calendar_connect_callback(callback_args: dict) -> dict:
    """Finish the Calendar guinea-pig OAuth. Caller must already be logged in.

    Does not create users, fire first digest, or pair households. If Google
    omits gmail.readonly on a new refresh token, we keep the stored Gmail
    refresh token instead of overwriting it.
    """
    import requests as http_requests
    import calendar_connect as cc
    from datetime import timedelta as _td

    if callback_args.get('error'):
        raise ValueError("Google didn't add Calendar. You can try again.")

    code = callback_args.get('code')
    if not code:
        raise ValueError("No authorization code received from Google.")

    expected_state = session.get('oauth_state')
    callback_state = callback_args.get('state')
    if not expected_state or not callback_state or callback_state != expected_state:
        raise ValueError("Session expired. Please try again.")

    user_id = session.get('user_id')
    if not user_id:
        raise ValueError("Please log in to DailyNest first.")

    db = Database()
    user = db.get_user(user_id)
    if not user:
        raise ValueError("Please log in to DailyNest first.")
    if not cc.calendar_connect_enabled(user.get('email')):
        raise ValueError("This test is not on for this account.")

    client_config = get_google_client_config()
    web_config = client_config.get('web', client_config.get('installed', {}))
    token_response = http_requests.post('https://oauth2.googleapis.com/token', data={
        'code': code,
        'client_id': web_config['client_id'],
        'client_secret': web_config['client_secret'],
        'redirect_uri': os.environ.get('OAUTH_REDIRECT_URI', 'http://localhost:5050/auth/callback'),
        'grant_type': 'authorization_code',
    })
    if token_response.status_code != 200:
        raise ValueError(f"Token exchange failed: {token_response.text}")

    token_data = token_response.json()
    access_token = token_data.get('access_token')
    refresh_token = token_data.get('refresh_token')
    expires_in = token_data.get('expires_in', 3600)
    if not access_token:
        raise ValueError("No access token received from Google.")

    granted = cc.parse_granted_scopes(token_data.get('scope', ''))
    if not cc.has_calendar_grant(granted):
        raise ValueError(
            "Google didn't add Calendar. Please try again and tap Allow."
        )

    credentials = Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri='https://oauth2.googleapis.com/token',
        client_id=web_config['client_id'],
        client_secret=web_config['client_secret'],
        scopes=granted or cc.calendar_connect_scopes(SCOPES),
        expiry=datetime.utcnow() + _td(seconds=expires_in),
    )

    user_info_service = build('oauth2', 'v2', credentials=credentials)
    user_info = user_info_service.userinfo().get().execute()
    google_email = (user_info.get('email') or '').strip().lower()
    account_email = (user.get('email') or '').strip().lower()
    if not google_email or not account_email:
        raise ValueError(
            "Google didn't confirm which account this is. "
            "Please try again and leave email checked."
        )
    if not cc.google_account_matches_login(google_email, account_email):
        raise ValueError(
            "That Google account doesn't match this DailyNest login. "
            "Pick the same Gmail you already connected."
        )

    # A Calendar-only token would replace a working Gmail access token
    # and break the next digest. Use this grant only to drop the test
    # day; leave the stored Gmail tokens alone.
    if cc.should_persist_calendar_tokens(granted):
        token_manager = TokenManager(db)
        token_manager.store_tokens(user_id, credentials)
        print(f"[Auth] Calendar connect granted for user {user_id}: {granted}")
    else:
        print(
            f"[Auth] Calendar grant missing gmail.readonly for "
            f"{account_email}; not replacing stored tokens"
        )
    return {
        'calendar_connected': True,
        'user_id': user_id,
        'email': account_email,
        'credentials': credentials,
        'timezone': user.get('timezone') or 'America/New_York',
    }


def get_authorization_url(force_consent: bool = False,
                            prompt_override: str = None) -> tuple:
    """Get the Google OAuth authorization URL.

    DEFAULT (force_consent=False) uses prompt='select_account'. This is
    the smooth path:

      - Returning users (Google has them on file as having consented
        to DailyNest before) skip the consent screen entirely. Google
        either auto-routes through the callback or shows just the
        account picker.
      - First-time users see the account picker, then Google
        auto-shows the consent screen because they have NOT consented
        to DailyNest before — so we still get a refresh_token from
        that flow without us having to force it.

    `token_manager.store_tokens` preserves any existing refresh_token
    when a new auth doesn't bring one, so returning-user logins
    don't lose their stored credentials.

    Pass force_consent=True only when we EXPLICITLY need to invalidate
    cached consent and force a fresh refresh_token. Today the only
    caller that needs this is /fix-account (user explicitly says
    'my access is broken'). Routine login paths don't need it.

    HISTORY: until 2026-05-04 the default was True, with a `dn_authed`
    cookie used to opt returning users into the smooth flow. The cookie
    was host-only on dailynest.io so users entering from join.dailynest.io
    or after Safari ITP cookie eviction repeatedly hit the full consent
    screen even though they were existing users. Memory entry:
    oauth_reconsent_findings.md.
    """
    flow = create_oauth_flow()

    # Generate state token for CSRF protection
    state = secrets.token_urlsafe(32)
    session['oauth_state'] = state
    # An abandoned Calendar hop must not steal the next Gmail callback.
    # Calendar sets oauth_intent; Gmail login is a new hop, so drop it.
    session.pop('oauth_intent', None)

    # NOTE: `include_granted_scopes` was REMOVED 2026-05-02. It auto-includes
    # any scopes the user has historically granted, even if they're not in
    # SCOPES now. We hit a phantom "unverified app" warning post-verification
    # because users had pre-deploy openid grants that Google was silently
    # re-including in new requests, and openid wasn't on the consent screen.
    # Without this flag, requests only ask for what's currently in SCOPES,
    # and the consent screen / verification stay in sync. Trade-off: a future
    # incremental scope add would re-prompt some users; we'd handle that as a
    # one-off if/when it ever happens.
    # Silent-recovery support (May 2026 Safari ITP fix):
    # prompt_override='none' is used by the auth_login route when a
    # returning user lands with a valid dn_remember cookie. Google
    # checks the user's existing browser session — if they're still
    # signed in to the same Google account, the consent screen is
    # skipped and we get redirected straight to /auth/callback. If
    # they aren't, Google returns ?error=login_required which the
    # callback short-circuits to a normal /auth/login page.
    if prompt_override:
        prompt_value = prompt_override
    elif force_consent:
        prompt_value = 'consent'
    else:
        prompt_value = 'select_account'
    auth_params = {
        'access_type': 'offline',
        'prompt': prompt_value,
        'state': state,
    }

    # login_hint: pre-fill the email in Google's account picker so a
    # known email (e.g. demo-funnel lead clicking through from a
    # briefing CTA) skips the picker step. Optional. Falls through
    # cleanly if not set.
    login_hint = (session.get('oauth_login_hint') or '').strip()
    if login_hint:
        auth_params['login_hint'] = login_hint

    authorization_url, _ = flow.authorization_url(**auth_params)

    return authorization_url, state


class ReconnectConsentRequired(ValueError):
    """Google returned access-only credentials for a paused account."""


def _require_durable_reconnect(db, user_id, credentials):
    """A paused account resumes only with a newly issued refresh token."""
    if (db.is_reauth_required(user_id)
            and not getattr(credentials, 'refresh_token', None)):
        raise ReconnectConsentRequired(
            "Google did not provide a lasting Gmail connection. Please try "
            "again using the full consent screen and tap Allow.")


def _gmail_grant_metadata(token_data):
    """Read Google's remaining refresh-grant lifetime without guessing.

    Google returns this optional field in the authorization-code exchange,
    never use access-token expiry or routine token refresh as consent proof.
    https://developers.google.com/identity/protocols/oauth2/web-server#exchange-authorization-code
    """
    value = (token_data or {}).get('refresh_token_expires_in')
    if value is None:
        return None, 'not_reported'
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None, 'invalid_duration'
    return value, 'reported'


def _record_gmail_grant_metadata(db, user_id, google_id, token_data):
    """Called after verified initial connection or mailed renewal consent.

    A metadata write problem must not turn a connected parent into a failed
    login. The private renewal view will still show the lifetime as unknown.
    """
    lifetime, status = _gmail_grant_metadata(token_data)
    try:
        return db.record_gmail_grant_metadata(
            user_id, google_id, lifetime, status, datetime.utcnow())
    except Exception as exc:
        print(f"[Auth] Gmail grant metadata not recorded: {type(exc).__name__}")
        return False


def handle_oauth_callback(callback_args: dict) -> dict:
    """
    Handle the OAuth callback.
    Takes request.args dict (with 'code', 'state', optionally 'error').
    Returns user info dict on success.
    Raises exception on error.
    """
    # Check if Google returned an error
    if callback_args.get('error'):
        raise ValueError(f"Google returned an error: {callback_args['error']}")

    code = callback_args.get('code')
    if not code:
        raise ValueError("No authorization code received from Google.")

    # Verify state parameter matches to prevent CSRF attacks
    expected_state = session.get('oauth_state')
    callback_state = callback_args.get('state')
    if not expected_state or not callback_state or callback_state != expected_state:
        raise ValueError("Session expired. Please try logging in again.")

    # Exchange authorization code for tokens directly via HTTP
    # (bypasses oauthlib's scope validation which crashes on scope mismatches)
    import requests as http_requests
    client_config = get_google_client_config()
    web_config = client_config.get('web', client_config.get('installed', {}))

    token_response = http_requests.post('https://oauth2.googleapis.com/token', data={
        'code': code,
        'client_id': web_config['client_id'],
        'client_secret': web_config['client_secret'],
        'redirect_uri': os.environ.get('OAUTH_REDIRECT_URI', 'http://localhost:5050/auth/callback'),
        'grant_type': 'authorization_code',
    })

    if token_response.status_code != 200:
        raise ValueError(f"Token exchange failed: {token_response.text}")

    token_data = token_response.json()
    access_token = token_data.get('access_token')
    refresh_token = token_data.get('refresh_token')
    expires_in = token_data.get('expires_in', 3600)

    if not access_token:
        raise ValueError("No access token received from Google.")

    # Verify we got the scopes we need
    granted_scopes = token_data.get('scope', '').split()
    required = {'https://www.googleapis.com/auth/gmail.readonly'}
    missing = required - set(granted_scopes)
    if missing:
        print(f"[Auth] WARNING: Missing scopes: {missing}. Granted: {granted_scopes}")
        try:
            import requests as _req
            _req.post('https://oauth2.googleapis.com/revoke', params={'token': access_token})
        except Exception:
            pass
        raise ValueError(
            "Google didn't grant all required permissions. "
            "Please try again and make sure to click 'Allow' on all permissions."
        )

    from datetime import timedelta as _td
    credentials = Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri='https://oauth2.googleapis.com/token',
        client_id=web_config['client_id'],
        client_secret=web_config['client_secret'],
        scopes=SCOPES,
        expiry=datetime.utcnow() + _td(seconds=expires_in),
    )

    # Get user info from Google
    print("[Auth] Fetching user info from Google...")
    user_info_service = build('oauth2', 'v2', credentials=credentials)
    user_info = user_info_service.userinfo().get().execute()
    print(f"[Auth] Got user info: {user_info.get('email')}")

    # Household-pairing branch: if a pair token is in the session, this OAuth flow
    # is a partner accepting an invite — not a new customer signup or re-login.
    pair_token = session.pop('pair_token', None)
    if pair_token:
        return _handle_pair_callback(pair_token, user_info, credentials)

    # Mailed-link connect branch: this OAuth flow is a parent attaching Gmail to
    # an account that already exists, reached from the link we emailed her. The
    # ONLY thing that sets connect_account_id is /connect/<token>, so today's
    # traffic — 100% of it — never enters this branch and behaves byte for byte
    # as it did before. Deliberately NOT gated on SIGNUP_LINK_CONNECT: the flag
    # controls where CTAs point, and a link already sitting in someone's inbox
    # has to keep working if the flag is turned off mid-flow.
    connect_account_id = session.pop('connect_account_id', None)
    if connect_account_id:
        connect_token = session.pop('connect_token', None)
        return _handle_connect_callback(
            connect_account_id, connect_token, user_info, credentials, token_data=token_data)

    # Store or update user in database
    db = Database()
    token_manager = TokenManager(db)

    google_id = user_info['id']
    email = user_info['email']
    display_name = user_info.get('name', email.split('@')[0])

    # A mailed renewal link is bound to one existing account. A different
    # Google account must never create a new customer or replace its tokens.
    renewal_user_id = session.pop('gmail_renewal_user_id', None)
    renewal_expiry_date = session.pop('gmail_renewal_expiry_date', None)
    if renewal_user_id:
        renewal_user = db.get_user(renewal_user_id)
        if (not renewal_user or str(renewal_user.get('id')) != str(renewal_user_id)
                or renewal_user.get('google_id') != google_id
                or (renewal_user.get('email') or '').lower() != email.lower()):
            raise ValueError("Please choose the Gmail account connected to DailyNest.")
        session.pop('oauth_login_hint', None)

    # Check if user exists
    existing_user = db.get_user_by_google_id(google_id)
    print(f"[Auth] Existing user: {existing_user is not None}")

    # She typed this address at /start, left, and has now come in through the
    # ordinary Google door instead of the mailed link. Without this,
    # create_user below hits the users.email UNIQUE constraint and she gets
    # "Login failed" forever, with her own half-finished account as the thing
    # blocking her. Adopting the row also keeps the kids and the schedule she
    # already entered. Returns None in every other case, including a CLAIMED
    # account on this address, so the branches below are unchanged for
    # everyone who exists today.
    adopted_id = None
    if not existing_user:
        adopted_id = _adopt_unclaimed_account(db, email, google_id)

    if existing_user:
        user_id = existing_user['id']
        db.update_user(user_id, last_login=datetime.now())
        print(f"[Auth] Updated existing user {user_id}")
    elif adopted_id:
        user_id = adopted_id
        db.update_user(user_id, last_login=datetime.now())
        # Drips start at connect, not at account creation — the same rule
        # _handle_connect_callback follows, for the same reason. INSERT OR
        # IGNORE, so a later connect can't double-schedule.
        try:
            db.schedule_user_drips(user_id, signup_date=datetime.now())
        except Exception as e:
            print(f"[Auth] adopt: schedule_user_drips failed (non-fatal): {e}")
    else:
        print("[Auth] Creating new user...")
        # Cohort tagging (Mother's Day campaign + future): pass through
        # whatever the landing page stashed in session. A named partner
        # cookie (/r/lindsay) can refill the session if they bounced
        # through Google and lost it.
        partner_deals.restore_into_session(session, request)
        cohort = session.get('signup_cohort')
        # Acquisition attribution captured at landing-page time by
        # _capture_attribution. Persist on the new user record so the
        # admin dashboard can surface "Source: meta · campaign: ..."
        # without depending on external analytics.
        utm_source = session.get('utm_source')
        utm_medium = session.get('utm_medium')
        utm_campaign = session.get('utm_campaign')
        utm_content = session.get('utm_content')
        landing_path = session.get('landing_path')
        referer_url = session.get('referer_url')
        user_id = db.create_user(
            email=email,
            google_id=google_id,
            display_name=display_name,
            signup_cohort=cohort,
            utm_source=utm_source,
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content=utm_content,
            landing_path=landing_path,
            referer_url=referer_url,
            utm_term=session.get('utm_term'),
            fbclid=session.get('fbclid'),
            gclid=session.get('gclid'),
        )
        print(
            f"[Auth] Created user {user_id} (cohort={cohort or 'none'}, "
            f"utm_source={utm_source or 'organic'}, "
            f"utm_campaign={utm_campaign or 'none'}, "
            f"landing={landing_path or 'unknown'})"
        )
        from datetime import timedelta as _td
        from billing import trial_days_for_cohort
        # Cohort-aware trial length via the single source of truth. Stripe
        # enforces the actual trial via subscription_data['trial_period_days']
        # (see billing.create_checkout_session); this column is for UI.
        trial_days = trial_days_for_cohort(cohort)
        trial_end = datetime.now() + _td(days=trial_days)
        db.update_user_billing(user_id, trial_ends_at=trial_end.isoformat())
        print(f"[Auth] Set trial end date ({trial_days} days)")
        try:
            partner_deals.on_new_user(db, user_id, email, cohort=cohort)
        except Exception as _pe:
            print(f"[Auth] partner credit failed (non-fatal): {_pe}")

        # Demo-funnel conversion attribution: if this email came in
        # via the /mothers-day demo flow, link the user back to the
        # demo_funnel_leads row and stamp which briefing converted
        # them. Survives even if the user clears cookies between
        # clicking a briefing CTA and completing OAuth — we look up
        # by email, not session.
        try:
            existing_lead = db.get_demo_funnel_lead_by_email(email)
            if existing_lead:
                conv_briefing = session.get('demo_funnel_conversion_briefing')
                db.mark_demo_funnel_lead_converted(
                    existing_lead['id'], user_id,
                    conversion_briefing=conv_briefing,
                )
                print(f"[Auth] demo-funnel conversion: lead "
                      f"{existing_lead['id']} → user {user_id} "
                      f"(briefing={conv_briefing or 'unattributed'})")
        except Exception as df_err:
            print(f"[Auth] demo-funnel conversion link failed (non-fatal): {df_err}")

        try:
            db.schedule_user_drips(user_id, signup_date=datetime.now())
            print("[Auth] Scheduled drip emails")
        except Exception as e:
            print(f"[Auth] Failed to schedule drip emails: {e}")

    _require_durable_reconnect(db, user_id, credentials)
    print("[Auth] Storing OAuth tokens...")
    token_manager.store_tokens(user_id, credentials)
    print("[Auth] Tokens stored")
    # Initial/adopted Gmail connections and explicit mailed renewals are
    # real grant moments. An ordinary returning login must not reset this.
    if renewal_user_id or not existing_user:
        _record_gmail_grant_metadata(db, user_id, google_id, token_data)
    if renewal_user_id:
        if not renewal_expiry_date:
            # Legacy signed links named only the account. Reconciliation can
            # occur after the parent started OAuth, so bind again here only
            # when exactly one recent open cycle exists for this identity.
            from datetime import date as _date, timedelta as _delta
            today = datetime.utcnow().date()
            candidates = []
            try:
                open_cycles = db.list_open_gmail_renewal_outreach(user_id)
            except Exception as exc:
                print(f"[Auth] Legacy renewal cycle not read: {type(exc).__name__}")
                open_cycles = []
            for row in open_cycles:
                try:
                    day = _date.fromisoformat(row['expiry_date'])
                except (KeyError, TypeError, ValueError):
                    continue
                if today - _delta(days=30) <= day <= today + _delta(days=60):
                    candidates.append(row['expiry_date'])
            if len(candidates) == 1:
                renewal_expiry_date = candidates[0]
        if renewal_expiry_date:
            db.mark_gmail_renewal_completed(user_id, renewal_expiry_date)
            db.mark_gmail_renewal_outreach_completed(user_id, renewal_expiry_date)
        session['gmail_renewal_complete'] = True

    # trial_card_required experiment: Google auth just succeeded, which is
    # the assignment moment. New + adopted accounts only — a returning
    # customer re-logging-in is not a fresh subject. Eligibility (kill
    # switch, existing arm, Stripe customer, grandfathered) is enforced
    # inside; the call never raises into the login.
    if not existing_user:
        import trial_experiment
        trial_experiment.assign_on_gmail_connect(db, user_id)

    # RE-AUTH RESCUE resume (2026-07-06): a returning user who was PAUSED for
    # dead Google tokens just reconnected. Clear BOTH reauth columns (so a
    # future revocation can re-pause + re-send) and resume their schedule the
    # way /billing/success does, so the next digest fires without waiting for
    # the 30-min scheduler reload. Fail-open: never block the login.
    if existing_user:
        try:
            db.clear_reauth(user_id)
        except Exception as _cre:
            print(f"[Auth] clear_reauth failed (non-fatal): {_cre}")
        try:
            from flask import current_app
            sched = getattr(current_app, '_scheduler', None)
            if sched:
                sched.update_user_schedule(user_id)
                print(f"[Auth] re-auth resume: rescheduled {user_id}")
        except Exception as _sre:
            print(f"[Auth] re-auth resume reschedule failed (non-fatal): {_sre}")

    # Log referral if this is a new user who came via a referral link.
    # Two sources: the older session-based ?ref= (Mother's Day email,
    # count-only, no reward) and the new /r/<code> cookie flow (dark
    # until REFERRAL_FLOW_ENABLED, rewarded on conversion via billing.py).
    if not existing_user:
        referrer_id = session.get('referrer_id')
        referral_status = 'converted'
        if not referrer_id and referral_codes.referral_flow_enabled():
            referrer_id = request.cookies.get('dn_ref')
            referral_status = 'pending'
        if referrer_id:
            try:
                referrer = db.get_user(referrer_id)
                if (referrer and referrer_id != user_id
                        and not db.get_referral_by_referred_user(user_id)):
                    db.create_referral(referrer_id, user_id, status=referral_status)
            except Exception as e:
                print(f"[Referral] Failed to log referral: {e}")
            # Clean up so it doesn't get logged again
            session.pop('referrer_id', None)

    # Create session (permanent so it survives browser restarts)
    session.permanent = True
    session['user_id'] = user_id
    session['email'] = email
    session['display_name'] = display_name
    # Any completed OAuth is proof of the address, so an email-first signup
    # session in this browser is now a real one. _handle_connect_callback does
    # the same at its own return; this covers every other way in, including
    # the parent who ignores the mailed link and signs in with Google instead.
    # Popped rather than checked, so nobody can end up authenticated and still
    # flagged.
    session.pop('signup_unverified', None)
    session.pop('signup_pending_email', None)

    # FUNNEL INSTRUMENTATION (2026-07-29). Until now every Meta conversion
    # event fired on /billing/success, i.e. after Gmail + onboarding + card,
    # so a visitor who left anywhere earlier was invisible and the ad set was
    # optimising toward an event real traffic had never once produced. This is
    # the first checkpoint she can actually reach: Google consent granted.
    # Queued, not sent here — base.html pops session['fb_events'] on the next
    # render and fires it, so this costs nothing and cannot fail the callback.
    #
    # 2026-10-09: only a NEW account is a lead. A returning customer signing
    # back in fired Lead too, which inflated every ad set's lead count with
    # people who were already paying. funnel_events.queue de-dupes and gives
    # the event a stable id per account.
    # An ADOPTED account was created at /start, which already counted it.
    if not existing_user and not adopted_id:
        import funnel_events
        funnel_events.queue(session, funnel_events.LEAD, user_id)

    # Get updated user info
    user = db.get_user(user_id)

    return {
        'user_id': user_id,
        'email': email,
        'display_name': display_name,
        # An adopted account is NOT new: she already typed her kids and her
        # time into it, and routing her back to the start of onboarding would
        # ask for them a second time. The onboarding_complete flag below is
        # what decides where she actually lands.
        'is_new_user': existing_user is None and not adopted_id,
        # This login is the moment an adopted account first HAS an inbox —
        # the same moment _handle_connect_callback reports as
        # is_connect_attach. The caller uses it to fire the first-digest
        # pipeline (May-1 signup backfill + new-signup alert), which this path
        # never did.
        'is_adopted': bool(adopted_id),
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


def get_user_credentials(user_id: str = None,
                         refresh_timeout_seconds=None) -> Credentials:
    """Get OAuth credentials for a user (or current user)."""
    if not user_id:
        user_id = get_current_user_id()
    if not user_id:
        return None

    db = Database()
    token_manager = TokenManager(
        db, refresh_timeout_seconds=refresh_timeout_seconds)
    return token_manager.get_credentials(user_id)


def _normalize_invite_email(email) -> str:
    """Lowercase/strip; Gmail dots and +tags do not make a different person."""
    e = (email or '').strip().lower()
    if '@' not in e:
        return e
    local, _, domain = e.rpartition('@')
    if domain in ('gmail.com', 'googlemail.com'):
        domain = 'gmail.com'
        local = local.split('+', 1)[0].replace('.', '')
    return f'{local}@{domain}'


def _mask_invite_email(email) -> str:
    e = (email or '').strip()
    local, _, domain = e.partition('@')
    if not local or not domain:
        return 'the invited address'
    return f'{local[0]}***@{domain}'


def _handle_pair_callback(pair_token: str, user_info: dict, credentials) -> dict:
    """OAuth-callback branch for household-pairing flow.

    Validates the invite token, creates a partner user in the inviter's household,
    stores their Gmail tokens, marks the invite accepted, triggers the billing
    upgrade (Phase 4 wires this), and sets the session.

    Returns the same shape as handle_oauth_callback so the route handler doesn't
    need to switch on which branch ran.

    Raises ValueError on invalid/expired/used invite OR if the OAuthed email is
    already a DailyNest customer (race-condition guard).
    """
    db = Database()
    invite = db.fetch_household_invite_by_token(pair_token)
    if not invite or invite.get('accepted_at') or invite.get('cancelled_at'):
        raise ValueError("This DailyNest invite is no longer active. Ask the inviter to send a new one.")

    # Expiry check (defensive — accept route also blocks expired before redirecting)
    # (Text on SQLite, a datetime on Postgres; an unreadable expiry is treated
    # as non-expiring, as before.)
    from time_utils import as_naive_datetime
    expires_at = as_naive_datetime(invite.get('expires_at'))
    if expires_at and expires_at < datetime.utcnow():
        raise ValueError("This DailyNest invite expired. Ask the inviter to send a new one.")

    partner_email = (user_info.get('email') or '').strip().lower()
    if not partner_email:
        raise ValueError("Google didn't return an email address.")

    # The invite belongs to the address it was sent to. A forwarded link must
    # not let a different Google account join the family. Refuse before
    # anything is written. ConnectRefused (a ValueError) so the sign-in route
    # shows this message instead of the generic "Login failed".
    invited_email = invite.get('partner_email')
    if _normalize_invite_email(invited_email) != _normalize_invite_email(partner_email):
        raise ConnectRefused(
            f"This invite was sent to {_mask_invite_email(invited_email)}. "
            "Sign in with that Google account, or ask them to send a new invite.")

    # Race-condition guard: don't silently merge an existing customer into someone else's household
    if db.get_user_by_email(partner_email):
        raise ValueError("This email already has a DailyNest account. Contact support@dailynest.io to merge.")

    google_id = user_info.get('id')
    # Same guard on the OTHER identity Google hands us. Until now this path
    # checked the email alone, which was sufficient only while every account's
    # email WAS its Google email. Once an account can be created from a typed
    # email address and connected to a different Google account later, the two
    # can diverge, and an email-only check would let an already-connected
    # Google account be pulled into a second household — taking its mailbox
    # with it. Checked before create_user so nothing is written on refusal.
    if google_id and db.get_user_by_google_id(google_id):
        raise ValueError("That Google account is already connected to a DailyNest account.")

    # Create the partner user
    display_name = user_info.get('name') or invite.get('partner_first_name') or partner_email.split('@')[0]
    partner_uid = db.create_user(
        email=partner_email,
        google_id=google_id,
        display_name=display_name,
    )
    now_iso = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    db.update_user(
        partner_uid,
        household_id=invite['household_id'],
        role='partner',
        invited_by_user_id=invite['inviter_user_id'],
        invite_accepted_at=now_iso,
        is_active=1,
        onboarding_complete=1,  # partner inherits the inviter's onboarding state
    )

    # Inherit the primary's digest schedule so both members share one clock.
    # The household digest is sent to both via one job, but per-user paths
    # (admin manual triggers, drips, legacy scheduler) should also hit at
    # the household time. Without this, the partner defaults to 7:00 ET and
    # drifts from the primary's schedule.
    primary_user = db.get_user(invite['inviter_user_id'])
    if primary_user:
        db.update_user(
            partner_uid,
            digest_time=primary_user.get('digest_time') or '07:00',
            timezone=primary_user.get('timezone') or 'America/New_York',
            digest_frequency=primary_user.get('digest_frequency') or 'daily',
            digest_days=primary_user.get('digest_days') or 'everyday',
        )

    # Store the partner's Gmail tokens
    token_manager = TokenManager(db)
    token_manager.store_tokens(partner_uid, credentials)

    # Mark the invite accepted (state-guarded — refuses already-accepted/cancelled)
    if not db.mark_household_invite_accepted(invite['id'], partner_uid):
        # Lost a race: another worker accepted while we were creating the user.
        # Roll back by marking the freshly-created user inactive so the household
        # doesn't have a ghost partner.
        db.update_user(partner_uid, is_active=0)
        raise ValueError("This invite was just used by someone else. If that wasn't you, contact support@dailynest.io.")

    # Set the partner's session
    session.permanent = True
    session['user_id'] = partner_uid
    session['email'] = partner_email
    session['display_name'] = display_name

    # Trigger billing upgrade (Phase 4 wires the actual Stripe modify)
    try:
        from billing import upgrade_to_household
        upgrade_to_household(invite['household_id'])
    except Exception as e:
        import logging
        logging.exception("upgrade_to_household failed for household=%s: %s", invite['household_id'], e)
        # Don't block pairing on a Stripe error — the partner is in.

    return {
        'user_id': partner_uid,
        'email': partner_email,
        'display_name': display_name,
        'is_new_user': True,
        'onboarding_complete': True,
        'is_partner_pair': True,  # signal to the callback route that it should redirect to /pair/youre-in
    }


class ConnectRefused(ValueError):
    """A mailed-link connect we refused on purpose, carrying a message meant to
    be read by the parent. Distinct from the generic OAuth failures so the
    route can show what actually happened instead of "Login failed."""


def user_is_claimed(user) -> bool:
    """True if this account already has a real Google account attached.

    An account created from a typed email address (Phase 2's email-first
    signup) has no Google identity yet. `users.google_id` is TEXT UNIQUE NOT
    NULL on both backends, so such an account cannot literally store NULL
    today; whichever way Phase 2 resolves that — relaxing the column, or
    parking a `pending:` placeholder — this predicate is the single place that
    decides what "claimed" means, and it accepts both shapes so the guards
    below can't be quietly wrong either way.
    """
    if not user:
        return False
    gid = (user.get('google_id') or '').strip()
    return bool(gid) and not gid.startswith('pending:')


def _adopt_unclaimed_account(db, email: str, google_id: str):
    """Attach a real Google identity to an account created from a typed
    address, and return its id. None when there is nothing to adopt.

    THE COLLISION THIS EXISTS FOR: email-first signup creates a real users row
    the moment she types her address. users.email is UNIQUE. So if she then
    ignores the mailed link and comes back through the ordinary Google door
    (an ad, a bookmark, the flag flipped off, the 24-hour rescue email), the
    new-user branch of handle_oauth_callback tries to insert her address a
    second time, the constraint refuses, and she sees "Login failed" with her
    own half-finished account as the thing blocking her. Forever, because
    every retry does the same.

    Adopting is also the better outcome: the kids and the schedule she already
    entered are on that row.

    Only ever adopts an UNCLAIMED row. A claimed one is a different person's
    account and falls through to the existing behavior, unchanged.
    """
    if not email:
        return None
    try:
        row = db.get_user_by_email(email)
    except Exception as e:
        print(f"[Auth] adopt lookup failed (non-fatal): {e}")
        return None
    if not row or user_is_claimed(row):
        return None
    if not db.attach_google_identity(row['id'], google_id):
        # A race, or the google_id is already on another row. Fall through to
        # the normal path, which will fail loudly rather than silently attach
        # a mailbox to the wrong account.
        print(f"[Auth] adopt REFUSED for {row['id']}: identity write refused")
        return None
    print(f"[Auth] adopted unclaimed account {row['id']} for {email}")
    return row['id']


def _handle_connect_callback(account_id: str, connect_token: str,
                             user_info: dict, credentials, token_data=None) -> dict:
    """OAuth-callback branch for the mailed connect link.

    Reached only when session['connect_account_id'] is set, which only
    /connect/<token> does. `account_id` comes from the token, never from
    anything the caller supplied, so a link cannot be aimed at another account.

    Three guards, in order, then the attach:

      (a) the Google account already belongs to a DIFFERENT DailyNest account
      (b) the Google email already belongs to a DIFFERENT CLAIMED account
      (c) otherwise attach: tokens, google_id, consume the link

    (a) is the anti-hijack rule and the reason the pair path grew the same
    check in this commit.

    After the tokens are stored she is a working connected account, so every
    step past that point is wrapped: a failure in drips, email, or session
    bookkeeping must never show her an error page for a connection that
    actually succeeded.
    """
    db = Database()
    account = db.get_user(account_id)
    if not account:
        # The account vanished between the click and the callback (deleted, or
        # a stale session). Nothing to attach to.
        raise ConnectRefused(
            "We couldn't find that DailyNest account. Try signing up again.")

    google_id = (user_info.get('id') or '').strip()
    google_email = (user_info.get('email') or '').strip().lower()
    if not google_id or not google_email:
        raise ConnectRefused("Google didn't return an account to connect.")

    # --- Guard (a): this Google account is spoken for -----------------------
    existing_by_google = db.get_user_by_google_id(google_id)
    if existing_by_google and existing_by_google.get('id') != account_id:
        print(f"[Connect] REFUSED (google_id taken): link account={account_id} "
              f"google account={existing_by_google.get('id')}")
        raise ConnectRefused(
            "That Google account is already connected to a DailyNest account.")

    # --- Guard (b): this Google email is a different, claimed account -------
    existing_by_email = db.get_user_by_email(google_email)
    if (existing_by_email and existing_by_email.get('id') != account_id
            and user_is_claimed(existing_by_email)):
        print(f"[Connect] REFUSED (email claimed): link account={account_id} "
              f"email account={existing_by_email.get('id')}")
        raise ConnectRefused(
            "That Google account is already connected to a DailyNest account.")

    # --- (c) Attach ---------------------------------------------------------
    # Identity FIRST, tokens second. attach_google_identity refuses to
    # overwrite a real, different google_id and surfaces the UNIQUE-constraint
    # race as a False, so this is the last point at which a refusal is still
    # clean: nothing has been written and she has granted us nothing.
    if not db.attach_google_identity(account_id, google_id):
        print(f"[Connect] REFUSED (identity write refused): "
              f"account={account_id}")
        raise ConnectRefused(
            "That Google account is already connected to a DailyNest account.")

    _require_durable_reconnect(db, account_id, credentials)
    token_manager = TokenManager(db)
    token_manager.store_tokens(account_id, credentials)
    print(f"[Connect] tokens stored for account={account_id}")
    if token_data is not None:
        _record_gmail_grant_metadata(db, account_id, google_id, token_data)

    # PAST THIS LINE SHE IS CONNECTED. Nothing below may raise.

    # trial_card_required experiment: the magic-link connect is the
    # email-first funnel's "Google auth succeeded" moment, so assignment
    # happens here for /start signups. Old customers reconnecting are
    # excluded inside (they have a Stripe customer or an arm already).
    # Never raises.
    import trial_experiment
    trial_experiment.assign_on_gmail_connect(db, account_id)
    display_name = account.get('display_name') or user_info.get('name') \
        or google_email.split('@')[0]
    try:
        if not account.get('display_name') and user_info.get('name'):
            db.update_user(account_id, display_name=user_info['name'])
    except Exception as e:
        print(f"[Connect] display_name update failed (non-fatal): {e}")

    try:
        if not db.consume_connect_token(connect_token):
            # Already consumed or revoked — she is still connected, and the
            # link dying twice is not a problem worth showing her.
            print(f"[Connect] token already consumed for account={account_id}")
        # The attach is the moment every OTHER outstanding link for this
        # account dies. Minting no longer revokes priors (that built the
        # identical-emails loop, 2026-08-03), so this is now the single
        # place live tokens are cleaned up — after the flow has succeeded,
        # when dead links can no longer strand anyone.
        db.revoke_connect_tokens_for_user(account_id)
    except Exception as e:
        print(f"[Connect] consume_connect_token failed (non-fatal): {e}")

    # Trial nurture starts HERE, not at account creation. In the email-first
    # flow the account row exists from the moment she types her address, and
    # drips that start then would nurture a trial for someone with no inbox.
    # INSERT OR IGNORE, so a second connect can't double-schedule.
    try:
        db.schedule_user_drips(account_id, signup_date=datetime.now())
    except Exception as e:
        print(f"[Connect] schedule_user_drips failed (non-fatal): {e}")

    # A reconnect after a re-auth pause counts as resolved.
    try:
        db.clear_reauth(account_id)
    except Exception as e:
        print(f"[Connect] clear_reauth failed (non-fatal): {e}")

    # "Your Gmail was connected" to the ACCOUNT's address. This is the real
    # mitigation for a forwarded link: if the wrong mailbox ever gets attached,
    # the account holder learns about it within seconds instead of never.
    try:
        from email_service import send_gmail_connected_email
        send_gmail_connected_email(
            to_email=account.get('email') or google_email,
            user_name=display_name,
            connected_email=google_email,
        )
    except Exception as e:
        print(f"[Connect] confirmation email failed (non-fatal): {e}")

    try:
        session.permanent = True
        session['user_id'] = account_id
        session['email'] = account.get('email') or google_email
        session['display_name'] = display_name
        # THE PROMOTION. Until this line the session (in the same-browser
        # case) was an unverified typed email that web_server's
        # _signup_session_guard kept off every customer surface. A real Google
        # account is now attached, so the marker comes off and she is a
        # customer. Popped rather than checked, so it is impossible to end up
        # authenticated and still flagged.
        session.pop('signup_unverified', None)
        session.pop('signup_pending_email', None)
    except Exception as e:
        print(f"[Connect] session set failed (non-fatal): {e}")

    onboarding_complete = False
    try:
        refreshed = db.get_user(account_id) or {}
        onboarding_complete = bool(refreshed.get('onboarding_complete'))
    except Exception as e:
        print(f"[Connect] post-attach user read failed (non-fatal): {e}")

    return {
        'user_id': account_id,
        'email': account.get('email') or google_email,
        'display_name': display_name,
        # Not a new user: the account existed before this OAuth flow. Keeps her
        # off the new-signup landing and on the normal onboarding/dashboard
        # routing the callback route already does.
        'is_new_user': False,
        'onboarding_complete': onboarding_complete,
        'is_connect_attach': True,
    }
