"""MDUI v2 HTML shell + reusable page components (zh-TW or English).

Every user-facing route renders through :func:`page` so the whole site shares
one Material Design 3 look (MDUI v2 via CDN, auto dark mode). The language is
decided by the browser, not the server: an inline script in ``<head>`` reads
``navigator.languages``, writes the ``lang`` cookie and reloads once when it
differs from what this page was rendered in — see :mod:`app.i18n`. API
clients never see this; they get JSON/text via content negotiation.
"""

from __future__ import annotations

import datetime
import html
import os

from .i18n import EN, ZH, other, t
from .storage import folder_ancestors
from .thumbs import is_image_file

_STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

# Drive listings render this many file rows up front; the rest load lazily
# via /api/drive/list as the user scrolls (see app/static/app.js ListPager).
DRIVE_PAGE_SIZE = 60


def _static_v(name: str) -> str:
    """Cache-busting URL for a static asset: /static/<name>?v=<mtime>.

    Without a version, browsers fall back to heuristic freshness (a % of
    the time since Last-Modified) for responses with no Cache-Control —
    an old app.js can look "fresh" for weeks, so phones kept running the
    pre-fix upload code long after deploys. The mtime changes on every
    edit/deploy, and HTML pages are fetched live, so the new URL misses
    every stale cache entry.
    """
    try:
        v = int(os.stat(os.path.join(_STATIC_DIR, name)).st_mtime)
    except OSError:
        v = 0
    return f"/static/{name}?v={v}"

MDUI_CSS = "https://unpkg.com/mdui@2/mdui.css"
MDUI_JS = "https://unpkg.com/mdui@2/mdui.global.js"
ICON_FONT = "https://fonts.googleapis.com/icon?family=Material+Icons"
# Site default font: Noto Sans (TC glyphs for Chinese, Latin from Noto Sans).
TEXT_FONT = "https://fonts.googleapis.com/css2?family=Noto+Sans:wght@400;500;700&family=Noto+Sans+TC:wght@400;500;700&display=swap"

# Runs inline in <head>, before anything paints, so a Chinese browser never
# sees a flash of English. Reads navigator.languages (any zh variant that
# reads Traditional Chinese comfortably → zh-TW), keeps ?lang= as an override,
# stores the choice in the `lang` cookie the server reads next time (see
# app.i18n.lang_for) and reloads once only when the rendered language differs.
# The sessionStorage guard stops the loop in the (rare) cookieless case.
LANG_SCRIPT = """<script>
(function () {
  var want = "";
  var q = new URLSearchParams(location.search);
  var ov = (q.get("lang") || "").toLowerCase();
  function pick() {
    var langs = navigator.languages || [navigator.language || "en"];
    for (var i = 0; i < langs.length; i++) {
      var l = (langs[i] || "").toLowerCase();
      if (l.indexOf("zh") === 0
          && (l === "zh" || l === "zh-hant" || l.indexOf("zh-tw") === 0
              || l.indexOf("zh-hant") === 0 || l.indexOf("zh-hk") === 0
              || l.indexOf("zh-mo") === 0)) return "zh-TW";
    }
    return "en";
  }
  if (ov) want = ov.indexOf("zh") === 0 ? "zh-TW" : "en";
  else want = pick();
  var cur = document.documentElement.getAttribute("data-lang");
  document.cookie = "lang=" + want + ";path=/;max-age=31536000;SameSite=Lax";
  var guard = "lang-reloaded-" + want;
  if (want !== cur) {
    if (sessionStorage.getItem(guard)) return;
    try { sessionStorage.setItem(guard, "1"); } catch (e) {}
    location.replace(location.href);
  }
})();
</script>"""


def nav_items(lang: str, active: str, authed: bool, solo: bool = False) -> list[tuple[str, str, str, str]]:
    if solo:
        # A private-only host: sign in, drive, sign out. Nothing public.
        if authed:
            return [
                ("home", t(lang, "drive_title"), "/", "folder"),
                ("stats", t(lang, "nav_stats"), "/stats", "analytics"),
            ]
        return []
    items = [
        ("home", t(lang, "nav_home"), "/", "home"),
        ("api", t(lang, "nav_api"), "/api", "api"),
        ("docs", t(lang, "nav_docs"), "/docs", "menu_book"),
    ]
    if authed:
        items.insert(1, ("stats", t(lang, "nav_stats"), "/stats", "analytics"))
    if not authed:
        # Private mode: no public upload entry after login; sign in lives in
        # the app bar, not the drawer.
        items.insert(1, ("upload", t(lang, "nav_upload"), "/upload", "upload"))
    return items


def page_footer(lang: str, extra_qs: str = "") -> str:
    """Bottom-of-page links: the limits, llms.txt and the language switch.

    `extra_qs` keeps the current view (e.g. the open folder) when the reader
    switches language.
    """
    limits = "限制" if lang == ZH else "Limits"
    return (
        '<footer class="pagebar">'
        '<span class="page-links">'
        f'<a href="/docs/limits">{html.escape(limits)}</a>'
        '<a href="/llms.txt">llms.txt</a>'
        f'<a href="?{html.escape(extra_qs)}lang={other(lang)}"'
        f' title="{html.escape(t(lang, "lang_switch_tip"))}">'
        f'{html.escape(t(lang, "lang_zh"))}</a>'
        "</span></footer>"
    )


