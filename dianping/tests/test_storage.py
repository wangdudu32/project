import json
import sys

import pytest

from crawler import runner
from crawler.storage import JsonlWriter, live_export, write_json
from crawler.shop import OpenedShop


def test_writes_atomic(tmp_path):
    path = tmp_path / "out.json"
    w = JsonlWriter(str(path))
    w.append({"a": 1})
    w.append({"a": 2})
    w.flush()

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == [{"a": 1}, {"a": 2}]
    assert not (tmp_path / "out.json.tmp").exists()


def test_interrupted_json_write_preserves_the_previous_readable_file(tmp_path, monkeypatch):
    public = tmp_path / "商家.json"
    first = {"review_text": "已经确认的正文..."}
    write_json(public, [first])
    def interrupt(data, stream, **kwargs):
        stream.write("[{")
        assert json.loads(public.read_text()) == [first]
        raise KeyboardInterrupt
    monkeypatch.setattr(json, "dump", interrupt)
    with pytest.raises(KeyboardInterrupt):
        write_json(public, [first, {"review_text": "下一条"}])
    assert json.loads(public.read_text()) == [first]
    assert list(tmp_path.iterdir()) == [public]


def test_append_after_flush(tmp_path):
    path = tmp_path / "out.json"
    w = JsonlWriter(str(path))
    w.append({"a": 1})
    w.flush()
    w.append({"a": 2})
    w.flush()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) == 2


def test_public_json_updates_when_a_preview_in_the_same_record_is_repaired(tmp_path):
    checkpoint, public = tmp_path / "checkpoint.json", tmp_path / "商家.json"
    writer = JsonlWriter(str(checkpoint), public)
    first = {"review_text": "服务好。", "tags": []}
    second = {"review_text": "等候…", "review_text_truncated": True}
    writer.extend([first, second])
    assert json.loads(public.read_text()) == [first]
    assert json.loads(checkpoint.read_text()) == [first, second]
    second.pop("review_text_truncated")
    second["review_text"] = "等候时间长..."
    writer.flush()
    assert json.loads(public.read_text()) == [first, second]
    first["tags"].append("带图/视频")
    writer.flush()
    assert json.loads(public.read_text()) == [first, second]


def test_resumed_public_result_with_no_eligible_rows_becomes_empty(tmp_path):
    public = tmp_path / "商家.json"
    public.write_text('[{"review_text": "曾在日期范围内"}]', encoding="utf-8")
    writer = JsonlWriter(str(tmp_path / "checkpoint.json"), public)
    writer.flush()
    assert json.loads(public.read_text()) == []


def test_restart_reuses_its_own_staged_file_and_protects_other_outputs(tmp_path):
    public = tmp_path / "商家.json"
    unrelated = tmp_path / "商家.采集中.json"
    older, newer = tmp_path / "first.partial.json", tmp_path / "second.partial.json"
    write_json(public, ["上一次的完整结果"])
    write_json(unrelated, ["另一轮的进度"])
    with live_export(public, older, None) as first:
        JsonlWriter(str(older), first.path).append({"review_text": "已核对的评论。"})
        assert first.path == tmp_path / "商家.采集中.2.json"
        with pytest.raises(ValueError, match="已有采集"):
            with live_export(public, newer, older):
                pytest.fail("第二个进程不应同时写入同一店铺")
    with live_export(public, newer, older) as resumed:
        assert resumed.path == first.path
        assert json.loads(public.read_text()) == ["上一次的完整结果"]
        write_json(public, json.loads(resumed.path.read_text()))
        resumed.finish()
    assert not first.path.exists()
    assert json.loads(public.read_text()) == [{"review_text": "已核对的评论。"}]
    assert json.loads(unrelated.read_text()) == ["另一轮的进度"]


@pytest.mark.parametrize("failed", [True, False])
def test_cli_only_writes_empty_output_after_a_successful_crawl(tmp_path, monkeypatch, failed):
    import main

    path = tmp_path / "result.json"
    previous = [{"review_text": "已保存的主评"}]
    path.write_text(json.dumps(previous), encoding="utf-8")

    def crawl(*args, **kwargs):
        if failed:
            raise RuntimeError("Filter selection failed")

    monkeypatch.setattr(sys, "argv", ["main.py", "--shop", "示例店", "--out", str(path)])
    monkeypatch.setattr(runner, "connect", lambda _: object())
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", lambda _, name: OpenedShop(name, name))
    monkeypatch.setattr(runner, "crawl", crawl)

    assert main.main() == (1 if failed else 0)
    assert json.loads(path.read_text(encoding="utf-8")) == (previous if failed else [])


def test_incomplete_crawl_keeps_a_separate_checkpoint(tmp_path, monkeypatch):
    import main

    path = tmp_path / "result.json"
    previous = [{"review_text": "已保存的全文"}]
    path.write_text(json.dumps(previous), encoding="utf-8")
    preview = {"review_text": "未完整…", "review_text_truncated": True}

    def crawl(d, shop, *, months, ignore_time, writer):
        writer.append(preview)
        writer.flush()
        assert json.loads(path.read_text(encoding="utf-8")) == previous
        raise RuntimeError("Incomplete review export")

    monkeypatch.setattr(sys, "argv", ["main.py", "--shop", "示例店", "--out", str(path)])
    monkeypatch.setattr(runner, "connect", lambda _: object())
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", lambda _, name: OpenedShop(name, name))
    monkeypatch.setattr(runner, "crawl", crawl)

    assert main.main() == 1
    assert json.loads(path.read_text(encoding="utf-8")) == previous
    partial, = tmp_path.glob("*.partial.json")
    assert json.loads(partial.read_text(encoding="utf-8")) == [preview]
