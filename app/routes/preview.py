"""Full-page preview viewer (Google-Drive style): a dark page with the
media centered, prev/next arrows inside the same folder, and keyboard
navigation. Reached from the eye button, thumbnails and double-clicking
a row — replaces the old in-page dialog that streamed the raw file into
an iframe.
"""

from __future__ import annotations

import html
import json
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from ..auth import authed
from ..config import settings
from ..i18n import lang_for, t
from ..negotiation import wants_html
from ..storage import (
    entry_meta,
    folder_is_within,
    get_share,
    private_files,
    public_file_by_id,
    public_folder_dir,
    public_folder_files,
    validate_file_id,
)
from ..ui import fmt_size, fmt_time, page
from ..urls import base_url
from .public_api import _folder_gate

router = APIRouter()

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".svg", ".ico", ".psd", ".tif", ".tiff"}
_VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".3gp", ".ogv", ".ts", ".mts", ".m2ts"}
_AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".oga", ".opus"}
_FRAME_EXTS = {".pdf", ".txt", ".md", ".log", ".json", ".xml", ".csv", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".py", ".js", ".ts", ".html", ".htm", ".css"}


def _kind(meta: dict, name: str) -> str:
    ext = os.path.splitext(name or "")[1].lower() or str(meta.get("ext") or "").lower()
    ctype = str(meta.get("content_type") or "").lower()
    if ext in _IMAGE_EXTS or ctype.startswith("image/"):
        return "image"
    if ext in _VIDEO_EXTS or ctype.startswith("video/"):
        return "video"
    if ext in _AUDIO_EXTS or ctype.startswith("audio/"):
        return "audio"
    if ext in _FRAME_EXTS or ctype in ("application/pdf", "text/plain", "text/markdown"):
        return "frame"
    return "none"


def _render(
    request: Request,
    *,
    name: str,
    meta: dict,
    media_src: str,
    download_url: str,
    back_url: str,
    siblings: list[tuple[str, str]],
    index: int,
) -> HTMLResponse:
    lang = lang_for(request)
    base = base_url(request)
    kind = _kind(meta, name)
    total = len(siblings)
    prev_url = siblings[index - 1][0] if index > 0 else ""
    next_url = siblings[index + 1][0] if index + 1 < total else ""
    counter = f" ({index + 1} / {total})" if total > 1 else ""
    size = meta.get("size") or 0
    bits = [fmt_size(size), fmt_time(meta.get("ctime", 0))]
    if int(meta.get("downloads") or 0) > 0:
        bits.append(t(lang, "dl_count", n=int(meta["downloads"])))

    if kind == "image":
        media = f'<img class="pv-media pv-img" src="{html.escape(media_src)}" alt="{html.escape(name)}">'
    elif kind == "video":
        media = f'<video class="pv-media" controls playsinline src="{html.escape(media_src)}"></video>'
    elif kind == "audio":
        media = f'<audio class="pv-media" controls src="{html.escape(media_src)}"></audio>'
    elif kind == "frame":
        media = f'<iframe class="pv-frame" src="{html.escape(media_src)}" title="{html.escape(name)}"></iframe>'
    else:
        media = (
            '<div class="pv-noprev"><mdui-icon name="description"></mdui-icon>'
            f"<p>{html.escape(t(lang, 'preview_none'))}</p>"
            f'<a href="{html.escape(download_url)}"><mdui-button icon="download">{html.escape(t(lang, "btn_download"))}</mdui-button></a></div>'
        )
    nav = ""
    if prev_url:
        nav += f'<a class="pv-nav pv-prev" href="{html.escape(prev_url)}" title="‹"><mdui-button-icon icon="chevron_left"></mdui-button-icon></a>'
    if next_url:
        nav += f'<a class="pv-nav pv-next" href="{html.escape(next_url)}" title="›"><mdui-button-icon icon="chevron_right"></mdui-button-icon></a>'
    body = f"""
<div class="pv">
  <div class="pv-head">
    <a class="pv-back" href="{html.escape(back_url)}"><mdui-icon name="arrow_back"></mdui-icon><span>{html.escape(t(lang, "preview_back"))}</span></a>
    <div class="pv-title"><span class="pv-name">{html.escape(name)}</span><span class="pv-count">{html.escape(counter)}</span></div>
    <div class="pv-actions">
      <mdui-button-icon icon="link" data-copy="{html.escape(base + download_url)}" title="{html.escape(t(lang, 'btn_copy_link'))}"></mdui-button-icon>
      <a href="{html.escape(download_url)}" title="{html.escape(t(lang, 'btn_download'))}"><mdui-button-icon icon="download"></mdui-button-icon></a>
      <a href="{html.escape(media_src)}" target="_blank" rel="noopener" title="{html.escape(t(lang, 'btn_open'))}"><mdui-button-icon icon="open_in_new"></mdui-button-icon></a>
    </div>
  </div>
  <div class="pv-stage">{nav}{media}</div>
  <div class="pv-foot">{" · ".join(html.escape(b) for b in bits if b)}</div>
  <script>
    document.addEventListener('keydown', (e) => {{
      if (e.key === 'ArrowLeft' && {json.dumps(prev_url)}) location.href = {json.dumps(prev_url)};
      else if (e.key === 'ArrowRight' && {json.dumps(next_url)}) location.href = {json.dumps(next_url)};
      else if (e.key === 'Escape') location.href = {json.dumps(back_url)};
    }});
    const pvImg = document.querySelector('.pv-img');
    if (pvImg) pvImg.addEventListener('click', () => {{
      const zoomed = pvImg.dataset.zoom === '1';
      pvImg.dataset.zoom = zoomed ? '0' : '1';
      pvImg.style.maxHeight = zoomed ? '' : 'none';
      pvImg.style.maxWidth = zoomed ? '' : 'none';
      pvImg.style.cursor = zoomed ? 'zoom-in' : 'zoom-out';
    }});
  </script>
</div>"""
    return HTMLResponse(page(name, body, active="home", authed=authed(request), lang=lang, solo=True))