def auth_button(lang: str, authed: bool) -> str:
    """Sign in / sign out lives in the app bar only, on every page."""
    key, href, title = (
        ("login", "/login", t(lang, "nav_login")) if not authed
        else ("logout", "/logout", t(lang, "nav_logout"))
    )
    return (
        f'<a href="{href}"><mdui-button-icon icon="{key}"'
        f' title="{html.escape(title)}"></mdui-button-icon></a>'
    )


def _site_origin() -> str:
    """Absolute origin for OpenGraph URLs (scrapers need absolute image URLs)."""
    from .config import settings

    return settings.public_base_url or "https://file.chiuhuang.dev"


def page(
    title: str,
    body: str,
    active: str = "home",
    extra_head: str = "",
    authed: bool = False,
    lang: str = EN,
    extra_qs: str = "",
    solo: bool = False,
    description: str = "",
    og_url: str = "",
    og_image: str = "",
    social_title: str = "",
    social_description: str = "",
) -> str:
    nav_html = []
    for key, label, href, icon in nav_items(lang, active, authed, solo):
        cls = "mdui-list-item-active" if key == active else ""
        nav_html.append(
            f'<mdui-list-item href="{href}" class="{cls}" rounded>'
            f"{html.escape(label)}"
            f'<mdui-icon slot="icon" name="{icon}"></mdui-icon>'
            "</mdui-list-item>"
        )
    origin = _site_origin()
    full_title = f"{title} — CaveMan Drop"
    desc = description or t(lang, "tagline")
    image = og_image or origin + "/og.png"
    locale = "zh_TW" if social_description or lang == ZH else "en_US"
    card_title = html.escape(f"{social_title or title} — CaveMan Drop")
    card_desc = html.escape(social_description or desc)
    url_tag = f'<meta property="og:url" content="{html.escape(og_url)}">' if og_url else ""
    meta = f"""<meta name="description" content="{html.escape(desc)}">
<meta name="theme-color" content="#1565c0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#002c6a" media="(prefers-color-scheme: dark)">
<meta property="og:type" content="website">
<meta property="og:site_name" content="CaveMan Drop">
<meta property="og:title" content="{card_title}">
<meta property="og:description" content="{card_desc}">
{url_tag}
<meta property="og:image" content="{html.escape(image)}">
<meta property="og:image:type" content="image/png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{html.escape(title)}">
<meta property="og:locale" content="{locale}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{card_title}">
<meta name="twitter:description" content="{card_desc}">
<meta name="twitter:image" content="{html.escape(image)}">"""
    return f"""<!DOCTYPE html>
<html lang="{html.escape(lang)}" class="mdui-theme-auto" data-lang="{html.escape(lang)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(full_title)}</title>
{meta}
{LANG_SCRIPT}
<link rel="stylesheet" href="{MDUI_CSS}">
<link rel="stylesheet" href="{ICON_FONT}">
<link rel="stylesheet" href="{TEXT_FONT}">
<link rel="stylesheet" href="{_static_v('app.css')}">
<script src="{MDUI_JS}"></script>
{extra_head}
</head>
<body>
<mdui-layout>
  <mdui-top-app-bar>
    <mdui-button-icon id="nav-toggle" icon="menu"></mdui-button-icon>
    <mdui-top-app-bar-title>CaveMan Drop</mdui-top-app-bar-title>
    <div style="flex-grow:1"></div>
    {auth_button(lang, authed)}
    <mdui-button-icon id="theme-toggle" icon="dark_mode"></mdui-button-icon>
  </mdui-top-app-bar>
  <mdui-navigation-drawer id="nav-drawer" close-on-overlay-click>
    <div style="padding:8px">
      <mdui-list>{"".join(nav_html)}</mdui-list>
      <mdui-divider></mdui-divider>
      <div class="nav-foot"><a href="/llms.txt">llms.txt</a></div>
    </div>
  </mdui-navigation-drawer>
  <mdui-layout-main>
    <main class="page" data-droproot>
      {body}
      {page_footer(lang, extra_qs)}
      <div class="drophint" data-drophint hidden>{html.escape(t(lang, "drop_hint"))}</div>
    </main>
  </mdui-layout-main>
</mdui-layout>
<mdui-snackbar id="toast" close-on-outside-click></mdui-snackbar>
<script src="{_static_v('qr.js')}"></script>
<script src="{_static_v('sha256.js')}"></script>
<script src="{_static_v('app.js')}"></script>
</body>
</html>"""


def fmt_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_time(ts: float) -> str:
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def toast(msg: str) -> str:
    return f"<script>window.addEventListener('load',()=>window.toast({msg!r}));</script>"


