"""Structural guard for the marketing templates.

2026-07-29: a scripted edit to the hero deleted the hero's closing
</section> through an off-by-one. Every section below the hero then
rendered INSIDE the hero's second grid column, so the desktop homepage
was a narrow right-hand strip for as long as it was live. Mobile looked
perfect, because .lp-hero collapses to one column under 900px, which is
why the mobile walkthrough that same day did not catch it.

Nothing in the test suite asserted the page's tags balance, so 7,455
passing tests said nothing was wrong. These do.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

_TEMPLATES = [
    'templates/landing.html',
    'templates/for_parents.html',
    'templates/about.html',
    'templates/faq.html',
    'templates/login.html',
    'templates/home_v4.html',
]

# Void elements never carry a closing tag.
_PAIRED = ('section', 'div', 'main', 'article', 'header', 'footer', 'nav')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def _strip_noise(html):
    """Remove comments, script and style bodies so their contents can't be
    mistaken for markup."""
    html = re.sub(r'<!--.*?-->', '', html, flags=re.S)
    html = re.sub(r'\{#.*?#\}', '', html, flags=re.S)
    html = re.sub(r'<script\b.*?</script>', '', html, flags=re.S | re.I)
    html = re.sub(r'<style\b.*?</style>', '', html, flags=re.S | re.I)
    return html


@pytest.mark.parametrize('rel', _TEMPLATES)
@pytest.mark.parametrize('tag', _PAIRED)
def test_paired_tags_balance(rel, tag):
    html = _strip_noise(_read(rel))
    opens = len(re.findall(r'<%s\b' % tag, html, re.I))
    closes = len(re.findall(r'</%s>' % tag, html, re.I))
    assert opens == closes, (
        '%s: <%s> opened %d times, closed %d. An unclosed container nests '
        'everything after it inside the previous block, which is invisible '
        'on mobile and breaks the desktop layout.'
        % (rel, tag, opens, closes))


def test_landing_hero_closes_before_the_next_section():
    """The specific 2026-07-29 regression: the hero must close before any
    later section opens, or the rest of the page renders inside its grid."""
    html = _strip_noise(_read('templates/landing.html'))
    hero = html.index('<section class="lp-hero">')
    after = html[hero + len('<section class="lp-hero">'):]
    close = after.find('</section>')
    nxt = after.find('<section')
    assert close != -1, 'landing hero section is never closed'
    assert nxt == -1 or close < nxt, (
        'a new <section> opens before the hero closes, so every following '
        'section renders inside .lp-hero (display:grid, two columns)')
