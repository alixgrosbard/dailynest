"""Render 3 demo-briefing phone mockups (PNG) for the /mothers-day funnel.

Follows the locked workflow from MOCKUP_README:
  - Reads the canonical hero_phone_template.html
  - Substitutes content ONLY inside the CONTENT SWAP markers
  - Writes hero_phone.html
  - Runs Chrome headless to render the PNG

Three outputs written to ~/Desktop/dailynest-brand-kit/graphics/:
  briefing_1_demo_mockup.png   (Tuesday May 5)
  briefing_2_demo_mockup.png   (Wednesday May 6)
  briefing_3_demo_mockup.png   (Thursday May 7)

Run:
    python3 scripts/build_demo_briefing_mockups.py
"""
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / 'scripts' / 'hero_phone_template.html'
WORKING = ROOT / 'scripts' / 'hero_phone.html'
OUT = Path.home() / 'Desktop' / 'dailynest-brand-kit' / 'graphics'
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'


# -----------------------------------------------------------------
# Row helpers — keep the row HTML format identical to the template
# (per MOCKUP_README "row format identical" rule).
# -----------------------------------------------------------------

def kid_pill(kid):
    """Pill class names match the existing template's css."""
    cls = (kid or '').strip().lower()
    if cls in ('lily', 'ethan'):
        return f'<span class="pill {cls}">{kid}</span>\n          '
    return f'<span class="pill">{kid}</span>\n          '


def event_row(when_label, kid, body, time_meta=None):
    """An event row uses '+ Add to calendar' as the primary action."""
    pill = kid_pill(kid) if kid else ''
    meta_html = ''
    if time_meta:
        meta_html = f'<br><span style="font-size:11px;color:#8a8a94;font-family:Nunito,sans-serif;font-weight:600;">{time_meta}</span>'
    return f'''      <div class="row">
        <div class="date">{when_label}</div>
        <div class="body">
          {pill}{body}{meta_html}
          <div class="actions">
            <span class="primary">
              <a href="#">+ Add to calendar</a>
              <span class="sep">&middot;</span>
              <a href="#">Who's got it?</a>
            </span>
            <span class="gap"></span>
            <span class="secondary">
              <a href="#">Source email</a>
              <span class="sep">&middot;</span>
              <a href="#">Dismiss</a>
            </span>
          </div>
        </div>
      </div>
'''


def action_row(when_label, kid, body, time_meta=None):
    """An action row uses 'Mark done' as the primary action."""
    pill = kid_pill(kid) if kid else ''
    meta_html = ''
    if time_meta:
        meta_html = f'<br><span style="font-size:11px;color:#8a8a94;font-family:Nunito,sans-serif;font-weight:600;">{time_meta}</span>'
    return f'''      <div class="row">
        <div class="date">{when_label}</div>
        <div class="body">
          {pill}{body}{meta_html}
          <div class="actions">
            <span class="primary">
              <a href="#">Mark done</a>
              <span class="sep">&middot;</span>
              <a href="#">Who's got it?</a>
            </span>
            <span class="gap"></span>
            <span class="secondary">
              <a href="#">Source email</a>
              <span class="sep">&middot;</span>
              <a href="#">Dismiss</a>
            </span>
          </div>
        </div>
      </div>
'''


# -----------------------------------------------------------------
# Briefing content — three days of a typical school week.
# Same family + storyline as demo_funnel.py BRIEFING_CONTENT but
# adapted to the row format the phone template expects.
# -----------------------------------------------------------------

