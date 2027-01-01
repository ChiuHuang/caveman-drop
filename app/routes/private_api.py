"""Private (password / mobile-token) routes: chunk upload, files, view, delete."""

from __future__ import annotations

import html
import mimetypes
import os
import re
import uuid
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from ..config import settings
from ..negotiation import wants_html
from ..storage import (
    MAX_CHUNK_BYTES,
    assemble_chunks,
    begin_claim,
    bin_path,
    claim_take,
    bw_pace,
    bw_record,
    bw_status,
    check_rate_limit,
    chunk_dir,
    clean_name,
    discard_chunk_dir,
    ensure_private_folder_path,
    client_ip,
    create_private_folder,
    create_share,
    delete_file_entry,
    delete_public_folder,
    effective_download_limit,
    entry_meta,
    find_public_entry_dir,
    forget_short_code,
    get_private_folders,
    get_share,
    get_shares,
    listdir_safe,
    folder_is_within,
    list_trash,
    move_entry,
    move_private_folder,
    payload_path,
    private_files,
    purge_private_folder,
    restore_file_entry,
    restore_private_folder,
    trash_file_entry,
    trash_private_folder,
    private_links_for,
    probe_check,
    public_files,
    public_folder_files,
    public_folder_list,
    public_folder_meta,
    rename_file_entry,
    rename_private_folder,
    rename_public_folder,
    revoke_share,
    save_entry,
    set_private_folder_perm,
    set_public_folder_download_limit,
    speed_probe,
    store_blob,
    stream_download,
    tag_ip,
    tagged_threads,
    uploaded_chunk_indexes,
    validate_public_id,
    validate_upload_id,
    watch_connect,
    watch_event_stream,
    watch_search_first_chunk,
    zip_stream_request,
)
from ..i18n import lang_for, t
from ..ui import drive_panel, fmt_size, page, share_file_rows, thread_panel
from ..auth import authed, query_auth_ok
from ..thumbs import thumbnail_path
from ..urls import base_url
from urllib.parse import quote

router = APIRouter()


class MergePayload(BaseModel):
    upload_id: Optional[str] = None
    filename: str
    total_chunks: Optional[int] = None
    folder_id: Optional[str] = None
    # Browser-relative path for folder uploads ("gui/sub/file.png"); its
    # directory segments become nested private folders under folder_id.
    rel_path: Optional[str] = None
    description: str = ""
    # Hash-claim fast path: verified claim_id + sha256 instead of chunks.
    sha256: Optional[str] = None
    claim_id: Optional[str] = None
    # Optional per-part sha256 pin (see assemble_chunks): 409 + drop on mismatch.
    chunk_hashes: Optional[list[str]] = None


class HashCheckPayload(BaseModel):
    sha256: str
    size: int


class ShareHashCheckPayload(HashCheckPayload):
    token: str


class ChunkHashEntry(BaseModel):
    index: int
    sha256: str
    size: Optional[int] = None


class ChunkCheckPayload(BaseModel):
    upload_id: str
    chunks: list[ChunkHashEntry] = []


class ShareChunkCheckPayload(ChunkCheckPayload):
    token: str


class MkdirPayload(BaseModel):
    name: str = ""
    perm: str = "both"   # default share-link mode: view / upload / both
    parent: str = ""     # folder to create inside ("" = top level)


class RenamePayload(BaseModel):
    folder_id: str
    name: str = ""


class FolderMovePayload(BaseModel):
    folder_id: str
    parent: str = ""     # new parent folder ("" = top level)


class TrashPayload(BaseModel):
    file_id: str = ""
    folder_id: str = ""


class AbortPayload(BaseModel):
    upload_id: str


class PermPayload(BaseModel):
    folder_id: str
    perm: str


class DownloadLimitPayload(BaseModel):
    folder_id: str
    # None (omitted/null) = inherit the global DOWNLOAD_MAX_COUNT;
    # 0 = unlimited (exempt); >0 = per-file download cap for this folder.
    download_limit: Optional[int] = None


class FileRenamePayload(BaseModel):
    file_id: str
    name: str = ""
    folder_id: Optional[str] = None


class SharePayload(BaseModel):
    mode: Optional[str] = None   # None = the folder's perm (its default mode)


class ShareMergePayload(BaseModel):
    upload_id: Optional[str] = None
    filename: str
    total_chunks: Optional[int] = None
    rel_path: Optional[str] = None
    token: str
    sha256: Optional[str] = None
    claim_id: Optional[str] = None
    chunk_hashes: Optional[list[str]] = None


class MovePayload(BaseModel):
    file_id: str
    folder_id: Optional[str] = None
    from_folder_id: Optional[str] = None


def _need_admin(request: Request) -> None:
    if request.session.get("auth"):
        return
    if not query_auth_ok(request, raising=wants_html(request)):
        raise HTTPException(401, "Login required")


def _need_pub_owner(request: Request, folder_id: str) -> None:
    """Manage a public folder: a signed-in admin, or the browser session that
    created it (folder.json's `owner` sid — folders made by cookie-less
    scripts have no owner and stay admin-managed)."""
    if request.session.get("auth"):
        return
    if query_auth_ok(request, raising=wants_html(request)):
        return
    owner = str(public_folder_meta(folder_id).get("owner", "") or "")
    if owner and owner == request.session.get("sid"):
        return
    raise HTTPException(401, "Login required")


