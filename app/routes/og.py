"""OpenGraph card images.

`/og.png` is the site card; `/og/f/<folder_id>.png` and `/og/s/<token>.png`
render a GitHub-style card with that folder's name, a short zh-TW description
and the folder's stats and file-type mix, so shared links get a useful preview
instead of a generic logo.
"""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import og
from ..ui import _site_origin
from .public_api import _folder_gate
from ..storage import (
    get_private_folders,
    get_share,
    private_files,
    public_folder_files,
    public_folder_name,
)

router = APIRouter()


def _footer() -> str:
    return urlparse(_site_origin()).netloc or "file.chiuhuang.dev"


def _png(data: bytes, cache_control: str = "private, no-store") -> Response:
    return Response(content=data, media_type="image/png", headers={
        "Cache-Control": cache_control, "X-Robots-Tag": "noindex",
    })


def _stats(files: list[dict]) -> list[tuple[str, str]]:
    if not files:
        return []
    total = sum(og.size_of(f) for f in files)
    return [
        (str(len(files)), "檔案"),
        (og.human_size(total), "大小"),
        (str(og.type_count(files)), "類型"),
    ]


def _cache_key(files: list[dict]) -> tuple:
    return tuple((str(f.get("name") or ""), og.size_of(f)) for f in files)


@router.get("/og.png")
def site_card():
    # The landing page is public; its card must not summarize unlisted uploads.
    key = ("site", _footer())
    png = og.cached(
        key,
        lambda: og.render(
            "丟檔案，拿連結。",
            "免註冊、免安裝，上傳後立刻取得永久連結。",
            badge="CD",
            footer=_footer(),
            pills=["免註冊", "永久連結", "到期設定"],
        ),
    )
    return _png(png, "public, max-age=3600")


@router.get("/og/f/{folder_id}.png")
def folder_card(request: Request, folder_id: str):
    gate = _folder_gate(request, folder_id)
    perm = gate["perm"]
    visible = perm != "upload"  # Always render the visitor's view, even for owners.
    files = public_folder_files(folder_id) if visible else []
    name = public_folder_name(folder_id) or "共用資料夾"
    desc = (
        "公開資料夾，任何人都能檢視與下載。"
        if visible
        else "僅限上傳，只有擁有者看得到內容。"
    )
    key = ("f", folder_id, name, perm, _cache_key(files))
    png = og.cached(
        key,
        lambda: og.render(
            name,
            desc,
            stats=_stats(files),
            files=files,
            badge="folder",
            footer=_footer(),
        ),
    )
    return _png(png)


@router.get("/og/s/{token}.png")
def share_card(token: str):
    share = get_share(token)
    if not share:
        raise HTTPException(404, "Share not found")
    meta = get_private_folders().get(share["folder_id"])
    if not meta:
        raise HTTPException(404, "Folder not found")
    mode = share.get("mode", "view")
    visible = mode in ("view", "both")
    files = [f for f in private_files() if f.get("folder") == share["folder_id"]] if visible else []
    name = meta.get("name") or "共用資料夾"
    desc = (
        "分享給你的資料夾，可直接檢視與下載。"
        if visible
        else "僅限上傳，只有擁有者看得到內容。"
    )
    key = ("s", token, name, mode, _cache_key(files))
    png = og.cached(
        key,
        lambda: og.render(
            name,
            desc,
            stats=_stats(files),
            files=files,
            badge="folder",
            footer=_footer(),
        ),
    )
    return _png(png)
