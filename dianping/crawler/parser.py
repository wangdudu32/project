import re
from dataclasses import dataclass, field
from datetime import date

from lxml import etree

from crawler.timefilter import parse_time_text
from dianping_selectors import APP_PACKAGE

RECYCLER_VIEW = "androidx.recyclerview.widget.RecyclerView"
TEXT_VIEW = "android.widget.TextView"
FILTER_LABELS = frozenset({"全部", "最新", "中评", "差评"})
MID_RATINGS = frozenset({"一般", "还可以", "还行"})
BAD_RATINGS = frozenset({"很糟糕", "较差", "差评", "很差", "不好", "不满意", "不推荐"})
RATING_LABELS = MID_RATINGS | BAD_RATINGS | {"超预期", "很棒", "推荐"}
TAG_LABELS = {"已上传消费凭证", "通过大众点评消费", "带图/视频", "已回复"}
REPLY_LABELS = {"商家回复", "商家回应", "用户追评", "作者追评", "追加评价", "追评"}
REPLY_TEXT = re.compile(r"(?:[^\n]+?[（(]商家[）)]|商家回复|用户追评|作者追评|\d+天后追评)\s*[:：]")
NUMBERED_BODY = re.compile(r"正文\d+")
PRICE_PER_PERSON = re.compile(r"[¥￥]\s*[\d,.]+\s*/\s*人")
EXPANSION_LABELS = {"全文", "展开", "展开全文", "查看全文", "查看全部"}
END_LABELS = ("看完啦", "看完了", "没有更多", "已经到底", "暂无评价", "暂无相关评价", "松手后为你跳转「全部评价」")
BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
AUTHOR = "用户昵称"
DETAIL_PAGE_ID = f"{APP_PACKAGE}:id/social_new_feed_detail_picasso_layout"

Bounds = tuple[int, int, int, int]
Point = tuple[int, int]


@dataclass(frozen=True)
class ReviewHeader:
    user_name: str
    publish_time_raw: str | None
    rating_badge: str | None
    tags: tuple[str, ...]


@dataclass(frozen=True)
class ReviewBody:
    text: str
    titles: tuple[str, ...]
    list_position: str | None
    truncated: bool
    clipped_at_bottom: bool
    detail_point: Point | None
    action: str | None
    action_points: tuple[Point, ...]
    tags: tuple[str, ...]
    metadata: tuple[str, ...]
    collapse_visible: bool = False
    partial_group: bool = False

    @property
    def display_text(self) -> str:
        return "\n".join((*self.titles, self.text))


@dataclass
class ReviewCard:
    header: ReviewHeader
    body: ReviewBody | None = None


@dataclass(frozen=True)
class ReviewDetail:
    text: str
    publish_time_raw: str | None
    action: str | None
    action_point: Point | None
    collapse_visible: bool = False
    scroll_bounds: Bounds | None = None


@dataclass(frozen=True)
class ReviewFilter:
    point: Point
    count: int | None


@dataclass
class ReviewPage:
    bounds: Bounds
    filters: dict[str, ReviewFilter]
    signature: tuple
    cards: list[ReviewCard]
    leading_body: ReviewBody | None
    end_reached: bool
    filter_header_visible: bool = False
    xml: str = field(default="", repr=False, compare=False)


def _text(node: etree._Element) -> str:
    return (node.get("text") or "").strip()


def _description(node: etree._Element) -> str:
    return node.get("content-desc") or ""


def _bounds(node: etree._Element) -> Bounds | None:
    match = BOUNDS.fullmatch(node.get("bounds") or "")
    if match is None:
        return None
    left, top, right, bottom = (int(value) for value in match.groups())
    if left >= right or top >= bottom:
        return None
    return left, top, right, bottom


def _center(node: etree._Element) -> Point | None:
    bounds = _bounds(node)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    return (left + right) // 2, (top + bottom) // 2


def _nickname(container: etree._Element) -> etree._Element | None:
    return next(iter(container.xpath(
        ".//node[@class=$text_view and starts-with(@content-desc, $author)]",
        text_view=TEXT_VIEW,
        author=AUTHOR,
    )), None)


