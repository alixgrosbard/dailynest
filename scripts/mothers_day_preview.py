"""Render the new /mothers-day page in both states (capture + confirmation)
for visual review. Writes two HTML files to /tmp and opens them.
"""
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jinja2 import Environment, FileSystemLoader

env = Environment(
    loader=FileSystemLoader([
        '/tmp/_md_stub',
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates'),
    ]),
    autoescape=True,
)

# Stub URL helpers + base.html
os.makedirs('/tmp/_md_stub', exist_ok=True)
with open('/tmp/_md_stub/base.html', 'w') as f:
    f.write("""<!DOCTYPE html><html><head>
<title>{% block title %}{% endblock %}</title>
<style>
  :root {
    --cream: #FDF8F3; --paper: #FFFFFF; --ink: #1A1A1F;
    --text-dim: #4A4A52; --text-mute: #8A8A94;
    --line: #E4DCD0; --coral: #E8726A; --blue: #4A7AE5; --blue-deep: #3D66C8;
  }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--cream); }
</style>
</head><body class="{% block container_class %}{% endblock %}">{% block full_width %}{% endblock %}</body></html>""")

env.globals['url_for'] = lambda endpoint, **kw: f'#{endpoint}'
class FakeReq:
    args = {}
env.globals['request'] = FakeReq()

tmpl = env.get_template('mothers_day.html')

# file:// URLs can't fetch /static/ paths, so swap them for the
# absolute production URL when rendering the local preview. The
# template stays relative; this transform is preview-only.
def _absolutize(html):
    return html.replace('src="/static/', 'src="https://dailynest.io/static/')

with open('/tmp/mothers_day_capture.html', 'w') as f:
    f.write(_absolutize(tmpl.render(submitted=False)))

with open('/tmp/mothers_day_confirm.html', 'w') as f:
    f.write(_absolutize(tmpl.render(submitted=True, lead_email='preview@example.com')))

print('/tmp/mothers_day_capture.html')
print('/tmp/mothers_day_confirm.html')
