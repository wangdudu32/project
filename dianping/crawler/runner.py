import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

from loguru import logger

from crawler.app import DeviceConnectionError, connect, disconnected_device, launch_app, wait_for_same_device
from crawler.reviews import crawl
from crawler.shop import normalize_shop_name, open_verified_shop
from crawler.storage import JsonlWriter, SavedReviews, live_export


@dataclass(frozen=True)
class ShopResult:
    exit_code: int
    path: Path | None
    count: int
    error: str | None = None
    pending: int = 0


def slugify(name: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fa5]+", "_", name).strip("_") or "shop"


def _crawl_with_recovery(shop, device, months, ignore_time, writer):
    serial = device
    pinned_title = None
    query = normalize_shop_name(shop)
    while True:
        try:
            d = connect(serial)
            serial = serial or getattr(d, "serial", None)
            launch_app(d)
            opened = open_verified_shop(d, shop)
            title = normalize_shop_name(opened.displayed_title)
            if pinned_title and title != pinned_title:
                raise ValueError(f"恢复后打开的门店「{title}」与原门店「{pinned_title}」不同")
            pinned_title = title
            stored_shop = writer.saved.shop
            if stored_shop:
                saved_name = normalize_shop_name(stored_shop)
                same_legacy_name = query.startswith(saved_name) and query in title
                if saved_name not in (title, query) and not same_legacy_name:
                    raise ValueError(f"进度文件的门店「{stored_shop}」与当前门店「{title}」不匹配")
            crawl(d, stored_shop or opened.name, months=months, ignore_time=ignore_time, writer=writer)
            return
        except Exception as exc:
            if isinstance(exc, DeviceConnectionError):
                serial = serial or exc.serial
            if not disconnected_device(exc, serial):
                raise
            if writer.progress_items():
                writer.flush()
                logger.info("断线进度已保存到 {}", writer.path)
            writer.restart_pass()
            wait_for_same_device(serial)


def run_shop(shop: str, *, device: str | None = None, months: int = 6, ignore_time: bool = False,
             out: Path | None = None, resume: Path | None = None, checkpoint: Path | None = None,
             debug: bool = False, live_path: Path | None = None) -> ShopResult:
    out = out or Path("output") / f"{slugify(shop)}.json"
    checkpoint = checkpoint or out.with_name(f"{out.stem}.{uuid4().hex}.partial{out.suffix}")
    if live_path is not None:  # Batch holds the public output lock until it publishes the ready file.
        return _collect(shop, device, months, ignore_time, out, resume, JsonlWriter(str(checkpoint), live_path), debug)
    with live_export(out, checkpoint, resume) as export:
        result = _collect(shop, device, months, ignore_time, out, resume, JsonlWriter(str(checkpoint), export.path), debug)
        if result.exit_code == 0:
            export.finish()
        return result


def _collect(shop, device, months, ignore_time, out, resume, writer, debug) -> ShopResult:
    checkpoint = Path(writer.path)
    try:
        if resume is not None:
            if resume.resolve() == out.resolve() or (out.exists() and resume.samefile(out)):
                raise ValueError("--resume 与 --out 必须是不同文件")
            saved = SavedReviews.load(resume, months=months, ignore_time=ignore_time, today=date.today())
            if saved.shop:
                query, saved_name = normalize_shop_name(shop), normalize_shop_name(saved.shop)
                if query not in saved_name and saved_name not in query:
                    raise ValueError(f"进度文件来自「{saved.shop}」，与门店「{shop}」不匹配")
            writer.saved = saved
            writer.flush()
            previews = sum(bool(row.get("review_text_truncated")) for row in saved.rows)
            logger.info("已载入 {} 条旧评论，其中 {} 条待核对全文。", len(saved.rows), previews)
        _crawl_with_recovery(shop, device, months, ignore_time, writer)
        writer.flush(final=True)
        os.replace(checkpoint, out)
        return ShopResult(0, out, len(writer.items))
    except KeyboardInterrupt:
        exit_code = 130
        error = None
    except Exception as exc:
        exit_code = 1
        error = str(exc).strip() or type(exc).__name__
        if debug:
            logger.opt(exception=True).debug("采集「{}」失败。{}", shop, error)

    if writer.items:
        writer.flush()
    if checkpoint.is_file():
        rows = writer.progress_items()
        pending = sum(bool(row.get("review_text_truncated")) for row in rows)
        logger.debug("进度已写入 {}，{} 条", checkpoint, len(rows))
        return ShopResult(exit_code, checkpoint, len(rows), error, pending)
    if resume and writer.saved.rows:
        logger.debug("已有进度保存在 {}", resume)
        return ShopResult(exit_code, resume, len(writer.saved.rows), error,
                          sum(bool(row.get("review_text_truncated")) for row in writer.saved.rows))
    return ShopResult(exit_code, None, 0, error)
