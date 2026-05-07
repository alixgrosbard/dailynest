"""Render the new Acquisition Sources section with sample data so we
can preview visually before committing. Writes to /tmp and opens it.
"""
import sys, os, re
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web_server import _admin_acquisition_view

# Sample customers — realistic mix to exercise every bucket.
def mk(email, hours_ago, utm_source=None, utm_campaign=None, utm_medium=None,
       promo=None, cohort=None, referer=None, status='trialing', grandfathered=False):
    created = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return {
        'user': {
            'email': email,
            'created_at': created.isoformat(),
            'utm_source': utm_source,
            'utm_medium': utm_medium,
            'utm_campaign': utm_campaign,
            'signup_cohort': cohort,
            'referer_url': referer,
        },
        'billing': {'status': status, 'grandfathered': grandfathered},
        'billing_detail': {'promo_code': promo} if promo else {},
    }

customers = [
    mk('jenny.sedlis@gmail.com', 0.5,  utm_source='meta', utm_medium='cpc', utm_campaign='mothers_day_2026', status='trialing'),
    mk('dlever@gmail.com',        2,    utm_source='meta', utm_medium='cpc', utm_campaign='mothers_day_2026', status='trialing'),
    mk('juliegessin@gmail.com',   3,    utm_source='meta', utm_medium='cpc', utm_campaign='mothers_day_2026', status='active'),
    mk('grace.kim@gmail.com',     5,    utm_source='meta', utm_medium='cpc', utm_campaign='momguilt_v2', status='active'),
    mk('heather.c@gmail.com',     8,    utm_source='meta', utm_medium='cpc', utm_campaign='momguilt_v2', status='trialing'),
    mk('emily.r@gmail.com',       12,   utm_source='meta', utm_medium='cpc', utm_campaign='allschool_v1', status='trialing'),
    mk('naseem.h@yahoo.com',      18,   utm_source='meta', utm_medium='cpc', utm_campaign='allschool_v1', status='trial_expired'),
    mk('aaron.k@gmail.com',       30,   utm_source='google', utm_medium='cpc', utm_campaign='nyc_brand_kw', status='active'),
    mk('rachel.s@gmail.com',      40,   utm_source='google', utm_medium='cpc', utm_campaign='nyc_brand_kw', status='canceled'),
    mk('jordan.k@gmail.com',      48,   promo='DNFRIEND', status='trialing'),
    mk('becky.kd@gmail.com',      60,   promo='DNFRIEND', status='active'),
    mk('jpkafenbaum@gmail.com',   72,   promo='DNFRIEND', status='active'),
    mk('mom.in.brooklyn@gmail.com', 90, promo='MOTHERS_DAY_2026', status='trialing'),
    mk('newuser@yahoo.com',       96,   utm_source='instagram', utm_campaign='launch', status='trialing'),
    mk('twitterfan@gmail.com',    110,  utm_source='twitter', utm_campaign='launch', status='active'),
    mk('referred@gmail.com',      130,  utm_source='referral', utm_campaign='becky', status='active'),
    mk('emailclick@gmail.com',    150,  utm_source='email', utm_campaign='waitlist_launch', status='active'),
    mk('typedurl@gmail.com',      6,    status='trialing'),
    mk('googlesearch@gmail.com',  16,   referer='https://www.google.com/search?q=daily+school+digest', status='trialing'),
    mk('alixgrosbard@gmail.com',  720,  cohort='founder', status='active', grandfathered=True),
    mk('michael.early@gmail.com', 240,  cohort='waitlist_2026_04', status='active'),
    mk('brooke.early@gmail.com',  240,  cohort='waitlist_2026_04', status='canceled'),
]

acquisition = _admin_acquisition_view(customers, 7)

# Pull the template's section + styles standalone.
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates/admin_dashboard.html')) as f:
    src = f.read()

style_match = re.search(r'/\* ============ ACQUISITION SOURCES ============ \*/(.+?)</style>', src, re.DOTALL)
section_match = re.search(r'\{# ============ ACQUISITION SOURCES ============ #\}(.+?)\{# ============ SYSTEM HEALTH ============ #\}', src, re.DOTALL)

styles = style_match.group(1) if style_match else ''
section_template = section_match.group(1) if section_match else ''

# Strip Jinja URL helpers — render as static.
section_template = re.sub(r"href=\"/admin\?key=\{\{ admin_key \}\}&acq_window=([^\"]+?)#acquisition\"", r'href="#"', section_template)

from jinja2 import Template
section_html = Template(section_template).render(acquisition=acquisition, admin_key='preview')

html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>Acquisition Sources preview</title>
<style>
  body {{ margin: 0; padding: 32px; background: #FDF8F3;
         font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
         color: #1A1A1F; }}
  .container {{ max-width: 1100px; margin: 0 auto; }}
  .briefing-card {{ background: #FFFFFF; border: 1px solid #E4DCD0;
                   border-radius: 12px; padding: 22px 24px;
                   box-shadow: 0 1px 2px rgba(0,0,0,0.04); }}
  .briefing-label {{ font-size: 11px; font-weight: 800; color: #4a4a52;
                    text-transform: uppercase; letter-spacing: 1.6px;
                    margin-bottom: 8px; }}
  .preview-banner {{ background: #4A7AE5; color: #FFFFFF;
                    padding: 10px 18px; border-radius: 8px;
                    font-size: 13px; font-weight: 700; margin-bottom: 18px; }}
  .preview-banner em {{ font-style: normal; color: #FFD9D6; }}
  {styles}
</style>
</head><body>
<div class="container">
  <div class="preview-banner">PREVIEW · Acquisition Sources section · sample data — <em>not committed yet</em></div>
  <div class="container">{section_html}</div>
</div>
</body></html>"""

out = '/tmp/admin_acquisition_preview.html'
with open(out, 'w') as f:
    f.write(html)
print(out)
