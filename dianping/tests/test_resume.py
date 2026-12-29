import json
import sys
from dataclasses import replace
from datetime import date
from http.client import RemoteDisconnected
from pathlib import Path
from types import SimpleNamespace

import pytest
from adbutils.errors import AdbError
from lxml import etree

import main
from crawler import app, runner
from crawler.parser import parse_review_page, review_record
from crawler.reviews import ReviewCollection, ReviewRevisit, crawl_subtab
from crawler.shop import OpenedShop, SEARCH_KEYWORD_ID, _shop_details, _suggested_shop_point
from crawler.storage import JsonlWriter, SavedReviews


TODAY = date(2026, 11, 20)
FIXTURE = Path(__file__).with_name("fixtures") / "review_card_sample.xml"
SHOP = "示例店"
SERIAL = "paired-phone"


def record(text, *, name="作者", label="中评", preview=False):
    row = dict(shop_name=SHOP, filter_tab=label, user_name=name, publish_time="2026-06-06", review_text=text)
    if preview:
        row["review_text_truncated"] = True
    return row


def test_resume_uses_live_membership_order_and_unique_truncated_prefix(tmp_path):
    page = parse_review_page(FIXTURE.read_text())
    old, june = page.cards
    full = "等了半小时才接待，最后还是处理完了。\n另外还有一段体验。"
    saved = review_record(june, SHOP, "中评", date(2026, 6, 6))
    saved.update(review_text="本次体验\n" + full, expanded=True)
    saved.pop("review_text_truncated", None)
    # One added and one removed review leave the app's count unchanged.
    writer = JsonlWriter(str(tmp_path / "partial.json"))
    writer.saved = SavedReviews([saved, record("已删除的旧评价")])
    _, complete = crawl_subtab(None, page, SHOP, "中评", 6, True, writer, set(), TODAY)
    assert complete
    assert [r["review_text"] for r in writer.items] == [old.body.display_text, "本次体验\n" + full]
    assert writer.items[1]["expanded"] and "review_text_truncated" not in writer.items[1]
    assert writer.progress_items() == writer.items

    another = {**saved, "review_text": "本次体验\n等了半小时才接待，最后结果不一样"}
    for records in ([saved, another], [{**saved, "filter_tab": "差评"}],
                    [{**saved, "publish_time": "2026-06-05"}], [{**saved, "user_name": "同名以外"}],
                    [{**saved, "review_text_truncated": True}]):
        collection = ReviewCollection(TODAY, "中评", SavedReviews(records))
        collection.observe(page)
        assert collection.entries[1].card.body.truncated


@pytest.mark.parametrize("same_head", [True, False])
def test_reconnect_reuses_only_tabs_verified_in_this_run_with_matching_head(tmp_path, same_head):
    page = parse_review_page(FIXTURE.read_text().replace('text="全文"', 'text="收起"').replace("最后…", "最后办好了。"))
    w = JsonlWriter(str(tmp_path / "run.partial.json"))
    _, complete = crawl_subtab(None, page, SHOP, "中评", 6, True, w, set(), TODAY)
    assert complete
    w.restart_pass()
    first = page.cards[0]
    if not same_head:
        first = replace(first, header=replace(first.header, user_name="新出现的用户"))
    current = replace(page, cards=[first], end_reached=not same_head)
    # Reopening can expose the same first page before its footer has loaded.
    if same_head:
        current.cards = page.cards
    _, complete = crawl_subtab(None, current, SHOP, "中评", 6, True, w, set(), TODAY)
    assert complete is same_head
    assert [r["user_name"] for r in w.items] == (["作者甲", "匿名用户"] if same_head else ["新出现的用户"])


def test_interruption_merges_repaired_and_unvisited_rows_without_duplicating(tmp_path):
    w = JsonlWriter(str(tmp_path / "run.partial.json"))
    original = [record("开头…", preview=True), record("同日的另一条"), record("差评的正文", label="差评")]
    w.saved = SavedReviews(original)
    repaired = record("开头加上后半段")
    w.items.append(repaired)
    w.flush()
    assert json.loads(Path(w.path).read_text()) == [repaired, *original[1:]]
    w.restart_pass()
    assert not w.items and w.saved.rows == [repaired, *original[1:]]
    assert original[0]["review_text_truncated"]  # The imported source was never mutated.


def test_interrupt_during_earlier_expansion_stage_retains_longer_saved_preview(tmp_path):
    w = JsonlWriter(str(tmp_path / "run.partial.json"))
    longer = record("开头和已经看到的第二段…", preview=True)
    w.saved = SavedReviews([longer])
    w.items.append(record("开头…", preview=True))
    w.flush()
    assert json.loads(Path(w.path).read_text()) == [longer]


