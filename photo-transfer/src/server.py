"""Two distinct HTTP listeners. Only the loopback console may read photos."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
import ipaddress
import json
import re
import threading

from transfer import Albums, ID, MAX_BYTES, Pairing, Problem, prepare
from qr import png
from resources import WEB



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
