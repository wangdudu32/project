import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from loguru import logger

import dianping_selectors as S
from crawler.app import read_screen as _read_xml, wait_for_control
from crawler.parser import (
    BAD_RATINGS,
    DETAIL_PAGE_ID,
    MID_RATINGS,
    Point,
    ReviewBody,
    ReviewCard,
    ReviewPage,
    normalized_text,
    parse_review_page,
    preview_prefix,
    read_review_detail,
    review_key,
    review_record,
    same_body,
)
from crawler.storage import CheckedTab, JsonlWriter, SavedReviews
from crawler.timefilter import is_within_window, parse_time_text

FILTER_RATINGS = {"中评": MID_RATINGS, "差评": BAD_RATINGS}


@dataclass
class CapturedReview:
    card: ReviewCard
    published: date | None
    attempts: dict[tuple[str, int], list[Point]] = field(default_factory=dict)
    keys: set[tuple[str, str, str]] = field(default_factory=set)
    expanded: bool = False
    ordinal: int = 0
    reused: bool = False
    detail_verified: bool = False


class ReviewCollection:
    def __init__(self, today: date, label: str = "", saved: SavedReviews | None = None,
                 on_change: Callable[["ReviewCollection"], None] | None = None):
        self.today = today
        self.label = label
        self.saved = saved
        self.entries: list[CapturedReview] = []
        self.by_text: dict[tuple[str, str, str], CapturedReview] = {}
        self.by_position: dict[str, CapturedReview] = {}
        self.trailing_card: ReviewCard | None = None
        self.on_change = on_change

    def _save(self) -> None:
        if self.on_change is not None:
            self.on_change(self)

    def _remember_key(self, entry: CapturedReview, key: tuple[str, str, str]) -> None:
        self.by_text[key] = entry
        entry.keys.add(key)

    def _update_body(self, entry: CapturedReview, body: ReviewBody, *, after_expand: bool = False) -> None:
        if entry.detail_verified or entry.reused:
            # A list rendering can append an ellipsis or flatten original paragraph breaks.
            self._remember_key(entry, review_key(entry.card.header, body, self.today))
            return
        if body.clipped_at_bottom and not body.truncated:
            return
        previous = entry.card.body
        confirmed_expanded = (body.collapse_visible or after_expand) and not body.truncated and not body.clipped_at_bottom
        if len(body.text) > len(previous.text) or (previous.truncated and confirmed_expanded):
            entry.card.body = replace(body, titles=body.titles or previous.titles)
            entry.expanded = entry.expanded or (previous.truncated and not body.truncated)
        elif body.text == previous.text and body.truncated and not previous.truncated and not entry.expanded:
            # An off-screen expansion control can become visible on the next scroll.
            entry.card.body = replace(previous, truncated=True)
        entry.expanded |= confirmed_expanded
        self._remember_key(entry, review_key(entry.card.header, entry.card.body, self.today))

    def _saved_full(self, card: ReviewCard, published: date | None) -> dict | None:
        body, header = card.body, card.header
        if not self.saved or not self.saved.rows or not published:
            return None
        if body.truncated and len(normalized_text(preview_prefix(body))) < 8:
            return None  # A few generic opening words cannot identify the cached full text.
        i = self.saved.match(self.label, header.user_name, published.isoformat(), body.display_text, body.truncated)
        if i is None:
            return None
        row = self.saved.rows[i]
        if (row.get("review_text_truncated") or
                (row.get("rating_badge") and header.rating_badge and row["rating_badge"] != header.rating_badge)):
            return None
        return row

    def _reuse_full_text(self, entry: CapturedReview) -> None:
        body = entry.card.body
        if entry.reused or entry.detail_verified or (row := self._saved_full(entry.card, entry.published)) is None:
            return
        titles = "".join(title + "\n" for title in body.titles)
        full = row["review_text"]
        if not full.startswith(titles):
            return
        self.apply_detail(entry, full[len(titles):], None, from_detail=False)
        entry.reused = not entry.card.body.truncated

    def observe_inline_expansion(self, entry: CapturedReview, page: ReviewPage) -> None:
        # Some inline “查看全部” controls have no numbered body to join the two views.
        original = entry.card.body
        if original.list_position or not original.truncated:
            return
        identity = review_key(entry.card.header, original, self.today)[:2]
        matches = []
        for card in page.cards:
            if not card.body or card.body.clipped_at_bottom or not same_body(original, card.body):
                continue
            key = review_key(card.header, card.body, self.today)
            if key[:2] == identity and self.by_text.get(key, entry) is entry:
                matches.append(card.body)
        if len(matches) == 1:
            self._update_body(entry, matches[0], after_expand=True)
            self._save()

    def observe(self, page: ReviewPage, *, add_new: bool = True) -> list[tuple[CapturedReview, ReviewBody]]:
        visible = []
        leading = page.leading_body
        cards = page.cards
        trailing = self.trailing_card
        self.trailing_card = None
        if add_new and leading and trailing and self._continues_trailing_body(trailing.body, leading):
            joined = replace(leading, titles=leading.titles or trailing.body.titles)
            if joined.clipped_at_bottom:
                self.trailing_card = ReviewCard(trailing.header, joined)
            else:
                cards = [ReviewCard(trailing.header, joined), *cards]
        elif leading and (entry := self.by_position.get(leading.list_position)):
            if same_body(entry.card.body, leading):
                self._update_body(entry, leading)
                self._reuse_full_text(entry)
                visible.append((entry, leading))
                self._save()

        for card in cards:
            body = card.body
            if body is None:
                continue
            if body.partial_group:
                # Even an older checkpoint can contain a title mistaken for a whole review.
                if add_new and card is cards[-1]:
                    self.trailing_card = card
                continue
            key = review_key(card.header, body, self.today)
            entry = self.by_text.get(key)
            if entry is None and (indexed := self.by_position.get(body.list_position)):
                if review_key(indexed.card.header, indexed.card.body, self.today)[:2] == key[:2] and same_body(indexed.card.body, body):
                    entry = indexed
            if entry is None:
                if not add_new:
                    continue
                published, _ = parse_time_text(card.header.publish_time_raw, today=self.today)
                if body.clipped_at_bottom and self._saved_full(card, published) is None:
                    if card is cards[-1]:
                        self.trailing_card = card
                    continue
                entry = CapturedReview(ReviewCard(card.header, body), published,
                                       expanded=body.collapse_visible and not body.truncated,
                                       ordinal=len(self.entries) + 1)
                self.entries.append(entry)
            else:
                self._update_body(entry, body)

            self._remember_key(entry, key)
            self._reuse_full_text(entry)
            if body.list_position is not None:
                self.by_position[body.list_position] = entry
            visible.append((entry, body))
            self._save()
        return visible

    @staticmethod
    def _continues_trailing_body(previous: ReviewBody, current: ReviewBody) -> bool:
        if previous.partial_group:
            segments = (*previous.titles, previous.text)
            if current.titles[:len(segments)] == segments:
                return True
        return (previous.list_position == current.list_position and same_body(previous, current)
                and (current.list_position is not None or len(normalized_text(current.text)) >= 12))

    def apply_detail(self, entry: CapturedReview, text: str, publish_raw: str | None, *,
                     from_detail: bool = True) -> None:
        """Commit the original text after the detail view or the saved record was verified."""
        body = entry.card.body
        entry.expanded |= body.truncated
        entry.detail_verified |= from_detail
        entry.card.body = replace(body, text=text, truncated=False, action=None, action_points=(), detail_point=None)
        if entry.published is None and publish_raw:
            entry.published, _ = parse_time_text(publish_raw, today=self.today)
            if entry.published:
                entry.card.header = replace(entry.card.header, publish_time_raw=publish_raw)
        self._remember_key(entry, review_key(entry.card.header, entry.card.body, self.today))
        if from_detail:
            self._save()