@pytest.mark.parametrize("first_shows_collapse", [False, True])
def test_explicit_collapse_confirms_literal_ellipsis_even_at_identical_length(first_shows_collapse):
    page = parse_review_page(FIXTURE.read_text())
    card = page.cards[1]
    confirmed = replace(card.body, action=None, action_points=(), truncated=False, collapse_visible=True)
    collection = ReviewCollection(TODAY)
    if not first_shows_collapse:
        collection.observe(page)
    collection.observe(replace(page, cards=[replace(card, body=confirmed)]))
    # The control leaves the viewport, while the last character is still an ellipsis.
    collection.observe(replace(page, cards=[replace(card, body=replace(card.body, action=None))]))
    entry = collection.entries[-1]
    assert entry.expanded and not entry.card.body.truncated and entry.card.body.text.endswith("…")


@pytest.mark.parametrize("matches", [True, False])
def test_unnumbered_review_spanning_two_screens_keeps_its_header_and_order(matches):
    page = parse_review_page(FIXTURE.read_text())
    first, second = page.cards
    text = "这是一条跨越屏幕边缘、没有正文编号的原始评论。"
    body = replace(first.body, text=text, list_position=None, clipped_at_bottom=True)
    col = ReviewCollection(TODAY)
    col.observe(replace(page, cards=[replace(first, body=body)], end_reached=False))
    after = replace(body, text=text if matches else "这是另一个人的一条完整评论。", clipped_at_bottom=False)
    col.observe(replace(page, leading_body=after, cards=[second]))
    names = [e.card.header.user_name for e in col.entries]
    assert names == ([first.header.user_name, second.header.user_name] if matches else [second.header.user_name])


def test_header_price_and_rating_do_not_consume_leading_review_body():
    root = etree.fromstring(FIXTURE.read_bytes())
    rows = root.find("node")
    rows.replace(rows[1], etree.fromstring("""
        <node><node clickable="true">
          <node class="android.widget.TextView" text="一般"/>
          <node class="android.widget.TextView" content-desc="正文" text="¥200/人"/>
          <node class="android.widget.TextView" content-desc="正文" text="通过大众点评消费"/>
        </node></node>"""))
    page = parse_review_page(etree.tostring(root, encoding="unicode"))
    assert page.leading_body.text == "服务一般。"


def test_cached_clipped_body_requires_matching_live_text_author_and_date():
    page = parse_review_page(FIXTURE.read_text())
    first = page.cards[0]
    saved = review_record(first, SHOP, "中评", date(2024, 6, 29))
    clipped = replace(first.body, clipped_at_bottom=True)
    col = ReviewCollection(TODAY, "中评", SavedReviews([saved]))
    col.observe(replace(page, cards=[replace(first, body=replace(clipped, text="另一段正文"))]))
    assert not col.entries
    col.observe(replace(page, cards=[replace(first, body=clipped)]))
    assert len(col.entries) == 1 and col.entries[0].card.body.text == saved["review_text"]


@pytest.mark.parametrize("full", ["等了半小时才接待，最后进行了处理。", "等了半小时才接待，最后…", "等了半小时才接待，最后"])
def test_inline_view_all_without_number_updates_original_entry_only(full):
    page = parse_review_page(FIXTURE.read_text())
    card = page.cards[1]
    body = replace(card.body, list_position=None, action="查看全部")
    col = ReviewCollection(TODAY)
    col.observe(replace(page, cards=[replace(card, body=body)]))
    expanded = replace(body, text=full, truncated=False, action=None)
    after = replace(page, cards=[replace(card, body=expanded)])
    col.observe_inline_expansion(col.entries[0], after)
    col.observe(after)
    assert len(col.entries) == 1 and col.entries[0].card.body.text == full
    assert col.entries[0].expanded and not col.entries[0].card.body.truncated


def test_resume_validates_even_old_rows_outside_requested_time_window(tmp_path):
    source = tmp_path / "saved.json"
    old = {**record("早期的正文"), "publish_time": "2022-01-04"}
    source.write_text(json.dumps([old, record("近半年的正文")]))
    assert len(SavedReviews.load(source, months=6, ignore_time=False, today=TODAY).rows) == 1
    source.write_text(json.dumps([{**old, "shop_name": "别的店"}, record("近半年的正文")]))
    with pytest.raises(ValueError, match="多家门店"):
        SavedReviews.load(source, months=6, ignore_time=False, today=TODAY)
    source.write_text(json.dumps([{**old, "user_name": []}]))
    with pytest.raises(ValueError, match="第 1 条"):
        SavedReviews.load(source, months=6, ignore_time=True, today=TODAY)


