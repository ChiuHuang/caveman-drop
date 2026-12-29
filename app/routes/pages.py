"""Human page routes: /, /login, /logout, /upload, /f/{folder_id}.

Browsers get the MDUI UI (Traditional Chinese); scripts/agents keep the
original plain-text output. After login the site switches to private mode —
no public upload affordances are shown.
"""

from __future__ import annotations

import hmac
import html
import os

from typing import Optional

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from ..config import settings
from ..negotiation import wants_html
from ..storage import (
    download_analytics,
    get_private_folders,
    get_shares,
    list_trash,
    private_files,
    public_files,
    public_folder_dir,
    public_folder_files,
    public_folder_list,
    public_folder_meta,
    public_folder_name,
    set_public_folder_download_limit,
    short_code,
)
from ..i18n import lang_for, t
from ..ui import drive_panel, file_rows, fmt_size, page, public_upload_form
from ..auth import authed, login_throttled, note_login_failure, note_login_success
from ..urls import base_url, private_only
from .public_api import _folder_gate

router = APIRouter()


def _trash_html(request: Request) -> str:
    """Trash bin (signed-in only): trashed private folders/files with
    restore / purge / empty-trash actions (handled in app.js)."""
    lang = lang_for(request)
    top_folders, files = list_trash()
    all_folders = get_private_folders(include_trashed=True)
    rows = []
    for fid in top_folders:
        m = all_folders.get(fid) or {}
        name = m.get("name") or t(lang, "unnamed_folder")
        rows.append(
            "<mdui-list-item>"
            '<mdui-icon slot="icon" name="folder"></mdui-icon>'
            f'<div><div class="fname">{html.escape(name)}</div></div>'
            '<span slot="end-icon">'
            f'<mdui-button variant="text" data-trash-restore data-folder="{html.escape(fid)}">{html.escape(t(lang, "trash_restore"))}</mdui-button>'
            f'<mdui-button variant="text" color="error" data-trash-purge data-folder="{html.escape(fid)}">{html.escape(t(lang, "trash_purge"))}</mdui-button>'
            "</span></mdui-list-item>"
        )
    for f in files:
        rows.append(
            "<mdui-list-item>"
            '<mdui-icon slot="icon" name="description"></mdui-icon>'
            f'<div><div class="fname">{html.escape(f["name"])}</div>'
            f'<div class="fmeta">{html.escape(fmt_size(f.get("bytes", f.get("size", 0)) if "bytes" in f else f.get("size", 0)))}</div></div>'
            '<span slot="end-icon">'
            f'<mdui-button variant="text" data-trash-restore data-file="{html.escape(f["id"])}">{html.escape(t(lang, "trash_restore"))}</mdui-button>'
            f'<mdui-button variant="text" color="error" data-trash-purge data-file="{html.escape(f["id"])}">{html.escape(t(lang, "trash_purge"))}</mdui-button>'
            "</span></mdui-list-item>"
        )
    listing = (
        f'<mdui-list class="file-list">{"".join(rows)}</mdui-list>'
        if rows
        else f'<p class="muted">{html.escape(t(lang, "trash_empty_bin"))}</p>'
    )
    empty_btn = (
        f'<mdui-button variant="outlined" color="error" data-trash-empty>{html.escape(t(lang, "trash_empty_btn"))}</mdui-button>'
        if rows else ""
    )
    return page(
        t(lang, "trash_h"),
        f"""
        <div class="stack">
          <mdui-card variant="outlined" class="card-pad">
            <div class="form-row">
              <a href="/"><mdui-button variant="text" icon="arrow_back">{html.escape(t(lang, "trash_back"))}</mdui-button></a>
              <h2>{html.escape(t(lang, "trash_h"))}</h2>
              {empty_btn}
            </div>
            {listing}
          </mdui-card>
        </div>""",
        active="home",
        authed=True,
        lang=lang,
        solo=private_only(request),
    )


