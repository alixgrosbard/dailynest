#!/usr/bin/env python3
"""Render the DailyNest Instagram motion draft from clean vector and text layers."""

from __future__ import annotations

import argparse
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


WIDTH = 1080
HEIGHT = 1350
DURATION = 10.0
ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[2]
FONT_DIR = ROOT / "fonts"
OUTPUT_DIR = ROOT / "output"

CREAM = "#FDF8F3"
CREAM_DEEP = "#F8F0E6"
PAPER = "#FFFFFF"
INK = "#1A1A1F"
TEXT_DIM = "#4A4A52"
TEXT_MUTE = "#8A8A94"
LINE = "#E4DCD0"
BLUE = "#4A7AE5"
BLUE_DEEP = "#3565C7"
CORAL = "#E8726A"
CORAL_DEEP = "#D55A53"
SAGE = "#E8EFDF"
SAGE_INK = "#506342"
ROSE = "#F4E1E1"
ROSE_INK = "#8A4848"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / name), size)


FRAUNCES_108 = font("Fraunces-Regular.ttf", 108)
FRAUNCES_ITALIC_108 = font("Fraunces-Italic.ttf", 108)
FRAUNCES_27 = font("Fraunces-Regular.ttf", 27)
FRAUNCES_24 = font("Fraunces-Regular.ttf", 24)
FRAUNCES_17 = font("Fraunces-Regular.ttf", 17)
NUNITO_22 = font("Nunito-Bold.ttf", 22)
NUNITO_19 = font("Nunito-ExtraBold.ttf", 19)
NUNITO_16 = font("Nunito-Bold.ttf", 16)
NUNITO_14 = font("Nunito-ExtraBold.ttf", 14)
NUNITO_13 = font("Nunito-Bold.ttf", 13)
NUNITO_12 = font("Nunito-Bold.ttf", 12)
NUNITO_11 = font("Nunito-ExtraBold.ttf", 11)
NUNITO_10 = font("Nunito-Bold.ttf", 10)
NUNITO_9 = font("Nunito-Bold.ttf", 9)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def phase(t: float, start: float, end: float) -> float:
    return clamp((t - start) / (end - start))


def smooth(value: float) -> float:
    value = clamp(value)
    return value * value * (3.0 - 2.0 * value)


def ease_out(value: float) -> float:
    value = clamp(value)
    return 1.0 - (1.0 - value) ** 3


def lerp(a: float, b: float, value: float) -> float:
    return a + (b - a) * value


def rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    value = hex_color.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def composite_with_opacity(base: Image.Image, layer: Image.Image, opacity: float) -> None:
    if opacity <= 0:
        return
    if opacity < 1:
        alpha = layer.getchannel("A").point(lambda pixel: int(pixel * opacity))
        layer = layer.copy()
        layer.putalpha(alpha)
    base.alpha_composite(layer)


def rounded_shadow(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    blur: int,
    offset: tuple[int, int],
    color: tuple[int, int, int, int],
) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    ox, oy = offset
    draw.rounded_rectangle((x0 + ox, y0 + oy, x1 + ox, y1 + oy), radius=radius, fill=color)
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))


def draw_background() -> Image.Image:
    base = Image.new("RGBA", (WIDTH, HEIGHT), rgba(CREAM))
    glow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse((-220, 260, 480, 980), fill=rgba(CORAL, 28))
    draw.ellipse((690, 620, 1350, 1300), fill=rgba(BLUE, 27))
    base.alpha_composite(glow.filter(ImageFilter.GaussianBlur(90)))
    return base


def draw_headline(base: Image.Image) -> None:
    draw = ImageDraw.Draw(base)
    draw.text((64, 88), "Do nothing.", font=FRAUNCES_108, fill=CORAL, spacing=0)
    draw.text((64, 181), "Miss nothing.", font=FRAUNCES_ITALIC_108, fill=BLUE, spacing=0)
    draw.text((70, 306), "Your kid logistics, already sorted.", font=NUNITO_22, fill=TEXT_DIM)
    label = "FICTIONAL SAMPLE BRIEFING"
    label_box = draw.textbbox((0, 0), label, font=NUNITO_11)
    label_width = label_box[2] - label_box[0]
    total_width = 20 + 11 + label_width
    x = int((WIDTH - total_width) / 2)
    draw.rounded_rectangle((x, 359, x + 20, 361), radius=1, fill=CORAL)
    draw.text((x + 31, 352), label, font=NUNITO_11, fill=TEXT_MUTE)