def limits_note(lang: str) -> str:
    from .config import settings

    return '<p class="muted limits-first">' + html.escape(
        t(
            lang,
            "limits",
            gb=settings.max_file_size // 1024**3,
            mins=settings.bw_window_seconds // 60,
            fgb=settings.bw_folder_hard_bytes // 1024**3,
        )
    ) + "</p>"


def thread_panel(lang: str) -> str:
    """IDM-style upload monitor: overall bar + segment map + 16 thread rows,
    plus the upload queue (pending files run one at a time) with per-file
    and cancel-all controls. Cancelling aborts in-flight chunks and asks
    the server to discard that upload's staged chunk dir."""
    return f"""<div class="tp" data-tp hidden>
      <div data-tp-queue hidden>
        <div class="tp-seglabel muted">{html.escape(t(lang, "tp_queue"))}</div>
        <ul class="tp-queue" data-tp-queue-list></ul>
      </div>
      <div class="tp-top">
        <strong data-tp-pct>0%</strong>
        <span data-tp-speed class="tpspeed"></span>
        <span data-tp-note class="tp-note"></span>
      </div>
      <mdui-linear-progress data-tp-bar></mdui-linear-progress>
      <div class="tp-seglabel muted">{html.escape(t(lang, "tp_chunks", chunks=""))}<span data-tp-segcount></span></div>
      <div class="segbar" data-tp-segs></div>
      <table class="tptable">
        <thead><tr><th>No</th><th>{html.escape(t(lang, "tp_idle"))}</th></tr></thead>
        <tbody data-tp-rows></tbody>
      </table>
      <div class="form-row">
        <mdui-button variant="outlined" data-tp-pause>{html.escape(t(lang, "tp_pause"))}</mdui-button>
        <mdui-button variant="outlined" color="error" data-tp-cancel>{html.escape(t(lang, "tp_cancel"))}</mdui-button>
      </div>
    </div>"""


def endpoint_card(lang: str, method: str, path: str, desc: str, href: str | None = None) -> str:
    link = (
        f'<a href="{html.escape(href)}"><mdui-button variant="text">'
        f'{html.escape(t(lang, "btn_open"))}</mdui-button></a>'
        if href
        else ""
    )
    return (
        '<mdui-card variant="outlined" class="ep-card">'
        f'<div class="ep-method"><span class="ep-verb">{html.escape(method)}</span> '
        f"<code>{html.escape(path)}</code></div>"
        f'<p class="ep-desc">{html.escape(desc)}</p>'
        f'<div class="ep-actions">{link}</div>'
        "</mdui-card>"
    )


def _meta_line(f: dict, lang: str = "en") -> str:
    """`652 B · 2026-09-28 16:58 · free-text description` (no MIME noise)."""
    bits = [fmt_size(f.get("bytes", f.get("size", 0)) if "bytes" in f else f.get("size", 0))]
    bits.append(fmt_time(f.get("ctime", 0)))
    if int(f.get("downloads") or 0) > 0:
        bits.append(t(lang, "dl_count", n=int(f["downloads"])))
    desc = str(f.get("description", "") or "")
    if desc:
        bits.append(desc)
    return " · ".join(html.escape(b) for b in bits if b)


def _row_buttons(lang: str, f: dict, dl: str, pv: str, copy_label: str, copy_target: str | None = None, page_url: str | None = None) -> str:
    # `bytes` is the authoritative byte count. `size` is a legacy KB value in
    # private/share listings — using it here made multi-thread downloads fetch
    # only size/1024 bytes (one tiny chunk) instead of the whole file.
    # With page_url the eye goes to the full preview PAGE; without it, the
    # legacy in-page dialog opens the raw preview URL (pv).
    size = f.get("bytes", f.get("size", 0))
    if page_url:
        eye = (
            f'<a slot="end-icon" href="{html.escape(page_url)}" title="{html.escape(t(lang, "btn_preview"))}">'
            '<mdui-button-icon icon="visibility"></mdui-button-icon></a>'
        )
    else:
        eye = (
            f'<mdui-button-icon slot="end-icon" icon="visibility" data-preview="{html.escape(pv)}"'
            f' data-name="{html.escape(f["name"])}" title="{html.escape(t(lang, "btn_preview"))}"></mdui-button-icon>'
        )
    return (
        eye
        + f'<mdui-button-icon slot="end-icon" icon="download" data-mt-download="{html.escape(dl)}"'
        f' data-name="{html.escape(f["name"])}" data-size="{size}"'
        f' title="{html.escape(t(lang, "btn_download"))}"></mdui-button-icon>'
        f'<mdui-button-icon slot="end-icon" icon="link" data-copy="{html.escape(copy_target or dl)}"'
        f' title="{html.escape(copy_label)}"></mdui-button-icon>'
    )


