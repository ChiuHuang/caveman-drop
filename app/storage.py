"""Filesystem storage helpers shared by all routes.

File ids are the sha256 of the file's bytes, so the same content always lands on
the same id and the same blob in the bin store (settings.bin_dir) — uploading it
twice costs one metadata entry, not a second copy. Folder ids stay UUIDs.
Payloads written before this scheme (UUID file ids) are still served, so old
links keep working.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import string
import threading
import time
from urllib.parse import urlparse
from collections import defaultdict, deque
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from .config import settings
from .thumbs import preview_jpeg_path

PUBLIC_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
HASH_ID_RE = re.compile(r"^[0-9a-f]{64}$")
# Short share codes: the shortest unique prefix of the sha256, 6 chars unless a
# different file already starts with the same 6, then 7, and so on.
MIN_CODE = 6
MAX_CODE = 12
CODE_RE = re.compile(r"^[0-9a-f]{6,64}$")
# Private capability links live on an obscure per-file subdomain
# (userc<random>ntent.<parent>) with a random 5-char code in the path, so both
# the domain and the code have to be guessed before the file_id matters.
PRIVATE_CODE_LEN = 5
# Private-link subdomains are userc<single infix>ntent.<parent> where the
# infix is one character: any letter a-z, or 0 (usercontent, userc0ntent,
# usercantent, usercuntent, ...). No multi-char gibberish infixes.
PRIVATE_HOST_INFIXES = tuple("abcdefghijklmnopqrstuvwxyz0")
_CODE_ALPHABET = string.ascii_lowercase + string.digits
PRIVATE_CODE_RE = re.compile(r"^[a-z0-9]{%d}$" % PRIVATE_CODE_LEN)
_index_lock = threading.Lock()

_upload_log: dict[str, list[float]] = defaultdict(list)
_public_folder_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

# Bandwidth accounting (sliding windows) + chunk helpers.
_bw_bytes: dict[str, deque] = defaultdict(deque)  # "ip:<ip>" / "folder:<id>" -> [(ts, bytes)]
_bw_folders: dict[str, deque] = defaultdict(deque)  # ip -> [(ts, folder_id)]
_pace_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_pace_next: dict[str, float] = {}
MAX_CHUNK_BYTES = 32 * 1024 * 1024


def _bw_window() -> float:
    return float(settings.bw_window_seconds)


def _prune(dq: deque, now: float, window: float | None = None) -> None:
    if window is None:
        window = _bw_window()
    while dq and now - dq[0][0] > window:
        dq.popleft()


def bw_record(ip: str, folder_id: str | None, nbytes: int) -> None:
    """Record uploaded bytes for an IP (and folder, if known)."""
    now = time.time()
    dq = _bw_bytes[f"ip:{ip}"]
    dq.append((now, nbytes))
    _prune(dq, now)
    if folder_id:
        fdq = _bw_bytes[f"folder:{folder_id}"]
        fdq.append((now, nbytes))
        _prune(fdq, now)
        touch = _bw_folders[ip]
        touch.append((now, folder_id))
        _prune(touch, now)


def bw_total(key: str) -> int:
    now = time.time()
    dq = _bw_bytes[key]
    _prune(dq, now)
    return sum(b for _, b in dq)


def client_ip(request: Request) -> str:
    """Real client IP: CF-Connecting-IP, else X-Forwarded-For, else peer."""
    cf = (request.headers.get("cf-connecting-ip") or "").strip()
    if cf:
        return cf.split(",")[0].strip()
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _tier_mbps(total_bytes: int, soft_bytes: int, tier_gb: int, tier_mbps: int,
               max_mbps: int, min_mbps: int) -> int | None:
    """Full speed (None) up to the soft cap, then max_mbps dropping
    tier_mbps per tier_gb of window traffic, floored at min_mbps."""
    if max_mbps <= 0 or total_bytes <= soft_bytes:
        return None
    step = total_bytes // max(1, tier_gb * 1024**3)
    return max(int(max_mbps - step * tier_mbps), min_mbps)


def throttle_mbps_for(ip_bytes: int) -> int | None:
    """90 past the soft cap, -10 per extra GB, floor 40."""
    return _tier_mbps(ip_bytes, settings.bw_ip_soft_bytes, settings.bw_tier_gb,
                      settings.bw_tier_mbps, settings.throttle_max_mbps,
                      settings.throttle_min_mbps)


# Download bytes per IP in the same sliding window (separate deque from
# the upload one so the two policies tier independently).
_dl_bw_bytes: dict[str, deque] = defaultdict(deque)


def dl_record(ip: str, nbytes: int) -> None:
    now = time.time()
    dq = _dl_bw_bytes[ip]
    dq.append((now, nbytes))
    _prune(dq, now, float(settings.download_window_seconds))


def dl_total(ip: str) -> int:
    now = time.time()
    dq = _dl_bw_bytes[ip]
    _prune(dq, now, float(settings.download_window_seconds))
    return sum(b for _, b in dq)


_gdl_bw_bytes: deque = deque()


def gdl_record(nbytes: int) -> None:
    now = time.time()
    _gdl_bw_bytes.append((now, nbytes))
    _prune(_gdl_bw_bytes, now, float(settings.download_window_seconds))


def gdl_total() -> int:
    now = time.time()
    _prune(_gdl_bw_bytes, now, float(settings.download_window_seconds))
    return sum(b for _, b in _gdl_bw_bytes)


def global_download_mbps() -> int | None:
    """Server-wide download ceiling right now (None = disabled).

    Spike (DOWNLOAD_GLOBAL_SPIKE_MBPS) while the window's byte budget
    lasts -- the average budget plus (spike-average) for
    DOWNLOAD_GLOBAL_SPIKE_SECONDS -- then the sustained average.
    The window slides continuously, so the allowance auto-renews.
    """
    avg = settings.download_global_avg_mbps
    if avg <= 0:
        return None
    spike = max(settings.download_global_spike_mbps, avg)
    avg_bps = avg * 1_000_000 / 8
    spike_bps = spike * 1_000_000 / 8
    window = float(settings.download_window_seconds)
    spike_budget = avg_bps * window + (spike_bps - avg_bps) * settings.download_global_spike_seconds
    if gdl_total() <= spike_budget:
        return spike
    return avg


def download_mbps_for(ip: str, file_size: int | None = None) -> int | None:
    """Current dynamic download tier for an IP (None = full speed).

    Small files (whole file within DOWNLOAD_SMALL_FILE_MAX_MB) start
    from DOWNLOAD_SMALL_FILE_MBPS instead of the normal max, then follow
    the same tier steps down to the same floor as window usage grows.
    """
    max_mbps = settings.download_throttle_max_mbps
    if (file_size is not None and settings.download_small_file_mbps > 0
            and file_size <= settings.download_small_file_max_mb * 1024**2):
        max_mbps = settings.download_small_file_mbps
    return _tier_mbps(dl_total(ip), settings.download_ip_soft_bytes,
                      settings.download_tier_gb, settings.download_tier_mbps,
                      max_mbps, settings.download_throttle_min_mbps)


def bw_status(ip: str, folder_id: str | None = None) -> dict[str, Any]:
    """Bandwidth verdict: full speed, or throttled with a target Mbps."""
    ip_b = bw_total(f"ip:{ip}")
    folder_b = bw_total(f"folder:{folder_id}") if folder_id else 0
    now = time.time()
    touch = _bw_folders[ip]
    _prune(touch, now)
    folders = len({f for _, f in touch})
    mbps = throttle_mbps_for(ip_b)
    if folders > settings.bw_folders_per_window and mbps is None:
        mbps = settings.throttle_max_mbps
    if folder_b > settings.bw_folder_hard_bytes:
        mbps = settings.throttle_min_mbps if mbps is None else min(mbps, settings.throttle_min_mbps)
    throttled = mbps is not None
    return {
        "throttled": throttled,
        "throttle_mbps": mbps,
        "threads": 16,
        "ip_bytes_per_min": ip_b,
        "folder_bytes_per_min": folder_b,
        "folders_per_min": folders,
    }


async def bw_pace(ip: str, nbytes: int, mbps: int | None) -> None:
    """Cap aggregate throughput at mbps via a shared per-IP reservation queue."""
    if not mbps or nbytes <= 0:
        return
    rate = mbps * 1_000_000 / 8
    lock = _pace_locks[ip]
    async with lock:
        now = asyncio.get_running_loop().time()
        slot = max(_pace_next.get(ip, now), now) + nbytes / rate
        if len(_pace_next) > 10000:
            _pace_next.clear()
        _pace_next[ip] = slot
        delay = slot - now
    if delay > 0:
        await asyncio.sleep(delay)


# ---- public-download policy: per-file count + per-IP speed ----

_download_lock = threading.Lock()


def _download_exempt(request: Request, dirname: str, meta: dict[str, Any], folder_id: str | None) -> bool:
    """True when neither the count limit nor the speed cap applies.

    Password-uploaded files are exempt: everything in the private upload
    area, and public entries uploaded while signed in (meta auth_upload).
    A signed-in requester downloading is the owner fetching their own
    files, so that is exempt too. Folders listed in
    DOWNLOAD_EXEMPT_FOLDERS (e.g. a CDN folder fed by CI through the
    anonymous chunk API) are exempt as a whole, as is any folder whose
    per-folder download limit was set to 0 (unlimited) from the admin
    page / POST /api/public/folder/download-limit.
    """
    try:
        if os.path.realpath(dirname) == os.path.realpath(settings.upload_dir):
            return True
        if request.session.get("auth"):
            return True
    except Exception:
        pass
    if meta.get("auth_upload"):
        return True
    if folder_id and folder_id in settings.download_exempt_folders:
        return True
    return public_folder_download_limit(folder_id) == 0


def download_gate(
    request: Request,
    dirname: str,
    file_id: str,
    meta: dict[str, Any],
    folder_id: str | None = None,
) -> bool:
    """Count one public download; 410 once the effective limit is reached.

    The effective limit is the folder's own download_limit (folder.json)
    when set, else DOWNLOAD_MAX_COUNT. A folder limit of 0 (unlimited)
    never reaches here: _download_exempt already returned True.

    HEAD never counts. Returns True when the download is exempt (no
    counting, no speed cap). The counter persists in the entry sidecar
    (meta["downloads"]) and is re-read under a lock so concurrent
    downloads of the same file do not lose increments.
    """
    if _download_exempt(request, dirname, meta, folder_id):
        return True
    if (request.method or "").upper() == "HEAD":
        return False
    cap = effective_download_limit(folder_id)
    with _download_lock:
        fresh = entry_meta(dirname, file_id) or meta
        count = int(fresh.get("downloads") or 0)
        if cap > 0 and count >= cap:
            raise HTTPException(
                410,
                f"Download limit reached for this file ({cap} downloads)",
            )
        fresh["downloads"] = count + 1
        save_entry(dirname, file_id, fresh)
    return False


def download_capped(request: Request, dirname: str, meta: dict[str, Any], folder_id: str | None = None) -> bool:
    """Read-only twin of download_gate's cap check, for thumbnails: True
    when this request would hit the download limit. Never increments, so
    serving previews cannot burn (or dodge) the counter."""
    if _download_exempt(request, dirname, meta, folder_id):
        return False
    cap = effective_download_limit(folder_id)
    return cap > 0 and int(meta.get("downloads") or 0) >= cap


def download_analytics(limit_top: int = 50) -> dict[str, Any]:
    """All download-policy data for the stats page: policy, totals, the
    most-downloaded public files, and per-folder aggregates. Exempt
    files (password-uploaded or in an exempt folder) are flagged, never
    counted: their stored counter stays at whatever it was (0)."""
    files = public_files()
    exempt_folders = set(settings.download_exempt_folders)
    # folder_id -> raw per-folder limit (None = inherit global, 0 = unlimited)
    folder_limits: dict[str, int | None] = {}

    def _folder_limit(fid: str) -> int | None:
        if fid and fid not in folder_limits:
            folder_limits[fid] = public_folder_download_limit(fid)
        return folder_limits.get(fid)

    def _eff_limit(f: dict[str, Any]) -> int:
        raw = _folder_limit(f.get("folder_id", ""))
        return settings.download_max_count if raw is None else raw

    def _exempt(f: dict[str, Any]) -> bool:
        if bool(f.get("auth_upload")) or f.get("folder_id", "") in exempt_folders:
            return True
        return _folder_limit(f.get("folder_id", "")) == 0

    top = []
    folders: dict[str, dict[str, Any]] = {}
    total_downloads = 0
    total_bandwidth = 0
    total_streams = 0
    at_limit = 0
    never = 0
    for f in files:
        dl = int(f.get("downloads") or 0)
        bw = int(f.get("bandwidth") or 0)
        st = int(f.get("streams") or 0)
        ex = _exempt(f)
        eff = _eff_limit(f)
        total_downloads += dl
        total_bandwidth += bw
        total_streams += st
        if eff > 0 and not ex and dl >= eff:
            at_limit += 1
        if dl == 0:
            never += 1
        top.append({
            "id": f["id"], "name": f.get("name", f["id"]),
            "downloads": dl, "bandwidth": bw, "streams": st, "size": f.get("size", 0),
            "folder_id": f.get("folder_id", ""), "folder_name": f.get("folder_name", ""),
            "ctime": f.get("ctime", 0), "exempt": ex, "download_limit": eff,
        })
        key = f.get("folder_id", "") or "(single)"
        agg = folders.setdefault(key, {
            "folder_id": f.get("folder_id", ""), "name": f.get("folder_name", "") or key,
            "files": 0, "downloads": 0, "bandwidth": 0, "streams": 0, "bytes": 0,
            "download_limit": _folder_limit(f.get("folder_id", "")),
        })
        agg["files"] += 1
        agg["downloads"] += dl
        agg["bandwidth"] += bw
        agg["streams"] += st
        agg["bytes"] += int(f.get("size") or 0)
    top.sort(key=lambda x: x["downloads"], reverse=True)
    folder_rows = sorted(folders.values(), key=lambda x: x["downloads"], reverse=True)
    return {
        "policy": {
            "max_downloads_per_file": settings.download_max_count,
            "ip_soft_mb": settings.download_ip_soft_bytes // 1024**2,
            "window_seconds": settings.download_window_seconds,
            "tier_gb": settings.download_tier_gb,
            "tier_mbps": settings.download_tier_mbps,
            "throttle_max_mbps": settings.download_throttle_max_mbps,
            "throttle_min_mbps": settings.download_throttle_min_mbps,
            "small_file_max_mb": settings.download_small_file_max_mb,
            "small_file_mbps": settings.download_small_file_mbps,
            "global_avg_mbps": settings.download_global_avg_mbps,
            "global_spike_mbps": settings.download_global_spike_mbps,
            "global_spike_seconds": settings.download_global_spike_seconds,
            # env-exempt folders plus folders un-limited per-folder (limit 0)
            "exempt_folders": sorted(
                exempt_folders | {fid for fid, lim in folder_limits.items() if lim == 0}
            ),
            # folders with an explicit per-folder limit (0 = unlimited);
            # folders inheriting the global default are omitted
            "folder_download_limits": {
                fid: lim for fid, lim in sorted(folder_limits.items()) if lim is not None
            },
        },
        "totals": {
            "public_files": len(files),
            "public_bytes": sum(int(f.get("size") or 0) for f in files),
            "total_downloads": total_downloads,
            "total_bandwidth_bytes": total_bandwidth,
            "total_streams": total_streams,
            "files_at_limit": at_limit,
            "files_never_downloaded": never,
            "private_files": len(private_files()),
        },
        "top_files": top[:max(1, limit_top)],
        "folders": folder_rows,
    }


def record_served(dirname: str | None, file_id: str | None, nbytes: int, stream: bool = False) -> None:
    """Persist actual bytes served for one file (meta bandwidth), and
    count preview/stream serves separately (meta streams). Called when
    a response finishes or aborts, with the bytes that really left --
    partial range/abort deliveries count only what was sent. Applies
    to every file, exempt ones included: this is accounting, not
    enforcement."""
    if not dirname or not file_id:
        return
    with _download_lock:
        meta = entry_meta(dirname, file_id)
        if meta is None:
            return
        meta["bandwidth"] = int(meta.get("bandwidth") or 0) + int(nbytes or 0)
        if stream:
            meta["streams"] = int(meta.get("streams") or 0) + 1
        save_entry(dirname, file_id, meta)


def download_throttle(request: Request, exempt: bool) -> str | None:
    """IP to pace this download for (dynamically tiered), or None when
    uncapped: exempt files/requesters, HEAD, or throttling disabled."""
    if exempt or settings.download_throttle_max_mbps <= 0:
        return None
    if (request.method or "").upper() == "HEAD":
        return None
    return client_ip(request)


def check_rate_limit(ip: str) -> None:
    now = time.time()
    log = _upload_log[ip]
    while log and now - log[0] > settings.rate_limit_window:
        log.pop(0)
    if len(log) >= settings.rate_limit_max_uploads:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded: max {settings.rate_limit_max_uploads} "
                f"uploads/hour per IP"
            ),
        )
    log.append(now)


def validate_public_id(value: str, label: str = "id") -> None:
    if not PUBLIC_ID_RE.fullmatch(value or ""):
        raise HTTPException(400, f"Invalid public {label}")


def validate_file_id(value: str) -> None:
    """sha256 file id, or a legacy UUID id from before content addressing."""
    value = value or ""
    if not HASH_ID_RE.fullmatch(value) and not PUBLIC_ID_RE.fullmatch(value):
        raise HTTPException(400, "Invalid public file id")


# ---- content-addressed blob store (bin/) ----


def bin_path(file_id: str) -> str:
    """Where the bytes of `file_id` live. Two-level fanout keeps dirs small."""
    validate_file_id(file_id)
    if not HASH_ID_RE.fullmatch(file_id):
        raise HTTPException(400, "Not a content id")
    return os.path.join(settings.bin_dir, file_id[:2], file_id[2:4], file_id)


def payload_path(file_id: str, legacy_dir: str, ext: str = "") -> str:
    """Blob for a new-style id, or the old in-folder copy for a legacy UUID id."""
    if HASH_ID_RE.fullmatch(file_id or ""):
        return bin_path(file_id)
    validate_file_id(file_id)
    return os.path.join(legacy_dir, file_id + (ext or ""))


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def store_blob(src: str, known_hash: str | None = None) -> str:
    """Move `src` into the bin store under its sha256. Same bytes twice = one copy."""
    file_id = known_hash or file_sha256(src)
    target = bin_path(file_id)
    if os.path.exists(target):
        os.remove(src)  # already stored — don't keep a second copy
        return file_id
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        os.replace(src, target)
    except OSError:  # different filesystem (tmp mounted elsewhere)
        shutil.move(src, target)
    return file_id


def blob_referenced(file_id: str) -> bool:
    """True if any metadata entry still points at this blob."""
    if not HASH_ID_RE.fullmatch(file_id or ""):
        return False
    roots = (settings.public_dir, settings.single_dir, settings.upload_dir)
    for root in roots:
        for dirpath, _, names in os.walk(root):
            for fn in names:
                if fn != file_id + ".json":
                    continue
                try:
                    with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
                        if json.load(f):
                            return True
                except (OSError, ValueError):
                    return True
    return False


def drop_blob(file_id: str) -> bool:
    """Delete a blob once nothing references it. True if bytes were removed."""
    if not HASH_ID_RE.fullmatch(file_id or "") or blob_referenced(file_id):
        return False
    try:
        os.remove(bin_path(file_id))
        return True
    except OSError:
        return False


def validate_upload_id(value: str) -> None:
    if not PUBLIC_ID_RE.fullmatch(value or ""):
        raise HTTPException(400, "Invalid upload id")


# ---- short share codes (catbox-style /usercontent/<code>.<ext>) ----


def _index_path() -> str:
    return os.path.join(settings.bin_dir, "short_index.json")


def _scan_public_hashes() -> dict[str, str]:
    """Every public sha256 on disk — the source of truth when the index is lost."""
    found: dict[str, str] = {}
    roots = [settings.single_dir] + [
        os.path.join(settings.public_dir, d) for d in listdir_safe(settings.public_dir)
    ]
    for root in roots:
        for fn in listdir_safe(root):
            if fn.endswith(".json") and HASH_ID_RE.fullmatch(fn[:-5]):
                found[fn[:-5]] = ""
    return found


def listdir_safe(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _load_index() -> dict[str, Any]:
    try:
        with open(_index_path(), encoding="utf-8") as f:
            data = json.load(f)
        codes = {str(k): str(v) for k, v in (data.get("codes") or {}).items()}
        hashes = {str(k): str(v) for k, v in (data.get("hashes") or {}).items()}
        private_links = {
            str(k): {"host": str((v or {}).get("host", "")), "code": str((v or {}).get("code", ""))}
            for k, v in (data.get("private_links") or {}).items()
        }
        private_lookup = {
            str(k): str(v) for k, v in (data.get("private_lookup") or {}).items()
        }
        if not codes and not hashes:
            raise ValueError
        return {
            "codes": codes,
            "hashes": hashes,
            "private_links": private_links,
            "private_lookup": private_lookup,
        }
    except (OSError, ValueError, AttributeError):
        hashes = _scan_public_hashes()
        return {"codes": {}, "hashes": hashes, "private_links": {}, "private_lookup": {}}


def _save_index(idx: dict[str, dict[str, str]]) -> None:
    tmp = _index_path() + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f)
        os.replace(tmp, _index_path())
    except OSError:
        pass


def short_code(file_id: str) -> str:
    """Shortest unique prefix of this file's id, assigned on first use.

    Two different files that share their first 6 characters get 7, then 8 …
    whichever length is actually unique; past MAX_CODE the full id is used.
    """
    if not HASH_ID_RE.fullmatch(file_id or ""):
        return ""
    with _index_lock:
        idx = _load_index()
        code = idx["hashes"].get(file_id)
        if code:
            return code
        known = list(idx["hashes"])
        code = file_id
        for n in range(MIN_CODE, MAX_CODE + 1):
            cand = file_id[:n]
            if not any(h != file_id and h.startswith(cand) for h in known):
                code = cand
                break
        idx["hashes"][file_id] = code
        idx["codes"][code] = file_id
        _save_index(idx)
        return code


def resolve_short_code(code: str) -> str | None:
    """Public file_id behind a short code. Exact match only — no scanning, so
    random codes can't be used to burn CPU. The full 64-char id works too."""
    code = (code or "").strip().lower()
    if not CODE_RE.fullmatch(code):
        return None
    with _index_lock:
        hit = _load_index()["codes"].get(code)
    if hit:
        return hit
    return code if len(code) == 64 else None