def _need_pub_owner_file(request: Request, file_id: str, folder: Optional[str] = None) -> None:
    """Remove a public file: a signed-in admin, or the creator (owner sid)
    of the folder being deleted from. Scoped deletes (?folder=) require
    owning that specific folder; folderless singles stay admin-only.
    Without a scope, owning any public folder holding the file suffices."""
    if request.session.get("auth"):
        return
    sid = request.session.get("sid") or ""
    if folder is not None:
        if folder and sid and str(public_folder_meta(folder).get("owner", "") or "") == sid:
            return
        raise HTTPException(401, "Login required")
    roots = [os.path.join(settings.public_dir, d) for d in listdir_safe(settings.public_dir)]
    for d in roots:
        if os.path.exists(os.path.join(d, file_id + ".json")):
            owner = str(public_folder_meta(os.path.basename(d)).get("owner", "") or "")
            if owner and owner == sid:
                return
    raise HTTPException(401, "Login required")


def _check_private(request: Request) -> None:
    if request.session.get("auth") or request.query_params.get("token") == settings.mobile_token:
        return
    if not query_auth_ok(request, raising=False):
        raise HTTPException(401)




@router.get("/m/{token}")
async def mobile_get(request: Request, token: str):
    if token != settings.mobile_token:
        return PlainTextResponse("Invalid mobile upload token.", status_code=403)
    base = base_url(request)
    return PlainTextResponse(
        "CaveMan Drop mobile upload endpoint\n\n"
        f"POST a multipart/form-data field named 'file' to {base}/m/{token}\n"
        "The uploaded file is stored in the private upload area.\n"
        "For a public upload, use POST /api/public/upload instead."
    )


@router.post("/m/{token}")
async def mobile_post(request: Request, token: str, file: Optional[UploadFile] = File(None)):
    """Legacy single-file POST ??iPhone Shortcuts compatibility."""
    if token != settings.mobile_token:
        raise HTTPException(403)
    if not file or not file.filename:
        return PlainTextResponse("No file supplied.", status_code=400)
    _, ext = os.path.splitext(file.filename)
    tmp = os.path.join(settings.tmp_dir, f"up_{uuid.uuid4()}")
    with open(tmp, "wb") as f:
        f.write(await file.read())
    fid = store_blob(tmp)
    save_entry(
        settings.upload_dir,
        fid,
        {
            "filename": file.filename,
            "ext": ext,
            "content_type": mimetypes.guess_type(file.filename)[0] or "application/octet-stream",
            "size": os.path.getsize(bin_path(fid)),
        },
    )
    return PlainTextResponse(f"Uploaded: {file.filename}\nFile ID: {fid}")


@router.post("/api/probe")
async def private_probe(request: Request, probe: UploadFile = File(...), ms: Optional[str] = Form(None)):
    """Speed probe for the private uploader."""
    _check_private(request)
    ip = client_ip(request)
    probe_check(ip)
    data = await probe.read()
    await probe.close()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(413, "Probe too large")
    threads, bps = speed_probe(len(data), request, ms)
    tag_ip(ip, threads)
    return {"threads": threads, "mbps": round(bps * 8 / 1_000_000, 2), "you": ip}


@router.post("/api/folders")
async def create_folder(request: Request, payload: MkdirPayload):
    if not authed(request):
        raise HTTPException(401)
    fid, meta = create_private_folder(
        payload.name,
        t(lang_for(request), "unnamed_folder"),
        perm=payload.perm if payload.perm in ("view", "upload", "both") else "both",
        parent=payload.parent or "",
    )
    return {"success": True, "folder_id": fid, "name": meta["name"], "perm": meta["perm"]}


@router.post("/api/folders/perm")
async def perm_folder(request: Request, payload: PermPayload):
    """Change a private folder's default share-link mode: view, upload, both.
    New share links default to this; per-link mode can still be chosen."""
    _need_admin(request)
    perm = set_private_folder_perm(payload.folder_id, payload.perm)
    return {"success": True, "folder_id": payload.folder_id, "perm": perm}


@router.post("/api/folders/rename")
async def rename_folder(request: Request, payload: RenamePayload):
    """Change a private folder's name. The id, the files and the share links stay."""
    _need_admin(request)
    name = rename_private_folder(
        payload.folder_id, payload.name, t(lang_for(request), "unnamed_folder")
    )
    return {"success": True, "folder_id": payload.folder_id, "name": name}


@router.post("/api/folders/move")
async def move_folder(request: Request, payload: FolderMovePayload):
    """Drag and drop: move a private folder into another folder (or top level)."""
    _need_admin(request)
    meta = move_private_folder(payload.folder_id, payload.parent or "")
    return {"success": True, "folder_id": payload.folder_id, "parent": payload.parent or "", "name": meta.get("name", "")}


@router.post("/api/public/folder/rename")
async def rename_pub_folder(request: Request, payload: RenamePayload):
    """Change a public folder's name. Its URL does not change. The admin, or
    the browser session that created the folder."""
    _need_pub_owner(request, payload.folder_id)
    name = rename_public_folder(
        payload.folder_id, payload.name, t(lang_for(request), "unnamed_folder")
    )
    return {"success": True, "folder_id": payload.folder_id, "name": name}


