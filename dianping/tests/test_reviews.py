import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from lxml import etree

from crawler.parser import parse_review_page
from crawler.reviews import ReviewCollection, _filter_is_applied, _next_detail_point, _select_filter, crawl_subtab
from crawler.storage import JsonlWriter, SavedReviews

FIXTURE = Path(__file__).with_name("fixtures") / "review_card_sample.xml"
TODAY = date(2026, 11, 20)


class FilterDevice:
    def __init__(self, screens):
        self.screens = screens
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))

    def dump_hierarchy(self):
        return self.screens[min(len(self.clicks), len(self.screens) - 1)]


def test_filter_relocates_after_a_missed_tap(monkeypatch):
    selected = FIXTURE.read_text(encoding="utf-8")
    all_reviews = selected.replace('text="一般"', 'text="很棒"')
    moved = all_reviews.replace("[500,120][620,192]", "[500,260][620,332]")
    device = FilterDevice([all_reviews, moved, selected])
    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)

    result = _select_filter(device, parse_review_page(all_reviews), "中评")

    assert device.clicks == [(560, 156), (560, 296)]
    assert [card.header.rating_badge for card in result.cards] == ["一般", "还可以"]


def test_filter_does_not_accept_the_same_reviews_after_a_layout_change(tmp_path, monkeypatch):
    initial = FIXTURE.read_text(encoding="utf-8")
    moved = initial.replace("[0,220][1080,450]", "[0,230][1080,460]")
    device = FilterDevice([initial, moved])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)

    with pytest.raises(RuntimeError, match="中评"):
        _select_filter(device, parse_review_page(initial), "中评")

    assert len(device.clicks) == 3
    assert (tmp_path / "output/dumps/review_filter_not_confirmed.xml").read_text() == moved


def test_filter_checks_the_count_before_accepting_an_empty_view():
    before = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    empty = replace(before, cards=[], end_reached=True)
    assert not _filter_is_applied(before, empty, "中评")
    empty.filters = {**empty.filters, "中评": replace(empty.filters["中评"], count=0)}
    assert _filter_is_applied(before, empty, "中评")


def test_filter_with_an_empty_list_and_no_badge_reaches_a_stable_start(monkeypatch):
    from crawler import reviews
    before = parse_review_page(FIXTURE.read_text())
    badge = replace(before.filters["差评"], count=None)
    empty = replace(before, filters={**before.filters, "差评": badge}, cards=[], leading_body=None,
                    end_reached=True, filter_header_visible=False)
    gestures = []
    class Device:
        def swipe(self, x, y, to_x, to_y, duration):
            gestures.append((y, to_y))

    monkeypatch.setattr(reviews, "_wait_for_list", lambda d: empty)
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    assert _filter_is_applied(before, empty, "差评")
    assert reviews._scroll_to_filter_start(Device(), empty, "差评") is empty
    assert len(gestures) == 2


def test_switching_to_bad_reviews_can_initially_show_the_seventh_review(monkeypatch):
    from crawler import reviews
    initial = parse_review_page(FIXTURE.read_text())
    card = initial.cards[0]
    def at(position):
        body = replace(card.body, list_position=f"正文{position}")
        current = replace(card, header=replace(card.header, rating_badge="很糟糕"), body=body)
        return replace(initial, cards=[current], leading_body=None, signature=(position,),
                       filter_header_visible=False, end_reached=False)

    frames = iter([at(6), at(2), at(0)])
    gestures = []
    class Device:
        def click(self, x, y):
            pass
        def swipe(self, x, y, to_x, to_y, duration):
            gestures.append((y, to_y))

    monkeypatch.setattr(reviews, "_wait_for_list", lambda d: next(frames))
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    result = _select_filter(Device(), initial, "差评")
    assert result.cards[0].body.list_position == "正文0"
    assert len(gestures) == 2 and all(y < end for y, end in gestures)