def _icon_html(f: dict, thumb_url: str | None, preview_url: str, page_url: str | None = None) -> str:
    """Row-leading icon slot: a lazy JPEG thumbnail (click opens the same
    preview as the eye button) for raster images, else the generic file
    icon. The <img> hides itself on error, revealing the icon behind it,
    so corrupt/unsupported images degrade to the old look, not a broken
    picture glyph."""
    if thumb_url and is_image_file(f, f.get("name", "")):
        img = (
            f'<img class="thumb" src="{html.escape(thumb_url)}" alt=""'
            ' loading="lazy" decoding="async" draggable="false"'
            + ('' if page_url else
               f' data-preview="{html.escape(preview_url)}"'
               f' data-name="{html.escape(f["name"])}"')
            + ' onerror="this.hidden=true">'
        )
        if page_url:
            img = f'<a href="{html.escape(page_url)}">{img}</a>'
        return (
            '<span slot="icon" class="thumb-slot">'
            '<mdui-icon name="description"></mdui-icon>'
            + img
            + "</span>"
        )
    return '<mdui-icon slot="icon" name="description"></mdui-icon>'


def _empty_state_html(lang: str, scope: str = "private", parent: str = "", actions: bool = True) -> str:
    """Drive-style empty state: big centered icon, drag-here headline and
    upload actions, instead of a one-line 'no files yet' pill. Private
    actions reuse the drive toolbar handlers; public ones go through the
    delegated [data-empty-upload] handler in app.js."""
    if scope == "private":
        actions = (
            f'<mdui-button icon="cloud_upload" data-drive-upload>{html.escape(t(lang, "btn_upload"))}</mdui-button>'
            f'<mdui-button variant="outlined" icon="drive_folder_upload" data-drive-dir>{html.escape(t(lang, "btn_folder_upload"))}</mdui-button>'
            f'<mdui-button variant="outlined" icon="create_new_folder" data-new-folder data-parent="{html.escape(parent)}">{html.escape(t(lang, "drive_new_folder"))}</mdui-button>'
        )
    else:
        actions = (
            f'<mdui-button icon="cloud_upload" data-empty-upload="file">{html.escape(t(lang, "btn_upload"))}</mdui-button>'
            f'<mdui-button variant="outlined" icon="drive_folder_upload" data-empty-upload="dir">{html.escape(t(lang, "btn_folder_upload"))}</mdui-button>'
        )
    actions_html = f'<div class="empty-actions">{actions}</div>' if actions else ""
    return f"""<div class="empty-state" data-empty-state>
      <mdui-icon class="empty-icon" name="folder_open"></mdui-icon>
      <div class="empty-title">{html.escape(t(lang, "empty_title"))}</div>
      <div class="empty-hint">{html.escape(t(lang, "empty_hint"))}</div>
      {actions_html}
    </div>"""


def file_rows(lang: str, files: list[dict], folder_id: str, base: str, show_delete: bool = False) -> str:
    """Public folder file list: preview + download + copy (one download path).
    `show_delete` (folder creator/admin) adds a scoped delete per row."""
    if not files:
        return _empty_state_html(lang, "public")
    rows = []
    for f in files:
        dl = f.get("download_url") or f"{base}/dl/pub/{folder_id}/{f['id']}"
        preview = f"{dl}?preview=1"
        copy_target = f.get("short_url") or dl
        delete_btn = (
            f'<mdui-button-icon slot="end-icon" icon="delete" '
            f'data-delete="{html.escape(base)}/delpub/{html.escape(f["id"])}?folder={html.escape(folder_id)}" '
            f'data-delete-post="1" data-name="{html.escape(f["name"])}" '
            f'title="{html.escape(t(lang, "btn_delete"))}"></mdui-button-icon>'
            if show_delete else ""
        )
        page_url = f"{base}/preview/pub/{folder_id}/{f['id']}"
        rows.append(
            f'<mdui-list-item data-preview-page="{html.escape(page_url)}">'
            + _icon_html(f, f"{base}/thumb/pub/{folder_id}/{f['id']}", preview, page_url)
            + f'<div><div class="fname">{html.escape(f["name"])}</div>'
            f'<div class="fmeta">{_meta_line(f, lang)}</div></div>'
            + _row_buttons(lang, f, copy_target, preview, t(lang, "btn_copy_link"), page_url=page_url)
            + delete_btn
            + "</mdui-list-item>"
        )
    return f'<mdui-list class="file-list">{"".join(rows)}</mdui-list>'


def _drop_attrs(scope: str, folder_id: str = "", label: str = "") -> str:
    """Marks a card as a drop target: scope + target folder id ("" = uncategorised)."""
    return (
        f'data-dropscope="{html.escape(scope)}" data-dropfolder="{html.escape(folder_id)}"'
        + (f' data-droplabel="{html.escape(label)}"' if label else "")
    )


