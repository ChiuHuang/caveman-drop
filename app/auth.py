"""Authentication helpers.

Two ways in:

* a session cookie set by ``POST /login`` (the normal browser path), or
* ``?auth=<PASSWORD>`` on the request — for clients that go through a CORS-style
  proxy (``https://proxy.example/https://this.host/...``), which forwards the
  request but never hands our ``Set-Cookie`` back to the browser, so a cookie
  session cannot work that way.

``?auth=`` is only honoured over HTTPS, is never echoed back into any response
or redirect, and repeated failures from one IP are throttled. The same
per-IP failure budget covers ``POST /login`` form attempts, so neither
door can be brute-forced while the other stays open.
"""

from __future__ import annotations

import hmac
import time

from fastapi import HTTPException, Request

from .config import settings
from .negotiation import wants_html
from .urls import is_https
from uuid import uuid4

AUTH_MAX_FAILS = 10
AUTH_FAIL_WINDOW = 600.0

_fails: dict[str, list[float]] = {}


def _too_many(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _fails.get(ip, []) if now - t < AUTH_FAIL_WINDOW]
    _fails[ip] = hits
    return len(hits) >= AUTH_MAX_FAILS


def _note_failure(ip: str) -> None:
    now = time.time()
    if len(_fails) > 4096:
        _fails.clear()
    _fails.setdefault(ip, []).append(now)


def auth_ip(request: Request) -> str:
    """IP to key login-throttle buckets by.

    Behind the usual Caddy reverse proxy, the proxy appends the real peer
    as the LAST ``X-Forwarded-For`` entry, so take the last one — the first
    entry is client-controlled and trivially spoofed to dodge a lockout
    (``storage.client_ip`` takes the first, which is fine for bandwidth
    accounting behind a real CDN but not for auth). With no XFF at all
    (direct/local), fall back to the connection peer.
    """
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def login_throttled(request: Request) -> bool:
    """True once this IP has spent its failed-login budget (429 territory)."""
    return _too_many(auth_ip(request))


def note_login_failure(request: Request) -> None:
    _note_failure(auth_ip(request))


def note_login_success(request: Request) -> None:
    """A good password clears the slate, so the owner's own typos don't
    compound into a lockout on a shared (CGNAT) address."""
    _fails.pop(auth_ip(request), None)


def query_auth_ok(request: Request, raising: bool = True) -> bool:
    """True when ``?auth=<PASSWORD>`` matches. HTTPS only.

    A wrong value counts against the IP; once the budget is spent the guard
    raises 429 (with ``raising=False`` it just reports False, for probes that
    should keep returning a plain 401).
    """
    got = (request.query_params.get("auth") or "").strip()
    if not got or not is_https(request):
        return False
    ip = auth_ip(request)
    if _too_many(ip):
        if raising:
            raise HTTPException(429, "Too many failed ?auth= attempts, try again later")
        return False
    if hmac.compare_digest(got, settings.password):
        note_login_success(request)
        return True
    _note_failure(ip)
    return False


def session_sid(request: Request) -> str:
    """Stable per-browser id, stored in the signed session cookie.

    The first call assigns it; from then on the browser keeps the cookie and
    the id outlives server restarts (the signing key is on disk). Browsers
    only — curl scripts that ignore cookies get a fresh id every call.
    """
    sid = request.session.get("sid")
    if not sid:
        sid = uuid4().hex
        request.session["sid"] = sid
    return sid


def authed(request: Request) -> bool:
    """Signed in by session cookie or by a valid ``?auth=`` parameter."""
    if request.session.get("auth"):
        return True
    return query_auth_ok(request, raising=wants_html(request))
