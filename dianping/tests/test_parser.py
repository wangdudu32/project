from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape
from lxml import etree
import pytest

from crawler.parser import parse_review_detail, parse_review_page

FIXTURE = Path(__file__).with_name("fixtures") / "review_card_sample.xml"
TODAY = date(2026, 11, 20)


def test_reviewer_fields_use_card_roles_and_stop_at_filter_boundary():
    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))

    assert page.end_reached
    assert page.filters["中评"].count == 2
    assert [
        (card.header.user_name, card.header.publish_time_raw, card.body.display_text)
        for card in page.cards
    ] == [
        ("作者甲", "2024年6月29日", "服务一般。"),
        ("匿名用户", "6月6日", "本次体验\n等了半小时才接待，最后…"),
    ]
    assert page.cards[0].body.tags == ("项目：洗澡",)
    assert page.cards[1].body.action == "全文"
    assert page.cards[1].body.list_position == "正文1"


def test_release_to_all_reviews_footer_excludes_the_next_category_inside_the_same_row():
    tree = etree.fromstring(FIXTURE.read_bytes())
    message = "松手后为你跳转「全部评价」"
    tree.xpath(".//node[@text='服务一般。']")[0].set("text", message)
    footer = tree.xpath(".//node[starts-with(@text,'看完啦')]")[0]
    footer.set("text", message)
    container = footer.getparent()
    container.append(container.getnext())  # The all-reviews preview is inside the footer on this layout.
    page = parse_review_page(etree.tostring(tree, encoding="unicode"))
    assert page.end_reached and [card.header.user_name for card in page.cards] == ["作者甲", "匿名用户"]
    assert page.cards[0].body.text == message


def test_view_all_can_be_beside_an_unnumbered_preview():
    xml = FIXTURE.read_text(encoding="utf-8").replace('content-desc="正文1"', '').replace(
        'text="全文" content-desc="正文"', 'content-desc="查看全部" clickable="true"',
    )
    body = parse_review_page(xml).cards[1].body
    assert body.action == "查看全部" and body.truncated
    assert body.display_text == "本次体验\n等了半小时才接待，最后…"


def _detail_xml(author, published, body):
    body = escape(body, {'"': "&quot;", "\n": "&#10;"})
    return f"""
    <hierarchy>
      <node resource-id="com.dianping.v1:id/social_new_feed_detail_picasso_layout">
        <node class="androidx.recyclerview.widget.RecyclerView">
          <node>
            <node clickable="true">
              <node>
                <node>
                  <node><node class="android.widget.TextView" text="{author}" content-desc="用户昵称{author}"/></node>
                  <node><node class="android.widget.TextView" text="{published}" content-desc="正文"/></node>
                </node>
                <node><node class="android.widget.TextView" text="{body}" /></node>
              </node>
            </node>
          </node>
          <node><node class="android.widget.TextView" text="等了半小时才接待，最后这是回复区的文字" /></node>
        </node>
        <node class="android.widget.TextView" text="友善评论，说点儿好听的" />
      </node>
    </hierarchy>
    """


def test_detail_matches_name_date_and_original_preview():
    page = parse_review_page(FIXTURE.read_text(encoding="utf-8"))
    original = page.cards[1]
    full = "等了半小时才接待，最后还是处理完了。"
    xml = _detail_xml("匿名用户", "发布于6月6日", full)
    assert parse_review_detail(xml, original, TODAY) == (full, "发布于6月6日")

    assert parse_review_detail(_detail_xml("另一位作者", "发布于6月6日", full), original, TODAY) is None
    assert parse_review_detail(_detail_xml("匿名用户", "发布于6月7日", full), original, TODAY) is None
    unrelated = "可能是上海口味最全的贝果店，这是页面上另一段更长的文字，不能写进原评论。"
    assert parse_review_detail(_detail_xml("匿名用户", "发布于6月6日", unrelated), original, TODAY) is None


