"""Smoke test: browser HTML vs agent text/JSON, upload flows, private mode."""
import os
import re
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from app import app

c = TestClient(app)
B = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120",
     "Accept": "text/html,application/xhtml+xml"}
J = {"User-Agent": "curl/8.0", "Accept": "*/*"}

# --- logged-out: public UI visible ---
r = c.get("/", headers=B)
print("browser /:", r.status_code, r.headers["content-type"], "mdui" in r.text.lower())
assert "data-chunked" in r.text and "data-tp" in r.text
assert "16 線程" not in r.text and "瀏覽器使用圖形介面" not in r.text
assert "建立空資料夾" not in r.text and '<a href="/upload"><mdui-button>' not in r.text
print("hero cleaned OK")
r = c.get("/", headers=J)
print("curl /:", r.status_code, r.text.splitlines()[0])
assert r.text.startswith("CaveMan Drop")

r = c.get("/api", headers=J)
print("curl /api:", r.status_code, sorted(r.json().keys()))
r = c.get("/api", headers=B)
assert "API index" in r.text
print("browser /api OK")

r = c.get("/llms.txt", headers=J)
assert r.text.startswith("# CaveMan Drop")
print("llms OK")

r = c.get("/upload", headers=B)
assert "data-chunked" in r.text and "data-tp-segs" in r.text
assert "Up to 5 GB per file" in r.text and "throttled past that" in r.text
assert "Create folder" in r.text and "data-tabs" in r.text
assert "Description (optional)" in r.text
print("browser /upload OK (thread panel present)")

r = c.get("/docs", headers=B)
assert "docs-layout" in r.text
print("browser /docs OK")
# agents get the Markdown source in the language they were rendered in
TW_CURL = {"User-Agent": "curl/8.0", "Accept": "*/*", "Cookie": "lang=zh-TW"}
assert c.get("/docs/api", headers=TW_CURL).text.startswith("# API 參考")
assert c.get("/docs/api", headers=J).text.startswith("# API reference")
assert c.get("/docs", headers=J).text.startswith("# CaveMan Drop")
print("curl /docs/api OK (zh-TW and English sources)")

# --- ?auth=<PASSWORD> for proxied clients that cannot carry our cookie ---
import app.auth as _auth

