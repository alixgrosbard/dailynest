"""Generate Open Graph images used for iMessage / Twitter / Facebook / Slack
link previews.

Renders scripts/og_image.html (brand default) and scripts/og_image_r2.html
(live homepage share card) via headless Chrome, then crops to the
OG-standard 1200 x 630.

Outputs:
  static/og-image-v2.png   brand tagline ("Every kid email. One daily briefing.")
  static/og-image-r2.png   homepage hero ("All the kid chaos. One daily summary.")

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
TMP = Path("/tmp") / "og_oversized.png"

CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/local/bin/google-chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
)

JOBS = (
    (ROOT / "scripts" / "og_image.html", ROOT / "static" / "og-image-v2.png"),
    (ROOT / "scripts" / "og_image_r2.html", ROOT / "static" / "og-image-r2.png"),
)


def _chrome():
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    found = shutil.which("google-chrome") or shutil.which("chromium")
    if found:
        return found
    raise SystemExit("Chrome/Chromium not found")


def _render(chrome, html, out):
    if not html.exists():
        raise SystemExit(f"HTML source missing: {html}")
    cmd = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-sandbox",
        "--window-size=1200,800",
        "--force-device-scale-factor=1",
        f"--screenshot={TMP}",
        f"file://{html}",
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=90)
    if not TMP.exists():
        raise SystemExit("Chrome did not produce a screenshot")

    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit("Pillow is required to crop the screenshot") from exc
    img = Image.open(TMP)
    cropped = img.crop((0, 0, 1200, 630))
    out.parent.mkdir(parents=True, exist_ok=True)
    cropped.save(out, format="PNG", optimize=True)
    print(f"Wrote {out} ({out.stat().st_size} bytes)")


def main():
    chrome = _chrome()
    # Homepage share card first: that's the one that must match live copy.
    # Brand v2 is only rebuilt when its HTML source is the target; pass
    # --all to refresh both.
    import sys
    if "--all" in sys.argv:
        jobs = JOBS
    else:
        jobs = (JOBS[1],)
    for html, out in jobs:
        _render(chrome, html, out)


if __name__ == "__main__":
    main()