def _random_token(n: int) -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(n))


def _private_host_allowed(host: str, parent: str) -> bool:
    """True only for userc<one allowed infix>ntent.<parent> subdomains."""
    if not parent or not host.endswith("." + parent):
        return False
    label = host[: -(len(parent) + 1)]
    return (
        len(label) == 11
        and label.startswith("userc")
        and label.endswith("ntent")
        and label[5] in PRIVATE_HOST_INFIXES
    )


def _mint_private_host(parent: str) -> str:
    return f"userc{secrets.choice(PRIVATE_HOST_INFIXES)}ntent.{parent}"


def private_link(file_id: str, parent_domain: str) -> tuple[str, str]:
    """Obscure capability link parts for a private file: (host, code).

    The host is userc<allowed infix>ntent.<parent_domain> (wildcard DNS makes
    any such subdomain reach this app) and the code is a random 5 chars.
    Minted once per file and persisted in the short-code index; links minted
    under older random-infix hosts are migrated (same code, allowed host).
    """
    parent_domain = (parent_domain or "").strip().lower().strip(".")
    if not file_id or not parent_domain:
        return "", ""
    with _index_lock:
        idx = _load_index()
        hit = idx["private_links"].get(file_id)
        if hit and hit.get("host") and hit.get("code"):
            if _private_host_allowed(hit["host"], parent_domain):
                return hit["host"], hit["code"]
            old_key = f"{hit['host']}/{hit['code']}"
            for _ in range(100):
                host = _mint_private_host(parent_domain)
                key = f"{host}/{hit['code']}"
                if idx["private_lookup"].get(key) in (None, file_id):
                    idx["private_lookup"].pop(old_key, None)
                    idx["private_lookup"][key] = file_id
                    idx["private_links"][file_id] = {"host": host, "code": hit["code"]}
                    _save_index(idx)
                    return host, hit["code"]
            return "", ""
        for _ in range(100):
            host = _mint_private_host(parent_domain)
            code = _random_token(PRIVATE_CODE_LEN)
            key = f"{host}/{code}"
            if key in idx["private_lookup"] or code in idx["codes"]:
                continue
            idx["private_links"][file_id] = {"host": host, "code": code}
            idx["private_lookup"][key] = file_id
            _save_index(idx)
            return host, code
    return "", ""