anon2 = TestClient(app)                       # never logged in, no cookie
H = {**J, "X-Forwarded-Proto": "https", "CF-Connecting-IP": "203.0.113.11"}
HB = {**B, "X-Forwarded-Proto": "https", "CF-Connecting-IP": "203.0.113.11"}
assert "data-drive" in anon2.get("/?auth=passw", headers=HB).text, "?auth= must open the drive"
assert "data-drive" not in anon2.get("/?auth=passw", headers=B).text, "plain http must not take ?auth="
assert "data-drive" not in anon2.get("/?auth=wrong", headers=HB).text
r = anon2.get("/login?auth=passw", headers=HB, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == "/", "secret must be stripped on redirect"
assert "passw" not in anon2.get("/?auth=passw", headers=HB).text, "password must never be echoed"
assert anon2.get("/api/files?auth=passw", headers=H).status_code == 200
anon2.cookies.clear()   # GET /login?auth= above may have set one; the param must work alone
assert anon2.get("/api/files", headers=H).status_code == 401, "no cookie, no param"
mf2 = anon2.post("/api/folders?auth=passw", headers=H, json={"name": "param folder"})
assert mf2.status_code == 200 and mf2.json()["name"] == "param folder"
# chunked private upload with only the param
_auth._fails.clear()
u2 = str(uuid.uuid4())
anon2.post("/api/upload_chunk?auth=passw", headers=H, files={"file_chunk": ("c", b"param bytes")},
           data={"upload_id": u2, "index": "0", "filename": "pp.txt"})
m2 = anon2.post("/api/merge_chunks?auth=passw", headers=H,
                json={"upload_id": u2, "filename": "pp.txt", "total_chunks": 1})
assert m2.json()["success"]
assert anon2.get(f"/dl/{m2.json()['file_id']}", headers=H).content == b"param bytes"
# brute force is throttled on HTML pages, and the budget is per IP
_auth._fails.clear()
codes = [anon2.get("/?auth=nope", headers=HB).status_code for _ in range(12)]
assert 429 in codes, codes
_auth._fails.clear()
assert "data-drive" in anon2.get("/?auth=passw", headers=HB).text, "another IP is unaffected"
print("?auth= param (proxy case) OK")

# --- language: decided by the browser JS via the `lang` cookie, ?lang overrides ---
TW = {**B, "Cookie": "lang=zh-TW"}
EN_IP = {**B, "Cookie": "lang=en"}
zh = c.get("/", headers=TW).text
en = c.get("/", headers=EN_IP).text
assert 'lang="zh-TW"' in zh
assert "免帳號的匿名檔案分享" in zh and "首頁" in zh and "公開上傳" in zh
assert 'lang="en"' in en
assert "Anonymous file sharing" in en and "Home" in en and "Public upload" in en
assert "首頁" not in en and "免帳號" not in en, "non-zh cookie must not get Chinese"
# no cookie at all: English is the default (the JS upgrades a zh browser later)
en0 = c.get("/", headers=B).text
assert 'lang="en"' in en0 and "Anonymous file sharing" in en0
# every page ships the inline language script + ?lang override wins
for path in ("/", "/upload", "/login", "/api", "/docs"):
    r = c.get(path, headers=TW)
    assert r.status_code == 200, (path, r.status_code)
    assert "navigator.languages" in r.text, f"{path} must ship the language script"
    assert 'lang="zh-TW"' in r.text, f"{path} should be zh-TW for a zh cookie"
    assert 'lang="en"' in c.get(f"{path}?lang=en", headers=TW).text, f"{path} ?lang override failed"
zh_up = c.get("/upload", headers=TW).text
en_up = c.get("/upload", headers=EN_IP).text
assert "建立資料夾" in zh_up and "Create folder" in en_up
assert "說明（選填）" in zh_up and "Description (optional)" in en_up
assert "單檔上限 5 GB" in zh_up and "Up to 5 GB per file" in en_up
# admin pages too (?lang= override avoids stomping the session cookie)
adm = TestClient(app)
adm.post("/login", data={"password": "passw"})
zh_adm = adm.get("/?lang=zh-TW", headers=B).text
en_adm = adm.get("/?lang=en", headers=B).text
assert "我的雲端" in zh_adm and "My drive" in en_adm
assert "公開（" in zh_adm and "Public (" in en_adm
# the footer offers the other language
assert 'href="?lang=en"' in zh and 'href="?lang=zh-TW"' in en
print("language via browser JS (lang cookie + ?lang) OK")

# --- English readers must not hit a wall of Chinese ---
import re as _re

_CJK = _re.compile(r"[\u4e00-\u9fff]")
pub_folder = c.post("/api/public/folder", headers=J, json={"name": "Album"}).json()["folder_id"]
c.post("/api/public/upload", headers=J, files={"file": ("a.txt", b"english only")},
       data={"folder": pub_folder})
# names this test invented are user data, not chrome: strip them before scanning
_names_client = TestClient(app)
_names_client.post("/login", data={"password": "passw"})
_user_names = set()
for _r in (_names_client.get("/api/folders", headers=J).json()["folders"],
           _names_client.get("/api/files", headers=J).json()["files"],
           _names_client.get("/api/public/files", headers=J).json()["files"],
           _names_client.get("/api/public/files", headers=J).json()["folders"]):
    for _e in _r:
        _user_names.add(str(_e.get("name", "")))
for path in ("/", "/upload", "/login", "/api", "/docs", "/docs/index", "/docs/quickstart",
             "/docs/api", "/docs/limits", "/docs/selfhost", "/f/" + pub_folder, "/nope-404"):
    page_en = c.get(path, headers=EN_IP)
    assert page_en.status_code in (200, 404), (path, page_en.status_code)
    # Social previews have their own zh-TW copy even on the English UI.
    body = re.sub(r'<meta (?:property="og:|name="twitter:)[^>]+>', '', page_en.text)
    for _n in _user_names:          # Chinese folder/file names are the user's, not ours
        body = body.replace(_n, "")
    cjk = set(_CJK.findall(body))
    assert not cjk, f"{path} leaks Chinese to English readers: {''.join(sorted(cjk))[:40]}"
# the guide really is translated, not just relabelled
assert "Quick start" in c.get("/docs/quickstart", headers=EN_IP).text
assert "chunked upload from a script" in c.get("/docs/quickstart", headers=EN_IP).text
assert "快速開始" in c.get("/docs/quickstart", headers=TW).text
assert "Fair use" in c.get("/docs/limits", headers=EN_IP).text
assert "上傳" in c.get("/docs", headers=TW).text
print("English pages carry no Chinese OK")

# --- no probe request from the browser: it adapts from the first chunks ---
r = c.get("/upload", headers=B)
assert "data-probe" not in r.text, "browser must not fire a separate probe"
assert 'data-chunked' in r.text
js = open("app/static/app.js", encoding="utf-8").read()
assert "ADAPT_CHUNKS" in js and "probeThroughput" not in js
assert "xhr.upload.onprogress" in js, "upload speed must come from real progress events"
print("first-chunk speed adaptation OK (no probe request)")

# --- single upload: direct link, NO folder created ---
import glob as _glob
import hashlib
from app.storage import bin_path

_before = set(_glob.glob("public_uploads/*"))
_want = hashlib.sha256(b"hi caveman").hexdigest()
if os.path.exists(bin_path(_want)):  # start from a clean bin for this content
    os.remove(bin_path(_want))
f = c.post("/api/public/upload", headers=J, files={"file": ("hello.txt", b"hi caveman")})
assert f.status_code == 200
assert "folder_id" not in f.json() and "folder_url" not in f.json()
fid = f.json()["file_id"]
print("single upload OK:", f.json()["filename"], f.json()["size_bytes"])
assert set(_glob.glob("public_uploads/*")) == _before, "single upload must not create a folder"
d = c.get(f"/dl/s/{fid}", headers=J)
assert d.status_code == 200 and d.content == b"hi caveman"
assert "attachment" in d.headers["content-disposition"]
m = c.get(f"/api/public/single/{fid}", headers=J)
assert m.json()["filename"] == "hello.txt"
p = c.get(f"/dl/s/{fid}?preview=1", headers=J)
assert "inline" in p.headers["content-disposition"]
print("single download + metadata OK")

# --- content addressing: file_id is the sha256, same bytes = one stored copy ---
assert fid == _want, (fid, _want)
assert not f.json()["deduplicated"], "first copy must actually be stored"
f_again = c.post("/api/public/upload", headers=J, files={"file": ("hello.txt", b"hi caveman")})
assert f_again.json()["file_id"] == fid, "same content must reuse the same id"
assert f_again.json()["deduplicated"] is True
assert c.get(f"/dl/s/{fid}", headers=J).content == b"hi caveman"
# same bytes, different name + a folder: still one blob, two entries
f3 = c.post("/api/public/upload", headers=J, files={"file": ("copy.txt", b"hi caveman")}, data={"folder": "去重"})
dup = f3.json()["file_id"]
assert dup == fid and f3.json()["deduplicated"] is True and f3.json()["folder_id"]
assert os.path.exists(bin_path(fid))
assert len([n for n in os.listdir(os.path.dirname(bin_path(fid))) if n == fid]) == 1
print("sha256 ids + bin dedupe OK")

# --- short share code: /usercontent/<shortest unique prefix>.<ext> ---
from app.storage import short_code, resolve_short_code, MIN_CODE
code = short_code(fid)
assert code == fid[:MIN_CODE] and len(code) == 6, code
assert resolve_short_code(code) == fid
uc = c.get(f"/usercontent/{code}.txt", headers=J)
assert uc.status_code == 200 and uc.content == b"hi caveman", uc.status_code
assert "attachment" in uc.headers["content-disposition"]
assert uc.headers["cache-control"] == "public, max-age=31536000, immutable"
ucr = c.get(f"/usercontent/{code}", headers={**J, "Range": "bytes=2-5"})
assert ucr.status_code == 206 and ucr.content == b"hi caveman"[2:6], (ucr.status_code, ucr.content)
assert c.get("/usercontent/ffffff", headers=J).status_code == 404
assert c.get("/usercontent/zz", headers=J).status_code == 404
assert c.get(f"/usercontent/{fid}", headers=J).content == b"hi caveman"  # full id works too
# short links live at the root of the host now: /<code>.<ext> (the /usercontent/
# path above stays as an alias for links handed out earlier)
rt = c.get(f"/{code}.txt", headers=J)
assert rt.status_code == 200 and rt.content == b"hi caveman", rt.status_code
assert "attachment" in rt.headers["content-disposition"]
assert rt.headers["cache-control"] == "public, max-age=31536000, immutable"
assert c.get(f"/{code}", headers=J).content == b"hi caveman"
# /p suffix previews inline, same as ?preview=1, on root and /usercontent forms
for _purl in (f"/{code}.txt/p", f"/usercontent/{code}.txt/p", f"/{code}/p", f"/usercontent/{code}/p"):
    _pv = c.get(_purl, headers=J)
    assert _pv.status_code == 200 and _pv.content == b"hi caveman", (_purl, _pv.status_code)
    assert "inline" in _pv.headers["content-disposition"], (_purl, _pv.headers)
    assert _pv.headers["content-type"].startswith("text/plain")
    assert _pv.headers["cache-control"] == "public, max-age=31536000, immutable"
_qpv = c.get(f"/{code}.txt?preview=1", headers=J)
assert "inline" in _qpv.headers["content-disposition"]
# ranges browsers use for video seeking: suffix, open-ended, unsatisfiable, multi
_suf = c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=-4"})
assert _suf.status_code == 206 and _suf.content == b"eman", (_suf.status_code, _suf.content)
assert _suf.headers["content-range"] == "bytes 6-9/10"
_oe = c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=6-"})
assert _oe.status_code == 206 and _oe.content == b"eman"
assert c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=999-1000"}).status_code == 416
_mu = c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=0-1,4-5"})
assert _mu.status_code == 206 and b"hi" in _mu.content and b"av" in _mu.content
_head = c.head(f"/{code}.txt/p", headers=J)
assert _head.status_code == 200 and _head.headers["content-length"] == "10" and _head.content == b""
_etag = _pv.headers.get("etag")
assert _etag
_ir = c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=2-5", "If-Range": _etag})
assert _ir.status_code == 206 and _ir.content == b"hi caveman"[2:6]
_ir_bad = c.get(f"/{code}.txt/p", headers={**J, "Range": "bytes=2-5", "If-Range": '"stale"'})
assert _ir_bad.status_code == 200 and _ir_bad.content == b"hi caveman"
# preview of a video type gets a playable content type even though bytes are fake
from urllib.parse import urlsplit as _urlsplit
_vup = c.post("/api/public/upload", headers=J, files={"file": ("clip.mkv", b"fake matroska bytes")})
_vpath = _urlsplit(_vup.json()["short_url"]).path
_vpv = c.get(_vpath + "/p", headers=J)
assert _vpv.status_code == 200 and _vpv.headers["content-type"].startswith("video/x-matroska"), _vpv.headers
assert "inline" in _vpv.headers["content-disposition"]
assert c.get("/favicon.ico", headers=J).status_code == 404, "non-hex stems must 404"
assert c.get("/robots.txt", headers=J).status_code == 404
# a 6-char clash between two different files pushes the newcomer to 7 chars
fake = {"codes": {}, "hashes": {}}
import app.storage as _st2
real_load, real_save = _st2._load_index, _st2._save_index
try:
    _st2._load_index = lambda: {"codes": dict(fake["codes"]), "hashes": dict(fake["hashes"])}
    _st2._save_index = lambda idx: fake.update(codes=dict(idx["codes"]), hashes=dict(idx["hashes"]))
    h1 = "abcdef" + "1" * 58
    h2 = "abcdef" + "2" * 58
    assert short_code(h1) == "abcdef"
    assert short_code(h2) == "abcdef2", "clashing prefix must grow to 7 chars"
    assert resolve_short_code("abcdef2") == h2
    # and a third file whose 7 chars also clash grows again
    h3 = "abcdef2" + "3" * 57
    assert short_code(h3) == "abcdef23"
finally:
    _st2._load_index, _st2._save_index = real_load, real_save
print("short codes OK (6 chars, grows on clash)")

# --- custom description via the API ---
desc_up = c.post("/api/public/upload", headers=J,
                 files={"file": ("note.txt", b"described bytes")},
                 data={"description": "週會記錄 2026-09-28"})
assert desc_up.json()["description"] == "週會記錄 2026-09-28", desc_up.json()
dfid = desc_up.json()["file_id"]
dm = c.get(f"/api/public/single/{dfid}", headers=J)
assert dm.json()["description"] == "週會記錄 2026-09-28"
dshort = dm.json()["short_url"]
assert dshort.endswith(".txt") and "usercontent.qiuhuang.dev/" in dshort
assert "/usercontent/" not in dshort, dshort
assert c.get(dshort.replace("http://testserver", ""), headers=J).content == b"described bytes"
# control characters stripped, long text capped
d2 = c.post("/api/public/upload", headers=J, files={"file": ("n2.txt", b"two")},
            data={"description": "bad\x00chars" + "x" * 400})
assert "\x00" not in d2.json()["description"] and len(d2.json()["description"]) <= 200
hm = c.get("/upload", headers=B)
assert 'name="description"' in hm.text
print("custom description OK")

# --- folder flow: explicit create with name, then join ---
cf = c.post("/api/public/folder", headers=J, json={"name": "派對"})
assert cf.status_code == 200 and cf.json()["folder_name"] == "派對"
folder = cf.json()["folder_id"]
f2 = c.post("/api/public/upload", headers=J, files={"file": ("j.txt", b"joined")}, data={"folder": folder})
assert f2.json()["folder_id"] == folder
jfid = f2.json()["file_id"]

g = c.get(f"/api/public/folder/{folder}", headers=J)
assert g.status_code == 200 and len(g.json()["files"]) == 1
g = c.get(f"/api/public/folder/{folder}", headers=B)
assert "data-mt-download" in g.text and "data-preview" in g.text
print("folder json+html OK")

d = c.get(f"/dl/pub/{folder}/{jfid}", headers=J)
assert d.status_code == 200 and d.content == b"joined"
print("folder download OK")

# --- whole folder as a streamed .zip (public + private) + short_url host ---
zc = c.get(f"/zip/f/{folder}", headers=J)
assert zc.status_code == 200 and zc.content[:2] == b"PK", "public zip must be a zip"
assert b"j.txt" in zc.content
assert "attachment" in zc.headers["content-disposition"], zc.headers.get("content-disposition")
f2b = c.post("/api/public/upload", headers=J, files={"file": ("j.txt", b"dup!")}, data={"folder": folder})
assert f2b.json()["short_url"].startswith("https://usercontent.qiuhuang.dev/") and "/usercontent/" not in f2b.json()["short_url"], \
    f2b.json().get("short_url")
print("public zip + short_url host OK")

h = c.get(f"/f/{folder}", headers=B)
assert "Public folder" in h.text and "Add files to this folder" in h.text
assert "派對" in h.text and "<code>" not in h.text
print("share page OK")

# --- folder ownership + perms: readonly / upload-only / both, session-owned ---
own = TestClient(app)   # fresh browser-ish session, never logged in, keeps cookies
OW = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120",
      "Origin": "https://x.dev", "Accept": "*/*"}
