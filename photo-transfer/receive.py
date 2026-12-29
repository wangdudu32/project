#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["Pillow>=10.4"]
# ///
"""WSL2 / Linux. Run: python3 receive.py
Built by src/build.py. Assets and server code below are self-contained.
If copied elsewhere, install Pillow or use uv run --script receive.py.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    # Use the local project interpreter if available. Never download at startup.
    bundled = HERE / ".venv"
    py = bundled / "bin/python"
    if os.access(py, os.X_OK) and Path(sys.prefix).resolve() != bundled.resolve():
        os.execv(str(py), [str(py), "-B", "-u", str(Path(__file__).resolve()), *sys.argv[1:]])


RELAY = r"""// Temporary Windows-side TCP forwarder for WSL2. No firewall/registry changes.
// Windows Node receives this file from launch.py and exits when its input pipe closes.
"use strict";
const os = require("node:os");
const net = require("node:net");
const http = require("node:http");
const args = process.argv.slice(1);
const interfaces = [];
for (const [name, addresses] of Object.entries(os.networkInterfaces())) {
  for (const a of addresses) {
    if (!a.internal && net.isIPv4(a.address) && a.cidr &&
        !/vEthernet|loopback|VMware|VirtualBox|Tailscale|WSL|Hyper-V|Docker/i.test(name)) {
      interfaces.push({address: a.cidr, wifi: /Wi-Fi|WLAN|无线/i.test(name)});
    }
  }
}
if (args[0] === "list") {
  console.log(JSON.stringify(interfaces));
} else {
  const [cidr, portText, targetText] = args;
  const port = Number(portText), target = Number(targetText);
  const [ip, prefix] = cidr.split("/");
  if (!interfaces.some(it => it.address === cidr)) throw Error("Address unavailable");
  const allowed = new net.BlockList();
  const mask = (0xffffffff << (32 - Number(prefix))) >>> 0;
  const addr = ip.split(".").reduce((n, octet) => (n << 8) | Number(octet), 0);
  const network = [24, 16, 8, 0].map(b => ((addr & mask) >>> b) & 255).join(".");
  allowed.addSubnet(network, Number(prefix), "ipv4");
  const clients = new Set();
  let warned = false;
  const server = net.createServer(client => {
    if (!allowed.check(client.remoteAddress, "ipv4")) {
      if (!warned) console.error("Phone port: rejected connection from outside the selected LAN subnet.");
      warned = true;
      return client.destroy();
    }
    if (clients.size >= 8) return client.destroy();
    clients.add(client);
    const local = net.connect({host: "127.0.0.1", port: target});
    const close = () => { clients.delete(client); client.destroy(); local.destroy(); };
    for (const stream of [client, local]) {
      stream.setTimeout(50000, close);
      stream.on("error", close);
    }
    client.on("close", close);
    local.on("close", hadError => { if (hadError) close(); else client.end(); });
    client.pipe(local).pipe(client);
  });
  server.on("error", err => { console.log("ERROR " + err.code); process.exit(1); });
  process.stdin.on("end", () => process.exit(0));
  process.stdin.on("error", () => process.exit(0));
  process.stdin.resume();
  // First verify the WSL listener. Then exercise the actual Windows LAN endpoint,
  // including the relay. This does not replace a probe from the phone.
  function probe(lan, attempt) {
    let done = false;
    function retry() {
      if (done) return;
      done = true;
      if (attempt >= (lan ? 2 : 7)) {
        console.log(lan ? "ERROR LAN" : "ERROR LOOPBACK");
        process.exit(1);
      }
      setTimeout(() => probe(lan, attempt + 1), 360);
    }
    const req = http.get({host:lan ? ip : "127.0.0.1", port:lan ? port : target,
                          path:"/health", agent:false, headers:{Host:ip + ":" + port}}, res => {
      let body = "";
      res.on("data", data => { body += data; if (body.length > 512) req.destroy(); });
      res.on("error", retry);
      res.on("end", () => {
        if (done) return;
        let reply;
        try { reply = JSON.parse(body); } catch { return retry(); }
        if (res.statusCode !== 200 || reply?.service !== "photo-transfer" || reply.page !== "phone") return retry();
        done = true;
        if (!lan) server.listen(port, ip, () => probe(true, 0));
        else console.log("READY");
      });
    });
    req.setTimeout(1000, () => req.destroy());
    req.on("error", retry);
  }
  probe(false, 0);
}
"""
WEB = {
'common.js': r""""use strict";
const $ = id => document.getElementById(id);
const paths = {
  camera:"M8 5l1.4-2h5.2L16 5h4a2 2 0 012 2v12a2 2 0 01-2 2H4a2 2 0 01-2-2V7a2 2 0 012-2z M16.5 13a4.5 4.5 0 11-9 0 4.5 4.5 0 019 0",
  image:"M4 3h16a1 1 0 011 1v16a1 1 0 01-1 1H4a1 1 0 01-1-1V4a1 1 0 011-1z M3 17l5-5 4 4 4-6 5 6 M10 8a1.5 1.5 0 11-3 0 1.5 1.5 0 013 0",
  rotate:"M20 10a8 8 0 10-2 8 M20 4v6h-6",
  off:"M12 2v10 M6 5a9 9 0 1012 0",
  phone:"M7 2h10a2 2 0 012 2v16a2 2 0 01-2 2H7a2 2 0 01-2-2V4a2 2 0 012-2 M10 18h4",
  wifi:"M2 8a16 16 0 0120 0 M5 12a11 11 0 0114 0 M8.5 16a5.5 5.5 0 017 0 M12 20h.1",
  delete:"M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7m4-7v7",
  shield:"M12 2l9 3v6q0 7-9 11-9-4-9-11V5z M8 12l3 3 5-6",
  close:"M5 5l14 14 M19 5L5 19",
  link:"M10 13a5 5 0 007 0l4-4a5 5 0 00-7-7l-2 2 M14 11a5 5 0 00-7 0l-4 4a5 5 0 007 7l2-2",
  right:"M5 12h14m-6-6l6 6-6 6",
  left:"M19 12H5m6-6l-6 6 6 6",
  frame:"M3 8V4a1 1 0 011-1h4m8 0h4a1 1 0 011 1v4m0 8v4a1 1 0 01-1 1h-4m-8 0H4a1 1 0 01-1-1v-4 M8 12h8m-4-4v8",
  crop:"M6 2v14a2 2 0 002 2h14 M2 6h14a2 2 0 012 2v14",
  upload:"M12 16V3m-5 5l5-5 5 5 M3 15v4a2 2 0 002 2h14a2 2 0 002-2v-4"
};
for (const el of document.querySelectorAll("[data-icon]")) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns,"svg");
  svg.setAttribute("viewBox","0 0 24 24");
  svg.setAttribute("aria-hidden","true");
  const path = document.createElementNS(ns,"path");
  path.setAttribute("d",paths[el.dataset.icon]);
  svg.append(path);
  el.append(svg);
}
function statusText(label, connected = false) {
  $("status").textContent = label;
  $("status").classList.toggle("on", connected);
}
function notice(message = "") {
  $("error").hidden = !message;
  $("error").textContent = message;
}
function saved(key, value) {
  try {
    if (value === undefined) return sessionStorage.getItem(key) || "";
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch { return ""; }
}
let token = "";
async function api(path, data, binary = false) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  const options = {headers, cache:"no-store", credentials:"omit"};
  if (data !== undefined) {
    options.method = "POST";
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  const controller = new AbortController();
  options.signal = controller.signal;
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const resp = await fetch("/api/" + path, options);
    if (resp.ok && binary) return await resp.blob();
    const obj = await resp.json();
    if (!resp.ok) throw Object.assign(new Error(obj.error), {status:resp.status});
    return obj;
  } catch (err) {
    if (err.status) throw err;
    throw new Error("暂时无法连接，请检查网络和电脑上的接收服务。");
  } finally { clearTimeout(timer); }
}
""".encode("utf-8"),
'desk.html': r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>照片传输 · 电脑端</title>
<link rel="stylesheet" href="/style.css">
<script defer src="/common.js"></script><script defer src="/desk.js"></script>
</head>
<body>
<div class="shell desktop">
  <header><div class="brand"><span class="logo" data-icon="camera"></span>照片传输</div>
    <span class="badge" id="status" role="status">正在连接</span>
  </header>
  <p class="error" id="error" role="alert" hidden></p>
  <main id="main" hidden>
    <section class="hero card">
      <div class="pairing">
        <div class="eyebrow"><i data-icon="wifi"></i>局域网传输</div>
        <h1 id="heading">扫码连接手机</h1>
        <p class="sub" id="instructions">手机和电脑连接同一 Wi-Fi。用手机相机扫描二维码，在浏览器中输入下方配对码。</p>
        <div id="codePanel">
          <div class="code-label">配对码 <span class="detail">不会自动过期，重启后仍有效</span></div>
          <div id="digits" class="digits" aria-label="六位配对码"></div>
        </div>
        <div class="actions">
          <button id="rotate" type="button"><i data-icon="rotate"></i>刷新配对码</button>
          <button id="end" class="quiet" type="button"><i data-icon="off"></i><span id="pauseLabel">暂停接收</span></button>
        </div>
      </div>
      <div class="scan">
        <div class="paper"><img id="qr" alt="用手机相机扫描以打开上传页" width="259" height="259"></div>
        <div id="qrStatus" hidden><i data-icon="phone"></i><strong>接收已暂停</strong></div>
        <span id="address"></span>
      </div>
    </section>
    <div class="gallery-head">
      <h2>已接收 <span id="count">0</span></h2>
      <button class="subtle" id="clear" type="button"><i data-icon="delete"></i>清理照片</button>
    </div>
    <div id="empty" class="empty card">
      <div class="stack"><i data-icon="image"></i></div>
      <strong>等待第一张照片</strong>
      <p>手机上传后，照片和备注会自动出现在这里。</p>
    </div>
    <section id="gallery" aria-label="已接收的照片"></section>
    <footer><i data-icon="shield"></i>仅在可信网络中使用。传输采用 HTTP，照片保存在终端显示的本机目录。</footer>
  </main>
</div>
<dialog id="viewer">
  <div class="toolbar"><strong id="info"></strong>
    <div class="actions"><button id="zoom" type="button">原始大小</button>
    <button id="deleteOne" class="quiet" type="button">删除</button>
    <button id="close" class="icon" type="button" aria-label="关闭预览"><i data-icon="close"></i></button></div>
  </div>
  <div class="view-body"><img alt="接收的照片" id="full"></div>
  <p id="description"></p>
</dialog>
</body>
</html>
""".encode("utf-8"),
'desk.js': r""""use strict";

token = location.hash.slice(1) || saved("desk");
if (location.hash) {
  saved("desk", token);
  history.replaceState(null, "", location.pathname);
}
let photos = [], displayed = null, sequence = 0, qrUrl = "", paused = false;
const thumbs = new Map();
const viewer = $("viewer");
const bytes = n => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.ceil(n / 1024) + " KB";
const timeLabel = s => new Date(s).toLocaleString("zh-CN", {month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false});

function resetView() {
  displayed = null;
  URL.revokeObjectURL($("full").src);
  $("full").removeAttribute("src");
  $("full").classList.remove("original");
  $("zoom").textContent = "原始大小";
}
async function openPhoto(entry) {
  resetView();
  displayed = entry.id;
  $("info").textContent = entry.width + " × " + entry.height + "　" + bytes(entry.size);
  $("description").textContent = entry.note || timeLabel(entry.received);
  viewer.showModal();
  try {
    const blob = await api("photo/" + entry.id, undefined, true);
    if (displayed === entry.id) $("full").src = URL.createObjectURL(blob);
  } catch (e) { if (displayed === entry.id) $("description").textContent = e.message; }
}
viewer.addEventListener("close", resetView);
$("close").onclick = () => viewer.close();
$("zoom").onclick = () => {
  const zoom = $("full").classList.toggle("original");
  $("zoom").textContent = zoom ? "适应窗口" : "原始大小";
};
async function loadTile(entry, tile) {
  if (tile.url || tile.pending) return;
  tile.pending = true;
  try {
    const blob = await api("thumb/" + entry.id, undefined, true);
    if (thumbs.get(entry.id) === tile) {
      tile.url = URL.createObjectURL(blob);
      tile.img.src = tile.url;
    }
  } catch { tile.img.alt = "缩略图加载失败"; }
  finally { tile.pending = false; }
}
function gallery(entries) {
  $("count").textContent = entries.length;
  $("clear").disabled = !entries.length;
  $("empty").hidden = !!entries.length;
  const keys = new Set(entries.map(row => row.id));
  for (const [key, tile] of thumbs) {
    if (!keys.has(key)) {
      if (key === displayed) viewer.close();
      if (tile.url) URL.revokeObjectURL(tile.url);
      tile.btn.remove();
      thumbs.delete(key);
    }
  }
  for (const item of [...entries].reverse()) {
    if (thumbs.has(item.id)) continue;
    const btn = document.createElement("button");
    btn.className = "tile card";
    const img = document.createElement("img");
    img.alt = "照片预览";
    const text = document.createElement("strong");
    text.textContent = item.note || "未添加备注";
    const meta = document.createElement("span");
    meta.textContent = timeLabel(item.received) + " · " + bytes(item.size);
    btn.append(img, text, meta);
    btn.onclick = () => openPhoto(item);
    $("gallery").prepend(btn);
    thumbs.set(item.id, {btn, img});
  }
  // Limit parallel thumbnail requests when restoring a long photo history.
  let budget = 4;
  for (const entry of entries) {
    const tile = thumbs.get(entry.id);
    if (!tile.url && !tile.pending && budget-- > 0) loadTile(entry, tile);
  }
}
function render(state) {
  $("main").hidden = false;
  const {paired, online, code} = state;
  paused = state.paused;
  statusText(paused ? "已暂停" : paired ? (online ? "手机已连接" : "手机暂时离线") :
    (state.arrived ? "已收到访问请求" : "等待访问"), online);
  $("heading").textContent = paused ? "已暂停接收" : paired ? "已与手机配对" : "扫码连接手机";
  let instructions = "手机和电脑连接同一 Wi-Fi，用手机相机扫码并输入下方配对码。";
  if (paused) instructions = "点击「继续接收」后，可用原配对码重新连接。";
  else if (paired) instructions = online ?
    "手机可以继续上传。用同一码重新配对会断开当前手机。" :
    "回到原手机页面即可继续，也可以扫码用原配对码重新连接。";
  else if (state.mode === "local") instructions = "仅供本机测试，手机无法访问。请重启并去掉 --mode local。";
  else if (state.arrived) instructions = "已收到验证页面请求。请在手机浏览器中输入配对码。";
  else if (state.wrongSubnet) instructions = "收到其他网段的请求，请检查手机和电脑是否连接同一个 Wi-Fi。";
  else if (state.mode === "bridge") instructions = "Windows 本机自检已通过。请让手机连接同一 Wi-Fi，扫码并输入配对码。";
  $("instructions").textContent = instructions;
  $("pauseLabel").textContent = paused ? "继续接收" : "暂停接收";
  $("qr").parentElement.hidden = paused;
  $("qrStatus").hidden = !paused;
  $("address").textContent = state.url;
  if ($("digits").textContent !== code) {
    $("digits").replaceChildren(...[...code].map(n => {
      const span = document.createElement("span"); span.textContent = n; return span;
    }));
  }
  photos = state.photos;
  gallery(photos);
}
async function syncDesk() {
  const seq = ++sequence;
  try {
    const state = await api("state");
    if (seq !== sequence) return;
    notice();
    if (state.code && !qrUrl) {
      const blob = await api("qr", undefined, true);
      if (seq !== sequence) return;
      qrUrl = URL.createObjectURL(blob);
      $("qr").src = qrUrl;
    }
    render(state);
  } catch (e) {
    if (seq !== sequence) return;
    statusText("连接中断");
    $("main").hidden = true;
    if (viewer.open) viewer.close();
    notice(e.message);
    if (e.status === 401) { token = ""; saved("desk",""); }
  }
}
async function change(action, payload = {}) {
  sequence++;
  try { await api(action, payload); await syncDesk(); }
  catch (e) { alert(e.message); }
}
$("rotate").onclick = async () => {
  if (!confirm("刷新会更换配对码并断开当前手机。确定刷新吗？")) return;
  $("rotate").disabled = true;
  try { await change("rotate"); }
  finally { $("rotate").disabled = false; }
};
$("end").onclick = async () => {
  if (!paused && !confirm("暂停接收并断开当前手机？配对码保持不变。")) return;
  $("end").disabled = true;
  try { await change(paused ? "resume" : "end"); }
  finally { $("end").disabled = false; }
};
$("clear").onclick = () => {
  const ids = photos.map(p => p.id);
  if (ids.length && confirm("永久删除当前列表中的 " + ids.length + " 张照片和对应备注？此操作无法撤销。")) change("remove", {ids});
};
$("deleteOne").onclick = () => {
  if (displayed && confirm("永久删除这张照片和备注？")) {
    const ids = [displayed];
    viewer.close();
    change("remove", {ids});
  }
};
async function polling() {
  if (!token) { notice("请打开启动终端里带有完整密钥的电脑控制台链接。"); return; }
  await syncDesk();
  if (token) setTimeout(polling, document.hidden ? 5500 : 1800);
}
polling();
""".encode("utf-8"),
'phone.html': r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#f4f6fa">
<title>照片传输 · 手机端</title>
<link rel="stylesheet" href="/style.css">
<script defer src="/common.js"></script><script defer src="/phone.js"></script>
</head>
<body>
<div class="shell mobile">
  <header><div class="brand"><span class="logo" data-icon="camera"></span>照片传输</div>
    <span class="badge" id="status" role="status">等待配对</span></header>
  <p class="error" id="error" role="alert" hidden></p>
  <main>
    <form id="login" class="card">
      <div class="big-icon" data-icon="link"></div>
      <h1>连接到电脑</h1>
      <label class="sub" for="code">请输入电脑网页上的六位配对码</label>
      <input type="text" inputmode="numeric" pattern="[0-9]{6}" autocomplete="off" required maxlength="6" id="code" aria-label="六位配对码" placeholder="000000">
      <button class="primary wide" type="submit" id="connect">连接电脑<i data-icon="right"></i></button>
    </form>
    <section id="upload" hidden>
      <div class="heading"><h1>发送照片</h1><span id="total"></span></div>
      <div class="sources">
        <button type="button" id="shoot" class="primary"><i data-icon="camera"></i>拍照</button>
        <button type="button" id="select"><i data-icon="image"></i>从相册选</button>
      </div>
      <input id="camera" type="file" accept="image/*" capture="environment" hidden>
      <input id="album" type="file" accept="image/*" multiple hidden>
      <div class="card welcome" id="welcome">
        <i data-icon="frame"></i>
        <strong id="message">拍照或选择已有照片</strong>
        <p>上传前可以裁剪、检查细节和添加备注。</p>
      </div>
      <section class="card" id="editor" hidden>
        <div class="toolbar">
          <button id="prev" class="icon" aria-label="上一张" type="button"><i data-icon="left"></i></button>
          <strong id="position"></strong>
          <button id="next" class="icon" aria-label="下一张" type="button"><i data-icon="right"></i></button>
          <button id="drop" class="subtle" type="button">移除</button>
        </div>
        <div class="stage" id="stage">
          <div class="canvas" id="canvas">
            <img id="preview" alt="待上传图片" draggable="false">
            <div id="box" hidden>
              <b data-handle="nw"></b><b data-handle="ne"></b>
              <b data-handle="sw"></b><b data-handle="se"></b>
            </div>
          </div>
        </div>
        <div class="toolbar" id="cropBar">
          <button type="button" id="crop"><i data-icon="crop"></i>裁剪</button>
          <button type="button" id="reset" class="quiet" hidden>恢复整张</button>
          <span class="detail" id="resolution"></span>
        </div>
        <p id="hint" hidden>拖动四角调整范围，拖动中间移动选框。只发送框内内容。</p>
        <label for="note">照片备注 <span class="detail">选填，每张单独保存</span></label>
        <textarea rows="2" id="note" placeholder="例如，审核页右侧的表头" maxlength="180"></textarea>
        <button type="button" class="wide primary" id="send"><i data-icon="upload"></i><span id="sendLabel">确认上传</span></button>
        <progress id="progress" value="0" max="1" hidden></progress>
      </section>
    </section>
  </main>
  <footer><i data-icon="shield"></i><span>请使用可信 Wi-Fi。HTTP 传输未加密，仅发送允许分享的照片，留意裁掉敏感信息。</span></footer>
