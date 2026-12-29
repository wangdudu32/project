"use strict";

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
