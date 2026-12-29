import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from crawler import batch, runner
from crawler.shop import OpenedShop


def record(shop, text="完整正文"):
    return {"shop_name": shop, "filter_tab": "中评", "user_name": "作者", "review_text": text,
            "publish_time": "2026-11-01"}


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    phone = SimpleNamespace(serial="paired-phone")
    monkeypatch.setattr(runner, "connect", lambda serial: phone)
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", lambda _, shop: OpenedShop(shop, shop))

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["main.py", *args])
        return main.main()
    return invoke


def test_interrupt_stops_batch_and_resumes_from_its_own_checkpoint(cli, monkeypatch):
    task = Path("task.txt")
    content = "\ufeff甲店\r\n\r\n 乙店 \r\n丙店".encode("utf-8")
    task.write_bytes(content)
    directory = Path("output/task")
    directory.mkdir(parents=True)
    old = [record("乙店", "上一次完整导出")]
    (directory / "乙店.json").write_text(json.dumps(old), encoding="utf-8")
    calls = []
    selected = []

    def select(serial):
        selected.append(serial)
        return "paired-phone"

    def connect(serial):
        assert serial == "paired-phone"
        return SimpleNamespace(serial=serial)

    def crawl(d, shop, *, months, ignore_time, writer):
        assert ignore_time and months == 6
        calls.append(shop)
        if shop == "甲店":
            writer.append(record(shop))
        elif shop == "乙店":
            assert json.loads((directory / "甲店.json").read_text()) == [record("甲店")]
            if calls.count(shop) == 1:
                writer.append(record(shop, "中途保存的正文"))
                raise KeyboardInterrupt
            assert writer.saved.rows == [record(shop, "中途保存的正文")]
            writer.extend([*writer.saved.rows, record(shop, "下一条")])
        else:
            assert len(json.loads((directory / "乙店.json").read_text())) == 2
            # A shop with zero reviews is also a successful, final JSON export.

    monkeypatch.setattr(batch, "resolve_device", select)
    monkeypatch.setattr(runner, "connect", connect)
    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", str(task), "--all")
    assert cli(*args) == 130
    assert calls == ["甲店", "乙店"]
    assert json.loads((directory / "乙店.json").read_text()) == old
    assert not (directory / "丙店.json").exists()
    progress, = directory.rglob("progress.json")
    state = json.loads(progress.read_text())
    assert state["current_line"] == 3 and list(state["entries"]) == ["1", "3"]
    assert state["entries"]["3"]["status"] == "interrupted"
    assert not (directory / "批处理汇总-all.txt").exists()
    partial = progress.parent / state["entries"]["3"]["checkpoint"]
    assert json.loads(partial.read_text()) == [record("乙店", "中途保存的正文")]

    assert cli(*args) == 0
    assert calls == ["甲店", "乙店", "乙店", "丙店"]
    assert json.loads((directory / "丙店.json").read_text()) == []
    assert json.loads(progress.read_text())["current_line"] is None
    assert not partial.exists()
    assert cli(*args) == 0
    assert calls == ["甲店", "乙店", "乙店", "丙店"]
    assert selected.count(None) == 1 and task.read_bytes() == content


def test_legacy_success_and_failed_middle_shop_are_reported_and_resumed(cli, monkeypatch, capsys):
    first, second, third = "示例甲店", "示例乙店", "示例丙店"
    task = Path("task.txt")
    task.write_text(first, encoding="utf-8")
    directory = Path("output/task")
    report = directory / "批处理汇总-all.txt"
    calls = []

    def crawl(d, shop, *, writer, **kwargs):
        calls.append(shop)
        if shop == first:
            writer.extend([record(shop, f"正文 {n}") for n in range(27)])
        elif shop == second:
            if calls.count(second) == 1:
                writer.append(record(shop))
                raise RuntimeError("差评列表未读完")
            assert writer.saved.rows == [record(shop)]
            writer.extend([*writer.saved.rows, record(shop, "补全的下一条")])
        else:
            assert shop == third
            failed = json.loads(progress.read_text())["entries"]["2"]
            assert failed["status"] == "failed" and failed["error"] == "差评列表未读完"
            assert (progress.parent / failed["checkpoint"]).is_file()
            # No reviews, but the crawl completed successfully.

    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", str(task), "--device", "paired-phone", "--all")
    assert cli(*args) == 0
    first_bytes = (directory / f"{first}.json").read_bytes()
    progress, = directory.rglob("progress.json")
    state = json.loads(progress.read_text())
    # Reproduce the previous format, stopped at line 2 before the first review.
    del state["entries"]["1"]["status"]
    state["entries"]["2"] = {"shop": second, "output": f"{second}.json"}
    state["current_line"] = 2
    batch.write_json(progress, state)
    task.write_text("\n".join([first, second, third]), encoding="utf-8")
    old = [record(second, "以前的完整导出")]
    batch.write_json(directory / f"{second}.json", old)
    capsys.readouterr()

    assert cli(*args) == 1
    assert calls == [first, second, third]
    assert (directory / f"{first}.json").read_bytes() == first_bytes
    assert json.loads((directory / f"{second}.json").read_text()) == old
    assert json.loads((directory / f"{third}.json").read_text()) == []
    text = report.read_text(encoding="utf-8").strip()
    assert text in capsys.readouterr().err
    assert text.splitlines() == [
        "批处理汇总　共 3 家，成功 2 家，失败 1 家",
        f"成功  第 1 行「{first}」  27 条（沿用已有结果）",
        f"成功  第 3 行「{third}」  0 条",
        f"失败  第 2 行「{second}」  差评列表未读完（已保存 1 条完整评论）",
    ]
    assert json.loads(progress.read_text())["current_line"] is None

    assert cli(*args) == 0
    assert calls == [first, second, third, second]
    assert (directory / f"{first}.json").read_bytes() == first_bytes
    assert len(json.loads((directory / f"{second}.json").read_text())) == 2
    entry = json.loads(progress.read_text())["entries"]["2"]
    assert entry["status"] == "completed" and "error" not in entry
    assert not (progress.parent / entry["checkpoint"]).exists()
    text = report.read_text(encoding="utf-8")
    assert "成功 3 家，失败 0 家" in text and "差评列表未读完" not in text
    assert f"成功  第 3 行「{third}」  0 条（沿用已有结果）" in text