pf = own.post("/api/public/folder", headers=OW, json={"name": "家人", "perm": "readonly"})
assert pf.status_code == 200 and pf.json()["perm"] == "readonly", pf.text
assert pf.json()["owned"] is True
perm_ro = pf.json()["folder_id"]
# the owner session can always write; an outsider cannot
own_up = own.post("/api/public/upload", headers=OW,
                  files={"file": ("own.txt", b"family")}, data={"folder": perm_ro})
assert own_up.status_code == 200, own_up.text
no_up = anon2.post("/api/public/upload", headers=J,
                   files={"file": ("bad.txt", b"net")}, data={"folder": perm_ro})
assert no_up.status_code == 403, no_up.status_code
no_url = anon2.post("/api/public/upload_url", headers=J,
                    json={"url": "https://example.invalid/x.bin", "folder": perm_ro})
assert no_url.status_code == 403
# reading a readonly folder stays open to everyone
g = anon2.get(f"/api/public/folder/{perm_ro}", headers=J)
assert g.status_code == 200 and g.json()["perm"] == "readonly"
dl_ro = anon2.get(f"/dl/pub/{perm_ro}/{own_up.json()['file_id']}", headers=J)
assert dl_ro.status_code == 200 and dl_ro.content == b"family"
# only the owner session manages it — rename / perm / delete, no login
rn = own.post("/api/public/folder/rename", headers=OW,
              json={"folder_id": perm_ro, "name": "家人2"})
assert rn.status_code == 200, rn.text
assert anon2.post("/api/public/folder/rename", headers=J,
                  json={"folder_id": perm_ro, "name": "x"}).status_code == 401
assert anon2.post(f"/delpubdir/{perm_ro}", headers=J).status_code == 401
# upload-only: outsiders may drop files but cannot read or list
pc = own.post("/api/public/folder/perm", headers=OW,
              json={"folder_id": perm_ro, "perm": "upload"})
assert pc.status_code == 200 and pc.json()["perm"] == "upload"
_drop_preview = anon2.get(f"/og/f/{perm_ro}.png")
assert _drop_preview.status_code == 200
up2 = anon2.post("/api/public/upload", headers=J,
                 files={"file": ("drop.txt", b"give")}, data={"folder": perm_ro})
assert up2.status_code == 200
assert own.get(f"/og/f/{perm_ro}.png").content == _drop_preview.content
assert anon2.get(f"/api/public/folder/{perm_ro}", headers=J).status_code == 403
assert anon2.get(f"/dl/pub/{perm_ro}/{own_up.json()['file_id']}", headers=J).status_code == 403
assert anon2.get(f"/zip/f/{perm_ro}", headers=J).status_code == 403
# back to both
assert own.post("/api/public/folder/perm", headers=OW,
                json={"folder_id": perm_ro, "perm": "both"}).json()["perm"] == "both"
assert anon2.get(f"/api/public/folder/{perm_ro}", headers=J).status_code == 200
assert anon2.get(f"/og/f/{perm_ro}.png").content != _drop_preview.content
# the owner sees the permission switcher on the folder page; then deletes it
fh = own.get(f"/f/{perm_ro}", headers=B)
assert "data-perm-set" in fh.text, "owner must see the perm switcher"
assert own.post(f"/delpubdir/{perm_ro}", headers=OW).status_code == 200
print("public folder perms + session ownership OK")

# --- public 16-thread chunked upload (everyone, no login) ---
puid = str(uuid.uuid4())
pblob = b"y" * 1000
for i in range(2):
    rr = c.post("/api/public/chunk", headers=J,
                files={"file_chunk": ("c", pblob if i == 0 else b"z")},
                data={"upload_id": puid, "index": str(i), "filename": "pub.bin"})
    assert rr.status_code == 200, rr.text
    assert rr.json()["threads"] == 16 and not rr.json()["throttled"]
m = c.post("/api/public/merge_chunks", headers=J,
           json={"upload_id": puid, "filename": "pub.bin", "total_chunks": 2})
assert m.status_code == 200 and m.json()["size_bytes"] == 1001
assert "folder_id" not in m.json(), "chunked merge without folder must stay single"
pfid = m.json()["file_id"]
assert pfid == hashlib.sha256(pblob + b"z").hexdigest(), "merged file_id must be the content sha256"
d = c.get(f"/dl/s/{pfid}", headers=J)
assert d.content == pblob + b"z"
print("public chunked upload+merge OK")

# --- bandwidth tiers: 100MB->90, 1GB->80 ... floor 40, reset per window ---
from app import storage as _st
assert _st.throttle_mbps_for(50 * 1024 * 1024) is None
assert _st.throttle_mbps_for(150 * 1024 * 1024) == 90
assert _st.throttle_mbps_for(int(1.2 * 1024**3)) == 80
assert _st.throttle_mbps_for(int(2.5 * 1024**3)) == 70
assert _st.throttle_mbps_for(int(9 * 1024**3)) == 40
_st.bw_record("9.9.9.9", None, 150 * 1024 * 1024)
st = _st.bw_status("9.9.9.9")
assert st["throttled"] and st["threads"] == 16 and st["throttle_mbps"] == 90
st2 = _st.bw_status("8.8.8.8")
assert not st2["throttled"] and st2["threads"] == 16
print("bandwidth tiers OK")

# --- CF real IP: chunk recorded under CF-Connecting-IP, not peer ---
rr = c.post("/api/public/chunk", headers={**J, "CF-Connecting-IP": "1.2.3.4"},
            files={"file_chunk": ("c", b"cf")},
            data={"upload_id": str(uuid.uuid4()), "index": "0", "filename": "cf.bin"})
assert rr.status_code == 200
assert _st.bw_total("ip:1.2.3.4") == 2
print("CF real IP OK")

# --- high chunk indices accepted (big files) ---
big_uid = str(uuid.uuid4())
rr = c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", b"hi")},
            data={"upload_id": big_uid, "index": "2048", "filename": "huge.bin"})
assert rr.status_code == 200, rr.text
import shutil
shutil.rmtree(f"airdrop_tmp/pub_{big_uid}", ignore_errors=True)
print("high chunk index OK")

# --- scheme follows the request: https in -> https links out ---
r = c.get("/api", headers=J)
assert r.json()["endpoints"]["download"]["url"].startswith("http://testserver"), r.json()["endpoints"]["download"]["url"]
fwd = {**J, "X-Forwarded-Proto": "https", "X-Forwarded-Host": "file.chiuhuang.dev"}
r = c.get("/api", headers=fwd)
assert r.json()["endpoints"]["single_download"]["url"] == "https://file.chiuhuang.dev/dl/s/{file_id}", r.json()["endpoints"]["single_download"]["url"]
r = c.get("/llms.txt", headers=fwd)
assert "https://file.chiuhuang.dev/api/public/upload" in r.text
r = c.post("/api/public/upload", headers=fwd, files={"file": ("s.txt", b"secure")})
assert r.json()["download_url"].startswith("https://file.chiuhuang.dev/dl/s/")
r = c.post("/api/public/folder", headers=fwd, json={"name": "派對2"})
assert r.json()["folder_url"].startswith("https://file.chiuhuang.dev/f/")
r = c.get(f"/f/{folder}", headers={**B, "X-Forwarded-Proto": "https", "X-Forwarded-Host": "file.chiuhuang.dev"})
assert f'data-copy="https://file.chiuhuang.dev/f/{folder}"' in r.text
assert "http://" not in r.text
r = c.post("/api/public/upload", headers=J, files={"file": ("f.txt", b"fwd")})
assert r.json()["download_url"].startswith("http://testserver/"), "plain http request must stay http"
print("https/http base_url OK")

from app.config import settings as _cfg
_old_base = _cfg.public_base_url
_cfg.public_base_url = "https://fixed.example.com"
try:
    r = c.get("/api", headers={**J, "X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.test"})
    assert r.json()["endpoints"]["upload"]["url"] == "https://fixed.example.com/api/public/upload"
finally:
    _cfg.public_base_url = _old_base
print("PUBLIC_BASE_URL override OK")

# --- forwarded header edge cases (app.urls) ---
from starlette.requests import Request as _Request
from app.urls import base_url as _base_url


def _fake_request(headers):
    hdrs = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return _Request({"type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
                     "path": "/", "raw_path": b"/", "query_string": b"", "root_path": "",
                     "headers": hdrs, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 20042)})