def draw_chip_card(
    base: Image.Image,
    x: float,
    y: float,
    angle: float,
    scale: float,
    opacity: float,
    category: str,
    copy: str,
    kid: str,
    category_color: str,
    kid_bg: str,
    kid_color: str,
) -> None:
    if opacity <= 0.005:
        return
    card_w, card_h = 340, 88
    card = Image.new("RGBA", (card_w + 50, card_h + 50), (0, 0, 0, 0))
    rounded_shadow(card, (24, 18, 24 + card_w, 18 + card_h), 22, 9, (0, 8), (48, 39, 31, 34))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle((24, 18, 24 + card_w, 18 + card_h), radius=22, fill=rgba(PAPER, 249), outline=rgba(LINE, 230), width=1)
    d.text((46, 32), category.upper(), font=NUNITO_11, fill=category_color)
    d.text((46, 54), copy, font=FRAUNCES_24, fill=INK)
    text_box = d.textbbox((46, 54), copy, font=FRAUNCES_24)
    kid_x = text_box[2] + 10
    kid_box = d.textbbox((0, 0), kid, font=NUNITO_11)
    kid_w = kid_box[2] - kid_box[0] + 20
    d.rounded_rectangle((kid_x, 59, kid_x + kid_w, 80), radius=11, fill=kid_bg)
    d.text((kid_x + 10, 62), kid, font=NUNITO_11, fill=kid_color)
    if scale != 1:
        card = card.resize((max(1, int(card.width * scale)), max(1, int(card.height * scale))), Image.Resampling.LANCZOS)
    if abs(angle) > 0.01:
        card = card.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.alpha_composite(card, (int(x - card.width / 2), int(y - card.height / 2)))
    composite_with_opacity(base, layer, opacity)


CHIPS = [
    ((240, 485), -3, "School", "Health forms due", "Ethan", BLUE_DEEP, SAGE, SAGE_INK, 0.0),
    ((840, 560), 3, "Dance", "Ballet starts", "Lily", "#8A6914", ROSE, ROSE_INK, 0.15),
    ((215, 800), 2, "School", "Pre-K pickup · 11:30", "Lily", BLUE_DEEP, ROSE, ROSE_INK, 0.3),
    ((865, 875), -3, "Sports", "Practice changed · 11", "Ethan", "#2D6A4F", SAGE, SAGE_INK, 0.45),
]


def draw_chips(base: Image.Image, t: float) -> None:
    center = (540.0, 690.0)
    for start, angle, category, copy, kid, cat_color, kid_bg, kid_color, delay in CHIPS:
        local = t - delay
        appear = ease_out(phase(local, 0.4, 1.0))
        collapse = smooth(phase(local, 2.8, 4.0))
        opacity = appear * (1.0 - collapse)
        x = lerp(start[0], center[0], collapse)
        y = lerp(start[1] + 24 * (1 - appear), center[1], collapse)
        scale = lerp(0.96, 1.0, appear) * lerp(1.0, 0.2, collapse)
        rotation = lerp(angle, 0, collapse)
        if 2.45 < local < 4.0:
            draw = ImageDraw.Draw(base)
            trail_opacity = int(95 * math.sin(math.pi * phase(local, 2.45, 4.0)))
            segments = 9
            for segment in range(segments):
                u0 = segment / segments
                u1 = min(1, u0 + 0.045)
                p0 = (lerp(start[0], center[0], u0), lerp(start[1], center[1], u0))
                p1 = (lerp(start[0], center[0], u1), lerp(start[1], center[1], u1))
                draw.line((p0, p1), fill=rgba(CORAL, trail_opacity), width=3)
        draw_chip_card(base, x, y, rotation, scale, opacity, category, copy, kid, cat_color, kid_bg, kid_color)


def draw_logo(canvas: Image.Image, x: int, y: int, width: int) -> None:
    logo_path = REPO / "static" / "brand" / "logo-horizontal-336.png"
    logo = Image.open(logo_path).convert("RGBA")
    height = int(logo.height * width / logo.width)
    logo = logo.resize((width, height), Image.Resampling.LANCZOS)
    canvas.alpha_composite(logo, (x, y))


