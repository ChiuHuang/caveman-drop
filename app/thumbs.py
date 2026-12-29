"""Image thumbnails: small JPEG previews generated once per blob.

File ids are the sha256 of the content, so a cache entry named by file_id
can never go stale — the same bytes always yield the same thumbnail, and
the result is safe to serve with immutable Cache-Control (for public
files; private thumbs still require auth per request).

Generation is lazy: the first hit renders with Pillow and atomically
renames into ``settings.thumb_dir``; later hits are a plain file serve.
Anything Pillow cannot decode (corrupt files, exotic formats, absurd
pixel counts) returns None and the caller falls back to a 404, which the
UI handles by swapping the <img> for the generic file icon.
"""

from __future__ import annotations

import os
import re
import threading

from PIL import Image, ImageOps

from .config import settings

# Extensions the UI offers a thumbnail for. SVG is deliberately absent:
# Pillow cannot rasterise it, and browsers render it fine at full size.
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".psd"}

# Raster formats browsers cannot render inline (Chrome/Firefox download
# them even with Content-Disposition: inline). Previews of these serve
# the Pillow composite JPEG instead of the original bytes.
PREVIEW_CONVERT_EXTS = {".psd", ".tif", ".tiff"}

_MAX_PIXELS = 40_000_000  # skip decode bombs instead of eating the RAM
Image.MAX_IMAGE_PIXELS = _MAX_PIXELS

_lock = threading.Lock()
_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]")


def thumbnail_path(file_id: str, src: str, width: int | None = None) -> str | None:
    """Path of the cached JPEG thumbnail for the blob at ``src``, rendered
    on first use. None when ``src`` is not a decodable/safe image."""
    if not file_id or not src or not os.path.exists(src):
        return None
    width = width or settings.thumb_width or 480
    safe_id = _SAFE_ID.sub("_", file_id)
    dest = os.path.join(settings.thumb_dir, f"{safe_id}-{width}.jpg")
    if os.path.exists(dest):
        return dest
    with _lock:
        if os.path.exists(dest):
            return dest
        tmp = f"{dest}.tmp{os.getpid()}"
        try:
            with Image.open(src) as im:
                if im.width * im.height > _MAX_PIXELS:
                    return None
                im = ImageOps.exif_transpose(im)
                im.thumbnail((width, width))
                if im.mode == "P":
                    im = im.convert("RGBA" if "transparency" in im.info else "RGB")
                if im.mode in ("RGBA", "LA"):
                    rgba = im.convert("RGBA")
                    base = Image.new("RGB", rgba.size, (255, 255, 255))
                    base.paste(rgba, mask=rgba.split()[-1])
                    im = base
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                os.makedirs(settings.thumb_dir, exist_ok=True)
                im.save(tmp, "JPEG", quality=80)
            os.replace(tmp, dest)
        except Exception:
            # Unidentified formats, truncated files, bombs: no thumbnail.
            # The preview button still serves the original bytes.
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return None
    return dest if os.path.exists(dest) else None


def preview_jpeg_path(file_id: str, src: str, fname: str = "") -> str | None:
    """Larger JPEG composite for inline previews of PSD/TIFF files (see
    PREVIEW_CONVERT_EXTS), cached next to the thumbnails at preview width.
    None for other formats or when Pillow cannot decode the file — the
    caller then serves the original bytes exactly as before."""
    ext = os.path.splitext(fname or src or "")[1].lower()
    if ext not in PREVIEW_CONVERT_EXTS:
        return None
    return thumbnail_path(file_id, src, width=settings.preview_width or 1600)


def is_image_file(meta: dict, name: str = "") -> bool:
    """True when a listing entry looks like a raster image we can thumb."""
    ext = str(meta.get("ext") or "").lower()
    if not ext and "." in (name or ""):
        ext = "." + name.rsplit(".", 1)[-1].lower()
    if ext in IMAGE_EXTS:
        return True
    ctype = str(meta.get("content_type") or "").lower()
    return ctype.startswith("image/") and ctype != "image/svg+xml"