def _private_parent_domain() -> str:
    """Parent domain for obscure private-link subdomains.

    Derived from USERCONTENT_HOST (usercontent.qiuhuang.dev -> qiuhuang.dev),
    falling back to the public base URL's host. Empty when neither is known.
    """
    host = (settings.usercontent_host or "").strip()
    if not host:
        host = urlparse(settings.public_base_url or "").netloc
    host = host.split(":")[0].strip().lower()
    return host.split(".", 1)[1] if "." in host else ""


def private_links_for(file_ids: list[str]) -> dict[str, tuple[str, str]]:
    """Batch-mint obscure private links: {file_id: (host, code)}."""
    parent = _private_parent_domain()
    if not parent:
        return {}
    out: dict[str, tuple[str, str]] = {}
    with _index_lock:
        idx = _load_index()
        changed = False
        for fid in dict.fromkeys(file_ids):
            if not fid:
                continue
            hit = idx["private_links"].get(fid)
            if hit and hit.get("host") and hit.get("code"):
                if _private_host_allowed(hit["host"], parent):
                    out[fid] = (hit["host"], hit["code"])
                    continue
                # Migrate pre-whitelist hosts: same code, allowed host.
                old_key = f"{hit['host']}/{hit['code']}"
                for _ in range(100):
                    host = _mint_private_host(parent)
                    key = f"{host}/{hit['code']}"
                    if idx["private_lookup"].get(key) in (None, fid):
                        idx["private_lookup"].pop(old_key, None)
                        idx["private_lookup"][key] = fid
                        idx["private_links"][fid] = {"host": host, "code": hit["code"]}
                        out[fid] = (host, hit["code"])
                        changed = True
                        break
                continue
            for _ in range(100):
                host = _mint_private_host(parent)
                code = _random_token(PRIVATE_CODE_LEN)
                key = f"{host}/{code}"
                if key in idx["private_lookup"] or code in idx["codes"]:
                    continue
                idx["private_links"][fid] = {"host": host, "code": code}
                idx["private_lookup"][key] = fid
                out[fid] = (host, code)
                changed = True
                break
        if changed:
            _save_index(idx)
    return out


def resolve_private_link(host: str, code: str) -> str | None:
    """file_id behind an obscure private link. Host and code must match exactly,
    and the host must be one of the allowed userc<infix>ntent spellings.

    Requests arriving via the usercontent vhost have their Host rewritten to
    the main app host upstream, so those two names are treated as equivalent
    when looking up a link minted on usercontent.<parent>.
    """
    host = (host or "").strip().lower().split(":")[0]
    code = (code or "").strip().lower()
    if not host or not PRIVATE_CODE_RE.fullmatch(code):
        return None
    uc = (settings.usercontent_host or "").strip().lower()
    main = (urlparse(settings.public_base_url or "").netloc or "file.chiuhuang.dev").strip().lower()
    candidates = [uc, main] if host in (uc, main) and uc else [host]
    with _index_lock:
        lookup = _load_index()["private_lookup"]
        for cand in candidates:
            if not cand:
                continue
            parent = cand.split(".", 1)[1] if "." in cand else ""
            if not _private_host_allowed(cand, parent):
                continue
            hit = lookup.get(f"{cand}/{code}")
            if hit:
                return hit
    return None


# ---- hash-claim dedupe: prove possession of one random slice, reuse the blob ----
_claims: dict[str, dict[str, Any]] = {}
_claims_lock = threading.Lock()
CLAIM_TTL = 600
CLAIM_MAX = 1024 * 1024


def _claims_prune(now: float) -> None:
    for cid in [c for c, v in _claims.items() if v["exp"] < now]:
        _claims.pop(cid, None)


def begin_claim(sha256: str, size: int) -> dict[str, Any] | None:
    """Start a dedupe claim if the blob is already stored.

    Picks a random byte range the client must prove it possesses, so knowing
    the hash alone (e.g. from a listing) is not enough to claim the link.
    """
    if not HASH_ID_RE.fullmatch(sha256 or "") or size < 0:
        return None
    try:
        if os.path.getsize(bin_path(sha256)) != size:
            return None
    except OSError:
        return None
    length = min(size, CLAIM_MAX)
    offset = secrets.randbelow(size - length + 1) if size > length else 0
    claim_id = secrets.token_urlsafe(24)
    now = time.time()
    with _claims_lock:
        _claims_prune(now)
        _claims[claim_id] = {
            "sha": sha256, "size": size, "offset": offset, "length": length,
            "exp": now + CLAIM_TTL, "verified": False,
        }
    return {"claim_id": claim_id, "offset": offset, "length": length}


def claim_prove(claim_id: str, data: bytes) -> bool:
    """Verify the client's slice matches the stored blob at the challenged range."""
    with _claims_lock:
        c = _claims.get(claim_id)
    if not c or c["exp"] < time.time() or len(data) != c["length"]:
        return False
    try:
        with open(bin_path(c["sha"]), "rb") as f:
            f.seek(c["offset"])
            stored = f.read(c["length"])
    except OSError:
        return False
    if not secrets.compare_digest(stored, data):
        return False
    with _claims_lock:
        if claim_id in _claims:
            _claims[claim_id]["verified"] = True
    return True


def claim_take(claim_id: str, sha256: str) -> int | None:
    """Consume a verified claim (single-use); returns the blob size or None."""
    with _claims_lock:
        c = _claims.pop(claim_id, None)
    if not c or c["exp"] < time.time() or not c["verified"] or c["sha"] != (sha256 or ""):
        return None
    return int(c["size"])


