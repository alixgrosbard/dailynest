"""Generate the raster logo used by every EMAIL builder.

Gmail does not render SVG in email, and every DailyNest customer is a Gmail
user by construction (signup is Google OAuth). So the email shells point at a
PNG. The web surfaces keep the SVG, which is sharper in a browser.

Renders scripts/logo_png.html (which inlines static/brand/logo-horizontal.svg
verbatim) via headless Chrome, then saves the raster with Pillow.

Output: static/brand/logo-horizontal-336.png -- 336 x 88, the 2x of the
168 x 44 display size the email shells request, with a TRANSPARENT
background (all shells sit on cream #FDF8F3, and transparency survives
dark-mode inversion better than a baked rectangle).

Why not Pillow alone, or cairosvg? Same reason as scripts/build_og_image.py:
the nest icon is a stack of quadratic Bezier paths from logo-horizontal.svg,
and any parallel rasterizer drifts away from the real SVG on the next brand
refresh. Chrome rendering the actual SVG keeps the two in lockstep. cairosvg /
rsvg-convert / inkscape are deliberately not used -- they are not installed on
the build machine and this script must not add a dependency.

Run: python3 scripts/build_logo_png.py
"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "scripts" / "logo_png.html"
OUT = ROOT / "static" / "brand" / "logo-horizontal-336.png"
TMP = Path("/tmp") / "dn_logo_336.png"

WIDTH = 336
HEIGHT = 88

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
        f"--window-size={WIDTH},{HEIGHT}",
        "--force-device-scale-factor=1",
        # Keep the backdrop transparent rather than Chrome's default white.
        "--default-background-color=00000000",
        # The wordmark is Nunito 800 from Google Fonts; give the webfont time
        # to land before the screenshot, or the shot falls back to Helvetica.
        "--virtual-time-budget=6000",
        f"--screenshot={TMP}",
        f"file://{HTML}",
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    if not TMP.exists():
        raise SystemExit("Chrome did not produce a screenshot")

    from PIL import Image
    img = Image.open(TMP)
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    if img.size != (WIDTH, HEIGHT):
        raise SystemExit(f"Expected {WIDTH}x{HEIGHT}, got {img.size}")
    # A fully opaque render means --default-background-color did not take;
    # shipping that would bake a white rectangle onto every cream email shell.
    alpha = img.getchannel("A")
    if alpha.getextrema()[0] == 255:
        raise SystemExit("Render has no transparency -- refusing to write")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, format="PNG", optimize=True)
    print(f"Wrote {OUT} ({img.size[0]}x{img.size[1]}, {img.mode}, "
          f"{OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