@pytest.mark.parametrize("recovered", [True, False])
def test_missing_count_restarts_only_that_category_once_in_app_order(tmp_path, monkeypatch, recovered):
    from crawler import reviews
    source = parse_review_page(FIXTURE.read_text())
    sample = source.cards[0]
    def review(name, rating):
        return replace(sample, header=replace(sample.header, user_name=name, rating_badge=rating),
                       body=replace(sample.body, text=f"{name}的正文"))
    good = replace(source, cards=[sample], filters={**source.filters, "中评": replace(source.filters["中评"], count=1)})
    cards = [review(name, "较差") for name in ("甲", "乙", "丙")]
    short = replace(source, cards=cards[2:], end_reached=True)
    reread = replace(short, cards=cards if recovered else cards[1:])
    selections = []
    def select(d, page, label):
        selections.append(label)
        return good if label == "中评" else short
    monkeypatch.setattr(reviews, "open_review_tab", lambda d: source)
    monkeypatch.setattr(reviews, "_select_filter", select)
    monkeypatch.setattr(reviews, "_wait_for_list", lambda d: short)
    rewinds = []
    def rewind(d, page, label):
        rewinds.append(label)
        return reread
    monkeypatch.setattr(reviews, "_scroll_to_filter_start", rewind)
    writer = JsonlWriter(str(tmp_path / "partial.json"))
    if recovered:
        reviews.crawl(None, "示例店", 6, True, writer)
        assert [r["user_name"] for r in writer.items] == [sample.header.user_name, "甲", "乙", "丙"]
    else:
        with pytest.raises(RuntimeError, match="差评，页面显示 3 条，已读 2 条，少 1 条"):
            reviews.crawl(None, "示例店", 6, True, writer)
        assert [r["user_name"] for r in writer.progress_items()] == [sample.header.user_name, "乙", "丙"]
    assert selections == ["中评", "差评"] and rewinds == ["差评"]
    assert (tmp_path / "partial.差评.结束页.xml").is_file()


def test_failed_subtab_with_no_reviews_preserves_previous_export(tmp_path):
    path = tmp_path / "result.json"
    previous = '[{"review_text": "已保存的主评"}]'
    path.write_text(previous, encoding="utf-8")
    xml = FIXTURE.read_text(encoding="utf-8").replace('text="一般"', 'text="很棒"')

    with pytest.raises(RuntimeError, match="中评"):
        crawl_subtab(None, parse_review_page(xml), "示例店", "中评", 6, True, JsonlWriter(str(path)), set(), TODAY)

    assert path.read_text(encoding="utf-8") == previous


def test_full_text_updates_original_record_across_overlapping_screens():
    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    collection = ReviewCollection(TODAY)
    collection.observe(page)
    collection.observe(page)
    assert len(collection.entries) == 2

    preview = page.cards[1].body
    unrelated = replace(preview, text="来自另一条评价的正文")
    collection.observe(replace(page, leading_body=unrelated, cards=[]))
    assert collection.entries[1].card.body.text == preview.text

    full = "等了半小时才接待，最后还是处理完了。"
    expanded = replace(preview, text=full, titles=(), truncated=False, action=None)
    collection.observe(replace(page, leading_body=expanded, cards=[]))
    collection.observe(page)

    assert [entry.card.body.display_text for entry in collection.entries] == [
        "服务一般。",
        f"本次体验\n{full}",
    ]


def test_public_file_is_committed_per_review_before_another_device_action(tmp_path, monkeypatch):
    from crawler import reviews, storage

    page = parse_review_page(FIXTURE.read_text())
    first, middle = page.cards
    last = replace(first, header=replace(first.header, user_name="作者丙"), body=replace(first.body, text="第三条..."))
    page = replace(page, cards=[first, middle, last])
    public = tmp_path / "示例店.json"
    checkpoint = tmp_path / "partial.json"
    writer = JsonlWriter(str(checkpoint), public)
    snapshots = []
    write = storage.write_json
    def capture(path, data):
        write(path, data)
        if path == public:
            snapshots.append([r["user_name"] for r in json.loads(public.read_text())])
    monkeypatch.setattr(storage, "write_json", capture)

    def show(d, current, entry, point, collection):
        assert snapshots == [["作者甲"], ["作者甲", "作者丙"]]
        assert json.loads(checkpoint.read_text())[1]["review_text_truncated"]
        collection.apply_detail(entry, "等了半小时才接待，最后看完了...", "发布于6月6日")
        assert snapshots[-1] == ["作者甲", "匿名用户", "作者丙"]
        raise KeyboardInterrupt  # Device lost before navigating back to the list.

    monkeypatch.setattr(reviews, "_show_review", show)
    with pytest.raises(KeyboardInterrupt):
        crawl_subtab(None, page, "示例店", "中评", 6, True, writer, set(), TODAY)
    rows = json.loads(public.read_text())
    assert not any(r.get("review_text_truncated") for r in rows)
    assert rows[1]["review_text"].endswith("看完了...") and len(snapshots) == 3
    assert json.loads(checkpoint.read_text()) == rows