def _dump(xml: str, name: str) -> None:
    folder = Path("output/dumps")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.xml").write_text(xml, encoding="utf-8")


def _wait_for_list(d, dump_name: str | None = None) -> ReviewPage:
    for _ in range(5):
        xml = _read_xml(d)
        if page := parse_review_page(xml):
            if dump_name:
                _dump(xml, dump_name)
            return page
        time.sleep(0.45)
    _dump(xml, "review_list_unavailable")
    raise RuntimeError("The Dianping review list did not appear")


def open_review_tab(d) -> ReviewPage:
    tab = d(text=S.REVIEW_TAB["text"])
    if not wait_for_control(d, tab, timeout=5):
        _dump(_read_xml(d), "07_no_review_tab")
        raise RuntimeError("'评价' tab not found on shop detail page")
    tab.click()

    button = d(text="查看全部")
    if wait_for_control(d, button, timeout=4):
        button.click()
    else:
        count = d(textMatches=r"\d+条")
        if not wait_for_control(d, count, timeout=2):
            _dump(_read_xml(d), "07_no_view_all")
            raise RuntimeError("'查看全部' button not found")
        count.click()
    return _wait_for_list(d, "08_review_page")


def _filter_is_applied(before: ReviewPage, current: ReviewPage, label: str) -> bool:
    if label not in current.filters:
        return False
    headers = [card.header for card in current.cards]
    changed = headers != [card.header for card in before.cards] or current.end_reached != before.end_reached
    ratings = {header.rating_badge for header in headers if header.rating_badge}
    if ratings:
        return changed and ratings <= FILTER_RATINGS[label]
    if not current.end_reached or headers or current.leading_body is not None:
        return False
    count = current.filters[label].count
    return count == 0 or (changed and count is None)


