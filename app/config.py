"""Application settings loaded from .env (see .env.example)."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _get_or_create_secret() -> str:
    """Return SECRET_KEY from env, or generate + persist one (never committed)."""
    existing = os.getenv("SECRET_KEY", "").strip()
    if existing:
        return existing
    key_file = os.getenv("SECRET_KEY_FILE", ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, encoding="utf-8") as f:
            saved = f.read().strip()
            if saved:
                return saved
    generated = secrets.token_hex(32)
    try:
        with open(key_file, "w", encoding="utf-8") as f:
            f.write(generated)
    except OSError:
        pass
    return generated


def _get_or_create_mobile_token() -> str:
    token_file = os.getenv("MOBILE_TOKEN_FILE", "mobile_token.txt")
    if os.path.exists(token_file):
        with open(token_file, encoding="utf-8") as f:
            saved = f.read().strip()
            if saved:
                return saved
    import uuid

    token = str(uuid.uuid4())
    try:
        with open(token_file, "w", encoding="utf-8") as f:
            f.write(token)
    except OSError:
        pass
    return token


@dataclass
class Settings:
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _int("PORT", 20042))
    # Back-compat: original app.py honoured SERVER_PORT; keep accepting it.
    password: str = field(default_factory=lambda: os.getenv("PASSWORD", "passw"))
    secret_key: str = field(default_factory=_get_or_create_secret)
    mobile_token: str = field(default_factory=_get_or_create_mobile_token)
    # Absolute base for generated links. Empty = derive from the request, honouring
    # Forwarded / X-Forwarded-Proto (see app.urls).
    public_base_url: str = field(
        default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    )
    # Hosts that serve the private drive only. On these, `/` is the login page
    # when signed out and the drive (no tabs, no public UI) when signed in.
    private_only_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            h.strip().lower()
            for h in os.getenv("PRIVATE_ONLY_HOSTS", "pvf.chiuhuang.dev").split(",")
            if h.strip()
        )
    )
    # Host that serves /usercontent short links (same app, CDN in front). Empty
    # = short links stay on the request host.
    usercontent_host: str = field(
        default_factory=lambda: os.getenv("USERCONTENT_HOST", "usercontent.qiuhuang.dev")
    )
    # CORS proxy in front of this machine; URL uploads are fetched through it.
    proxy_base_url: str = field(
        default_factory=lambda: os.getenv("PROXY_BASE_URL", "https://proxy.chiuhuang.dev").rstrip("/")
    )
    # Cap for server-side URL uploads: Mbps for the anonymous fetch. Signed-in
    # sessions are uncapped, like everything else private.
    url_throttle_mbps: int = field(default_factory=lambda: _int("URL_THROTTLE_MBPS", 60))
    upload_dir: str = field(default_factory=lambda: os.getenv("UPLOAD_DIR", "airdrop_files"))
    tmp_dir: str = field(default_factory=lambda: os.getenv("TMP_DIR", "airdrop_tmp"))
    public_dir: str = field(default_factory=lambda: os.getenv("PUBLIC_DIR", "public_uploads"))
    single_dir: str = field(default_factory=lambda: os.getenv("SINGLE_DIR", "public_singles"))
    # Content-addressed blob store: one copy of each sha256, shared by every
    # folder/single that links the same bytes.
    bin_dir: str = field(default_factory=lambda: os.getenv("BIN_DIR", "bin"))
    # Generated image thumbnails, cached under the content's file_id
    # (see app/thumbs.py). Pure cache: safe to delete, regenerated on demand.
    thumb_dir: str = field(default_factory=lambda: os.getenv("THUMB_DIR", "thumbs"))
    thumb_width: int = field(default_factory=lambda: _int("THUMB_WIDTH", 480))
    # Larger JPEG served for PSD/TIFF previews (browsers cannot render the
    # originals inline, so the Pillow composite is served instead).
    preview_width: int = field(default_factory=lambda: _int("PREVIEW_WIDTH", 1600))
    max_file_size: int = field(
        default_factory=lambda: _int("MAX_FILE_SIZE_GB", 5) * 1024**3
    )
    max_chunked_parts: int = field(default_factory=lambda: _int("MAX_CHUNKED_PARTS", 16384))
    tmp_max_age_hours: int = field(default_factory=lambda: _int("TMP_MAX_AGE_HOURS", 24))
    rate_limit_window: int = field(
        default_factory=lambda: _int("RATE_LIMIT_WINDOW_SECONDS", 3600)
    )
    rate_limit_max_uploads: int = field(
        default_factory=lambda: _int("RATE_LIMIT_MAX_UPLOADS", 30)
    )
    # Bandwidth policy (sliding windows; see storage.bw_status):
    # soft per-IP bytes/window and folder touches/window trigger throttling.
    # Speed starts at THROTTLE_MAX_MBPS past the soft cap and drops
    # BW_TIER_MBPS every BW_TIER_GB down to THROTTLE_MIN_MBPS.
    # Logged-in (private) sessions are exempt from throttling.
    bw_window_seconds: int = field(default_factory=lambda: _int("BW_WINDOW_SECONDS", 600))
    bw_ip_soft_bytes: int = field(
        default_factory=lambda: _int("BW_IP_SOFT_MB", 100) * 1024**2
    )
    bw_folder_hard_bytes: int = field(
        default_factory=lambda: _int("BW_FOLDER_HARD_GB", 5) * 1024**3
    )
    bw_folders_per_window: int = field(
        default_factory=lambda: _int("BW_FOLDERS_PER_WINDOW", _int("BW_FOLDERS_PER_MIN", 10))
    )
    bw_tier_gb: int = field(default_factory=lambda: _int("BW_TIER_GB", 1))
    bw_tier_mbps: int = field(default_factory=lambda: _int("BW_TIER_MBPS", 10))
    throttle_max_mbps: int = field(default_factory=lambda: _int("THROTTLE_MAX_MBPS", 90))
    throttle_min_mbps: int = field(default_factory=lambda: _int("THROTTLE_MIN_MBPS", 40))
    # Public-download policy (see storage.download_gate / stream_download):
    # there is NO global per-file download count limit by default:
    # DOWNLOAD_MAX_COUNT=0 (unlimited) -- set it >0 in .env only to
    # re-enable a server-wide cap, after which files answer 410 at the
    # cap. A folder can still get its own cap (or an explicit unlimited)
    # from the /stats admin page; see download_exempt_folders below.
    # Per-IP download speed is DYNAMIC,
    # mirroring the upload tiers: full speed until DOWNLOAD_IP_SOFT_MB
    # within DOWNLOAD_WINDOW_SECONDS, then DOWNLOAD_THROTTLE_MAX_MBPS dropping
    # DOWNLOAD_TIER_MBPS per DOWNLOAD_TIER_GB down to
    # DOWNLOAD_THROTTLE_MIN_MBPS -- a speed cap, never a rejection.
    # DOWNLOAD_THROTTLE_MAX_MBPS=0 disables throttling entirely.
    # Exempt: private (password-uploaded) files, files uploaded while
    # signed in (meta auth_upload), signed-in requesters, and folders
    # listed in DOWNLOAD_EXEMPT_FOLDERS (e.g. the CDN folder CI uploads
    # through the anonymous chunk API).
    # A public folder can also override the count at runtime (folder.json
    # `download_limit`, set from the /stats admin page or POST
    # /api/public/folder/download-limit): unset = this global default,
    # 0 = unlimited/exempt, >0 = per-file cap for that folder only.
    download_max_count: int = field(default_factory=lambda: _int("DOWNLOAD_MAX_COUNT", 0))
    download_window_seconds: int = field(default_factory=lambda: _int("DOWNLOAD_WINDOW_SECONDS", 60))
    download_ip_soft_bytes: int = field(
        default_factory=lambda: _int("DOWNLOAD_IP_SOFT_MB", 1024) * 1024**2
    )
    download_tier_gb: int = field(default_factory=lambda: _int("DOWNLOAD_TIER_GB", 1))
    download_tier_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_TIER_MBPS", 10))
    download_throttle_max_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_THROTTLE_MAX_MBPS", 200))
    download_throttle_min_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_THROTTLE_MIN_MBPS", 50))
    # Server-wide download ceiling, on top of the per-IP tiers: sustained
    # DOWNLOAD_GLOBAL_AVG_MBPS across ALL non-exempt downloads, with
    # bursts to DOWNLOAD_GLOBAL_SPIKE_MBPS allowed until the spike
    # budget (avg budget + (spike-avg) * spike_seconds within the
    # window) is spent, then back to the average. The sliding window
    # resets continuously, so the spike allowance renews by itself.
    # 0 disables the global cap.
    download_global_avg_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_GLOBAL_AVG_MBPS", 200))
    download_global_spike_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_GLOBAL_SPIKE_MBPS", 300))
    download_global_spike_seconds: int = field(default_factory=lambda: _int("DOWNLOAD_GLOBAL_SPIKE_SECONDS", 50))
    # Small files (whole file <= DOWNLOAD_SMALL_FILE_MAX_MB) ride the same
    # dynamic curve but from a higher start:
    # DOWNLOAD_SMALL_FILE_MBPS drops by the same tier steps to the same
    # floor, so repeated small downloads still slow down as the window
    # fills -- they just start much faster than a large file would.
    download_small_file_max_mb: int = field(default_factory=lambda: _int("DOWNLOAD_SMALL_FILE_MAX_MB", 16))
    download_small_file_mbps: int = field(default_factory=lambda: _int("DOWNLOAD_SMALL_FILE_MBPS", 300))
    download_exempt_folders: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            f.strip()
            for f in os.getenv("DOWNLOAD_EXEMPT_FOLDERS", "").split(",")
            if f.strip()
        )
    )

    def throttle_bps(self, mbps: int) -> float:
        return mbps * 1_000_000 / 8

    def __post_init__(self) -> None:
        # SERVER_PORT overrides PORT when set (legacy env name).
        if os.getenv("SERVER_PORT"):
            try:
                self.port = int(os.getenv("SERVER_PORT", str(self.port)))
            except ValueError:
                pass
        for d in (self.upload_dir, self.tmp_dir, self.public_dir, self.single_dir, self.bin_dir, self.thumb_dir):
            os.makedirs(d, exist_ok=True)


settings = Settings()