def _dashboard_html(request: Request, is_signed_in: bool) -> str:
    base = base_url(request)
    lang = lang_for(request)
    if is_signed_in:
        if (request.query_params.get("trash") or "") == "1":
            return _trash_html(request)
        folders = get_private_folders()
        current = (request.query_params.get("folder") or "").strip()
        if current not in folders:
            current = ""
        # A private-only host shows the drive on its own: no tabs, no public UI.
        solo = private_only(request)
        return page(
            t(lang, "drive_title"),
            f"""
        <div class="stack">
          {drive_panel(
            lang, private_files(), base, folders, get_shares(), current,
            None if solo else public_files(),
            None if solo else public_folder_list(t(lang, "unnamed_folder")),
            solo=solo,
          )}
        </div>""",
            active="home",
            authed=True,
            lang=lang,
            extra_qs=f"folder={current}&" if current else "",
            solo=solo,
        )
    if private_only(request):
        # `/` is the login page here: nothing public on this host.
        return _login_html(request)
    return page(
        t(lang, "nav_home"),
        f"""
        <mdui-card variant="filled" class="card-pad hero">
          <h1>CaveMan Drop</h1>
          <p>{html.escape(t(lang, "tagline"))}</p>
          <div class="form-row">
            <a href="/docs"><mdui-button variant="text">{html.escape(t(lang, "home_docs"))}</mdui-button></a>
            <a href="/login"><mdui-button variant="outlined">{html.escape(t(lang, "home_login"))}</mdui-button></a>
          </div>
        </mdui-card>
        <div class="stack">
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "public_upload_h"))}</h2>
            {public_upload_form(lang)}
          </mdui-card>
        </div>""",
        active="home",
        authed=False,
        lang=lang,
        og_url=f"{base}/",
        social_title="丟檔案，拿連結。",
        social_description="免註冊、免安裝，上傳後立刻取得永久連結。",
        og_image=f"{base}/og.png",
    )


def _index_text(request: Request, authed: bool) -> str:
    base = base_url(request)
    files = private_files() if authed else []
    lines = [
        "CaveMan Drop",
        "Text-only public file sharing and API server.",
        "",
        "Authentication:",
        f"  authenticated: {'yes' if authed else 'no'}",
        f"  login: POST {base}/login with form field password",
        f"  logout: GET {base}/logout",
        "",
        "Public API:",
        f"  POST {base}/api/public/folder",
        "    Create a public folder and receive its URLs.",
        f"  POST {base}/api/public/upload",
        "    Upload a file. Send multipart/form-data field 'file'. Optional form field 'folder' is an existing folder_id, or free text to name a new folder.",
        f"  GET {base}/api/public/folder/<folder_id>",
        "    Return folder metadata, files, and download URLs.",
        f"  GET {base}/api/public/file/<folder_id>/<file_id>",
        "    Return one file's metadata and URL.",
        f"  GET {base}/dl/pub/<folder_id>/<file_id>",
        "    Download a public file.",
        f"  GET {base}/upload",
        "    Text description of the public upload API.",
        f"  GET {base}/f/<folder_id>",
        "    Text description and file listing for a public folder.",
        "",
        "Private API:",
        f"  GET {base}/api/files",
        "  POST /api/upload_chunk",
        "  POST /api/merge_chunks",
        "  GET /dl/<file_id>",
        "  GET /view/<file_id>",
        "  GET /del/<file_id>",
        "  These private endpoints require the existing authentication rules.",
        "",
        "Public limits:",
        f"  maximum file size: {settings.max_file_size // 1024**3} GB (public; private uncapped)",
        f"  upload rate: {settings.rate_limit_max_uploads} attempts per IP per {settings.rate_limit_window // 3600} hour",
        "  CORS: enabled for public API requests",
        "",
        f"AI/API documentation: {base}/llms.txt",
    ]
    if authed:
        lines += ["", f"Private files currently visible: {len(files)}"]
    return "\n".join(lines)