def _scroll_to_filter_start(d, page: ReviewPage, label: str) -> ReviewPage:
    """A changed filter can initially retain the previous list's scroll position."""
    unchanged = 0
    if label not in page.filters:
        raise RuntimeError(f"页面上找不到{label}筛选")
    expected = page.filters[label].count
    for _ in range((expected or 80) + 4):
        ratings = {c.header.rating_badge for c in page.cards if c.header.rating_badge}
        if label not in page.filters or ratings - FILTER_RATINGS[label]:
            raise RuntimeError(f"返回列表开头时已离开{label}分类")
        offset = next((int(c.body.list_position[2:]) - i for i, c in enumerate(page.cards)
                       if c.body and c.body.list_position), None)
        if (page.filter_header_visible or (page.leading_body is None and offset == 0)
                or (page.end_reached and expected == 0)):
            return page
        if unchanged >= 2:
            # Some layouts have no numbered accessibility nodes, even at the top.
            empty_without_count = expected is None and page.end_reached and not page.cards
            if offset is None and page.leading_body is None and (page.cards or empty_without_count):
                return page
            break
        left, top, right, bottom = page.bounds
        x, height = (left + right) / 2, bottom - top
        d.swipe(x, top + height * .24, x, top + height * .84, .18)
        time.sleep(.45)
        updated = _wait_for_list(d)
        unchanged = unchanged + 1 if updated.signature == page.signature else 0
        page = updated
    raise RuntimeError(f"无法确认{label}列表的开头")


def _select_filter(d, page: ReviewPage, label: str) -> ReviewPage:
    current = page
    for attempt in range(3):
        if label not in current.filters:
            raise RuntimeError(f"Review filter {label} is unavailable")
        if attempt:
            logger.debug("[{}] 重新点击筛选 {}", label, current.filters[label].point)
        d.click(*current.filters[label].point)
        for delay in (0.6, 0.45, 0.45):
            time.sleep(delay)
            current = _wait_for_list(d)
            if _filter_is_applied(page, current, label):
                return _scroll_to_filter_start(d, current, label)
    _dump(_read_xml(d), "review_filter_not_confirmed")
    observed = sorted({card.header.rating_badge for card in current.cards if card.header.rating_badge})
    raise RuntimeError(f"Could not confirm the {label} filter after 3 taps (visible ratings: {observed})")