def test_batch_reports_failure_before_first_review_and_continues(cli, monkeypatch):
    shops = ["甲店", "乙店", "丙店"]
    Path("task.txt").write_text("\n".join(shops), encoding="utf-8")
    calls = []

    def open_shop(d, shop):
        calls.append(shop)
        if shop != "乙店":
            raise RuntimeError(f"无法确认「{shop}」")
        return OpenedShop(shop, shop)

    monkeypatch.setattr(runner, "open_verified_shop", open_shop)
    monkeypatch.setattr(runner, "crawl", lambda d, shop, **kw: kw["writer"].append(record(shop)))
    assert cli("--task-file", "task.txt", "--device", "paired-phone") == 1
    assert calls == shops
    directory = Path("output/task")
    assert [p.name for p in directory.glob("*.json")] == ["乙店.json"]
    assert not list(directory.rglob("*.partial.json"))
    report = (directory / "批处理汇总-6m.txt").read_text()
    assert "成功 1 家，失败 2 家" in report
    for line, shop in [(1, "甲店"), (3, "丙店")]:
        assert f"失败  第 {line} 行「{shop}」  无法确认「{shop}」" in report


@pytest.mark.parametrize("already_complete", [False, True])
def test_batch_exposes_full_records_through_a_failure_and_restart(cli, monkeypatch, already_complete):
    directory = Path("output/task")
    directory.mkdir(parents=True)
    public = directory / "示例店.json"
    ongoing = directory / "示例店.采集中.json" if already_complete else public
    old = [record("示例店", "旧的完整结果")]
    if already_complete:
        batch.write_json(public, old)
    Path("task.txt").write_text("示例店\n下家")
    first = record("示例店")
    preview = {**record("示例店", "等了好久…"), "user_name": "乙", "review_text_truncated": True}
    full = {**record("示例店", "等了好久才看完..."), "user_name": "乙"}
    third = {**record("示例店", "最后一条"), "user_name": "丙"}
    calls = []
    def crawl(d, shop, *, writer, **kwargs):
        calls.append(shop)
        if shop == "下家":
            return
        if not writer.saved.rows:
            writer.append(first)
            assert json.loads(ongoing.read_text()) == [first]
            writer.append(preview)
            writer.append(third)
            assert json.loads(ongoing.read_text()) == [first, third]
            raise RuntimeError("中评，1 条正文仍待展开（乙 2026-11-01）")
        assert writer.saved.rows == [first, preview, third]
        writer.append(first)
        assert json.loads(ongoing.read_text()) == [first, third]
        writer.append(full)
        assert json.loads(ongoing.read_text()) == [first, full, third]
        if already_complete:
            assert json.loads(public.read_text()) == old
        writer.append(third)
    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", "task.txt", "--device", "paired-phone", "--all")
    assert cli(*args) == 1
    report = (directory / "批处理汇总-all.txt").read_text()
    assert "乙 2026-11-01" in report and "已保存 2 条完整评论" in report
    assert json.loads(ongoing.read_text()) == [first, third]
    assert cli(*args) == 0 and calls == ["示例店", "下家", "示例店"]
    assert json.loads(public.read_text()) == [first, full, third]
    assert not (directory / "示例店.采集中.json").exists()