def forget_short_code(file_id: str) -> None:
    """Drop short-code mappings for a file_id — but only the ones whose
    entries are actually gone. Other entries referencing the same blob
    (another folder, a single, or the private drive) keep their links."""
    with _index_lock:
        idx = _load_index()
        changed = False
        if public_file_by_id(file_id) is None:
            code = idx["hashes"].pop(file_id, None)
            if code and idx["codes"].get(code) == file_id:
                idx["codes"].pop(code, None)
                changed = True
        if entry_meta(settings.upload_dir, file_id) is None:
            plink = idx["private_links"].pop(file_id, None)
            if plink:
                key = f"{plink.get('host', '')}/{plink.get('code', '')}"
                if idx["private_lookup"].get(key) == file_id:
                    idx["private_lookup"].pop(key, None)
                changed = True
        if changed:
            _save_index(idx)


def public_entry(dirname: str, file_id: str) -> dict[str, Any] | None:
    """Metadata for a public entry, only if its bytes are still there."""
    meta = entry_meta(dirname, file_id)
    if meta is None:
        return None
    if not os.path.exists(payload_path(file_id, dirname, meta.get("ext", ""))):
        return None
    return meta


def public_file_by_id(file_id: str) -> tuple[str, dict[str, Any]] | None:
    """(dirname, meta) for a public sha256, looking in singles then folders."""
    if not HASH_ID_RE.fullmatch(file_id or ""):
        return None
    meta = public_entry(settings.single_dir, file_id)
    if meta is not None:
        return settings.single_dir, meta
    for folder in listdir_safe(settings.public_dir):
        d = os.path.join(settings.public_dir, folder)
        meta = public_entry(d, file_id)
        if meta is not None:
            return d, meta
    return None


def chunk_dir(prefix: str, upload_id: str) -> str:
    """Scratch dir for one chunked upload."""
    validate_upload_id(upload_id)
    if not re.fullmatch(r"[a-z]+", prefix or ""):
        raise HTTPException(400, "Invalid chunk prefix")
    d = os.path.join(settings.tmp_dir, f"{prefix}_{upload_id}")
    os.makedirs(d, exist_ok=True)
    return d


def discard_chunk_dir(prefix: str, upload_id: str) -> bool:
    """Drop one cancelled upload's scratch dir (its staged chunks only —
    stored blobs are content-addressed under bin/, never touched here,
    so a chunk shared with another entry is safe). True when removed."""
    validate_upload_id(upload_id)
    if not re.fullmatch(r"[a-z]+", prefix or ""):
        raise HTTPException(400, "Invalid chunk prefix")
    d = os.path.join(settings.tmp_dir, f"{prefix}_{upload_id}")
    if not os.path.isdir(d):
        return False
    import shutil

    shutil.rmtree(d, ignore_errors=True)
    return not os.path.exists(d)


def uploaded_chunk_indexes(
    prefix: str, upload_id: str, expected: list[tuple[int, str, int | None]]
) -> list[int]:
    """Which expected chunks are already stored for this upload.

    `expected` is [(index, sha256, size|None), ...] as the client computed
    them. A part only counts as present when its size and its actual
    sha256 both match, so a partial write or a part left by a *different*
    file reusing the id is reported missing and re-uploaded — the client
    never has to trust the mere existence of part_<i>. This is what makes
    browser retries resume instead of re-sending every chunk: the browser
    derives the same upload_id from file metadata (name+size+mtime) on a
    retry and asks here per chunk.
    """
    validate_upload_id(upload_id)
    if not re.fullmatch(r"[a-z]+", prefix or ""):
        raise HTTPException(400, "Invalid chunk prefix")
    if len(expected) > settings.max_chunked_parts:
        raise HTTPException(400, "Too many chunks")
    cdir = os.path.join(settings.tmp_dir, f"{prefix}_{upload_id}")
    if not os.path.isdir(cdir):
        return []
    have: list[int] = []
    for index, sha256, size in expected:
        if not 0 <= int(index) < settings.max_chunked_parts:
            raise HTTPException(400, "Chunk index out of range")
        if not HASH_ID_RE.fullmatch(sha256 or ""):
            raise HTTPException(400, "Invalid chunk sha256")
        part = os.path.join(cdir, f"part_{index}")
        try:
            if size is not None and os.path.getsize(part) != int(size):
                continue
        except (OSError, TypeError, ValueError):
            continue
        if file_sha256(part) == sha256.lower():
            have.append(int(index))
    return sorted(have)


# ---- server-first-bytes dedupe watch (SSE challenge) ----
# The browser sends its first chunk immediately (no whole-file hash on the
# phone — a 1.6 GB pure-JS hash took ~90 s there). The server does the
# searching: blobs of the stated total size whose prefix matches the first
# chunk are candidates; for a candidate it issues the usual random-slice
# claim challenge over SSE, the browser replies with just that slice via
# /api/claim_proof, and on a match the server pushes "claimed" so the
# browser stops uploading and merges via the claim. All calculation is on
# the server; the phone only ever sends bytes it was already sending plus
# one challenged slice.
_watch_lock = threading.Lock()
_watch: dict[str, dict[str, Any]] = {}
_WATCH_MAX_SCAN = 256  # same-size candidates examined per first-chunk search


def _watch_key(prefix: str, upload_id: str) -> str:
    return f"{prefix}:{upload_id}"


def _watch_prune(now: float) -> None:
    for k in [k for k, v in _watch.items() if v["exp"] < now]:
        _watch.pop(k, None)


def watch_open(prefix: str, upload_id: str) -> dict[str, Any]:
    """Get (or create) the SSE watch session for one in-flight upload."""
    validate_upload_id(upload_id)
    if not re.fullmatch(r"[a-z]+", prefix or ""):
        raise HTTPException(400, "Invalid chunk prefix")
    key = _watch_key(prefix, upload_id)
    now = time.time()
    with _watch_lock:
        _watch_prune(now)
        s = _watch.get(key)
        if s is None:
            s = {
                "queue": asyncio.Queue(maxsize=32),
                "claim_id": None,
                "sha256": None,
                "size": None,
                "searched": False,
                "exp": now + CLAIM_TTL,
            }
            _watch[key] = s
        else:
            s["exp"] = now + CLAIM_TTL  # sliding: a reconnect extends it
        return s


def watch_connect(prefix: str, upload_id: str) -> dict[str, Any]:
    """SSE endpoint entry: a new connection is a new upload attempt.

    upload_id is deterministic per file (name+size+mtime), so a retry
    minutes later reuses the same session key — without resetting here,
    `searched` from the previous attempt would suppress the search (and
    the challenge) for the whole CLAIM_TTL window. Resetting the search
    fields is safe: events already queued stay queued, and any claim the
    previous attempt left pending simply expires unused.
    """
    s = watch_open(prefix, upload_id)
    with _watch_lock:
        s["searched"] = False
        s["claim_id"] = None
        s["sha256"] = None
        s["size"] = None
    return s


def _watch_push(session: dict[str, Any], event: dict[str, Any]) -> None:
    try:
        session["queue"].put_nowait(event)
    except asyncio.QueueFull:
        pass  # a stalled watcher loses events; merge/endpoints still work


def find_blob_by_prefix(first_bytes: bytes, total_size: int) -> str | None:
    """Stored blob with exactly `total_size` bytes starting with first_bytes.

    Server-side search so clients never hash whole files: candidates are
    bin-store blobs of the stated size (cheap stat filter); at most
    _WATCH_MAX_SCAN of those have their first bytes compared. Returns the
    file_id (its sha256) or None. Synchronous file IO — call via to_thread.
    """
    if total_size <= 0 or not first_bytes or total_size < len(first_bytes):
        return None
    if total_size == len(first_bytes):
        fid = hashlib.sha256(first_bytes).hexdigest()
        try:
            return fid if os.path.getsize(bin_path(fid)) == total_size else None
        except (OSError, HTTPException):
            return None
    head_len = min(len(first_bytes), 4 * 1024 * 1024)
    examined = 0
    for root, _dirs, files in os.walk(settings.bin_dir):
        for fn in files:
            if not HASH_ID_RE.fullmatch(fn):
                continue
            path = os.path.join(root, fn)
            try:
                if os.path.getsize(path) != total_size:
                    continue
                examined += 1
                if examined > _WATCH_MAX_SCAN:
                    return None  # too many same-size blobs: give up, upload normally
                with open(path, "rb") as f:
                    head = f.read(head_len)
            except OSError:
                continue
            if len(head) == head_len and secrets.compare_digest(head, first_bytes[:head_len]):
                return fn
    return None


async def watch_search_first_chunk(
    prefix: str, upload_id: str, first_bytes: bytes, total_size: int
) -> None:
    """Run the candidate search for a just-arrived first chunk (once only).

    Pushes {"type":"challenge", claim_id, offset, length, sha256, size} on
    a candidate (claim created via begin_claim, so possession still has to
    be proven with the challenged slice), else {"type":"nomatch"}.
    """
    try:
        session = watch_open(prefix, upload_id)
    except HTTPException:
        return
    with _watch_lock:
        if session["searched"] or session["claim_id"]:
            return
        session["searched"] = True
    fid = await asyncio.to_thread(find_blob_by_prefix, first_bytes, int(total_size))
    resp = begin_claim(fid, int(total_size)) if fid else None
    if not resp:
        _watch_push(session, {"type": "nomatch"})
        return
    with _watch_lock:
        session["claim_id"] = resp["claim_id"]
        session["sha256"] = fid
        session["size"] = int(total_size)
        session["exp"] = time.time() + CLAIM_TTL
    _watch_push(session, {
        "type": "challenge",
        "claim_id": resp["claim_id"],
        "offset": resp["offset"],
        "length": resp["length"],
        "sha256": fid,
        "size": int(total_size),
    })


def watch_mark_claimed(claim_id: str) -> str | None:
    """After a successful claim_proof: push "claimed" to the upload's watcher.

    Returns the session's sha256 (the claimed file_id) or None."""
    now = time.time()
    with _watch_lock:
        _watch_prune(now)
        for s in _watch.values():
            if s.get("claim_id") == claim_id and s.get("sha256"):
                sha = s["sha256"]
                _watch_push(s, {
                    "type": "claimed",
                    "claim_id": claim_id,
                    "sha256": sha,
                    "size": s.get("size"),
                })
                return sha
    return None