@router.post("/api/public/folder/download-limit")
async def pub_folder_download_limit(request: Request, payload: DownloadLimitPayload):
    """Set a public folder's per-file download cap (folder.json).

    `download_limit`: >0 = that many downloads per file in the folder,
    0 = unlimited (exempt from the count cap and the speed throttle),
    null/omitted = clear it and inherit the global DOWNLOAD_MAX_COUNT.
    Takes effect on the next download, no restart. The admin (the /stats
    page posts here via /stats/folder-limit), or the browser session that
    created the folder.
    """
    _need_pub_owner(request, payload.folder_id)
    limit = set_public_folder_download_limit(payload.folder_id, payload.download_limit)
    return {
        "success": True,
        "folder_id": payload.folder_id,
        "download_limit": limit,
        "effective_download_limit": effective_download_limit(payload.folder_id),
        "download_max_count": settings.download_max_count,
    }


@router.post("/api/files/rename")
async def rename_private_file(request: Request, payload: FileRenamePayload):
    """Change a private file's display name. id, bytes and links stay."""
    _need_admin(request)
    name = rename_file_entry(settings.upload_dir, payload.file_id, payload.name)
    return {"success": True, "file_id": payload.file_id, "name": name}


@router.post("/api/public/file/rename")
async def rename_pub_file(request: Request, payload: FileRenamePayload):
    """Change a public file's display name. id, bytes and links stay."""
    _need_admin(request)
    d = find_public_entry_dir(payload.file_id, payload.folder_id or "")
    name = rename_file_entry(d, payload.file_id, payload.name)
    return {"success": True, "file_id": payload.file_id, "name": name}


@router.get("/api/folders")
async def list_folders(request: Request):
    if not authed(request):
        if wants_html(request):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    folders = get_private_folders()
    counts: dict[str, int] = {}
    for f in private_files():
        if f.get("folder"):
            counts[f["folder"]] = counts.get(f["folder"], 0) + 1
    from ..storage import get_shares as _gs

    shares = _gs()
    base = base_url(request)
    if wants_html(request):
        return RedirectResponse("/", status_code=303)
    return {
        "folders": [
            {
                "id": fid,
                "name": m.get("name", ""),
                "ctime": m.get("ctime", 0),
                "perm": m.get("perm", "both"),
                "parent": m.get("parent", ""),
                "count": counts.get(fid, 0),
                "shares": [
                    {"token": t, "mode": s["mode"], "url": f"{base}/s/{t}"}
                    for t, s in shares.items()
                    if s.get("folder_id") == fid
                ],
            }
            for fid, m in folders.items()
        ]
    }


@router.api_route("/deldir/{folder_id}", methods=["GET", "POST"])
async def delete_folder(request: Request, folder_id: str):
    """Trash a private folder (with its subfolders and files). POST lets the
    drive stay on the folder it is showing. Restore/permanent-delete live
    in the trash (/api/trash/*)."""
    if not authed(request):
        if wants_html(request):
            return RedirectResponse(url="/login", status_code=303)
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    n_files, n_folders = trash_private_folder(folder_id)
    if wants_html(request):
        return RedirectResponse(url="/", status_code=303)
    return {"success": True, "trashed_files": n_files, "trashed_folders": n_folders}


@router.post("/api/folders/{folder_id}/share")
async def share_folder(request: Request, folder_id: str, payload: SharePayload):
    if not authed(request):
        raise HTTPException(401)
    mode = payload.mode or get_private_folders().get(folder_id, {}).get("perm") or "view"
    token, meta = create_share(folder_id, mode)
    base = base_url(request)
    return {"success": True, "token": token, "mode": meta["mode"], "url": f"{base}/s/{token}"}


@router.post("/api/share/revoke")
async def unshare(request: Request, payload: dict):
    if not authed(request):
        raise HTTPException(401)
    ok = revoke_share(str(payload.get("token", "")))
    if not ok:
        raise HTTPException(404, "Share not found")
    return {"success": True}


@router.post("/api/share/merge_chunks")
async def share_merge_chunks(request: Request, payload: ShareMergePayload):
    """Upload into a shared private folder via an upload-mode link."""
    import mimetypes as _mime
    import os as _os

    share = get_share(payload.token)
    if not share:
        raise HTTPException(404, "Share not found")
    if share.get("mode") not in ("upload", "both"):
        raise HTTPException(403, "This link does not allow uploads")
    folder_id = share["folder_id"]
    if folder_id not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    ip = client_ip(request)
    check_rate_limit(ip)
    claimed_size: int | None = None
    if payload.claim_id:
        claimed_size = claim_take(payload.claim_id, payload.sha256 or "")
        if claimed_size is None:
            raise HTTPException(403, "Invalid or expired claim")
    elif not payload.upload_id or not payload.total_chunks:
        raise HTTPException(400, "Provide upload_id + total_chunks, or a verified claim")
    else:
        validate_upload_id(payload.upload_id)
    _, ext = _os.path.splitext(payload.filename)
    if claimed_size is not None:
        fid, written = payload.sha256, claimed_size
    else:
        cdir = _os.path.join(settings.tmp_dir, f"pub_{payload.upload_id}")
        fid, written = assemble_chunks(cdir, payload.total_chunks, None, expected_chunk_hashes=payload.chunk_hashes)
    content_type = _mime.guess_type(payload.filename)[0] or "application/octet-stream"
    if payload.rel_path:
        folder_id = ensure_private_folder_path(folder_id, payload.rel_path)
    _smeta = {"filename": payload.filename, "ext": ext, "content_type": content_type,
              "folder": folder_id, "size": written}
    if payload.rel_path:
        _smeta["path"] = clean_name(payload.rel_path.replace("\\", "/"), 500)
    save_entry(settings.upload_dir, fid, _smeta)
    bw_record(ip, None, written)
    base = base_url(request)
    download_url = f"{base}/dl/sh/{payload.token}/{fid}"
    return {
        "success": True,
        "file_id": fid,
        "filename": payload.filename,
        "size_bytes": written,
        "content_type": content_type,
        "deduplicated": claimed_size is not None,
        "url": download_url,
        "download_url": download_url,
        "file_api_url": download_url,
    }