def private_file_rows(
    lang: str,
    files: list[dict],
    base: str,
    scope: str = "private",
    wrap: bool = True,
) -> str:
    """File list: preview + download + copy + rename + delete, draggable between folders.

    Set `dl` on an entry to override the download path (public files live under
    /dl/pub/<folder>/ or /dl/s/, private ones under /dl/), and `rename_post` to
    `0` / `1` to mark it as a public file for the rename endpoint. `wrap=False`
    returns bare rows so the caller can put them in one list next to folders.
    """
    if not files:
        if not wrap:
            return ""
        return _empty_state_html(lang, scope if scope in ("private", "public") else "private")
    rows = []
    for f in files:
        dl = f.get("dl") or f"{base}/dl/{f['id']}"
        pv = f"{base}/view/{f['id']}" if scope == "private" else f"{dl}?preview=1"
        if scope == "private":
            thumb_url = f"{base}/thumb/{f['id']}"
            page_url = f"{base}/preview/{f['id']}"
        elif scope == "public":
            thumb_url = (
                f"{base}/thumb/pub/{f['folder_id']}/{f['id']}"
                if f.get("folder_id")
                else f"{base}/thumb/single/{f['id']}"
            )
            page_url = (
                f"{base}/preview/pub/{f['folder_id']}/{f['id']}"
                if f.get("folder_id")
                else f"{base}/preview/single/{f['id']}"
            )
        else:
            thumb_url = None
            page_url = None
        del_url = f.get("delete_url") or (base + "/del/" + f["id"])
        post = ' data-delete-post="1"' if f.get("delete_post") else ""
        rename = (
            f'<mdui-button-icon slot="end-icon" icon="edit" data-rename-file="{html.escape(f["id"])}"'
            f' data-name="{html.escape(f["name"])}" data-public="{f.get("rename_post", 0)}"'
            f' data-in-folder="{html.escape(f.get("folder_id", "") or "")}"'
            f' title="{html.escape(t(lang, "btn_rename"))}"></mdui-button-icon>'
        )
        rows.append(
            "<mdui-list-item"
            f' draggable="true" data-move="{html.escape(f["id"])}" data-scope="{html.escape(scope)}"'
            f' data-from="{html.escape(f.get("folder_id", "") or f.get("folder", "") or "")}"'
            f' data-name="{html.escape(f["name"])}"'
            f' data-sort-name="{html.escape(f["name"].lower())}"'
            f' data-sort-size="{int(f.get("bytes", f.get("size", 0)))}"'
            f' data-sort-time="{float(f.get("ctime", 0))}"'
            + (f' data-preview-page="{html.escape(page_url)}"' if page_url else "")
            + ">"
            + _icon_html(f, thumb_url, pv, page_url)
            + f'<div><div class="fname">{html.escape(f["name"])}</div>'
            f'<div class="fmeta">{_meta_line(f, lang)}</div></div>'
            + _row_buttons(
                lang,
                f,
                dl,
                pv,
                t(lang, "btn_copy_link") if f.get("short_url") else t(lang, "btn_direct_link"),
                copy_target=f.get("short_url") or dl,
                page_url=page_url,
            )
            + rename
            + f'<mdui-button-icon slot="end-icon" icon="delete" data-delete="{html.escape(del_url)}"'
            + post
            + f' data-name="{html.escape(f["name"])}"'
            + f' title="{html.escape(t(lang, "btn_delete"))}"></mdui-button-icon>'
            "</mdui-list-item>"
        )
    body = "".join(rows)
    return f'<mdui-list class="file-list">{body}</mdui-list>' if wrap else body


def sort_bar(lang: str, scope: str = "") -> str:
    return f"""<div class="sortbar" data-sortbar data-scope="{html.escape(scope)}" data-dir="desc" data-by="time">
      <span class="muted">{html.escape(t(lang, "sort_by"))}</span>
      <mdui-button variant="filled" data-sort-by="time">{html.escape(t(lang, "sort_time"))}</mdui-button>
      <mdui-button variant="text" data-sort-by="size">{html.escape(t(lang, "sort_size"))}</mdui-button>
      <mdui-button variant="text" data-sort-by="name">{html.escape(t(lang, "sort_name"))}</mdui-button>
      <mdui-button-icon data-sort-dir icon="arrow_downward"></mdui-button-icon>
    </div>"""


def share_file_rows(lang: str, files: list[dict], token: str, base: str) -> str:
    """Shared folder rows: preview + download + copy, no delete."""
    if not files:
        return _empty_state_html(lang, "public", actions=False)
    rows = []
    for f in files:
        dl = f"{base}/dl/sh/{token}/{f['id']}"
        page_url = f"{base}/preview/sh/{token}/{f['id']}"
        rows.append(
            f'<mdui-list-item data-preview-page="{html.escape(page_url)}">'
            + _icon_html(f, f"{base}/thumb/sh/{token}/{f['id']}", f"{dl}?preview=1", page_url)
            + f'<div><div class="fname">{html.escape(f["name"])}</div>'
            f'<div class="fmeta">{_meta_line(f, lang)}</div></div>'
            + _row_buttons(lang, f, dl, f"{dl}?preview=1", t(lang, "btn_copy_link"), page_url=page_url)
            + "</mdui-list-item>"
        )
    return f'<mdui-list class="file-list">{"".join(rows)}</mdui-list>'