def _next_detail_point(entry: CapturedReview, body: ReviewBody) -> Point | None:
    truncated = entry.card.body.truncated
    targets = []
    if truncated and body.action:
        targets.append((body.action, body.action_points))
    needs_full_text = truncated and not body.clipped_at_bottom
    verify_ending = (entry.expanded and not truncated and not entry.reused and not entry.detail_verified
                     and not body.clipped_at_bottom and entry.card.body.text.rstrip().endswith(("…", "...")))
    if body.detail_point is not None and (entry.published is None or needs_full_text or verify_ending):
        targets.append(("detail", (body.detail_point,)))
    for action, points in targets:
        tried = entry.attempts.setdefault((action, len(body.text)), [])
        if len(tried) >= 3 * len(points):
            continue
        for point in points:
            # A tap missed behind a floating widget can work after the card moves.
            if any(abs(point[0] - x) < 8 and abs(point[1] - y) < 16 for x, y in tried):
                continue
            tried.append(point)
            if len(tried) == 1:
                logger.debug("第 {} 条「{}」{}，{}。", entry.ordinal, entry.card.header.user_name,
                            entry.card.header.publish_time_raw, "打开原评论详情" if action == "detail" else f"点击「{action}」")
            return point
    return None


def _read_open_detail(d, xml: str, entry: CapturedReview, collection: ReviewCollection) -> str:
    marker = f'resource-id="{DETAIL_PAGE_ID}"'
    list_ellipsis = entry.expanded and not entry.card.body.truncated and entry.card.body.text.rstrip().endswith(("…", "..."))
    anchor = None
    last_text = None
    taps = set()
    idle = 0
    # A long original post can span several screens. Always check the end of
    # its text group for a further expansion control before accepting it.
    for _ in range(48):
        if marker not in xml:
            return xml
        detail = read_review_detail(xml, entry.card, collection.today, expanded_ellipsis=list_ellipsis,
                                    scrolled_from=anchor)
        idle += 1
        if detail is None:
            last_text = None
        elif detail.action:
            last_text = None
            key = (detail.action_point, detail.text)
            if detail.action_point and key not in taps:
                d.click(*detail.action_point)
                taps.add(key)
                if anchor is not None:
                    anchor = detail
                idle = 0
        elif detail.collapse_visible or (detail.scroll_bounds is None and last_text == detail.text):
            collection.apply_detail(entry, detail.text, detail.publish_time_raw)
            logger.debug("[{}] 原评论详情已确认第 {} 条「{}」的正文，{} 字。", collection.label,
                         entry.ordinal, entry.card.header.user_name, len(entry.card.body.display_text))
            return xml
        elif detail.scroll_bounds is not None:
            left, top, right, bottom = detail.scroll_bounds
            x = (left + right) / 2
            d.swipe(x, top + (bottom - top) * .78, x, top + (bottom - top) * .39, .52)
            anchor = detail
            last_text = None
            idle = 0
        else:
            last_text = detail.text
        if idle >= 5:
            break
        time.sleep(.45)
        xml = _read_xml(d)
    logger.debug("第 {} 条详情仍未确认完整正文。", entry.ordinal)
    return xml


def _show_review(d, page: ReviewPage, entry: CapturedReview, point: Point, collection: ReviewCollection) -> ReviewPage:
    d.click(*point)
    time.sleep(0.55)
    for attempt in range(5):
        xml = _read_xml(d)
        if f'resource-id="{DETAIL_PAGE_ID}"' in xml:
            xml = _read_open_detail(d, xml, entry, collection)
            if f'resource-id="{DETAIL_PAGE_ID}"' in xml:
                d.press("back")
                return _wait_for_list(d)
        if (updated := parse_review_page(xml)) and (updated.signature != page.signature or attempt >= 2):
            collection.observe_inline_expansion(entry, updated)
            return updated
        time.sleep(0.45)
    _dump(xml, "unexpected_review_view")
    raise RuntimeError("Unexpected page while reading the full review")