@pytest.mark.parametrize("debug", [False, True])
def test_full_stack_and_per_review_actions_only_appear_in_debug(cli, monkeypatch, capsys, debug):
    from crawler import reviews
    from crawler.parser import parse_review_page
    from datetime import date

    page = parse_review_page((Path(__file__).parent / "fixtures/review_card_sample.xml").read_text())
    def fail(d, shop, **kwargs):
        collection = reviews.ReviewCollection(date(2026, 11, 25), "中评")
        collection.observe(page)
        second = collection.entries[1]
        assert reviews._next_detail_point(second, second.card.body)
        raise RuntimeError("差评，页面显示 9 条，已读 3 条，少 6 条")

    monkeypatch.setattr(runner, "crawl", fail)
    Path("task.txt").write_text("示例店", encoding="utf-8")
    options = ["--debug"] if debug else []
    assert cli("--task-file", "task.txt", "--device", "paired-phone", *options) == 1
    log = capsys.readouterr().err
    assert "页面显示 9 条，已读 3 条，少 6 条" in log
    assert ("点击「全文」" in log) is debug
    assert ("Traceback" in log) is debug


def test_restart_after_publish_before_recording_completion(cli, monkeypatch):
    Path("task.txt").write_text("甲店\n乙店", encoding="utf-8")
    calls = []
    def crawl(d, shop, **kwargs):
        calls.append(shop)
        kwargs["writer"].append(record(shop))
    monkeypatch.setattr(runner, "crawl", crawl)
    write = batch.write_json
    def interrupt_after_publish(path, state):
        if state["current_line"] is None:
            assert Path("output/task/甲店.json").is_file()
            raise KeyboardInterrupt
        write(path, state)
    monkeypatch.setattr(batch, "write_json", interrupt_after_publish)
    args = ("--task-file", "task.txt", "--device", "paired-phone")
    assert cli(*args) == 130
    assert calls == ["甲店"]

    monkeypatch.setattr(batch, "write_json", write)
    assert cli(*args) == 0
    assert calls == ["甲店", "乙店"]
    assert not list(Path("output/task").rglob("*.ready.json"))


def test_publish_failure_keeps_ready_result_and_other_shops_can_finish(cli, monkeypatch):
    Path("task.txt").write_text("甲店\n乙店", encoding="utf-8")
    args = ("--task-file", "task.txt", "--device", "paired-phone")
    directory = Path("output/task")
    calls = []

    def crawl(d, shop, *, writer, **kwargs):
        calls.append(shop)
        writer.append(record(shop))

    copyfile = batch.shutil.copyfile
    def fail_first(src, dst):
        if src.name.startswith("1-"):
            raise OSError("无法发布第一家")
        return copyfile(src, dst)

    monkeypatch.setattr(runner, "crawl", crawl)
    monkeypatch.setattr(batch.shutil, "copyfile", fail_first)
    assert cli(*args) == 1
    assert calls == ["甲店", "乙店"]
    assert json.loads((directory / "甲店.json").read_text()) == [record("甲店")]
    assert (directory / "乙店.json").is_file()
    ready, = directory.rglob("*.ready.json")
    assert json.loads(ready.read_text()) == [record("甲店")]
    assert "无法发布第一家" in (directory / "批处理汇总-6m.txt").read_text()
    monkeypatch.setattr(batch.shutil, "copyfile", copyfile)
    assert cli(*args) == 0
    assert calls == ["甲店", "乙店"] and not ready.exists()
    assert json.loads((directory / "甲店.json").read_text()) == [record("甲店")]


def test_scope_changed_line_and_changed_output_are_rechecked(cli, monkeypatch):
    task = Path("task.txt")
    task.write_text("甲店\n乙店\n", encoding="utf-8")
    calls = []
    def crawl(d, shop, *, months, ignore_time, writer):
        calls.append((shop, months, ignore_time))
        assert not writer.saved.rows
        writer.append(record(shop, "全部" if ignore_time else "时间窗口"))
    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", str(task), "--device", "paired-phone")
    assert cli(*args) == 0
    assert cli(*args, "--all") == 0
    assert calls == [("甲店", 6, False), ("乙店", 6, False), ("甲店", 6, True), ("乙店", 6, True)]
    task.write_text("甲店\n新的门店\n", encoding="utf-8")
    assert cli(*args, "--all") == 0
    assert calls[-1] == ("新的门店", 6, True) and len(calls) == 5
    Path("output/task/甲店.json").write_text("[]", encoding="utf-8")
    assert cli(*args, "--all") == 0
    assert calls[-1] == ("甲店", 6, True) and len(calls) == 6
    assert cli(*args) == 0
    assert calls[-2:] == [("甲店", 6, False), ("新的门店", 6, False)]