@router.get("/")
async def index(request: Request):
    signed_in = authed(request)
    if wants_html(request):
        return HTMLResponse(_dashboard_html(request, signed_in))
    return PlainTextResponse(_index_text(request, signed_in))


def _login_html(request: Request, error: str = "") -> str:
    lang = lang_for(request)
    err = (
        f'<mdui-card variant="filled" class="card-pad"><p>{html.escape(error)}</p></mdui-card>'
        if error
        else ""
    )
    return page(
        t(lang, "nav_login"),
        f"""{err}
        <mdui-card variant="outlined" class="card-pad">
          <h2>{html.escape(t(lang, "login_h"))}</h2>
          <p>{html.escape(t(lang, "login_p"))}</p>
          <form action="/login" method="post">
            <div class="form-row">
              <mdui-text-field type="password" name="password" label="{html.escape(t(lang, "login_pw"))}" required></mdui-text-field>
              <mdui-button type="submit">{html.escape(t(lang, "login_btn"))}</mdui-button>
            </div>
          </form>
        </mdui-card>""",
        active="login",
        lang=lang,
        solo=private_only(request),
    )


@router.get("/login")
async def login_get(request: Request):
    if authed(request):
        # ?auth=<PASSWORD> works too; set the cookie and drop the secret from the URL
        request.session["auth"] = True
        if wants_html(request):
            return RedirectResponse("/", status_code=303)
        return PlainTextResponse("Already authenticated. Use GET / for the server description.")
    if wants_html(request):
        return HTMLResponse(_login_html(request))
    return PlainTextResponse(
        "CaveMan Drop login\n\n"
        "This server is text/API only.\n"
        "Authenticate by POSTing a form field named 'password' to /login."
    )


@router.post("/login")
async def login_post(request: Request, password: str = Form(...)):
    lang = lang_for(request)
    # Same per-IP failure budget as ?auth= (see app/auth.py): the form door
    # must not be brute-forceable just because the query door is throttled.
    if login_throttled(request):
        if wants_html(request):
            return HTMLResponse(_login_html(request, t(lang, "login_throttled")), status_code=429)
        return PlainTextResponse("Too many failed login attempts, try again later.", status_code=429)
    if hmac.compare_digest(password, settings.password):
        note_login_success(request)
        request.session["auth"] = True
        if wants_html(request):
            return RedirectResponse("/", status_code=303)
        return PlainTextResponse("Login successful. GET / for the server description.")
    note_login_failure(request)
    if wants_html(request):
        return HTMLResponse(_login_html(request, t(lang, "login_err")), status_code=401)
    return PlainTextResponse("Wrong password.", status_code=401)


