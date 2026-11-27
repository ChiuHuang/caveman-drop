"""GitHub-style OpenGraph cards, rendered server-side as PNG.

The deployments that run this app are Python-only containers (no Node), so
Satori/resvg are not available. Pillow draws the same kind of card: a white
panel on a light background, the folder name as a headline, and a file-list
panel with colour-coded type tiles plus a linguist-style type bar.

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

BG = (232, 237, 244)
CARD = (255, 255, 255)
CARD_EDGE = (211, 220, 231)
PANEL_BG = (248, 250, 252)
PANEL_EDGE = (226, 232, 240)
DIVIDER = (232, 238, 245)
INK = (15, 23, 42)
MUTED = (91, 102, 117)
FAINT = (148, 158, 172)
ACCENT = (21, 101, 192)
SOFT = (232, 240, 254)

# GitHub-linguist-ish palette keyed by the first matching extension.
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

_SHORT_LABEL = {
    "jpeg": "JPG", "jfif": "JPG", "tiff": "TIF", "webp": "WEB",
    "docx": "DOC", "xlsx": "XLS", "pptx": "PPT", "mpeg": "MPG",
}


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


def _tracked(draw, xy, text: str, font, fill: tuple, tracking: float = 2.0) -> float:
    """Draw letter-spaced text; returns its width."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking
    return x - tracking - xy[0]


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
    """Word wrap that also breaks inside CJK runs (which have no spaces)."""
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

    # A single unbroken token (a long filename, a URL) still has to wrap.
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


def type_segments(files: list[dict], limit: int = 7) -> list[tuple[str, tuple[int, int, int], float]]:
    """Top file types by total bytes, as (label, colour, fraction) for a bar."""
    sizes: Counter[str] = Counter()
    total = 0
    for f in files:
        n = int(f.get("bytes") or f.get("size") or 0)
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


