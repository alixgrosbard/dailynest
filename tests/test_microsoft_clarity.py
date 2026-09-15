"""Microsoft Clarity tag lives in the shared site head.

Alix pasted the project snippet 2026-09-15. Same posture as the Google Ads
tag and Meta Pixel: every public page that extends templates/base.html.
Admin pages and emailed HTML do not extend that template and stay clean.
"""
import os


ROOT = os.path.join(os.path.dirname(__file__), '..')

CLARITY_PROJECT_ID = 'yih7mdyq9s'
CLARITY_TAG_SRC = f'https://www.clarity.ms/tag/{CLARITY_PROJECT_ID}'


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _body(resp):
    return resp.get_data(as_text=True)


class TestClarityOnPublicPages:
    def test_base_html_loads_clarity_with_the_project_id(self):
        src = _read('templates/base.html')
        assert CLARITY_TAG_SRC in src or (
            'https://www.clarity.ms/tag/"+i' in src
            and f'"{CLARITY_PROJECT_ID}"' in src
        )
        assert 'www.clarity.ms/tag/' in src
        assert CLARITY_PROJECT_ID in src

    def test_landing_and_privacy_carry_the_tag(self, client):
        for path in ('/', '/privacy', '/faq'):
            body = _body(client.get(path))
            assert CLARITY_PROJECT_ID in body, path
            assert 'www.clarity.ms/tag/' in body, path

    def test_privacy_page_names_clarity(self, client):
        body = _body(client.get('/privacy'))
        assert 'Microsoft Clarity' in body

    def test_admin_dashboard_does_not_load_clarity(self):
        src = _read('templates/admin_dashboard.html')
        assert 'clarity.ms' not in src
        assert CLARITY_PROJECT_ID not in src

    def test_email_shell_does_not_load_clarity(self):
        src = _read('templates/emails/base.html')
        assert 'clarity.ms' not in src
        assert CLARITY_PROJECT_ID not in src