def _stats_html(request: Request) -> str:
    lang = lang_for(request)
    base = base_url(request)
    data = download_analytics()
    pol, tot = data["policy"], data["totals"]
    max_count = pol["max_downloads_per_file"]
    def _badge(f) -> str:
        eff = f.get("download_limit", max_count)
        if f["exempt"]:
            return t(lang, "stats_exempt")
        if eff > 0 and f["downloads"] >= eff:
            return t(lang, "stats_at_limit")
        return t(lang, "stats_ok")

    rows = []
    for f in data["top_files"]:
        eff = f.get("download_limit", max_count)
        pct = ""
        if eff > 0 and not f["exempt"]:
            pct = f' · {min(100, round(100 * f["downloads"] / eff))}%'
        folder = f'<a href="{base}/f/{html.escape(f["folder_id"])}">{html.escape(f["folder_name"] or f["folder_id"][:8])}</a>' if f["folder_id"] else "(single)"
        rows.append(
            "<mdui-list-item>"
            '<mdui-icon slot="icon" name="description"></mdui-icon>'
            f'<div><div class="fname">{html.escape(f["name"])}</div>'
            f'<div class="fmeta">{html.escape(fmt_size(f["size"]))} · '
            f'{html.escape(t(lang, "dl_count", n=f["downloads"]))}{pct} · '
            f'{html.escape(fmt_size(f.get("bandwidth", 0)))}'
            + (f' · {html.escape(t(lang, "stats_streams"))}: {f["streams"]}' if f.get("streams") else "")
            + f' · {folder}</div></div>'
            f'<span slot="end-icon">{html.escape(_badge(f))}</span>'
            "</mdui-list-item>"
        )
    top_html = (
        f'<mdui-list class="file-list">{"".join(rows)}</mdui-list>'
        if rows
        else f'<p>{html.escape(t(lang, "empty_folder"))}</p>'
    )
    def _limit_text(raw) -> str:
        if raw is None:
            return t(lang, "stats_dl_global", n=max_count or "∞")
        if raw == 0:
            return t(lang, "stats_dl_unlimited_val")
        return str(raw)

    folder_row_list = []
    for g in data["folders"]:
        raw = g.get("download_limit")
        controls = ""
        if g.get("folder_id"):
            fid = html.escape(g["folder_id"])
            controls = (
                f'<form slot="end-icon" class="dl-limit-form" method="post" action="/stats/folder-limit">'
                f'<input type="hidden" name="folder_id" value="{fid}">'
                f'<input type="number" name="download_limit" min="0" step="1" inputmode="numeric" '
                f'placeholder="{html.escape(_limit_text(raw))}" '
                f'value="{"" if raw is None else html.escape(str(raw))}" '
                f'aria-label="{html.escape(t(lang, "stats_dl_limit"))}" '
                f'title="{html.escape(t(lang, "stats_dl_limit"))}">'
                f'<button type="submit" name="preset" value="set">{html.escape(t(lang, "stats_dl_set"))}</button>'
                f'<button type="submit" name="preset" value="unlimited">{html.escape(t(lang, "stats_dl_unlimited"))}</button>'
                f'<button type="submit" name="preset" value="default">{html.escape(t(lang, "stats_dl_default"))}</button>'
                f"</form>"
            )
        folder_row_list.append(
            "<mdui-list-item>"
            '<mdui-icon slot="icon" name="folder"></mdui-icon>'
            f'<div><div class="fname">{html.escape(g["name"])}</div>'
            f'<div class="fmeta">{g["files"]} · {html.escape(t(lang, "dl_count", n=g["downloads"]))} · {html.escape(fmt_size(g.get("bandwidth", 0)))} · {html.escape(fmt_size(g["bytes"]))} · {html.escape(t(lang, "stats_dl_limit"))}: {html.escape(_limit_text(raw))}</div></div>'
            f"{controls}"
            "</mdui-list-item>"
        )
    folder_rows = "".join(folder_row_list)
    folders_html = (
        f'<mdui-list class="file-list">{folder_rows}</mdui-list>'
        if folder_rows
        else f'<p>{html.escape(t(lang, "empty_folder"))}</p>'
    )
    exempt_list = ", ".join(
        f'<code>{html.escape(fid)}</code>' for fid in pol["exempt_folders"]
    ) or "—"
    return page(
        t(lang, "stats_h"),
        f"""
        <div class="stack">
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "stats_policy"))}</h2>
            <p>{html.escape(t(lang, "stats_max_count"))}: <strong>{max_count or '∞'}</strong></p>
            <p>{html.escape(t(lang, "stats_speed"))}: <strong>{pol["throttle_max_mbps"] or '∞'} Mbps</strong> · {html.escape(t(lang, "stats_soft"))} {pol["ip_soft_mb"]} MB / {pol["window_seconds"] // 60} min · -{pol["tier_mbps"]} Mbps / {pol["tier_gb"]} GB · {html.escape(t(lang, "stats_floor"))} {pol["throttle_min_mbps"]} Mbps · ≤{pol["small_file_max_mb"]}MB: {pol["small_file_mbps"]} Mbps · {html.escape(t(lang, "stats_global"))}: {pol["global_avg_mbps"]} Mbps ({pol["global_spike_mbps"]} / {pol["global_spike_seconds"]}s)</p>
            <p>{html.escape(t(lang, "stats_exempt_folders"))}: {exempt_list}</p>
          </mdui-card>
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "stats_totals"))}</h2>
            <p>{html.escape(t(lang, "stats_public_files"))}: {tot["public_files"]} · {html.escape(fmt_size(tot["public_bytes"]))}</p>
            <p>{html.escape(t(lang, "stats_total_downloads"))}: {tot["total_downloads"]} · {html.escape(t(lang, "stats_bandwidth"))}: {html.escape(fmt_size(tot["total_bandwidth_bytes"]))} · {html.escape(t(lang, "stats_streams"))}: {tot["total_streams"]}</p>
            <p>{html.escape(t(lang, "stats_at_limit"))}: {tot["files_at_limit"]} · {html.escape(t(lang, "stats_never"))}: {tot["files_never_downloaded"]} · {html.escape(t(lang, "stats_private_files"))}: {tot["private_files"]}</p>
          </mdui-card>
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "stats_top"))}</h2>
            {top_html}
          </mdui-card>
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "stats_folders"))}</h2>
            {folders_html}
          </mdui-card>
        </div>""",
        active="stats",
        authed=True,
        lang=lang,
        solo=private_only(request),
    )


