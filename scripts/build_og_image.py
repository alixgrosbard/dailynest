"""Generate the brand-v2 Open Graph image used by iMessage / Twitter
/ Facebook / Slack link previews. Output: static/og-image-v2.png.

Brand v2 spec (see static/brand/BRAND.md):
  - 1200 x 630, cream `#FDF8F3` background
  - Two-tone wordmark: "Daily" blue (#4A7AE5), "Nest" coral (#E8726A)
  - Headline signature pattern: coral upright + blue italic
  - Body in Fraunces (serif), micro-copy in Nunito
  - No old icon, no cool-white background, no peach/plum
"""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "static" / "og-image-v2.png"

W, H = 1200, 630
BG = (253, 248, 243)         # #FDF8F3 cream
INK = (26, 26, 31)           # #1A1A1F
INK_DIM = (74, 74, 82)       # #4A4A52
INK_MUTE = (138, 138, 148)   # #8A8A94
BLUE = (74, 122, 229)        # #4A7AE5
CORAL = (232, 114, 106)      # #E8726A
LINE = (228, 220, 208)       # #E4DCD0

FRAUNCES = "/tmp/fraunces.ttf"
NUNITO = "/tmp/nunito.ttf"


def main():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # Wordmark — large two-tone "DailyNest" centered ~upper third
    try:
        wordmark_font = ImageFont.truetype(FRAUNCES, 130)
    except Exception:
        wordmark_font = ImageFont.load_default()
    daily = "Daily"
    nest = "Nest"
    daily_w = d.textlength(daily, font=wordmark_font)
    nest_w = d.textlength(nest, font=wordmark_font)
    total_w = daily_w + nest_w
    wordmark_y = 165
    x_start = (W - total_w) / 2
    d.text((x_start, wordmark_y), daily, font=wordmark_font, fill=BLUE)
    d.text((x_start + daily_w, wordmark_y), nest, font=wordmark_font, fill=CORAL)

    # Eyebrow under wordmark — Nunito, uppercase letterspaced, coral
    try:
        eyebrow_font = ImageFont.truetype(NUNITO, 22)
    except Exception:
        eyebrow_font = ImageFont.load_default()
    eyebrow = "EVERY KID EMAIL  ·  ONE DAILY BRIEFING"
    # crude letter-spacing by inserting fine-spaces between chars — Pillow
    # doesn't expose tracking. Skip: just render the eyebrow normally.
    eyebrow_w = d.textlength(eyebrow, font=eyebrow_font)
    d.text(((W - eyebrow_w) / 2, 360), eyebrow, font=eyebrow_font, fill=CORAL)

    # Headline (signature pattern) — coral upright + blue italic.
    # Pillow can't render real italics from a regular font, so we render
    # both halves in Fraunces upright but in different colors. The
    # color contrast carries the signature pattern visually.
    try:
        headline_font = ImageFont.truetype(FRAUNCES, 44)
    except Exception:
        headline_font = ImageFont.load_default()
    headline_left = "Stop forgetting picture day."
    headline_right = "We've got you covered."
    left_w = d.textlength(headline_left, font=headline_font)
    right_w = d.textlength(headline_right, font=headline_font)
    gap = 14
    total_w = left_w + gap + right_w
    headline_y = 430
    x = (W - total_w) / 2
    d.text((x, headline_y), headline_left, font=headline_font, fill=INK)
    d.text((x + left_w + gap, headline_y), headline_right, font=headline_font, fill=BLUE)

    # Footer hairline + URL
    d.rectangle([(0, H - 8), (W, H)], fill=BLUE)
    try:
        url_font = ImageFont.truetype(NUNITO, 20)
    except Exception:
        url_font = ImageFont.load_default()
    url = "dailynest.io"
    url_w = d.textlength(url, font=url_font)
    d.text(((W - url_w) / 2, 540), url, font=url_font, fill=INK_MUTE)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, format="PNG", optimize=True)
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
