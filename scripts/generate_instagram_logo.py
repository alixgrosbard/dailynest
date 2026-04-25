"""
Generate a 1080x1080 Instagram profile picture for DailyNest.

Renders the nest icon (exact bezier paths from the brand kit) via cairosvg,
then composites the "DailyNest" wordmark via PIL using the actual Nunito font
file. This avoids any font-substitution / metrics mismatch.
"""

import ctypes.util
import io
from pathlib import Path

# macOS strips DYLD_LIBRARY_PATH from system Python (SIP). Patch find_library
# so cairocffi can locate Homebrew's cairo.
_orig_find_library = ctypes.util.find_library

def _patched_find_library(name):
    if name in ('cairo', 'cairo-2'):
        return '/opt/homebrew/opt/cairo/lib/libcairo.2.dylib'
    return _orig_find_library(name)

ctypes.util.find_library = _patched_find_library

import cairosvg
from PIL import Image, ImageDraw, ImageFont

CANVAS = 1080
BG = (253, 248, 243)        # #FDF8F3 (cream)
BLUE = (74, 122, 229)       # #4A7AE5
CORAL = (232, 114, 106)     # #E8726A

NUNITO_TTF = '/tmp/Nunito-ExtraBold.ttf'
OUT_PNG = Path('/Users/alix.anfang/dailynest/static/instagram-profile.png')
DESKTOP_PNG = Path('/Users/alix.anfang/Desktop/dailynest-instagram-profile.png')


# ====== STEP 1: Render the nest icon via cairosvg ======
# Use a 100×100 viewBox so we can render the nest at any size.
NEST_SVG = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <path d="M6 52 Q8 22 32 14 Q50 8 60 24" fill="none" stroke="#4A7AE5" stroke-width="4.5" stroke-linecap="round"/>
  <path d="M13 52 Q15 30 34 23 Q48 18 55 30" fill="none" stroke="#4A7AE5" stroke-width="3.5" stroke-linecap="round" opacity="0.55"/>
  <path d="M20 50 Q23 38 35 33 Q44 30 49 37" fill="none" stroke="#E8726A" stroke-width="3" stroke-linecap="round"/>
  <path d="M4 52 Q32 66 64 52" fill="none" stroke="#4A7AE5" stroke-width="4.5" stroke-linecap="round"/>
  <ellipse cx="28" cy="46" rx="6" ry="7" fill="#E8726A" opacity="0.85"/>
  <ellipse cx="42" cy="46" rx="6" ry="7" fill="#E8726A" opacity="0.65"/>
</svg>'''

# Render at high resolution so we can find a tight bbox cleanly.
NEST_RENDER = 1600
nest_png_bytes = cairosvg.svg2png(
    bytestring=NEST_SVG.encode('utf-8'),
    output_width=NEST_RENDER, output_height=NEST_RENDER,
)
nest_full = Image.open(io.BytesIO(nest_png_bytes)).convert('RGBA')
# Crop to the actual visible bounds of the nest strokes
nest_bbox = nest_full.getbbox()
nest_cropped = nest_full.crop(nest_bbox)
print(f"Nest cropped to: {nest_cropped.size}")


# ====== STEP 2: Build the canvas and paste the nest centered ======
canvas = Image.new('RGB', (CANVAS, CANVAS), BG)

# Resize nest to a target visual width
TARGET_NEST_W = 540
ratio = TARGET_NEST_W / nest_cropped.size[0]
nest_w = TARGET_NEST_W
nest_h = round(nest_cropped.size[1] * ratio)
nest_resized = nest_cropped.resize((nest_w, nest_h), Image.LANCZOS)

# Position: horizontally centered, top of nest at y ~ 150
nest_x = (CANVAS - nest_w) // 2
nest_y = 150
canvas.paste(nest_resized, (nest_x, nest_y), nest_resized)


# ====== STEP 3: Render "DailyNest" via PIL with actual Nunito font ======
FONT_SIZE = 170
font = ImageFont.truetype(NUNITO_TTF, FONT_SIZE)
# Set variable-font weight to ExtraBold (800)
try:
    font.set_variation_by_name('ExtraBold')
except Exception:
    try:
        font.set_variation_by_axes([800])
    except Exception:
        pass

draw = ImageDraw.Draw(canvas)

# Render "DailyNest" as a single continuous word so glyphs sit exactly as
# the font intends (no gap between "Daily" and "Nest"). Then split the word
# into two colors by masking: everything to the left of the midpoint of the
# "y" / "N" boundary is blue, everything to the right is coral.

text_top = 760

# Center the full word using its actual rendered bbox
full_bbox = draw.textbbox((0, 0), "DailyNest", font=font)
full_w = full_bbox[2] - full_bbox[0]
text_x = (CANVAS - full_w) / 2 - full_bbox[0]

# Find the split point: use the right edge of "Daily" alone as the divider.
daily_bbox = draw.textbbox((text_x, text_top), "Daily", font=font)
split_x = daily_bbox[2]

# Render full word to a transparent RGBA layer (gives us the glyph alpha mask)
text_layer = Image.new('RGBA', (CANVAS, CANVAS), (0, 0, 0, 0))
ImageDraw.Draw(text_layer).text((text_x, text_top), "DailyNest", font=font, fill=(0, 0, 0, 255))
text_alpha = text_layer.split()[3]

# Paste blue on the left half, coral on the right half — using text_alpha
# cropped to each region as the mask. This guarantees zero gap between
# "Daily" and "Nest" because we never render them separately.
def paste_colored_region(color, x0, x1):
    region = Image.new('L', (CANVAS, CANVAS), 0)
    ImageDraw.Draw(region).rectangle([x0, 0, x1, CANVAS], fill=255)
    combined = Image.new('L', (CANVAS, CANVAS), 0)
    combined.paste(text_alpha, (0, 0), region)
    color_fill = Image.new('RGB', (CANVAS, CANVAS), color)
    canvas.paste(color_fill, (0, 0), combined)

paste_colored_region(BLUE, 0, split_x)
paste_colored_region(CORAL, split_x, CANVAS)

print(f"full_w={full_w:.1f}, text_x={text_x:.1f}, split_x={split_x}")


# ====== STEP 4: Save ======
canvas.save(OUT_PNG, 'PNG', optimize=True)
canvas.save(DESKTOP_PNG, 'PNG', optimize=True)
print(f"Wrote {OUT_PNG}")
print(f"Wrote {DESKTOP_PNG}")