def _write_reviews(
    collection: ReviewCollection,
    writer: JsonlWriter,
    first_item: int,
    shop_name: str,
    label: str,
    months: int,
    ignore_time: bool,
    previous_keys: set[tuple[str, str, str]],
) -> set[tuple[str, str, str]]:
    items = []
    keys = set()
    for entry in collection.entries:
        if not ignore_time and not is_within_window(entry.published, months, today=collection.today):
            continue
        if not (entry.keys.isdisjoint(previous_keys) and entry.keys.isdisjoint(keys)):
            continue
        keys.update(entry.keys)
        record = review_record(entry.card, shop_name, label, entry.published)
        if entry.expanded:
            record["expanded"] = True
        if entry.card.body.truncated:
            record["review_text_truncated"] = True
        items.append(record)
    if writer.items[first_item:] != items:
        writer.items[first_item:] = items
        writer.flush()
    return keys


class ReviewRevisit:
    """Navigate by the order of reviews identified on the forward pass."""

    def __init__(self, pending: list[CapturedReview], last_ordinal: int, scroll_budget: int):
        self.targets = pending.copy()  # Start with the one closest to the end.
        self.position = last_ordinal
        self.remaining = scroll_budget
        self.local_moves = 0
        self.direction = -1
        self.turns = 0

    def next_scroll(self, visible, unchanged, label):
        ordinals = [entry.ordinal for entry, _ in visible]
        if ordinals:
            self.position = (min(ordinals) + max(ordinals)) // 2
        while self.targets and self.remaining:
            entry = self.targets[-1]
            found = entry.ordinal in ordinals
            if (not entry.card.body.truncated or self.local_moves >= 2 or self.turns >= 4 or unchanged >= 2):
                if entry.card.body.truncated:
                    logger.debug("[{}] 第 {} 条「{}」仍缺全文，已结束这条的回查。", label, entry.ordinal, entry.card.header.user_name)
                self.targets.pop()
                self.local_moves = self.turns = unchanged = 0
                continue
            distance = entry.ordinal - self.position
            direction = (1 if distance > 0 else -1) if not found else -1
            if found:
                self.local_moves += 1
            if direction != self.direction:
                self.turns += 1
            self.direction = direction
            self.remaining -= 1
            if not found and abs(distance) > 8 and self.turns == 0:
                # A single long gesture, followed by a fresh identity/position check.
                low, high, duration = 0.18, 0.85, 0.16
            elif found or abs(distance) <= 2:
                low, high, duration = 0.45, 0.70, 0.50
            else:
                low, high, duration = 0.31, 0.78, 0.42
            return (high, low, duration) if direction > 0 else (low, high, duration)
        return None


@dataclass
class TabCounts:
    expected: int | None = None
    read: int = 0
    exported: int = 0
    previews: int = 0
    pending_authors: list[str] = field(default_factory=list)

    def problem(self, label: str, all_dates: bool) -> str:
        reasons = []
        if self.expected is not None and self.read != self.expected:
            delta = self.read - self.expected
            reasons.append(f"页面显示 {self.expected} 条，已读 {self.read} 条，{'多' if delta > 0 else '少'} {abs(delta)} 条")
        if all_dates and self.exported != self.read:
            reasons.append(f"去重后导出 {self.exported} 条")
        if self.previews:
            authors = "、".join(self.pending_authors[:3])
            if len(self.pending_authors) > 3:
                authors += " 等"
            reasons.append(f"{self.previews} 条正文仍待展开" + (f"（{authors}）" if authors else ""))
        return label + "，" + "，".join(reasons) if reasons else ""


