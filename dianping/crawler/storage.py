import errno
import json
import os
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from loguru import logger

from crawler.parser import normalized_text, preview_stem
from crawler.timefilter import is_within_window


def write_json(path: Path, data) -> None:
    staged = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    tmp = staged.open("x", encoding="utf-8")
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


@contextmanager
def locked_file(path: Path, busy: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise ValueError(busy) from exc
            raise
        yield lock


@dataclass
class LiveExport:
    final: Path
    path: Path
    lock: BinaryIO
    owners: dict[str, str]

    def save_owners(self) -> None:
        self.lock.truncate(0)
        self.lock.write(json.dumps(self.owners, ensure_ascii=False).encode("utf-8"))
        self.lock.flush()

    def finish(self) -> None:
        # Call only after the complete store has been published to final.
        if self.path != self.final:
            self.path.unlink(missing_ok=True)
        self.owners.pop(self.path.name, None)
        self.owners.pop(self.final.name, None)
        self.save_owners()


@contextmanager
def live_export(out: Path, checkpoint: Path, resume: Path | None):
    # Remember who owns an unfinished public file, including across process restarts.
    with locked_file(out.with_name(f".{out.name}.lock"), f"已有采集正在写入 {out}") as lock:
        lock.seek(0)
        try:
            owners = json.loads(lock.read() or b"{}")
        except ValueError:
            owners = {}  # A torn ownership marker must never authorize replacing an old result.
        if not isinstance(owners, dict):
            owners = {}
        prior = str(resume.resolve()) if resume and resume.is_file() else ""
        path = out
        if path.exists() and owners.get(path.name) != prior:
            path = out.with_name(f"{out.stem}.采集中{out.suffix}")
            suffix = 1
            while path.exists() and owners.get(path.name) != prior:
                suffix += 1
                path = out.with_name(f"{out.stem}.采集中.{suffix}{out.suffix}")
        if resume and (path.resolve() == resume.resolve() or (path.exists() and resume.exists() and path.samefile(resume))):
            raise ValueError("续跑来源和实时输出必须是不同文件")
        export = LiveExport(out, path, lock, owners)
        owners[path.name] = str(checkpoint.resolve())
        export.save_owners()
        if path != out:
            logger.info("本轮完整评论将逐条写入 {}", path)
        yield export


@dataclass
class CheckedTab:
    context: tuple
    rows: list[dict]
    keys: set[tuple[str, str, str]]


class SavedReviews:
    """Index an earlier export by category, author and publication date, then verify the body."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.by_author_date = defaultdict(list)
        self.shop = rows[0]["shop_name"] if rows else None
        for i, row in enumerate(rows):
            self.by_author_date[self._key(row)].append(i)

    @staticmethod
    def _key(row):
        return row["filter_tab"], row["user_name"], row.get("publish_time") or row.get("publish_time_raw")

    @classmethod
    def load(cls, path: Path, *, months: int, ignore_time: bool, today: date):
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError("进度文件应为评论 JSON 数组")
        shop = None
        eligible = []
        for i, row in enumerate(rows, 1):
            if (not isinstance(row, dict) or row.get("filter_tab") not in ("中评", "差评")
                    or any(not isinstance(row.get(k), str) or not row[k].strip()
                           for k in ("shop_name", "user_name", "review_text"))
                    or any(row.get(k) is not None and not isinstance(row[k], str)
                           for k in ("publish_time", "publish_time_raw"))
                    or not isinstance(row.get("review_text_truncated", False), bool)):
                raise ValueError(f"进度文件第 {i} 条评论格式错误")
            if shop and shop != row["shop_name"]:
                raise ValueError("进度文件包含多家门店")
            shop = row["shop_name"]
            published = date.fromisoformat(row["publish_time"]) if row.get("publish_time") else None
            if ignore_time or is_within_window(published, months, today=today):
                eligible.append(row)
        saved = cls(eligible)
        saved.shop = shop
        return saved

    def match(self, label, author, published, text, truncated) -> int | None:
        value = normalized_text(text)
        prefix = preview_stem(value) if truncated else value
        if not prefix:
            return None
        matches = []
        for i in self.by_author_date.get((label, author, published), ()):
            row = self.rows[i]
            old = normalized_text(row["review_text"])
            old_prefix = preview_stem(old)
            if old == value or (published and (
                    (truncated and old.startswith(prefix)) or
                    (row.get("review_text_truncated") and old_prefix and value.startswith(old_prefix)))):
                matches.append(i)
        return matches[0] if len(matches) == 1 else None

    def match_record(self, row):
        return self.match(*self._key(row), row["review_text"], row.get("review_text_truncated", False))


class JsonlWriter:
    def __init__(self, path: str, live_path: Path | None = None):
        self.path = path
        self.live_path = live_path
        self._published: list[dict] | None = None
        self.items: list[dict] = []
        self.saved = SavedReviews([])
        self.confirmed_tabs: set[str] = set()
        self.checked_tabs: dict[str, CheckedTab] = {}
        parent = os.path.dirname(path)
        if parent:
            Path(parent).mkdir(parents=True, exist_ok=True)

    def append(self, item: dict) -> None:
        self.items.append(item)
        self.flush()

    def extend(self, items: list[dict]) -> None:
        for item in items:
            self.append(item)

    def progress_items(self) -> list[dict]:
        """Keep unvisited checkpoint rows when a new pass is interrupted."""
        if not self.saved.rows:
            return self.items
        result = []
        for label in ("中评", "差评"):
            live = [row for row in self.items if row["filter_tab"] == label]
            matched = set()
            for row in live:
                i = self.saved.match_record(row)
                if i is not None:
                    matched.add(i)
                    old_text = self.saved.rows[i]["review_text"]
                    if row.get("review_text_truncated") and len(old_text) > len(row["review_text"]):
                        row = {**row, "review_text": old_text}
                result.append(row)
            if label in self.confirmed_tabs:
                continue
            result.extend(row for i, row in enumerate(self.saved.rows)
                          if row["filter_tab"] == label and i not in matched)
        return result

    def restart_pass(self) -> None:
        self.saved = SavedReviews(self.progress_items().copy())
        self.items = []
        self.confirmed_tabs.clear()

    def flush(self, *, final: bool = False) -> None:
        rows = self.items if final else self.progress_items()
        if final and any(row.get("review_text_truncated") for row in rows):
            raise ValueError("还有正文待展开，请从进度文件继续核对")
        write_json(Path(self.path), rows)
        if self.live_path is not None and not final:
            complete = [row for row in rows if not row.get("review_text_truncated")]
            if complete != self._published and (complete or self.live_path.exists()):
                write_json(self.live_path, complete)
                self._published = deepcopy(complete)