def test_detail_waits_when_it_initially_renders_the_same_preview(monkeypatch):
    from crawler.reviews import ReviewCollection, _show_review

    listing = FIXTURE.read_text(encoding="utf-8")
    page = parse_review_page(listing)
    collection = ReviewCollection(TODAY)
    collection.observe(page)
    entry = collection.entries[1]
    full = "等了半小时才接待，最后还是处理完了。"
    loaded = _detail_xml("匿名用户", "发布于6月6日", full)
    frames = iter([_detail_xml("匿名用户", "发布于6月6日", entry.card.body.text), loaded, loaded, listing])

    class Device:
        def click(self, *point):
            pass

        def dump_hierarchy(self):
            return next(frames)

        def press(self, key):
            assert key == "back" and entry.card.body.text == full

    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)
    result = _show_review(Device(), page, entry, entry.card.body.detail_point, collection)

    assert result.end_reached and entry.expanded and not entry.card.body.truncated


@pytest.mark.parametrize("ending", ["。", "…"])
def test_original_detail_decides_punctuation_after_list_says_collapse(monkeypatch, ending):
    from crawler.reviews import ReviewCollection, _next_detail_point, _show_review

    body = "长评论已经展开，作者的最后一句" + ending
    listing = FIXTURE.read_text().replace("等了半小时才接待，最后…", body + "…").replace('text="全文"', 'text="收起"')
    page = parse_review_page(listing)
    col = ReviewCollection(TODAY)
    col.observe(page)
    entry = col.entries[1]
    loaded = _detail_xml("匿名用户", "发布于6月6日", body)
    frames = iter([loaded, loaded, listing])

    class Device:
        def click(self, *point):
            pass
        def dump_hierarchy(self):
            return next(frames)
        def press(self, key):
            assert key == "back"

    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)
    point = _next_detail_point(entry, entry.card.body)
    assert point == entry.card.body.detail_point
    col.observe(_show_review(Device(), page, entry, point, col))
    assert len(col.entries) == 2 and entry.card.body.text == body and entry.detail_verified
    assert _next_detail_point(entry, page.cards[1].body) is None


def test_detail_opens_its_own_view_all_before_accepting_a_longer_preview(monkeypatch):
    from crawler.reviews import ReviewCollection, _show_review

    listing = FIXTURE.read_text(encoding="utf-8")
    page = parse_review_page(listing)
    collection = ReviewCollection(TODAY)
    collection.observe(page)
    entry = collection.entries[1]
    longer = "等了半小时才接待，最后还是处理完了，整个过程…"
    full = "等了半小时才接待，最后还是处理完了，整个过程持续了一个小时。"
    preview = _detail_xml("匿名用户", "发布于6月6日", longer).replace(
        f'text="{longer}" />', f'text="{longer}" /><node text="查看全部" bounds="[700,900][900,960]"/>',
    )
    assert parse_review_detail(preview, entry.card, TODAY) is None
    loaded = _detail_xml("匿名用户", "发布于6月6日", full)
    frames = iter([preview, loaded, loaded, listing])
    clicks = []

    class Device:
        def click(self, *point):
            clicks.append(point)

        def dump_hierarchy(self):
            return next(frames)

        def press(self, key):
            assert key == "back"

    monkeypatch.setattr("crawler.reviews.time.sleep", lambda _: None)
    _show_review(Device(), page, entry, entry.card.body.detail_point, collection)
    assert clicks == [page.cards[1].body.detail_point, (800, 930)]
    assert entry.card.body.text == full and not entry.card.body.truncated