assert _base_url(_fake_request({"host": "a.test"})) == "http://a.test"
assert _base_url(_fake_request({"host": "a.test", "x-forwarded-proto": "https, http"})) == "https://a.test"
assert _base_url(_fake_request({"host": "a.test", "x-forwarded-ssl": "on"})) == "https://a.test"
assert _base_url(_fake_request({"host": "a.test", "forwarded": "proto=https;host=cdn.test"})) == "https://cdn.test"
assert _base_url(_fake_request({"host": "a.test", "x-forwarded-proto": "gopher"})) == "http://a.test"
assert _base_url(_fake_request({"host": "a.test", "x-forwarded-host": "evil.test/p"})) == "http://a.test"
print("forwarded header edge cases OK")

# --- folder field accepts an id OR a free-text name ---
byname = c.post("/api/public/upload", headers=J, files={"file": ("n.txt", b"named")}, data={"folder": "我的相簿"})
assert byname.status_code == 200, byname.text
assert byname.json()["folder_name"] == "我的相簿"
named_folder = byname.json()["folder_id"]
g = c.get(f"/api/public/folder/{named_folder}", headers=J)
assert [f["name"] for f in g.json()["files"]] == ["n.txt"]
h = c.get(f"/f/{named_folder}", headers=B)
assert "我的相簿" in h.text
nuid = str(uuid.uuid4())
c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", b"chunked-name")},
       data={"upload_id": nuid, "index": "0", "filename": "cn.txt"})
mn = c.post("/api/public/merge_chunks", headers=J,
            json={"upload_id": nuid, "filename": "cn.txt", "total_chunks": 1, "folder": "合併資料夾"})
assert mn.json()["folder_name"] == "合併資料夾" and mn.json()["folder_url"].startswith("http://testserver/f/")
print("folder name as text OK")

# --- 1MB probe tags the real IP with a thread count ---
probe_body = b"p" * (1024 * 1024)
pr = c.post("/api/public/probe", headers={**J, "CF-Connecting-IP": "5.6.7.8"},
            files={"probe": ("probe.bin", probe_body)})
assert pr.status_code == 200, pr.text
assert pr.json()["you"] == "5.6.7.8" and pr.json()["threads"] == 16
# a client that measured 1s for the probe is slow -> more threads
slow = c.post("/api/public/probe", headers={**J, "CF-Connecting-IP": "5.6.7.9"},
              files={"probe": ("probe.bin", probe_body)}, data={"ms": "1000"})
assert slow.json()["threads"] == 128 and abs(slow.json()["mbps"] - 8.39) < 0.01, slow.json()
# bogus client timing is ignored, server-side timing used instead
bogus = c.post("/api/public/probe", headers={**J, "CF-Connecting-IP": "5.6.7.10"},
               files={"probe": ("probe.bin", probe_body)}, data={"ms": "abc"})
assert bogus.json()["threads"] == 16
rr = c.post("/api/public/chunk", headers={**J, "CF-Connecting-IP": "5.6.7.8"},
            files={"file_chunk": ("c", b"z")},
            data={"upload_id": str(uuid.uuid4()), "index": "0", "filename": "t.bin"})
assert rr.json()["threads_tagged"] == 16
from app.storage import threads_for_speed
assert threads_for_speed(1024 * 1024) == 128 and threads_for_speed(20 * 1024 * 1024) == 16
# 95 Mbps real throughput must land on 16 threads, not 64
assert threads_for_speed(95 * 1_000_000 / 8) == 16, "95 Mbps should be 16 threads"
assert threads_for_speed(40 * 1_000_000 / 8) == 32
assert threads_for_speed(16 * 1_000_000 / 8) == 64
assert threads_for_speed(8 * 1_000_000 / 8) == 128
print("probe + IP tag OK")

# --- login -> private mode, public upload hidden ---
# Push the test IP over budget first: private session must stay exempt.
_st.bw_record("testclient", None, 200 * 1024 * 1024)
r = c.post("/login", headers=J, data={"password": "passw"})
assert r.status_code == 200
print("login OK")

# --- private folders: share links get view / upload / both ---
mkdir = c.post("/api/folders", headers=J, json={"name": "兩可", "perm": "both"})
assert mkdir.status_code == 200 and mkdir.json()["perm"] == "both", mkdir.text
pboth = mkdir.json()["folder_id"]
sh_def = c.post(f"/api/folders/{pboth}/share", headers=J, json={})
assert sh_def.status_code == 200 and sh_def.json()["mode"] == "both", sh_def.text
both_page = anon2.get(f"/s/{sh_def.json()['token']}", headers=B)
assert "/api/share/merge_chunks" in both_page.text, "both-mode link must allow uploads"
# a view-only link forbids uploads (mode is checked before anything else)
sh_v = c.post(f"/api/folders/{pboth}/share", headers=J, json={"mode": "view"})
assert sh_v.status_code == 200
mv = anon2.post("/api/share/merge_chunks", headers=J,
                json={"upload_id": "x", "filename": "a.txt", "total_chunks": 1,
                      "token": sh_v.json()["token"]})
assert mv.status_code == 403, mv.status_code
mv = anon2.post("/api/share/merge_chunks", headers=J,
                json={"upload_id": "x", "filename": "a.txt", "total_chunks": 1,
                      "token": "no-such-token"})
assert mv.status_code == 404
print("private share modes (view / upload / both) OK")

r = c.get("/", headers=B)
assert "My drive" in r.text and "data-chunked" in r.text
assert "data-drive" in r.text
# Drive layout: the two icons live in the same header as the title, and folders
# and files share one list.
head = r.text[r.text.index('class="drive-head"'):r.text.index('class="drive-head"') + 1200]
assert "data-new-folder" in head and "data-drive-upload" in head, "icons in the header"
assert "My drive · Files (" in head
assert "No folders yet" not in r.text and "Drop files here" not in r.text, "no clutter"
assert 'class="crumb"' in r.text and 'data-dropscope="private"' in r.text
assert 'data-dropscope="public"' in r.text
# one list holds both folder rows and file rows
assert r.text.count('<mdui-list class="file-list">') == 2, "one list per tab"
assert 'class="frow"' in r.text
# two tabs only: the drive and the public area
assert 'value="drive"' in r.text and 'value="public"' in r.text
assert 'value="all"' not in r.text and 'value="folders"' not in r.text, "no more tab soup"
# footer: links only, no rules sentence, no tagline
foot = r.text[r.text.index('class="pagebar"'):]
assert "/legal" not in foot and "llms.txt" in foot and "Limits" in foot
assert "Lawful use only" not in r.text and "offending content" not in r.text
assert "machines and AI" not in r.text
print("private-mode dashboard OK (drive: one list, icons in header)")

# --- a private-only host shows the login page and nothing public ---
PVF = {**B, "Host": "pvf.chiuhuang.dev"}
anon3 = TestClient(app)
r = anon3.get("/", headers=PVF)
assert r.status_code == 200 and 'name="password"' in r.text, "pvf / must be the login page"
assert "data-chunked" not in r.text, "no public upload form on a private-only host"
assert 'href="/upload"' not in r.text and 'href="/docs"' not in r.text, "no public nav"
assert anon3.get("/upload", headers=PVF, follow_redirects=False).status_code == 303
pvf = TestClient(app)
pvf.post("/login", data={"password": "passw"})
r = pvf.get("/", headers=PVF)
assert "data-drive" in r.text and 'data-solo' in r.text, "drive only, no tabs"
assert "mdui-tabs" not in r.text and 'data-tabpanel="public"' not in r.text
assert "data-chunked" in r.text, "the private uploader is still there"
# the same session on another host keeps the full interface
r = pvf.get("/", headers=B)
assert "mdui-tabs" in r.text and 'data-tabpanel="public"' in r.text
# ?auth= still opens the drive on the private host
assert "data-drive" in anon3.get("/?auth=passw", headers={**PVF, "X-Forwarded-Proto": "https"}).text
print("private-only host OK (pvf: login page, drive with no tabs)")

r = c.get("/upload", headers=B, follow_redirects=False)
assert r.status_code == 303, "logged-in /upload should redirect to /"
print("logged-in /upload redirect OK")

h = c.get(f"/f/{folder}", headers=B)
# Signed-in users may use the public-folder upload form directly (session
# ownership made the old sign-out-first card contradictory — it is gone).
assert "data-chunked" in h.text, "upload form on the public folder page when signed in"
assert "Sign out to upload" not in h.text
print("folder page shows upload form when logged in OK")

# --- 16-thread style chunked upload (sequential here, same endpoints) ---
uid = str(uuid.uuid4())
blob = b"x" * (3 * 1024 * 1024 + 17)
CS = 4 * 1024 * 1024
total = (len(blob) + CS - 1) // CS
for i in range(total):
    rr = c.post("/api/upload_chunk", headers=J, files={"file_chunk": ("c", blob[i*CS:(i+1)*CS])},
                data={"upload_id": uid, "index": str(i), "filename": "big.bin"})
    assert rr.status_code == 200, rr.text
    assert rr.json().get("exempt") is True and rr.json()["threads"] == 16
m = c.post("/api/merge_chunks", headers=J, json={"upload_id": uid, "filename": "big.bin", "total_chunks": total})
assert m.json()["success"]
priv_id = m.json()["file_id"]
print("chunked upload+merge OK:", total, "chunk(s)")

