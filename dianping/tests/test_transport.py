import json
import sys
from dataclasses import replace
from datetime import date
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from adbutils.errors import AdbError
from uiautomator2.exceptions import ConnectError

import dianping_selectors as S
import main
from crawler import app, runner
from crawler.parser import parse_review_page
from crawler.reviews import crawl_subtab
from crawler.shop import OpenedShop


FIXTURE = Path(__file__).with_name("fixtures") / "review_card_sample.xml"


@pytest.mark.parametrize("recovers", [True, False])
def test_response_lost_after_swipe_keeps_the_same_position_and_progress(tmp_path, monkeypatch, recovers):
    xml = FIXTURE.read_text().replace('text="一般"', 'text="较差"').replace('text="还可以"', 'text="很糟糕"')
    xml = xml.replace('text="3"', 'text="2"').replace('text="全文"', 'text="收起"').replace("最后…", "最后办好了。")
    end = parse_review_page(xml)
    first = replace(end, cards=end.cards[:1], end_reached=False)

    class Device:
        reads = 0
        swipes = 0

        def swipe(self, *args):
            self.swipes += 1
            assert self.swipes == 1

        def dump_hierarchy(self):
            self.reads += 1
            if self.reads == 1 or not recovers:
                raise RemoteDisconnected("Remote end closed connection without response")
            if self.reads == 2:
                raise AdbError("device 'paired-phone' not found")
            return xml

    def crawl(d, shop, *, months, ignore_time, writer):
        writer.append({"filter_tab": "中评", "user_name": "已采集的中评"})
        _, complete = crawl_subtab(d, first, shop, "差评", months, ignore_time, writer, set(), date(2026, 11, 20))
        assert complete

    path = tmp_path / "result.json"
    previous = [{"review_text": "上次完整结果"}]
    path.write_text(json.dumps(previous), encoding="utf-8")
    device = Device()
    sleeps = []
    monkeypatch.setattr(app.time, "sleep", sleeps.append)
    monkeypatch.setattr(sys, "argv", ["main.py", "--shop", "示例店", "--all", "--out", str(path)])
    monkeypatch.setattr(runner, "connect", lambda _: device)
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", lambda _, name: OpenedShop(name, name))
    monkeypatch.setattr(runner, "crawl", crawl)

    assert main.main() == (0 if recovers else 1)
    assert device.swipes == 1
    partials = list(tmp_path.glob("*.partial.json"))
    if recovers:
        assert not partials and device.reads == 3
        assert sleeps[1:] == list(app._RETRY_DELAYS[:2])
        rows = json.loads(path.read_text())
        assert [r["user_name"] for r in rows] == ["已采集的中评", "作者甲", "匿名用户"]
    else:
        assert device.reads == len(app._RETRY_DELAYS) + 1
        assert sleeps[1:] == list(app._RETRY_DELAYS)
        assert json.loads(path.read_text()) == previous
        partial, = partials
        assert [r["user_name"] for r in json.loads(partial.read_text())] == ["已采集的中评", "作者甲"]


def test_read_recovery_continues_to_wait_for_manual_verification(monkeypatch):
    verify = f'<hierarchy><node resource-id="{S.VERIFY_POPUP_ID}" package="{S.APP_PACKAGE}"/></hierarchy>'
    ready = f'<hierarchy><node package="{S.APP_PACKAGE}"/></hierarchy>'
    frames = iter([RemoteDisconnected(), verify, ConnectionResetError(), verify, ready])

    class Device:
        def dump_hierarchy(self):
            frame = next(frames)
            if isinstance(frame, Exception):
                raise frame
            return frame

    sleeps = []
    monkeypatch.setattr(app.time, "sleep", sleeps.append)
    assert app.read_screen(Device()) == ready
    assert sleeps == [app._RETRY_DELAYS[0], app.VERIFICATION_POLL_SECONDS] * 2
    assert next(frames, None) is None


def test_selector_existence_and_wait_are_retried_as_reads(monkeypatch):
    exists = MagicMock()
    exists.__bool__.side_effect = [RemoteDisconnected(), False, False]
    device = Mock(return_value=SimpleNamespace(exists=exists))
    control = Mock()
    control.wait.side_effect = [IncompleteRead(b"", 10), True]
    sleeps = []
    monkeypatch.setattr(app.time, "sleep", sleeps.append)

    assert app.wait_for_control(device, control, timeout=4)
    assert exists.__bool__.call_count == 3 and control.wait.call_count == 2
    assert sleeps == [app._RETRY_DELAYS[0], app._RETRY_DELAYS[0]]


@pytest.mark.parametrize("requested", ["paired-phone", None])
def test_initial_connection_retries_with_the_same_serial(monkeypatch, requested):
    phone = SimpleNamespace(serial="paired-phone")
    selected = []
    attempts = []

    def select_device():
        selected.append(phone)
        return phone

    def connect(serial):
        attempts.append(serial)
        if len(attempts) == 1:
            raise ConnectError(f"device {serial} not online")
        return phone

    monkeypatch.setattr(app.adb, "device", select_device)
    monkeypatch.setattr(app.u2, "connect", connect)
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    assert app.connect(requested) is phone
    assert attempts == [phone.serial, phone.serial]
    assert len(selected) == (1 if requested is None else 0)


@pytest.mark.parametrize("error", [ValueError("invalid XML"), AdbError("device unauthorized"), KeyboardInterrupt()])
def test_other_errors_and_interrupts_propagate_immediately(monkeypatch, error):
    def read():
        raise error

    monkeypatch.setattr(app.time, "sleep", lambda _: pytest.fail("unexpected retry"))
    with pytest.raises(type(error)) as caught:
        app.retry_device_read(read)
    assert caught.value is error