@pytest.mark.parametrize(("listed", "original"), [
    ("就这样吧...", "就这样吧..."), ("就这样吧……", "就这样吧……"), ("...", "..."),
    ("就这样吧？！", "就这样吧？！"), ("就这样吧🫠", "就这样吧🫠"), ("全文", "全文"),
    ("检查。 没有第二次了。…", "检查。\n\n没有第二次了。\n\n"),
])
def test_loaded_detail_keeps_exact_author_text_regardless_of_ending(monkeypatch, listed, original):
    from crawler import reviews

    page = parse_review_page(FIXTURE.read_text().replace("等了半小时才接待，最后…", listed))
    col = reviews.ReviewCollection(TODAY)
    col.observe(page)
    entry = col.entries[-1]
    assert entry.card.body.text == listed and entry.card.body.truncated
    loaded = _detail_xml("匿名用户", "发布于6月6日", original)
    reads = []
    def reread(d):
        reads.append(1)
        return loaded
    monkeypatch.setattr(reviews, "_read_xml", reread)
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    reviews._read_open_detail(None, loaded, entry, col)
    assert reads == [1] and entry.detail_verified
    assert entry.card.body.text == original and not entry.card.body.truncated


def test_detail_scrolls_to_check_for_an_offscreen_expansion_button(monkeypatch):
    from crawler import reviews

    page = parse_review_page(FIXTURE.read_text())
    col = reviews.ReviewCollection(TODAY)
    col.observe(page)
    entry = col.entries[-1]
    preview = entry.card.body.text
    full = "等了半小时才接待，最后拿到了检查结果..."
    def screen(text, bottom, *, header=True, folded=False):
        tree = etree.fromstring(_detail_xml("匿名用户", "发布于6月6日", text).encode())
        listing = tree.xpath(".//node[@class='androidx.recyclerview.widget.RecyclerView']")[0]
        listing.set("bounds", "[0,100][1080,1000]")
        paragraph = listing.xpath(".//node[@text=$value]", value=text)[0]
        group = paragraph.getparent()
        group.set("bounds", f"[10,200][1000,{bottom}]")
        if not header:
            nick = listing.xpath(".//node[@content-desc='用户昵称匿名用户']")[0]
            nick.getparent().remove(nick)
        if folded:
            etree.SubElement(group, "node", text="查看全部", bounds="[700,800][900,900]")
        return etree.tostring(tree, encoding="unicode")
    clipped = screen(preview, 1000)
    folded = screen(preview, 950, header=False, folded=True)
    loaded = screen(full, 850, header=False)
    frames = iter([folded, loaded, loaded])
    monkeypatch.setattr(reviews, "_read_xml", lambda d: next(frames))
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    class Device:
        def __init__(self):
            self.actions = []
        def swipe(self, *args):
            self.actions.append("scroll")
        def click(self, x, y):
            self.actions.append((x, y))
    d = Device()
    reviews._read_open_detail(d, clipped, entry, col)
    assert d.actions == ["scroll", (800, 850)]
    assert entry.detail_verified and entry.card.body.text == full


@pytest.mark.parametrize("overlay", [False, True])
def test_detail_waits_for_loading_and_keeps_folded_text_pending(monkeypatch, overlay):
    from crawler import reviews

    page = parse_review_page(FIXTURE.read_text())
    col = reviews.ReviewCollection(TODAY)
    col.observe(page)
    entry = col.entries[-1]
    tree = etree.fromstring(_detail_xml("匿名用户", "发布于6月6日", entry.card.body.text).encode())
    row = tree.xpath(".//node[@class='androidx.recyclerview.widget.RecyclerView']/node[1]")[0]
    if overlay:
        etree.SubElement(row.getparent().getparent(), "node", {"content-desc": "加载中"})
    else:
        etree.SubElement(row, "node", {"class": "android.widget.ProgressBar"})
    loading = etree.tostring(tree, encoding="unicode")
    monkeypatch.setattr(reviews, "_read_xml", lambda d: loading)
    monkeypatch.setattr(reviews.time, "sleep", lambda _: None)
    reviews._read_open_detail(None, loading, entry, col)
    assert entry.card.body.truncated and not entry.detail_verified