def test_later_line_is_only_decoded_after_previous_result_is_written(cli, monkeypatch, capsys):
    task = Path("task.txt")
    task.write_bytes("第一家\n".encode() + b"\xff\n" + "第三家".encode())
    monkeypatch.setattr(runner, "crawl", lambda d, shop, **kw: kw["writer"].append(record(shop)))
    assert cli("--task-file", str(task), "--device", "paired-phone") == 1
    assert json.loads(Path("output/task/第一家.json").read_text()) == [record("第一家")]
    assert json.loads(Path("output/task/第三家.json").read_text()) == [record("第三家")]
    assert "成功 2 家，失败 1 家" in Path("output/task/批处理汇总-6m.txt").read_text()
    assert "第 2 行" in capsys.readouterr().err


def test_replaced_unfinished_line_never_imports_the_other_shops_partial(cli, monkeypatch):
    task = Path("task.txt")
    task.write_text("旧店", encoding="utf-8")
    calls = []
    def crawl(d, shop, *, writer, **kwargs):
        calls.append(shop)
        assert not writer.saved.rows
        writer.append(record(shop))
        if shop == "旧店":
            raise RuntimeError("采集中断")
    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", str(task), "--device", "paired-phone", "--all")
    assert cli(*args) == 1
    task.write_text("", encoding="utf-8")
    assert cli(*args) == 0
    progress, = Path("output/task").rglob("progress.json")
    assert json.loads(progress.read_text())["current_line"] is None
    assert "共 0 家，成功 0 家，失败 0 家" in Path("output/task/批处理汇总-all.txt").read_text()
    task.write_text("新店", encoding="utf-8")
    assert cli(*args) == 0
    assert calls == ["旧店", "新店"]
    assert json.loads(Path("output/task/新店.json").read_text()) == [record("新店")]


def test_name_collisions_and_repeated_lines_each_get_a_result(cli, monkeypatch):
    names = ["分店/A", "分店-A", "分店/A"]
    Path("task.txt").write_text("\n".join(names), encoding="utf-8")
    calls = []
    def crawl(d, shop, **kwargs):
        calls.append(shop)
        kwargs["writer"].append(record(shop))
    monkeypatch.setattr(runner, "crawl", crawl)
    args = ("--task-file", "task.txt", "--device", "paired-phone")
    assert cli(*args) == 0
    assert cli(*args) == 0
    assert calls == names
    directory = Path("output/task")
    files = ["分店_A.json", "分店_A.2.json", "分店_A.3.json"]
    assert [json.loads((directory / name).read_text())[0]["shop_name"] for name in files] == names


def test_single_shop_default_ignores_task_file_and_keeps_its_output_path(cli, monkeypatch):
    Path("task.txt").write_text("另一家", encoding="utf-8")
    def crawl(d, shop, *, months, ignore_time, writer):
        assert (shop, months, ignore_time) == ("单店", 6, False)
        writer.append(record(shop))
    monkeypatch.setattr(runner, "crawl", crawl)
    assert cli("--shop", "单店") == 0
    assert json.loads(Path("output/单店.json").read_text()) == [record("单店")]
    assert not Path("output/task").exists()


@pytest.mark.parametrize("options", [[], ["--shop", "  "], ["--shop", "店名", "--months", "-1"],
                                      ["--shop", "店名", "--task-file", "task.txt"],
                                      ["--task-file", "task.txt", "--out", "all.json"],
                                      ["--task-file", "task.txt", "--resume", "old.json"]])
def test_modes_and_single_shop_arguments_are_unambiguous(cli, options):
    with pytest.raises(SystemExit) as error:
        cli(*options)
    assert error.value.code == 2


def test_empty_task_missing_file_and_same_batch_lock_do_not_touch_phone(cli, monkeypatch):
    monkeypatch.setattr(batch, "resolve_device", lambda _: pytest.fail("unexpected phone access"))
    args = ("--task-file", "task.txt")
    assert cli(*args) == 1
    Path("task.txt").write_bytes(b"\xef\xbb\xbf\r\n \n")
    assert cli(*args) == 0
    Path("task.txt").write_text("一家店", encoding="utf-8")
    with batch._batch_lock(Path("output/task/.batch")):
        assert cli(*args) == 1


def test_task_file_cannot_be_its_own_shop_output(cli, monkeypatch):
    task = Path("output/名单/名单.json")
    task.parent.mkdir(parents=True)
    task.write_text("名单\n下一家", encoding="utf-8")
    calls = []
    def crawl(d, shop, *, writer, **kwargs):
        calls.append(shop)
        writer.append(record(shop))
    monkeypatch.setattr(runner, "crawl", crawl)
    assert cli("--task-file", str(task), "--device", "paired-phone") == 1
    assert calls == ["下一家"] and task.read_text() == "名单\n下一家"
    assert "门店结果路径与名单路径相同" in (task.parent / "批处理汇总-6m.txt").read_text()