@router.get("/stats")
async def stats_page(request: Request):
    if not authed(request):
        if wants_html(request):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"error": "authentication required"}, status_code=401)
    if not wants_html(request):
        return JSONResponse(download_analytics())
    return HTMLResponse(_stats_html(request), headers={"Cache-Control": "private, no-store"})


@router.post("/stats/folder-limit")
async def stats_folder_limit(
    request: Request,
    folder_id: str = Form(...),
    download_limit: Optional[str] = Form(None),
    preset: Optional[str] = Form(None),
):
    """Admin page form: set/clear a public folder's per-file download cap.

    preset=unlimited -> 0 (unlimited, exempt), preset=default -> clear
    (inherit the global DOWNLOAD_MAX_COUNT, itself unlimited by default),
    preset=set (or no preset) -> the number typed in the box (empty =
    clear). Applies to the next download; no restart needed.
    """
    if not authed(request):
        if wants_html(request):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"error": "authentication required"}, status_code=401)
    if preset == "unlimited":
        limit: Optional[int] = 0
    elif preset == "default":
        limit = None
    elif download_limit is None or str(download_limit).strip() == "":
        limit = None
    else:
        try:
            limit = int(str(download_limit).strip())
        except ValueError:
            raise HTTPException(400, "download_limit must be a non-negative integer")
    try:
        set_public_folder_download_limit(folder_id, limit)
    except HTTPException:
        raise
    if wants_html(request):
        return RedirectResponse("/stats", status_code=303)
    return JSONResponse({"success": True, "folder_id": folder_id, "download_limit": limit})


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    if wants_html(request):
        return RedirectResponse("/", status_code=303)
    return PlainTextResponse("Logged out.")


def _upload_html(request: Request) -> str:
    lang = lang_for(request)
    return page(
        t(lang, "nav_upload"),
        f"""
        <mdui-card variant="filled" class="card-pad hero">
          <h1>{html.escape(t(lang, "upload_h1"))}</h1>
          <p>{html.escape(t(lang, "tagline"))}</p>
        </mdui-card>
        <div class="stack">
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "upload_files_h"))}</h2>
            {public_upload_form(lang)}
          </mdui-card>
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "curl_h"))}</h2>
            <pre class="curl">curl -F file=@example.bin /api/public/upload
curl -F file=@example.bin -F folder=FOLDER_ID /api/public/upload
curl -F file=@example.bin -F folder=my-folder /api/public/upload</pre>
          </mdui-card>
        </div>""",
        active="upload",
        lang=lang,
    )


