import re
import time
from dataclasses import dataclass
from pathlib import Path
from lxml import etree
from loguru import logger
from uiautomator2.exceptions import UiObjectNotFoundError
import dianping_selectors as S
from crawler.app import DeviceConnectionError, close_update_dialog, read_screen, retry_device_read, wait_for_control
from crawler.parser import RECYCLER_VIEW, Point, _center

SEARCH_KEYWORD_ID = f"{S.APP_PACKAGE}:id/search_keyword"


@dataclass(frozen=True)
class OpenedShop:
    name: str
    displayed_title: str


def normalize_shop_name(text: str) -> str:
    return text.replace("\u200b", "")


def _dump(d, tag: str) -> str:
    Path("output/dumps").mkdir(parents=True, exist_ok=True)
    p = Path(f"output/dumps/{tag}.xml")
    xml = read_screen(d)
    p.write_text(xml, encoding="utf-8")
    logger.debug("[dump] {} -> {}", tag, p)
    return xml


def _result_below_search_bar(matches):
    for item in matches:
        bounds = item.info.get("bounds") or {}
        if isinstance(bounds, dict) and bounds.get("top", 0) > 300:
            return item
    return matches


def _shop_details(xml: str, search_name: str, result_text: str) -> OpenedShop:
    root = etree.fromstring(xml.encode("utf-8"))
    if root.xpath(".//node[@resource-id=$id]", id=SEARCH_KEYWORD_ID):
        raise RuntimeError("当前仍在搜索结果页")
    titles = root.xpath(".//node[@resource-id=$id]/@text", id=S.SHOP_NAME_TITLE["resourceId"])
    # On Picasso shop pages the title is a TextView inside a clickable heading.
    headings = titles[:1] or root.xpath(".//node[@clickable='true']/node[@class='android.widget.TextView']/@text")
    query = normalize_shop_name(search_name)
    prefix = normalize_shop_name(result_text or search_name).rstrip("… .")
    for heading in headings:
        title = heading.strip()
        visible = normalize_shop_name(title)
        if prefix and visible.startswith(prefix) and query in visible:
            return OpenedShop(title if titles else search_name, title)
    raise RuntimeError(f"无法在门店详情页确认搜索结果「{result_text or search_name}」")


def _suggested_shop_point(xml: str, search_name: str, result_text: str) -> Point | None:
    if SEARCH_KEYWORD_ID not in xml:
        return None
    root = etree.fromstring(xml.encode("utf-8"))
    query = normalize_shop_name(search_name)
    suggestion = normalize_shop_name(result_text or search_name).rstrip("… .")
    for node in root.xpath(".//node[@class=$list]//node[@class='android.widget.TextView' and @text!='']",
                           list=RECYCLER_VIEW):
        title = normalize_shop_name(node.get("text")).rstrip("… .")
        if not title or not (query in title or query.startswith(title)):
            continue
        if not (title.startswith(suggestion) or suggestion.startswith(title)):
            continue
        owner = next((p for p in node.iterancestors("node") if p.get("clickable") == "true"), None)
        point = _center(node)
        if point and owner is not None and any(re.fullmatch(r"[\d,.万]+条", t) for t in owner.xpath(".//node/@text")):
            return point
    return None


def open_verified_shop(d, shop_name: str) -> OpenedShop:
    home_bar = d(resourceId=S.HOME_SEARCH_BAR["resourceId"])
    if not wait_for_control(d, home_bar, timeout=10):
        if not close_update_dialog(d) or not wait_for_control(d, home_bar, timeout=5):
            _dump(d, "01_no_home_bar")
            raise RuntimeError("home search bar not found")
    home_bar.click()
    time.sleep(1)
    _dump(d, "02_after_click_home_bar")

    input_field = d(resourceId=S.SEARCH_INPUT_FIELD["resourceId"])
    if not wait_for_control(d, input_field, timeout=8):
        input_field = d(className="android.widget.EditText")
        if not wait_for_control(d, input_field, timeout=5):
            _dump(d, "03_no_input_field")
            raise RuntimeError("search input field not found")
    input_field.set_text(shop_name)
    time.sleep(0.3)

    submit = d(text=S.SEARCH_SUBMIT_BUTTON["text"])
    if not wait_for_control(d, submit, timeout=3):
        d.press("search")
    else:
        submit.click()
    time.sleep(1.5)
    _dump(d, "04_after_submit_search")

    first = d(textContains=shop_name)
    if not wait_for_control(d, first, timeout=8):
        _dump(d, "05_no_first_result")
        raise RuntimeError(f"no search result for: {shop_name}")

    try:
        result = retry_device_read(lambda: _result_below_search_bar(first), d)
    except DeviceConnectionError:
        raise
    except Exception as e:
        logger.debug(f"iterate candidates failed: {e}")
        result = first
    result_text = retry_device_read(result.get_text, d)
    try:
        result.click()
    except UiObjectNotFoundError:
        if result is first:
            raise
        # The result list changed. Locate the same result again before tapping.
        matching = d(text=result_text)
        if not wait_for_control(d, matching, timeout=3):
            raise
        matching.click()

    time.sleep(1.5)
    xml = _dump(d, "06_shop_detail_page")
    tapped_shop_card = False
    for attempt in range(5):
        # Some search suggestions open a result list before the actual shop.
        if not tapped_shop_card and (point := _suggested_shop_point(xml, shop_name, result_text)):
            d.click(*point)
            tapped_shop_card = True
            time.sleep(1)
            xml = _dump(d, "06_shop_detail_page")
        try:
            opened = _shop_details(xml, shop_name, result_text)
            break
        except RuntimeError:
            if attempt == 4:
                raise
            time.sleep(0.5)
            xml = read_screen(d)
    logger.debug("已确认门店「{}」", opened.displayed_title)
    return opened


def search_and_open_shop(d, shop_name: str) -> str:
    return open_verified_shop(d, shop_name).name