# private merge returns an obscure-subdomain short link; host AND code must match
_pshort = m.json()["short_url"]
assert _pshort.startswith("https://userc") and "ntent.qiuhuang.dev/" in _pshort, _pshort
_pparts = _urlsplit(_pshort)
_phost, _ppath = _pparts.netloc, _pparts.path
assert re.fullmatch(r"userc[a-z0]ntent", _phost.split(".")[0]), _phost
assert re.fullmatch(r"/[a-z0-9]{5}\.bin", _ppath), _ppath
_pget = c.get(_ppath, headers={"Host": _phost, **J})
assert _pget.status_code == 200 and _pget.content == blob, _pget.status_code
assert _pget.headers["cache-control"] == "private, no-store"
_pprev = c.get(_ppath + "/p", headers={"Host": _phost, **J})
assert _pprev.status_code == 200 and "inline" in _pprev.headers["content-disposition"]
assert c.get(_ppath, headers={"Host": "usercxf9qntent.qiuhuang.dev", **J}).status_code == 404  # gibberish infix not allowed
_wrong = "/" + ("a" if _ppath[1] != "a" else "b") + _ppath[2:]
assert c.get(_wrong, headers={"Host": _phost, **J}).status_code == 404
# the drive listing copies the short link by default for private rows
assert _pshort in c.get("/", headers=B).text
# signed-in callers skip the anonymous 90 Mbps pace on public chunks too
_pc = c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", b"zz")},
             data={"upload_id": str(uuid.uuid4()), "index": "0", "filename": "x.bin"})
assert _pc.json().get("exempt") is True, _pc.json()
print("private obscure short link + signed-in public exemption OK")

# --- hash-claim dedupe: check -> random slice proof -> merge reuses the link ---
import hashlib as _hl
_claim_bytes = b"claimable content " * 1000
_csha = _hl.sha256(_claim_bytes).hexdigest()
_first = c.post("/api/public/upload", headers=J, files={"file": ("claim.txt", _claim_bytes)})
assert _first.json()["file_id"] == _csha
_chk = c.post("/api/public/check_hash", headers=J, json={"sha256": _csha, "size": len(_claim_bytes)})
assert _chk.json()["exists"] is True, _chk.json()
_o, _l, _cid = _chk.json()["offset"], _chk.json()["length"], _chk.json()["claim_id"]
_bad = c.post("/api/claim_proof", data={"claim_id": _cid}, files={"file_chunk": ("c", b"x" * _l)})
assert _bad.status_code == 403 and _bad.json()["ok"] is False
_good = c.post("/api/claim_proof", data={"claim_id": _cid}, files={"file_chunk": ("c", _claim_bytes[_o:_o + _l])})
assert _good.json()["ok"] is True
_cm = c.post("/api/public/merge_chunks", headers=J, json={"sha256": _csha, "claim_id": _cid, "filename": "claim-again.txt"})
assert _cm.status_code == 200 and _cm.json()["file_id"] == _csha and _cm.json()["deduplicated"] is True, _cm.text
assert _cm.json()["short_url"] == _first.json()["short_url"]
_cm2 = c.post("/api/public/merge_chunks", headers=J, json={"sha256": _csha, "claim_id": _cid, "filename": "twice.txt"})
assert _cm2.status_code == 403  # single-use
assert c.post("/api/public/check_hash", headers=J,
              json={"sha256": _hl.sha256(b"nope").hexdigest(), "size": 4}).json()["exists"] is False
# private claim (authed): same blob claimed into the private drive
_pchk = c.post("/api/check_hash", headers=J, json={"sha256": _csha, "size": len(_claim_bytes)})
assert _pchk.json()["exists"] is True, _pchk.json()
_po, _pl, _pcid = _pchk.json()["offset"], _pchk.json()["length"], _pchk.json()["claim_id"]
assert c.post("/api/claim_proof", data={"claim_id": _pcid},
              files={"file_chunk": ("c", _claim_bytes[_po:_po + _pl])}).json()["ok"] is True
_pm = c.post("/api/merge_chunks", headers=J, json={"sha256": _csha, "claim_id": _pcid, "filename": "claim-priv.txt"})
assert _pm.status_code == 200 and _pm.json()["file_id"] == _csha and _pm.json()["deduplicated"] is True, _pm.text
assert _pm.json()["short_url"].startswith("https://userc")
print("hash-claim dedupe OK")

# --- chunk matching (resume): check_chunks reports only hash+size matches ---
_st._upload_log.clear()  # per-IP upload budget is shared by the whole script; reset it here
_resume_bytes = b"resume-me" * 5000 + b"tail"
_rsha = [_hl.sha256(_resume_bytes[i:i + 1000]).hexdigest() for i in range(0, len(_resume_bytes), 1000)]
_ruid = str(uuid.uuid4())
for _ri in (0, 1):
    _resp = c.post("/api/public/chunk", headers=J,
                   files={"file_chunk": ("c", _resume_bytes[_ri * 1000:(_ri + 1) * 1000])},
                   data={"upload_id": _ruid, "index": str(_ri), "filename": "resume.bin"})
    assert _resp.status_code == 200, _resp.text
_chk = c.post("/api/public/check_chunks", headers=J, json={
    "upload_id": _ruid,
    "chunks": [{"index": i, "sha256": h, "size": min(1000, len(_resume_bytes) - i * 1000)}
               for i, h in enumerate(_rsha)]})
assert _chk.status_code == 200 and _chk.json()["have"] == [0, 1], _chk.text
# a wrong hash or wrong size must not count as present
_badchk = c.post("/api/public/check_chunks", headers=J, json={
    "upload_id": _ruid,
    "chunks": [{"index": 0, "sha256": _hl.sha256(b"nope").hexdigest(), "size": 1000},
               {"index": 1, "sha256": _rsha[1], "size": 999}]})
assert _badchk.json()["have"] == [], _badchk.text
assert c.post("/api/public/check_chunks", headers=J, json={
    "upload_id": "not-a-uuid", "chunks": []}).status_code == 400
# upload only the missing tail, then merge with per-chunk pins
for _ri in range(2, len(_rsha)):
    c.post("/api/public/chunk", headers=J,
           files={"file_chunk": ("c", _resume_bytes[_ri * 1000:(_ri + 1) * 1000])},
           data={"upload_id": _ruid, "index": str(_ri), "filename": "resume.bin"})
_rm = c.post("/api/public/merge_chunks", headers=J, json={
    "upload_id": _ruid, "filename": "resume.bin", "total_chunks": len(_rsha),
    "chunk_hashes": _rsha})
assert _rm.status_code == 200 and _rm.json()["file_id"] == _hl.sha256(_resume_bytes).hexdigest(), _rm.text
assert c.get(f"/dl/s/{_rm.json()['file_id']}", headers=J).content == _resume_bytes
# merge-time pin: a wrong part is rejected with 409 and dropped, retry works
_muid = str(uuid.uuid4())
_wrong = b"WRONG" * 200
_want = b"right" * 200
c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", _wrong)},
       data={"upload_id": _muid, "index": "0", "filename": "pin.bin"})
_mm = c.post("/api/public/merge_chunks", headers=J, json={
    "upload_id": _muid, "filename": "pin.bin", "total_chunks": 1,
    "chunk_hashes": [_hl.sha256(_want).hexdigest()]})
assert _mm.status_code == 409 and "Chunk 0 hash mismatch" in _mm.json()["detail"], _mm.text
assert not os.path.exists(f"airdrop_tmp/pub_{_muid}/part_0"), "mismatched part must be dropped"
c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", _want)},
       data={"upload_id": _muid, "index": "0", "filename": "pin.bin"})
assert c.post("/api/public/merge_chunks", headers=J, json={
    "upload_id": _muid, "filename": "pin.bin", "total_chunks": 1,
    "chunk_hashes": [_hl.sha256(_want).hexdigest()]}).json()["success"]
# malformed pins are a 400, not a silent pass
assert c.post("/api/public/merge_chunks", headers=J, json={
    "upload_id": _muid, "filename": "pin.bin", "total_chunks": 1,
    "chunk_hashes": ["not-a-hash"]}).status_code == 400
# private probe needs auth; authed works (c is logged in by now)
_puuid = str(uuid.uuid4())
c.post("/api/upload_chunk", headers=J, files={"file_chunk": ("c", b"privpart")},
       data={"upload_id": _puuid, "index": "0", "filename": "pp.bin"})
_pchk2 = c.post("/api/check_chunks", headers=J, json={"upload_id": _puuid, "chunks": [
    {"index": 0, "sha256": _hl.sha256(b"privpart").hexdigest(), "size": 8}]})
assert _pchk2.json()["have"] == [0], _pchk2.text
assert anon2.post("/api/check_chunks", headers=J, json={"upload_id": _puuid, "chunks": [
    {"index": 0, "sha256": _hl.sha256(b"privpart").hexdigest(), "size": 8}]}).status_code == 401
print("chunk matching / resume + merge pins OK")

# --- server-first-bytes SSE dedupe: server searches, challenges, claims ---
_st._upload_log.clear()
_watch_content = b"watch-me-first-bytes " * 2000
_wfid = _hl.sha256(_watch_content).hexdigest()
_wup = c.post("/api/public/upload", headers=J, files={"file": ("watch.bin", _watch_content)})
assert _wup.json()["file_id"] == _wfid, _wup.text
from app.storage import (
    claim_prove as _claim_prove,
    find_blob_by_prefix as _find_prefix,
    watch_connect as _watch_connect,
    watch_mark_claimed as _watch_claimed,
    watch_open as _watch_open,
    watch_search_first_chunk as _watch_search,
)
import asyncio as _asyncio
assert _find_prefix(_watch_content[:4096], len(_watch_content)) == _wfid
assert _find_prefix(_watch_content, len(_watch_content)) == _wfid  # exact single-send path
assert _find_prefix(b"WRONG" * 1000, len(_watch_content)) is None
assert _find_prefix(_watch_content[:4096], len(_watch_content) + 1) is None
assert _find_prefix(_watch_content[:4096], 0) is None


