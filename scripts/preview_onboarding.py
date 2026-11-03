"""Local visual preview only: real templates, no analytics or external actions.

Run: python3 scripts/preview_onboarding.py --port 8766
Open: http://127.0.0.1:8766/onboard/connect
Recovery previews: ?state=retry|reconnect|returning|inapp|sms|legacy|signin
This harness does not import the production application or read credentials.
"""
import argparse
from pathlib import Path
import re

from flask import Flask, render_template, request

ROOT = Path(__file__).resolve().parents[1]


def context_for(state='normal'):
    context = dict(signup_v2_on=True, kids_waiting=True, inapp=None,
                   gmail_retry=False, reconnect_retry=False, is_returning=False,
                   hide_google_button=False, meta_email_signup=False,
                   trial_card_experiment_on=False, card_free_on=False,
                   pending_kids=[dict(name='Alex', grade=2, school='Sample School')],
                   grade_label_by_int={2: '2nd grade'}, csrf_token=lambda: 'preview-only')
    if state in ('retry', 'reconnect', 'returning'):
        context[dict(retry='gmail_retry', reconnect='reconnect_retry', returning='is_returning')[state]] = True
    elif state in ('inapp', 'sms'):
        context['inapp'] = dict(platform='ios', app_name='Instagram', send_link=state == 'sms',
            instructions='Tap the menu, then open this page in Safari.',
            label='Open in browser', escape_url=None, promise='Your kids are saved.')
    elif state == 'legacy':
        context['signup_v2_on'] = False
    elif state == 'signin':
        context['kids_waiting'] = False
        context['pending_kids'] = []
    return context


def create_app(fonts_css=None):
    app = Flask(__name__, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    app.secret_key = 'local-preview-not-production'
    app.config['TEMPLATES_AUTO_RELOAD'] = True

    @app.get('/onboard/connect')
    def connect():
        return render_template('login.html', **context_for(request.args.get('state', 'normal')))

    def preview_destination():
        return '<p>Local preview: this is the existing signup destination. No connection or email was requested.</p><a href="/onboard/connect">Back to preview</a>'

    for endpoint, path in dict(auth_google='/auth/google', signup_start='/start',
            onboard_kids='/onboard/kids', privacy='/privacy', faq='/faq', about='/about',
            dashboard='/dashboard', history='/history', auth_logout='/auth/logout',
            auth_login='/auth/login').items():
        app.add_url_rule(path, endpoint, preview_destination, methods=['GET'])

    @app.get('/static/fonts.css')
    def preview_fonts():
        # Optional public production CSS for font-accurate visual review.
        content = Path(fonts_css).read_text() if fonts_css else ''
        return content, 200, {'Content-Type': 'text/css'}

    @app.after_request
    def disable_analytics(response):
        if response.mimetype == 'text/html' and not response.direct_passthrough:
            html = response.get_data(as_text=True)
            for start, end in [('<!-- Google Ads tag', '<!-- End Google Ads tag -->'),
                               ('<!-- Meta Pixel Code -->', '<!-- End Meta Pixel Code -->'),
                               ('<!-- Microsoft Clarity.', '<!-- End Microsoft Clarity -->')]:
                html = re.sub(re.escape(start) + '.*?' + re.escape(end), '', html, flags=re.S)
            response.set_data(html)
        # Blocks external analytics and any accidental preview form/send request.
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'none'; form-action 'none'; object-src 'none'"
        return response

    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--fonts-css', help='Optional local copy of public production font CSS')
    args = parser.parse_args()
    create_app(fonts_css=args.fonts_css).run(host='127.0.0.1', port=args.port, debug=False)
