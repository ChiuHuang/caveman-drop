// Hash worker: streams a File in 1 MiB slices and reports the whole-file
// sha256 plus one sha256 per upload chunk, without ever touching the main
// thread. On iPhones the page froze (and Safari eventually killed/reloaded
// the tab) while the pure-JS hasher saturated the UI thread; in a worker
// the progress bar keeps painting and input stays responsive.
//
// Protocol (app.js hashFileStreamingWorker):
//   in : {type:"hash", file:<Blob>, chunkSize:<bytes>}
//        {type:"pause"} / {type:"resume"}
//   out: {type:"progress", frac:0..1}
//        {type:"result", sha256, chunkHashes:[...]}
//        {type:"error", message}
importScripts("sha256.js");

let paused = false;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

self.onmessage = async (ev) => {
  const msg = ev.data || {};
  if (msg.type === "pause") { paused = true; return; }
  if (msg.type === "resume") { paused = false; return; }
  if (msg.type !== "hash") return;
  const file = msg.file;
  const CHUNK = msg.chunkSize || 4 * 1024 * 1024;
  const SLICE = 1024 * 1024;
  try {
    const whole = makeSha256(), chunkH = makeSha256();
    const chunkHashes = [];
    let pos = 0, nextChunkEnd = Math.min(CHUNK, file.size);
    while (pos < file.size) {
      while (paused) await sleep(50);
      const end = Math.min(pos + SLICE, file.size);
      const data = new Uint8Array(await file.slice(pos, end).arrayBuffer());
      whole.update(data);
      chunkH.update(data);
      pos = end;
      if (pos >= nextChunkEnd) {
        chunkHashes.push(chunkH.digestHex());
        nextChunkEnd = Math.min(pos + CHUNK, file.size);
      }
      self.postMessage({ type: "progress", frac: file.size ? pos / file.size : 1 });
      await sleep(0);
    }
    if (!chunkHashes.length) chunkHashes.push(chunkH.digestHex());
    self.postMessage({ type: "result", sha256: whole.digestHex(), chunkHashes });
  } catch (e) {
    self.postMessage({ type: "error", message: String((e && e.message) || e) });
  }
};