async def _watch_flow():
    _uid = str(uuid.uuid4())
    _sess = _watch_open("pub", _uid)
    await _watch_search("pub", _uid, _watch_content[:4096], len(_watch_content))
    _ev = await _asyncio.wait_for(_sess["queue"].get(), 5)
    assert _ev["type"] == "challenge" and _ev["sha256"] == _wfid, _ev
    _proof = _watch_content[_ev["offset"]:_ev["offset"] + _ev["length"]]
    assert _claim_prove(_ev["claim_id"], _proof), "challenged slice must prove possession"
    assert _watch_claimed(_ev["claim_id"]) == _wfid
    _ev2 = await _asyncio.wait_for(_sess["queue"].get(), 5)
    assert _ev2["type"] == "claimed" and _ev2["sha256"] == _wfid, _ev2
    # the search runs once per upload: a repeat first chunk queues nothing
    await _watch_search("pub", _uid, _watch_content[:4096], len(_watch_content))
    try:
        await _asyncio.wait_for(_sess["queue"].get(), 0.3)
        raise AssertionError("second search must not queue another challenge")
    except _asyncio.TimeoutError:
        pass
    # but a fresh SSE connection (retry with the same deterministic
    # upload_id) re-arms it: the retry must get its own challenge
    _watch_connect("pub", _uid)
    await _watch_search("pub", _uid, _watch_content[:4096], len(_watch_content))
    _ev3 = await _asyncio.wait_for(_sess["queue"].get(), 5)
    assert _ev3["type"] == "challenge" and _ev3["claim_id"] != _ev["claim_id"], _ev3


_asyncio.run(_watch_flow())


async def _watch_nomatch_flow():
    _uid = str(uuid.uuid4())
    _sess = _watch_open("pub", _uid)
    await _watch_search("pub", _uid, b"nope" * 1000, len(_watch_content))
    _ev = await _asyncio.wait_for(_sess["queue"].get(), 5)
    assert _ev["type"] == "nomatch", _ev


_asyncio.run(_watch_nomatch_flow())
# the chunk endpoint itself drives the search when total_size is sent
_wuid3 = str(uuid.uuid4())
_ck = c.post("/api/public/chunk", headers=J,
             files={"file_chunk": ("c", _watch_content[:4096])},
             data={"upload_id": _wuid3, "index": "0", "filename": "watch.bin",
                   "total_size": str(len(_watch_content))})
assert _ck.status_code == 200, _ck.text
_sess3 = _watch_open("pub", _wuid3)
assert _sess3["sha256"] == _wfid and _sess3["claim_id"], "chunk 0 must trigger the server search"
# SSE endpoints: bad id, auth, and a live stream opening
assert c.get("/api/public/upload-watch", params={"upload_id": "nope"}, headers=J).status_code == 400
assert anon2.get("/api/check-upload-watch", params={"upload_id": str(uuid.uuid4())},
                 headers=J).status_code == 401
with c.stream("GET", "/api/public/upload-watch",
              params={"upload_id": str(uuid.uuid4())}, headers=J) as _wr:
    assert _wr.status_code == 200 and "text/event-stream" in _wr.headers["content-type"]
    assert next(_wr.iter_lines()) == ": connected"
print("server-first-bytes SSE dedupe OK")

# --- browser JS: no whole-file hashing on the phone; SSE + JIT matching ---
_js = open("app/static/app.js", encoding="utf-8").read()
assert "await file.arrayBuffer()" not in _js, "whole-file load crashes iOS Safari"
assert "hashFileStreaming" not in _js and "hash-worker" not in _js, "phone must not hash whole files"
assert "EventSource" in _js and "upload-watch" in _js and "total_size" in _js
assert "claim_proof" in _js and "setClaim" in _js
assert "provisionalUploadId" in _js and "sha256HexOfChunk" in _js
assert "check_chunks" in _js and "chunk_hashes" in _js and "state.have.add" in _js
assert "IS_IOS" in _js and "MAX_THREADS" in _js
assert "function makeSha256" in open("app/static/sha256.js", encoding="utf-8").read()
# static assets revalidate (no heuristic freshness) and pages version them,
# so a phone can never keep running a stale pre-fix app.js after a deploy.
_st_js = c.get("/static/app.js", headers=J)
assert _st_js.headers.get("cache-control") == "no-cache", _st_js.headers
assert not os.path.exists("app/static/hash-worker.js"), "hash worker retired: server does the calcs"
_page = c.get("/upload", headers=B).text
assert "/static/app.js?v=" in _page and "/static/sha256.js?v=" in _page, "static URLs must be versioned"
print("server-calc browser code OK")

# --- shared blob: deleting one entry/link must not break the others ---
_sb = b"shared everywhere content " * 500
_sfid = _hl.sha256(_sb).hexdigest()
_s1 = c.post("/api/public/upload", headers=J, files={"file": ("shared.bin", _sb)})
assert _s1.json()["file_id"] == _sfid
_sshort = _urlsplit(_s1.json()["short_url"]).path
_shf = c.post("/api/public/folder", headers=J, json={"name": "shared-folder"})
_sfolder = _shf.json()["folder_id"]
_s2 = c.post("/api/public/upload", headers=J, files={"file": ("shared.bin", _sb)}, data={"folder": _sfolder})
assert _s2.json()["file_id"] == _sfid and _s2.json()["deduplicated"] is True
_suid = str(uuid.uuid4())
c.post("/api/upload_chunk", headers=J, files={"file_chunk": ("c", _sb)},
       data={"upload_id": _suid, "index": "0", "filename": "shared.bin"})
_sm = c.post("/api/merge_chunks", headers=J,
             json={"upload_id": _suid, "filename": "shared.bin", "total_chunks": 1})
assert _sm.json()["file_id"] == _sfid
_sparts = _urlsplit(_sm.json()["short_url"])
_sshort_p, _spath_p = _sparts.netloc, _sparts.path
# delete only the single; folder copy, short link, and private link all survive
assert c.post(f"/delpub/{_sfid}?folder=", headers=J).json()["deleted"] == 1
assert c.get(f"/dl/pub/{_sfolder}/{_sfid}", headers=J).content == _sb
assert c.get(_sshort, headers=J).content == _sb
assert c.get(_spath_p, headers={"Host": _sshort_p, **J}).content == _sb
assert os.path.exists(bin_path(_sfid))
# delete only the folder copy; private link and blob survive, public short dies
assert c.post(f"/delpub/{_sfid}?folder={_sfolder}", headers=J).json()["deleted"] == 1
assert c.get(_spath_p, headers={"Host": _sshort_p, **J}).content == _sb
assert os.path.exists(bin_path(_sfid))
assert c.get(_sshort, headers=J).status_code == 404
# delete the private entry; blob and private link finally go away
assert c.post(f"/del/{_sfid}", headers=J).status_code == 200
assert c.get(_spath_p, headers={"Host": _sshort_p, **J}).status_code == 404
assert not os.path.exists(bin_path(_sfid))
print("shared-blob scoped delete OK")

# --- folder creator (non-admin browser session) deletes from their own folder ---
creator = TestClient(app)
_cb = b"creator owned content " * 200
_cf = creator.post("/api/public/folder", headers=B, json={"name": "creator-folder"})
assert _cf.status_code == 200, _cf.text
_cfolder = _cf.json()["folder_id"]
_up = creator.post("/api/public/upload", headers=B, files={"file": ("mine.txt", _cb)}, data={"folder": _cfolder})
assert _up.status_code == 200, _up.text
_cfid = _up.json()["file_id"]
_cpage = creator.get(f"/f/{_cfolder}", headers=B)
assert f"/delpub/{_cfid}?folder={_cfolder}" in _cpage.text, "creator should see a delete button"
assert creator.post(f"/delpub/{_cfid}?folder={_cfolder}", headers=B).status_code == 200
assert creator.get(f"/dl/pub/{_cfolder}/{_cfid}", headers=B).status_code == 404
_solo = creator.post("/api/public/upload", headers=B, files={"file": ("solo.txt", b"solo")})
assert creator.post(f"/delpub/{_solo.json()['file_id']}?folder=", headers=B).status_code == 401
_of = c.post("/api/public/folder", headers=J, json={"name": "admin-folder"})
_ofolder = _of.json()["folder_id"]
_ou = c.post("/api/public/upload", headers=J, files={"file": ("theirs.txt", b"theirs")}, data={"folder": _ofolder})
assert creator.post(f"/delpub/{_ou.json()['file_id']}?folder={_ofolder}", headers=B).status_code == 401
assert f"/delpub/{_ou.json()['file_id']}?folder={_ofolder}" not in creator.get(f"/f/{_ofolder}", headers=B).text
print("folder creator delete OK")
_static_uc = c.get("/usercontent/static/app.css", headers=J)
assert _static_uc.status_code == 200 and "text/css" in _static_uc.headers["content-type"]
assert c.get("/usercontent/static/../og.py", headers=J).status_code in (404, 405)