def _human(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return (f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}")
        n /= 1024
    return f"{n:.1f} TB"


def _bytes_of(f: dict) -> int:
    return int(f.get("bytes") or f.get("size") or 0)


def _on_color(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    r, g, b = rgb
    return (17, 24, 39) if (0.299 * r + 0.587 * g + 0.114 * b) > 165 else (255, 255, 255)


def _ext_label(name: str, ext: str = "") -> str:
    e = _ext_of(name, ext)
    if not e:
        return "FILE"
    return _SHORT_LABEL.get(e, e)[:4].upper()


# ---------- glyphs ----------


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


def _arrow_up(draw, cx: float, cy: float, width: int = 4, color=(255, 255, 255)) -> None:
    draw.line((cx, cy + 13, cx, cy - 11), fill=color, width=width)
    draw.line((cx - 11, cy - 1, cx, cy - 12, cx + 11, cy - 1), fill=color, width=width, joint="curve")


def _brand_mark(draw, x: int, y: int, size: int, badge: str) -> None:
    draw.rounded_rectangle((x, y, x + size, y + size), radius=int(size * 0.28), fill=ACCENT)
    if badge == "folder":
        _folder_mark(draw, x + size / 2, y + size / 2 + 1, size * 0.6)
    else:
        f = _font(int(size * 0.42), bold=True)
        label = _fit(draw, badge, f, size - 8)
        draw.text((x + size / 2, y + size / 2 + 1), label, font=f, fill=(255, 255, 255), anchor="mm")


def _pill(draw, right_x: int, y: int, text: str) -> int:
    f = _font(18, bold=True)
    h = 34
    tw = draw.textlength(text, font=f)
    w = 30 + 10 + tw + 20
    x0 = right_x - w
    draw.rounded_rectangle((x0, y, right_x, y + h), radius=h // 2, fill=SOFT)
    draw.ellipse((x0 + 15, y + h / 2 - 4, x0 + 23, y + h / 2 + 4), fill=ACCENT)
    draw.text((x0 + 30, y + h / 2 + 1), text, font=f, fill=ACCENT, anchor="lm")
    return w


def _segments_bar(img: Image.Image, segs, x, y, w, h) -> None:
    """Pill-shaped type bar drawn into a strip and masked to rounded ends."""
    ImageDraw.Draw(img).rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=(226, 232, 240))
    if not segs:
        return
    strip = Image.new("RGB", (w, h), (226, 232, 240))
    sd = ImageDraw.Draw(strip)
    cursor = 0
    total = sum(s[2] for s in segs) or 1
    for i, (_label, color, frac) in enumerate(segs):
        seg_w = int(round(w * frac / total))
        if i == len(segs) - 1:
            seg_w = w - cursor
        if seg_w <= 0:
            continue
        sd.rectangle((cursor, 0, cursor + seg_w, h), fill=color)
        cursor += seg_w
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=255)
    img.paste(strip, (x, y), mask)


# ---------- panels ----------

HEADER_H = 44
ROW_H = 45
MORE_H = 30
PANEL_PAD = 8


def _panel_height(n_rows: int, more: bool) -> int:
    return HEADER_H + n_rows * ROW_H + (MORE_H if more else 0) + PANEL_PAD


def _file_row(draw, x0: int, x1: int, y: int, row: tuple) -> None:
    name, size_label, color, label = row
    cy = y + ROW_H / 2
    d = draw
    d.rounded_rectangle((x0 + 26, cy - 17, x0 + 60, cy + 17), radius=9, fill=color)
    f_lab = _font(12, bold=True)
    d.text((x0 + 43, cy + 1), _fit(d, label, f_lab, 30), font=f_lab, fill=_on_color(color), anchor="mm")

    f_size = _font(18)
    size_w = d.textlength(size_label, font=f_size)
    f_name = _font(21)
    name_w = (x1 - 26) - (x0 + 76) - size_w - 24
    d.text((x0 + 76, cy + 1), _fit(d, name, f_name, name_w), font=f_name, fill=INK, anchor="lm")
    d.text((x1 - 26, cy + 1), size_label, font=f_size, fill=MUTED, anchor="rm")


def _file_panel(img, draw, box, files: list[dict], more: int, total_bytes: int, drop: bool = False) -> None:
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=20, fill=PANEL_BG, outline=PANEL_EDGE, width=2)

    f_head = _font(14, bold=True)
    tw = _tracked(draw, (x0 + 26, y0 + 17), "FILES", f_head, FAINT, 2.2)
    draw.text((x0 + 26 + tw + 12, y0 + 15), f"{len(files) + more:,}", font=_font(16, bold=True), fill=MUTED)
    draw.text((x1 - 26, y0 + 15), _human(total_bytes), font=_font(16), fill=MUTED, anchor="ra")

    rows = []
    for f in files:
        e = _ext_of(f.get("name", ""), f.get("ext", ""))
        rows.append((str(f.get("name") or ""), _human(_bytes_of(f)),
                     _TYPE_COLORS.get(e, _OTHER), _ext_label(f.get("name", ""), f.get("ext", ""))))

    for i, row in enumerate(rows):
        _file_row(draw, x0, x1, y0 + HEADER_H + i * ROW_H, row)
        if i:
            sep_y = y0 + HEADER_H + i * ROW_H
            draw.line((x0 + 26, sep_y, x1 - 26, sep_y), fill=DIVIDER, width=1)

    if more:
        draw.text((x0 + 26, y0 + HEADER_H + len(rows) * ROW_H + 10),
                  f"+{more:,} more file{'s' if more != 1 else ''}",
                  font=_font(16, bold=True), fill=ACCENT)
    # A roomy panel with a short list gets a quiet drop affordance.
    used = HEADER_H + len(rows) * ROW_H + (MORE_H if more else 0)
    if drop and (y1 - y0) - used >= 80:
        draw.text(((x0 + x1) / 2, y1 - 34), "Drop files here to add more",
                  font=_font(16), fill=FAINT, anchor="mm")
    # baseline under the header
    draw.line((x0 + 26, y0 + HEADER_H, x1 - 26, y0 + HEADER_H), fill=DIVIDER, width=1)


