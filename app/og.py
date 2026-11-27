"""GitHub-style OpenGraph cards, rendered server-side as PNG.

The deployments that run this app are Python-only containers (no Node), so
Satori/resvg are not available. Pillow draws the same kind of card GitHub
serves for repositories: a flat white canvas, the name in large type, a muted
description, an app-avatar tile, a row of stats and a full-bleed bar of the
file-type mix.

Everything is cached in memory by a small key so repeated crawler hits on the
same folder do not re-render.
"""

from __future__ import annotations

import io
import os
from collections import Counter
from threading import Lock

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
FONT_PATH = os.path.join(os.path.dirname(__file__), "static", "fonts", "NotoSansTC.ttf")

BG = (255, 255, 255)
INK = (31, 35, 40)
MUTED = (89, 99, 110)
FAINT = (139, 148, 158)
TRACK = (234, 238, 242)
ACCENT = (21, 101, 192)

# GitHub-linguist-ish palette keyed by extension.
_TYPE_COLORS = {
    "ipa": (191, 60, 145),
    "apk": (60, 145, 90),
    "zip": (219, 171, 60),
    "7z": (219, 171, 60),
    "rar": (219, 171, 60),
    "gz": (219, 171, 60),
    "tar": (219, 171, 60),
    "mp4": (130, 80, 223),
    "mov": (130, 80, 223),
    "webm": (130, 80, 223),
    "mkv": (130, 80, 223),
    "mp3": (245, 138, 62),
    "flac": (245, 138, 62),
    "m4a": (245, 138, 62),
    "wav": (245, 138, 62),
    "jpg": (46, 160, 67),
    "jpeg": (46, 160, 67),
    "png": (46, 160, 67),
    "gif": (46, 160, 67),
    "webp": (46, 160, 67),
    "svg": (46, 160, 67),
    "psd": (31, 111, 235),
    "ai": (250, 160, 40),
    "pdf": (209, 58, 58),
    "doc": (47, 94, 199),
    "docx": (47, 94, 199),
    "xls": (33, 115, 70),
    "xlsx": (33, 115, 70),
    "ppt": (199, 83, 45),
    "pptx": (199, 83, 45),
    "txt": (110, 118, 129),
    "md": (110, 118, 129),
    "json": (110, 118, 129),
    "py": (53, 114, 165),
    "js": (240, 219, 79),
    "ts": (49, 120, 198),
    "html": (227, 76, 38),
    "css": (86, 61, 124),
    "exe": (110, 118, 129),
    "dmg": (110, 118, 129),
    "iso": (110, 118, 129),
}
_OTHER = (163, 170, 180)

_FONTS: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    key = (size, bold)
    hit = _FONTS.get(key)
    if hit is not None:
        return hit
    font = ImageFont.truetype(FONT_PATH, size)
    try:
        font.set_variation_by_axes([700 if bold else 400])
    except Exception:
        pass
    _FONTS[key] = font
    return font


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x2E80 <= cp <= 0x9FFF
        or 0x3000 <= cp <= 0x303F
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE30 <= cp <= 0xFE4F
        or 0xFF00 <= cp <= 0xFF60
    )


def _fit(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> str:
    """Trim `text` with an ellipsis until it fits `max_w` pixels."""
    text = " ".join(str(text or "").split())
    if draw.textlength(text, font=font) <= max_w:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ell, font=font) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo] + ell) if lo else ell


def _wrap(draw, text: str, font, max_w: int, max_lines: int = 2) -> list[str]:
    """Word wrap that also breaks inside CJK runs and long unbroken tokens."""
    text = " ".join(str(text or "").split())
    if not text:
        return []
    tokens: list[str] = []
    for chunk in text.split(" "):
        buf = ""
        for ch in chunk:
            if _is_cjk(ch):
                if buf:
                    tokens.append(buf)
                    buf = ""
                tokens.append(ch)
            else:
                buf += ch
        if buf:
            tokens.append(buf)

    pieces: list[str] = []
    for tok in tokens:
        if draw.textlength(tok, font=font) <= max_w:
            pieces.append(tok)
            continue
        cur_piece = ""
        for ch in tok:
            if cur_piece and draw.textlength(cur_piece + ch, font=font) > max_w:
                pieces.append(cur_piece)
                cur_piece = ch
            else:
                cur_piece += ch
        if cur_piece:
            pieces.append(cur_piece)
    tokens = pieces

    lines: list[str] = []
    cur = ""
    for tok in tokens:
        if not cur:
            cand = tok
        elif _is_cjk(cur[-1]) or _is_cjk(tok[0]):
            cand = cur + tok
        else:
            cand = cur + " " + tok
        if cur and draw.textlength(cand, font=font) > max_w:
            lines.append(cur)
            cur = tok
            if len(lines) >= max_lines:
                lines[-1] = _fit(draw, lines[-1] + "…", font, max_w)
                return lines
        else:
            cur = cand
    if cur:
        if len(lines) < max_lines:
            lines.append(cur)
        else:
            lines[-1] = _fit(draw, lines[-1] + "…", font, max_w)
    return lines


def _ext_of(name: str, ext: str = "") -> str:
    e = (ext or "").lower().lstrip(".")
    if e:
        return e
    base = (name or "").lower()
    if "." in base:
        return base.rsplit(".", 1)[1][:8]
    return ""


def size_of(f: dict) -> int:
    return int(f.get("bytes") or f.get("size") or 0)


def human_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return (f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}")
        n /= 1024
    return f"{n:.1f} TB"