def _upload_text(request: Request) -> str:
    base = base_url(request)
    return (
        "CaveMan Drop public upload\n\n"
        "No account is required.\n\n"
        "Upload one file:\n"
        f"  curl -F file=@example.bin {base}/api/public/upload\n\n"
        "The response contains:\n"
        "  folder_id\n"
        "  file_id\n"
        "  url\n"
        "  download_url\n"
        "  folder_url\n"
        "  folder_api_url\n\n"
        "Create an empty folder:\n"
        f"  curl -X POST {base}/api/public/folder\n\n"
        "Add a file to an existing folder:\n"
        f"  curl -F file=@example.bin -F folder=FOLDER_ID {base}/api/public/upload\n"
        "  (`folder` also takes free text: a name creates a new folder with that name)\n\n"
        f"Machine-readable API documentation: {base}/llms.txt"
    )


@router.get("/upload")
async def upload_page(request: Request):
    if private_only(request):
        # This host is the private drive; the public upload page is not on it.
        if wants_html(request):
            return RedirectResponse("/", status_code=303)
        return PlainTextResponse(_upload_text(request))
    if authed(request):
        # Private mode: no public upload — the dashboard has the private uploader.
        if wants_html(request):
            return RedirectResponse("/", status_code=303)
        return PlainTextResponse(_upload_text(request))
    if wants_html(request):
        return HTMLResponse(_upload_html(request))
    return PlainTextResponse(_upload_text(request))


def _folder_html(request: Request, folder_id: str) -> HTMLResponse | None:
    if not os.path.isdir(public_folder_dir(folder_id)):
        return None
    gate = _folder_gate(request, folder_id)
    base = base_url(request)
    lang = lang_for(request)
    is_signed_in = authed(request)
    can_read = gate["can_read"]
    can_upload = gate["can_upload"]
    owned = gate["owned"]
    files = public_folder_files(folder_id) if can_read else []
    for f in files:
        f["download_url"] = f"{base}/dl/pub/{folder_id}/{f['id']}"
        f["short_url"] = f"{base}/{short_code(f['id'])}{f.get('ext', '')}"
    rows = file_rows(lang, files, folder_id, base, show_delete=gate["can_manage"])
    title = public_folder_name(folder_id) or t(lang, "unnamed_folder")
    perm_bits = {
        "readonly": t(lang, "perm_readonly"),
        "upload": t(lang, "perm_upload"),
        "both": t(lang, "perm_both"),
    }
    this_perm = perm_bits.get(gate["perm"], gate["perm"])
    share_url = f"{base}/f/{folder_id}"
    share_card = ""
    if owned:
        perm_buttons = "".join(
            f'<mdui-button variant="{"filled" if gate["perm"] == p else "text"}"'
            f' data-perm-set="{p}" data-folder="{html.escape(folder_id)}"'
            f' data-name="{html.escape(title)}">{html.escape(label)}</mdui-button>'
            for p, label in perm_bits.items()
        )
        share_card = f"""
          <mdui-card variant="outlined" class="card-pad">
            <mdui-button variant="outlined" icon="share" data-perm-toggle>{html.escape(t(lang, "btn_share"))}</mdui-button>
            <div class="share-list" data-share-list hidden>
              <div class="share-row">
                <span class="muted">{html.escape(t(lang, "share_link"))}</span>
                <code class="share-url">{html.escape(share_url)}</code>
                <mdui-button variant="text" data-copy="{share_url}">{html.escape(t(lang, "copy_share"))}</mdui-button>
              </div>
              <div class="share-row">
                <span class="muted">{html.escape(t(lang, "qr_label"))}</span>
                <img class="share-qr" alt="QR" data-qr="{share_url}" width="180" height="180">
              </div>
              <div class="share-row" data-perm-row>
                <span class="muted">{html.escape(t(lang, "perm_mine"))}</span>
                {perm_buttons}
              </div>
            </div>
          </mdui-card>"""
    body_cards = []
    if can_read:
        body_cards.append(
            f"""
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "files_h", n=len(files)))}</h2>
            {rows}
          </mdui-card>"""
        )
    if can_upload:
        body_cards.append(
            f"""
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "add_here_h"))}</h2>
            {public_upload_form(lang, folder_id)}
          </mdui-card>"""
        )
    zip_btn = (
        f'<a href="{base}/zip/f/{folder_id}"><mdui-button variant="text" icon="archive">'
        f'{html.escape(t(lang, "btn_zip"))}</mdui-button></a>'
        if can_read
        else ""
    )
    perm_prefix = t(lang, "perm_note_prefix")
    body = page(
        title,
        f"""
        <mdui-card variant="filled" class="card-pad hero">
          <h1>{html.escape(title)}</h1>
          <p>{html.escape(t(lang, "folder_public", n=len(files)))}
          <mdui-button variant="text" data-copy="{base}/f/{folder_id}">{html.escape(t(lang, "copy_share"))}</mdui-button>
          {zip_btn}</p>
          <p class="muted" data-perm-note data-prefix="{html.escape(perm_prefix)}">{html.escape(perm_prefix + this_perm)}</p>
        </mdui-card>
        <div class="stack">
          {share_card}{"".join(body_cards)}
        </div>""",
        active="upload",
        authed=is_signed_in,
        lang=lang,
        description=(
            f'{t(lang, "folder_public_one" if len(files) == 1 else "folder_public", n=len(files))}'
            f' · {fmt_size(sum(f["size"] for f in files))}'
            if gate["perm"] != "upload" else t(lang, "perm_upload")
        ),
        og_url=f"{base}/f/{folder_id}",
        social_description=("僅限上傳，只有擁有者看得到內容。" if gate["perm"] == "upload" else "公開資料夾，任何人都能檢視與下載。"),
        og_image=f"{base}/og/f/{folder_id}.png",
    )
    return HTMLResponse(body, headers={"Cache-Control": "private, no-store"})


