import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

import dianping_selectors as S
from crawler import app
from crawler.parser import parse_review_page
from crawler.reviews import crawl_subtab
from crawler.storage import JsonlWriter


FIXTURE = Path(__file__).with_name("fixtures") / "review_card_sample.xml"
VERIFY_NODE = f'<node resource-id="{S.VERIFY_POPUP_ID}" package="{S.APP_PACKAGE}"/>'
VERIFY = f"<hierarchy>{VERIFY_NODE}</hierarchy>"
APP = f'<hierarchy><node package="{S.APP_PACKAGE}"/></hierarchy>'


class ScreenSequence:
    def __init__(self, frames):
        self.frames = iter(frames)

    def dump_hierarchy(self):
        return next(self.frames)


def test_waits_for_the_app_after_verification_without_consuming_list_retries(monkeypatch, tmp_path):
    xml = FIXTURE.read_text().replace('text="一般"', 'text="较差"').replace('text="还可以"', 'text="很糟糕"')
    xml = xml.replace('text="3"', 'text="2"').replace('text="全文"', 'text="收起"').replace("最后…", "最后办好了。")
    end = parse_review_page(xml)
    first = replace(end, cards=end.cards[:1], end_reached=False)
    covered = xml.replace("匿名用户", "弹窗下面的旧内容").replace("</hierarchy>", VERIFY_NODE + "</hierarchy>")
    locked = '<hierarchy><node package="com.android.systemui"/></hierarchy>'

    class Device(ScreenSequence):
        swipes = 0

        def swipe(self, *args):
            self.swipes += 1
            assert self.swipes == 1

    d = Device([covered] * 12 + [locked, "<hierarchy/>", xml])
    sleeps = []
    monkeypatch.setattr(app.time, "sleep", sleeps.append)
    writer = JsonlWriter(str(tmp_path / "reviews.json"))
    writer.append({"filter_tab": "中评", "user_name": "已采集的中评"})
    _, complete = crawl_subtab(d, first, "示例店", "差评", 6, True, writer, set(), date(2026, 11, 20))

    assert complete and next(d.frames, None) is None
    assert sleeps.count(app.VERIFICATION_POLL_SECONDS) == 14
    assert [(r["filter_tab"], r["user_name"]) for r in writer.items] == [
        ("中评", "已采集的中评"), ("差评", "作者甲"), ("差评", "匿名用户"),
    ]


@pytest.mark.parametrize("initially_found", [True, False])
def test_selector_wait_rechecks_the_control_after_a_challenge(monkeypatch, initially_found):
    class Device(ScreenSequence):
        visibility = iter([False, True, False])

        def __call__(self, *, resourceId):
            assert resourceId == S.VERIFY_POPUP_ID
            return self

        @property
        def exists(self):
            return next(self.visibility)

    class Control:
        waits = []

        def wait(self, timeout):
            self.waits.append(timeout)
            return initially_found if len(self.waits) == 1 else not initially_found

    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    d = Device([VERIFY, APP])
    control = Control()
    assert app.wait_for_control(d, control, timeout=4) == (not initially_found)
    assert control.waits == [4, 4]


def test_launch_waits_before_restarting_an_app_showing_verification(monkeypatch):
    events = []

    class Device(ScreenSequence):
        def __call__(self, *, resourceId):
            assert resourceId == S.VERIFY_POPUP_ID
            return self

        @property
        def exists(self):
            return True

        def dump_hierarchy(self):
            xml = super().dump_hierarchy()
            events.append("waiting" if xml == VERIFY else "returned")
            return xml

        def app_stop(self, package):
            events.append("stop")

        def app_start(self, package):
            events.append("start")

    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    monkeypatch.setattr(app, "_dismiss_popups", lambda _: None)
    app.launch_app(Device([VERIFY, APP]))
    assert events == ["waiting", "returned", "stop", "start"]


def test_interrupt_during_verification_flushes_the_reviews_collected_so_far(tmp_path, monkeypatch):
    page = parse_review_page(FIXTURE.read_text())
    page = replace(page, cards=page.cards[:1], end_reached=False)

    class Device(ScreenSequence):
        def swipe(self, *args):
            pass

    def interrupt_while_waiting(seconds):
        if seconds == app.VERIFICATION_POLL_SECONDS:
            raise KeyboardInterrupt

    d = Device([VERIFY])
    monkeypatch.setattr(app.time, "sleep", interrupt_while_waiting)
    path = tmp_path / "progress.partial.json"
    with pytest.raises(KeyboardInterrupt):
        crawl_subtab(d, page, "示例店", "中评", 6, True, JsonlWriter(str(path)), set(), date(2026, 11, 20))
    assert [r["user_name"] for r in json.loads(path.read_text())] == ["作者甲"]