def _private_upload_form(lang: str, folder_id: str = "") -> str:
    """The uploader that lives in the Drive toolbar. No card, no visible button:
    the toolbar's Upload button opens the file picker on this input. A second,
    whole-folder picker rides the same form (data-drive-dir in the toolbar)."""
    return f"""
          <form class="drive-upload" action="/api/upload_chunk" method="post"
                data-chunked data-merge="/api/merge_chunks">
            <input type="file" name="file" multiple class="visually-hidden">
            <input type="file" name="dir_files" webkitdirectory class="visually-hidden" aria-hidden="true">
            <input type="hidden" name="folder_id" value="{html.escape(folder_id)}">
            {thread_panel(lang)}
            <div data-upload-result></div>
          </form>"""


def folder_row(
    lang: str,
    fid: str,
    name: str,
    count: int,
    ctime: float,
    base: str,
    shares: dict,
    public: bool = False,
    parent: str = "",
) -> str:
    """A folder, in the same list as the files.

    Sorts with the files (name / time / size) and is a drop target: a file row
    dragged here moves in, files dragged from the desktop upload into it.
    """
    href = base + "/f/" + fid if public else "/?folder=" + fid
    zip_href = (base + "/zip/f/" + fid) if public else ("/zip/" + fid)
    if public:
        btns = (
            f'<a href="{html.escape(href)}">'
            f'<mdui-button-icon icon="open_in_new" title="{html.escape(t(lang, "btn_open"))}"></mdui-button-icon></a>'
            f'<mdui-button-icon icon="archive" title="{html.escape(t(lang, "btn_zip"))}"'
            f' data-zip="{html.escape(zip_href)}"></mdui-button-icon>'
            f'<mdui-button-icon icon="edit" data-rename="{html.escape(fid)}" data-name="{html.escape(name)}"'
            f' data-public="1" title="{html.escape(t(lang, "btn_rename"))}"></mdui-button-icon>'
            f'<mdui-button-icon icon="delete" data-delpubdir="{html.escape(base + "/delpubdir/" + fid)}"'
            f' data-name="{html.escape(name)}" data-count="{count}"'
            f' title="{html.escape(t(lang, "btn_delete"))}"></mdui-button-icon>'
        )
        scope = "public"
    else:
        btns = (
            f'<mdui-button-icon icon="folder_open" data-open="{html.escape(href)}"'
            f' title="{html.escape(t(lang, "btn_open"))}"></mdui-button-icon>'
            f'<mdui-button-icon icon="archive" title="{html.escape(t(lang, "btn_zip"))}"'
            f' data-zip="{html.escape(zip_href)}"></mdui-button-icon>'
            f'<mdui-button-icon icon="link" data-share-create="{html.escape(fid)}" data-mode="view"'
            f' title="{html.escape(t(lang, "share_view_link"))}"></mdui-button-icon>'
            f'<mdui-button-icon icon="edit" data-rename="{html.escape(fid)}" data-name="{html.escape(name)}"'
            f' data-public="0" title="{html.escape(t(lang, "btn_rename"))}"></mdui-button-icon>'
            f'<mdui-button-icon icon="delete" data-delete-dir="{html.escape(base + "/deldir/" + fid)}"'
            f' data-name="{html.escape(name)}" data-count="{count}"'
            f' title="{html.escape(t(lang, "btn_delete"))}"></mdui-button-icon>'
        )
        scope = "private"
    # Private folders: name is a span (single click selects, double-click
    # opens — like Google Drive) and the row itself is draggable onto
    # another folder/crumb to re-parent it. Public folders keep a plain
    # link (they have no nesting and no drag-move).
    if public:
        name_html = f'<a class="fname" href="{html.escape(href)}">{html.escape(name)}</a>'
        drag_attrs = ""
    else:
        name_html = f'<span class="fname">{html.escape(name)}</span>'
        drag_attrs = (
            f' draggable="true" data-movefolder="{html.escape(fid)}"'
            f' data-from="{html.escape(parent)}" data-open="/?folder={html.escape(fid)}"'
        )
    return (
        f'<mdui-list-item class="frow" {_drop_attrs(scope, fid, name)}{drag_attrs}'
        f' data-count="{count}"'
        f' data-sort-name="{html.escape(name.lower())}" data-sort-time="{float(ctime or 0)}"'
        f' data-sort-size="0">'
        '<mdui-icon slot="icon" name="folder"></mdui-icon>'
        f'<div>{name_html}'
        f'<div class="fmeta">{html.escape(t(lang, "drive_items", n=count))}</div></div>'
        f'<span slot="end-icon" class="frow-btns">{btns}</span>'
        "</mdui-list-item>"
    )


def public_folder_row(lang: str, f: dict, base: str) -> str:
    return folder_row(lang, f["id"], f["name"], f["count"], f.get("ctime", 0), base, {}, public=True)


