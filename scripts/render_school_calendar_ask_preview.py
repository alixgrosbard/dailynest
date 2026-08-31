"""Render both school-calendar ask variants and the letter line to disk.

Founder-facing preview, no send. Writes three HTML files so a headless
browser can turn them into pictures; nothing here touches a customer row
or an API. Run it, screenshot it, delete the output.

    python3 scripts/render_school_calendar_ask_preview.py /tmp/ask-preview
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar_ask as ask                      # noqa: E402
from email_service import build_school_calendar_ask_email  # noqa: E402


def _letter_page(sentence_html):
    """The ask block sitting where it sits in a 2.0 letter: cream page,
    560px column, directly under the hero."""
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<link href="https://fonts.googleapis.com/css2?'
        'family=Fraunces:ital,wght@0,300;0,400;1,400&'
        'family=Nunito:wght@400;500;600;700;800&display=swap" '
        'rel="stylesheet"></head>'
        '<body style="margin:0;background:#FDF8F3;">'
        '<div style="max-width:560px;margin:0 auto;padding:40px 28px;">'
        '<h1 style="font-family:\'Fraunces\',Georgia,serif;font-weight:300;'
        'font-size:34px;line-height:1.1;color:#1A1A1F;margin:0 0 6px 0;">'
        'Your daily briefing.</h1>'
        '<div style="font-family:Nunito,sans-serif;font-size:14px;'
        'color:#8a8a94;margin:0 0 4px 0;">We read 47 emails. 4 need you.'
        '</div>'
        + sentence_html +
        '<div style="font-family:Nunito,sans-serif;font-size:11px;'
        'font-weight:800;color:#E8726A;letter-spacing:2.4px;'
        'text-transform:uppercase;margin:0 0 8px 0;">Today</div>'
        '<div style="font-family:Nunito,sans-serif;font-size:15px;'
        'color:#1A1A1F;">Soccer practice, 4:00 pm</div>'
        '</div></body></html>'
    )


def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    written = []

    for label, school in (('variant_a_named_school', 'Packer Collegiate'),
                          ('variant_b_generic', '')):
        subject, html, text = build_school_calendar_ask_email(
            'Danielle', school)
        banner = (
            '<div style="background:#FFFFFF;border-bottom:1px solid #E4DCD0;'
            'padding:14px 28px;font-family:Nunito,sans-serif;font-size:13px;'
            'color:#8a8a94;">Subject: <strong style="color:#1A1A1F;">'
            f'{subject}</strong>'
            '<span style="margin-left:18px;">Reply-To: '
            '<strong style="color:#1A1A1F;">hi@dailynest.io</strong></span>'
            '</div>'
        )
        page = html.replace('<body style="margin:0;padding:0;',
                            '<body style="margin:0;padding:0;', 1)
        page = page.replace('<table role="presentation" width="100%"',
                            banner + '<table role="presentation" width="100%"',
                            1)
        path = os.path.join(outdir, '%s.html' % label)
        with open(path, 'w') as fh:
            fh.write(page)
        written.append(path)
        print('subject: %s' % subject)
        print('---- plain text ----\n%s\n' % text)

    # The letter line, rendered by the real renderer helper so the picture
    # is the block a parent would actually see.
    from digest_sender import DigestSender

    class _Fake:
        def get_user_children(self, _uid):
            return [{'name': 'Mila', 'school': 'Packer Collegiate'}]

    sender = DigestSender(None, 'https://dailynest.io', _Fake(), user_id='u')
    sender._cached_school_cal_ask = [ask.ask_sentence('Packer Collegiate')]
    sender._school_cal_ask_claim = ''
    sender._oneshot_path = False
    sender._oneshot_read_only = True
    block = sender._v2_school_calendar_ask({})
    path = os.path.join(outdir, 'letter_line.html')
    with open(path, 'w') as fh:
        fh.write(_letter_page(block))
    written.append(path)
    print('letter line: %s' % ask.ask_sentence('Packer Collegiate'))
    for p in written:
        print('wrote %s' % p)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '/tmp/ask-preview')