@pytest.mark.parametrize("header_still_visible", [True, False])
def test_title_at_bottom_stays_pending_until_its_paragraph_appears(header_still_visible):
    root = etree.fromstring(FIXTURE.read_bytes())
    title = root.xpath(".//node[@text='本次体验']")[0]
    group = title.getparent()
    title.set("text", "恐怖医院")
    full = parse_review_page(etree.tostring(root, encoding="unicode"))
    group.remove(title.getnext())
    title.set("bounds", "[72,2330][252,2389]")
    group.set("bounds", "[30,2234][1050,2400]")
    short = parse_review_page(etree.tostring(root, encoding="unicode"))
    card = short.cards[-1]
    assert card.body.partial_group and card.body.clipped_at_bottom
    old = {"shop_name": "示例店", "filter_tab": "中评", "user_name": card.header.user_name,
           "publish_time": "2026-06-06", "review_text": "恐怖医院"}
    col = ReviewCollection(TODAY, "中评", SavedReviews([old]))
    col.observe(short)
    assert len(col.entries) == 1 and col.trailing_card.header == card.header
    next_page = full if header_still_visible else replace(full, cards=[], leading_body=full.cards[-1].body)
    col.observe(next_page)
    assert [e.card.body.display_text for e in col.entries] == ["服务一般。", "恐怖医院\n等了半小时才接待，最后…"]

    # Two distinct fully visible reviews can share the author, day and first four characters.
    group.set("bounds", "[30,1220][1050,1500]")
    title.set("bounds", "[72,1320][252,1380]")
    standalone = parse_review_page(etree.tostring(root, encoding="unicode"))
    separate = ReviewCollection(TODAY)
    separate.observe(standalone)
    separate.observe(full)
    assert [e.card.body.display_text for e in separate.entries[1:]] == ["恐怖医院", full.cards[-1].body.display_text]


def test_long_review_retries_the_same_card_and_falls_back_to_its_body():
    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    collection = ReviewCollection(TODAY)
    collection.observe(page)
    long_review = collection.entries[1]
    preview = long_review.card.body

    assert _next_detail_point(long_review, preview) == (902, 1625)
    assert _next_detail_point(long_review, preview) == (925, 1625)
    assert _next_detail_point(long_review, preview) == preview.detail_point
    assert _next_detail_point(long_review, preview) is None
    moved = replace(preview, action_points=((902, 905), (925, 905)), detail_point=(540, 740))
    assert _next_detail_point(long_review, moved) == (902, 905)

    second_stage = replace(preview, text="等了半小时才接待，最后还是等到了处理方案…", action="查看全部")
    assert _next_detail_point(long_review, second_stage) == (902, 1625)