BRIEFINGS = {
    1: {
        'header_html': """      <div class="date-eyebrow">TUESDAY &middot; MAY 5</div>

      <h1 class="hero">
        Three things on the radar today. <em>You're set.</em>
      </h1>

      <p class="narr">Lily has early dismissal at noon. Ethan needs his permission slip signed for Friday's museum trip. Soccer practice is on as scheduled.</p>""",
        'today_rows': (
            event_row('TODAY', 'Lily', 'Early dismissal at 12:00 PM &mdash; parent-teacher conferences.')
            + action_row('TODAY', 'Ethan', 'Sign field-trip permission slip &mdash; due Friday.')
            + event_row('3:30 PM', 'Ethan', 'Soccer practice &middot; Field 4.')
        ),
        'week_rows': (
            event_row('FRI', 'Ethan', 'Field trip &mdash; Natural History Museum.')
            + event_row('FRI', 'Lily', 'Annual checkup, 4:15 PM with Dr. Nguyen.')
            + event_row('SAT', 'Lily', "Birthday party at Maya's, 2-4 PM.")
        ),
        'lookahead_rows': (
            event_row('MON 11', 'Family', 'Picture day &mdash; both kids.')
            + event_row('FRI 22', 'Lily', 'Spring concert, 7 PM.')
        ),
    },
    2: {
        'header_html': """      <div class="date-eyebrow">WEDNESDAY &middot; MAY 6</div>

      <h1 class="hero">
        Soccer's off. <em>The week just got easier.</em>
      </h1>

      <p class="narr">Coach Diane canceled tonight's practice. Spring concert ticket sales opened. Picture day is Friday and Ethan still needs the order form.</p>""",
        'today_rows': (
            action_row('TODAY', 'Ethan', 'Picture day order form &mdash; cash or check, no online option.')
            + event_row('TODAY', 'Ethan', 'Soccer practice canceled &mdash; field conditions.')
            + event_row('TODAY', 'Lily', 'Spring concert tickets on sale &mdash; $8, May 22 at 7 PM.')
        ),
        'week_rows': (
            event_row('FRI', 'Family', "Picture day &mdash; Lily's wearing the green dress.")
            + event_row('FRI', 'Ethan', 'Field trip &mdash; lunch packed, $5 for gift shop.')
            + event_row('FRI', 'Lily', 'Annual checkup, 4:15 PM.')
            + event_row('SAT', 'Lily', "Birthday party at Maya's, 2-4 PM.")
        ),
        'lookahead_rows': (
            event_row('FRI 22', 'Lily', 'Spring concert &middot; 7 PM.')
            + action_row('NEXT WK', 'Lily', 'Snack parent week &mdash; sign-up went out.')
        ),
    },
    3: {
        'header_html': """      <div class="date-eyebrow">THURSDAY &middot; MAY 7</div>

      <h1 class="hero">
        Picture day's tomorrow. <em>You're ahead of it.</em>
      </h1>

      <p class="narr">Order form is due today. Tomorrow's field trip needs a packed lunch and $5 cash. Heads up: you're snack parent next week.</p>""",
        'today_rows': (
            action_row('TODAY', 'Ethan', 'Picture day order form due TODAY &mdash; office closes at 3 PM.')
            + action_row('TODAY', 'Ethan', "Pack lunch for tomorrow's field trip &mdash; school isn't providing one.")
        ),
        'week_rows': (
            event_row('FRI', 'Family', 'Picture day &mdash; combs and clean shirts ready.')
            + event_row('FRI', 'Ethan', 'Field trip &mdash; bus leaves at 9 AM sharp.')
            + event_row('FRI', 'Lily', 'Checkup, 4:15 PM.')
            + event_row('SAT', 'Lily', "Maya's birthday party.")
        ),
        'lookahead_rows': (
            action_row('MON-FRI', 'Lily', 'Snack parent week &mdash; goldfish and grapes are easy wins.')
            + event_row('FRI 22', 'Lily', 'Spring concert &middot; 7 PM.')
        ),
    },
}


# -----------------------------------------------------------------
# Template substitution + render
# -----------------------------------------------------------------

def replace_content_swap(template_html, swap_label, new_inner_html):
    """Replace content between <!-- CONTENT SWAP: <swap_label> ... -->
    and <!-- END CONTENT SWAP: <swap_label> --> markers. Preserves
    the markers themselves (per MOCKUP_README "do not modify anything
    outside the markers" rule)."""
    pattern = re.compile(
        rf'(<!-- CONTENT SWAP: {re.escape(swap_label)}.*?-->)'
        rf'(.*?)'
        rf'(<!-- END CONTENT SWAP: {re.escape(swap_label)} -->)',
        re.DOTALL,
    )
    if not pattern.search(template_html):
        raise RuntimeError(f"Could not find swap markers for '{swap_label}'")
    return pattern.sub(rf'\1\n{new_inner_html}\3', template_html)


def render_briefing(briefing_num):
    if briefing_num not in BRIEFINGS:
        raise ValueError(f'unknown briefing_num: {briefing_num}')
    content = BRIEFINGS[briefing_num]

    # 1. Read the locked template
    src = TEMPLATE.read_text()

    # 2. Swap each content block. Section labels match exactly what's
    # inside the comment markers in the template.
    src = replace_content_swap(src, 'Header section', content['header_html'])
    src = replace_content_swap(src, 'Today section', content['today_rows'])
    src = replace_content_swap(src, 'Coming up this week section', content['week_rows'])
    src = replace_content_swap(src, 'Looking ahead section', content['lookahead_rows'])

    # 3. Write the working hero_phone.html
    WORKING.write_text(src)

    # 4. Render via Chrome headless
    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f'briefing_{briefing_num}_demo_mockup.png'
    args = [
        CHROME, '--headless=new', '--disable-gpu', '--hide-scrollbars',
        '--window-size=900,1100',
        '--force-device-scale-factor=2',
        f'--screenshot={out_path}',
        f'file://{WORKING}?bg=cream',
    ]
    subprocess.run(args, check=True, capture_output=True)
    print(f"  → {out_path}")
    return out_path


def main():
    print("Rendering 3 demo-briefing mockups...")
    for n in (1, 2, 3):
        print(f"Briefing #{n}:")
        render_briefing(n)
    print("\nDone. Three mockups in:")
    print(f"  {OUT}")


if __name__ == '__main__':
    main()
