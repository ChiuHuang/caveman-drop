"""Language selection and UI strings.

Two languages: Traditional Chinese (zh-TW) and English. The **browser**, not
the server, decides which one: an inline script in ``<head>`` (see
:mod:`app.ui`) reads ``navigator.languages``, stores the result in a ``lang``
cookie and reloads once when the server-rendered language differs. After
that first visit the cookie travels with every request, so pages come out in
the right language with no flash and no IP lookup logic at all.

``?lang=zh-TW`` / ``?lang=en`` still overrides everything (it also rewrites
the cookie, via the same inline script).
"""

from __future__ import annotations

from typing import Any

from fastapi import Request

ZH = "zh-TW"
EN = "en"

COOKIE_NAME = "lang"


def lang_for(request: Request) -> str:
    """`?lang=` override first, then the browser-written cookie, else English."""
    want = (request.query_params.get("lang") or "").strip().lower()
    if want in ("en", "english"):
        return EN
    if want in ("zh", "zh-tw", "zh_tw", "zh-hant", "chinese"):
        return ZH
    cookie = (request.cookies.get(COOKIE_NAME) or "").strip()
    if cookie in (ZH, EN):
        return cookie
    return EN


def other(lang: str) -> str:
    """The other language — used for the manual switch link."""
    return EN if lang == ZH else ZH