@pytest.mark.parametrize("mode", ["recovered", "format_changed", "interrupted", "wrong_shop"])
def test_cli_offline_resumes_only_on_original_device_and_rechecks_shop(tmp_path, monkeypatch, mode):
    old, repaired = record("原来的预览…", preview=True), record("原来的预览补上后半段")
    other = record("尚未访问的差评", label="差评")
    source, out = tmp_path / "old.partial.json", tmp_path / "new.json"
    source.write_text(json.dumps([old, other]))
    monkeypatch.setattr(sys, "argv", ["main.py", "--device", SERIAL, "--shop", SHOP, "--all",
                                      "--resume", str(source), "--out", str(out)])
    titles = []
    def open_shop(d, name):
        assert d.serial == SERIAL and name == SHOP
        branch = {"wrong_shop": "二店", "format_changed": "一\u200b店"}.get(mode, "一店") if titles else "一店"
        titles.append(SHOP + branch)
        return OpenedShop(SHOP, titles[-1])
    def crawl(d, shop, *, months, ignore_time, writer):
        assert shop == SHOP
        if len(titles) == 1:
            writer.items.append(repaired)
            def offline_read():
                raise AdbError(f"device '{SERIAL}' not found")
            app.retry_device_read(offline_read)
        assert not writer.items and writer.saved.rows == [repaired, other]
        writer.items.extend([repaired, other])
    online = SimpleNamespace(serial=SERIAL, state="device")
    alternate = SimpleNamespace(serial="another-phone", state="device")
    states = iter([[alternate], [alternate, SimpleNamespace(serial=SERIAL, state="offline")], [online]])
    waits = []
    def sleep(seconds):
        waits.append(seconds)
        if len(waits) > len(app._RETRY_DELAYS):
            partial, = [p for p in tmp_path.glob("*.partial.json") if p != source]
            assert json.loads(partial.read_text()) == [repaired, other]
            if mode == "interrupted":
                raise KeyboardInterrupt
    monkeypatch.setattr(runner, "connect", lambda serial: online if serial == SERIAL else pytest.fail(serial))
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", open_shop)
    monkeypatch.setattr(runner, "crawl", crawl)
    monkeypatch.setattr(app.adb, "list", lambda: next(states))
    monkeypatch.setattr(app.time, "sleep", sleep)

    assert main.main() == {"recovered": 0, "format_changed": 0, "interrupted": 130, "wrong_shop": 1}[mode]
    assert json.loads(source.read_text()) == [old, other]
    if mode == "interrupted":
        assert titles == [SHOP + "一店"] and waits == [*app._RETRY_DELAYS, 5]
    else:
        assert len(titles) == 2 and waits == [*app._RETRY_DELAYS, 5, 5]
    assert json.loads(out.read_text()) == [repaired, other]


def test_online_http_error_and_unauthorized_do_not_start_offline_wait(monkeypatch):
    monkeypatch.setattr(app.adb, "list", lambda: [SimpleNamespace(serial=SERIAL, state="device")])
    assert not app.disconnected_device(RemoteDisconnected(), SERIAL)
    assert not app.disconnected_device(AdbError("device unauthorized"), SERIAL)


def test_device_returning_during_fast_retry_requires_context_check(monkeypatch):
    frames = iter([AdbError(f"device '{SERIAL}' offline"), "<another_page/>"])
    def read():
        item = next(frames)
        if isinstance(item, Exception):
            raise item
        return item
    d = SimpleNamespace(serial=SERIAL, dump_hierarchy=read)
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    with pytest.raises(app.DeviceConnectionError) as exc:
        app.read_screen(d)
    assert app.disconnected_device(exc.value, SERIAL)


def test_resume_input_cannot_be_overwritten_via_an_output_alias(tmp_path, monkeypatch):
    source = tmp_path / "old.partial.json"
    original = json.dumps([record("原进度")])
    source.write_text(original)
    alias = tmp_path / "out.json"
    alias.symlink_to(source)
    monkeypatch.setattr(sys, "argv", ["main.py", "--shop", SHOP, "--resume", str(source), "--out", str(alias)])
    monkeypatch.setattr(runner, "connect", lambda _: pytest.fail("unexpected device access"))
    assert main.main() == 1
    assert alias.is_symlink() and source.read_text() == original


