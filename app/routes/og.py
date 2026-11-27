"""OpenGraph card images.

`/og.png` is the site card; `/og/f/<folder_id>.png` and `/og/s/<token>.png`
render a GitHub-style card with that folder's name, recent files and
file-type mix so shared links get a useful preview instead of a generic logo.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import og
from .public_api import _folder_gate
from ..storage import (
    get_private_folders,
    get_share,
    private_files,
    public_folder_files,
    public_folder_name,
)

router = APIRouter()


def _png(data: bytes, cache_control: str = "private, no-store") -> Response:
    return Response(content=data, media_type="image/png", headers={
        "Cache-Control": cache_control, "X-Robots-Tag": "noindex",
    })


@router.get("/og.png")
def site_card():
    png = og.cached(
        ("site",),
        lambda: og.render(
            title="Drop a file, get a link.",
            subtitle="Anonymous file sharing for quick handoffs — no account, permanent links, optional expiry.",
            badge="CD",
            pill="No account needed",
            empty_hint="Drop files to start",
            empty_sub="Every upload gets a permanent link",
        ),
    )
    return _png(png, "public, max-age=3600")


def _cache_key(files: list[dict]) -> tuple:
    return tuple((str(f.get("name") or ""), og._bytes_of(f)) for f in files)


@router.get("/og/f/{folder_id}.png")
def folder_card(request: Request, folder_id: str):
    gate = _folder_gate(request, folder_id)
    perm = gate["perm"]
    visible = perm != "upload"  # Always render the visitor's view, even for owners.
    files = public_folder_files(folder_id) if visible else []
    name = public_folder_name(folder_id) or "Shared folder"
    pill = {"readonly": "View only", "upload": "Upload only", "both": "View & upload"}[perm]
    subtitle = "Public folder" if visible else "Collect files with this link"
    hint = "No files yet" if visible else "Drop files to add them"
    sub = "" if visible else "Only the owner can see the contents"
    can_drop = perm in ("upload", "both")
    key = ("f", folder_id, name, pill, _cache_key(files))
    png = og.cached(
        key,
        lambda: og.render(
            title=name,
            subtitle=subtitle,
            files=files,
            badge="folder",
            pill=pill,
            empty_hint=hint,
            empty_sub=sub,
            drop=can_drop,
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
    name = meta.get("name") or "Shared folder"
    pill = {"view": "View only", "upload": "Upload only", "both": "View & upload"}.get(mode, "Shared")
    subtitle = "Shared folder" if visible else "Collect files with this link"
    hint = "No files yet" if visible else "Drop files to add them"
    sub = "" if visible else "Only the owner can see the contents"
    can_drop = mode in ("upload", "both")
    key = ("s", token, name, pill, _cache_key(files))
    png = og.cached(
        key,
        lambda: og.render(
            title=name,
            subtitle=subtitle,
            files=files,
            badge="folder",
            pill=pill,
            empty_hint=hint,
            empty_sub=sub,
            drop=can_drop,
        ),
    )
    return _png(png)