def _drive_head(lang: str, cur: str, cur_name: str, n: int, tools: bool = True, folders: dict | None = None, storage_text: str = "") -> str:
    """Breadcrumb (full ancestor chain for nested folders), list title,
    storage line, and action icons — one header row."""
    root = t(lang, "drive_title")
    crumb = f'<a class="crumb" href="/" {_drop_attrs("private", "", root)}>{html.escape(root)}</a>'
    if cur:
        if folders:
            for anc in folder_ancestors(cur, folders):
                anc_name = (folders.get(anc) or {}).get("name", "") or t(lang, "unnamed_folder")
                crumb += (
                    f'<span class="crumb-sep">/</span>'
                    f'<a class="crumb" href="/?folder={html.escape(anc)}" {_drop_attrs("private", anc, anc_name)}>{html.escape(anc_name)}</a>'
                )
        crumb += (
            f'<span class="crumb-sep">/</span><span class="crumb-now">{html.escape(cur_name)}</span>'
        )
    view_btns = (
        '<div class="form-row view-toggle">'
        f'<mdui-button-icon icon="view_module" data-view-mode="grid" title="{html.escape(t(lang, "view_grid"))}"></mdui-button-icon>'
        f'<mdui-button-icon icon="view_list" data-view-mode="list" title="{html.escape(t(lang, "view_list"))}"></mdui-button-icon>'
        "</div>"
    )
    tool_btns = (
        f'<mdui-button-icon icon="create_new_folder" data-new-folder data-parent="{html.escape(cur)}"'
        f' title="{html.escape(t(lang, "drive_new_folder"))}"></mdui-button-icon>'
        f'<mdui-button-icon icon="cloud_upload" data-drive-upload'
        f' title="{html.escape(t(lang, "btn_upload"))}"></mdui-button-icon>'
        f'<mdui-button-icon icon="drive_folder_upload" data-drive-dir'
        f' title="{html.escape(t(lang, "btn_folder_upload"))}"></mdui-button-icon>'
        f'<a href="/?trash=1" title="{html.escape(t(lang, "trash_h"))}"><mdui-button-icon icon="restore_from_trash"></mdui-button-icon></a>'
    ) if tools else ""
    actions = f'<div class="form-row">{tool_btns}{view_btns}</div>'
    storage_html = f'<div class="fmeta">{html.escape(storage_text)}</div>' if storage_text else ""
    search_html = (
        f'<mdui-text-field class="drive-search" data-drive-search '
        f'placeholder="{html.escape(t(lang, "search_placeholder"))}" '
        f'icon="search" clearable></mdui-text-field>'
    )
    return f"""
          <div class="drive-head">
            <div class="drive-head-l">
              <nav class="crumbs">{crumb}</nav>
              <h2>{html.escape(t(lang, "drive_files_h", n=n, name=cur_name or root))}</h2>
              {storage_html}
            </div>
            {search_html}
            {actions}
          </div>"""


def drive_panel(
    lang: str,
    files: list[dict],
    base: str,
    folders: dict,
    shares: dict,
    current: str = "",
    public: list[dict] | None = None,
    public_folders: list[dict] | None = None,
    solo: bool = False,
) -> str:
    """Admin home: the private drive plus the public area, both as one flat list.

    Folders and files sit in the same list and sort together, the way a file
    manager shows them. Every folder row is a drop target, so a file can be
    dragged into any folder from anywhere, and files dragged from the desktop
    upload straight into the row they land on. `solo=True` drops the public tab
    entirely, for the private-only host.
    """
    public = public or []
    public_folders = public_folders or []
    cur_name = (folders.get(current) or {}).get("name", "") if current else ""
    shown = [f for f in files if (f.get("folder") or "") == (current or "")]
    for f in files:  # POST the delete so the drive stays on the folder it shows
        f["delete_post"] = True
    for f in public:  # public files carry their own download path
        f["bytes"] = f.get("size", 0)
        f["dl"] = (
            f"{base}/dl/pub/{f['folder_id']}/{f['id']}" if f.get("folder_id") else f"{base}/dl/s/{f['id']}"
        )
        f["delete_url"] = f"{base}/delpub/{f['id']}?folder={f.get('folder_id') or ''}"
        f["delete_post"] = True
        f["rename_post"] = 1

    # Nested folders: only direct children of the folder being viewed are
    # listed (their parent chain is the breadcrumb), and a folder's count
    # is its direct items (files + subfolders), like a real drive.
    counts: dict[str, int] = {}
    for f in files:
        if f.get("folder"):
            counts[f["folder"]] = counts.get(f["folder"], 0) + 1
    for m in folders.values():
        p = str((m or {}).get("parent") or "")
        if p:
            counts[p] = counts.get(p, 0) + 1
    child_ids = [
        fid for fid, m in folders.items()
        if str((m or {}).get("parent") or "") == (current or "")
    ]
    folder_rows = [
        folder_row(
            lang, fid, folders[fid].get("name") or t(lang, "unnamed_folder"), counts.get(fid, 0),
            folders[fid].get("ctime", 0), base, shares, parent=current,
        )
        for fid in child_ids
    ]
    prows = "".join(public_folder_row(lang, f, base) for f in public_folders)
    n_pub = len(public)
    storage_text = t(
        lang, "drive_storage",
        size=fmt_size(sum(int(f.get("bytes", 0) or 0) for f in files)),
    )

    def drive_listing(scope: str, folder: str, all_files: list[dict], folder_rows_html: str) -> str:
        """First lazy page of files (folders always fully rendered — they are
        few); the rest loads via /api/drive/list as the user scrolls."""
        if not folder_rows_html and not all_files:
            return _empty_state_html(lang, scope, folder)
        first = all_files[:DRIVE_PAGE_SIZE]
        rows = folder_rows_html + private_file_rows(
            lang, first, base, scope=scope, wrap=False
        )
        sentinel = ""
        if len(all_files) > len(first):
            sentinel = (
                f'<div data-list-sentinel>'
                f'<mdui-button variant="text" data-list-more>{html.escape(t(lang, "load_more"))}</mdui-button>'
                f"</div>"
            )
        return (
            f'<mdui-list class="file-list" data-drive-list data-scope="{html.escape(scope)}"'
            f' data-folder="{html.escape(folder)}" data-offset="{len(first)}"'
            f' data-total="{len(all_files)}" data-q="" data-sort-by="time" data-sort-dir="desc">'
            f"{rows}</mdui-list>{sentinel}"
        )

    drive = f"""
          {_private_upload_form(lang, current)}
          <mdui-card variant="outlined" class="card-pad"
            {_drop_attrs("private", current, cur_name or t(lang, "drive_title"))}>
            {_drive_head(lang, current, cur_name, len(folder_rows) + len(shown), folders=folders, storage_text=storage_text)}
            {sort_bar(lang, "private")}
            {drive_listing("private", current, shown, "".join(folder_rows))}
          </mdui-card>"""
    if solo:
        return f'<div class="drive" data-drive data-solo>{drive}</div>'
    public_tab = f"""
        <div data-tabpanel="public" hidden>
          {public_upload_form(lang=lang)}
          <mdui-card variant="outlined" class="card-pad">
            {_drive_head(lang, "", t(lang, "tab_public_short"), len(public_folders) + n_pub, tools=False)}
            {sort_bar(lang, "public")}
            {drive_listing("public", "", public, prows)}
          </mdui-card>
        </div>"""
    tabs = f"""
        <mdui-tabs value="drive" data-tabs>
          <mdui-tab value="drive">{html.escape(t(lang, "drive_title"))}</mdui-tab>
          <mdui-tab value="public">{html.escape(t(lang, "tab_public", n=n_pub))}</mdui-tab>
        </mdui-tabs>
        <div data-tabpanel="drive">{drive}</div>{public_tab}"""
    return f'<div class="drive" data-drive>{tabs}</div>'