@router.get("/dl/sh/{token}/{file_id}")
@router.head("/dl/sh/{token}/{file_id}")
async def share_download(request: Request, token: str, file_id: str, preview: bool = False):
    import mimetypes as _mime

    share = get_share(token)
    if not share:
        raise HTTPException(404)
    if share.get("mode") not in ("view", "both"):
        raise HTTPException(403, "This link is upload-only")
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at"):
        raise HTTPException(404)
    if not folder_is_within(meta.get("folder"), share["folder_id"]):
        raise HTTPException(404)
    path = payload_path(file_id, settings.upload_dir, meta.get("ext", ""))
    ctype = meta.get("content_type") or _mime.guess_type(meta["filename"])[0] if preview else None
    return stream_download(request, path, meta["filename"], inline=preview, content_type=ctype, count_dir=settings.upload_dir, count_id=file_id)


@router.get("/thumb/sh/{token}/{file_id}")
@router.head("/thumb/sh/{token}/{file_id}")
def share_thumb(request: Request, token: str, file_id: str):
    """Thumbnail inside a shared folder: same token/mode gate as /dl/sh/."""
    share = get_share(token)
    if not share:
        raise HTTPException(404)
    if share.get("mode") not in ("view", "both"):
        raise HTTPException(403, "This link is upload-only")
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at") or not folder_is_within(meta.get("folder"), share["folder_id"]):
        raise HTTPException(404)
    thumb = thumbnail_path(file_id, payload_path(file_id, settings.upload_dir, meta.get("ext", "")))
    if thumb is None:
        raise HTTPException(404, "No thumbnail for this file")
    return FileResponse(
        thumb,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600", "X-Robots-Tag": "noindex"},
    )


@router.get("/s/{token}")
async def share_page(request: Request, token: str):
    """Shared private folder: view-only or upload-capable, no login needed."""
    from ..ui import page as _page

    lang = lang_for(request)
    share = get_share(token)
    if not share:
        if wants_html(request):
            body = '<mdui-card class="card-pad"><p>' + html.escape(t(lang, "share_invalid")) + "</p></mdui-card>"
            return HTMLResponse(_page(t(lang, "not_found"), body, lang=lang), status_code=404)
        return PlainTextResponse("Share not found.", status_code=404)
    folders = get_private_folders()
    meta = folders.get(share["folder_id"])
    if not meta:
        if wants_html(request):
            body = '<mdui-card class="card-pad"><p>' + html.escape(t(lang, "share_gone")) + "</p></mdui-card>"
            return HTMLResponse(_page(t(lang, "not_found"), body, lang=lang), status_code=404)
        return PlainTextResponse("Folder not found.", status_code=404)
    name = meta.get("name", "")
    mode = share.get("mode", "view")
    can_upload = mode in ("upload", "both")
    can_view = mode in ("view", "both")
    files = [f for f in private_files() if folder_is_within(f.get("folder"), share["folder_id"])] if can_view else []
    base = base_url(request)
    if not wants_html(request):
        lines = [f"Shared folder: {name}", f"mode: {share['mode']}", f"files: {len(files)}", ""]
        for f in files:
            lines += [f"  {f['name']}", f"    size: {f['bytes']}", f"    url: {base}/dl/sh/{token}/{f['id']}"]
        if can_upload:
            lines += ["", f"Upload: POST {base}/api/public/chunk parts, then POST {base}/api/share/merge_chunks with token"]
        return PlainTextResponse("\n".join(lines))
    for f in files:
        f["bytes"] = f.get("bytes", 0)
    mode = t(lang, "share_can_upload" if can_upload else "share_view_only")
    up_card = f"""
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "share_folder_h"))}</h2>
            <form action="/api/public/chunk" method="post" data-chunked data-merge="/api/share/merge_chunks" data-public="1">
              <input type="hidden" name="token" value="{html.escape(token)}">
              <div class="form-row">
                <input type="file" name="file" multiple>
                <mdui-button type="submit" icon="cloud_upload">{html.escape(t(lang, "btn_upload"))}</mdui-button>
              </div>
              {thread_panel(lang)}
            </form>
            <div data-upload-result></div>
          </mdui-card>""" if can_upload else ""
    files_card = f"""
          <mdui-card variant="outlined" class="card-pad">
            <h2>{html.escape(t(lang, "files_h", n=len(files)))}</h2>
            {share_file_rows(lang, files, token, base)}
          </mdui-card>""" if can_view else ""
    return HTMLResponse(
        _page(
            name,
            f"""
        <mdui-card variant="filled" class="card-pad hero">
          <h1>{html.escape(name)}</h1>
          <p>{html.escape(t(lang, "share_meta", n=len(files), mode=mode))}</p>
        </mdui-card>
        <div class="stack">
          {files_card}
          {up_card}
        </div>""",
            active="home",
            lang=lang,
            description=(
                f'{t(lang, "share_meta_one" if len(files) == 1 else "share_meta", n=len(files), mode=mode)}'
                f' · {fmt_size(sum(f["bytes"] for f in files))}'
                if can_view else t(lang, "perm_upload")
            ),
            og_url=f"{base}/s/{token}",
            social_description=("分享給你的資料夾，可直接檢視與下載。" if can_view else "僅限上傳，只有擁有者看得到內容。"),
            og_image=f"{base}/og/s/{token}.png",
        ),
        headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"},
    )


