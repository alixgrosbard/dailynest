"""Size guards for untrusted attachments (images, office zips).

Anyone can email a customer, so a ~500 KB file may declare gigabytes of
decoded pixels or unzipped XML. Check the declared size first, decode second.
"""
import io
import zipfile

# 64M covers a 48-megapixel phone photo with room to spare (8000x8000).
MAX_IMAGE_PIXELS = 64_000_000
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000


def _pillow_image():
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    return Image


def image_too_big(raw):
    """True when the image's declared width*height is over the cap (or Pillow
    calls it a decompression bomb). Reads the header only. An unreadable
    header is not "too big"; callers' own decode handling covers that."""
    try:
        Image = _pillow_image()
    except Exception:
        return False
    try:
        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
        return w * h > MAX_IMAGE_PIXELS
    except Image.DecompressionBombError:
        return True
    except Exception:
        return False


def zip_too_big(raw, label=''):
    """True when an office file (docx/xlsx/pptx are zips) would unzip past
    the caps. Logs once. Not a zip at all is False (parser decides)."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            total = sum(i.file_size for i in infos)
    except Exception:
        return False
    if len(infos) > MAX_ZIP_ENTRIES or total > MAX_ZIP_UNCOMPRESSED_BYTES:
        print('[attachment] skipped %s: unzips to %d bytes in %d entries'
              % (label or 'office file', total, len(infos)))
        return True
    return False


def image_dimensions(raw):
    """`(width, height)` read from the image header only, or None when
    Pillow is missing or the header is unreadable. Never raises."""
    try:
        Image = _pillow_image()
        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
        return int(w), int(h)
    except Exception:
        return None