def crawl_subtab(
    d,
    page: ReviewPage,
    shop_name: str,
    label: str,
    months: int,
    ignore_time: bool,
    writer: JsonlWriter,
    previous_keys: set[tuple[str, str, str]],
    today: date,
    *,
    counts: TabCounts | None = None,
    careful: bool = False,
) -> tuple[ReviewPage, bool]:
    if counts is None:
        counts = TabCounts()
    expected = page.filters[label].count
    counts.expected = expected
    head = tuple(review_key(c.header, c.body, today) for c in page.cards if c.body and not c.body.clipped_at_bottom)
    context = (shop_name, today, months, ignore_time, expected, head)
    checked = writer.checked_tabs.pop(label, None)
    if checked and checked.context == context and label not in writer.confirmed_tabs:
        writer.items.extend(checked.rows)
        previous_keys.update(checked.keys)
        writer.confirmed_tabs.add(label)
        writer.checked_tabs[label] = checked
        writer.flush()
        counts.read, counts.exported = expected, len(checked.rows)
        logger.info("[{}] 已复核列表开头和数量，沿用本次已经读到底的 {} 条评价。", label, expected)
        return page, True
    first_item = len(writer.items)

    def save(collection):
        return _write_reviews(collection, writer, first_item, shop_name, label, months, ignore_time, previous_keys)

    collection = ReviewCollection(today, label, writer.saved, on_change=save)
    unchanged_scrolls = 0
    forward_scrolls = 0
    revisit = None
    last_target = None
    last_report = 0

    try:
        while True:
            ratings = {card.header.rating_badge for card in page.cards if card.header.rating_badge}
            if ratings - FILTER_RATINGS[label]:
                raise RuntimeError(f"The app left the {label} list before the end was confirmed")
            visible = collection.observe(page, add_new=revisit is None)
            resolved = last_target is not None and not last_target.card.body.truncated
            if resolved:
                logger.debug("[{}] 已核对第 {} 条「{}」的全文，{} 字。", label, last_target.ordinal,
                            last_target.card.header.user_name, len(last_target.card.body.display_text))
            last_target = None
            if len(collection.entries) // 50 > last_report // 50:
                logger.info("[{}] 已核对 {} / {} 条主评。", label, len(collection.entries),
                            expected if expected is not None else "数量待确认")
                last_report = len(collection.entries)

            next_action = None
            preview_on_screen = bool(collection.trailing_card and collection.trailing_card.body.partial_group)
            for entry, body in visible:
                if revisit is not None and (not revisit.targets or entry is not revisit.targets[-1]):
                    continue
                in_window = is_within_window(entry.published, months, today=today)
                if not ignore_time and entry.published is not None and not in_window:
                    continue
                preview_on_screen |= entry.card.body.truncated
                if point := _next_detail_point(entry, body):
                    next_action = entry, point
                    break
            if next_action:
                last_target = next_action[0] if next_action[0].card.body.truncated else None
                page = _show_review(d, page, *next_action, collection)
                unchanged_scrolls = 0
                continue

            if revisit is not None:
                scroll = revisit.next_scroll(visible, unchanged_scrolls, label)
                if scroll is None:
                    break
                start, end, duration = scroll
            elif page.end_reached:
                pending = [
                    entry for entry in collection.entries if entry.card.body.truncated
                    and (ignore_time or is_within_window(entry.published, months, today=today))
                ]
                if not pending:
                    break
                logger.debug("[{}] 开始定向回查，第 {} 条待核对。", label, "、".join(str(e.ordinal) for e in pending))
                for entry in pending:
                    entry.attempts.clear()
                revisit = ReviewRevisit(pending, len(collection.entries), forward_scrolls + 2)
                unchanged_scrolls = 0
                continue
            else:
                if unchanged_scrolls >= 3:
                    _dump(_read_xml(d), "review_scroll_stalled")
                    raise RuntimeError(f"The {label} list stopped moving without showing the end")
                # Keep a still-folded card in view while moving it clear of floating controls.
                start, end, duration = 0.80, 0.62 if preview_on_screen else 0.39, 0.54
                if careful:
                    end = 0.62 if preview_on_screen else 0.54
                elif writer.saved.rows and not preview_on_screen:
                    last_body = page.cards[-1].body if page.cards else None
                    if last_body is not None and not last_body.clipped_at_bottom:
                        start, end, duration = 0.82, 0.27, 0.48
                forward_scrolls += 1

            left, top, right, bottom = page.bounds
            x = (left + right) / 2
            height = bottom - top
            d.swipe(x, top + height * start, x, top + height * end, duration)
            time.sleep(0.45)
            updated = _wait_for_list(d)
            unchanged_scrolls = unchanged_scrolls + 1 if updated.signature == page.signature else 0
            page = updated
    finally:
        tab_keys = save(collection)
        previous_keys.update(tab_keys)

    exported = writer.items[first_item:]
    counts.read = len(collection.entries)
    counts.exported = len(exported)
    counts.previews = sum(bool(record.get("review_text_truncated")) for record in exported)
    if counts.previews:
        counts.pending_authors = [f"{r['user_name']} {r['publish_time'] or r['publish_time_raw'] or '日期待确认'}"
                                  for r in exported if r.get("review_text_truncated")]
    problem = counts.problem(label, ignore_time)
    if expected is not None and counts.read == expected and (not ignore_time or counts.exported == expected):
        writer.confirmed_tabs.add(label)
        if writer.saved.rows:
            writer.flush()
        if not problem and (head or expected == 0):
            writer.checked_tabs[label] = CheckedTab(context, exported, tab_keys)
    if problem:
        logger.debug("{}", problem)
    else:
        logger.info("[{}] 已核对 {} 条，导出 {} 条", label, counts.read, counts.exported)
    logger.debug("[{}] 日期待核对 {} 条", label, sum(entry.published is None for entry in collection.entries))
    if writer.saved.rows:
        logger.debug("[{}] 已从进度文件匹配并复用 {} 条折叠评论的全文。", label,
                    sum(entry.reused for entry in collection.entries))
    return page, not problem