def _siblings(ids_names: list[tuple[str, str]], urls: list[str], current_id: str) -> tuple[list[tuple[str, str]], int]:
    pairs = list(zip(urls, [n for _, n in ids_names]))
    for i, (fid, _) in enumerate(ids_names):
        if fid == current_id:
            return pairs, i
    return pairs[:1], 0


@router.get("/preview/{file_id}")
def preview_private(request: Request, file_id: str):
    if not authed(request):
        if wants_html(request):
            return RedirectResponse("/login", status_code=303)
        raise HTTPException(401, "Login required")
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at"):
        raise HTTPException(404)
    folder = str(meta.get("folder") or "")
    sibs = [f for f in private_files() if (f.get("folder") or "") == folder]
    ids_names = [(f["id"], f["name"]) for f in sibs]
    urls = [f"/preview/{f['id']}" for f in sibs]
    pairs, idx = _siblings(ids_names, urls, file_id)
    return _render(
        request,
        name=meta.get("filename", file_id),
        meta=meta,
        media_src=f"/view/{file_id}",
        download_url=f"/dl/{file_id}",
        back_url=f"/?folder={folder}" if folder else "/",
        siblings=pairs,
        index=idx,
    )


@router.get("/preview/pub/{folder_id}/{file_id}")
def preview_public_folder(request: Request, folder_id: str, file_id: str):
    gate = _folder_gate(request, folder_id)
    if not gate["can_read"]:
        raise HTTPException(403, "This folder is upload-only")
    validate_file_id(file_id)
    meta = entry_meta(public_folder_dir(folder_id), file_id)
    if meta is None:
        raise HTTPException(404)
    sibs = public_folder_files(folder_id)
    ids_names = [(f["id"], f["name"]) for f in sibs]
    urls = [f"/preview/pub/{folder_id}/{f['id']}" for f in sibs]
    pairs, idx = _siblings(ids_names, urls, file_id)
    return _render(
        request,
        name=meta.get("filename", file_id),
        meta=meta,
        media_src=f"/dl/pub/{folder_id}/{file_id}?preview=1",
        download_url=f"/dl/pub/{folder_id}/{file_id}",
        back_url=f"/f/{folder_id}",
        siblings=pairs,
        index=idx,
    )


@router.get("/preview/single/{file_id}")
def preview_single(request: Request, file_id: str):
    validate_file_id(file_id)
    found = public_file_by_id(file_id)
    if found is None:
        raise HTTPException(404)
    dirname, meta = found
    pub_root = os.path.realpath(settings.public_dir)
    if os.path.realpath(dirname).startswith(pub_root + os.sep):
        raise HTTPException(404)  # folder files live under /preview/pub/...
    return _render(
        request,
        name=meta.get("filename", file_id),
        meta=meta,
        media_src=f"/dl/s/{file_id}?preview=1",
        download_url=f"/dl/s/{file_id}",
        back_url="/",
        siblings=[(f"/preview/single/{file_id}", meta.get("filename", file_id))],
        index=0,
    )


@router.get("/preview/sh/{token}/{file_id}")
def preview_share(request: Request, token: str, file_id: str):
    share = get_share(token)
    if not share:
        raise HTTPException(404)
    if share.get("mode") not in ("view", "both"):
        raise HTTPException(403, "This link is upload-only")
    meta = entry_meta(settings.upload_dir, file_id)
    if meta is None or meta.get("trashed_at") or not folder_is_within(meta.get("folder"), share["folder_id"]):
        raise HTTPException(404)
    sibs = [f for f in private_files() if folder_is_within(f.get("folder"), share["folder_id"])]
    ids_names = [(f["id"], f["name"]) for f in sibs]
    urls = [f"/preview/sh/{token}/{f['id']}" for f in sibs]
    pairs, idx = _siblings(ids_names, urls, file_id)
    return _render(
        request,
        name=meta.get("filename", file_id),
        meta=meta,
        media_src=f"/dl/sh/{token}/{file_id}?preview=1",
        download_url=f"/dl/sh/{token}/{file_id}",
        back_url=f"/s/{token}",
        siblings=pairs,
        index=idx,
    )