def draw_digest(phone: Image.Image, reveal: float) -> None:
    digest = Image.new("RGBA", (388, 694), rgba(CREAM))
    d = ImageDraw.Draw(digest)
    draw_logo(digest, 27, 20, 124)
    d.text((27, 68), "This week ahead, Sarah.", font=FRAUNCES_27, fill=CORAL)
    for index, color in enumerate((LINE, CORAL, LINE)):
        d.ellipse((27 + index * 13, 110, 33 + index * 13, 118), fill=color)

    def section_title(y: int, text: str) -> None:
        d.text((27, y), text.upper(), font=NUNITO_11, fill=CORAL)

    def kid_pill(y: int, name: str, lily: bool = False) -> None:
        bg, fg = (ROSE, ROSE_INK) if lily else (SAGE, SAGE_INK)
        box = d.textbbox((0, 0), name, font=NUNITO_11)
        width = box[2] - box[0] + 22
        x = 334 - width
        d.rounded_rectangle((x, y, x + width, y + 22), radius=11, fill=bg)
        d.text((x + 11, y + 3), name, font=NUNITO_11, fill=fg)

    def action_row(y: int) -> None:
        d.text((27, y), "+ Calendar", font=NUNITO_11, fill=BLUE)
        d.text((230, y + 1), "Hide", font=NUNITO_9, fill=TEXT_MUTE)
        d.text((278, y + 1), "See email", font=NUNITO_9, fill=TEXT_MUTE)

    section_title(138, "Today")
    d.text((27, 161), "School health forms due", font=FRAUNCES_17, fill=INK)
    kid_pill(159, "Ethan")
    action_row(186)
    d.line((27, 212, 361, 212), fill=LINE, width=1)

    section_title(228, "Tomorrow")
    d.text((27, 251), "Fall ballet class starts", font=FRAUNCES_17, fill=INK)
    d.text((207, 253), "· 3:15 pm", font=NUNITO_10, fill=TEXT_MUTE)
    kid_pill(249, "Lily", True)
    action_row(278)
    d.line((27, 304, 361, 304), fill=LINE, width=1)

    section_title(320, "Next week")
    d.text((27, 343), "THU, SEP 3", font=NUNITO_11, fill=INK)
    kid_pill(339, "Lily", True)
    d.text((27, 368), "Pre-K Phase Begins", font=FRAUNCES_17, fill=INK)
    d.text((27, 391), "Pick up at 11:30 am", font=NUNITO_10, fill=TEXT_MUTE)
    action_row(413)
    d.line((27, 440, 361, 440), fill=LINE, width=1)

    d.text((27, 457), "SAT, SEP 5", font=NUNITO_11, fill=INK)
    kid_pill(453, "Ethan")
    d.text((27, 482), "Soccer practice", font=FRAUNCES_17, fill=INK)
    d.text((171, 484), "· 11:00 am", font=NUNITO_10, fill=TEXT_MUTE)
    d.text((27, 505), "Time changed, was 9:00 am", font=NUNITO_10, fill=TEXT_MUTE)
    action_row(527)
    d.line((27, 561, 361, 561), fill=LINE, width=1)
    d.text((27, 579), "You're on top of it. Enjoy your day.", font=NUNITO_10, fill=TEXT_MUTE)

    reveal_height = int(digest.height * clamp(reveal))
    if reveal_height > 0:
        visible = digest.crop((0, 0, digest.width, reveal_height))
        clipped = Image.new("RGBA", phone.size, (0, 0, 0, 0))
        clipped.alpha_composite(visible, (16, 118))
        screen_mask = Image.new("L", phone.size, 0)
        ImageDraw.Draw(screen_mask).rounded_rectangle((16, 16, 403, 811), radius=50, fill=255)
        clipped.putalpha(ImageChops.multiply(clipped.getchannel("A"), screen_mask))
        phone.alpha_composite(clipped)