def _save_list_evidence(writer: JsonlWriter, label: str, first: ReviewPage, last: ReviewPage) -> None:
    checkpoint = Path(writer.path)
    for name, page in (("首屏", first), ("结束页", last)):
        if page.xml:
            path = checkpoint.with_name(f"{checkpoint.stem}.{label}.{name}.xml")
            try:
                path.write_text(page.xml, encoding="utf-8")
            except OSError as exc:
                logger.warning("无法保存页面 {}。{}", path, exc)
            else:
                logger.debug("已保存核对页面 {}", path)


def crawl(d, shop_name: str, months: int, ignore_time: bool, writer: JsonlWriter) -> None:
    today = date.today()
    page = open_review_tab(d)
    previous_keys: set[tuple[str, str, str]] = set()
    incomplete = []
    for label in (S.SUBTAB_MID["text"], S.SUBTAB_BAD["text"]):
        first = _select_filter(d, page, label)
        first_item = len(writer.items)
        for attempt in range(2):
            keys = previous_keys.copy()
            counts = TabCounts()
            page, complete = crawl_subtab(d, first, shop_name, label, months, ignore_time, writer, keys, today,
                                         counts=counts, careful=bool(attempt))
            if complete:
                break
            problem = counts.problem(label, ignore_time)
            _save_list_evidence(writer, label, first, page)
            if attempt or counts.expected is None or counts.read >= counts.expected:
                incomplete.append(problem)
                break
            logger.warning("{}。从分类开头小步复查一次。", problem)
            first = _scroll_to_filter_start(d, _wait_for_list(d), label)
            # Rebuild list order on the new pass and retain the first pass if interrupted.
            writer.saved = SavedReviews(writer.progress_items().copy())
            del writer.items[first_item:]
        previous_keys.update(keys)
    if incomplete:
        raise RuntimeError("。".join(incomplete))