def _folder_text(request: Request, folder_id: str) -> PlainTextResponse:
    if not os.path.isdir(public_folder_dir(folder_id)):
        return PlainTextResponse("Folder not found.", status_code=404)
    gate = _folder_gate(request, folder_id)
    can_read = gate["can_read"]
    can_upload = gate["can_upload"]
    base = base_url(request)
    perm_word = {"readonly": "read-only", "upload": "upload-only", "both": "read + upload"}[gate["perm"]]
    files = public_folder_files(folder_id) if can_read else []
    lines = [
        "CaveMan Drop public folder",
        f"folder_id: {folder_id}",
        f"folder_url: {base}/f/{folder_id}",
        f"perm: {perm_word}",
    ]
    if can_upload:
        lines += [
            f"upload_url: {base}/f/{folder_id}",
            "",
            "Anyone with this folder ID can add a file through the public upload API.",
            f"Upload: curl -F file=@example.bin -F folder={folder_id} {base}/api/public/upload",
        ]
    lines += ["", f"Files: {len(files)}"]
    if not files:
        lines.append("  No files in this folder." if can_read else "  (This folder is upload-only.)")
    else:
        for f in files:
            lines += [
                "",
                f"  {f['name']}",
                f"    file_id: {f['id']}",
                f"    size_bytes: {f['size']}",
                f"    content_type: {f['content_type']}",
                f"    url: {base}/dl/pub/{folder_id}/{f['id']}",
                f"    api: {base}/api/public/file/{folder_id}/{f['id']}",
            ]
    return PlainTextResponse("\n".join(lines))


@router.get("/f/{folder_id}")
async def folder_page(request: Request, folder_id: str):
    if wants_html(request):
        html_resp = _folder_html(request, folder_id)
        if html_resp is None:
            lang = lang_for(request)
            return HTMLResponse(
                page(
                    t(lang, "not_found"),
                    '<mdui-card class="card-pad"><p>' + html.escape(t(lang, "not_found_folder")) + "</p></mdui-card>",
                    lang=lang,
                ),
                status_code=404,
            )
        return html_resp
    return _folder_text(request, folder_id)