def build_phone(reveal: float) -> Image.Image:
    phone = Image.new("RGBA", (420, 828), (0, 0, 0, 0))
    shadow = Image.new("RGBA", phone.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((10, 10, 410, 818), radius=62, fill=(0, 0, 0, 130))
    phone.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(7)))
    d = ImageDraw.Draw(phone)
    d.rounded_rectangle((0, 0, 419, 827), radius=64, fill="#111114", outline="#050507", width=2)
    d.rounded_rectangle((16, 16, 403, 811), radius=50, fill=CREAM, outline="#D7D0C7", width=1)
    d.rounded_rectangle((144, 27, 276, 63), radius=20, fill="#111114")
    d.text((46, 36), "9:41", font=NUNITO_14, fill=INK)
    for index, height in enumerate((4, 7, 10, 13)):
        x = 316 + index * 5
        d.rounded_rectangle((x, 51 - height, x + 3, 51), radius=1, fill=INK)
    d.arc((341, 38, 359, 54), start=210, end=330, fill=INK, width=2)
    d.arc((345, 43, 355, 52), start=210, end=330, fill=INK, width=2)
    d.ellipse((349, 49, 352, 52), fill=INK)
    d.rounded_rectangle((367, 40, 389, 52), radius=3, outline=INK, width=2)
    d.rectangle((389, 44, 391, 48), fill=INK)
    d.rounded_rectangle((370, 43, 385, 49), radius=1, fill=INK)
    d.text((43, 79), "‹", font=NUNITO_19, fill=BLUE_DEEP)
    d.text((61, 82), "Inbox", font=NUNITO_16, fill=BLUE_DEEP)
    d.line((16, 117, 403, 117), fill=LINE, width=1)
    draw_digest(phone, reveal)
    return phone


def draw_phone(base: Image.Image, t: float) -> None:
    appear = smooth(phase(t, 2.8, 3.9))
    exit_fade = 1.0 - smooth(phase(t, 9.7, 10.0))
    opacity = appear * exit_fade
    if opacity <= 0:
        return
    settle = smooth(phase(t, 7.9, 8.4))
    scale = lerp(0.88, 1.0, appear) * lerp(1.0, 0.96, settle)
    y_shift = lerp(34, 0, appear) + lerp(0, -12, settle)
    reveal = smooth(phase(t, 3.9, 5.8))
    phone = build_phone(reveal)
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sx0, sy0 = 330, int(382 + y_shift)
    sw, sh = int(420 * scale), int(828 * scale)
    rounded_shadow(shadow, (sx0, sy0, sx0 + sw, sy0 + sh), int(64 * scale), 30, (0, 25), (48, 39, 31, 65))
    composite_with_opacity(base, shadow, opacity)
    phone = phone.resize((sw, sh), Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.alpha_composite(phone, (int((WIDTH - sw) / 2), int(382 + y_shift)))
    composite_with_opacity(base, layer, opacity)


def draw_final_lockup(base: Image.Image, t: float) -> None:
    appear = smooth(phase(t, 7.8, 8.4))
    opacity = appear * (1.0 - smooth(phase(t, 9.7, 10.0)))
    if opacity <= 0:
        return
    width, height = 474, 78
    x, y = int((WIDTH - width) / 2), int(1217 + lerp(18, 0, appear))
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    rounded_shadow(layer, (x, y, x + width, y + height), 22, 14, (0, 10), (48, 39, 31, 42))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((x, y, x + width, y + height), radius=22, fill=rgba(PAPER, 248), outline=rgba(LINE), width=1)
    draw_logo(layer, x + 20, y + 16, 184)
    d.line((x + 232, y + 20, x + 232, y + 58), fill=LINE, width=2)
    d.text((x + 258, y + 26), "dailynest.io", font=NUNITO_19, fill=INK)
    composite_with_opacity(base, layer, opacity)


def render_frame(t: float) -> Image.Image:
    base = draw_background()
    draw_chips(base, t)
    draw_phone(base, t)
    draw_final_lockup(base, t)
    draw_headline(base)
    return base.convert("RGB")


def export_stills() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    moments = {
        "frame-opening.png": 1.8,
        "frame-transition.png": 3.55,
        "frame-final-hold.png": 8.8,
    }
    for filename, timestamp in moments.items():
        render_frame(timestamp).save(OUTPUT_DIR / filename, quality=95)


def export_video(fps: int) -> Path:
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise SystemExit(
            "Install imageio-ffmpeg in an isolated environment, then rerun this script."
        ) from exc
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_DIR / "dailynest-do-nothing-miss-nothing.mp4"
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)
    assert process.stdin is not None
    try:
        for index in range(int(DURATION * fps)):
            frame = render_frame(index / fps)
            process.stdin.write(frame.tobytes())
    finally:
        process.stdin.close()
    return_code = process.wait()
    if return_code != 0:
        raise SystemExit(f"ffmpeg failed with exit code {return_code}")
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--frames-only", action="store_true")
    args = parser.parse_args()
    export_stills()
    if not args.frames_only:
        output = export_video(args.fps)
        print(output)


if __name__ == "__main__":
    main()
