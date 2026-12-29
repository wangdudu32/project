import hashlib
import json
import os
import shutil
from pathlib import Path

from loguru import logger

from crawler.app import resolve_device
from crawler.runner import ShopResult, run_shop, slugify
from crawler.storage import live_export, locked_file, write_json


def _batch_lock(directory: Path):
    return locked_file(directory / "lock", f"已有批处理正在写入 {directory.parent}")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _output_name(shop: str, line: int, used: set[str]) -> str:
    stem = slugify(shop)
    key = stem.casefold()
    if key in used:
        return f"{stem}.{line}.json"
    used.add(key)
    return f"{stem}.json"


def _completed(entry: dict, shop: str, out: Path) -> bool:
    if entry.get("status") not in (None, "completed"):
        return False
    if entry.get("shop") != shop or entry.get("output") != out.name or not entry.get("sha256"):
        return False
    try:
        return out.is_file() and _digest(out) == entry["sha256"]
    except OSError as exc:
        logger.warning("无法核对已有结果 {}，将重新处理。{}", out, exc)
        return False


def _collect_shop(shop: str, ready: Path, partial: Path, *, device: str | None, state: dict,
                  progress: Path, months: int, ignore_time: bool, debug: bool, live_path: Path) -> ShopResult:
    if ready.is_file():
        # The crawl finished before an earlier process could publish its result.
        rows = json.loads(ready.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError(f"待发布的结果应为评论 JSON 数组（{ready.name}）")
        if any(not isinstance(row, dict) or row.get("review_text_truncated") for row in rows):
            raise ValueError(f"待发布文件包含未核对的评论（{ready.name}）")
        return ShopResult(0, ready, len(rows))
    serial = resolve_device(device or state["device"])
    if state["device"] != serial:
        state["device"] = serial
        write_json(progress, state)
    return run_shop(shop, device=serial, months=months, ignore_time=ignore_time, out=ready,
                    resume=partial if partial.is_file() else None, checkpoint=partial, debug=debug, live_path=live_path)


def _publish_result(ready: Path, out: Path) -> str:
    # Keep ready until the public file and its checksum have both been committed.
    staged = ready.with_suffix(".tmp")
    shutil.copyfile(ready, staged)
    checksum = _digest(staged)
    os.replace(staged, out)
    return checksum


def _write_report(path: Path, work: Path, successes: list[str], failures: list[str]) -> None:
    total = len(successes) + len(failures)
    lines = [f"批处理汇总　共 {total} 家，成功 {len(successes)} 家，失败 {len(failures)} 家"]
    lines.extend(f"成功  {item}" for item in successes)
    lines.extend(f"失败  {item}" for item in failures)
    report = "\n".join(lines)
    logger.info("{}", report)
    staged = work / "report.tmp"
    staged.write_text(report + "\n", encoding="utf-8")
    os.replace(staged, path)
    logger.info("汇总已保存到 {}", path)


def run_batch(task_file: Path, *, device: str | None = None, months: int = 6,
              ignore_time: bool = False, debug: bool = False) -> int:
    directory = Path("output") / slugify(task_file.stem)
    metadata = directory / ".batch"
    source = str(task_file.resolve())
    window = None if ignore_time else months
    task_id = hashlib.sha256(os.fsencode(source)).hexdigest()[:16]
    scope = "all" if ignore_time else f"{months}m"
    work = metadata / f"{task_id}-{scope}"
    progress = work / "progress.json"
    report = directory / f"批处理汇总-{scope}.txt"
    if str(report.resolve()) == source:
        raise ValueError(f"汇总报告路径与名单路径相同（{report}）")

    with task_file.open("rb") as lines, _batch_lock(metadata):
        work.mkdir(exist_ok=True)
        if progress.exists():
            state = json.loads(progress.read_text(encoding="utf-8"))
        else:
            state = {"task_file": source, "months": window, "device": None, "current_line": None, "entries": {}}
        used_names = set()
        successes = []
        failures = []
        for number, raw in enumerate(lines, 1):
            try:
                shop = raw.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                message = f"第 {number} 行（无法按 UTF-8 读取店名）"
                failures.append(message)
                logger.error("{}", message)
                continue
            if not shop:
                continue

            out = directory / _output_name(shop, number, used_names)
            is_task_file = os.path.realpath(out) == source
            key = str(number)
            entry = state["entries"].get(key, {})
            job_id = f"{number}-{hashlib.sha256(shop.encode()).hexdigest()[:16]}"
            partial = work / f"{job_id}.partial.json"
            ready = work / f"{job_id}.ready.json"
            label = f"第 {number} 行「{shop}」"
            if not is_task_file and _completed(entry, shop, out):
                detail = f"{entry['count']} 条（沿用已有结果）"
            else:
                logger.info("{}，开始处理", label)
                state["current_line"] = number
                entry = {"shop": shop, "output": out.name, "checkpoint": partial.name}
                state["entries"][key] = entry
                write_json(progress, state)
                count = 0
                try:
                    if is_task_file:
                        raise ValueError(f"门店结果路径与名单路径相同（{out}）")
                    with live_export(out, partial, partial) as export:
                        if str(export.path.resolve()) == source:
                            raise ValueError(f"实时输出路径与名单路径相同（{export.path}）")
                        result = _collect_shop(shop, ready, partial, device=device, state=state, progress=progress,
                                               months=months, ignore_time=ignore_time, debug=debug, live_path=export.path)
                        count = result.count
                        if result.exit_code == 0:
                            entry["sha256"] = _publish_result(ready, out)
                            export.finish()
                except Exception as exc:
                    logger.opt(exception=True).debug("{} 处理异常", label)
                    result = ShopResult(1, None, count, str(exc).strip() or type(exc).__name__)

                if result.exit_code == 130:
                    entry.update(status="interrupted", count=count)
                    write_json(progress, state)
                    logger.warning("{} 已中断，重新运行同一条命令可续跑。", label)
                    return 130
                state["current_line"] = None
                if result.exit_code:
                    reason = result.error or f"采集退出码 {result.exit_code}"
                    entry.update(status="failed", error=reason, count=count)
                    write_json(progress, state)
                    brief = " ".join(reason.split())
                    if len(brief) > 180:
                        brief = brief[:179] + "…"
                    saved = f"（已保存 {count - result.pending} 条完整评论）" if count else ""
                    failures.append(f"{label}  {brief}{saved}")
                    logger.warning("{} 处理失败，继续下一行。{}{}", label, brief, saved)
                    continue
                entry.update(status="completed", count=count)
                write_json(progress, state)
                detail = f"{count} 条"

            successes.append(f"{label}  {detail}")
            logger.info("{} 已完成，{}，{}", label, detail, out)
            for path in (ready, partial):
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("结果已保存，清理 {} 时出错。{}", path, exc)
        # An edited list may end before a previously interrupted line.
        if state["current_line"] is not None:
            state["current_line"] = None
            write_json(progress, state)
        _write_report(report, work, successes, failures)
    return 1 if failures else 0
