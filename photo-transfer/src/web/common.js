"use strict";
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