@router.post("/api/upload_chunk")
async def upload_chunk(
    request: Request,
    file_chunk: UploadFile = File(...),
    upload_id: str = Form(...),
    index: int = Form(...),
    filename: str = Form(...),
    total_size: Optional[str] = Form(None),
):
    _check_private(request)
    ip = client_ip(request)
    authed = bool(request.session.get("auth"))
    validate_upload_id(upload_id)
    if index < 0 or index >= settings.max_chunked_parts:
        raise HTTPException(400, "Chunk index out of range")
    data = await file_chunk.read()
    await file_chunk.close()
    if len(data) > MAX_CHUNK_BYTES:
        raise HTTPException(413, "Chunk too large")
    cdir = chunk_dir("priv", upload_id)
    with open(os.path.join(cdir, f"part_{index}"), "wb") as f:
        f.write(data)
    if index == 0 and total_size:
        try:
            total = int(total_size)
        except ValueError:
            total = 0
        if total > 0:
            try:
                await watch_search_first_chunk("priv", upload_id, data, total)
            except Exception:
                pass  # the search must never break the upload itself
    if authed:
        return {
            "ok": True, "throttled": False, "threads": 16,
            "throttle_mbps": None, "exempt": True,
        }
    bw_record(ip, None, len(data))
    status = bw_status(ip)
    await bw_pace(ip, len(data), status["throttle_mbps"])
    status["threads_tagged"] = tagged_threads(ip)
    return {"ok": True, **status}


@router.post("/api/check_hash")
async def private_check_hash(request: Request, payload: HashCheckPayload):
    """Dedupe probe for private uploads (auth required). See /api/public/check_hash."""
    _check_private(request)
    resp = begin_claim(payload.sha256, int(payload.size))
    return {"exists": resp is not None, **(resp or {})}


@router.post("/api/check_chunks")
async def private_check_chunks(request: Request, payload: ChunkCheckPayload):
    """Resume probe for private uploads (auth required).

    Replies with the chunk indexes whose stored part hash+size matches what
    the client computed, so a retry skips chunks a crashed attempt already
    delivered. See /api/public/check_chunks."""
    _check_private(request)
    return {
        "have": uploaded_chunk_indexes(
            "priv", payload.upload_id,
            [(c.index, c.sha256, c.size) for c in payload.chunks],
        )
    }


@router.post("/api/share/check_chunks")
async def share_check_chunks(payload: ShareChunkCheckPayload):
    """Resume probe for uploads through a share link (upload-capable tokens).

    Share uploads travel through the public chunk endpoint, so their parts
    live under the "pub" prefix like /api/public/check_chunks."""
    share = get_share(payload.token)
    if not share:
        raise HTTPException(404, "Share not found")
    if share.get("mode") not in ("upload", "both"):
        raise HTTPException(403, "This link does not allow uploads")
    if share["folder_id"] not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    return {
        "have": uploaded_chunk_indexes(
            "pub", payload.upload_id,
            [(c.index, c.sha256, c.size) for c in payload.chunks],
        )
    }