</div>
</body>
</html>
""".encode("utf-8"),
'phone.js': r""""use strict";

token = saved("phone");
let items = [], index = 0, busy = false, sent = 0, ready = false;
const preview = $("preview");
const box = $("box");
const current = () => items[index];
function showPage(ok) {
  $("login").hidden = ok;
  $("upload").hidden = !ok;
  statusText(ok ? "电脑已连接" : "等待配对", ok);
}
function failure(e) {
  if (e.status === 401) {
    token = "";
    saved("phone", "");
    showPage(false);
  } else if (token) statusText("请检查连接");
  notice(e.message);
  window.scrollTo(0,0);
}
async function heartbeat() {
  if (!token || busy || document.hidden) return;
  const old = token;
  try {
    await api("ping");
    if (old === token) {
      if (!$("login").hidden) notice();
      showPage(true);
    }
  } catch (e) { if (old === token) failure(e); }
}
$("login").onsubmit = async event => {
  event.preventDefault();
  $("connect").disabled = true;
  try {
    const result = await api("pair", {code:$("code").value.trim()});
    token = result.token;
    saved("phone", token);
    $("code").value = "";
    notice();
    showPage(true);
    render();
  } catch (e) { failure(e); }
  finally { $("connect").disabled = false; }
};
function key() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,"0")).join("");
}
function choose(input) {
  if (busy) return;
  notice();
  const files = [...input.files];
  input.value = "";
  let skipped = false;
  const start = items.length;
  for (const file of files) {
    if (items.length >= 12 || file.size > 36 * 1024 * 1024 || !file.size ||
        (file.type && !/^image\/(jpeg|png|webp|heic|heif|avif)$/i.test(file.type))) {
      skipped = true; continue;
    }
    items.push({id:key(), url:URL.createObjectURL(file), note:"", rect:null});
  }
  if (start < items.length) { index = start; render(); }
  if (skipped) notice("部分文件未加入。请选择静态照片，每张不超过 36 MB，每批最多 12 张。");
}
for (const [btn, id] of [["shoot","camera"],["select","album"]]) {
  $(btn).onclick = () => $(id).click();
  $(id).onchange = () => choose($(id));
}
function controls() {
  for (const id of ["shoot","select","prev","next","drop","note","crop","reset","send"]) {
    $(id).disabled = busy;
  }
  $("prev").disabled = busy || index <= 0;
  $("next").disabled = busy || index >= items.length - 1;
  $("send").disabled = $("crop").disabled = busy || !ready;
  $("progress").hidden = !busy;
  if (!busy) $("sendLabel").textContent = items.length > 1 ? "确认上传全部 " + items.length + " 张" : "确认上传";
}
function render() {
  $("total").textContent = sent ? "本页已发送 " + sent + " 张" : "";
  $("welcome").hidden = !!items.length;
  $("editor").hidden = !items.length;
  ready = false;
  controls();
  if (!items.length) {
    preview.removeAttribute("src");
    $("message").textContent = sent ? "上传成功，已保存到电脑" : "拍照或选择已有照片";
    return;
  }
  const item = current();
  $("position").textContent = (index + 1) + " / " + items.length;
  $("note").value = item.note;
  $("resolution").textContent = "读取中…";
  box.hidden = true;
  preview.onload = () => {
    if (item !== current()) return;
    ready = !!preview.naturalWidth;
    paint(); controls();
  };
  preview.onerror = () => {
    if (item !== current()) return;
    $("resolution").textContent = "无法预览";
    notice("浏览器无法解码此照片，请移除后换用 JPEG 或 PNG。");
  };
  preview.src = item.url;
}
$("prev").onclick = () => { index--; render(); };
$("next").onclick = () => { index++; render(); };
$("drop").onclick = () => {
  URL.revokeObjectURL(current().url);
  items.splice(index,1);
  index = Math.max(0,Math.min(index,items.length-1));
  notice(); render();
};
$("note").oninput = () => { current().note = $("note").value; };
function region(rect, w, h) {
  const [l,t,r,b] = rect || [0,0,1,1];
  const x = Math.round(l*w), y = Math.round(t*h);
  return [x,y,Math.max(1,Math.round(r*w)-x),Math.max(1,Math.round(b*h)-y)];
}
function paint() {
  const rect = current().rect;
  box.hidden = $("hint").hidden = $("reset").hidden = !rect;
  $("crop").hidden = !!rect;
  if (rect) {
    const [l,t,r,b] = rect;
    Object.assign(box.style,{left:l*100+"%",top:t*100+"%",width:(r-l)*100+"%",height:(b-t)*100+"%"});
  }
  const [, , w, h] = region(rect, preview.naturalWidth,preview.naturalHeight);
  $("resolution").textContent = w + " × " + h;
}
$("crop").onclick = () => { current().rect = [0.08,0.08,0.92,0.92]; paint(); };
$("reset").onclick = () => { current().rect = null; paint(); };
let drag;
box.onpointerdown = e => {
  if (busy || !e.isPrimary || !current().rect) return;
  e.preventDefault();
  box.setPointerCapture(e.pointerId);
  drag = {id:e.pointerId,item:current(),x:e.clientX,y:e.clientY,mode:e.target.dataset.handle || "move",rect:[...current().rect]};
};
const bound = (v,lo,hi) => Math.max(lo,Math.min(hi,v));
box.onpointermove = e => {
  if (busy || !drag || drag.id !== e.pointerId || current() !== drag.item) return;
  const dx = (e.clientX - drag.x)/preview.clientWidth, dy = (e.clientY - drag.y)/preview.clientHeight;
  const [l,t,r,b] = drag.rect, m = drag.mode;
  if (m === "move") {
    const x = bound(dx,-l,1-r), y = bound(dy,-t,1-b);
    current().rect = [l+x,t+y,r+x,b+y];
  } else {
    const w = Math.min(0.5,42/preview.clientWidth), h = Math.min(0.5,42/preview.clientHeight);
    current().rect = [m.includes("w") ? bound(l+dx,0,r-w) : l, m.includes("n") ? bound(t+dy,0,b-h) : t,
      m.includes("e") ? bound(r+dx,l+w,1) : r, m.includes("s") ? bound(b+dy,t+h,1) : b];
  }
  paint();
};
box.onlostpointercapture = () => { drag = null; };
async function encode(item) {
  const img = new Image();
  img.src = item.url;
  try { await img.decode(); }
  catch { throw new Error("图片解码失败，请换用 JPEG 或 PNG。"); }
  const [x,y,w,h] = region(item.rect,img.naturalWidth,img.naturalHeight);
  const ratio = Math.min(1,3840/Math.max(w,h));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1,Math.round(w*ratio));
  canvas.height = Math.max(1,Math.round(h*ratio));
  try {
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("手机可用内存不足，请先裁剪再上传。");
    ctx.fillStyle = "white";
    ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(img,x,y,w,h,0,0,canvas.width,canvas.height);
    for (const quality of [0.96,0.89,0.8]) {
      const blob = await new Promise(resolve => canvas.toBlob(resolve,"image/jpeg",quality));
      if (blob && blob.size && blob.size <= 16*1024*1024) return blob;
    }
    throw new Error("图片太大，请裁剪后重试。");
  } finally { canvas.width = canvas.height = 0; }
}
function sendPhoto(item,blob) {
  return new Promise((resolve,reject) => {
    const req = new XMLHttpRequest();
    req.open("POST","/api/upload");
    req.timeout = 90000;
    req.setRequestHeader("Authorization","Bearer "+token);
    req.setRequestHeader("Content-Type","image/jpeg");
    req.setRequestHeader("X-Photo-Id",item.id);
    req.setRequestHeader("X-Note",encodeURIComponent(item.note));
    req.upload.onprogress = e => { if (e.lengthComputable) $("progress").value = e.loaded / e.total; };
    req.onload = () => {
      let result = {};
      try { result = JSON.parse(req.responseText); } catch {}
      if (req.status === 201 && result.id === item.id) resolve();
      else reject(Object.assign(new Error(result.error || "上传失败，请重试。"), {status:req.status}));
    };
    req.onerror = req.ontimeout = () => reject(new Error("连接中断，未确认的照片仍在队列中，请重试。"));
    req.send(blob);
  });
}
$("send").onclick = async () => {
  if (busy || !items.length) return;
  busy = true;
  notice();
  controls();
  const count = items.length;
  try {
    while (items.length) {
      const item = items[0];
      $("progress").value = 0;
      $("sendLabel").textContent = "正在上传 " + (count-items.length+1) + " / " + count;
      const blob = await encode(item);
      await sendPhoto(item,blob);
      items.shift();
      URL.revokeObjectURL(item.url);
      sent++;
    }
    statusText("电脑已连接",true);
  } catch (e) { failure(e); }
  finally { busy = false; index = 0; render(); }
};
if (token) heartbeat();
setInterval(heartbeat,15000);
document.addEventListener("visibilitychange", heartbeat);
""".encode("utf-8"),
'style.css': r""":root {
  color-scheme: light;
  --ink:#16233b; --gray:#536380; --line:#dce3ef; --blue:#2555d8;
  --light:#edf3ff; --bg:#f4f6fa;
  font:16px/1.55 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  color:var(--ink); background:var(--bg);
}
* {box-sizing:border-box}
[hidden] {display:none!important}
body,h1,h2,p {margin:0}
body {min-height:100vh}
button,input,textarea {font:inherit; color:inherit}
button,.badge,.eyebrow,footer,.brand,.actions,.sources,.toolbar,.gallery-head,.heading,header,.logo,[data-icon] {display:flex;align-items:center}
[data-icon] {justify-content:center;flex:none;font-style:normal}
svg {width:1.22em;height:1.22em;stroke:currentColor;stroke-width:1.8;fill:none;stroke-linecap:round;stroke-linejoin:round}
button {
  justify-content:center;gap:8px;min-height:42px;padding:9px 16px;border:1px solid var(--line);
  border-radius:11px;cursor:pointer;background:white;font-weight:600;font-size:.93rem;
  touch-action:manipulation;transition:background-color .15s, border-color .15s, color .15s;
}
button:disabled {opacity:.45;cursor:default}
button:focus-visible,input:focus-visible,textarea:focus-visible {outline:3px solid #829eff;outline-offset:2px}
button:active:enabled {transform:translateY(1px)}
@media (hover:hover) {
  button:hover:enabled {background:var(--light);border-color:#bbccff;color:var(--blue)}
  button.primary:hover:enabled {background:#1742b7;color:white}
}
.quiet,.subtle {color:var(--gray);background:transparent;border-color:transparent}
.icon {width:42px;padding:0}
.primary {background:var(--blue);color:white;border-color:var(--blue);box-shadow:0 5px 14px #2555d823}
.wide {width:100%;min-height:52px;font-size:1rem}
.shell {width:min(1072px,92vw);margin:0 auto;padding:30px 0 38px}
header,.gallery-head,.heading {justify-content:space-between;gap:16px}
header {margin-bottom:26px}
.brand {gap:12px;font-size:1.22rem;letter-spacing:.04em;font-weight:750}
.logo {width:39px;height:39px;border-radius:13px;background:var(--blue);color:white;box-shadow:0 3px 6px #153a9417}
.badge {gap:8px;color:#586883;font-size:.85rem;font-weight:600;background:#e6ebf3;padding:6px 13px;border-radius:99px}
.badge:before {content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.badge.on {color:#09724d;background:#d9f3e7}
.card {background:white;border:1px solid #e0e6f0;border-radius:21px;box-shadow:0 4px 12px #27375b05}
.error {background:#ffede9;color:#942c17;padding:14px 18px;border-radius:12px;margin:0 0 16px;font-size:.94rem}
.hero {display:grid;grid-template-columns:1.13fr 1fr;overflow:hidden}
.pairing {padding:38px clamp(26px,4vw,52px)}
.eyebrow {color:var(--blue);gap:7px;font-size:.91rem;font-weight:650;margin-bottom:8px}
h1 {font-size:clamp(1.6rem,3vw,2.06rem);letter-spacing:-.03em;font-weight:730;line-height:1.34}
h2 {font-size:1.23rem;font-weight:710}
.sub,.welcome p,.empty p {font-size:.96rem;color:var(--gray);line-height:1.75}
.sub {display:block;margin-top:10px;max-width:26em}
.code-label {display:flex;align-items:center;gap:14px;margin:25px 0 10px;font-size:.92rem;font-weight:640}
.detail {color:var(--gray);font-size:.82rem;font-weight:400}
.digits {display:flex;gap:6px}
.digits span {font:600 clamp(1.4rem,3vw,1.9rem)/1.8 ui-monospace,Consolas,monospace;display:block;background:#f2f5fb;text-align:center;width:min(14%,48px);border-radius:10px}
.digits span:nth-child(3) {margin-right:7px}
.actions {flex-wrap:wrap;gap:9px}
.pairing .actions {margin-top:25px}
.scan {
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:15px;padding:34px 12px;
  background:radial-gradient(#c7d6f4 1px,transparent 1.1px) 50% 50% / 16px 16px,#ecf2ff;
}
.paper {padding:5px;background:white;border-radius:18px;box-shadow:0 7px 23px #21448513}
#qr {display:block;image-rendering:pixelated;max-width:100%;height:auto;border-radius:12px}
#address {font:500 .89rem ui-monospace,Consolas,monospace;color:#334e81;background:#ecf2ff;padding:4px 8px}
#qrStatus {display:grid;gap:18px;color:var(--blue);text-align:center}
#qrStatus i {font-size:4rem}
.gallery-head {margin:26px 0 12px}
#count {display:inline-block;margin-left:6px;padding:1px 10px;font-size:.88rem;vertical-align:2px;background:#e2e9fc;border-radius:30px;color:#1c47af}
.empty,.welcome {display:grid;justify-items:center;gap:6px;text-align:center;color:var(--ink);padding:38px 16px}
.stack,.big-icon,.welcome i {display:grid;place-items:center;width:54px;height:54px;margin-bottom:10px;border-radius:17px;background:var(--light);color:var(--blue);font-size:1.45rem}
#gallery {display:grid;grid-template-columns:repeat(auto-fill,minmax(min(232px,100%),1fr));gap:17px}
.tile {display:block;min-width:0;padding:0 0 16px;text-align:left;overflow:hidden;border-radius:15px}
.tile img {display:block;width:100%;aspect-ratio:1.6;object-fit:cover;background:#e4eaf3}
.tile strong,.tile span {display:block;white-space:nowrap;text-overflow:ellipsis;overflow:hidden;margin:13px 15px 0}
.tile span {font-size:.78rem;color:var(--gray);margin-top:4px;font-weight:450}
footer {gap:8px;color:#626f87;justify-content:center;font-size:.82rem;margin-top:25px}
footer i {align-self:flex-start;margin-top:2px}
dialog {padding:0;border:0;width:min(1200px,96vw);max-width:96vw;max-height:96vh;border-radius:17px;color:var(--ink)}
dialog::backdrop {background:#0b1728c9}
.toolbar {gap:8px;justify-content:space-between;padding:14px}
.view-body {overflow:auto;height:68vh;background:#101827}
#full {display:block;object-fit:contain;width:100%;height:100%}
#full.original {width:auto;height:auto;max-width:none}
#description {padding:18px;white-space:pre-wrap;overflow-wrap:anywhere}
.mobile {width:min(100%,510px);padding:calc(20px + env(safe-area-inset-top)) 19px calc(28px + env(safe-area-inset-bottom))}
.mobile header {margin-bottom:24px}
.mobile .brand {font-size:1.1rem;gap:9px}
.mobile .logo {width:35px;height:35px;border-radius:11px}
.mobile .badge {font-size:.78rem}
#login {text-align:center;padding:32px clamp(18px,5vw,32px)}
.big-icon {width:66px;height:66px;font-size:1.8rem;margin:0 auto 21px}
#login label {margin:8px auto 0}
#code {display:block;width:100%;min-width:0;padding:15px 0 15px .29em;letter-spacing:.29em;text-align:center;border-radius:13px;
  background:#f8faff;border:1px solid #c9d5eb;margin:25px 0 18px;font:650 clamp(24px,8vw,33px)/1.25 ui-monospace,monospace}
#code::placeholder {color:#bec9e0}
.heading {margin:0 0 16px}
#total {color:var(--gray);font-size:.87rem}
.sources {gap:12px;margin-bottom:18px}
.sources button {flex:1;font-size:1.03rem;min-height:64px;border-radius:15px;gap:8px;padding:10px 5px}
.sources i {font-size:1.2rem}
.welcome {min-height:238px;align-content:center}
.welcome p {font-size:.88rem}
#editor {padding:0 14px 15px}
#editor .toolbar {padding:8px 0;gap:5px;justify-content:start;font-size:.88rem}
#editor .toolbar .icon {border:0;width:36px}
#position {min-width:45px;text-align:center}
#drop,#resolution {margin-left:auto}
#drop {padding:5px 8px}
.stage {display:flex;align-items:center;justify-content:center;background:#121b2c;overflow:hidden;border-radius:9px;min-height:105px}
.canvas {position:relative;line-height:0;max-width:100%}
#preview {display:block;max-width:100%;max-height:min(42vh,430px);width:auto;height:auto;user-select:none}
#box {position:absolute;touch-action:none;cursor:move;box-shadow:0 0 0 2000px #030a1da8;outline:2px solid white}
#box b {position:absolute;width:38px;height:38px;display:grid;place-items:center;touch-action:none}
#box b:after {content:"";width:15px;height:15px;border-radius:50%;border:2px solid white;background:var(--blue);box-shadow:0 1px 4px #0006}
[data-handle=nw] {top:-19px;left:-19px}
[data-handle=ne] {top:-19px;right:-19px}
[data-handle=sw] {bottom:-19px;left:-19px}
[data-handle=se] {bottom:-19px;right:-19px}
#hint {font-size:.82rem;color:var(--gray);padding-bottom:10px}
#editor label {display:flex;justify-content:space-between;font-size:.91rem;font-weight:600;align-items:center;margin:5px 0 7px}
textarea {display:block;resize:vertical;width:100%;border:1px solid var(--line);padding:10px 12px;border-radius:10px;margin-bottom:12px;font-size:16px}
progress {display:block;width:100%;height:9px;margin-top:12px;accent-color:var(--blue)}
@media (max-width:760px){
  .desktop {padding-top:18px}
  .hero {grid-template-columns:1fr}
  .pairing {padding:24px}
  .scan {padding:20px 12px}
  .toolbar {flex-wrap:wrap}
  #gallery {grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
  .tile span {white-space:normal}
  .mobile .toolbar {flex-wrap:nowrap}
}
""".encode("utf-8"),
}

# ---- qr.py ----
"""Offline QR for short ASCII phone URLs. Version 3, level M, one RS block."""
from itertools import cycle
from io import BytesIO

SIZE = 29

def mul(x, y):
    out = 0
    while y:
        if y & 1:
            out ^= x
        y >>= 1
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return out

def codewords(url):
    raw = url.encode("ascii")
    if not 1 <= len(raw) <= 42:
        raise ValueError("URL exceeds the fixed QR capacity")
    # Byte mode (0100), 8-bit length, bytes, four terminating zeros.
    stream = ((0x400 | len(raw)) << (8 * len(raw) + 4)) | (int.from_bytes(raw, "big") << 4)
    data = bytearray(stream.to_bytes(len(raw) + 2, "big"))
    pad = cycle((236, 17))
    while len(data) < 44:
        data.append(next(pad))
    generator = [1]
    root = 1
    for _ in range(26):
        gen = generator + [0]
        for i, coef in enumerate(generator):
            gen[i + 1] ^= mul(coef, root)
        generator = gen
        root = mul(root, 2)
    work = data + bytearray(26)
    for i in range(44):
        factor = work[i]
        for j, coef in enumerate(generator):
            work[i + j] ^= mul(coef, factor)
    return data + work[-26:]

def matrix(url):
    n = SIZE
    grid = [[None] * n for _ in range(n)]
    for y0, x0 in [(3, 3), (3, n - 4), (n - 4, 3)]:
        for y in range(max(0, y0 - 4), min(n, y0 + 5)):
            for x in range(max(0, x0 - 4), min(n, x0 + 5)):
                grid[y][x] = max(abs(y - y0), abs(x - x0)) in (0, 1, 3)
    for y in range(20, 25):
        for x in range(20, 25):
            grid[y][x] = max(abs(y - 22), abs(x - 22)) != 1
    for i in range(8, n - 8):
        grid[i][6] = grid[6][i] = i % 2 == 0
    # Format word for error level M, mask 0 (alternating modules).
    for i in range(15):
        bit = bool((0x5412 >> i) & 1)
        grid[i if i < 6 else (i + 1 if i < 8 else n - 15 + i)][8] = bit
        grid[8][n - 1 - i if i < 8 else (7 if i == 8 else 14 - i)] = bit
    grid[n - 8][8] = True
    bits = iter((byte >> i) & 1 for byte in codewords(url) for i in range(7, -1, -1))
    up = True
    for col in range(n - 1, 0, -2):
        if col <= 6:
            col -= 1
        for y in (range(n - 1, -1, -1) if up else range(n)):
            for x in (col, col - 1):
                if grid[y][x] is None:
                    grid[y][x] = bool(next(bits, 0) ^ ((x + y) % 2 == 0))
        up = not up
    return grid

def png(url):
    from PIL import Image

    width = SIZE + 8
    image = Image.new("L", (width, width), 255)
    for y, row in enumerate(matrix(url)):
        for x, bit in enumerate(row):
            if bit:
                image.putpixel((x + 4, y + 4), 0)
    out = BytesIO()
    image.resize((width * 12, width * 12), Image.Resampling.NEAREST).save(out, "PNG")
    return out.getvalue()
# ---- transfer.py ----
"""Local pairing state and private photo store. Neither requires a network."""
from collections import deque
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from urllib.parse import unquote

MAX_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_FILES = 200
MAX_TOTAL = 1024 * 1024 * 1024
ID = re.compile(r"[a-f0-9]{32}")


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


class Pairing:
    """One reusable PIN, one live phone session. Never persist session tokens."""
    def __init__(self, clock=time.monotonic, code=None):
        if code is not None and not re.fullmatch("[0-9]{6}", code):
            raise ValueError("配对码必须为六位数字。")
        self.clock = clock
        self.lock = threading.RLock()
        self.desk = secrets.token_urlsafe(32)
        self.failures = deque()
        self.phone = ""
        self.seen = 0
        self.paused = False
        self.code = code or f"{secrets.randbelow(1000000):06d}"
        self.pin_file = None

    def remember(self, path, *, override=False):
        """Attach the private PIN file once the listeners have started successfully."""
        with self.lock:
            path = Path(path)
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError("配对码文件路径异常，无法安全读写。")
            if not override and path.exists():
                saved = path.read_bytes().strip()
                if not re.fullmatch(rb"[0-9]{6}", saved):
                    raise ValueError("保存的配对码格式异常，请用 --code 指定新的六位配对码。")
                if path.stat().st_mode & 0o077:
                    path.chmod(0o600)
                self.code = saved.decode("ascii")
            else:
                atomic_write(path, self.code.encode("ascii"))
            self.pin_file = path

    def rotate(self):
        with self.lock:
            # A manual refresh always produces a different code, even with --code.
            code = f"{(int(self.code) + 1 + secrets.randbelow(999999)) % 1000000:06d}"
            if self.pin_file is not None:
                try:
                    atomic_write(self.pin_file, code.encode("ascii"))
                except OSError as exc:
                    raise Problem(500, "无法保存新配对码，原配对码和连接已保留。") from exc
            self.code = code
            self.phone = ""
            self.failures.clear()

    def set_paused(self, paused):
        with self.lock:
            if paused:
                self.phone = ""
            self.paused = paused

    def pair(self, code):
        with self.lock:
            if self.paused:
                raise Problem(403, "电脑已暂停接收，请先在电脑端点击「继续接收」。")
            now = self.clock()
            while self.failures and self.failures[0] <= now - 60:
                self.failures.popleft()
            if len(self.failures) >= 5:
                raise Problem(429, "尝试过多，请稍后再试。")
            if not re.fullmatch("[0-9]{6}", code) or not secrets.compare_digest(code, self.code):
                self.failures.append(now)
                raise Problem(403, "配对码不正确，请核对电脑上的六位数字。")
            self.phone = secrets.token_urlsafe(32)
            self.seen = now
            return self.phone

    def verify(self, token, desktop=False):
        with self.lock:
            correct = self.desk if desktop else self.phone
            if not correct or not token.isascii() or not secrets.compare_digest(correct, token):
                raise Problem(401, "请重新打开终端里的控制台链接。" if desktop else "连接已断开，请输入电脑当前显示的配对码。")
            if not desktop:
                self.seen = self.clock()

    def status(self):
        with self.lock:
            return dict(code=self.code, paused=self.paused, paired=bool(self.phone),
                        online=bool(self.phone and self.clock() - self.seen < 36))


def prepare(raw, note):
    from PIL import Image, ImageOps

    if len(note) > 2400:
        raise Problem(400, "备注过长。")
    note = unquote(note).strip()
    if len(note) > 180 or any(ord(c) < 32 and c not in "\n\t\r" for c in note):
        raise Problem(400, "备注请控制在 180 字以内。")
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_PIXELS or max(source.size) > 8192:
                raise Problem(413, "分辨率过高，请裁剪后重试。")
            if getattr(source, "is_animated", False):
                raise Problem(415, "仅支持静态照片。")
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError, TypeError, OverflowError) as exc:
        raise Problem(415, "图片无法解析，请换用 JPEG、PNG 或 WebP。") from exc
    # Save fresh pixels without any EXIF/GPS information or user-supplied filename.
    image.info.clear()
    full, thumb = BytesIO(), BytesIO()
    image.save(full, format="JPEG", quality=95, subsampling=0)
    w, h = image.size
    image.thumbnail((640, 480), Image.Resampling.LANCZOS)
    image.save(thumb, format="JPEG", quality=86)
    return full.getvalue(), thumb.getvalue(), dict(width=w, height=h, note=note)


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            Path(tmp.name).unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Albums:
    def __init__(self, folder):
        self.root = Path(folder)
        meta = self.root / ".photo-transfer"
        self.thumbs = meta / "thumbs"
        for path in (self.root, meta, self.thumbs):
            if path.is_symlink():
                raise ValueError("接收目录不能是符号链接。")
            path.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.lock = threading.RLock()
        self.index = meta / "index.json"
        if self.index.is_symlink():
            raise ValueError("接收记录不能是符号链接。")
        self.rows = {}
        if self.index.exists():
            self._load()
        else:
            self._save([])

    def _load(self):
        invalid = ValueError(f"照片索引异常，已保留原文件。请检查 {self.index} 或更换 --dir。")
        try:
            records = json.loads(self.index.read_text(encoding="utf-8"))
        except (ValueError, RecursionError):
            raise invalid from None
        if not isinstance(records, list):
            raise invalid
        for row in records:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("id", "file", "received", "note")):
                raise invalid
            key = row["id"]
            if (not ID.fullmatch(key) or key in self.rows
                    or not re.fullmatch(r"[0-9]{8}-[0-9]{6}-" + key + r"\.jpg", row["file"])
                    or not all(type(row.get(k)) is int and row[k] > 0 for k in ("size", "width", "height"))):
                raise invalid
            if (self.root / row["file"]).is_file():
                self.rows[key] = row

    def _save(self, entries):
        atomic_write(self.index, json.dumps(list(entries), ensure_ascii=False, indent=2).encode())

    def snapshot(self):
        with self.lock:
            return list(reversed(self.rows.values()))

    def add(self, key, prepared):
        if not ID.fullmatch(key):
            raise Problem(400, "图片编号无效。")
        with self.lock:
            if key in self.rows:
                return self.rows[key]
            full, thumb, details = prepared
            if len(self.rows) >= MAX_FILES or sum(r["size"] for r in self.rows.values()) + len(full) > MAX_TOTAL:
                raise Problem(409, "接收目录已满，请先在电脑端整理照片。")
            now = datetime.now().astimezone()
            name = now.strftime("%Y%m%d-%H%M%S-") + key + ".jpg"
            path, small = self.root / name, self.thumbs / name
            if path.exists() or small.exists():
                raise Problem(409, "图片编号冲突，请重新选取照片。")
            entry = dict(id=key, file=name, size=len(full), received=now.isoformat(timespec="seconds"), **details)
            try:
                atomic_write(path, full)
                atomic_write(small, thumb)
                self._save([*self.rows.values(), entry])
            except BaseException:
                path.unlink(missing_ok=True)
                small.unlink(missing_ok=True)
                raise
            self.rows[key] = entry
            return entry

    def read(self, key, thumb):
        with self.lock:
            if key not in self.rows:
                raise Problem(404, "图片不存在。")
            path = (self.thumbs if thumb else self.root) / self.rows[key]["file"]
            if path.is_symlink() or not path.is_file():
                raise Problem(404, "图片不存在。")
            return path.read_bytes()

    def remove(self, keys):
        # Only remove explicitly confirmed IDs. New arrivals are never swept up.
        if not isinstance(keys, list) or not keys or any(not isinstance(k, str) or not ID.fullmatch(k) for k in keys):
            raise Problem(400, "请选择要清理的照片。")
        with self.lock:
            for key in set(keys).intersection(self.rows):
                name = self.rows[key]["file"]
                (self.thumbs / name).unlink(missing_ok=True)
                (self.root / name).unlink(missing_ok=True)
                del self.rows[key]
            self._save(self.rows.values())
# ---- server.py ----
"""Two distinct HTTP listeners. Only the loopback console may read photos."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
import ipaddress
import json
import re
import threading




class App:
    def __init__(self, folder, mobile_host, code=None):
        self.store = Albums(folder)
        self.auth = Pairing(code=code)
        self.mobile_host = mobile_host
        self.url = "http://" + mobile_host + "/"
        self.qr = png(self.url)
        self.processing = threading.BoundedSemaphore(1)
        self.arrived = threading.Event()
        self.wrong_subnet = threading.Event()
        self.mode = ""


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0 closes the connection after every response, including rejected bodies.
    server_version = "LocalPhoto"
    sys_version = ""

    def log_message(self, *_):
        pass

    def send_error(self, code, message=None, explain=None):
        self.reply(code, {"error": "请求格式或方法不支持。"})

    def reply(self, status, data, kind="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, private")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' blob:; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'none'; object-src 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def body(self, limit):
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,10}", sizes[0]):
            raise Problem(411, "缺少文件大小。")
        size = int(sizes[0])
        if not 0 < size <= limit:
            raise Problem(413, "文件为空或太大，单张上限 16 MB。")
        data = self.rfile.read(size)
        if len(data) != size:
            raise Problem(400, "上传不完整，请重试。")
        return data

    def payload(self):
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "需要 JSON 数据。")
        try:
            obj = json.loads(self.body(16384).decode("utf-8"))
        except (ValueError, RecursionError):
            raise Problem(400, "请求内容无效。") from None
        if not isinstance(obj, dict):
            raise Problem(400, "请求内容无效。")
        return obj

    def route(self):
        app = self.server.app
        desktop = self.server.desktop
        host = self.headers.get("Host", "")
        if len(self.headers.get_all("Host", [])) != 1 or host not in self.server.hosts:
            raise Problem(403, "请使用启动时给出的地址。")
        if "Transfer-Encoding" in self.headers or "Expect" in self.headers:
            raise Problem(400, "不支持此传输方式。")
        if self.headers.get("Origin", "http://" + host) != "http://" + host:
            raise Problem(403, "仅接受本页面请求。")
        if self.headers.get("Sec-Fetch-Site") == "cross-site" and self.command != "GET":
            raise Problem(403, "请在本页面操作。")
        # Some camera apps append attribution parameters when opening a QR URL.
        path = self.path.partition("?")[0]
        get = self.command == "GET"
        page = "desk" if desktop else "phone"
        static = {"/": (page + ".html", "text/html"), "/style.css": ("style.css", "text/css"),
                  "/common.js": ("common.js", "text/javascript"),
                  "/" + page + ".js": (page + ".js", "text/javascript")}
        if get and path in static:
            if not desktop and path == "/" and not app.arrived.is_set():
                app.arrived.set()
                print("手机入口已收到网页请求，等待输入配对码。", flush=True)
            name, kind = static[path]
            return self.reply(200, WEB[name], kind + "; charset=utf-8")
        if get and path == "/health":
            return self.reply(200, {"service": "photo-transfer", "page": page})
        if not desktop and not get and path == "/api/pair":
            code = self.payload().get("code", "")
            return self.reply(200, {"token": app.auth.pair(code if isinstance(code, str) else "")})

        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        app.auth.verify(token, desktop)
        if desktop:
            if get and path == "/api/state":
                return self.reply(200, dict(url=app.url, mode=app.mode,
                                           arrived=app.arrived.is_set(), wrongSubnet=app.wrong_subnet.is_set(),
                                           **app.auth.status(), photos=app.store.snapshot()))
            if get and path == "/api/qr":
                return self.reply(200, app.qr, "image/png")
            media = re.fullmatch(r"/api/(photo|thumb)/([0-9a-f]{32})", path)
            if get and media:
                return self.reply(200, app.store.read(media[2], media[1] == "thumb"), "image/jpeg")
            if not get and path in ("/api/rotate", "/api/end", "/api/resume", "/api/remove"):
                obj = self.payload()
                if path == "/api/remove":
                    app.store.remove(obj.get("ids"))
                else:
                    if path == "/api/rotate":
                        app.auth.rotate()
                    else:
                        app.auth.set_paused(path == "/api/end")
                    app.arrived.clear()
                    app.wrong_subnet.clear()
                return self.reply(200, {"ok": True})
        else:
            if get and path == "/api/ping":
                return self.reply(200, {"ok": True})
            if not get and path == "/api/upload":
                key = self.headers.get("X-Photo-Id", "")
                if not ID.fullmatch(key):
                    raise Problem(400, "图片编号无效。")
                if self.headers.get_content_type() not in ("image/jpeg", "image/png", "image/webp"):
                    raise Problem(415, "请上传 JPEG、PNG 或 WebP 图片。")
                if not app.processing.acquire(blocking=False):
                    raise Problem(429, "正在接收其他照片，请稍后重试。")
                try:
                    photo = prepare(self.body(MAX_BYTES), self.headers.get("X-Note", ""))
                    # If the desktop ended this session during the upload, discard the bytes.
                    with app.auth.lock:
                        app.auth.verify(token)
                        entry = app.store.add(key, photo)
                        print("已接收", app.store.root / entry["file"], flush=True)
                    return self.reply(201, {"ok": True, "id": key})
                finally:
                    app.processing.release()
        raise Problem(404, "页面不存在。")

    def do_GET(self):
        try:
            self.route()
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            print("请求处理失败，错误类型", type(exc).__name__, flush=True)
            self.reply(500, {"error": "处理失败，请检查电脑端磁盘空间或重试。"})

    do_POST = do_GET


class Listener(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, app, desktop=False, networks=()):
        self.desktop, self.app, self.networks = desktop, app, networks
        self.hosts = ({"127.0.0.1:" + str(address[1]), "localhost:" + str(address[1])}
                      if desktop else {app.mobile_host})
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(address, Handler)

    def server_bind(self):
        # Avoid local hostname resolution on disconnected networks.
        from socketserver import TCPServer
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def verify_request(self, request, client_address):
        addr = ipaddress.ip_address(client_address[0])
        if addr.is_loopback or any(addr in net for net in self.networks):
            return True
        if self.networks and not self.app.wrong_subnet.is_set():
            self.app.wrong_subnet.set()
            print("手机入口拒绝了一次不同网段的连接，请检查 Wi-Fi 和所选网卡。", flush=True)
        return False

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(45)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Avoid logging client details or incomplete request data.
        pass
# ---- launch.py ----
"""WSL2 friendly launcher. Runs in foreground, with no persistent network changes."""
import argparse
from contextlib import ExitStack
import errno
import fcntl
import ipaddress
import json
import os
import platform
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser


IS_WSL = "microsoft" in platform.release().lower()
NODE = shutil.which("node.exe") or "/mnt/c/Program Files/nodejs/node.exe"
LAN = tuple(map(ipaddress.ip_network, ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")))
# Keep node arguments ASCII on Windows, even when the adapter name is localized.
RELAY = RELAY.replace("无线", r"\u65e0\u7ebf")


def run_info(command):
    try:
        return subprocess.run(command, check=True, timeout=8, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def candidates(rows):
    addresses = []
    for row in rows:
        net = ipaddress.ip_interface(row["address"])
        if net.version == 4 and any(net.network.subnet_of(zone) for zone in LAN):
            addresses.append((0 if row.get("wifi") else 1, net))
    return [addr for _, addr in sorted(addresses, key=lambda v: v[0])]


def linux_addresses():
    rows = []
    for link in json.loads(run_info(["ip", "-j", "-4", "address", "show", "up"]) or "[]"):
        name = link["ifname"]
        if re.match(r"^(lo|docker|br-|veth|wg|tun|tap|tailscale)", name):
            continue
        for addr in link.get("addr_info", []):
            if addr.get("scope") == "global":
                rows.append({"address": f"{addr['local']}/{addr['prefixlen']}", "wifi": name.startswith("wl")})
    return candidates(rows)


def windows_addresses():
    if IS_WSL and Path(NODE).is_file():
        return candidates(json.loads(run_info([NODE, "-e", RELAY, "list"]) or "[]"))
    return []


def network(mode, requested, wsl_mode, linux, windows):
    if mode == "local":
        return "local", ipaddress.ip_interface("127.0.0.1/8")
    if requested:
        linux = [x for x in linux if str(x.ip) == requested]
        windows = [x for x in windows if str(x.ip) == requested]
    if mode == "auto":
        # Prefer Windows' physical Wi-Fi adapter even when WSL mirrors it.
        # A working localhost console says nothing about inbound WSL access.
        if wsl_mode != "native" and windows:
            mode = "bridge"
        elif wsl_mode in ("native", "mirrored") and linux:
            mode = "direct"
        else:
            raise RuntimeError("无法确认 Windows 局域网地址。请检查 WSL 互操作、Windows Node.js 或使用 --mode local 先自测。")
    options = linux if mode == "direct" else windows
    if not options:
        raise RuntimeError("没有匹配的局域网 IPv4 地址，请确认 Wi-Fi 连接或添加 --diagnose 参数。")
    return mode, options[0]


def stop_bridge(child):
    try:
        child.stdin.close()
        child.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    child.stdout.close()


def bridge(stack, interface, port, inside):
    child = subprocess.Popen([NODE, "-e", RELAY, str(interface), str(port), str(inside)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    stack.callback(stop_bridge, child)
    line = b""
    with selectors.DefaultSelector() as sel:
        sel.register(child.stdout, selectors.EVENT_READ)
        if sel.select(22):
            line = child.stdout.readline().strip()
    if line != b"READY":
        why = {b"ERROR LOOPBACK": "Windows 未能访问 WSL localhost，请检查 localhostForwarding。",
               b"ERROR LAN": "Windows 本机无法访问二维码对应地址，请检查所选网卡或通过 --ip 指定 Wi-Fi 地址。",
               b"ERROR EACCES": "Windows 拒绝监听这个端口，请检查端口权限或用 --port 8876 换端口。",
               b"ERROR EADDRINUSE": "Windows 手机端口已被占用，请用 --port 换端口。"}.get(
               line, "Windows 临时转发启动失败，请检查 Windows Node.js 和网络设置。")
        raise RuntimeError(why)
    return child


def serve(stack, listener):
    stack.callback(listener.server_close)
    thread = threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    thread.start()
    stack.callback(listener.shutdown)


def listen(stack, app, host, port, option, **settings):
    try:
        listener = Listener((host, port), app, **settings)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise RuntimeError(f"端口 {port} 已占用，请停止原服务或用 {option} 指定其他端口。") from None
        if exc.errno == errno.EADDRNOTAVAIL:
            raise RuntimeError(f"电脑地址 {host} 已不可用，请用 --diagnose 检查当前网卡。") from None
        raise
    serve(stack, listener)


def open_console(url):
    if IS_WSL:
        ps = shutil.which("powershell.exe") or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
        if Path(ps).is_file():
            try:
                # Only called with a loopback URL generated by this script.
                subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command",
                                "$ErrorActionPreference='Stop'; Start-Process '" + url + "'"],
                               check=True, timeout=12, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except (OSError, subprocess.SubprocessError):
                pass
    try:
        return webbrowser.open_new_tab(url)
    except (webbrowser.Error, OSError):
        return False


def photo_folder(raw):
    """Keep relative paths relative to the caller, including through start.sh."""
    value = str(raw)
    if not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("请用 --dir 指定有效的照片目录。")
    if re.match(r"^[A-Za-z]:", value):
        if not re.match(r"^[A-Za-z]:[\\/]", value):
            raise ValueError("Windows 路径须含盘符和斜杠，建议使用 --dir 'D:/photos'。")
        converted = run_info(["wslpath", "-u", value]) if IS_WSL else ""
        if not converted.startswith("/"):
            raise ValueError(f"无法访问 {value[:2]} 盘，请检查挂载，或用 --dir 指定 Linux 目录。")
        value = converted
    if value.startswith("\\\\"):
        raise ValueError("请先挂载共享目录，再用 --dir 指定 Linux 路径。")
    path = Path(value).expanduser().absolute()
    if path.is_symlink():
        raise ValueError("照片目录不能是符号链接。")
    if path.exists() and not path.is_dir():
        raise ValueError(f"照片目录指向了普通文件，请更换 --dir 路径：{path}")
    return path


def load_pillow():
    try:
        from PIL import Image
    except (ImportError, OSError):
        raise RuntimeError("缺少可用的 Pillow。完整项目可运行 ./start.sh，单文件可运行 uv run --script receive.py。") from None
    return Image.__version__


def parse_args():
    p = argparse.ArgumentParser(
        description="手机扫码传照片。启动后打开电脑控制台，按 Ctrl+C 停止。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
        epilog="""常用命令
  python3 receive.py
  python3 receive.py --mode bridge --code 583926 --dir ./received
  python3 receive.py --dir 'D:/我的照片'
  python3 receive.py --diagnose""",
    )
    p.add_argument("--code", "--access-code", metavar="PIN", help="手动设置并保存六位配对码，省略则沿用上次的码，首次随机生成")
    p.add_argument("--dir", "--output-dir", dest="folder", default=HERE / "uploads", metavar="PATH",
                   help="保存目录，默认脚本旁的 uploads，支持 WSL 挂载的 Windows 盘符")
    p.add_argument("--no-open", action="store_true", help="仅打印控制台链接，不打开浏览器")
    p.add_argument("--diagnose", action="store_true", help="检查依赖、网络和保存路径，不启动服务")
    net = p.add_argument_group("网络设置")
    net.add_argument("--mode", choices=("auto", "bridge", "direct", "local"), default="auto",
                     help="auto 自动选择（WSL 优先 Windows 转发），bridge 强制转发，direct 直连，local 仅本机测试")
    net.add_argument("--ip", help="多网卡时指定电脑的 Wi-Fi IPv4 地址")
    net.add_argument("--port", type=int, default=8766, help="手机访问端口，默认 8766")
    net.add_argument("--desk-port", type=int, default=8765, help="电脑控制台端口，默认 8765")
    net.add_argument("--bridge-port", type=int, default=18766, help="Windows 转发目标端口，默认 18766")
    args = p.parse_args()
    if args.code is not None and not re.fullmatch(r"[0-9]{6}", args.code):
        p.error("--code 应为六位数字，如 075321")
    if args.ip is not None:
        try:
            ipaddress.IPv4Address(args.ip)
        except ValueError:
            p.error("--ip 需要电脑的 IPv4 地址，如 192.168.1.23")
        if args.mode == "local":
            p.error("--mode local 只使用本机回环地址，请去掉 --ip。")
    ports = [args.port, args.desk_port, args.bridge_port]
    if not all(1024 <= n <= 65535 for n in ports) or len(set(ports)) != len(ports):
        p.error("三个端口必须不同，范围为 1024 到 65535。")
    args.folder = photo_folder(args.folder)
    return args


def diagnose(args, wsl_mode, linux, windows):
    print("保存位置", args.folder)
    parent = args.folder
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        print("目录不可写，请更换 --dir。")
    try:
        print("Pillow 版本", load_pillow())
    except RuntimeError as exc:
        print(exc)
    if IS_WSL and args.mode in ("auto", "bridge") and not Path(NODE).is_file():
        print("找不到 Windows node.exe，无法使用 bridge。")
    try:
        mode, interface = network(args.mode, args.ip, wsl_mode, linux, windows)
    except RuntimeError as exc:
        print(exc)
    else:
        if mode == "local":
            print("仅本机测试，手机无法访问。")
        else:
            print(f"预计使用 {mode}，手机入口 http://{interface.ip}:{args.port}/")
    print("仅检查配置，未开启服务或测试手机连通性。")


def main():
    args = parse_args()
    os.umask(0o077)
    if args.mode == "local":
        wsl_mode, linux, windows = "local", [], []
    else:
        wsl_mode = (run_info(["wslinfo", "--networking-mode"]).lower() or "unknown") if IS_WSL else "native"
        linux = linux_addresses()
        windows = windows_addresses() if args.mode in ("auto", "bridge") else []
    if args.diagnose:
        if args.mode != "local":
            print("网络模式", wsl_mode, "   Linux 地址", ", ".join(str(x.ip) for x in linux) or "未检测到")
        if windows:
            print("Windows 地址", ", ".join(str(x.ip) for x in windows))
        diagnose(args, wsl_mode, linux, windows)
        return
    load_pillow()
    mode, interface = network(args.mode, args.ip, wsl_mode, linux, windows)
    dest = args.folder
    with ExitStack() as stack:
        # Lock the project directory, without creating a persistent PID file.
        fd = os.open(HERE, os.O_RDONLY)
        stack.callback(os.close, fd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("此目录的接收助手已在运行。") from None
        try:
            app = App(dest, f"{interface.ip}:{args.port}", args.code)
        except PermissionError:
            raise RuntimeError(f"无法读写 {dest}，请检查目录权限或更换 --dir。") from None
        # Allow connectivity checks, but reject pairing until the saved PIN is loaded.
        app.auth.set_paused(True)
        listen(stack, app, "127.0.0.1", args.desk_port, "--desk-port", desktop=True)
        child = None
        if mode == "bridge":
            temp = stack.enter_context(ExitStack())
            try:
                listen(temp, app, "127.0.0.1", args.bridge_port, "--bridge-port")
                child = bridge(temp, interface, args.port, args.bridge_port)
                print("自检通过：Windows 可通过二维码地址访问手机入口，等待手机连接。")
            except (OSError, RuntimeError) as exc:
                temp.close()
                # Only fall back on the exact same mirrored address. Never
                # advertise a private WSL NAT adapter as a LAN address.
                shared = next((item for item in linux if item.ip == interface.ip), None)
                if args.mode != "auto" or wsl_mode != "mirrored" or not shared:
                    raise
                print("Windows 转发不可用，改用同地址的 WSL 直连。原因", exc)
                mode, interface = "direct", shared
        if mode != "bridge":
            nets = (interface.network,) if mode == "direct" else ()
            listen(stack, app, str(interface.ip), args.port, "--port", networks=nets)
        try:
            app.auth.remember(HERE / ".pairing-code", override=args.code is not None)
        except OSError as exc:
            raise RuntimeError("无法读写脚本目录下的 .pairing-code，请检查目录权限。") from exc
        app.mode = mode
        app.auth.set_paused(False)
        if mode == "local":
            print("本机自测模式。请在电脑的另一标签页模拟手机，手机无法访问回环地址。")
        print("\n电脑控制台（按 Ctrl 点击下面链接，仅限本人打开，切勿转发）")
        console = f"http://127.0.0.1:{args.desk_port}/#{app.auth.desk}"
        print(console)
        print("\n手机入口", app.url, "   连接方式", mode)
        print("照片目录", dest)
        print("请只在可信网络中传输允许分享的照片。保持终端打开，按 Ctrl+C 停止。", flush=True)
        if not args.no_open and not open_console(console):
            print("未能自动打开浏览器，请手动打开上方电脑控制台链接。", flush=True)
        while True:
            time.sleep(0.75)
            if child and child.poll() is not None:
                raise RuntimeError("Windows 转发已退出，请重新启动服务。")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        print("\n接收服务已关闭，已保存的照片保留在本地。")
    except (RuntimeError, ValueError, OSError) as err:
        print("启动失败", str(err), file=sys.stderr)
        sys.exit(1)