def test_fast_revisit_corrects_overshoot_and_moves_on_after_target_neighborhood():
    page = parse_review_page(FIXTURE.read_text())
    col = ReviewCollection(TODAY)
    col.observe(page)
    target = replace(col.entries[1], ordinal=33)
    near = replace(col.entries[0], ordinal=32)
    past = replace(col.entries[0], ordinal=25)
    revisit = ReviewRevisit([target], 109, 90)
    up = revisit.next_scroll([], 0, "中评")
    assert up[0] < up[1] and up[2] < 0.25
    down = revisit.next_scroll([(past, past.card.body)], 0, "中评")
    assert down[0] > down[1]
    adjacent = revisit.next_scroll([(near, near.card.body)], 0, "中评")
    assert abs(adjacent[0] - adjacent[1]) < 0.3
    visible = [(target, target.card.body)]
    assert revisit.next_scroll(visible, 0, "中评")
    assert revisit.next_scroll(visible, 0, "中评")
    assert revisit.next_scroll(visible, 0, "中评") is None


def test_confirm_shop_title_when_same_search_has_multiple_branches():
    xml = '<hierarchy><node clickable="true"><node class="android.widget.TextView" text="示例店·总店"/></node></hierarchy>'
    assert _shop_details(xml, SHOP, "示例店·总") == OpenedShop(SHOP, "示例店·总店")
    with pytest.raises(RuntimeError, match="详情页"):
        _shop_details(xml, SHOP, "示例店·分店")


def test_search_suggestion_opens_only_matching_merchant_card_before_detail():
    xml = f'''<hierarchy><node resource-id="{SEARCH_KEYWORD_ID}" text="示例店"/>
      <node class="androidx.recyclerview.widget.RecyclerView">
        <node clickable="true"><node class="android.widget.TextView" text="示例店·总店"/></node>
        <node clickable="true"><node class="android.widget.TextView" text="示例店·分店"/>
          <node text="13条"/></node>
        <node clickable="true"><node class="android.widget.TextView" text="示例店·总店"
          bounds="[100,600][500,700]"/><node text="1.5万条"/></node>
      </node></hierarchy>'''
    suggestion = "示例店·总店服务中心"
    assert _suggested_shop_point(xml, SHOP, suggestion) == (300, 650)
    assert _suggested_shop_point(xml, SHOP, "示例店·西店") is None
    with pytest.raises(RuntimeError, match="仍在搜索结果页"):
        _shop_details(xml, SHOP, suggestion)


def test_resume_keeps_export_name_when_saved_title_contains_zero_width_space(tmp_path, monkeypatch):
    saved_title = "示例咖啡馆C\u200bT(东街店)"
    query = "示例咖啡馆CT(东街店)"
    source, out = tmp_path / "saved.json", tmp_path / "result.json"
    row = {**record("已经核对的正文"), "shop_name": saved_title}
    source.write_text(json.dumps([row]), encoding="utf-8")
    monkeypatch.setattr(runner, "connect", lambda _: SimpleNamespace(serial=SERIAL))
    monkeypatch.setattr(runner, "launch_app", lambda _: None)
    monkeypatch.setattr(runner, "open_verified_shop", lambda d, shop: OpenedShop(query, query))
    def crawl(d, shop, *, writer, **kwargs):
        assert shop == saved_title
        writer.extend(writer.saved.rows)
    monkeypatch.setattr(runner, "crawl", crawl)

    assert runner.run_shop(query, device=SERIAL, resume=source, out=out, ignore_time=True).exit_code == 0
    assert json.loads(out.read_text()) == [row]


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("hidden_in_result", [False, True])
def test_shop_title_ignores_only_zero_width_space_on_either_screen(native, hidden_in_result):
    query = "示例咖啡馆"
    result = query + ("C\u200bT" if hidden_in_result else "CT") + "·精品"
    title = query + ("CT" if hidden_in_result else "C\u200bT") + "·精品咖啡·手工甜品(东街店)0"
    resource_id = "com.dianping.v1:id/poi_title" if native else ""
    xml = (f'<hierarchy><node clickable="true"><node class="android.widget.TextView" resource-id="{resource_id}" '
           f'text="{title}"/></node></hierarchy>')
    assert _shop_details(xml, query, result) == OpenedShop(title if native else query, title)
    assert _shop_details(xml, query + "CT", result).displayed_title == title
    with pytest.raises(RuntimeError, match="详情页"):
        _shop_details(xml, query, result + "咖啡·手工甜品(其他分店)")
