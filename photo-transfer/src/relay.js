// Temporary Windows-side TCP forwarder for WSL2. No firewall/registry changes.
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