def _empty_panel(draw, box, hint: str, sub: str, drop: bool) -> None:
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=20, fill=PANEL_BG, outline=PANEL_EDGE, width=2)
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2 - 26
    if drop:
        draw.ellipse((cx - 28, cy - 28, cx + 28, cy + 28), fill=ACCENT)
        _arrow_up(draw, cx, cy + 1)
    else:
        draw.ellipse((cx - 28, cy - 28, cx + 28, cy + 28), fill=SOFT)
        _folder_mark(draw, cx, cy + 1, 30, ACCENT)
    draw.text((cx, cy + 56), _fit(draw, hint, _font(24, bold=True), (x1 - x0) - 60),
              font=_font(24, bold=True), fill=INK, anchor="mm")
    if sub:
        draw.text((cx, cy + 88), _fit(draw, sub, _font(18), (x1 - x0) - 60),
                  font=_font(18), fill=MUTED, anchor="mm")


# ---------- card ----------


def render(
    title: str,
    subtitle: str = "",
    files: list[dict] | None = None,
    *,
    badge: str = "folder",
    pill: str = "",
    brand: str = "CaveMan Drop",
    footer: str = "file.chiuhuang.dev",
    empty_hint: str = "Drop a file, get a link",
    empty_sub: str = "Permanent link the moment it lands",
    drop: bool = True,
) -> bytes:
    files = list(files or [])
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # Card
    d.rounded_rectangle((40, 34, W - 40, H - 36), radius=28, fill=CARD, outline=CARD_EDGE, width=2)

    # Brand row
    _brand_mark(d, 96, 70, 38, badge)
    d.text((148, 90), brand, font=_font(23, bold=True), fill=INK, anchor="lm")
    if pill:
        _pill(d, W - 96, 72, pill)

    # Headline
    tx, ty = 96, 126
    f_title = _font(64, bold=True)
    lines = _wrap(d, title, f_title, 1008, 2)
    line_h = 76
    if len(lines) > 1:
        f_title = _font(56, bold=True)
        lines = _wrap(d, title, f_title, 1008, 2)
        line_h = 68

    # Subtitle
    f_sub = _font(26)
    sub_lines = _wrap(d, subtitle, f_sub, 1008, 2) if subtitle else []
    sub_h = len(sub_lines) * 34

    # Pick how many rows fit, then let the panel fill down to the footer.
    panel_bottom = 510
    title_h = len(lines) * line_h
    top = 126
    y = top + title_h + 14 + sub_h + 26
    visible, more, panel_h = files[:3], 0, max(106, panel_bottom - y)
    if files:
        avail = panel_bottom - y
        for n in range(min(3, len(files)), 0, -1):
            more_n = len(files) - n
            if _panel_height(n, more_n > 0) <= avail:
                visible, more = files[:n], more_n
                break
        else:
            visible = files[:1]
            more = len(files) - 1 if _panel_height(1, True) <= avail else 0
        panel_h = max(_panel_height(len(visible), more > 0), avail)

    y = top
    for line in lines:
        d.text((tx, y), line, font=f_title, fill=INK)
        y += line_h
    y += 14
    for line in sub_lines:
        d.text((tx, y), line, font=f_sub, fill=MUTED)
        y += 34
    y += 26

    if files:
        _file_panel(img, d, (96, y, W - 96, y + panel_h), visible, more,
                    sum(_bytes_of(f) for f in files), drop)
    else:
        _empty_panel(d, (96, y, W - 96, max(y + 176, panel_bottom)), empty_hint, empty_sub, drop)

    # Footer: type bar, legend, domain
    fy = 522
    d.line((96, fy, W - 96, fy), fill=DIVIDER, width=1)
    segs = type_segments(files)
    if len(segs) > 1:
        _segments_bar(img, segs, 96, fy + 12, W - 192, 8)
    if segs:
        lx = 96
        f_leg = _font(15)
        for label, color, frac in segs[:5]:
            if frac < 0.01:
                break
            txt = _fit(d, f"{label} {frac * 100:.0f}%", f_leg, 160)
            if lx + 14 + d.textlength(txt, font=f_leg) > W - 250:
                break
            d.ellipse((lx, fy + 26, lx + 8, fy + 34), fill=color)
            d.text((lx + 14, fy + 30), txt, font=f_leg, fill=MUTED, anchor="lm")
            lx += 14 + d.textlength(txt, font=f_leg) + 20
    d.text((W - 96, fy + 30), footer, font=_font(16), fill=FAINT, anchor="rm")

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