async def watch_event_stream(session: dict[str, Any]):
    """SSE body for one watch session: events as `data: {...}` lines,
    `: ping` keepalive comments every 15 s, ends after a "claimed" event
    or when the session expires. The leading comment flushes headers and
    proxy buffers so EventSource fires promptly."""
    yield ": connected\n\n"
    queue = session["queue"]
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=15)
        except asyncio.TimeoutError:
            if time.time() > session["exp"]:
                return
            yield ": ping\n\n"
            continue
        yield f"data: {json.dumps(event)}\n\n"
        if event.get("type") == "claimed":
            return


def assemble_chunks(
    chunk_dirname: str,
    total_chunks: int,
    max_bytes: int | None,
    staging: str | None = None,
    expected_chunk_hashes: list[str] | None = None,
) -> tuple[str, int]:
    """Concatenate part_0..N into the bin store keyed by sha256.

    Returns (file_id, bytes). `staging` holds the temporary copy (same volume as
    the bin store by default, so the final move is a rename). None = no cap.
    `expected_chunk_hashes` optionally pins each part's sha256 (one per part,
    in order): a part that does not match is dropped and the merge fails
    with 409 naming it, instead of assembling a silently wrong file out of
    a stale/foreign part left in the chunk dir.
    """
    limit = settings.max_chunked_parts
    if not 1 <= total_chunks <= limit:
        raise HTTPException(400, f"total_chunks must be 1..{limit}")
    if expected_chunk_hashes is not None:
        if len(expected_chunk_hashes) != total_chunks or any(
            not HASH_ID_RE.fullmatch(h or "") for h in expected_chunk_hashes
        ):
            raise HTTPException(400, "chunk_hashes must be one sha256 per chunk")
    staging = staging or settings.tmp_dir
    os.makedirs(staging, exist_ok=True)
    dest = os.path.join(staging, f"asm_{os.getpid()}_{int(time.time() * 1000) % 10_000_000}")
    digest = hashlib.sha256()
    written = 0
    try:
        with open(dest, "wb") as out:
            for i in range(total_chunks):
                part = os.path.join(chunk_dirname, f"part_{i}")
                if not os.path.exists(part):
                    raise HTTPException(400, f"Missing chunk {i}")
                part_digest = hashlib.sha256() if expected_chunk_hashes is not None else None
                with open(part, "rb") as p:
                    while True:
                        c = p.read(1024 * 1024)
                        if not c:
                            break
                        written += len(c)
                        if max_bytes is not None and written > max_bytes:
                            raise HTTPException(413, "File exceeds the size limit")
                        digest.update(c)
                        if part_digest is not None:
                            part_digest.update(c)
                        out.write(c)
                if part_digest is not None and part_digest.hexdigest() != expected_chunk_hashes[i].lower():
                    # Drop the offending part so a retry re-checks/re-uploads
                    # exactly this chunk instead of failing the same way.
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    raise HTTPException(409, f"Chunk {i} hash mismatch")
        file_id = store_blob(dest, digest.hexdigest())
    except HTTPException:
        if os.path.exists(dest):
            os.remove(dest)
        raise
    for i in range(total_chunks):
        try:
            os.remove(os.path.join(chunk_dirname, f"part_{i}"))
        except OSError:
            pass
    try:
        os.rmdir(chunk_dirname)
    except OSError:
        pass
    return file_id, written


def public_folder_dir(folder_id: str) -> str:
    validate_public_id(folder_id, "folder id")
    return os.path.join(settings.public_dir, folder_id)