def _upload_row(lang: str, folder: str | None = None) -> str:
    """File row (picker + whole-folder picker) per line; folder id only via drop
    target or the hidden field on a folder page. Neither file input is
    `required`: the JS submit handler uploads whichever input has files, and
    a required-but-empty `file` input makes requestSubmit() fail validation
    outright when the user picked a folder via dir_files instead."""
    field = f'<input type="hidden" name="folder" value="{html.escape(folder or "")}">'
    label = t(lang, "btn_add_folder") if folder else t(lang, "btn_upload")
    return f"""
              <div class="form-row">
                <input type="file" name="file" multiple>
                <input type="file" name="dir_files" webkitdirectory
                       class="visually-hidden" aria-hidden="true">
                <mdui-button type="submit" icon="cloud_upload">{html.escape(label)}</mdui-button>
                <mdui-button variant="outlined" data-dir-pick icon="drive_folder_upload">
                  {html.escape(t(lang, "btn_folder_upload"))}</mdui-button>
              </div>
              {field}
              <div class="upfield">
                <mdui-text-field name="description" label="{html.escape(t(lang, "desc_field"))}"></mdui-text-field>
              </div>"""


def public_upload_form(lang: str, folder_id: str | None = None) -> str:
    """Public upload UI. Folder page: join-only form. Else: upload/create tabs."""
    form = f"""
            {limits_note(lang)}
            <form action="/api/public/chunk" method="post" data-chunked data-merge="/api/public/merge_chunks" data-public="1">
              {_upload_row(lang, folder_id)}
              {thread_panel(lang)}
            </form>
            <div class="form-row">
              <mdui-text-field data-url-input label="{html.escape(t(lang, "url_field"))}"></mdui-text-field>
              <mdui-button variant="outlined" data-url-upload icon="cloud_download">
                {html.escape(t(lang, "btn_from_url"))}</mdui-button>
            </div>
            <div data-upload-result></div>"""
    if folder_id:
        return form
    return f"""
            <mdui-tabs value="up" data-tabs>
              <mdui-tab value="up">{html.escape(t(lang, "tab_upload"))}</mdui-tab>
              <mdui-tab value="mkdir">{html.escape(t(lang, "tab_mkdir"))}</mdui-tab>
            </mdui-tabs>
            <div data-tabpanel="up">
              {form}
            </div>
            <div data-tabpanel="mkdir" hidden>
              <div class="form-row">
                <div class="upfield">
                  <mdui-text-field name="mkdir-name" label="{html.escape(t(lang, "folder_name_field"))}"></mdui-text-field>
                </div>
                <mdui-button data-create-folder icon="create_new_folder">{html.escape(t(lang, "btn_create_folder"))}</mdui-button>
              </div>
              <div data-upload-result></div>
            </div>"""