def test_two_stage_expansion_reads_past_both_buttons(tmp_path, monkeypatch):
    first = FIXTURE.read_text(encoding="utf-8")
    short = "等了半小时才接待，最后…"
    longer = "等了半小时才接待，最后还是处理完了，整个过程…"
    full = "等了半小时才接待，最后还是处理完了，整个过程持续了一个小时。"
    second = first.replace(short, longer).replace(
        'text="全文" content-desc="正文" bounds="[880,1600][970,1650]"',
        'clickable="true" content-desc="查看全部" bounds="[780,1600][960,1650]"',
    )
    last = second.replace(longer, full).replace('content-desc="查看全部"', 'content-desc="收起"')
    device = FilterDevice([first, second, last])
    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)
    writer = JsonlWriter(str(tmp_path / "reviews.json"))

    _, complete = crawl_subtab(device, parse_review_page(first), "示例店", "中评", 6, True, writer, set(), TODAY)

    assert device.clicks == [(902, 1625), (825, 1625)]
    assert complete and len(writer.items) == 2
    assert writer.items[1]["review_text"] == "本次体验\n" + full
    assert writer.items[1]["expanded"] and not writer.items[1].get("review_text_truncated")


@pytest.mark.parametrize("recovers", [True, False])
def test_revisits_unresolved_review_and_checks_more_than_the_count(tmp_path, monkeypatch, recovers):
    from crawler import reviews

    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    card = page.cards[1]
    page.filters["中评"] = replace(page.filters["中评"], count=1)
    first = replace(page, cards=[card], end_reached=False, signature=("first",))
    end = replace(page, cards=[], end_reached=True, signature=("end",))
    full = replace(card.body, text="等了半小时才接待，最后还是处理完了。", truncated=False, action=None)
    expanded = replace(first, cards=[replace(card, body=full)])

    class Device:
        returning = False
        swipes = 0

        def swipe(self, x, start, x2, stop, duration):
            self.returning = stop > start
            self.swipes += 1

    device = Device()
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    monkeypatch.setattr(reviews, "_wait_for_list", lambda d: first if d.returning else end)
    monkeypatch.setattr(reviews, "_show_review", lambda d, p, *args: expanded if d.returning and recovers else p)
    writer = JsonlWriter(str(tmp_path / "reviews.json"))
    _, complete = crawl_subtab(device, first, "示例店", "中评", 6, True, writer, set(), TODAY)

    assert device.returning and 2 <= device.swipes <= 4
    assert complete is recovers
    assert len(writer.items) == 1
    assert writer.items[0].get("review_text_truncated", False) is not recovers
    assert writer.items[0]["review_text"] == (full.display_text if recovers else card.body.display_text)


def test_verified_full_text_can_be_identical_to_the_preview():
    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    collection = ReviewCollection(TODAY)
    collection.observe(page)
    long_review = collection.entries[1]

    original = long_review.card.body.text
    assert long_review.card.body.truncated
    collection.apply_detail(long_review, original, "发布于6月6日")
    assert long_review.detail_verified and not long_review.card.body.truncated
    assert long_review.card.body.text == original


@pytest.mark.parametrize("ignore_time", [False, True])
def test_crawl_filters_dates_and_preserves_app_order(tmp_path, monkeypatch, ignore_time):
    from crawler import reviews

    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    old, june = page.cards
    june = replace(june, body=replace(june.body, truncated=False, action=None))
    october = replace(
        june,
        header=replace(june.header, publish_time_raw="10月1日"),
        body=replace(june.body, text="这次服务一般。", list_position=None),
    )
    same_day = replace(october, body=replace(october.body, text="等了很久。"))
    unknown = replace(old, header=replace(old.header, publish_time_raw=None), body=replace(old.body, detail_point=None))
    expected = ["6月6日", "10月1日", "10月1日"]
    if ignore_time:
        expected = ["2024年6月29日", None, *expected]
    page.filters["中评"] = replace(page.filters["中评"], count=5)
    first = replace(page, cards=[old, unknown, june], end_reached=False)
    final = replace(page, cards=[june, october, same_day], end_reached=True)

    class Device:
        def swipe(self, *args):
            pass

    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    monkeypatch.setattr(reviews, "_wait_for_list", lambda _: final)
    writer = JsonlWriter(str(tmp_path / "result.json"))
    _, complete = crawl_subtab(Device(), first, "示例店", "中评", 6, ignore_time, writer, set(), TODAY)

    assert complete
    assert [item["publish_time_raw"] for item in writer.items] == expected
    assert [item["review_text"] for item in writer.items[-2:]] == ["本次体验\n这次服务一般。", "本次体验\n等了很久。"]