r = c.get("/api/files", headers=J)
names = [x["name"] for x in r.json()["files"]]
assert "big.bin" in names
r = c.get("/", headers=B)
assert "big.bin" in r.text and "Direct link" in r.text and "Delete" in r.text and "Preview" in r.text
assert "data-sortbar" in r.text and "data-sort-size" in r.text
print("private file row buttons OK")

# Regression: private listings carry a legacy `size` in KB, but the download
# button must expose the real byte count or the parallel downloader fetches
# only a tiny prefix of the file.
_size_m = re.search(r'data-mt-download="[^"]+/dl/' + priv_id + r'"[^>]* data-size="(\d+)"', r.text)
assert _size_m and int(_size_m.group(1)) == len(blob), \
    "download data-size must be the byte count, not the legacy KB value"
print("download button byte size OK")

dl = c.get(f"/dl/{priv_id}", headers={**J, "Range": "bytes=0-99"})
assert dl.status_code == 206 and dl.headers["Content-Range"].startswith("bytes 0-99/")
print("range download OK")

# --- private cloud folders: mkdir, upload into it, deldir ---
mf = c.post("/api/folders", headers=J, json={"name": "工作"})
assert mf.status_code == 200
pfolder = mf.json()["folder_id"]
uid2 = str(uuid.uuid4())
c.post("/api/upload_chunk", headers=J, files={"file_chunk": ("c", b"data")},
       data={"upload_id": uid2, "index": "0", "filename": "w.txt"})
m2 = c.post("/api/merge_chunks", headers=J,
            json={"upload_id": uid2, "filename": "w.txt", "total_chunks": 1, "folder_id": pfolder})
assert m2.json()["success"]
wfid = m2.json()["file_id"]
fl = c.get("/api/folders", headers=J)
assert any(x["id"] == pfolder and x["count"] == 1 for x in fl.json()["folders"])
r = c.get("/", headers=B)
assert "工作" in r.text and "data-delete-dir" in r.text and "My drive" in r.text
assert "data-rename" in r.text, "folders can be renamed from the drive"
assert 'data-dropfolder="%s"' % pfolder in r.text, "folder row must be a drop target"
assert 'data-dropscope="private"' in r.text and 'data-move=' in r.text
assert "draggable=\"true\"" in r.text, "file rows must be draggable"
# opening the folder lists its files and keeps the breadcrumb
r = c.get(f"/?folder={pfolder}", headers=B)
assert "w.txt" in r.text and "工作" in r.text, "folder view lists its files"
assert f'href="/?folder={pfolder}"' not in r.text, "no self-link on the open folder tile"
assert 'name="folder_id" value="%s"' % pfolder in r.text, "uploader targets the open folder"
assert f'href="?folder={pfolder}&amp;lang=zh-TW"' in r.text, "language switch keeps the folder"
# renaming from the API keeps the id and the files
rn = c.post("/api/folders/rename", headers=J, json={"folder_id": pfolder, "name": "工作 renamed"})
assert rn.status_code == 200 and rn.json()["name"] == "工作 renamed"
assert any(x["id"] == pfolder and x["count"] == 1 for x in c.get("/api/folders", headers=J).json()["folders"])
assert "工作 renamed" in c.get(f"/?folder={pfolder}", headers=B).text
assert c.post("/api/folders/rename", headers=J, json={"folder_id": "nope", "name": "x"}).status_code == 404
rn = c.post("/api/folders/rename", headers=J, json={"folder_id": pfolder, "name": "工作"})
assert rn.json()["name"] == "工作"
# a public folder can be renamed too, and its URL still works
assert c.post("/api/public/folder/rename", headers=J,
              json={"folder_id": folder, "name": "renamed public"}).json()["name"] == "renamed public"
assert "renamed public" in c.get(f"/f/{folder}", headers=B).text
assert c.post("/api/public/folder/rename", headers=J,
              json={"folder_id": str(uuid.uuid4()), "name": "x"}).status_code == 404
# renaming needs auth
assert anon2.post("/api/folders/rename", headers=J,
                  json={"folder_id": pfolder, "name": "x"}).status_code == 401
assert anon2.post("/api/public/folder/rename", headers=J,
                  json={"folder_id": folder, "name": "x"}).status_code == 401
print("drive folders: rename + open + drop targets OK")

# --- private folder zip: auth required, then PK magic with the file inside ---
zp = anon2.get(f"/zip/{pfolder}", headers=J)
assert zp.status_code == 401, "private zip without a session must be 401"
zp = c.get(f"/zip/{pfolder}", headers=J)
zp = c.get(f"/zip/{pfolder}")
assert zp.status_code == 200 and zp.content[:2] == b"PK", "private zip must be a zip"
assert b"w.txt" in zp.content
assert b"data" in zp.content
# URL upload: bogus source → clean 400, no crash
uu = c.post("/api/public/upload_url", headers=J, json={"url": "not a url"})
assert uu.status_code == 400, uu.status_code
uu = c.post("/api/public/upload_url", headers=J, json={"url": "https://nxd.invalid/nope.bin"})
assert uu.status_code == 400, uu.status_code
uu = c.post("/api/public/upload_url", headers=J,
            json={"url": "http://localhost:0/x", "folder": folder})
assert uu.status_code == 400, uu.status_code
print("private zip + upload_url errors OK")

# --- rename a file: display name only, id and bytes stay ---
rf = c.post("/api/files/rename", headers=J, json={"file_id": wfid, "name": "renamed.txt"})
assert rf.status_code == 200 and rf.json()["name"] == "renamed.txt"
assert c.get(f"/dl/{wfid}", headers=J).content == b"data", "bytes must survive a rename"
assert "renamed.txt" in c.get(f"/?folder={pfolder}", headers=B).text
assert c.get("/api/files", headers=J).json()["files"][0]["id"] == wfid
assert c.post("/api/files/rename", headers=J, json={"file_id": "nope", "name": "x"}).status_code == 404
# a non-latin-1 name must not blow up the response header (latin-1 only!)
rf = c.post("/api/files/rename", headers=J, json={"file_id": wfid, "name": "工作 renamed.txt"})
assert rf.status_code == 200
dl = c.get(f"/dl/{wfid}", headers=J)
assert dl.status_code == 200 and dl.content == b"data", "non-ASCII filename must still download"
assert "filename*=" in dl.headers["content-disposition"], dl.headers.get("content-disposition")
rf = c.post("/api/files/rename", headers=J, json={"file_id": wfid, "name": "renamed.txt"})
assert rf.status_code == 200
# public file rename, located by its folder
pfile = c.get(f"/api/public/folder/{folder}", headers=J).json()["files"][0]
rf = c.post("/api/public/file/rename", headers=J,
            json={"file_id": pfile["id"], "name": "pub renamed.bin", "folder_id": folder})
assert rf.status_code == 200 and rf.json()["name"] == "pub renamed.bin"
pubmeta = c.get(f"/api/public/file/{folder}/{pfile['id']}", headers=J).json()
assert pubmeta["filename"] == "pub renamed.bin" and pubmeta["file_id"] == pfile["id"]
assert c.get(f"/dl/pub/{folder}/{pfile['id']}", headers=J).status_code == 200
assert c.post("/api/public/file/rename", headers=J,
              json={"file_id": "nope", "name": "x"}).status_code == 404
# the drive offers a rename button on file rows too
assert 'data-rename-file="%s"' % wfid in c.get(f"/?folder={pfolder}", headers=B).text
assert 'data-rename-file="%s"' % pfile["id"] in c.get("/", headers=B).text
print("rename files OK (display name only)")

# --- share folder: view-only vs upload ---
sv = c.post(f"/api/folders/{pfolder}/share", headers=J, json={"mode": "view"})
assert sv.status_code == 200
vtok = sv.json()["token"]
su = c.post(f"/api/folders/{pfolder}/share", headers=J, json={"mode": "upload"})
utok = su.json()["token"]
assert su.json()["url"].endswith(f"/s/{utok}")

sp = c.get(f"/s/{vtok}", headers=B)
assert f'/og/s/{vtok}.png' in sp.text
assert anon2.get(f"/og/s/{vtok}.png").content != anon2.get(f"/og/s/{utok}.png").content
assert anon2.get(f"/og/s/{vtok}.png").headers["cache-control"] == "private, no-store"
assert "工作" in sp.text and "renamed.txt" in sp.text and "View only" in sp.text
assert "Upload to this folder" not in sp.text
sp = c.get(f"/s/{utok}", headers=B)
assert "Can upload" in sp.text and "Upload to this folder" in sp.text
sp = c.get(f"/s/{vtok}", headers=J)
assert "mode: view" in sp.text

vd = c.get(f"/dl/sh/{vtok}/{wfid}", headers=J)
assert vd.status_code == 200 and vd.content == b"data"

uid3 = str(uuid.uuid4())
c.post("/api/public/chunk", headers=J, files={"file_chunk": ("c", b"shared")},
       data={"upload_id": uid3, "index": "0", "filename": "s.txt"})
bad = c.post("/api/share/merge_chunks", headers=J,
             json={"upload_id": uid3, "filename": "s.txt", "total_chunks": 1, "token": vtok})
assert bad.status_code == 403, "view-only link must not upload"
good = c.post("/api/share/merge_chunks", headers=J,
              json={"upload_id": uid3, "filename": "s.txt", "total_chunks": 1, "token": utok})