@router.get("/api/check-upload-watch")
async def private_upload_watch(request: Request, upload_id: str):
    """SSE dedupe watch for private uploads (auth required). See
    /api/public/upload-watch for the event protocol."""
    _check_private(request)
    validate_upload_id(upload_id)
    session = watch_connect("priv", upload_id)
    return StreamingResponse(
        watch_event_stream(session),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/share/upload-watch")
async def share_upload_watch(upload_id: str, token: str):
    """SSE dedupe watch for share-link uploads (upload-capable tokens).

    Share uploads travel through the public chunk endpoint, so their
    watch sessions live under the "pub" prefix."""
    share = get_share(token)
    if not share:
        raise HTTPException(404, "Share not found")
    if share.get("mode") not in ("upload", "both"):
        raise HTTPException(403, "This link does not allow uploads")
    if share["folder_id"] not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    validate_upload_id(upload_id)
    session = watch_connect("pub", upload_id)
    return StreamingResponse(
        watch_event_stream(session),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/share/check_hash")
async def share_check_hash(payload: ShareHashCheckPayload):
    """Dedupe probe for uploads through a share link (upload-capable tokens only)."""
    share = get_share(payload.token)
    if not share:
        raise HTTPException(404, "Share not found")
    if share.get("mode") not in ("upload", "both"):
        raise HTTPException(403, "This link does not allow uploads")
    if share["folder_id"] not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    resp = begin_claim(payload.sha256, int(payload.size))
    return {"exists": resp is not None, **(resp or {})}


@router.post("/api/merge_chunks")
async def merge_chunks(request: Request, payload: MergePayload):
    _check_private(request)
    claimed_size: int | None = None
    if payload.claim_id:
        claimed_size = claim_take(payload.claim_id, payload.sha256 or "")
        if claimed_size is None:
            raise HTTPException(403, "Invalid or expired claim")
    elif not payload.upload_id or not payload.total_chunks:
        raise HTTPException(400, "Provide upload_id + total_chunks, or a verified claim")
    else:
        validate_upload_id(payload.upload_id)
    folder_id = payload.folder_id
    if folder_id:
        folders = get_private_folders()
        if folder_id not in folders:
            raise HTTPException(404, "Folder not found")
    if payload.rel_path:
        # Folder upload: preserve the directory structure as nested
        # folders instead of flattening every file into folder_id.
        folder_id = ensure_private_folder_path(folder_id, payload.rel_path)
    if claimed_size is not None:
        fid, written = payload.sha256, claimed_size
    else:
        cdir = os.path.join(settings.tmp_dir, f"priv_{payload.upload_id}")
        fid, written = assemble_chunks(cdir, payload.total_chunks, None, expected_chunk_hashes=payload.chunk_hashes)
    _, ext = os.path.splitext(payload.filename)
    content_type = mimetypes.guess_type(payload.filename)[0] or "application/octet-stream"
    _meta = {
        "filename": payload.filename,
        "ext": ext,
        "folder": folder_id,
        "description": clean_name(payload.description, 200),
        "content_type": content_type,
        "size": written,
    }
    if payload.rel_path:
        _meta["path"] = clean_name(payload.rel_path.replace("\\", "/"), 500)
    save_entry(settings.upload_dir, fid, _meta)
    base = base_url(request)
    download_url = f"{base}/dl/{fid}"
    # Obscure-subdomain capability link (userc<random>ntent.<domain>/<5-char
    # code>.ext), same rows as the public result card: short link + direct.
    url_ext = ext[:32] if re.fullmatch(r"\.[A-Za-z0-9._-]+", ext or "") else ""
    hit = private_links_for([fid]).get(fid)
    short_url = f"https://{hit[0]}/{hit[1]}{url_ext}" if hit else ""
    return {
        "success": True,
        "file_id": fid,
        "filename": payload.filename,
        "description": clean_name(payload.description, 200),
        "size_bytes": written,
        "content_type": content_type,
        "deduplicated": claimed_size is not None,
        "short_url": short_url,
        "url": download_url,
        "download_url": download_url,
        "file_api_url": download_url,
    }


@router.get("/api/files")
async def api_files(request: Request):
    if not authed(request):
        if wants_html(request):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    files = private_files()
    if not wants_html(request):
        return {"files": files}
    base = base_url(request)
    lang = lang_for(request)
    return HTMLResponse(
        page(
            t(lang, "private_cloud_h"),
            f"""<mdui-card variant="filled" class="card-pad hero">
          <h1>{html.escape(t(lang, "private_cloud_h"))}</h1>
          <p><a href="/">{html.escape(t(lang, "back_home"))}</a></p>
        </mdui-card>
        <div class="stack">{drive_panel(
            lang, files, base, get_private_folders(), get_shares(),
        )}</div>""",
            active="home",
            authed=True,
            lang=lang,
        )
    )


@router.post("/api/files/move")
async def move_private_file(request: Request, payload: MovePayload):
    """Drag and drop: move a private file into another folder (or out of one)."""
    _need_admin(request)
    folder_id = payload.folder_id or None
    if folder_id and folder_id not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    if not move_entry(settings.upload_dir, payload.file_id, folder_id):
        raise HTTPException(404, "File not found")
    return {"success": True, "file_id": payload.file_id, "folder_id": folder_id}


@router.get("/api/public/files")
async def list_all_public(request: Request):
    """Admin view: every public file and folder in one list."""
    _need_admin(request)
    return {
        "files": public_files(),
        "folders": public_folder_list(t(lang_for(request), "unnamed_folder")),
    }


@router.post("/api/public/move")
async def move_public_file(request: Request, payload: MovePayload):
    """Drag and drop: move a public file to another public folder.

    The same bytes can sit in more than one public folder, so the source folder
    comes from the row that was dragged; without it we fall back to a search.
    """
    # Admin, or the owner session of the folder the file is dragged from.
    if not request.session.get("auth"):
        srcid = payload.from_folder_id or ""
        owner = str(public_folder_meta(srcid).get("owner", "") or "") if srcid else ""
        if not (owner and owner == request.session.get("sid")):
            raise HTTPException(401, "Login required")
    src = ""
    if payload.from_folder_id:
        cand = os.path.join(settings.public_dir, payload.from_folder_id)
        if os.path.isdir(cand) and os.path.exists(os.path.join(cand, payload.file_id + ".json")):
            src = cand
    if not src:
        for d in listdir_safe(settings.public_dir):
            cand = os.path.join(settings.public_dir, d)
            if os.path.isdir(cand) and os.path.exists(os.path.join(cand, payload.file_id + ".json")):
                src = cand
                break
    if not src and os.path.exists(os.path.join(settings.single_dir, payload.file_id + ".json")):
        src = settings.single_dir
    if not src:
        raise HTTPException(404, "File not found")
    target = settings.single_dir
    if payload.folder_id:
        cand = os.path.join(settings.public_dir, payload.folder_id)
        if not os.path.isdir(cand):
            raise HTTPException(404, "Folder not found")
        target = cand
    meta = entry_meta(src, payload.file_id)
    if meta is None:
        raise HTTPException(404, "File not found")
    meta.pop("size", None)
    meta.pop("ctime", None)
    save_entry(target, payload.file_id, meta)
    try:
        os.remove(os.path.join(src, payload.file_id + ".json"))
    except OSError:
        pass
    return {"success": True, "file_id": payload.file_id, "folder_id": payload.folder_id or ""}


@router.post("/delpub/{file_id}")
async def delete_public_file(request: Request, file_id: str, folder: Optional[str] = None):
    """Remove a public entry for this file. Scoped when ?folder= is given
    (a folder id, or empty for folderless singles) — the UI always scopes,
    so deleting one folder's copy never touches other links to the same
    bytes. Without the parameter, removes it everywhere it is shared
    publicly (bytes stay if private). Admin, or an owner session of a
    folder holding it."""
    _need_pub_owner_file(request, file_id, folder)
    n = 0
    if folder is None:
        roots = [settings.single_dir] + [
            os.path.join(settings.public_dir, d) for d in listdir_safe(settings.public_dir)
        ]
    elif folder == "":
        roots = [settings.single_dir]
    else:
        validate_public_id(folder, "folder id")
        roots = [os.path.join(settings.public_dir, folder)]
    for root in roots:
        if os.path.exists(os.path.join(root, file_id + ".json")) and delete_file_entry(root, file_id):
            n += 1
    if n:
        forget_short_code(file_id)
        return {"success": True, "deleted": n}
    raise HTTPException(404, "File not found")


@router.post("/delpubdir/{folder_id}")
async def delpub_folder(request: Request, folder_id: str):
    """Delete a public folder. The admin, or the browser session that created it."""
    _need_pub_owner(request, folder_id)
    files = public_folder_files(folder_id)
    n = delete_public_folder(folder_id)
    for f in files:  # after deletion, so shared blobs keep their other links
        forget_short_code(f["id"])
    return {"success": True, "deleted_files": n}


@router.get("/dl/{file_id}")
@router.head("/dl/{file_id}")
async def download(request: Request, file_id: str, preview: bool = False):
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at"):
        raise HTTPException(404)
    path = payload_path(file_id, settings.upload_dir, meta.get("ext", ""))
    ctype = meta.get("content_type") or mimetypes.guess_type(meta.get("filename", ""))[0] if preview else None
    return stream_download(request, path, meta["filename"], inline=preview, content_type=ctype, count_dir=settings.upload_dir, count_id=file_id)


@router.get("/view/{file_id}")
@router.head("/view/{file_id}")
async def view_file(request: Request, file_id: str):
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at"):
        raise HTTPException(404)
    path = payload_path(file_id, settings.upload_dir, meta.get("ext", ""))
    if not os.path.exists(path):
        raise HTTPException(404)
    return stream_download(
        request, path, meta["filename"], inline=True,
        content_type=meta.get("content_type"),
        count_dir=settings.upload_dir, count_id=file_id,
    )


@router.get("/thumb/{file_id}")
@router.head("/thumb/{file_id}")
def private_thumb(request: Request, file_id: str):
    """JPEG thumbnail for the drive grid. Requires a signed-in session
    (stricter than /dl/, whose sha256 id is itself the capability): a
    thumbnail leaks what a private file looks like, so it stays behind
    the same auth as the listing that embeds it."""
    if not authed(request):
        raise HTTPException(401, "Login required")
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at"):
        raise HTTPException(404)
    thumb = thumbnail_path(file_id, payload_path(file_id, settings.upload_dir, meta.get("ext", "")))
    if thumb is None:
        raise HTTPException(404, "No thumbnail for this file")
    return FileResponse(
        thumb,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600", "X-Robots-Tag": "noindex"},
    )


@router.get("/zip/{folder_id}")
async def zip_private_folder(request: Request, folder_id: str):
    """Whole private folder as a live-streamed .zip (admin session like /api)."""
    _need_admin(request)
    name = get_private_folders().get(folder_id, {}).get("name")
    if not name:
        raise HTTPException(404, "Folder not found")
    entries = []
    for f in private_files():
        if not folder_is_within(f.get("folder"), folder_id):
            continue
        p = payload_path(f["id"], settings.upload_dir, f.get("ext", ""))
        if os.path.exists(p):
            entries.append((f["name"], p))
    if not entries:
        raise HTTPException(404, "Folder is empty")
    fname = f"{clean_name(name, 60) or 'folder'}.zip"
    start, build = zip_stream_request(entries)
    fail: list = []
    start(fail)
    return StreamingResponse(
        build(fail),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.api_route("/del/{file_id}", methods=["GET", "POST"])
async def delete_file(request: Request, file_id: str):
    """Trash one private file (recoverable from the trash bin). Permanent
    deletion is POST /api/trash/purge."""
    if not authed(request):
        if wants_html(request):
            return RedirectResponse(url="/login", status_code=303)
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    trashed = trash_file_entry(file_id)
    if wants_html(request):
        return RedirectResponse(url="/", status_code=303)
    return {"success": True, "trashed": trashed}


@router.post("/api/trash/restore")
async def trash_restore(request: Request, payload: TrashPayload):
    """Bring a trashed file/folder subtree back to the drive."""
    _need_admin(request)
    if payload.folder_id:
        if not restore_private_folder(payload.folder_id):
            raise HTTPException(404, "Trashed folder not found")
        return {"success": True, "folder_id": payload.folder_id}
    if payload.file_id:
        if not restore_file_entry(payload.file_id):
            raise HTTPException(404, "Trashed file not found")
        return {"success": True, "file_id": payload.file_id}
    raise HTTPException(400, "Provide file_id or folder_id")


@router.post("/api/trash/purge")
async def trash_purge(request: Request, payload: TrashPayload):
    """Permanently delete a trashed file/folder subtree."""
    _need_admin(request)
    if payload.folder_id:
        n = purge_private_folder(payload.folder_id)
        return {"success": True, "folder_id": payload.folder_id, "deleted_files": n}
    if payload.file_id:
        if not delete_file_entry(settings.upload_dir, payload.file_id):
            raise HTTPException(404, "File not found")
        forget_short_code(payload.file_id)
        return {"success": True, "file_id": payload.file_id}
    raise HTTPException(400, "Provide file_id or folder_id")


@router.post("/api/trash/empty")
async def trash_empty(request: Request):
    """Permanently delete everything currently in the trash."""
    _need_admin(request)
    top_folders, files = list_trash()
    n_files = 0
    for fid in top_folders:
        n_files += purge_private_folder(fid)
    for f in files:
        if delete_file_entry(settings.upload_dir, f["id"]):
            forget_short_code(f["id"])
            n_files += 1
    return {"success": True, "deleted_files": n_files, "deleted_folders": len(top_folders)}


@router.post("/api/upload/abort")
async def abort_private_upload(request: Request, payload: AbortPayload):
    """Cancel one private chunked upload: drop its staged chunks."""
    _need_admin(request)
    removed = discard_chunk_dir("priv", payload.upload_id)
    return {"success": True, "upload_id": payload.upload_id, "discarded": removed}


@router.get("/api/drive/list")
async def drive_list(request: Request):
    """One lazy page of drive file rows (HTML fragment) for list scrolling,
    search and server-side sorting. Folders render once on the page itself;
    this endpoint only pages files, in the same order the initial render
    used, so appending pages preserves the sort."""
    _need_admin(request)
    from ..ui import DRIVE_PAGE_SIZE, private_file_rows

    scope = (request.query_params.get("scope") or "private").strip()
    folder = (request.query_params.get("folder") or "").strip()
    q = (request.query_params.get("q") or "").strip().lower()
    sort_by = (request.query_params.get("sort_by") or "time").strip()
    sort_dir = (request.query_params.get("sort_dir") or "desc").strip()
    try:
        offset = max(0, int(request.query_params.get("offset") or 0))
    except ValueError:
        offset = 0
    try:
        limit = int(request.query_params.get("limit") or DRIVE_PAGE_SIZE)
    except ValueError:
        limit = DRIVE_PAGE_SIZE
    limit = max(1, min(limit, 200))
    base = base_url(request)
    lang = lang_for(request)
    if scope == "public":
        files = public_files()
        for f in files:
            f["bytes"] = f.get("size", 0)
            f["dl"] = (
                f"{base}/dl/pub/{f['folder_id']}/{f['id']}" if f.get("folder_id") else f"{base}/dl/s/{f['id']}"
            )
            f["delete_url"] = f"{base}/delpub/{f['id']}?folder={f.get('folder_id') or ''}"
            f["delete_post"] = True
            f["rename_post"] = 1
    else:
        scope = "private"
        folders = get_private_folders()
        if folder not in folders:
            folder = ""
        files = [f for f in private_files() if (f.get("folder") or "") == folder]
        for f in files:
            f["delete_post"] = True
    if q:
        files = [f for f in files if q in str(f.get("name", "")).lower()]
    reverse = sort_dir != "asc"
    if sort_by == "name":
        files.sort(key=lambda f: str(f.get("name", "")).lower(), reverse=reverse)
    elif sort_by == "size":
        files.sort(key=lambda f: int(f.get("bytes", f.get("size", 0)) or 0), reverse=reverse)
    else:
        files.sort(key=lambda f: float(f.get("ctime", 0) or 0), reverse=reverse)
    total = len(files)
    page_files = files[offset:offset + limit]
    html_rows = private_file_rows(lang, page_files, base, scope=scope, wrap=False)
    return {
        "html": html_rows,
        "offset": offset,
        "next_offset": offset + len(page_files),
        "has_more": offset + len(page_files) < total,
        "total": total,
    }


@router.get("/SF-Pro.ttf")
async def font():
    if os.path.exists("SF-Pro.ttf"):
        return FileResponse("SF-Pro.ttf")
    raise HTTPException(404)