# Every user-facing string, keyed. `{}`-style placeholders are filled in order.
STRINGS: dict[str, dict[str, str]] = {
    "lang_zh": {ZH: "繁體中文", EN: "English"},
    "lang_switch_tip": {ZH: "切換語言", EN: "Switch language"},
    "site_name": {ZH: "CaveMan Drop", EN: "CaveMan Drop"},
    "nav_home": {ZH: "首頁", EN: "Home"},
    "nav_upload": {ZH: "上傳", EN: "Upload"},
    "nav_api": {ZH: "API", EN: "API"},
    "nav_docs": {ZH: "文件", EN: "Docs"},
    "nav_login": {ZH: "登入", EN: "Sign in"},
    "nav_logout": {ZH: "登出", EN: "Sign out"},
    "tagline": {
        ZH: "免帳號的匿名檔案分享。傳檔後立刻拿到永久連結。",
        EN: "Anonymous file sharing, no account. Permanent link the moment it lands.",
    },
    "home_h1": {ZH: "CaveMan Drop", EN: "CaveMan Drop"},
    "home_docs": {ZH: "使用文件", EN: "Read the docs"},
    "home_login": {ZH: "登入", EN: "Sign in"},
    "public_upload_h": {ZH: "公開上傳", EN: "Public upload"},
    "upload_h1": {ZH: "公開上傳", EN: "Public upload"},
    "upload_files_h": {ZH: "上傳檔案", EN: "Upload files"},
    "tab_upload": {ZH: "上傳檔案", EN: "Upload"},
    "tab_mkdir": {ZH: "建立資料夾", EN: "Create folder"},
    "folder_field": {ZH: "資料夾（選填）", EN: "Folder (optional)"},
    "desc_field": {ZH: "說明（選填）", EN: "Description (optional)"},
    "file_pick": {ZH: "選擇檔案", EN: "Choose file"},
    "btn_upload": {ZH: "上傳", EN: "Upload"},
    "btn_add_folder": {ZH: "加進資料夾", EN: "Add to folder"},
    "btn_start": {ZH: "開始上傳", EN: "Start upload"},
    "folder_name_field": {ZH: "資料夾名稱", EN: "Folder name"},
    "btn_create_folder": {ZH: "建立", EN: "Create"},
    "curl_h": {ZH: "curl 用法", EN: "curl"},
    "btn_folder_upload": {ZH: "上傳整個資料夾", EN: "Upload folder"},
    "url_field": {ZH: "檔案網址（https://…）", EN: "File URL (https://…)"},
    "btn_from_url": {ZH: "從網址上傳", EN: "Upload from URL"},
    "btn_zip": {ZH: "打包下載", EN: "Download .zip"},
    "url_upload_fail": {ZH: "從網址上傳失敗：{err}", EN: "URL upload failed: {err}"},
    "url_need": {ZH: "請先輸入檔案網址", EN: "Enter a file URL first"},
    "limits": {
        ZH: "單檔上限 {gb} GB・資料夾每 {mins} 分鐘合計上限 {fgb} GB・超量自動降速。",
        EN: "Up to {gb} GB per file · {fgb} GB per folder per {mins} min · throttled past that.",
    },
    "dl_count": {ZH: "下載 {n} 次", EN: "{n} downloads"},
    "nav_stats": {ZH: "分析", EN: "Analytics"},
    "stats_h": {ZH: "下載分析", EN: "Download analytics"},
    "stats_policy": {ZH: "限制政策", EN: "Policy"},
    "stats_totals": {ZH: "總計", EN: "Totals"},
    "stats_top": {ZH: "最常下載的檔案", EN: "Most downloaded files"},
    "stats_folders": {ZH: "依資料夾", EN: "By folder"},
    "stats_exempt": {ZH: "豁免", EN: "Exempt"},
    "stats_at_limit": {ZH: "已達上限", EN: "At limit"},
    "stats_ok": {ZH: "正常", EN: "OK"},
    "stats_max_count": {ZH: "每檔下載上限", EN: "Max downloads per file"},
    "stats_speed": {ZH: "每 IP 下載限速", EN: "Per-IP download speed"},
    "stats_exempt_folders": {ZH: "豁免資料夾", EN: "Exempt folders"},
    "stats_dl_limit": {ZH: "每檔下載上限", EN: "Per-file download limit"},
    "stats_dl_set": {ZH: "設定", EN: "Set"},
    "stats_dl_unlimited": {ZH: "不限", EN: "Unlimited"},
    "stats_dl_default": {ZH: "回復預設", EN: "Reset to default"},
    "stats_dl_global": {ZH: "預設 {n}", EN: "default {n}"},
    "stats_dl_unlimited_val": {ZH: "不限（∞）", EN: "unlimited (∞)"},
    "stats_public_files": {ZH: "公開檔案數", EN: "Public files"},
    "stats_total_downloads": {ZH: "總下載次數", EN: "Total downloads"},
    "stats_never": {ZH: "從未下載", EN: "Never downloaded"},
    "stats_soft": {ZH: "額度", EN: "free up to"},
    "stats_floor": {ZH: "下限", EN: "floor"},
    "stats_global": {ZH: "全伺服器平均（尖峰）", EN: "Server-wide avg (spike)"},
    "stats_bandwidth": {ZH: "總傳輸量", EN: "Bandwidth served"},
    "stats_streams": {ZH: "串流次數", EN: "Streams"},
    "stats_private_files": {ZH: "私人檔案數", EN: "Private files"},
    "drop_hint": {ZH: "放開手上傳", EN: "Drop to upload"},
    "to_folder": {ZH: "已上傳到 {name}", EN: "Uploaded to {name}"},
    # thread panel
    "tp_pause": {ZH: "暫停", EN: "Pause"},
    "tp_resume": {ZH: "繼續", EN: "Resume"},
    "tp_paused": {ZH: "已暫停", EN: "Paused"},
    "tp_idle": {ZH: "待命中", EN: "Idle"},
    "tp_live": {ZH: "上傳中 #{n}", EN: "Uploading #{n}"},
    "tp_done": {ZH: "完成 #{n}", EN: "Done #{n}"},
    "tp_failed": {ZH: "失敗", EN: "Failed"},
    "tp_paused_toast": {ZH: "已暫停", EN: "Paused"},
    "tp_resumed_toast": {ZH: "繼續上傳", EN: "Resumed"},
    "tp_chunks": {ZH: "分段：{chunks}", EN: "Segments: {chunks}"},
    "tp_threads": {ZH: " · {n} 線程", EN: " · {n} threads"},
    "speed_pieces": {
        ZH: "{rate}/s（{mbps} Mbps）· {sent} / {total}{left}",
        EN: "{rate}/s ({mbps} Mbps) · {sent} / {total}{left}",
    },
    "speed_left": {ZH: " · 剩 {t}", EN: " · {t} left"},
    "speed_done": {ZH: "完成 · 平均 {rate}/s", EN: "Done · {rate}/s average"},
    "speed_link": {ZH: "連線 {mbps} Mbps · {n} 線程", EN: "{mbps} Mbps · {n} threads"},
    "throttled": {
        ZH: "分享頻寬限速中（約 {mbps} Mbps），上傳繼續",
        EN: "Bandwidth throttled to about {mbps} Mbps, still uploading",
    },
    "speed_unit_sec": {ZH: "{n} 秒", EN: "{n}s"},
    "speed_unit_min": {ZH: "{m} 分 {s} 秒", EN: "{m}m {s}s"},
    "speed_unit_hour": {ZH: "{h} 小時 {m} 分", EN: "{h}h {m}m"},
    # results
    "result_done": {ZH: "上傳完成", EN: "Upload complete"},
    "result_folder_made": {ZH: "資料夾已建立", EN: "Folder created"},
    "result_stats": {
        ZH: "{size} · {secs} 秒 · 平均 {rate}/s{dup}",
        EN: "{size} · {secs}s · {rate}/s average{dup}",
    },
    "result_dup": {ZH: " · 內容已存在，未重複儲存", EN: " · already stored, not duplicated"},
    "row_link": {ZH: "連結", EN: "Link"},
    "row_file": {ZH: "檔案", EN: "File"},
    "row_direct": {ZH: "直連", EN: "Direct"},
    "row_folder": {ZH: "資料夾", EN: "Folder"},
    "btn_copy": {ZH: "複製", EN: "Copy"},
    "btn_open": {ZH: "開啟", EN: "Open"},
    "btn_preview": {ZH: "預覽", EN: "Preview"},
    "btn_download": {ZH: "下載", EN: "Download"},
    "btn_delete": {ZH: "刪除", EN: "Delete"},
    "btn_direct_link": {ZH: "直接連結", EN: "Direct link"},
    "btn_copy_link": {ZH: "複製連結", EN: "Copy link"},
    "btn_cancel": {ZH: "取消", EN: "Cancel"},
    "toast_copied": {ZH: "連結已複製", EN: "Link copied"},
    "toast_copy_fail": {ZH: "複製失敗", EN: "Copy failed"},
    # lists
    "empty_folder": {ZH: "這個資料夾還沒有檔案。", EN: "This folder is empty."},
    "empty_files": {ZH: "還沒有檔案。", EN: "No files yet."},
    "empty_title": {ZH: "將檔案拖曳到這裡，", EN: "Drag files here to get started"},
    "empty_hint": {ZH: "或使用下方按鈕選擇檔案。", EN: "or use the buttons below to pick files."},
    "private_h1": {ZH: "私人模式", EN: "Private mode"},
    "private_logged_in": {ZH: "已登入", EN: "Signed in"},
    "tab_public": {ZH: "公開（{n}）", EN: "Public ({n})"},
    # private drive
    "drive_title": {ZH: "我的雲端", EN: "My drive"},
    "drive_new_folder": {ZH: "新增資料夾", EN: "New folder"},
    "drive_items": {ZH: "{n} 個項目", EN: "{n} items"},
    "drive_files_h": {ZH: "{name} · 檔案（{n}）", EN: "{name} · Files ({n})"},
    "tab_public_short": {ZH: "公開", EN: "Public"},
    "btn_rename": {ZH: "改名", EN: "Rename"},
    "dialog_rename_h": {ZH: "改名", EN: "Rename"},
    "dialog_name": {ZH: "名稱", EN: "Name"},
    "btn_save": {ZH: "儲存", EN: "Save"},
    "toast_rename_ok": {ZH: "已改名", EN: "Renamed"},
    "toast_rename_fail": {ZH: "改名失敗", EN: "Rename failed"},
    "uncategorised": {ZH: "未分類", EN: "Uncategorised"},
    "share_view_link": {ZH: "檢視連結", EN: "View link"},
    "share_upload_link": {ZH: "上傳連結", EN: "Upload link"},
    "share_view_only": {ZH: "僅檢視", EN: "View only"},
    "share_can_upload": {ZH: "可上傳", EN: "Can upload"},
    "perm_readonly": {ZH: "只能讀取", EN: "Read only"},
    "perm_upload": {ZH: "只能上傳", EN: "Upload only"},
    "perm_both": {ZH: "讀取＋上傳", EN: "Read + upload"},
    "perm_pick": {ZH: "非擁有者的權限", EN: "Permission for others"},
    "perm_mine": {ZH: "你建立的資料夾 — 非擁有者的權限：", EN: "You created this folder — access for others:"},
    "folder_perm_note": {ZH: "此資料夾權限：{mode}", EN: "Folder access: {mode}"},
    "perm_note_prefix": {ZH: "此資料夾權限：", EN: "Folder access: "},
    "share_pick": {ZH: "分享連結的權限", EN: "Link access"},
    "toast_perm_ok": {ZH: "已更新權限", EN: "Permission updated"},
    "moved": {ZH: "已移到 {name}", EN: "Moved to {name}"},
    "moved_out": {ZH: "已移出資料夾", EN: "Removed from folder"},
    "no_cross": {ZH: "不能跨公開／私人移動", EN: "Cannot move across public and private"},
    "switch_tab_first": {ZH: "先切到可以上傳的分頁", EN: "Switch to an upload tab first"},
    # login
    "login_h": {ZH: "登入私人模式", EN: "Sign in to private mode"},
    "login_p": {ZH: "登入後只會看到私人空間。公開上傳不需要登入。", EN: "Once signed in you see only the private space. Public upload needs no account."},
    "login_pw": {ZH: "密碼", EN: "Password"},
    "login_btn": {ZH: "登入", EN: "Sign in"},
    "login_err": {ZH: "密碼錯誤，請再試一次。", EN: "Wrong password, try again."},
    "login_throttled": {ZH: "登入嘗試次數過多，請稍後再試。", EN: "Too many login attempts, try again later."},
    # folder / share pages
    "folder_public": {ZH: "公開資料夾 · {n} 個檔案", EN: "Public folder · {n} files"},
    "folder_public_one": {ZH: "公開資料夾 · {n} 個檔案", EN: "Public folder · {n} file"},
    "copy_share": {ZH: "複製分享連結", EN: "Copy share link"},
    "btn_share": {ZH: "分享", EN: "Share"},
    "share_link": {ZH: "連結", EN: "Link"},
    "qr_label": {ZH: "QR 碼", EN: "QR code"},
    "add_here_h": {ZH: "加入檔案到此資料夾", EN: "Add files to this folder"},
    "private_mode_note": {ZH: "目前為私人模式。如需上傳公開檔案，請先登出。", EN: "You are in private mode. Sign out to upload public files."},
    "signout_first": {ZH: "登出以上傳公開檔案", EN: "Sign out to upload"},
    "share_folder_h": {ZH: "上傳到此資料夾", EN: "Upload to this folder"},
    "share_meta": {ZH: "分享資料夾 · {n} 個檔案 · {mode}", EN: "Shared folder · {n} files · {mode}"},
    "share_meta_one": {ZH: "分享資料夾 · {n} 個檔案 · {mode}", EN: "Shared folder · {n} file · {mode}"},
    "unnamed_folder": {ZH: "未命名資料夾", EN: "Untitled folder"},
    "not_found": {ZH: "找不到", EN: "Not found"},
    "not_found_folder": {ZH: "找不到這個資料夾。", EN: "That folder does not exist."},
    "not_found_any": {ZH: "這個網址沒有東西。", EN: "Nothing here."},
    "share_invalid": {ZH: "連結無效或已被取消。", EN: "This link is invalid or was revoked."},
    "share_gone": {ZH: "資料夾已刪除。", EN: "That folder was deleted."},
    # dialogs
    "confirm_del_dir": {
        ZH: "確定把資料夾「{name}」（含 {n} 個檔案）移到垃圾桶嗎？可隨時還原。",
        EN: "Move folder “{name}” and its {n} files to the trash? You can restore it anytime.",
    },
    "preview_back": {ZH: "返回", EN: "Back"},
    "preview_none": {ZH: "此檔案類型無法預覽，請下載後開啟。", EN: "No preview for this file type — download it to open."},
    "search_placeholder": {ZH: "搜尋檔案名稱", EN: "Search files"},
    "drive_storage": {ZH: "已用 {size}", EN: "Using {size}"},
    "trash_h": {ZH: "垃圾桶", EN: "Trash"},
    "trash_empty_btn": {ZH: "清空垃圾桶", EN: "Empty trash"},
    "trash_restore": {ZH: "還原", EN: "Restore"},
    "trash_purge": {ZH: "永久刪除", EN: "Delete forever"},
    "trash_empty_confirm": {ZH: "要永久刪除垃圾桶裡所有檔案嗎？此操作無法復原。", EN: "Permanently delete everything in the trash? This cannot be undone."},
    "trash_empty_bin": {ZH: "垃圾桶是空的。", EN: "The trash is empty."},
    "tp_cancel": {ZH: "取消上傳", EN: "Cancel upload"},
    "tp_queue": {ZH: "佇列", EN: "Queue"},
    "view_grid": {ZH: "格線檢視", EN: "Grid view"},
    "view_list": {ZH: "列表檢視", EN: "List view"},
    "load_more": {ZH: "載入更多", EN: "Load more"},
    "loading_more": {ZH: "載入中…", EN: "Loading…"},
    "trash_back": {ZH: "返回雲端", EN: "Back to drive"},
    "trash_files_h": {ZH: "垃圾桶裡的檔案", EN: "Files in trash"},
    "confirm_del_pubdir": {
        ZH: "確定刪除公開資料夾「{name}」（含 {n} 個檔案）嗎？",
        EN: "Delete public folder “{name}” and its {n} files?",
    },
    "confirm_del_file": {
        ZH: "確定要刪除「{name}」嗎？此動作無法復原。",
        EN: "Delete “{name}”? This cannot be undone.",
    },
    # toasts
    "toast_need_file": {ZH: "請先選擇檔案", EN: "Pick a file first"},
    "toast_fail": {ZH: "上傳失敗：{err}", EN: "Upload failed: {err}"},
    "toast_merge_fail": {ZH: "合併失敗：{err}", EN: "Merge failed: {err}"},
    "toast_merging": {ZH: "合併中…", EN: "Merging…"},
    "toast_folder_made": {ZH: "資料夾已建立", EN: "Folder created"},
    "toast_folder_fail": {ZH: "無法建立資料夾", EN: "Could not create the folder"},
    "toast_need_name": {ZH: "請輸入資料夾名稱", EN: "Give the folder a name"},
    "toast_mkdir_ok": {ZH: "資料夾已建立", EN: "Folder created"},
    "toast_mkdir_fail": {ZH: "建立失敗", EN: "Could not create"},
    "toast_share_ok": {ZH: "分享連結已建立", EN: "Share link created"},
    "toast_unshare_ok": {ZH: "已取消分享", EN: "Share revoked"},
    "toast_unshare_fail": {ZH: "取消失敗", EN: "Could not revoke"},
    "toast_move_fail": {ZH: "移動失敗", EN: "Move failed"},
    "toast_deleted": {ZH: "已刪除", EN: "Deleted"},
    "toast_delete_fail": {ZH: "刪除失敗", EN: "Delete failed"},
    "toast_dl_done": {ZH: "下載完成", EN: "Download complete"},
    "toast_dl_fail": {ZH: "下載失敗，改用直接下載", EN: "Download failed, using a direct link"},
    "toast_theme": {ZH: "主題：{v}", EN: "Theme: {v}"},
    "theme_dark": {ZH: "深色", EN: "Dark"},
    "theme_light": {ZH: "淺色", EN: "Light"},
    "theme_auto": {ZH: "自動", EN: "Auto"},
    "sort_by": {ZH: "排序：", EN: "Sort: "},
    "sort_time": {ZH: "時間", EN: "Time"},
    "sort_size": {ZH: "大小", EN: "Size"},
    "sort_name": {ZH: "名稱", EN: "Name"},
    "drag_preview": {ZH: "放到「{name}」", EN: "Drop into “{name}”"},
    "drag_folder": {ZH: "放到這個資料夾", EN: "Drop into this folder"},
    "upload_multi": {ZH: "上傳 {i}/{n}：{name}", EN: "Uploading {i}/{n}: {name}"},
    "api_index_h": {ZH: "API 索引", EN: "API index"},
    "api_index_p": {
        ZH: "以下每個端點：程式與 AI 拿到 JSON（加 ?format=json 可強制），瀏覽器則看到 MDUI 控制台。",
        EN: "Each endpoint below: scripts and AI get JSON (force it with ?format=json), browsers get the MDUI console.",
    },
    "ai_docs": {ZH: "給 AI 的 llms.txt", EN: "llms.txt for AI"},
    "full_ref": {ZH: "完整參考", EN: "Full reference"},
    "preview_title": {ZH: "預覽 — {name}", EN: "Preview — {name}"},
    "btn_close": {ZH: "關閉", EN: "Close"},
    "api_console_h": {ZH: "資料夾 API 控制台", EN: "Folder API console"},
    "api_console_open": {ZH: "開啟資料夾介面", EN: "Open folder UI"},
    "copy_api_url": {ZH: "複製 API 網址", EN: "Copy API URL"},
    "open_folder": {ZH: "開啟資料夾", EN: "Open folder"},
    "files_h": {ZH: "檔案（{n}）", EN: "Files ({n})"},
    "api_h": {ZH: "API", EN: "API"},
    "files_api": {ZH: "檔案 API", EN: "Files API"},
    "private_cloud_h": {ZH: "私人雲端", EN: "Private cloud"},
    "back_home": {ZH: "回私人模式首頁", EN: "Back to private mode"},
    "docs_kicker": {ZH: "文件", EN: "Docs"},
}


def t(lang: str, key: str, **kw: Any) -> str:
    """Look up a string for `lang`, falling back to English then the key."""
    row = STRINGS.get(key) or {}
    text = row.get(lang) or row.get(EN) or key
    if kw:
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text
    return text