assert good.status_code == 200
# upload-only links are dropboxes: no downloads through them, by design
assert c.get(f"/dl/sh/{utok}/{good.json()['file_id']}", headers=J).status_code == 403
# the same folder's view link lists and downloads it fine
sd = c.get(f"/dl/sh/{vtok}/{good.json()['file_id']}", headers=J)
assert sd.status_code == 200 and sd.content == b"shared", (sd.status_code, sd.content)

rv = c.post("/api/share/revoke", headers=J, json={"token": vtok})
assert rv.status_code == 200
assert c.get(f"/s/{vtok}", headers=J).status_code == 404
assert anon2.get(f"/og/s/{vtok}.png").status_code == 404
print("share view/upload/revoke OK")

d = c.get(f"/deldir/{pfolder}", headers=J)
assert d.json()["deleted_files"] == 2
fl = c.get("/api/folders", headers=J)
assert all(x["id"] != pfolder for x in fl.json()["folders"])
assert c.get(f"/s/{utok}", headers=J).status_code == 404, "deleting folder kills its shares"
print("private folders OK")

v = c.get(f"/view/{priv_id}", headers=J)
assert v.status_code == 200
print("preview view OK")

# --- admin sees everything: /api/public/files lists singles + folder files ---
allpub = c.get("/api/public/files", headers=J)
assert allpub.status_code == 200, allpub.text
names = {f["name"] for f in allpub.json()["files"]}
assert {"hello.txt", "pub renamed.bin"} <= names, names
assert any(f["name"] == "派對" or f["name"] == "Album" for f in allpub.json()["folders"])
anon = TestClient(app)                    # no session cookie: must be refused
r = anon.get("/api/public/files", headers=B)
assert r.status_code in (401, 303), r.status_code
assert anon.post("/api/public/move", json={"file_id": "x", "folder_id": None}).status_code == 401
assert anon.post(f"/delpub/{fid}").status_code == 401
print("admin file list OK")

# --- drag and drop: move a public file into a public folder, and out again ---
pub_fid = f.json()["file_id"]          # hello.txt, folderless
target = c.post("/api/public/folder", headers=J, json={"name": "拖放目標"}).json()["folder_id"]
mv = c.post("/api/public/move", headers=J,
            json={"file_id": pub_fid, "folder_id": target, "from_folder_id": ""})
assert mv.status_code == 200 and mv.json()["folder_id"] == target, mv.text
assert c.get(f"/dl/pub/{target}/{pub_fid}", headers=J).content == b"hi caveman"
assert any(f["id"] == pub_fid for f in c.get(f"/api/public/folder/{target}", headers=J).json()["files"])
back = c.post("/api/public/move", headers=J,
              json={"file_id": pub_fid, "folder_id": None, "from_folder_id": target})
assert back.status_code == 200 and back.json()["folder_id"] == ""
assert c.get(f"/dl/s/{pub_fid}", headers=J).content == b"hi caveman"
print("public drag-move OK")

# private move + admin deletes of public entries
pv = c.post("/api/files/move", headers=J, json={"file_id": priv_id, "folder_id": None})
assert pv.status_code == 200
assert c.post("/api/public/move", headers=J, json={"file_id": priv_id, "folder_id": target}).status_code == 404
dp = c.post(f"/delpub/{jfid}", headers=J)
assert dp.status_code == 200 and dp.json()["deleted"] >= 1
assert c.get(f"/dl/pub/{folder}/{jfid}", headers=J).status_code == 404
dd = c.post(f"/delpubdir/{target}", headers=J)
assert dd.status_code == 200
assert c.get(f"/f/{target}", headers={**B}).status_code == 404
assert c.post("/delpub/does-not-exist", headers=J).status_code == 404
print("admin public delete OK")

# --- private uncapped assemble + sha256 id OK (already printed above) ---
# --- private merge uncapped: tiny cap rejects, None assembles ---
import tempfile
from fastapi import HTTPException
from app.storage import assemble_chunks, bin_path
tmp = tempfile.mkdtemp()
os.makedirs(f"{tmp}/parts", exist_ok=True)
open(f"{tmp}/parts/part_0", "wb").write(b"0123456789")
try:
    assemble_chunks(f"{tmp}/parts", 1, 5, staging=tmp)
    raise SystemExit("cap should have rejected")
except HTTPException as e:
    assert e.status_code == 413
os.makedirs(f"{tmp}/parts", exist_ok=True)
open(f"{tmp}/parts/part_0", "wb").write(b"0123456789")
fid10, n = assemble_chunks(f"{tmp}/parts", 1, None, staging=tmp)
assert n == 10
assert fid10 == hashlib.sha256(b"0123456789").hexdigest(), fid10
assert os.path.exists(bin_path(fid10)), "assembled blob must land in the bin store"
print("private uncapped assemble + sha256 id OK")

# --- legacy UUID file ids still resolve (old links keep working) ---
legacy_id = str(uuid.uuid4())
open(os.path.join("airdrop_files", legacy_id + ".txt"), "wb").write(b"legacy")
import json as _json
with open(os.path.join("airdrop_files", legacy_id + ".json"), "w", encoding="utf-8") as f:
    _json.dump({"filename": "old.txt", "ext": ".txt"}, f)
ld = c.get(f"/dl/{legacy_id}", headers=J)
assert ld.status_code == 200 and ld.content == b"legacy", "legacy uuid file id must still serve"
c.get(f"/del/{legacy_id}", headers=J, follow_redirects=False)  # logged in by now
assert not os.path.exists(os.path.join("airdrop_files", legacy_id + ".json"))
assert not os.path.exists(os.path.join("airdrop_files", legacy_id + ".txt"))
print("legacy uuid ids still work OK")

# --- tmp sweeper: stale chunk dirs removed, fresh kept ---
import time
from app.config import settings as _settings
from app.storage import sweep_tmp
old_age = _settings.tmp_max_age_hours
_settings.tmp_max_age_hours = 24
stale = os.path.join(_settings.tmp_dir, "sweep_test_stale")
fresh = os.path.join(_settings.tmp_dir, "sweep_test_fresh")
os.makedirs(stale, exist_ok=True)
os.makedirs(fresh, exist_ok=True)
open(os.path.join(stale, "part_0"), "wb").write(b"x")
open(os.path.join(fresh, "part_0"), "wb").write(b"x")
past = time.time() - 2 * 86400
os.utime(os.path.join(stale, "part_0"), (past, past))
os.utime(stale, (past, past))
assert sweep_tmp() >= 1
assert not os.path.exists(stale) and os.path.exists(fresh)
import shutil
shutil.rmtree(fresh, ignore_errors=True)
_settings.tmp_max_age_hours = old_age
print("tmp sweep OK")

# --- legacy metadata without ctime: mtime survives a container restore ---
# st_ctime is reset to "now" whenever files are copied into a new container,
# so falling back to it would make every old file look newly uploaded and
# bury the real recent ones. st_mtime is preserved.
from app.storage import entry_meta as _entry_meta
_legacy_id = "1a2b3c4d-5e6f-4a8b-9c0d-1e2f3a4b5c6d"
_legacy_dir = os.path.join("airdrop_tmp", "ctime_test")
os.makedirs(_legacy_dir, exist_ok=True)
_legacy_payload = os.path.join(_legacy_dir, _legacy_id + ".txt")
open(_legacy_payload, "wb").write(b"old file")
with open(os.path.join(_legacy_dir, _legacy_id + ".json"), "w", encoding="utf-8") as _f:
    _json.dump({"filename": "old.txt", "ext": ".txt"}, _f)
_old_mtime = time.time() - 90 * 86400
os.utime(_legacy_payload, (_old_mtime, _old_mtime))
_meta = _entry_meta(_legacy_dir, _legacy_id)
assert _meta is not None and abs(_meta["ctime"] - _old_mtime) < 1, (
    "legacy entry must use the payload mtime, not its inode ctime"
)
shutil.rmtree(_legacy_dir, ignore_errors=True)
print("legacy ctime fallback uses mtime OK")

# --- OpenGraph: site card, folder card, and the meta tags in <head> ---
import io as _io
from PIL import Image as _Image

_r = c.get("/og.png")
assert _r.status_code == 200 and _r.headers["content-type"] == "image/png", _r.status_code
assert _r.content[:8] == b"\x89PNG\r\n\x1a\n", "site card must be a PNG"
assert _Image.open(_io.BytesIO(_r.content)).size == (1200, 630)
_og_folder = f3.json()["folder_id"]
_bot = {"User-Agent": "Discordbot/2.0", "Accept": "*/*"}
_folder_html = anon2.get(f"/f/{_og_folder}", headers=_bot)
assert f'/og/f/{_og_folder}.png' in _folder_html.text
assert 'property="og:description"' in _folder_html.text
_fr = c.get(f"/og/f/{_og_folder}.png")
assert _fr.status_code == 200 and _fr.headers["content-type"] == "image/png"
assert _Image.open(_io.BytesIO(_fr.content)).size == (1200, 630)
_home = TestClient(app).get("/", headers=_bot)
assert 'property="og:image"' in _home.text and 'property="og:title"' in _home.text
assert 'property="og:title" content="丟檔案，拿連結。 — CaveMan Drop"' in _home.text
assert 'name="description"' in _home.text and 'name="twitter:card"' in _home.text
assert 'property="og:image" content="' in _home.text
print("OpenGraph cards + meta OK")

print("ALL_SMOKE_OK")