def type_segments(files: list[dict], limit: int = 7) -> list[tuple[str, tuple[int, int, int], float]]:
    """Top file types by total bytes, as (label, colour, fraction) for a bar."""
    sizes: Counter[str] = Counter()
    total = 0
    for f in files:
        n = size_of(f)
        if n <= 0:
            continue
        key = _ext_of(f.get("name", ""), f.get("ext", "")) or "other"
        sizes[key] += n
        total += n
    if not total:
        return []
    top = sizes.most_common(limit)
    rest = sum(v for _, v in sizes.most_common()[limit:])
    out = [(k.upper(), _TYPE_COLORS.get(k, _OTHER), v / total) for k, v in top]
    if rest:
        out.append(("OTHER", _OTHER, rest / total))
    return out


def type_count(files: list[dict]) -> int:
    return len({_ext_of(f.get("name", ""), f.get("ext", "")) for f in files})


def type_labels(files: list[dict], limit: int = 6) -> list[str]:
    """The most common file types, as uppercase extension labels."""
    counts: Counter[str] = Counter()
    for f in files:
        ext = _ext_of(f.get("name", ""), f.get("ext", ""))
        if ext:
            counts[ext] += 1
    return [k.upper() for k, _ in counts.most_common(limit)]


def _folder_mark(draw, cx: float, cy: float, s: float, color=(255, 255, 255)) -> None:
    w, h = s, s * 0.74
    left, top = cx - w / 2, cy - h / 2 + s * 0.07
    draw.rounded_rectangle(
        (left, top - h * 0.32, left + w * 0.52, top + h * 0.12),
        radius=int(s * 0.06), fill=color,
    )
    draw.rounded_rectangle(
        (left, top, left + w, top + h), radius=int(s * 0.12), fill=color,
    )


def _avatar(draw, box, badge: str) -> None:
    x0, y0, x1, y1 = box
    size = x1 - x0
    draw.rounded_rectangle(box, radius=int(size * 0.22), fill=ACCENT)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if badge == "folder":
        _folder_mark(draw, cx, cy + 4, size * 0.62)
    else:
        f = _font(int(size * 0.34), bold=True)
        label = _fit(draw, badge, f, size - 24)
        draw.text((cx, cy + 2), label, font=f, fill=(255, 255, 255), anchor="mm")


def _pills(draw, labels: list[str], x: float, y: float, max_w: int) -> int:
    """GitHub-topic-style pills; returns the height used (0 when none fit)."""
    if not labels:
        return 0
    f = _font(24, bold=False)
    h, pad, gap = 46, 20, 12
    cy = y + h / 2
    right = x + max_w
    cx = x
    for label in labels:
        w = draw.textlength(label, font=f) + pad * 2
        if cx + w > right:
            break
        draw.rounded_rectangle((cx, y, cx + w, y + h), radius=h // 2, fill=(221, 244, 255))
        draw.text((cx + w / 2, cy + 1), label, font=f, fill=(9, 105, 218), anchor="mm")
        cx += w + gap
    return h if cx > x else 0


def _types_bar(img: Image.Image, segs, y: int, h: int) -> None:
    """Full-bleed GitHub language bar: square ends, no border."""
    d = ImageDraw.Draw(img)
    d.rectangle((0, y, W, y + h), fill=TRACK)
    if not segs:
        return
    total = sum(s[2] for s in segs) or 1
    x = 0
    for i, (_label, color, frac) in enumerate(segs):
        seg_w = W - x if i == len(segs) - 1 else int(round(W * frac / total))
        if seg_w <= 0:
            continue
        d.rectangle((x, y, x + seg_w, y + h), fill=color)
        x += seg_w


def render(
    title: str,
    description: str = "",
    stats: list[tuple[str, str]] | None = None,
    files: list[dict] | None = None,
    *,
    badge: str = "folder",
    footer: str = "file.chiuhuang.dev",
    pills: list[str] | None = None,
) -> bytes:
    files = list(files or [])
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # App avatar, top right, like a repo's owner avatar.
    _avatar(d, (940, 62, 1118, 240), badge)

    # Name
    x = 80
    max_w = 830
    f_title = _font(74, bold=True)
    lines = _wrap(d, title, f_title, max_w, 2)
    line_h = 84
    if len(lines) > 1:
        f_title = _font(62, bold=True)
        lines = _wrap(d, title, f_title, max_w, 2)
        line_h = 80
    y = 88
    for line in lines:
        d.text((x, y), line, font=f_title, fill=INK)
        y += line_h

    # Description
    if description:
        y += 40
        f_desc = _font(30)
        for line in _wrap(d, description, f_desc, max_w, 2):
            d.text((x, y), line, font=f_desc, fill=MUTED)
            y += 42

    # File-type pills, like a repo's topics.
    labels = list(pills) if pills is not None else type_labels(files)
    if labels:
        y += 34
        used = _pills(d, labels, x, y, max_w)
        if used:
            y += used

    # Stats, GitHub-style: a bold value over a muted label.
    stats = list(stats or [])[:3]
    f_stat = _font(38, bold=True)
    f_label = _font(24)
    sx, sy = 80, 458
    for value, label in stats:
        d.text((sx, sy), _fit(d, value, f_stat, 250), font=f_stat, fill=INK)
        d.text((sx, sy + 54), _fit(d, label, f_label, 250), font=f_label, fill=MUTED)
        sx += 280

    d.text((W - 80, 492), footer, font=_font(21), fill=FAINT, anchor="rm")

    _types_bar(img, type_segments(files), H - 28, 28)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


_CACHE: dict[tuple, bytes] = {}
_CACHE_MAX = 64
_CACHE_LOCK = Lock()


def cached(key: tuple, factory) -> bytes:
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    png = factory()
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = png
    return png
