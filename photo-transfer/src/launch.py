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

from server import App, Listener
from resources import HERE, RELAY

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