def _review_header(row: etree._Element, nickname: etree._Element) -> ReviewHeader | None:
    name = _text(nickname) or _description(nickname).removeprefix(AUTHOR).lstrip("：: ")
    if not name:
        return None

    # Picasso puts the date beside the nickname group, above the rating and tags.
    date_texts = [
        _text(node)
        for sibling in nickname.getparent().itersiblings()
        for node in sibling.iter("node")
        if _description(node) == "正文" and _text(node) not in ("", "发布于")
    ]
    publish_raw = next(iter(date_texts), None)
    rating = next((
        _text(node)
        for node in row.iter("node")
        if not _description(node) and _text(node) in RATING_LABELS
    ), None)
    tags = tuple(dict.fromkeys(_text(node) for node in row.iter("node") if _text(node) in TAG_LABELS))
    return ReviewHeader(name, publish_raw, rating, tags)


def _find_filter_nodes(root: etree._Element) -> tuple[etree._Element | None, dict[str, ReviewFilter]]:
    # After scrolling, the in-list rail is replaced by a pinned copy above the RecyclerView.
    for rail in reversed(root.xpath(".//node[@class='android.widget.ScrollView' and @package=$package]", package=APP_PACKAGE)):
        labels = {text: node for node in rail.iter("node") if (text := _text(node)) in FILTER_LABELS}
        if not {"全部", "最新"} <= labels.keys() or not labels.keys() & {"中评", "差评"}:
            continue
        filters = {}
        for label, node in labels.items():
            group = node.getparent()
            point = _center(node)
            if group is not rail and group.get("clickable") == "true":
                point = _center(group) or point
            if point is None:
                continue
            count = next((
                int(text) for child in node.itersiblings()
                if (text := _text(child)).isdecimal()
            ), None)
            filters[label] = ReviewFilter(point, count)
        return rail, filters
    return None, {}


def _reply_node(node: etree._Element) -> bool:
    text = _text(node)
    return (
        _description(node) in REPLY_LABELS
        or text in REPLY_LABELS
        or REPLY_TEXT.match(text) is not None
    )