def save_entry(dirname: str, file_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Write the metadata sidecar for one file entry."""
    meta = {"ctime": time.time(), **meta}
    with open(os.path.join(dirname, file_id + ".json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return meta


def entry_meta(dirname: str, file_id: str) -> dict[str, Any] | None:
    """Metadata for one file entry, plus its payload size, or None if it is gone."""
    if not (HASH_ID_RE.fullmatch(file_id or "") or PUBLIC_ID_RE.fullmatch(file_id or "")):
        return None  # e.g. folder.json — not a file entry
    jp = os.path.join(dirname, file_id + ".json")
    if not os.path.exists(jp):
        return None
    try:
        with open(jp, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None
    meta.setdefault("filename", file_id)
    try:
        path = payload_path(file_id, dirname, meta.get("ext", ""))
        meta["size"] = int(meta.get("size") or os.path.getsize(path))
        # Legacy entries have no ctime in their JSON. Use mtime, not ctime:
        # st_ctime is the inode-change time, which gets reset to "now" every
        # time the container/volume is recreated or files are copied, making
        # every old file look freshly uploaded. st_mtime survives a restore.
        meta["ctime"] = meta.get("ctime") or os.path.getmtime(path)
    except OSError:
        return None
    return meta


def _entry_view(file_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Common listing fields for one file entry."""
    return {
        "id": file_id,
        "name": meta.get("filename", file_id),
        "description": meta.get("description", ""),
        "ext": meta.get("ext", ""),
        "size": meta.get("size", 0),
        "ctime": meta.get("ctime", 0),
        "content_type": meta.get("content_type") or "application/octet-stream",
        "downloads": int(meta.get("downloads") or 0),
        "bandwidth": int(meta.get("bandwidth") or 0),
        "streams": int(meta.get("streams") or 0),
        "auth_upload": bool(meta.get("auth_upload")),
    }


def public_folder_files(folder_id: str) -> list[dict[str, Any]]:
    d = public_folder_dir(folder_id)
    out: list[dict[str, Any]] = []
    if not os.path.isdir(d):
        return out
    for fn in os.listdir(d):
        if not fn.endswith(".json") or fn == "folder.json":
            continue
        fid = fn[:-5]
        meta = entry_meta(d, fid)
        if meta is not None:
            out.append(_entry_view(fid, meta))
    out.sort(key=lambda x: x["ctime"], reverse=True)
    return out


def public_folder_list(default_name: str = "") -> list[dict[str, Any]]:
    """Every public folder with its file count (admin view)."""
    out = []
    for d in listdir_safe(settings.public_dir):
        if not os.path.isdir(os.path.join(settings.public_dir, d)):
            continue
        files = public_folder_files(d)
        ctime = 0.0
        try:
            ctime = os.path.getctime(os.path.join(settings.public_dir, d))
        except OSError:
            pass
        out.append(
            {
                "id": d,
                "name": public_folder_name(d) or default_name or "folder",
                "count": len(files),
                "size": sum(f["size"] for f in files),
                "ctime": max([ctime] + [f["ctime"] for f in files]),
                "download_limit": public_folder_download_limit(d),
            }
        )
    out.sort(key=lambda x: x["ctime"], reverse=True)
    return out


def public_files() -> list[dict[str, Any]]:
    """Every public file — folderless singles plus all folders, newest first."""
    out: list[dict[str, Any]] = []
    for fn in listdir_safe(settings.single_dir):
        if not fn.endswith(".json"):
            continue
        fid = fn[:-5]
        meta = entry_meta(settings.single_dir, fid)
        if meta is not None:
            out.append({**_entry_view(fid, meta), "folder_id": "", "folder_name": ""})
    for d in listdir_safe(settings.public_dir):
        if not os.path.isdir(os.path.join(settings.public_dir, d)):
            continue
        for f in public_folder_files(d):
            out.append({**f, "folder_id": d, "folder_name": public_folder_name(d)})
    out.sort(key=lambda x: x["ctime"], reverse=True)
    return out


def move_entry(dirname: str, file_id: str, folder_id: str | None) -> bool:
    """Point an existing entry at another folder (drag and drop)."""
    meta = entry_meta(dirname, file_id)
    if meta is None or meta.get("trashed_at"):
        return False
    meta["folder"] = folder_id or None
    save_entry(dirname, file_id, meta)
    return True


def rename_file_entry(dirname: str, file_id: str, name: str) -> str:
    """Change a stored file's display name.

    Only `filename` moves: the id is the content hash, the bytes in the bin store
    are untouched, and `ext` stays as it was so legacy paths and short URLs keep
    resolving.
    """
    meta = entry_meta(dirname, file_id)
    if meta is None:
        raise HTTPException(404, "File not found")
    new = clean_name(name, 120) or str(meta.get("filename", file_id))
    meta["filename"] = new
    save_entry(dirname, file_id, meta)
    return new


def find_public_entry_dir(file_id: str, folder_id: str = "") -> str:
    """Which public directory holds this file: a named folder, a single, or a scan."""
    if HASH_ID_RE.fullmatch(file_id or "") or PUBLIC_ID_RE.fullmatch(file_id or ""):
        if folder_id:
            cand = os.path.join(settings.public_dir, folder_id)
            if os.path.isdir(cand) and os.path.exists(os.path.join(cand, file_id + ".json")):
                return cand
        if os.path.exists(os.path.join(settings.single_dir, file_id + ".json")):
            return settings.single_dir
        for d in listdir_safe(settings.public_dir):
            cand = os.path.join(settings.public_dir, d)
            if os.path.isdir(cand) and os.path.exists(os.path.join(cand, file_id + ".json")):
                return cand
    raise HTTPException(404, "File not found")


def delete_public_folder(folder_id: str) -> int:
    """Remove a public folder and every entry in it."""
    d = public_folder_dir(folder_id)
    if not os.path.isdir(d):
        raise HTTPException(404, "Folder not found")
    n = 0
    for fn in os.listdir(d):
        if not fn.endswith(".json") or fn == "folder.json":
            continue
        if delete_file_entry(d, fn[:-5]):
            n += 1
    for token, s in list(get_shares().items()):
        if s.get("folder_id") == folder_id:
            revoke_share(token)
    try:
        os.remove(os.path.join(d, "folder.json"))
    except OSError:
        pass
    try:
        os.rmdir(d)
    except OSError:
        pass
    return n


def private_files(include_trashed: bool = False) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    folders = get_private_folders(include_trashed=include_trashed)
    if not os.path.isdir(settings.upload_dir):
        return files
    for fn in os.listdir(settings.upload_dir):
        if not fn.endswith(".json") or fn in ("folders.json", "shares.json"):
            continue
        fid = fn[:-5]
        meta = entry_meta(settings.upload_dir, fid)
        if meta is None:
            continue
        if meta.get("trashed_at") and not include_trashed:
            continue
        size = meta["size"]
        fid_folder = meta.get("folder")
        files.append(
            {
                **_entry_view(fid, meta),
                "size": size // 1024,  # legacy KB value used by the private UI
                "bytes": size,
                "folder": fid_folder,
                "folder_name": (folders.get(fid_folder) or {}).get("name", "") if fid_folder else "",
            }
        )
    files.sort(key=lambda x: x["ctime"], reverse=True)
    if include_trashed:
        return files  # trash listings get no capability links minted for them
    # Obscure-subdomain capability links, minted once per file, so private
    # listings can copy the short link by default instead of the direct URL.
    links = private_links_for([f["id"] for f in files])
    for f in files:
        hit = links.get(f["id"])
        if hit:
            ext = f.get("ext") or ""
            ext = ext[:32] if re.fullmatch(r"\.[A-Za-z0-9._-]+", ext or "") else ""
            f["short_url"] = f"https://{hit[0]}/{hit[1]}{ext}"
    return files


# Media types browsers reliably play inline. Used when an upload's stored
# type is missing/generic, which otherwise makes <video> refuse to play.
_INLINE_TYPES = {
    ".3gp": "video/3gpp",
    ".avi": "video/x-msvideo",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".oga": "audio/ogg",
    ".ogg": "audio/ogg",
    ".ogv": "video/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
    ".webm": "video/webm",
}


def _media_type(fname: str, path: str, content_type: str | None, inline: bool) -> str:
    candidate = (content_type or "").split(";")[0].strip().lower()
    if not inline:
        return candidate or "application/octet-stream"
    if candidate and candidate != "application/octet-stream":
        return candidate
    ext = os.path.splitext(fname or path)[1].lower()
    return (
        _INLINE_TYPES.get(ext)
        or mimetypes.guess_type(fname)[0]
        or mimetypes.guess_type(path)[0]
        or candidate
        or "application/octet-stream"
    )


class _FastFileResponse(FileResponse):
    """FileResponse with download-sized chunks instead of Starlette's 64 KiB."""

    chunk_size = 512 * 1024


def _single_range(header: str | None, size: int) -> tuple[int, int, bool]:
    """(start, end_exclusive, is_partial) for one Range header.

    Multi-range requests are served whole (is_partial=False): paced
    downloads pace a single stream, and a client asking for several
    ranges at once simply gets the full file. Malformed or unsatisfiable
    ranges raise 416 with the usual `Content-Range: bytes */<size>`.
    """
    if not header or "," in header:
        return 0, size, False
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not m or (not m.group(1) and not m.group(2)):
        raise HTTPException(
            416, "Invalid range", headers={"Content-Range": f"bytes */{size}"}
        )
    if not m.group(1):  # suffix: last N bytes
        n = int(m.group(2))
        if n <= 0:
            raise HTTPException(
                416, "Invalid range", headers={"Content-Range": f"bytes */{size}"}
            )
        start, end = max(size - n, 0), size
    else:
        start = int(m.group(1))
        end = int(m.group(2)) + 1 if m.group(2) else size
        end = min(end, size)
    if start >= size or end <= start:
        raise HTTPException(
            416, "Range not satisfiable", headers={"Content-Range": f"bytes */{size}"}
        )
    return start, end, (start, end) != (0, size)


def stream_download(
    request: Request,
    path: str,
    fname: str,
    inline: bool = False,
    content_type: str | None = None,
    cache: bool = False,
    throttle_ip: str | None = None,
    count_dir: str | None = None,
    count_id: str | None = None,
) -> FileResponse:
    """Range-aware download. `inline=True` renders in-browser (preview).

    Unthrottled, Starlette's FileResponse does the heavy lifting: single,
    suffix and multi-range requests, HEAD, ETag/Last-Modified and
    If-Range, all streamed asynchronously in large chunks instead of
    blocking the event loop on sync reads. `cache=True` marks the
    response immutable (content-addressed URLs), so a CDN in front of
    the server can hold it for a year.

    Throttled (throttle_ip set) or counted (count_dir set), the file is streamed by a small
    range-aware generator: before each chunk it asks download_mbps_for
    for the IP's CURRENT tier (full speed up to the soft cap in the
    window, then stepping down per extra GB) and global_download_mbps
    for the server-wide ceiling (spike while the window budget lasts,
    then the sustained average), paces through whichever bucket binds
    (bw_pace under "dl:<ip>" / "dlglobal" keys so upload, per-IP and
    global reservations never share a slot queue), and records the
    bytes in both windows. Exempt (password/private) downloads never
    enter this path at all.
    Multi-range requests receive the whole file (see _single_range);
    conditional headers are not honored on this path.

    With count_dir/count_id, every serve on either path records its
    actual bytes into the entry's bandwidth counter (record_served),
    and inline serves also bump streams -- accounting for downloads,
    previews/streams and private views alike, exempt files included.
    """
    fname = str(fname or "file")
    try:
        stat_result = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise HTTPException(404)
    # Browsers cannot render PSD/TIFF inline — Chrome downloads them even
    # with Content-Disposition: inline, so the preview button appeared to
    # just download the file. For previews only, serve the Pillow JPEG
    # composite (cached, larger than the grid thumbnail); downloads
    # without ?preview=1 are untouched. Undecodable files fall through
    # to the original bytes. Like thumbnails, this serve is uncounted.
    if inline and count_id:
        jpeg = preview_jpeg_path(count_id, path, fname)
        if jpeg:
            disp_name = os.path.splitext(fname)[0] + ".jpg"
            jheaders = {
                "Cache-Control": (
                    "public, max-age=31536000, immutable" if cache else "private, max-age=3600"
                ),
                "X-Robots-Tag": "noindex",
            }
            if disp_name.isascii():
                jheaders["Content-Disposition"] = f'inline; filename="{disp_name.replace(chr(34), "")}"'
            else:
                from urllib.parse import quote as _q

                jheaders["Content-Disposition"] = f"inline; filename*=UTF-8''{_q(disp_name)}"
            return FileResponse(jpeg, media_type="image/jpeg", headers=jheaders)
    headers = {}
    if cache:
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    if throttle_ip or (count_dir and (request.method or "").upper() != "HEAD"):
        from email.utils import formatdate
        from urllib.parse import quote as _quote

        size = stat_result.st_size
        start, end, partial = _single_range(request.headers.get("range"), size)
        disp = "inline" if inline else "attachment"
        if fname.isascii():
            headers["Content-Disposition"] = f'{disp}; filename="{fname.replace(chr(34), "")}"'
        else:
            headers["Content-Disposition"] = f"{disp}; filename*=UTF-8''{_quote(fname)}"
        headers["Accept-Ranges"] = "bytes"
        headers["Content-Length"] = str(end - start)
        headers["Last-Modified"] = formatdate(stat_result.st_mtime, usegmt=True)
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"

        async def _paced():
            if (request.method or "").upper() == "HEAD":
                return
            remaining = end - start
            served = 0

            def _read(f, n):
                return f.read(n)

            try:
                with open(path, "rb") as fh:
                    fh.seek(start)
                    while remaining > 0:
                        chunk = await asyncio.to_thread(_read, fh, min(512 * 1024, remaining))
                        if not chunk:
                            break
                        if throttle_ip:
                            per_ip_mbps = download_mbps_for(throttle_ip, size)
                            glob_mbps = global_download_mbps()
                            if glob_mbps and (not per_ip_mbps or glob_mbps <= per_ip_mbps):
                                await bw_pace("dlglobal", len(chunk), glob_mbps)
                            elif per_ip_mbps:
                                await bw_pace(f"dl:{throttle_ip}", len(chunk), per_ip_mbps)
                            dl_record(throttle_ip, len(chunk))
                            gdl_record(len(chunk))
                        remaining -= len(chunk)
                        served += len(chunk)
                        yield chunk
            finally:
                record_served(count_dir, count_id, served, stream=inline)

        return StreamingResponse(
            _paced(),
            status_code=206 if partial else 200,
            media_type=_media_type(fname, path, content_type, inline),
            headers=headers,
        )
    # Uncounted/unthrottled: Starlette's FileResponse (multi-range,
    # conditional requests, sendfile). Counted-but-exempt serves take
    # the generator path above instead: FileResponse in current
    # Starlette streams from __call__ (no body_iterator to wrap) and
    # may use pathsend, both of which would hide bytes from counting.
    return _FastFileResponse(
        path,
        media_type=_media_type(fname, path, content_type, inline),
        filename=fname,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
        stat_result=stat_result,
    )


def folder_lock(folder_id: str) -> asyncio.Lock:
    return _public_folder_locks[folder_id]


def single_meta(file_id: str) -> dict[str, Any]:
    meta = entry_meta(settings.single_dir, file_id)
    if meta is None:
        raise HTTPException(404, "File not found")
    return meta


def single_blob(file_id: str, ext: str = "") -> str:
    """Payload of a folderless public file (bin store, or legacy copy)."""
    return payload_path(file_id, settings.single_dir, ext)


def delete_file_entry(dirname: str, file_id: str) -> bool:
    """Remove one metadata entry, and its blob when nothing else points at it."""
    ext = ""
    try:
        with open(os.path.join(dirname, file_id + ".json"), encoding="utf-8") as f:
            ext = str(json.load(f).get("ext", "") or "")
    except (OSError, ValueError):
        pass
    removed = False
    try:
        os.remove(os.path.join(dirname, file_id + ".json"))
        removed = True
    except OSError:
        pass
    if not HASH_ID_RE.fullmatch(file_id or ""):
        try:  # legacy copy stored next to the metadata
            os.remove(os.path.join(dirname, file_id + ext))
        except OSError:
            pass
    drop_blob(file_id)
    return removed


def _private_folders_path() -> str:
    return os.path.join(settings.upload_dir, "folders.json")


def _load_private_folders() -> dict[str, dict]:
    """Raw folders.json, trashed folders included. Mutators must use this
    (and save the whole dict back) so trashed entries are never dropped."""
    try:
        with open(_private_folders_path(), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get_private_folders(include_trashed: bool = False) -> dict[str, dict]:
    """Live (non-trashed) private folders by id, unless asked for trash."""
    d = _load_private_folders()
    if include_trashed:
        return d
    return {fid: m for fid, m in d.items() if not (m or {}).get("trashed_at")}


def folder_parent(fid: str, folders: dict | None = None) -> str:
    """Parent folder id, or "" for a top-level folder."""
    folders = _load_private_folders() if folders is None else folders
    return str((folders.get(fid) or {}).get("parent") or "")


def folder_ancestors(fid: str, folders: dict | None = None) -> list[str]:
    """Ancestor folder ids, top-level first, excluding fid itself."""
    folders = _load_private_folders() if folders is None else folders
    chain: list[str] = []
    seen = {fid}
    cur = folder_parent(fid, folders)
    while cur and cur in folders and cur not in seen:
        chain.append(cur)
        seen.add(cur)
        cur = folder_parent(cur, folders)
    chain.reverse()
    return chain


def folder_descendants(fid: str, folders: dict | None = None) -> set[str]:
    """All folder ids below fid (excluding fid), cycle-safe."""
    folders = _load_private_folders() if folders is None else folders
    children: dict[str, list[str]] = {}
    for cid, meta in folders.items():
        children.setdefault(str((meta or {}).get("parent") or ""), []).append(cid)
    out: set[str] = set()
    stack = list(children.get(fid, []))
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(children.get(cur, []))
    return out


def folder_is_within(fid: str | None, ancestor: str, folders: dict | None = None) -> bool:
    """True when fid is ancestor itself or one of its descendants."""
    if not fid or not ancestor:
        return False
    return fid == ancestor or ancestor in folder_ancestors(fid, folders)


def save_private_folders(d: dict) -> None:
    with open(_private_folders_path(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def create_private_folder(
    name: str, default_name: str = "", perm: str = "both", parent: str = ""
) -> tuple[str, dict]:
    """New private folder, optionally inside ``parent`` (nested folders).
    `perm` is the default access mode of its share links: view (list +
    download), upload (dropbox), or both."""
    import uuid

    parent = str(parent or "")
    d = _load_private_folders()
    if parent and (parent not in d or (d.get(parent) or {}).get("trashed_at")):
        raise HTTPException(404, "Parent folder not found")
    fid = str(uuid.uuid4())
    meta = {
        "name": clean_name(name) or default_name or "folder",
        "ctime": time.time(),
        "perm": perm if perm in ("view", "upload", "both") else "both",
    }
    if parent:
        meta["parent"] = parent
    d[fid] = meta
    save_private_folders(d)
    return fid, meta


def private_folder_path_segments(rel_path: str) -> list[str]:
    """Directory segments of an upload's relative path, filename excluded.

    Segments are sanitized one by one (``.``/``..``/empty dropped), so a
    crafted rel_path can never escape the target folder via parent refs.
    """
    parts: list[str] = []
    for seg in str(rel_path or "").replace("\\", "/").split("/"):
        seg = clean_name(seg)
        if seg and seg not in (".", ".."):
            parts.append(seg)
    return parts[:-1]


def ensure_private_folder_path(parent_id: str | None, rel_path: str) -> str | None:
    """Walk/create the nested private folders for an upload's rel_path
    directories under ``parent_id``; returns the deepest folder id (or the
    original parent when the path has no directories). Existing folders
    with the same name under the same parent are reused."""
    cur = str(parent_id or "")
    for seg in private_folder_path_segments(rel_path)[:8]:
        folders = get_private_folders()
        found = next(
            (
                fid
                for fid, m in folders.items()
                if str((m or {}).get("parent") or "") == cur and (m or {}).get("name") == seg
            ),
            None,
        )
        if not found:
            found, _meta = create_private_folder(seg, seg, parent=cur)
        cur = found
    return cur or parent_id


def move_private_folder(fid: str, parent: str = "") -> dict:
    """Re-parent a folder (drag folder onto folder/crumb). ``parent=""``
    moves it to the top level. Cycles are rejected."""
    parent = str(parent or "")
    d = _load_private_folders()
    if fid not in d or (d.get(fid) or {}).get("trashed_at"):
        raise HTTPException(404, "Folder not found")
    if parent:
        if parent not in d or (d.get(parent) or {}).get("trashed_at"):
            raise HTTPException(404, "Parent folder not found")
        if parent == fid or parent in folder_descendants(fid, d):
            raise HTTPException(400, "Cannot move a folder into itself or its subfolder")
    d[fid]["parent"] = parent
    d[fid]["mtime"] = time.time()
    save_private_folders(d)
    return d[fid]


def set_private_folder_perm(fid: str, perm: str) -> str:
    """Change a private folder's default share-link mode. Returns what stuck."""
    if perm not in ("view", "upload", "both"):
        perm = "both"
    d = _load_private_folders()
    if fid not in d:
        raise HTTPException(404, "Folder not found")
    d[fid]["perm"] = perm
    d[fid]["mtime"] = time.time()
    save_private_folders(d)
    return perm


def rename_private_folder(fid: str, name: str, default_name: str = "") -> str:
    """Change a private folder's display name. Returns the name that stuck."""
    d = _load_private_folders()
    if fid not in d:
        raise HTTPException(404, "Folder not found")
    new = clean_name(name) or default_name or d[fid].get("name", "")
    d[fid]["name"] = new
    d[fid]["mtime"] = time.time()
    save_private_folders(d)
    return new


def rename_public_folder(folder_id: str, name: str, default_name: str = "") -> str:
    """Change a public folder's display name (folder.json), id and links stay."""
    d = public_folder_dir(folder_id)
    if not os.path.isdir(d):
        raise HTTPException(404, "Folder not found")
    jp = os.path.join(d, "folder.json")
    try:
        with open(jp, encoding="utf-8") as f:
            meta = json.load(f)
        if not isinstance(meta, dict):
            meta = {}
    except (OSError, ValueError):
        meta = {}
    new = clean_name(name) or default_name or str(meta.get("name", ""))
    meta["name"] = new
    meta["mtime"] = time.time()
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return new


def _iter_private_entry_metas():
    """(file_id, raw meta dict) for every private entry json on disk."""
    if not os.path.isdir(settings.upload_dir):
        return
    for fn in os.listdir(settings.upload_dir):
        if not fn.endswith(".json") or fn in ("folders.json", "shares.json"):
            continue
        jp = os.path.join(settings.upload_dir, fn)
        try:
            with open(jp, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            yield fn[:-5], meta


def trash_file_entry(fid: str) -> bool:
    """Soft-delete one private file (trash). Bytes stay in the blob store."""
    meta = entry_meta(settings.upload_dir, fid)
    if meta is None or meta.get("trashed_at"):
        return False
    meta["trashed_at"] = time.time()
    meta.pop("trash_batch", None)
    save_entry(settings.upload_dir, fid, meta)
    return True


def _untrash_folder_chain(fid: str, d: dict) -> None:
    for cur in [fid, *folder_ancestors(fid, d)]:
        m = d.get(cur) or {}
        m.pop("trashed_at", None)
        m.pop("trash_batch", None)


def restore_file_entry(fid: str) -> bool:
    """Bring a trashed private file back (untrashing its folder chain so
    it is visible again)."""
    meta = entry_meta(settings.upload_dir, fid)
    if meta is None or not meta.get("trashed_at"):
        return False
    folder = str(meta.get("folder") or "")
    if folder:
        d = _load_private_folders()
        if folder in d:
            _untrash_folder_chain(folder, d)
            save_private_folders(d)
    meta.pop("trashed_at", None)
    meta.pop("trash_batch", None)
    save_entry(settings.upload_dir, fid, meta)
    return True


def trash_private_folder(fid: str) -> tuple[int, int]:
    """Trash a folder subtree as one batch: the folder, its subfolders and
    every file inside them. Returns (files_trashed, folders_trashed)."""
    d = _load_private_folders()
    if fid not in d or (d.get(fid) or {}).get("trashed_at"):
        raise HTTPException(404, "Folder not found")
    subtree = {fid} | folder_descendants(fid, d)
    batch = secrets.token_hex(16)
    now = time.time()
    for sfid in subtree:
        d[sfid]["trashed_at"] = now
        d[sfid]["trash_batch"] = batch
    save_private_folders(d)
    n = 0
    for efid, meta in _iter_private_entry_metas():
        if str(meta.get("folder") or "") in subtree and not meta.get("trashed_at"):
            meta["trashed_at"] = now
            meta["trash_batch"] = batch
            save_entry(settings.upload_dir, efid, meta)
            n += 1
    return n, len(subtree)


def restore_private_folder(fid: str) -> bool:
    """Restore a trashed folder subtree: folders in it plus the files that
    were trashed together with it (same batch). Files trashed on their own
    before/after stay in the trash."""
    d = _load_private_folders()
    meta = d.get(fid) or {}
    if fid not in d or not meta.get("trashed_at"):
        return False
    batch = meta.get("trash_batch")
    subtree = {fid} | folder_descendants(fid, d)
    for sfid in subtree:
        (d.get(sfid) or {}).pop("trashed_at", None)
        (d.get(sfid) or {}).pop("trash_batch", None)
    _untrash_folder_chain(fid, d)
    save_private_folders(d)
    if batch:
        for efid, emeta in _iter_private_entry_metas():
            if emeta.get("trash_batch") == batch and emeta.get("trashed_at"):
                emeta.pop("trashed_at", None)
                emeta.pop("trash_batch", None)
                save_entry(settings.upload_dir, efid, emeta)
    return True


def purge_private_folder(fid: str) -> int:
    """Permanently delete a folder subtree: every file inside (trashed or
    not), the folder metas and their share links. Returns files deleted."""
    d = _load_private_folders()
    if fid not in d:
        raise HTTPException(404, "Folder not found")
    subtree = {fid} | folder_descendants(fid, d)
    n = 0
    for efid, meta in list(_iter_private_entry_metas()):
        if str(meta.get("folder") or "") in subtree:
            if delete_file_entry(settings.upload_dir, efid):
                n += 1
    for sfid in subtree:
        d.pop(sfid, None)
    save_private_folders(d)
    shares = get_shares()
    for token in [t for t, s in shares.items() if s.get("folder_id") in subtree]:
        shares.pop(token, None)
    save_shares(shares)
    return n


def delete_private_folder(fid: str) -> int:
    """Back-compat alias: permanent subtree delete (see purge_private_folder).
    The drive UI now trashes instead of calling this directly."""
    return purge_private_folder(fid)


def list_trash() -> tuple[list[str], list[dict[str, Any]]]:
    """(top-level trashed folder ids, individually trashed files).
    Files inside a trashed folder are managed through that folder's
    restore/purge, so they are not listed separately here."""
    d = _load_private_folders()
    trashed_folders = {fid for fid, m in d.items() if (m or {}).get("trashed_at")}
    top = [
        fid for fid in trashed_folders
        if not any(a in trashed_folders for a in folder_ancestors(fid, d))
    ]
    files: list[dict[str, Any]] = []
    for efid, meta in _iter_private_entry_metas():
        if meta.get("trashed_at") and str(meta.get("folder") or "") not in trashed_folders:
            files.append(_entry_view(efid, meta))
    files.sort(key=lambda f: f.get("ctime", 0), reverse=True)
    return sorted(top), files


def public_folder_name(folder_id: str) -> str:
    try:
        with open(os.path.join(public_folder_dir(folder_id), "folder.json"), encoding="utf-8") as f:
            data = json.load(f)
        return str(data.get("name", "") or "")
    except (OSError, ValueError):
        return ""


def clean_name(name: str, limit: int = 64) -> str:
    """Free-text display name: control characters out, length capped."""
    return re.sub(r"[\x00-\x1f\x7f]", "", str(name or "")).strip()[:limit]


def create_public_folder(
    name: str,
    default_name: str = "",
    perm: str = "both",
    owner: str = "",
) -> tuple[str, dict[str, Any]]:
    """Create an empty public folder under a free-text name.

    `perm` is what non-owners may do: readonly (list + download), upload
    (dropbox), or both. `owner` is the creating browser session's sid; an owned
    folder can be renamed/deleted/re-permissioned by that session alone.
    """
    import uuid

    fid = str(uuid.uuid4())
    fdir = public_folder_dir(fid)
    os.makedirs(fdir, exist_ok=True)
    meta = {
        "name": clean_name(name) or default_name or "folder",
        "ctime": time.time(),
        "perm": perm if perm in ("readonly", "upload", "both") else "both",
    }
    if owner:
        meta["owner"] = owner
    with open(os.path.join(fdir, "folder.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return fid, meta


def public_folder_meta(folder_id: str) -> dict:
    """folder.json of a public folder ({} when missing)."""
    try:
        with open(os.path.join(public_folder_dir(folder_id), "folder.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


PERMS = ("readonly", "upload", "both")


def set_public_folder_perm(folder_id: str, perm: str) -> str:
    """Change what non-owners may do with a public folder. Returns what stuck."""
    if perm not in PERMS:
        perm = "both"
    meta = public_folder_meta(folder_id)
    if not meta:
        raise HTTPException(404, "Folder not found")
    meta["perm"] = perm
    meta["mtime"] = time.time()
    with open(os.path.join(public_folder_dir(folder_id), "folder.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return perm


def public_folder_download_limit(folder_id: str | None) -> int | None:
    """Per-folder download cap from folder.json (`download_limit`).

    None (absent/invalid) = inherit the global DOWNLOAD_MAX_COUNT;
    0 = unlimited (the folder is exempt, like DOWNLOAD_EXEMPT_FOLDERS);
    >0 = that many downloads per file in this folder.
    """
    if not folder_id:
        return None
    raw = public_folder_meta(folder_id).get("download_limit")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def effective_download_limit(folder_id: str | None = None) -> int:
    """The cap that actually applies: the folder's own when set, else global."""
    raw = public_folder_download_limit(folder_id)
    return settings.download_max_count if raw is None else raw


def set_public_folder_download_limit(folder_id: str, limit: int | None) -> int | None:
    """Set a public folder's per-file download cap in folder.json.

    `limit` is None = clear it (inherit the global default), 0 = unlimited
    (exempt from the count cap and the download speed throttle), or >0 =
    that many downloads per file. Returns what stuck (None when cleared).
    Takes effect on the very next download — no restart needed, unlike
    DOWNLOAD_EXEMPT_FOLDERS.
    """
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise HTTPException(400, "download_limit must be a non-negative integer or null")
        if limit < 0:
            raise HTTPException(400, "download_limit must be a non-negative integer or null")
    meta = public_folder_meta(folder_id)
    if not meta:
        raise HTTPException(404, "Folder not found")
    if limit is None:
        meta.pop("download_limit", None)
    else:
        meta["download_limit"] = limit
    meta["mtime"] = time.time()
    with open(os.path.join(public_folder_dir(folder_id), "folder.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return limit


def resolve_public_folder(
    ref: str, default_name: str = "", owner: str = "", perm: str = "both"
) -> str:
    """A folder_id is used as-is; any other text becomes a new folder's name.
    Free-text creation assigns the folder to the creating session."""
    ref = str(ref or "").strip()
    if not ref:
        raise HTTPException(400, "Missing folder")
    if PUBLIC_ID_RE.fullmatch(ref):
        return ref
    return create_public_folder(ref, default_name, perm=perm, owner=owner)[0]


def _shares_path() -> str:
    return os.path.join(settings.upload_dir, "shares.json")


def get_shares() -> dict[str, dict]:
    try:
        with open(_shares_path(), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_shares(d: dict) -> None:
    with open(_shares_path(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def create_share(folder_id: str, mode: str) -> tuple[str, dict]:
    import uuid

    if mode not in ("view", "upload", "both"):
        raise HTTPException(400, "mode must be view, upload, or both")
    if folder_id not in get_private_folders():
        raise HTTPException(404, "Folder not found")
    token = str(uuid.uuid4())
    meta = {"folder_id": folder_id, "mode": mode, "ctime": time.time()}
    d = get_shares()
    d[token] = meta
    save_shares(d)
    return token, meta


def get_share(token: str) -> dict | None:
    return get_shares().get(token)


def revoke_share(token: str) -> bool:
    d = get_shares()
    if token not in d:
        return False
    d.pop(token, None)
    save_shares(d)
    return True


_ip_tags: dict[str, tuple[int, float]] = {}
_probe_log: dict[str, deque] = defaultdict(deque)


def threads_for_speed(bps: float) -> int:
    """Upload speed -> connection count. Fast links want few sockets.

    Thresholds are decimal MB/s so they line up with the Mbps numbers an ISP or
    a speed test reports: >=80 Mbps -> 16, >=40 -> 32, >=16 -> 64, else 128.
    """
    if bps >= 10_000_000:
        return 16
    if bps >= 5_000_000:
        return 32
    if bps >= 2_000_000:
        return 64
    return 128


def speed_probe(nbytes: int, request: Request, client_ms: str | None = None) -> tuple[int, float]:
    """Link speed + recommended thread count.

    The browser's own timing wins when present: it covers DNS/TCP/TLS and the
    full round trip, which a server-side timer (started only once the request
    reached the app) cannot see. Falls back to the server-side elapsed time.
    """
    server_s = max(time.time() - getattr(request.state, "t0", time.time()), 0.001)
    elapsed = server_s
    try:
        client_s = float(client_ms or 0) / 1000.0
    except (TypeError, ValueError):
        client_s = 0.0
    if 0.002 <= client_s <= 60:
        elapsed = client_s
    bps = nbytes / elapsed
    return threads_for_speed(bps), bps


def probe_check(ip: str) -> None:
    dq = _probe_log[ip]
    now = time.time()
    _prune(dq, now)
    if len(dq) >= 20:
        raise HTTPException(429, "Too many probes")
    dq.append((now, 0))


def tag_ip(ip: str, threads: int) -> None:
    _ip_tags[ip] = (threads, time.time())


def tagged_threads(ip: str) -> int | None:
    tag = _ip_tags.get(ip)
    if not tag:
        return None
    threads, ts = tag
    if time.time() - ts > _bw_window():
        _ip_tags.pop(ip, None)
        return None
    return threads


def sweep_tmp() -> int:
    import shutil

    ttl = settings.tmp_max_age_hours * 3600
    now = time.time()
    removed = 0
    try:
        entries = list(os.scandir(settings.tmp_dir))
    except OSError:
        return 0
    for entry in entries:
        try:
            latest = entry.stat().st_mtime
            if entry.is_dir(follow_symlinks=False):
                for root, _, files in os.walk(entry.path):
                    for fn in files:
                        try:
                            mt = os.path.getmtime(os.path.join(root, fn))
                            if mt > latest:
                                latest = mt
                        except OSError:
                            pass
            if now - latest < ttl:
                continue
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                os.remove(entry.path)
            removed += 1
        except OSError:
            continue
    return removed


# ---- live-streamed folder zip ----


def zip_stream_request(entries: list[tuple[str, str]]):
    """Prepare a live-streamed .zip build of `entries` = [(arcname, disk_path)].

    Nothing touches disk: a worker thread drives zipfile into a write-only
    sink whose bytes are pushed through a bounded queue, and the response
    consumes the generator as it is produced. ZIP_STORED (media is usually
    already compressed), ZIP64 on, duplicate arcnames get a (1)-style suffix.
    Call `start()` (spins the worker), then zip `gen` into a StreamingResponse;
    the worker cleans up after itself.
    """
    import queue
    import threading
    import zipfile as zf

    q: "queue.Queue" = queue.Queue(maxsize=64)
    DONE = object()

    class _Sink:
        """Write-only, counting sink (dependable `tell`, unseekable output)."""

        def __init__(self) -> None:
            self.count = 0

        def write(self, b) -> int:
            b = bytes(b)
            self.count += len(b)
            q.put(b)
            return len(b)

        def flush(self) -> None:
            pass

        def tell(self) -> int:
            return self.count

        def seekable(self) -> bool:
            return False

    arc_seen: set = set()

    def _unique(arc: str) -> str:
        name, i = arc, 0
        while name in arc_seen:
            i += 1
            base, dot, ext = arc.rpartition(".")
            name = f"{base} ({i}){dot}{ext}" if dot else f"{arc} ({i})"
        arc_seen.add(name)
        return name

    def worker(fail: list) -> None:
        try:
            with zf.ZipFile(_Sink(), "w", compression=zf.ZIP_STORED, allowZip64=True) as z:
                for arc, path in entries:
                    z.write(path, _unique(arc))
        except BaseException as e:  # surfaced through the stream
            fail.append(e)
        finally:
            q.put(DONE)

    def start(fail: list) -> None:
        threading.Thread(target=worker, args=(fail,), daemon=True).start()

    def gen(fail: list):
        while True:
            item = q.get()
            if item is DONE:
                if fail:
                    raise fail[0]
                return
            yield item

    return start, gen

