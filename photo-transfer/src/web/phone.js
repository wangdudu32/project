"use strict";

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
