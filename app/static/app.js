// CaveMan Drop 瀏覽器互動：側欄、主題、複製、分段上傳、並行下載、預覽、刪除確認。
// 列表的更新（新增／改名／刪除／移動）全部在 client 即時改 DOM，不 reload。
(function () {
  // iOS Safari: cap parallel upload XHRs (and the adaptive ceiling). 16+
  // concurrent 4 MiB FormData uploads plus hashing on the main thread is
  // enough memory/connection pressure to get the tab jetsam-killed; 4 is
  // still plenty for phone uplinks and keeps each request's footprint low.
  const IS_IOS = /iP(hone|ad|od)/.test((navigator.userAgent || "") + "")
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const THREADS = IS_IOS ? 4 : 16;
  const MAX_THREADS = IS_IOS ? 4 : 128;
  const CHUNK = 4 * 1024 * 1024;
  // 用前幾個 chunk 決定並行數：量到 ADAPT_MS 的實際傳輸、或 ADAPT_CHUNKS 個塊
  const ADAPT_MS = 2000;
  const ADAPT_MAX_MS = 6000;
  const ADAPT_CHUNKS = 6;
  const ADAPT_BYTES = 4 * 1024 * 1024;

  // 語言由瀏覽器偵測（<head> 內腳本寫 lang cookie，見 app/i18n/ui）：server 端 data-lang 就是結果
  const LANG = (document.documentElement && document.documentElement.dataset.lang) === "zh-TW"
    ? "zh-TW" : "en";
  const T = {
    zh: {
      copied: "連結已複製", copyFail: "複製失敗", needFile: "請先選擇檔案",
      fail: "上傳失敗：", mergeFail: "合併失敗：", merging: "合併中…", done: "上傳完成",
      folderMade: "資料夾已建立", folderFail: "無法建立資料夾", needName: "請輸入資料夾名稱",
      mkdirOk: "資料夾已建立", mkdirFail: "建立失敗", shareOk: "分享連結已建立",
      unshareOk: "已取消分享", unshareFail: "取消失敗", moveFail: "移動失敗",
      moved: "已移到 ", movedOut: "已移出資料夾", noCross: "不能跨公開／私人移動",
      switchTab: "先切到可以上傳的分頁", uploadedTo: "已上傳到 ", deleted: "已刪除",
      deleteFail: "刪除失敗", dlDone: "下載完成", dlFail: "下載失敗，改用直接下載",
      theme: "主題：", dark: "深色", light: "淺色", auto: "自動",
      pause: "暫停", resume: "繼續", paused: "已暫停", idle: "待命中",
      live: "上傳中 #", chunkDone: "完成 #", failed: "失敗",
      segLabel: "分段：", threads: " · ", segUnit: " 線程",
      speed: "{rate}/s（{mbps} Mbps）· {sent} / {total}{left}",
      left: " · 剩 {t}", speedDone: "完成 · 平均 {rate}/s",
      link: "連線 {mbps} Mbps · {n} 線程",
      throttled: "分享頻寬限速中（約 {mbps} Mbps），上傳繼續",
      sec: " 秒", min: " 分 ", hour: " 小時 ",
      upDone: "上傳完成", folderCreated: "資料夾已建立",
      stats: "{size} · {secs} 秒 · 平均 {rate}/s{dup}", dup: " · 內容已存在，未重複儲存",
      rowLink: "連結", rowDirect: "直連", rowFolder: "資料夾",
      copy: "複製", open: "開啟", preview: "預覽", close: "關閉",
      download: "下載", directLink: "直接連結", copyLink: "複製連結", delBtn: "刪除",
      items: "{n} 個項目", emptyFiles: "還沒有檔案。",
      zipBtn: "打包下載", shareView: "檢視連結",
      dropUpload: "放開手上傳", dropInto: "放到「{name}」", dropFolder: "放到這個資料夾",
      multi: "上傳 {i}/{n}：{name}", previewTitle: "預覽 — ",
      rename: "改名", renameOk: "已改名", renameFail: "改名失敗", newFolder: "新增資料夾",
      save: "儲存", cancel: "取消", nameLabel: "名稱", driveTitle: "我的雲端",
      urlNeed: "請先輸入檔案網址", urlFail: "從網址上傳失敗：", urlUp: "從網址上傳",
      checkHash: "檢查是否已在伺服器上…", dedupeHit: "已在伺服器上，直接套用連結",
      hashing: "雜湊計算中… {pct}%", checkChunks: "比對已上傳的分段…",
      chunksSkipped: "伺服器已有 {n} 個分段，跳過重傳",
      permPick: "非擁有者的權限", permReadonly: "只能讀取", permUpload: "只能上傳",
      permBoth: "讀取＋上傳", sharePick: "分享連結的權限", permOk: "已更新權限",
      shareMode: "分享連結", qrTitle: "分享 QR 碼", dlCount: "下載 {n} 次",
      cancelled: "上傳已取消", queued: "已排隊", uploading: "上傳中",
      qDone: "完成", qFailed: "失敗", qCancelled: "已取消",
      trashed: "已移到垃圾桶", restored: "已還原", purged: "已永久刪除",
      trashEmptied: "垃圾桶已清空", trashFail: "垃圾桶操作失敗",
      moveFolderFail: "移動資料夾失敗",
      emptyTitle: "將檔案拖曳到這裡，", emptyHint: "或使用上方「上傳」按鈕。",
      upBtn: "上傳", upDirBtn: "上傳資料夾",
    },
    en: {
      copied: "Link copied", copyFail: "Copy failed", needFile: "Pick a file first",
      fail: "Upload failed: ", mergeFail: "Merge failed: ", merging: "Merging…", done: "Upload complete",
      folderMade: "Folder created", folderFail: "Could not create the folder", needName: "Give the folder a name",
      mkdirOk: "Folder created", mkdirFail: "Could not create", shareOk: "Share link created",
      unshareOk: "Share revoked", unshareFail: "Could not revoke", moveFail: "Move failed",
      moved: "Moved to ", movedOut: "Removed from folder", noCross: "Cannot move across public and private",
      switchTab: "Switch to an upload tab first", uploadedTo: "Uploaded to ", deleted: "Deleted",
      deleteFail: "Delete failed", dlDone: "Download complete", dlFail: "Download failed, using a direct link",
      theme: "Theme: ", dark: "Dark", light: "Light", auto: "Auto",
      pause: "Pause", resume: "Resume", paused: "Paused", idle: "Idle",
      live: "Uploading #", chunkDone: "Done #", failed: "Failed",
      segLabel: "Segments: ", threads: " · ", segUnit: " threads",
      speed: "{rate}/s ({mbps} Mbps) · {sent} / {total}{left}",
      left: " · {t} left", speedDone: "Done · {rate}/s average",
      link: "{mbps} Mbps · {n} threads",
      throttled: "Bandwidth throttled to about {mbps} Mbps, still uploading",
      sec: "s", min: "m ", hour: "h ",
      upDone: "Upload complete", folderCreated: "Folder created",
      stats: "{size} · {secs}s · {rate}/s average{dup}", dup: " · already stored, not duplicated",
      rowLink: "Link", rowDirect: "Direct", rowFolder: "Folder",
      copy: "Copy", open: "Open", preview: "Preview", close: "Close",
      download: "Download", directLink: "Direct link", copyLink: "Copy link", delBtn: "Delete",
      items: "{n} items", emptyFiles: "No files yet.",
      zipBtn: "Download .zip", shareView: "View link",
      dropUpload: "Drop to upload", dropInto: "Drop into “{name}”", dropFolder: "Drop into this folder",
      multi: "Uploading {i}/{n}: {name}", previewTitle: "Preview — ",
      rename: "Rename", renameOk: "Renamed", renameFail: "Rename failed", newFolder: "New folder",
      save: "Save", cancel: "Cancel", nameLabel: "Name", driveTitle: "My drive",
      urlNeed: "Enter a file URL first", urlFail: "URL upload failed: ", urlUp: "URL upload",
      checkHash: "Checking if already on server…", dedupeHit: "Already on server — reusing its link",
      hashing: "Hashing… {pct}%", checkChunks: "Matching uploaded chunks…",
      chunksSkipped: "{n} chunks already on the server — skipped",
      permPick: "Permission for others", permReadonly: "Read only", permUpload: "Upload only",
      permBoth: "Read + upload", sharePick: "Link access", permOk: "Permission updated",
      shareMode: "Share link", qrTitle: "Share QR code", dlCount: "{n} downloads",
      cancelled: "Upload cancelled", queued: "Queued", uploading: "Uploading",
      qDone: "Done", qFailed: "Failed", qCancelled: "Cancelled",
      trashed: "Moved to trash", restored: "Restored", purged: "Deleted forever",
      trashEmptied: "Trash emptied", trashFail: "Trash action failed",
      moveFolderFail: "Could not move folder",
      emptyTitle: "Drag files here to get started", emptyHint: "or use the Upload button above.",
      upBtn: "Upload", upDirBtn: "Upload folder",
    },
  };
  const S = T[LANG === "zh-TW" ? "zh" : "en"];
  const fill = (tpl, kw) => tpl.replace(/\{(\w+)\}/g, (m, k) => (k in kw ? kw[k] : m));
  const CONFIRM = {
    dir: { zh: "確定刪除資料夾「{name}」（含 {n} 個檔案）嗎？無法復原。",
           en: "Delete folder \u201c{name}\u201d and its {n} files? This cannot be undone." },
    pubdir: { zh: "確定刪除公開資料夾「{name}」（含 {n} 個檔案）嗎？",
              en: "Delete public folder \u201c{name}\u201d and its {n} files?" },
    file: { zh: "確定要刪除「{name}」嗎？此動作無法復原。",
            en: "Delete \u201c{name}\u201d? This cannot be undone." },
    fileTrash: { zh: "把「{name}」移到垃圾桶嗎？可隨時還原。",
            en: "Move \u201c{name}\u201d to the trash? You can restore it anytime." },
    dirTrash: { zh: "確定把資料夾「{name}」（含 {n} 個檔案）移到垃圾桶嗎？可隨時還原。",
            en: "Move folder \u201c{name}\u201d and its {n} files to the trash? You can restore it anytime." },
    purge: { zh: "確定要永久刪除「{name}」嗎？此動作無法復原。",
            en: "Permanently delete \u201c{name}\u201d? This cannot be undone." },
    emptyTrash: { zh: "要永久刪除垃圾桶裡所有檔案嗎？此操作無法復原。",
            en: "Permanently delete everything in the trash? This cannot be undone." },
    unshare: { zh: "確定取消這個分享連結嗎？", en: "Revoke this share link?" },
  };
  const key = LANG === "zh-TW" ? "zh" : "en";
  const folderConfirm = (n, c) => fill(CONFIRM.dir[key], { name: n, n: c });
  const folderTrashConfirm = (n, c) => fill(CONFIRM.dirTrash[key], { name: n, n: c });
  const pubFolderConfirm = (n, c) => fill(CONFIRM.pubdir[key], { name: n, n: c });
  const fileConfirm = (n) => fill(CONFIRM.file[key], { name: n });
  const fileTrashConfirm = (n) => fill(CONFIRM.fileTrash[key], { name: n });
  const purgeConfirm = (n) => fill(CONFIRM.purge[key], { name: n });

  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  window.toast = function (msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.open = true;
  };

  async function copyText(text, okMsg) {
    try {
      await navigator.clipboard.writeText(text);
      window.toast(okMsg || S.copied);
    } catch { window.toast(S.copyFail); }
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function fmtMB(n) {
    if (!(n > 0)) return "0 B";
    if (n < 1024) return n.toFixed(0) + " B";
    if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
    if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
    return (n / 1073741824).toFixed(2) + " GB";
  }

  // 連結欄位的值（mdui-text-field 或原生 input 都吃）
  function fieldValue(root, name) {
    const el = root.querySelector(`[name="${name}"]`);
    if (!el) return "";
    const inner = el.querySelector ? el.querySelector("input,textarea") : null;
    return String(el.value != null && el.value !== "" ? el.value : inner ? inner.value : "").trim();
  }

  function fmtDur(s) {
    if (!(s > 0) || !isFinite(s)) return "";
    if (s < 60) return Math.round(s) + S.sec;
    const m = Math.floor(s / 60);
    return m < 60 ? `${m}${S.min}${Math.round(s % 60)}${S.sec}` : `${Math.floor(m / 60)}${S.hour}${m % 60}${S.min}`;
  }

  // XHR upload so we get real byte-level progress (fetch cannot report it).
  // onByte(loaded) fires as the body actually leaves the browser, which is what
  // the speed readout and the progress bar should follow.
  function xhrPost(url, formData, onByte, liveSet) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      if (liveSet) liveSet.add(xhr);
      const forget = () => { if (liveSet) liveSet.delete(xhr); };
      xhr.open("POST", url, true);
      xhr.responseType = "text";
      if (onByte) {
        xhr.upload.onprogress = (ev) => onByte(ev.loaded);
      }
      xhr.onload = () => {
        forget();
        if (xhr.status < 200 || xhr.status >= 300) {
          reject(new Error("HTTP " + xhr.status));
          return;
        }
        let data = {};
        try { data = JSON.parse(xhr.responseText || "{}"); } catch { /* 非 JSON 就忽略 */ }
        resolve(data);
      };
      xhr.onerror = () => { forget(); reject(new Error("network error")); };
      xhr.onabort = () => { forget(); reject(new Error("aborted")); };
      xhr.send(formData);
    });
  }

  // 與伺服器 storage.threads_for_speed 同一組門檻（十進位 MB/s，對應 80/40/16 Mbps）
  function threadsForSpeed(bps) {
    if (bps >= 10000000) return 16;
    if (bps >= 5000000) return 32;
    if (bps >= 2000000) return 64;
    return 128;
  }

  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  // ---- 列列更新的小工具（新檔案／資料夾列就這樣蓋出來，跟 ui.py 一模一樣）----
  function fmtTime(ts) {
    const d = new Date(Number(ts) * 1000);
    if (!Number(ts) || isNaN(d.getTime())) return "";
    const p = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  function metaLine(f) {
    const bits = [fmtMB(f.bytes != null ? f.bytes : f.size || 0)];
    const t2 = fmtTime(f.ctime);
    if (t2) bits.push(t2);
    if (Number(f.downloads) > 0) bits.push(fill(S.dlCount, { n: f.downloads }));
    if (f.description) bits.push(f.description);
    return bits.join(" · ");
  }

  function fileRowHtml(f) {
    const pub = f.scope === "public";
    const dl = f.dl
      || (pub ? (f.folder_id ? `/dl/pub/${f.folder_id}/${f.id}` : `/dl/s/${f.id}`) : `/dl/${f.id}`);
    const pv = pub ? dl + "?preview=1" : `/view/${f.id}`;
    const pageUrl = !pub ? `/preview/${f.id}`
      : f.folder_id ? `/preview/pub/${f.folder_id}/${f.id}` : `/preview/single/${f.id}`;
    const copyTarget = f.short_url || dl;
    const copyLabel = f.short_url ? S.copyLink : S.directLink;
    const delUrl = pub ? `/delpub/${f.id}?folder=${encodeURIComponent(f.folder_id || "")}` : `/del/${f.id}`;
    const isImg = /\.(jpe?g|png|gif|webp|bmp|psd|tiff?)$/i.test(f.name || "")
      || /^image\/(jpeg|png|gif|webp|bmp|tiff)/i.test(f.content_type || "");
    const thumb = !isImg ? null
      : pub ? (f.folder_id ? `/thumb/pub/${f.folder_id}/${f.id}` : `/thumb/single/${f.id}`)
      : `/thumb/${f.id}`;
    const iconHtml = thumb
      ? `<span slot="icon" class="thumb-slot"><mdui-icon name="description"></mdui-icon><a href="${esc(pageUrl)}"><img class="thumb" src="${esc(thumb)}" alt="" loading="lazy" decoding="async" draggable="false" data-name="${esc(f.name)}" onerror="this.hidden=true"></a></span>`
      : '<mdui-icon slot="icon" name="description"></mdui-icon>';
    return (
      `<mdui-list-item draggable="true" data-move="${esc(f.id)}" data-preview-page="${esc(pageUrl)}"` +
      ` data-scope="${pub ? "public" : "private"}" data-from="${esc(f.folder_id || "")}"` +
      ` data-name="${esc(f.name)}" data-sort-name="${esc(String(f.name).toLowerCase())}"` +
      ` data-sort-size="${esc(String(f.bytes || 0))}" data-sort-time="${esc(String(f.ctime || 0))}">` +
      iconHtml +
      `<div><div class="fname">${esc(f.name)}</div>` +
      `<div class="fmeta">${esc(metaLine(f))}</div></div>` +
      `<a slot="end-icon" href="${esc(pageUrl)}" title="${esc(S.preview)}"><mdui-button-icon icon="visibility"></mdui-button-icon></a>` +
      `<mdui-button-icon slot="end-icon" icon="download" data-mt-download="${esc(dl)}"` +
      ` data-name="${esc(f.name)}" data-size="${esc(String(f.bytes || 0))}"` +
      ` title="${esc(S.download)}"></mdui-button-icon>` +
      `<mdui-button slot="end-icon" variant="text" data-copy="${esc(copyTarget)}">${esc(copyLabel)}</mdui-button>` +
      `<mdui-button-icon slot="end-icon" icon="edit" data-rename-file="${esc(f.id)}"` +
      ` data-name="${esc(f.name)}" data-public="${pub ? 1 : 0}"` +
      ` data-in-folder="${esc(f.folder_id || "")}" title="${esc(S.rename)}"></mdui-button-icon>` +
      `<mdui-button slot="end-icon" variant="text" data-delete="${esc(delUrl)}"` +
      ` data-delete-post="1" data-name="${esc(f.name)}">${esc(S.delBtn)}</mdui-button>` +
      "</mdui-list-item>"
    );
  }

  function folderRowHtml(fid, name, count, ctime, isPublic, parent) {
    const href = isPublic ? `/f/${fid}` : `/?folder=${fid}`;
    const zipHref = isPublic ? `/zip/f/${fid}` : `/zip/${fid}`;
    let btns;
    if (isPublic) {
      btns = (
        `<a href="${esc(href)}"><mdui-button-icon icon="open_in_new" title="${esc(S.open)}"></mdui-button-icon></a>` +
        `<mdui-button-icon icon="archive" title="${esc(S.zipBtn)}" data-zip="${esc(zipHref)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="edit" data-rename="${esc(fid)}" data-name="${esc(name)}"` +
        ` data-public="1" title="${esc(S.rename)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="delete" data-delpubdir="${esc(`/delpubdir/${fid}`)}"` +
        ` data-name="${esc(name)}" data-count="${count}" title="${esc(S.delBtn)}"></mdui-button-icon>`
      );
    } else {
      btns = (
        `<mdui-button-icon icon="folder_open" data-open="${esc(href)}" title="${esc(S.open)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="archive" title="${esc(S.zipBtn)}" data-zip="${esc(zipHref)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="link" data-share-create="${esc(fid)}" data-mode="view"` +
        ` title="${esc(S.shareView)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="edit" data-rename="${esc(fid)}" data-name="${esc(name)}"` +
        ` data-public="0" title="${esc(S.rename)}"></mdui-button-icon>` +
        `<mdui-button-icon icon="delete" data-delete-dir="${esc(`/deldir/${fid}`)}"` +
        ` data-name="${esc(name)}" data-count="${count}" title="${esc(S.delBtn)}"></mdui-button-icon>`
      );
    }
    const dragAttrs = isPublic ? ""
      : ` draggable="true" data-movefolder="${esc(fid)}" data-from="${esc(parent || "")}" data-open="/?folder=${esc(fid)}"`;
    const nameHtml = isPublic
      ? `<a class="fname" href="${esc(href)}">${esc(name)}</a>`
      : `<span class="fname">${esc(name)}</span>`;
    return (
      `<mdui-list-item class="frow" data-dropscope="${isPublic ? "public" : "private"}"${dragAttrs}` +
      ` data-dropfolder="${esc(fid)}" data-droplabel="${esc(name)}" data-count="${count}"` +
      ` data-sort-name="${esc(String(name).toLowerCase())}" data-sort-time="${esc(String(ctime || 0))}"` +
      ' data-sort-size="0">' +
      '<mdui-icon slot="icon" name="folder"></mdui-icon>' +
      `<div>${nameHtml}` +
      `<div class="fmeta">${esc(fill(S.items, { n: count }))}</div></div>` +
      `<span slot="end-icon" class="frow-btns">${btns}</span>` +
      "</mdui-list-item>"
    );
  }

  // Drive-style empty state (mirrors ui.py _empty_state_html) for lists
  // emptied client-side. Buttons use the delegated [data-empty-upload].
  function emptyStateHtml(withActions) {
    // No button row (Drive reference layout): the toolbar upload buttons
    // are the way in; the hint points at them.
    void withActions;
    return `<div class="empty-state" data-empty-state>`
      + `<mdui-icon class="empty-icon" name="folder_open"></mdui-icon>`
      + `<div class="empty-title">${esc(S.emptyTitle)}</div>`
      + `<div class="empty-hint">${esc(S.emptyHint)}</div>`
      + `</div>`;
  }

  // 目前看得到的那張列表卡（公開資料夾頁、雲端分頁都各自一張）
  function visibleCard() {
    const cards = Array.from(document.querySelectorAll(".card-pad")).filter((c) => c.offsetParent !== null);
    return cards.find((c) => c.querySelector("[data-sortbar]") || c.querySelector("mdui-list.file-list")) || null;
  }
  function ensureFileList(card) {
    if (!card) return null;
    let list = card.querySelector("mdui-list.file-list");
    if (list) return list;
    const empty = card.querySelector("mdui-card.empty, [data-empty-state]");
    if (empty) empty.remove();
    list = document.createElement("mdui-list");
    list.className = "file-list";
    const sortbar = card.querySelector("[data-sortbar]");
    if (sortbar) sortbar.insertAdjacentElement("afterend", list);
    else card.appendChild(list);
    return list;
  }
  function updateHeadCount(card, by) {
    if (!card || !by) return;
    const h = card.querySelector(".drive-head h2");
    if (!h) return;
    const m = h.textContent.match(/^(.*?)([（(])(\d+)([）)])\s*$/);
    if (!m) return;
    h.textContent = m[1] + m[2] + Math.max(0, parseInt(m[3], 10) + by) + m[4];
  }
  function adjustFolderCount(scope, fid, by) {
    if (!fid) return;
    const card = visibleCard();
    const row = card && card.querySelector(`mdui-list-item.frow[data-dropscope="${scope}"][data-dropfolder="${CSS.escape(fid)}"]`);
    if (!row) return;
    const n = Math.max(0, parseInt(row.getAttribute("data-count") || "0", 10) + by);
    row.setAttribute("data-count", String(n));
    const meta = row.querySelector(".fmeta");
    if (meta) meta.textContent = fill(S.items, { n });
    const del = row.querySelector("[data-count]");
    if (del) del.setAttribute("data-count", String(n));
  }
  function insertRow(html, bump) {
    const card = visibleCard();
    const list = ensureFileList(card);
    if (!list) return;
    list.insertAdjacentHTML("afterbegin", html);
    updateHeadCount(card, bump == null ? 1 : bump);
  }
  function afterRowGone(row) {
    const card = row.closest(".card-pad");
    const list = row.closest("mdui-list.file-list");
    row.remove();
    updateHeadCount(card, -1);
    if (list && !list.children.length) {
      list.remove();
      const mark = document.createElement("div");
      mark.innerHTML = emptyStateHtml(true);
      card.appendChild(mark.firstElementChild);
    }
  }

  function linkRow(label, url, buttons) {
    return `<div class="rlink"><span class="rlink-label">${esc(label)}</span><code>${esc(url)}</code>` +
      `<span class="rlink-btns">${buttons}</span></div>`;
  }

  function resultCard(title, note, stats, rows) {
    return `<mdui-card variant="filled" class="card-pad result-box">
      <div class="result-title"><strong>${esc(title)}</strong>${note ? `<span class="muted">${esc(note)}</span>` : ""}</div>
      ${stats ? `<div class="result-stats">${esc(stats)}</div>` : ""}
      ${rows.join("")}
    </mdui-card>`;
  }

  // Native per-chunk hash for the just-in-time server match: a single
  // 4 MiB slice is far below the iOS whole-file crash threshold, and
  // WebCrypto does it at hardware speed without blocking the UI.
  async function sha256HexOfChunk(blob) {
    if (!window.isSecureContext || !window.crypto || !crypto.subtle) return null;
    try {
      const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
      return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
    } catch (e) { return null; }
  }

  // Deterministic upload id from the content hash (128 bits, UUID-shaped):
  // retrying the same file lands in the same server chunk dir, so chunks
  // from an interrupted attempt are still there to be matched and skipped.
  function uuidFromSha256(sha) {
    const h = String(sha || "").slice(0, 32);
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20, 32)}`;
  }
  function randomUuid() {
    const rand = (n) => {
      const a = new Uint8Array(n);
      if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(a);
      else for (let i = 0; i < n; i++) a[i] = Math.floor(Math.random() * 256);
      return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
    };
    return uuidFromSha256(rand(32));
  }
  // Instant, content-independent upload id (name+size+mtime, hashed in
  // microseconds): lets uploading start NOW and lets a retry of the same
  // file find the previous attempt's chunk dir. Correctness never relies
  // on it — the per-chunk server match verifies actual chunk hashes, and
  // merge verifies chunk_hashes pins — so a fingerprint collision just
  // means a re-upload, never a wrong file.
  function provisionalUploadId(file) {
    try {
      if (typeof makeSha256 === "undefined") return randomUuid();
      const h = makeSha256();
      // webkitRelativePath (folder uploads) keeps same-named files from
      // different subfolders from colliding into one chunk directory.
      h.update(new TextEncoder().encode(`${file.webkitRelativePath || file.name}\0${file.size}\0${file.lastModified || 0}`));
      return uuidFromSha256(h.digestHex());
    } catch (e) { return randomUuid(); }
  }

  // ---- 分段上傳（含線程表 + 分段條 + 測速 + 暫停）----
  async function chunkedUpload(form, theFile, opts) {
    opts = opts || {};
    const file = theFile || (function () {
      for (const inp of form.querySelectorAll('input[type="file"]')) {
        if (inp.files && inp.files[0]) return inp.files[0];
      }
      return null;
    })();
    if (!file) { window.toast(S.needFile); return "failed"; }
    const mergeUrl = form.getAttribute("data-merge");
    const isPublic = form.hasAttribute("data-public");
    const btn = form.querySelector("[type=submit]");
    const panel = form.querySelector("[data-tp]");
    const pct = panel && panel.querySelector("[data-tp-pct]");
    const speed = panel && panel.querySelector("[data-tp-speed]");
    const note = panel && panel.querySelector("[data-tp-note]");
    const bar = panel && panel.querySelector("[data-tp-bar]");
    const segsBox = panel && panel.querySelector("[data-tp-segs]");
    const segCount = panel && panel.querySelector("[data-tp-segcount]");
    const rowsBox = panel && panel.querySelector("[data-tp-rows]");
    const pauseBtn = panel && panel.querySelector("[data-tp-pause]");
    const cancelBtn = panel && panel.querySelector("[data-tp-cancel]");

    const total = Math.max(1, Math.ceil(file.size / CHUNK));
    // Provisional id from metadata alone: uploading can start immediately
    // (no hash-first wait), and a retry of the same file reuses the chunk
    // dir. Per-chunk hashes are matched just-in-time in the workers below.
    const uploadId = provisionalUploadId(file);
    const chunkHashes = new Array(total).fill(null);
    const chunksUrl = (mergeUrl || "").includes("/api/share/merge_chunks") ? "/api/share/check_chunks"
      : (mergeUrl || "").includes("/api/public/merge_chunks") ? "/api/public/check_chunks" : "/api/check_chunks";
    const chunkToken = fieldValue(form, "token");
    const startedAt = performance.now();
    // 不用另外探針：先照 16 線程送，用前幾個 chunk 量到的真實速度決定要不要加線程。
    const state = {
      next: 0, done: 0, sentBytes: 0, failed: null,
      paused: false, cancelled: false, maxThreads: Math.min(THREADS, total),
      have: new Set(),  // chunk indexes the server already holds (hash-matched)
      xhrs: new Set(),  // in-flight chunk XHRs, aborted on cancel
    };
    if (opts.onUploadId) opts.onUploadId(uploadId);
    const abortUrl = isPublic ? "/api/public/upload/abort" : "/api/upload/abort";
    const cancelUpload = () => {
      if (state.cancelled) return;
      state.cancelled = true;
      state.xhrs.forEach((x) => { try { x.abort(); } catch (e) { /* already gone */ } });
      if (typeof watch !== "undefined" && watch) { try { watch.close(); } catch (e) { /* gone */ } }
    };
    state.__cancel = cancelUpload;
    if (opts.registerCancel) opts.registerCancel(cancelUpload);
    const discardChunks = async () => {
      try { await postJSON(abortUrl, { upload_id: uploadId }); } catch (e) { /* scratch only */ }
    };
    // 用前幾個 chunk 量到的真實速度決定並行數。量測視窗從「第一個位元組真的
    // 送出」開始算，所以不會把 16 條連線的 TLS 握手算成慢速。
    const adapt = { first: 0, bytes: 0, chunks: 0, locked: total <= ADAPT_CHUNKS };

    if (btn) btn.loading = true;
    if (panel) { panel.hidden = false; panel.__state = state; }
    if (pauseBtn) { pauseBtn.textContent = S.pause; }
    if (panel) panel.classList.remove("paused");

    // 線程表：最多顯示 16 列，人多時輪流顯示
    const shown = Math.min(Math.max(ADAPT_CHUNKS * 2, 16), 16);
    const rowEls = [];
    if (rowsBox) {
      rowsBox.innerHTML = "";
      for (let t = 0; t < shown; t++) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${t + 1}</td><td class="st idle">${S.idle}</td>`;
        rowsBox.appendChild(tr);
        rowEls.push(tr.querySelector(".st"));
      }
    }
    // 分段條：最多 144 格，分塊映射到格子
    const NCELL = Math.min(total, 144);
    const cellOf = (i) => Math.floor((i * NCELL) / total);
    const cellEls = [], cellNeed = new Array(NCELL).fill(0), cellGot = new Array(NCELL).fill(0);
    for (let i = 0; i < total; i++) cellNeed[cellOf(i)]++;
    if (segsBox) {
      segsBox.innerHTML = "";
      for (let k = 0; k < NCELL; k++) {
        const s = document.createElement("i");
        segsBox.appendChild(s);
        cellEls.push(s);
      }
    }
    const segLabel = () => `${total} / ${NCELL}`
      + (state.maxThreads > 16 ? `${S.threads}${state.maxThreads}${S.segUnit}` : "");
    if (segCount) segCount.textContent = segLabel();
    const setRow = (t, txt, cls) => {
      const el = rowEls.length ? rowEls[t % rowEls.length] : null;
      if (!el) return;
      el.textContent = txt;
      el.className = "st " + cls;
    };
    const render = () => {
      const frac = file.size ? Math.min(1, state.sentBytes / file.size) : state.done / total;
      if (pct) pct.textContent = Math.floor(frac * 100) + "%";
      if (bar) bar.value = frac;
    };
    render();
    // 一個分段完成（真傳的或伺服器比對命中跳過的）共用：計數 + 分段條。
    // 跳過的分段不算進測速樣本（adapt.chunks），否則剛傳第一個位元組就誤判鎖線程。
    const noteChunkDone = (i, countAdapt) => {
      state.done++;
      if (countAdapt !== false) adapt.chunks++;
      const cell = cellOf(i);
      cellGot[cell]++;
      if (cellGot[cell] >= cellNeed[cell] && cellEls[cell]) {
        cellEls[cell].classList.remove("active");
        cellEls[cell].classList.add("done");
      }
    };

    // 測速：每 0.25 秒結算，用真正經過的時間（不是假定的間隔）＋平滑
    let lastAt = startedAt, lastSent = 0, ema = 0;
    const speedTimer = setInterval(() => {
      const t = performance.now();
      const dt = Math.max((t - lastAt) / 1000, 0.05);
      const inst = Math.max(0, state.sentBytes - lastSent) / dt;   // 目前這一瞬間的速率
      lastAt = t;
      lastSent = state.sentBytes;
      ema = ema ? ema + (inst - ema) * 0.4 : inst;
      // 前幾個 chunk 量到的真實速度 → 決定要加還是減並行數
      const streaming = adapt.first ? t - adapt.first : 0;
      const sampled = state.sentBytes - adapt.bytes;
      if (!adapt.locked && !state.paused && adapt.first && state.done < total
          && ((streaming >= ADAPT_MS && sampled >= ADAPT_BYTES)
              || adapt.chunks >= ADAPT_CHUNKS || streaming >= ADAPT_MAX_MS)) {
        const bps = sampled / Math.max(streaming / 1000, 0.05);
        const want = Math.max(1, Math.min(MAX_THREADS, threadsForSpeed(bps), total));
        adapt.locked = true;
        state.maxThreads = want;
        if (want > started) addWorkers(want - started);
        if (note) note.textContent = fill(S.link, { mbps: (bps * 8 / 1e6).toFixed(0), n: want });
        if (segCount) segCount.textContent = segLabel();
      }
      if (speed) {
        if (state.paused) {
          speed.textContent = S.paused;
        } else if (state.done >= total) {
          const avg = state.sentBytes / Math.max((t - startedAt) / 1000, 0.001);
          speed.textContent = fill(S.speedDone, { rate: fmtMB(avg) });
        } else {
          const left = ema > 1 ? fmtDur((file.size - state.sentBytes) / ema) : "";
          speed.textContent = fill(S.speed, {
            rate: fmtMB(ema), mbps: (ema * 8 / 1e6).toFixed(0),
            sent: fmtMB(state.sentBytes), total: fmtMB(file.size),
            left: left ? fill(S.left, { t: left }) : "",
          });
        }
      }
      if (panel) {
        const mbs = ema / 1048576;
        panel.style.setProperty("--pulse-dur", mbs > 50 ? ".3s" : mbs > 10 ? ".6s" : mbs > 0.5 ? "1.2s" : "2s");
      }
    }, 250);
    if (cancelBtn && !cancelBtn.dataset.bound) {
      cancelBtn.dataset.bound = "1";
      cancelBtn.addEventListener("click", () => {
        const st = panel && panel.__state;
        if (st && st.__cancel) st.__cancel();
      });
    }

    // 暫停鈕只掛一次監聽，狀態存在 panel 上（同一頁第二次上傳才不會雙重觸發）
    if (pauseBtn && !pauseBtn.dataset.bound) {
      pauseBtn.dataset.bound = "1";
      pauseBtn.addEventListener("click", () => {
        const st = panel && panel.__state;
        if (!st) return;
        st.paused = !st.paused;
        pauseBtn.textContent = st.paused ? S.resume : S.pause;
        if (panel) panel.classList.toggle("paused", st.paused);
        window.toast(st.paused ? S.paused : S.paused);
      });
    }

    async function worker(t) {
      while (true) {
        if (state.failed || state.cancelled) return;
        while (state.paused && !state.failed && !state.cancelled) await sleep(200);
        if (state.failed || state.cancelled) return;
        if (t >= state.maxThreads) { setRow(t, S.idle, "idle"); return; }
        if (state.next >= total) { setRow(t, S.idle, "idle"); return; }
        const i = state.next++;
        setRow(t, `${S.live}${i + 1}`, "live");
        const cell = cellOf(i);
        if (cellEls[cell]) cellEls[cell].classList.add("active");
        const part = file.slice(i * CHUNK, (i + 1) * CHUNK);
        // Just-in-time match: native-hash this one chunk (fast, 4 MiB) and
        // ask the server whether this upload already holds a part with
        // exactly these bytes (e.g. from a crashed earlier attempt). The
        // server verifies hash+size of the stored part before saying yes.
        // No waiting for a whole-file hash; a failed check just uploads.
        const chunkHash = await sha256HexOfChunk(part);
        if (chunkHash) chunkHashes[i] = chunkHash;
        if (state.failed || state.cancelled) return;
        if (chunkHash) {
          let held = false;
          try {
            const cbody = { upload_id: uploadId, chunks: [{ index: i, sha256: chunkHash, size: part.size }] };
            if (chunkToken) cbody.token = chunkToken;
            const cres = await postJSON(chunksUrl, cbody);
            held = !!(cres.have && cres.have.includes(i));
          } catch (e) { held = false; }
          if (held) {
            state.have.add(i);
            state.sentBytes += part.size;
            noteChunkDone(i, false);
            if (note) note.textContent = fill(S.chunksSkipped, { n: state.have.size });
            setRow(t, `${S.chunkDone}${i + 1}`, "ok");
            render();
            continue;
          }
        }
        if (state.failed || state.cancelled) return;
        while (state.paused && !state.failed && !state.cancelled) await sleep(200);
        if (state.failed || state.cancelled) return;
        const fd = new FormData();
        fd.append("file_chunk", part, "chunk");
        fd.append("upload_id", uploadId);
        fd.append("index", String(i));
        fd.append("filename", file.name);
        fd.append("total_size", String(file.size));
        // 進度事件回報「真的送出去多少位元組」，速度與百分比都跟著它走
        let counted = 0;
        try {
          const js = await xhrPost(form.action, fd, (loaded) => {
            const v = Math.max(0, Math.min(loaded, part.size) - counted);
            counted = Math.min(loaded, part.size);
            if (!adapt.first) {          // 第一個位元組真正送出的時間
              adapt.first = performance.now();
              adapt.bytes = state.sentBytes;
            }
            state.sentBytes += v;
            render();
          }, state.xhrs);
          if (js && js.throttled && note) {
            note.textContent = fill(S.throttled, { mbps: js.throttle_mbps || 90 });
            if (panel) panel.classList.add("throttled");
          }
        } catch (err) {
          state.sentBytes -= counted;
          if (state.cancelled) { setRow(t, S.qCancelled, "idle"); return; }
          state.failed = err;
          setRow(t, S.failed, "err");
          return;
        }
        noteChunkDone(i);
        setRow(t, `${S.chunkDone}${i + 1}`, "ok");
        render();
      }
    }

    // 線程池：先 16 條起步，量到慢連線就再往上加（多開的沒任務就自己結束）
    let started = 0, running = 0, settle;
    const allDone = new Promise((res) => { settle = res; });
    function addWorkers(n) {
      for (let k = 0; k < n; k++) {
        const t = started++;
        running++;
        worker(t).then(() => { if (--running === 0) settle(); });
      }
    }
    // Server-first-bytes dedupe over SSE: the server searches its blob
    // store by the first chunk's bytes (all calculation server-side) and
    // pushes a random-slice challenge here; we answer with just that
    // slice. On "claimed" we stop uploading and merge via the claim —
    // the phone never hashes the whole file. No match: upload as normal.
    let claim = null;
    const setClaim = (sha256, claim_id) => {
      if (claim || !sha256 || !claim_id) return;
      claim = { sha256, claim_id };
      state.cancelled = true;
      state.sentBytes = file.size;
      state.done = total;
      render();
      if (note) note.textContent = S.dedupeHit;
    };
    if (note) note.textContent = S.checkHash;
    let watch = null;
    try {
      if (typeof EventSource !== "undefined") {
        const watchBase = (mergeUrl || "").includes("/api/share/merge_chunks") ? "/api/share/upload-watch"
          : (mergeUrl || "").includes("/api/public/merge_chunks") ? "/api/public/upload-watch" : "/api/check-upload-watch";
        const watchUrl = `${watchBase}?upload_id=${encodeURIComponent(uploadId)}${chunkToken ? `&token=${encodeURIComponent(chunkToken)}` : ""}`;
        watch = new EventSource(watchUrl);
        watch.onmessage = async (ev) => {
          let m = null;
          try { m = JSON.parse(ev.data); } catch (e) { return; }
          if (!m) return;
          if (m.type === "challenge") {
            if (note) note.textContent = S.checkHash;
            try {
              const fd = new FormData();
              fd.append("claim_id", m.claim_id);
              fd.append("file_chunk", file.slice(m.offset, m.offset + m.length), "chunk");
              const pres = await fetch("/api/claim_proof", { method: "POST", body: fd });
              const pj = await pres.json().catch(() => ({}));
              if (pj.ok) setClaim(m.sha256 || pj.sha256, m.claim_id);
            } catch (e) { /* proof failed: keep uploading */ }
          } else if (m.type === "claimed") {
            setClaim(m.sha256, m.claim_id);
          }
        };
      }
    } catch (e) { watch = null; }
    addWorkers(Math.min(THREADS, total));
    await allDone;
    if (watch) { try { watch.close(); } catch (e) { /* already closed */ } }
    clearInterval(speedTimer);
    if (state.cancelled && !claim) {
      // Workers have stopped; now drop the staged chunks server-side too.
      await discardChunks();
      window.toast(S.cancelled);
      if (btn) btn.loading = false;
      if (pct) pct.textContent = "0%";
      return "cancelled";
    }
    if (state.failed && !claim) {
      window.toast(S.fail + state.failed.message);
      if (btn) btn.loading = false;
      return "failed";
    }
    if (pct) pct.textContent = S.merging;
    const elapsed = Math.max((performance.now() - startedAt) / 1000, 0.001);
    try {
      const body = claim
        ? { sha256: claim.sha256, claim_id: claim.claim_id, filename: file.name }
        : { upload_id: uploadId, filename: file.name, total_chunks: total };
      // Folder uploads: send the relative path so the server recreates the
      // folder structure instead of flattening every file into the target.
      const relPath = file.webkitRelativePath || "";
      if (relPath && relPath.includes("/")) body.rel_path = relPath;
      const desc = fieldValue(form, "description");
      if (desc) body.description = desc;
      if (isPublic) {
        const folderText = fieldValue(form, "folder");  // 既有資料夾 ID 或自訂名稱都能用
        if (folderText) body.folder = folderText;
      } else {
        const fid = fieldValue(form, "folder_id");
        if (fid) body.folder_id = fid;
      }
      const token = fieldValue(form, "token");
      if (token) body.token = token;
      // Let the server verify every stored part against our chunk hashes
      // at merge time; a mismatched part is rejected (and dropped there),
      // never silently assembled into a wrong file. Pins come from the
      // workers' just-in-time native hashes (all chunks must have one).
      const pins = !claim && chunkHashes.every(Boolean) ? chunkHashes : null;
      if (pins) body.chunk_hashes = pins;
      const doMerge = async () => {
        const res = await fetch(mergeUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
        return data;
      };
      let data;
      try {
        data = await doMerge();
      } catch (firstErr) {
        // Server dropped a part whose hash did not match: re-upload just
        // that chunk and merge once more.
        const mm = pins ? String(firstErr.message || "").match(/Chunk (\d+) hash mismatch/) : null;
        if (!mm) throw firstErr;
        const bad = parseInt(mm[1], 10);
        const fd = new FormData();
        fd.append("file_chunk", file.slice(bad * CHUNK, (bad + 1) * CHUNK), "chunk");
        fd.append("upload_id", uploadId);
        fd.append("index", String(bad));
        fd.append("filename", file.name);
        fd.append("total_size", String(file.size));
        await xhrPost(form.action, fd, null, state.xhrs);
        data = await doMerge();
      }
      if (btn) btn.loading = false;
      const secs = elapsed < 10 ? elapsed.toFixed(1) : Math.round(elapsed);
      const stats = fill(S.stats, {
        size: fmtMB(data.size_bytes), secs, rate: fmtMB(data.size_bytes / elapsed),
        dup: data.deduplicated ? S.dup : "",
      });
      if (isPublic) {
        const out = form.parentElement.querySelector("[data-upload-result]");
        const durl = data.download_url || data.url;
        const furl = data.folder_url || data.share_url;
        const share = data.short_url || durl;   // catbox-style short link when we have one
        // 上傳完成不給「開啟」鈕：只留預覽／複製
        const rows = [];
        if (share && share !== durl) {
          rows.push(linkRow(S.rowLink, share,
            `<mdui-button variant="text" data-copy="${esc(share)}">${esc(S.copy)}</mdui-button>`));
        }
        const pageUrl = (mergeUrl || "").includes("/api/share/merge_chunks")
          ? (fieldValue(form, "token") ? `/preview/sh/${fieldValue(form, "token")}/${data.file_id}` : "")
          : data.folder_id ? `/preview/pub/${data.folder_id}/${data.file_id}` : `/preview/single/${data.file_id}`;
        rows.push(linkRow(S.rowDirect, durl,
          (pageUrl
            ? `<a href="${esc(pageUrl)}"><mdui-button variant="text">${esc(S.preview)}</mdui-button></a>`
            : `<mdui-button variant="text" data-preview="${esc(durl)}?preview=1" data-name="${esc(data.filename)}">${esc(S.preview)}</mdui-button>`) +
          `<mdui-button variant="text" data-copy="${esc(durl)}">${esc(S.copy)}</mdui-button>`));
        if (furl) {
          rows.push(linkRow(S.rowFolder, furl,
            `<mdui-button variant="text" data-copy="${esc(furl)}">${esc(S.copy)}</mdui-button>`));
        }
        const html = resultCard(S.upDone, data.filename, stats, rows);
        if (out) out.innerHTML = html;
        if (panel) panel.hidden = true;
        // 就地把新檔塞進目前看得到的列表
        insertRow(fileRowHtml({
          id: data.file_id, name: data.filename, bytes: data.size_bytes,
          ctime: Date.now() / 1000, description: data.description,
          scope: "public", folder_id: data.folder_id, short_url: data.short_url,
        }));
        window.toast(S.done);
      } else {
        // 私人上傳完成也顯示結果卡：短連結（obscure subdomain）+ 直連
        const out = form.querySelector("[data-upload-result]")
          || (form.parentElement && form.parentElement.querySelector("[data-upload-result]"));
        const durl = data.download_url || data.url || `/dl/${data.file_id}`;
        const share = data.short_url || "";
        const rows = [];
        if (share && share !== durl) {
          rows.push(linkRow(S.rowLink, share,
            `<mdui-button variant="text" data-copy="${esc(share)}">${esc(S.copy)}</mdui-button>`));
        }
        rows.push(linkRow(S.rowDirect, durl,
          `<a href="/preview/${esc(data.file_id)}"><mdui-button variant="text">${esc(S.preview)}</mdui-button></a>` +
          `<mdui-button variant="text" data-copy="${esc(durl)}">${esc(S.copy)}</mdui-button>`));
        if (out) out.innerHTML = resultCard(S.upDone, data.filename || file.name, stats, rows);
        if (panel) panel.hidden = true;
        insertRow(fileRowHtml({
          id: data.file_id, name: data.filename || file.name, bytes: data.size_bytes,
          ctime: Date.now() / 1000, description: data.description || desc,
          scope: "private", folder_id: fieldValue(form, "folder_id"), short_url: data.short_url,
        }));
        window.toast(S.done);
      }
      return "done";
    } catch (err) {
      window.toast(S.mergeFail + err.message);
      if (btn) btn.loading = false;
      return "failed";
    }
  }

  // ---- 上傳佇列：多檔依序上傳（同一時間只跑一檔），每檔可单独取消 ----
  // Queued items never started have no server chunks to clean; the active
  // item's cancel aborts its XHRs and discards its staged chunk dir.
  function enqueueUploads(form, files) {
    const panel = form.querySelector("[data-tp]");
    const qWrap = panel && panel.querySelector("[data-tp-queue]");
    const qList = panel && panel.querySelector("[data-tp-queue-list]");
    if (!panel || !qList) {
      // No thread panel (should not happen): fall back to plain sequential.
      return (async () => { for (const f of files) await chunkedUpload(form, f); })();
    }
    if (!form.__uploadQueue) form.__uploadQueue = { items: [], running: false };
    const q = form.__uploadQueue;
    const items = [];
    for (const file of files) {
      const li = document.createElement("li");
      li.dataset.st = "queued";
      const nm = document.createElement("span");
      nm.className = "q-name";
      nm.textContent = file.webkitRelativePath || file.name;
      nm.title = file.webkitRelativePath || file.name;
      const st = document.createElement("span");
      st.className = "q-st";
      st.textContent = S.queued;
      const cx = document.createElement("mdui-button-icon");
      cx.setAttribute("icon", "close");
      cx.setAttribute("title", S.cancelled);
      const item = { file, li, st, cx, status: "queued", cancel: null };
      item.doCancel = () => {
        if (item.status === "queued") {
          item.status = "cancelled";
          li.dataset.st = "cancelled";
          st.textContent = S.qCancelled;
          cx.remove();
        } else if (item.status === "active" && item.cancel) {
          item.cancel();
        }
      };
      cx.addEventListener("click", () => item.doCancel());
      li.appendChild(nm); li.appendChild(st); li.appendChild(cx);
      qList.appendChild(li);
      q.items.push(item);
      items.push(item);
    }
    qWrap.hidden = false;
    panel.hidden = false;
    if (q.running) return q.pumpPromise || Promise.resolve();
    q.running = true;
    q.pumpPromise = (async () => {
      try {
        let idx = 0;
        while (idx < q.items.length) {
          const item = q.items[idx++];
          if (item.status !== "queued") continue;
          item.status = "active";
          item.li.dataset.st = "active";
          item.st.textContent = S.uploading;
          item.cx.remove();
          panel.hidden = false;
          const result = await chunkedUpload(form, item.file, {
            registerCancel: (fn) => { item.cancel = fn; },
          });
          item.cancel = null;
          item.status = result === "cancelled" ? "cancelled"
            : result === "done" ? "done" : "failed";
          item.li.dataset.st = item.status;
          item.st.textContent = item.status === "done" ? S.qDone
            : item.status === "cancelled" ? S.qCancelled : S.qFailed;
          // Keep the queue visible with final statuses at the end of a run;
          // the progress panel itself hides again after each success.
          panel.hidden = false;
          const pctEl = panel.querySelector("[data-tp-pct]");
          const barEl = panel.querySelector("[data-tp-bar]");
          if (pctEl) pctEl.textContent = item.status === "done" ? "100%" : pctEl.textContent;
          if (barEl && item.status === "done") barEl.value = 1;
        }
      } finally {
        q.running = false;
        q.pumpPromise = null;
      }
    })();
    return q.pumpPromise;
  }

  // ---- 並行下載：Range 分段並行抓取後合併 ----
  async function mtDownload(btn) {
    const url = btn.getAttribute("data-mt-download");
    const name = btn.getAttribute("data-name") || "download";
    let size = parseInt(btn.getAttribute("data-size") || "0", 10);
    btn.loading = true;
    try {
      // 以伺服器的 Content-Range 為準：data-size 可能過期，或沿用舊的 KB
      // 數值（私人/分享列表），照它切割只會抓到檔案的極小一部分。
      const probe = await fetch(url, { headers: { Range: "bytes=0-0" } });
      const cr = probe.headers.get("Content-Range") || "";
      const m = cr.match(/\/(\d+)\s*$/);
      if (m) size = parseInt(m[1], 10);
      if (!size) { window.location.href = url; return; } // 後備：直接下載
      const n = Math.min(THREADS, Math.max(1, Math.ceil(size / (256 * 1024))));
      const part = Math.ceil(size / n);
      window.toast(`${name}`);
      const bufs = new Array(n);
      let cursor = 0;
      async function worker() {
        while (cursor < n) {
          const i = cursor++;
          const start = i * part;
          const end = Math.min(start + part - 1, size - 1);
          const res = await fetch(url, { headers: { Range: `bytes=${start}-${end}` } });
          if (!res.ok && res.status !== 206) throw new Error("HTTP " + res.status);
          bufs[i] = await res.arrayBuffer();
        }
      }
      await Promise.all(Array.from({ length: n }, worker));
      const blob = new Blob(bufs.map((b) => new Uint8Array(b)));
      if (blob.size !== size) {
        // 伺服器忽略 Range 或長度不一致時，別存下不完整／重複的檔案
        window.location.href = url;
        return;
      }
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = name;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
      window.toast(S.dlDone);
    } catch (err) {
      window.toast(S.dlFail);
      window.location.href = url;
    } finally { btn.loading = false; }
  }

  // ---- QR：分享連結畫成 QR（qrcode-generator，見 /static/qr.js）----
  function qrSrc(url) {
    try {
      const qr = qrcode(0, "L");
      qr.addData(url);
      qr.make();
      return qr.createDataURL(8, 16);
    } catch { return ""; }
  }

  function showQR(url, headline) {
    const src = qrSrc(url);
    if (!src) return;
    const dlg = document.createElement("mdui-dialog");
    dlg.setAttribute("headline", headline || S.qrTitle);
    dlg.innerHTML = `<div style="text-align:center">
        <img src="${src}" alt="QR" style="width:220px;height:220px;image-rendering:pixelated;background:#fff;border-radius:8px;padding:8px">
        <p class="muted" style="word-break:break-all;font-size:.8rem">${esc(url)}</p>
      </div>
      <mdui-button slot="action" variant="text" data-qr-copy>${esc(S.copyLink)}</mdui-button>
      <mdui-button slot="action" variant="text" data-qr-close>${esc(S.close)}</mdui-button>`;
    document.body.appendChild(dlg);
    dlg.querySelector("[data-qr-copy]").addEventListener("click", () => copyText(url));
    dlg.querySelector("[data-qr-close]").addEventListener("click", () => {
      dlg.open = false; setTimeout(() => dlg.remove(), 300);
    });
    dlg.open = true;
  }

  // ---- 預覽：影片/音訊用原生播放器（Range seeking 較穩），其餘 iframe ----
  const VIDEO_EXT = /\.(mp4|m4v|mov|webm|mkv|avi|3gp|ogv|ts|mts|m2ts)$/i;
  const AUDIO_EXT = /\.(mp3|wav|flac|m4a|ogg|oga|opus)$/i;
  // psd/tiff included: ?preview=1 for those returns a JPEG composite
  // server-side, so an <img> renders it instead of downloading the original.
  const IMAGE_EXT = /\.(jpe?g|png|gif|webp|bmp|avif|svg|ico|psd|tiff?)$/i;
  function preview(url, name) {
    const dlg = document.createElement("mdui-dialog");
    dlg.setAttribute("headline", S.previewTitle + name);
    const path = String(name || url).split(/[?#]/)[0];
    let media;
    if (VIDEO_EXT.test(path)) {
      media = `<video controls playsinline preload="metadata" src="${esc(url)}" style="width:100%;max-height:60vh;background:#000;border-radius:8px"></video>`;
    } else if (AUDIO_EXT.test(path)) {
      media = `<audio controls preload="metadata" src="${esc(url)}" style="width:100%"></audio>`;
    } else if (IMAGE_EXT.test(path)) {
      // Native <img> (not an iframe): scales to the dialog, click toggles
      // full resolution. SVG in an <img> cannot run script, so it is safe.
      media = `<img class="preview-img" src="${esc(url)}" alt="${esc(name)}" style="width:100%;height:auto;max-height:70vh;object-fit:contain;border-radius:8px;cursor:zoom-in;background:rgba(127,127,127,.12)">`;
    } else {
      media = `<iframe src="${esc(url)}" style="width:100%;height:60vh;border:0;border-radius:8px" title="preview"></iframe>`;
    }
    dlg.innerHTML = `${media}
      <mdui-button slot="action" variant="text">${esc(S.close)}</mdui-button>`;
    document.body.appendChild(dlg);
    const pimg = dlg.querySelector("img.preview-img");
    if (pimg) pimg.addEventListener("click", () => {
      const zoomed = pimg.dataset.zoom === "1";
      pimg.dataset.zoom = zoomed ? "0" : "1";
      pimg.style.maxHeight = zoomed ? "70vh" : "none";
      pimg.style.cursor = zoomed ? "zoom-in" : "zoom-out";
    });
    const stopMedia = () => {
      const el = dlg.querySelector("video, audio");
      if (el) { try { el.pause(); el.removeAttribute("src"); el.load(); } catch (e) { /* already gone */ } }
    };
    dlg.addEventListener("closed", stopMedia);
    dlg.querySelector("mdui-button").addEventListener("click", () => { stopMedia(); dlg.open = false; setTimeout(() => dlg.remove(), 300); });
    dlg.open = true;
  }

  // ---- 改名／新增資料夾：同一個輸入對話框 ----
  function askName(headline, value) {
    return new Promise((resolve) => {
      const dlg = document.createElement("mdui-dialog");
      dlg.setAttribute("headline", headline);
      dlg.innerHTML = `<mdui-text-field label="${esc(S.nameLabel)}" value="${esc(value || "")}"
          variant="filled" data-namefield></mdui-text-field>
        <mdui-button slot="action" variant="text" data-no>${esc(S.cancel)}</mdui-button>
        <mdui-button slot="action" variant="filled" data-yes>${esc(S.save)}</mdui-button>`;
      document.body.appendChild(dlg);
      const field = dlg.querySelector("[data-namefield]");
      let settled = false;
      const done = (val) => {
        if (settled) return;
        settled = true;
        dlg.open = false;
        setTimeout(() => dlg.remove(), 300);
        resolve(val);
      };
      dlg.querySelector("[data-no]").addEventListener("click", () => done(null));
      dlg.querySelector("[data-yes]").addEventListener("click", () => done(String(field.value || "").trim() || null));
      field.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); done(String(field.value || "").trim() || null); }
      });
      dlg.addEventListener("closed", () => done(null));   // Esc / overlay = cancel
      dlg.open = true;
      setTimeout(() => { try { field.focus(); } catch { /* focus 是選的 */ } }, 60);
    });
  }

  // ---- 權限：readonly / upload / both 三選一的小對話框 ----
  // askPermHead 帶名稱欄（建資料夾）；askPermOpt 只有權限（分享連結）。
  const PERMOPTS = () => [
    ["readonly", S.permReadonly],
    ["upload", S.permUpload],
    ["both", S.permBoth],
  ];

  function askPermOpt(headline, pick, current, modeLabels) {
    // modeLabels: 選配，傳入時用 view/upload/both 三個選項（私人分享用）
    const opts = modeLabels || PERMOPTS();
    return new Promise((resolve) => {
      const dlg = document.createElement("mdui-dialog");
      dlg.setAttribute("headline", headline);
      const bits = opts.map((o) =>
        `<mdui-button variant="${current === o[0] ? "filled" : "text"}" data-val="${o[0]}">${esc(o[1])}</mdui-button>`
      ).join("");
      dlg.innerHTML = `<p class="muted" style="margin:4px 0 8px">${esc(pick)}</p>
        <div class="perm-row" style="display:flex;gap:4px;flex-wrap:wrap">${bits}</div>
        <mdui-button slot="action" variant="text" data-no>${esc(S.cancel)}</mdui-button>
        <mdui-button slot="action" variant="filled" data-yes>${esc(S.save)}</mdui-button>`;
      document.body.appendChild(dlg);
      let val = current || opts[0][0];
      let settled = false;
      const done = (v) => {
        if (settled) return;
        settled = true;
        dlg.open = false;
        setTimeout(() => dlg.remove(), 300);
        resolve(v);
      };
      dlg.querySelectorAll("[data-val]").forEach((b) => {
        b.addEventListener("click", () => {
          val = b.getAttribute("data-val");
          dlg.querySelectorAll("[data-val]").forEach((x) => {
            x.variant = x === b ? "filled" : "text";
          });
        });
      });
      dlg.querySelector("[data-no]").addEventListener("click", () => done(null));
      dlg.querySelector("[data-yes]").addEventListener("click", () => done(val));
      dlg.addEventListener("closed", () => done(null));
      dlg.open = true;
    });
  }

  async function askNamePerm(headline, value) {
    // 先問名稱（原 askName），再問權限；任一步取消即整個取消
    const name = await askName(headline, value);
    if (!name) return null;
    const perm = await askPermOpt(headline, S.permPick, "both");
    if (!perm) return null;
    return { name, perm };
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    return res.json().catch(() => ({}));
  }

  // ---- 拖放：拖檔案進資料夾、拖檔案列換資料夾、整頁拖放上傳 ----
  function formForScope(scope) {
    const forms = Array.from(document.querySelectorAll("form[data-chunked]"))
      .filter((f) => f.offsetParent !== null);   // visible tab only
    return forms.find((f) => (scope === "public") === f.hasAttribute("data-public")) || null;
  }

  // The private drive's uploader already carries the folder being viewed, so a
  // drop on empty page space keeps that folder. `null` means "leave it as is".
  function dropContext() {
    const panel = Array.from(document.querySelectorAll("[data-tabpanel]")).find((p) => !p.hidden);
    const form = panel && panel.querySelector("form[data-chunked]");
    if (!form) return { scope: "private", form: null, folderId: null };
    if (form.hasAttribute("data-public")) return { scope: "public", form, folderId: "" };
    return { scope: "private", form, folderId: null };
  }

  function setTargetFolder(form, scope, folderId) {
    if (folderId === null) return;               // keep whatever the form says
    if (scope === "public") {
      const field = form.querySelector('[name="folder"]');
      if (field) field.value = folderId;
      return;
    }
    const sel = form.querySelector('[name="folder_id"]');
    if (sel) sel.value = folderId || "";
  }

  // Expand a drop payload into Files, walking dropped FOLDERS via
  // webkitGetAsEntry — `dataTransfer.files` is empty for a folder drop in
  // Chrome, which made folder drag-and-drop silently do nothing. Files
  // found inside directories get their relative path stamped on as
  // webkitRelativePath (provisionalUploadId uses it so same-named files
  // from different subfolders do not collide into one chunk dir).
  async function droppedFiles(dataTransfer) {
    const fallback = () => Array.from((dataTransfer && dataTransfer.files) || []);
    const items = Array.from((dataTransfer && dataTransfer.items) || []).filter((i) => i.kind === "file");
    if (!items.length || !items[0].webkitGetAsEntry) return fallback();
    const out = [];
    const entryFile = (entry) => new Promise((resolve) => {
      entry.file((f) => resolve(f), () => resolve(null));
    });
    async function walk(entry, prefix) {
      if (entry.isFile) {
        const f = await entryFile(entry);
        if (f) {
          try { Object.defineProperty(f, "webkitRelativePath", { value: prefix + entry.name }); } catch (e) { /* read-only here: name+size+mtime still apply */ }
          out.push(f);
        }
      } else if (entry.isDirectory) {
        const reader = entry.createReader();
        let batch;
        do {
          batch = await new Promise((resolve) => reader.readEntries(resolve, () => resolve([])));
          for (const child of batch) await walk(child, prefix + entry.name + "/");
        } while (batch.length);
      }
    }
    for (const item of items) {
      const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
      if (entry) await walk(entry, "");
      else if (item.getAsFile) { const f = item.getAsFile(); if (f) out.push(f); }
    }
    return out.length ? out : fallback();
  }

  async function uploadDropped(files, scope, folderId, label) {
    const form = formForScope(scope);
    if (!form) { window.toast(S.switchTab); return; }
    setTargetFolder(form, scope, folderId);
    const list = Array.from(files);
    if (!list.length) { window.toast(S.needFile); return; }
    if (list.length > 1) window.toast(fill(S.multi, { i: 1, n: list.length, name: list[0].name }));
    await enqueueUploads(form, list);
    if (label) window.toast(S.uploadedTo + label);
  }

  function adjustCountsForVisualMove(row, scope, targetFolder) {
    const from = row.getAttribute("data-from") || "";
    const to = targetFolder || "";
    if (from === to) return;
    // 資料夾列上的項目計數跟著動
    adjustFolderCount(scope, from, -1);
    adjustFolderCount(scope, to, +1);
    if (scope === "private") {
      // 私人雲端一次只顯示一個資料夾：移去别的資料夾就把列拿掉
      const panelForm = formForScope("private");
      const viewed = panelForm ? fieldValue(panelForm, "folder_id") : "";
      if ((from || "") === (viewed || "") && to !== (viewed || "")) afterRowGone(row);
      else row.setAttribute("data-from", to);
    } else {
      // 公開分頁列出所有公開檔：留下列，只更新所屬資料夾
      row.setAttribute("data-from", to);
    }
  }

  async function moveDropped(fileId, scope, folderId, label, fromFolder) {
    const url = scope === "public" ? "/api/public/move" : "/api/files/move";
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_id: fileId,
          folder_id: folderId || null,
          from_folder_id: fromFolder || null,
        }),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      // 即時更新列與資料夾計數，不 reload
      const row = document.querySelector(`mdui-list-item[data-move="${CSS.escape(fileId)}"]`);
      if (row) adjustCountsForVisualMove(row, scope, folderId);
      window.toast(label ? S.moved + label : S.movedOut);
    } catch { window.toast(S.moveFail); }
  }

  async function moveFolderDropped(folderId, parent, label, fromParent) {
    try {
      const data = await postJSON("/api/folders/move", { folder_id: folderId, parent: parent || "" });
      const row = document.querySelector(`mdui-list-item[data-movefolder="${CSS.escape(folderId)}"]`);
      if (row) {
        const form = formForScope("private");
        const viewed = form ? (fieldValue(form, "folder_id") || "") : "";
        if ((fromParent || "") === viewed && (parent || "") !== viewed) {
          const card = row.closest(".card-pad");
          afterRowGone(row);
          void card;
        } else {
          row.setAttribute("data-from", parent || "");
        }
      }
      window.toast(label ? S.moved + label : S.movedOut + (data.name ? " " + data.name : ""));
    } catch { window.toast(S.moveFolderFail); }
  }

  // ---- URL 上傳：伺服器經 proxy 抓回來當公開上傳 ----
  async function uploadFromUrl(btn) {
    const host = btn.closest(".card-pad") || btn.parentElement;
    if (!host) return;
    const urlField = host.querySelector("[data-url-input]")
      || (host.parentElement && host.parentElement.querySelector("[data-url-input]"));
    if (!urlField) return;
    const inner = urlField.querySelector ? urlField.querySelector("input") : null;
    const url = String(urlField.value != null && urlField.value !== "" ? urlField.value : inner ? inner.value : "").trim();
    if (!url) { window.toast(S.urlNeed); return; }
    const form = host.querySelector("form[data-chunked]");
    const folder = form ? fieldValue(form, "folder") : "";
    const desc = form ? fieldValue(form, "description") : "";
    btn.loading = true;
    try {
      const res = await fetch("/api/public/upload_url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, folder: folder || null, description: desc }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
      const durl = data.download_url || data.url;
      const furl = data.folder_url || data.share_url;
      const share = data.short_url || durl;
      const rows = [];
      if (share && share !== durl) {
        rows.push(linkRow(S.rowLink, share,
          `<mdui-button variant="text" data-copy="${esc(share)}">${esc(S.copy)}</mdui-button>`));
      }
      rows.push(linkRow(S.rowDirect, durl,
        `<mdui-button variant="text" data-preview="${esc(durl)}?preview=1" data-name="${esc(data.filename)}">${esc(S.preview)}</mdui-button>` +
        `<mdui-button variant="text" data-copy="${esc(durl)}">${esc(S.copy)}</mdui-button>`));
      if (furl) {
        rows.push(linkRow(S.rowFolder, furl,
          `<mdui-button variant="text" data-copy="${esc(furl)}">${esc(S.copy)}</mdui-button>`));
      }
      const out = host.querySelector("[data-upload-result]");
      if (out) out.innerHTML = resultCard(S.upDone, data.filename, "", rows);
      window.toast(S.done);
      // 就地插入列（公開資料夾頁／公開分頁），找到資料夾時伺服器回 folder_id
      insertRow(fileRowHtml({
        id: data.file_id, name: data.filename, bytes: data.size_bytes,
        ctime: Date.now() / 1000, description: data.description,
        scope: "public", folder_id: data.folder_id, short_url: data.short_url,
      }));
    } catch (err) {
      window.toast(S.urlFail + err.message);
    } finally { btn.loading = false; }
  }

  const MOVE_MIME = "application/x-caveman-move";

  function installDragDrop() {
    const root = document.querySelector("[data-droproot]");
    if (!root) return;
    const hint = root.querySelector("[data-drophint]");

    const highlight = (el, on) => {
      if (!el) return;
      el.classList.toggle("dragover", on);
      if (hint) hint.hidden = !on;
    };

    // dragging an existing file row (or a private folder row) out of a list
    root.addEventListener("dragstart", (ev) => {
      const frow = ev.target.closest ? ev.target.closest("[data-movefolder]") : null;
      if (frow) {
        const fpayload = JSON.stringify({
          kind: "movefolder",
          id: frow.getAttribute("data-movefolder"),
          scope: "private",
          from: frow.getAttribute("data-from") || "",
          name: (frow.querySelector(".fname") || {}).textContent || "",
        });
        ev.dataTransfer.setData(MOVE_MIME, fpayload);
        ev.dataTransfer.setData("text/plain", frow.getAttribute("data-droplabel") || "");
        ev.dataTransfer.effectAllowed = "move";
        frow.classList.add("dragging");
        return;
      }
      const row = ev.target.closest ? ev.target.closest("[data-move]") : null;
      if (!row) return;
      const payload = JSON.stringify({
        kind: "move",
        id: row.getAttribute("data-move"),
        scope: row.getAttribute("data-scope"),
        from: row.getAttribute("data-from") || "",
        name: row.getAttribute("data-name"),
      });
      ev.dataTransfer.setData(MOVE_MIME, payload);
      ev.dataTransfer.setData("text/plain", row.getAttribute("data-name") || "");
      ev.dataTransfer.effectAllowed = "move";
      row.classList.add("dragging");
    });
    root.addEventListener("dragend", (ev) => {
      const row = ev.target.closest ? ev.target.closest("[data-move], [data-movefolder]") : null;
      if (row) row.classList.remove("dragging");
      root.querySelectorAll(".dragover").forEach((el) => el.classList.remove("dragover"));
      if (hint) hint.hidden = true;
    });

    root.addEventListener("dragover", (ev) => {
      if (!hasFiles(ev)) return;
      ev.preventDefault();
      const target = ev.target.closest ? ev.target.closest("[data-dropscope]") : null;
      ev.dataTransfer.dropEffect = "copy";
      root.querySelectorAll(".dragover").forEach((el) => el.classList.remove("dragover"));
      highlight(target, true);
      if (hint) hint.textContent = target ? dropLabel(target) : S.dropUpload;
    });

    root.addEventListener("dragleave", (ev) => {
      const target = ev.target.closest ? ev.target.closest("[data-dropscope]") : null;
      if (target && !target.contains(ev.relatedTarget)) highlight(target, false);
    });

    root.addEventListener("drop", async (ev) => {
      if (!hasFiles(ev)) return;
      ev.preventDefault();
      const target = ev.target.closest ? ev.target.closest("[data-dropscope]") : null;
      root.querySelectorAll(".dragover").forEach((el) => el.classList.remove("dragover"));
      if (hint) hint.hidden = true;
      const move = readMove(ev);
      const files = await droppedFiles(ev.dataTransfer);
      if (target) {
        const scope = scopeOf(target) || (target.getAttribute("data-dropscope") || "private");
        const folderId = target.getAttribute("data-dropfolder") || "";
        const label = target.getAttribute("data-droplabel") || "";
        if (move && move.kind === "movefolder" && !files.length) {
          if (scope !== "private") { window.toast(S.noCross); return; }
          if (folderId === move.id) return;
          return moveFolderDropped(move.id, folderId, label, move.from);
        }
        if (move && !files.length) {
          if ((move.scope || scope) !== scope) { window.toast(S.noCross); return; }
          return moveDropped(move.id, scope, folderId, label, move.from);
        }
        return uploadDropped(files, scope, folderId, label);
      }
      // dropped on empty page space: the uploader that is on screen, into the
      // folder the drive is currently showing
      const ctx = dropContext();
      return uploadDropped(files, ctx.scope, ctx.folderId, "");
    });

    function hasFiles(ev) {
      const types = ev.dataTransfer && ev.dataTransfer.types;
      if (!types) return false;
      return Array.from(types).includes("Files") || hasMove(ev);
    }
    function hasMove(ev) {
      return ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes(MOVE_MIME);
    }
    function readMove(ev) {
      const raw = ev.dataTransfer.getData(MOVE_MIME);
      if (!raw) return null;
      try { return JSON.parse(raw); } catch { return null; }
    }
    function scopeOf(el) {
      const s = el.getAttribute("data-dropscope");
      return s === "public" || s === "private" ? s : null;
    }
    function dropLabel(el) {
      const label = el.getAttribute("data-droplabel");
      const folder = el.getAttribute("data-dropfolder");
      return label ? fill(S.dropInto, { name: label }) : folder ? S.dropFolder : S.dropUpload;
    }
  }

  ready(() => {
    const drawer = document.getElementById("nav-drawer");
    const toggle = document.getElementById("nav-toggle");
    if (toggle && drawer) toggle.addEventListener("click", () => { drawer.open = !drawer.open; });

    installDragDrop();

    // ---- Drive lazy list: /api/drive/list paging + search + server sort ----
    const drivePagers = new Map();
    function pagerFor(list) {
      if (!drivePagers.has(list)) {
        drivePagers.set(list, {
          scope: list.getAttribute("data-scope") || "private",
          folder: list.getAttribute("data-folder") || "",
          offset: parseInt(list.getAttribute("data-offset") || "0", 10) || 0,
          q: list.getAttribute("data-q") || "",
          sortBy: list.getAttribute("data-sort-by") || "time",
          sortDir: list.getAttribute("data-sort-dir") || "desc",
          loading: false,
        });
      }
      return drivePagers.get(list);
    }
    function pagerSentinel(list) {
      const card = list.closest(".card-pad");
      return card ? card.querySelector("[data-list-sentinel]") : null;
    }
    function pagerWireSentinel(list) {
      const s = pagerSentinel(list);
      if (!s) return;
      const btn = s.querySelector("[data-list-more]");
      if (btn && !btn.dataset.bound) {
        btn.dataset.bound = "1";
        btn.addEventListener("click", () => pagerLoad(list, {}));
      }
      if (s.__observer) return;
      if (typeof IntersectionObserver !== "undefined") {
        s.__observer = new IntersectionObserver((entries) => {
          if (entries.some((e) => e.isIntersecting)) pagerLoad(list, {});
        }, { rootMargin: "600px" });
        s.__observer.observe(s);
      }
    }
    async function pagerLoad(list, opts) {
      const st = pagerFor(list);
      if (st.loading) return;
      const reset = !!(opts && opts.reset);
      if (opts && opts.reset) {
        st.offset = 0;
        if (opts.q !== undefined) st.q = opts.q;
        if (opts.sortBy !== undefined) st.sortBy = opts.sortBy;
        if (opts.sortDir !== undefined) st.sortDir = opts.sortDir;
      }
      st.loading = true;
      try {
        const params = new URLSearchParams({
          scope: st.scope, folder: st.folder, offset: String(st.offset),
          q: st.q, sort_by: st.sortBy, sort_dir: st.sortDir, limit: "60",
        });
        const res = await fetch("/api/drive/list?" + params.toString());
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        if (reset) {
          list.querySelectorAll("mdui-list-item:not(.frow)").forEach((r) => r.remove());
          list.querySelectorAll("mdui-list-item.frow").forEach((r) => {
            const nm = r.getAttribute("data-sort-name") || "";
            r.hidden = !!st.q && !nm.includes(st.q.toLowerCase());
          });
        }
        if (data.html) list.insertAdjacentHTML("beforeend", data.html);
        st.offset = data.next_offset;
        list.setAttribute("data-offset", String(st.offset));
        list.setAttribute("data-q", st.q);
        list.setAttribute("data-sort-by", st.sortBy);
        list.setAttribute("data-sort-dir", st.sortDir);
        const card = list.closest(".card-pad");
        let empty = card && card.querySelector("[data-drive-empty]");
        const visibleFolders = Array.from(list.querySelectorAll("mdui-list-item.frow")).some((r) => !r.hidden);
        if (reset && !data.total && !visibleFolders) {
          if (!empty) {
            const holder = document.createElement("div");
            holder.innerHTML = emptyStateHtml(true);
            empty = holder.firstElementChild;
            empty.setAttribute("data-drive-empty", "");
            list.insertAdjacentElement("afterend", empty);
          }
          empty.hidden = false;
        } else if (empty) {
          empty.hidden = true;
        }
        if (!data.has_more) {
          const s = pagerSentinel(list);
          if (s) s.remove();
        } else {
          pagerWireSentinel(list);
        }
      } catch (e) {
        window.toast(S.fail + e.message);
      } finally {
        st.loading = false;
      }
    }
    window.__drivePagerReset = (list, o) => pagerLoad(list, Object.assign({ reset: true }, o || {}));

    document.querySelectorAll("[data-drive-list]").forEach((list) => {
      pagerFor(list);
      pagerWireSentinel(list);
    });
    document.querySelectorAll("[data-drive-search]").forEach((input) => {
      let timer = null;
      const onInput = () => {
        const card = input.closest(".card-pad");
        const list = card && card.querySelector("[data-drive-list]");
        if (!list) return;
        const inner = input.querySelector ? input.querySelector("input") : null;
        const v = String(input.value != null && input.value !== "" ? input.value : inner ? inner.value : "").trim();
        clearTimeout(timer);
        timer = setTimeout(() => pagerLoad(list, { reset: true, q: v }), 250);
      };
      input.addEventListener("input", onInput);
      input.addEventListener("change", onInput);
    });

    // Grid / list view toggle (persisted)
    function applyViewMode(mode) {
      document.querySelectorAll("[data-drive-list]").forEach((list) => {
        list.classList.toggle("view-grid", mode === "grid");
        list.classList.toggle("view-list", mode !== "grid");
      });
      document.querySelectorAll("[data-view-mode]").forEach((b) => {
        b.style.opacity = b.getAttribute("data-view-mode") === mode ? "1" : ".45";
      });
    }
    let storedView = "list";
    try { storedView = localStorage.getItem("caveman-view-mode") || "list"; } catch (e) { /* private mode */ }
    applyViewMode(storedView === "grid" ? "grid" : "list");
    document.querySelectorAll("[data-view-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-view-mode");
        try { localStorage.setItem("caveman-view-mode", mode); } catch (e) { /* ignore */ }
        applyViewMode(mode);
      });
    });

    // Double-click: file row -> preview PAGE, folder row -> open folder.
    // Single click on a row just selects it (Drive-style).
    document.addEventListener("dblclick", (ev) => {
      if (!ev.target.closest) return;
      if (ev.target.closest("mdui-button, mdui-button-icon, input, textarea")) return;
      const frow = ev.target.closest("mdui-list-item.frow");
      if (frow) {
        const open = frow.getAttribute("data-open");
        const link = frow.querySelector("a.fname");
        const href = open || (link && link.getAttribute("href"));
        if (href) window.location.href = href;
        return;
      }
      if (ev.target.closest("a")) return;
      const row = ev.target.closest("[data-preview-page]");
      if (row) window.location.href = row.getAttribute("data-preview-page");
    });
    document.addEventListener("click", (ev) => {
      if (!ev.target.closest) return;
      if (ev.target.closest("mdui-button, mdui-button-icon, a, input, textarea")) return;
      const row = ev.target.closest("mdui-list-item");
      if (!row) {
        document.querySelectorAll("mdui-list-item.selected").forEach((r) => r.classList.remove("selected"));
        return;
      }
      const list = row.closest("mdui-list");
      if (list) list.querySelectorAll("mdui-list-item.selected").forEach((r) => { if (r !== row) r.classList.remove("selected"); });
      row.classList.toggle("selected");
    });

    // Trash actions + cancel-all-queued (delegated; rows are server-rendered)
    document.addEventListener("click", async (ev) => {
      const hit = (sel) => (ev.target && ev.target.closest ? ev.target.closest(sel) : null);
      const emptyUp = hit("[data-empty-upload]");
      if (emptyUp) {
        const kind = emptyUp.getAttribute("data-empty-upload");
        const forms = Array.from(document.querySelectorAll("form[data-chunked]"))
          .filter((f) => f.offsetParent !== null);
        const form = forms.find((f) => !f.hasAttribute("data-public")) || forms[0];
        const input = form && form.querySelector(kind === "dir" ? 'input[name="dir_files"]' : 'input[name="file"]');
        if (input) input.click();
        return;
      }
      const cancelAll = hit("[data-tp-cancel]");
      if (cancelAll) {
        const form = cancelAll.closest("form[data-chunked]");
        const qq = form && form.__uploadQueue;
        if (qq) qq.items.forEach((it) => it.doCancel && it.doCancel());
        return;
      }
      const restore = hit("[data-trash-restore]");
      if (restore) {
        try {
          await postJSON("/api/trash/restore", {
            file_id: restore.getAttribute("data-file") || "",
            folder_id: restore.getAttribute("data-folder") || "",
          });
          window.toast(S.restored);
          window.location.reload();
        } catch { window.toast(S.trashFail); }
        return;
      }
      const purge = hit("[data-trash-purge]");
      if (purge) {
        const row = purge.closest("mdui-list-item");
        const name = row && row.querySelector(".fname") ? row.querySelector(".fname").textContent : "";
        if (!window.confirm(purgeConfirm(name))) return;
        try {
          await postJSON("/api/trash/purge", {
            file_id: purge.getAttribute("data-file") || "",
            folder_id: purge.getAttribute("data-folder") || "",
          });
          window.toast(S.purged);
          window.location.reload();
        } catch { window.toast(S.trashFail); }
        return;
      }
      const emptyBtn = hit("[data-trash-empty]");
      if (emptyBtn) {
        if (!window.confirm(CONFIRM.emptyTrash[key])) return;
        try {
          await postJSON("/api/trash/empty", {});
          window.toast(S.trashEmptied);
          window.location.reload();
        } catch { window.toast(S.trashFail); }
      }
    });

    const themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) themeBtn.addEventListener("click", () => {
      const root = document.documentElement;
      const cur = root.classList.contains("mdui-theme-dark") ? "dark"
        : root.classList.contains("mdui-theme-light") ? "light" : "auto";
      const next = cur === "dark" ? "light" : cur === "light" ? "auto" : "dark";
      const names = { dark: S.dark, light: S.light, auto: S.auto };
      root.classList.remove("mdui-theme-auto", "mdui-theme-light", "mdui-theme-dark");
      root.classList.add("mdui-theme-" + next);
      window.toast(S.theme + names[next]);
    });

    // 上傳 / 建資料夾頁籤（只看同一層的 panel，避免蓋掉巢狀頁籤）
    document.querySelectorAll("[data-tabs]").forEach((tabs) => {
      const root = tabs.parentElement;
      if (!root) return;
      const panels = Array.from(root.children).filter((el) => el.hasAttribute("data-tabpanel"));
      const show = (v) => {
        try { tabs.value = v; } catch {}
        panels.forEach((p) => { p.hidden = p.getAttribute("data-tabpanel") !== v; });
      };
      tabs.querySelectorAll("mdui-tab").forEach((t) =>
        t.addEventListener("click", () => show(t.getAttribute("value"))));
      show(tabs.getAttribute("value") || (tabs.querySelector("mdui-tab") || {}).getAttribute?.("value"));
    });

    // 上傳表單：data-dirpick 時走整個資料夾的 input（webkitdirectory）
    document.querySelectorAll("form[data-chunked]").forEach((form) => {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        // Upload whichever picker actually has files (the change handler
        // clears the other input, so a stale folder pick cannot win over a
        // fresh file pick). The dirpick flag alone is not reliable: it
        // survives a cancelled picker.
        const dIn = form.querySelector('input[name="dir_files"]');
        const fIn = form.querySelector('input[name="file"]');
        let files = [];
        if (dIn && dIn.files && dIn.files.length) files = Array.from(dIn.files);
        else if (fIn && fIn.files && fIn.files.length) files = Array.from(fIn.files);
        delete form.dataset.dirpick;
        if (!files.length) { window.toast(S.needFile); return; }
        if (files.length > 1) window.toast(fill(S.multi, { i: 1, n: files.length, name: files[0].name }));
        await enqueueUploads(form, files);
      });
    });

    // 雲端工具列與公開表單：選整個資料夾（dir input）→ 打開挑選器
    document.querySelectorAll("[data-dir-pick], [data-drive-dir]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const form = btn.closest("form[data-chunked]")
          || (btn.closest("[data-tabpanel]") || document).querySelector("form[data-chunked]:not([data-public])")
          || document.querySelector("form.drive-upload");
        if (!form) return;
        const dirIn = form.querySelector('input[name="dir_files"]');
        if (!dirIn) return;
        form.dataset.dirpick = "1";
        dirIn.click();
      });
    });
    // 挑完檔直接送出表單（含 dir picker、取消時不送）
    document.querySelectorAll("form[data-chunked] input[type=file]").forEach((input) => {
      input.addEventListener("change", () => {
        if (input.files && input.files.length && input.form) {
          const other = input.form.querySelector(input.name === "dir_files" ? 'input[name="file"]' : 'input[name="dir_files"]');
          if (other) other.value = "";
          input.form.requestSubmit();
        }
      });
    });

    // 雲端工具列：上傳（隱藏的 input 打開選擇器）
    document.querySelectorAll("[data-drive-upload]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const panel = btn.closest("[data-tabpanel]") || document;
        const input = panel.querySelector('form[data-chunked]:not([data-public]) input[name="file"]')
          || document.querySelector('form[data-chunked]:not([data-public]) input[name="file"]');
        if (input) input.click();
      });
    });

    // 雲端工具列：新增資料夾 → 就地插入列，不 reload
    document.querySelectorAll("[data-new-folder]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const got = await askNamePerm(S.newFolder, "");
        if (!got) return;
        try {
          const parent = btn.getAttribute("data-parent") || "";
          const data = await postJSON("/api/folders", { name: got.name, perm: got.perm, parent });
          insertRow(folderRowHtml(data.folder_id, data.name || got.name, 0, Date.now() / 1000, false, parent));
          window.toast(S.mkdirOk);
        } catch { window.toast(S.mkdirFail); }
      });
    });

    // 公開「建立資料夾」：建好直接開資料夾頁
    document.querySelectorAll("[data-create-folder]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.loading = true;
        try {
          const host = btn.closest(".card-pad") || btn.parentElement;
          const name = host ? fieldValue(host, "mkdir-name") : "";
          // 建立即問權限（readonly / upload / both）；資料夾會綁到這個瀏覽器
          const perm = await askPermOpt(name || S.newFolder, S.permPick, "both");
          if (!perm) { btn.loading = false; return; }
          const res = await fetch("/api/public/folder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, perm }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || "x");
          window.location.href = data.folder_url;   // 開啟資料夾頁（不留在原頁）
        } catch { window.toast(S.folderFail); }
        finally { btn.loading = false; }
      });
    });

    // 從網址上傳
    document.querySelectorAll("[data-url-upload]").forEach((btn) => {
      btn.addEventListener("click", () => uploadFromUrl(btn));
    });

    // 全域委派：複製 / 預覽 / 打包 zip / 開資料夾 / 改名 / 分享 / 刪除
    // （列是動態插入的，統一委派才不會漏）
    document.addEventListener("click", async (ev) => {
      const hit = (sel) => ev.target && ev.target.closest ? ev.target.closest(sel) : null;
      const cp = hit("[data-copy]");
      if (cp) { copyText(cp.getAttribute("data-copy")); return; }
      const pv = hit("[data-preview]");
      if (pv) { preview(pv.getAttribute("data-preview"), pv.getAttribute("data-name") || ""); return; }
      const zip = hit("[data-zip]");
      if (zip) { window.location.href = zip.getAttribute("data-zip"); return; }
      // Only the open BUTTON navigates on single click; the folder row itself
      // carries data-open too (double-click opens, single click selects).
      const opener = hit("mdui-button-icon[data-open]");
      if (opener) { ev.preventDefault(); ev.stopPropagation(); window.location.href = opener.getAttribute("data-open"); return; }

      // 改名：資料夾
      const rn = hit("[data-rename]");
      if (rn) {
        ev.preventDefault(); ev.stopPropagation();
        const id = rn.getAttribute("data-rename");
        const isPublic = rn.getAttribute("data-public") === "1";
        const name = await askName(S.rename, rn.getAttribute("data-name") || "");
        if (!name) return;
        try {
          await postJSON(isPublic ? "/api/public/folder/rename" : "/api/folders/rename",
            { folder_id: id, name });
          const row = rn.closest("mdui-list-item.frow");
          if (row) {
            row.setAttribute("data-name", name);
            row.setAttribute("data-droplabel", name);
            row.setAttribute("data-sort-name", String(name).toLowerCase());
            const fname = row.querySelector("a.fname, .fname");
            if (fname) fname.textContent = name;
            const dl = row.querySelector("[data-name]");
            if (dl) dl.setAttribute("data-name", name);
          }
          window.toast(S.renameOk);
        } catch { window.toast(S.renameFail); }
        return;
      }

      // 改名：檔案
      const rn2 = hit("[data-rename-file]");
      if (rn2) {
        ev.preventDefault(); ev.stopPropagation();
        const name2 = await askName(S.rename, rn2.getAttribute("data-name") || "");
        if (!name2) return;
        try {
          await postJSON(rn2.getAttribute("data-public") === "1"
            ? "/api/public/file/rename" : "/api/files/rename",
            { file_id: rn2.getAttribute("data-rename-file"), name: name2,
              folder_id: rn2.getAttribute("data-in-folder") || null });
          const row = rn2.closest("mdui-list-item");
          if (row) {
            row.setAttribute("data-name", name2);
            row.setAttribute("data-sort-name", String(name2).toLowerCase());
            const fname = row.querySelector(".fname");
            if (fname) fname.textContent = name2;
            row.querySelectorAll("[data-name]").forEach((b) => b.setAttribute("data-name", name2));
          }
          window.toast(S.renameOk);
        } catch { window.toast(S.renameFail); }
        return;
      }

      // 分享：先選連結權限（view / upload / both）再建立
      const sc = hit("[data-share-create]");
      if (sc) {
        const mode = await askPermOpt(S.shareMode, S.sharePick, sc.getAttribute("data-mode") || "view",
          [["view", S.shareView || S.permReadonly], ["upload", S.permUpload], ["both", S.permBoth]]);
        if (!mode) return;
        try {
          const res = await fetch(`/api/folders/${sc.getAttribute("data-share-create")}/share`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode }),
          });
          if (!res.ok) throw new Error("HTTP " + res.status);
          const data = await res.json().catch(() => ({}));
          copyText(data.url || "");
          window.toast(S.shareOk);
          if (data.url) showQR(data.url, S.qrTitle);   // 分享連結同時顯示 QR
        } catch { window.toast(S.mkdirFail); }
        return;
      }

      // 分享按鈕：按下才展開分享／權限清單（擁有者）
      const pt = hit("[data-perm-toggle]");
      if (pt) {
        ev.preventDefault(); ev.stopPropagation();
        const list = document.querySelector("[data-share-list]");
        if (list) {
          list.hidden = !list.hidden;
          if (!list.hidden) {
            // 第一次展開時才畫 QR（qrcode 前端產生，不需伺服器）
            document.querySelectorAll("[data-qr]").forEach((img) => {
              if (!img.getAttribute("src")) img.src = qrSrc(img.getAttribute("data-qr"));
            });
          }
        }
        return;
      }

      // 資料夾擁有者：切換非擁有者的權限（資料夾頁上的管理列）
      const ps = hit("[data-perm-set]");
      if (ps) {
        const perm = ps.getAttribute("data-perm-set");
        try {
          await postJSON("/api/public/folder/perm",
            { folder_id: ps.getAttribute("data-folder"), perm });
          const row = document.querySelector("[data-perm-row]");
          if (row) {
            row.querySelectorAll("[data-perm-set]").forEach((x) => {
              x.variant = x === ps ? "filled" : "text";
            });
            setTimeout(() => {
              const list = document.querySelector("[data-share-list]");
              if (list) list.hidden = true;   // 收合整個分享清單
            }, 800);
          }
          const note = document.querySelector("[data-perm-note]");
          if (note) note.textContent = (note.getAttribute("data-prefix") || "") + ps.textContent.trim();
          window.toast(S.permOk);
        } catch { window.toast(S.mkdirFail); }
        return;
      }
      const un = hit("[data-unshare]");
      if (un) {
        if (!window.confirm(CONFIRM.unshare[key])) return;
        try {
          const res = await fetch("/api/share/revoke", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ token: un.getAttribute("data-unshare") }),
          });
          if (!res.ok) throw new Error("HTTP " + res.status);
          window.toast(S.unshareOk);
          window.location.reload();
        } catch { window.toast(S.unshareFail); }
        return;
      }

      // 刪除資料夾（私有／公開）
      const ddir = hit("[data-delete-dir], [data-delpubdir]");
      if (ddir) {
        ev.preventDefault(); ev.stopPropagation();
        const name = ddir.getAttribute("data-name") || "";
        const count = ddir.getAttribute("data-count") || "0";
        const isPub = ddir.hasAttribute("data-delpubdir");
        if (!window.confirm(isPub ? pubFolderConfirm(name, count) : folderTrashConfirm(name, count))) return;
        try {
          const res = await fetch(ddir.getAttribute(isPub ? "data-delpubdir" : "data-delete-dir"), { method: "POST" });
          if (!res.ok) throw new Error("HTTP " + res.status);
          const row = ddir.closest("mdui-list-item.frow");
          if (row) {
            const card = row.closest(".card-pad");
            const list = row.closest("mdui-list.file-list");
            row.remove();
            updateHeadCount(card, -1);
            if (list && !list.children.length) {
              list.remove();
              const mark = document.createElement("div");
              mark.innerHTML = emptyStateHtml(true);
              card.appendChild(mark.firstElementChild);
            }
          }
          window.toast(isPub ? S.deleted : S.trashed);
        } catch { window.toast(S.deleteFail); }
        return;
      }

      // 刪除檔案
      const del = hit("[data-delete]");
      if (del) {
        const name = del.getAttribute("data-name") || "";
        const delRow = del.closest("mdui-list-item");
        const delScope = delRow ? (delRow.getAttribute("data-scope") || "private") : "private";
        const delUrl0 = del.getAttribute("data-delete") || "";
        const isTrashable = delScope === "private" && delUrl0.startsWith("/del/");
        if (!window.confirm(isTrashable ? fileTrashConfirm(name) : fileConfirm(name))) return;
        if (del.hasAttribute("data-delete-post")) {
          try {
            const res = await fetch(del.getAttribute("data-delete"), { method: "POST" });
            if (!res.ok) throw new Error("HTTP " + res.status);
            const row = del.closest("mdui-list-item");
            if (row) {
              const scope = row.getAttribute("data-scope") || "private";
              const from = row.getAttribute("data-from") || "";
              afterRowGone(row);
              if (from) adjustFolderCount(scope, from, -1);
            }
            window.toast(isTrashable ? S.trashed : S.deleted);
          } catch { window.toast(S.deleteFail); }
          return;
        }
        window.location.href = del.getAttribute("data-delete");
        return;
      }

      // 並行下載
      const mtb = hit("[data-mt-download]");
      if (mtb) { mtDownload(mtb); return; }

      // 點資料夾列本身（不是鈕）→ 開資料夾
      const frow = hit("mdui-list-item.frow");
      if (frow && !ev.target.closest("mdui-button, mdui-button-icon, a, input")) {
        const link = frow.querySelector("a.fname");
        if (link) window.location.href = link.getAttribute("href");
      }
    });

    // 程式碼區塊複製鈕
    document.querySelectorAll("pre.curl, .mdui-prose pre").forEach((pre) => {
      if (pre.parentElement && pre.parentElement.classList.contains("codeblock")) return;
      const wrap = document.createElement("div");
      wrap.className = "codeblock";
      pre.replaceWith(wrap);
      wrap.appendChild(pre);
      const btn = document.createElement("mdui-button-icon");
      btn.setAttribute("icon", "content_copy");
      btn.setAttribute("title", "複製");
      btn.className = "copybtn";
      btn.addEventListener("click", () => copyText(pre.innerText, "已複製"));
      wrap.appendChild(btn);
    });

    // 檔案排序：時間 / 大小 / 名稱。資料夾（.frow）永遠排最前面。
    document.querySelectorAll("[data-sortbar]").forEach((bar) => {
      const host = bar.closest(".card-pad") || bar.parentElement;
      const list = host ? host.querySelector("mdui-list") : null;
      if (!list) return;
      const btns = bar.querySelectorAll("[data-sort-by]");
      const dirBtn = bar.querySelector("[data-sort-dir]");
      const cmp = (a, b) => {
        const by = bar.getAttribute("data-by") || "time";
        if (by === "name") {
          const x = a.getAttribute("data-sort-name") || "", y = b.getAttribute("data-sort-name") || "";
          return x < y ? -1 : x > y ? 1 : 0;
        }
        return parseFloat(a.getAttribute("data-sort-" + by) || "0") - parseFloat(b.getAttribute("data-sort-" + by) || "0");
      };
      const isPagerList = list.hasAttribute("data-drive-list");
      const apply = () => {
        const by = bar.getAttribute("data-by") || "time";
        const desc = (bar.getAttribute("data-dir") || "desc") === "desc";
        if (isPagerList) {
          // Server-side: files come from /api/drive/list in this order;
          // only the (few, always-rendered) folder rows sort locally.
          const foldersOnly = Array.from(list.querySelectorAll("mdui-list-item.frow"));
          const wrap = desc ? -1 : 1;
          foldersOnly.sort((a, b) => wrap * cmp(a, b));
          const firstFile = list.querySelector("mdui-list-item:not(.frow)");
          foldersOnly.forEach((el) => {
            if (firstFile) list.insertBefore(el, firstFile); else list.appendChild(el);
          });
          btns.forEach((b) => b.setAttribute("variant", b.getAttribute("data-sort-by") === by ? "filled" : "text"));
          if (dirBtn) dirBtn.setAttribute("icon", desc ? "arrow_downward" : "arrow_upward");
          return;
        }
        const items = Array.from(list.querySelectorAll("mdui-list-item"));
        const folders = items.filter((el) => el.classList.contains("frow"));
        const files = items.filter((el) => !el.classList.contains("frow"));
        const wrap = desc ? -1 : 1;
        folders.sort((a, b) => wrap * cmp(a, b));
        files.sort((a, b) => wrap * cmp(a, b));
        folders.forEach((el) => list.appendChild(el));
        files.forEach((el) => list.appendChild(el));
        btns.forEach((b) => b.setAttribute("variant", b.getAttribute("data-sort-by") === by ? "filled" : "text"));
        if (dirBtn) dirBtn.setAttribute("icon", desc ? "arrow_downward" : "arrow_upward");
      };
      btns.forEach((b) => b.addEventListener("click", () => {
        bar.setAttribute("data-by", b.getAttribute("data-sort-by"));
        apply();
        if (isPagerList && window.__drivePagerReset) {
          window.__drivePagerReset(list, {
            sortBy: b.getAttribute("data-sort-by"),
            sortDir: bar.getAttribute("data-dir") || "desc",
          });
        }
      }));
      if (dirBtn) dirBtn.addEventListener("click", () => {
        bar.setAttribute("data-dir", (bar.getAttribute("data-dir") || "desc") === "desc" ? "asc" : "desc");
        apply();
        if (isPagerList && window.__drivePagerReset) {
          window.__drivePagerReset(list, {
            sortBy: bar.getAttribute("data-by") || "time",
            sortDir: bar.getAttribute("data-dir"),
          });
        }
      });
      apply();
    });
  });
})();