def _review_body(row: etree._Element, viewport: Bounds, content_top: int) -> ReviewBody | None:
    content = row.find("node[@clickable='true']")
    if content is None:
        return None

    segments = []
    tags = []
    metadata = []
    list_position = None
    action_node = None
    action = None
    collapse_control = False
    for node in content.iter("node"):
        if _reply_node(node):
            break
        text = _text(node)
        description = _description(node)
        label = text or description
        is_segment = node.get("class") == TEXT_VIEW and description == "正文" and bool(text)
        if not is_segment and label not in EXPANSION_LABELS and label != "收起":
            continue

        number_block = next((parent for parent in node.iterancestors("node") if NUMBERED_BODY.fullmatch(_description(parent))), None)
        if label in EXPANSION_LABELS or label == "收起":
            parent = node.getparent()
            # The control is a separate widget beside the text. A review can
            # itself say “全文”, or end with any punctuation whatsoever.
            beside_body = segments and segments[-1].getparent() in (parent, parent.getparent())
            if beside_body and (number_block in segments[-1].iterancestors() or not is_segment
                                or node.get("clickable") == "true"):
                if label == "收起":
                    collapse_control = True
                    continue
                action_node, action = node, label
                continue
        if not is_segment:
            continue
        # Replies and the engagement controls have their own clickable container.
        click_owner = next((parent for parent in node.iterancestors("node") if parent.get("clickable") == "true"), None)
        if click_owner is not content:
            continue
        if number_block is not None:
            list_position = _description(number_block)
        elif text in TAG_LABELS or text.startswith("项目："):
            tags.append(text)
            continue
        elif text.startswith(("宠物种类：", "人均：")) or PRICE_PER_PERSON.fullmatch(text):
            metadata.append(text)
            continue

        segments.append(node)

    if not segments:
        return None

    last_bounds = _bounds(segments[-1])
    point = None
    if last_bounds is not None:
        left, top, right, bottom = last_bounds
        top, bottom = max(top, content_top + 8), min(bottom, viewport[3] - 12)
        if bottom - top >= 16:
            point = (left + right) // 2, (top + bottom) // 2
    action_points = ()
    if action_node is not None and (button_bounds := _bounds(action_node)):
        left, top, right, bottom = button_bounds
        y = (top + bottom) // 2
        if content_top + 8 < y < viewport[3] - 12:
            # The floating voice-review widget can cover the right side of this link.
            action_points = tuple(dict.fromkeys(((left + (right - left) // 4, y), ((left + right) // 2, y))))
    # A fully visible title may be the last child in the XML while its paragraph
    # is still below the screen. Check the text group itself, not the photo row.
    group_bounds = _bounds(segments[-1].getparent())
    partial_group = (list_position is None and action is None and not collapse_control
                     and group_bounds is not None and group_bounds[3] >= viewport[3])
    clipped = partial_group or last_bounds is None or last_bounds[3] >= viewport[3]
    text = segments[-1].get("text")
    # Numbered groups also render intermediate stages with their control off screen.
    truncated = action is not None or (list_position is not None and not collapse_control)
    return ReviewBody(text, tuple(node.get("text") for node in segments[:-1]), list_position, truncated, clipped, point,
                      action, action_points, tuple(tags), tuple(metadata), collapse_control, partial_group)


def _end_row(row: etree._Element) -> bool:
    return any(
        not _description(node) and _text(node).startswith(END_LABELS)
        for node in row.iter("node")
    )


def parse_review_page(xml: str) -> ReviewPage | None:
    root = etree.fromstring(xml.encode("utf-8"))
    if root.xpath(".//node[@text='写评价的人' and not(@content-desc!='')]"):
        return None
    bar, filters = _find_filter_nodes(root)
    if bar is None:
        return None

    rows = next(iter(root.xpath(".//node[@class=$class_name and @package=$package]",
                                class_name=RECYCLER_VIEW, package=APP_PACKAGE)), None)
    if rows is None or (viewport := _bounds(rows)) is None:
        return None

    rail_bounds = _bounds(bar)
    content_top = max(viewport[1], rail_bounds[3]) if rail_bounds else viewport[1]
    cards = []
    active = None
    leading_body = None
    leading_can_be_review = True
    signature = []
    end_reached = False
    for row in rows:
        if _end_row(row):
            end_reached = True
            break
        signature.append((row.get("bounds"), tuple(
            (_description(node), _text(node))
            for node in row.iter("node") if _description(node) or _text(node)
        )))

        nickname = _nickname(row)
        if nickname is not None:
            header = None if any(_reply_node(node) for node in row.iter("node")) else _review_header(row, nickname)
            active = ReviewCard(header) if header else None
            leading_can_be_review = False
            if active is not None:
                cards.append(active)
            continue

        if row.xpath(".//node[@content-desc='头像']") or any(
                not _description(n) and _text(n) in RATING_LABELS for n in row.iter("node")):
            # The nickname can scroll away before the rating, price and consumption tags.
            active = None
            continue

        body = _review_body(row, viewport, content_top)
        if body is not None:
            if active and active.body is None:
                active.body = body
            elif leading_can_be_review and leading_body is None:
                leading_body = body
        if any(_reply_node(node) for node in row.iter("node")):
            active = None
            leading_can_be_review = False

    return ReviewPage(viewport, filters, tuple(signature), cards, leading_body, end_reached,
                      rows in bar.iterancestors(), xml)


def preview_stem(text: str) -> str:
    """Remove at most one possible UI marker for matching only."""
    text = text.rstrip()
    for marker in ("…", "..."):
        if text.endswith(marker):
            return text[:-len(marker)].rstrip() or text
    return text


def preview_prefix(body: ReviewBody) -> str:
    return preview_stem(body.text) if body.truncated else body.text


def normalized_text(text: str) -> str:
    return " ".join(text.split())


def same_body(first: ReviewBody, second: ReviewBody) -> bool:
    if first.titles and second.titles and first.titles != second.titles:
        return False
    one, two = normalized_text(first.text), normalized_text(second.text)
    if one == two:
        return True
    if ((first.collapse_visible and preview_stem(one) == two)
            or (second.collapse_visible and preview_stem(two) == one)):
        return True
    return any(prefix and full.startswith(prefix) for prefix, full in (
        (normalized_text(preview_prefix(first)) if first.truncated else "", two),
        (normalized_text(preview_prefix(second)) if second.truncated else "", one),
    ))


def read_review_detail(xml: str, original: ReviewCard, today: date, *, expanded_ellipsis: bool = False,
                       scrolled_from: ReviewDetail | None = None) -> ReviewDetail | None:
    root = etree.fromstring(xml.encode("utf-8"))
    detail = next(iter(root.xpath(".//node[@resource-id=$resource]", resource=DETAIL_PAGE_ID)), None)
    if detail is None:
        return None
    row = next(iter(detail.xpath(".//node[@class=$class_name]/node[1]", class_name=RECYCLER_VIEW)), None)
    if row is None:
        return None
    listing = row.getparent()
    loading = detail.xpath(".//node[@class='android.widget.ProgressBar' or @content-desc='加载中' or @content-desc='正在加载']")
    for indicator in loading:
        parents = set(indicator.iterancestors())
        if row in parents or listing not in parents:
            return None
    if (nickname := _nickname(row)) is not None:
        header = _review_header(row, nickname)
        if header is None or header.user_name != original.header.user_name:
            return None
        published = header.publish_time_raw
        listed_date, _ = parse_time_text(original.header.publish_time_raw, today=today)
        detail_date, _ = parse_time_text(published, today=today)
        if listed_date is not None and listed_date != detail_date:
            return None
    elif scrolled_from is not None:
        published = scrolled_from.publish_time_raw
    else:
        return None

    body = original.body
    prefix = normalized_text(preview_stem(body.text) if expanded_ellipsis else preview_prefix(body))
    if not prefix:
        return None
    candidates = []
    for node in row.iter("node"):
        if node.get("class") != TEXT_VIEW or _description(node):
            continue
        text = _text(node)
        value = normalized_text(text)
        if nickname is None and value != normalized_text(scrolled_from.text):
            # An expansion we just tapped may extend the bound paragraph in place.
            if not scrolled_from.action or not value.startswith(normalized_text(preview_stem(scrolled_from.text))):
                continue
        if value == prefix or ((body.truncated or expanded_ellipsis) and value.startswith(prefix)):
            candidates.append(node)
    if len(candidates) != 1:
        return None
    body_node = candidates[0]
    collapse = False
    for child in body_node.getparent().iter("node"):
        label = _text(child) or _description(child)
        if child is not body_node and label in EXPANSION_LABELS:
            return ReviewDetail(body_node.get("text"), published, label, _center(child))
        if child is not body_node and label == "收起":
            collapse = True
    viewport, group = _bounds(listing), _bounds(body_node.getparent())
    if not collapse and (viewport is None or group is None) and row.getnext() is None:
        return None
    clipped = viewport if viewport and group and group[3] >= viewport[3] else None
    return ReviewDetail(body_node.get("text"), published, None, None, collapse, clipped)


def parse_review_detail(xml: str, original: ReviewCard, today: date) -> tuple[str, str | None] | None:
    detail = read_review_detail(xml, original, today)
    if detail is not None and detail.action is None and (detail.collapse_visible or detail.scroll_bounds is None):
        return detail.text, detail.publish_time_raw
    return None


def review_key(header: ReviewHeader, body: ReviewBody, today: date) -> tuple[str, str, str]:
    parsed, _ = parse_time_text(header.publish_time_raw, today=today)
    timestamp = parsed.isoformat() if parsed else header.publish_time_raw or ""
    return header.user_name, timestamp, normalized_text(body.display_text)


def review_record(card: ReviewCard, shop_name: str, label: str, published: date | None) -> dict:
    header, body = card.header, card.body
    return {
        "shop_name": shop_name,
        "filter_tab": label,
        "user_name": header.user_name,
        "user_level": None,
        "user_vip": None,
        "overall_stars": None,
        "taste_score": None,
        "env_score": None,
        "service_score": None,
        "cost_per_person": None,
        "review_text": body.display_text,
        "review_tags": list(dict.fromkeys((*header.tags, *body.tags))),
        "image_count": None,
        "has_video": None,
        "publish_time_raw": header.publish_time_raw,
        "publish_time": published.isoformat() if published else None,
        "likes": None,
        "merchant_reply": None,
        "city": None,
        "is_elite": None,
        "rating_badge": header.rating_badge,
        "meta_extra": list(body.metadata),
        "raw_dump": None,
    }
