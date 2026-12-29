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
