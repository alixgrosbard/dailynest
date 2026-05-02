"""Generate the brand-v2 Open Graph image used for iMessage / Twitter
/ Facebook / Slack link previews.

Renders scripts/og_image.html (which inlines the Default logo from
static/brand/logo-horizontal.svg verbatim) via headless Chrome, then
crops to the OG-standard 1200 x 630.

Output: static/og-image-v2.png

Why crop instead of rendering at exactly 1200x630? Chrome headless at
exactly 1200x630 viewport drops absolute-positioned elements past
~y=465 (some viewport-sizing quirk). Rendering at 1200x800 then
cropping to 1200x630 sidesteps that.

Why not Pillow alone? The Default logo's nest icon is a stack of
quadratic Bezier paths from logo-horizontal.svg. Maintaining a
parallel rasterizer for those would drift away from the real SVG
on every brand refresh. Chrome rendering the actual SVG keeps the
two in lockstep.
"""
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "scripts" / "og_image.html"
OUT = ROOT / "static" / "og-image-v2.png"
TMP = Path("/tmp") / "og_oversized.png"

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def main():
    if not Path(CHROME).exists():
        raise SystemExit(f"Chrome not found at {CHROME}")
    if not HTML.exists():
        raise SystemExit(f"HTML source missing: {HTML}")

    cmd = [
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--window-size=1200,800",
        "--force-device-scale-factor=1",
        f"--screenshot={TMP}",
        f"file://{HTML}",
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    if not TMP.exists():
        raise SystemExit("Chrome did not produce a screenshot")

    from PIL import Image
    img = Image.open(TMP)
    cropped = img.crop((0, 0, 1200, 630))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    cropped.save(OUT, format="PNG", optimize=True)
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
