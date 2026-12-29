from datetime import date, timedelta
from dateutil.relativedelta import relativedelta
from crawler.timefilter import parse_time_text, is_within_window


def test_just_now():
    d, raw = parse_time_text("刚刚")
    assert d == date.today()
    assert raw == "刚刚"


def test_minutes_ago():
    d, raw = parse_time_text("23分钟前")
    assert d == date.today()


def test_hours_ago():
    d, raw = parse_time_text("5小时前")
    assert d == date.today()


def test_days_ago():
    d, raw = parse_time_text("12天前")
    assert d == date.today() - timedelta(days=12)


def test_weeks_ago():
    d, raw = parse_time_text("3周前")
    assert d == date.today() - timedelta(weeks=3)


def test_months_ago():
    d, raw = parse_time_text("2个月前")
    expected = date.today() - relativedelta(months=2)
    assert (d.year, d.month) == (expected.year, expected.month)


def test_years_ago():
    d, raw = parse_time_text("1年前")
    expected = date.today() - relativedelta(years=1)
    assert (d.year, d.month) == (expected.year, expected.month)


def test_iso_date():
    d, raw = parse_time_text("2025-09-12")
    assert d == date(2025, 9, 12)


def test_chinese_month_year():
    d, raw = parse_time_text("2024年12月")
    assert d == date(2024, 12, 1)


def test_within_window_true():
    assert is_within_window(date.today() - timedelta(days=30), months=6) is True


def test_within_window_false():
    assert is_within_window(date.today() - relativedelta(months=8), months=6) is False


def test_unparseable_returns_none():
    d, raw = parse_time_text("未知文案")
    assert d is None
    assert raw == "未知文案"


def test_full_chinese_date_keeps_day():
    assert parse_time_text("2024年6月29日")[0] == date(2024, 6, 29)
    assert parse_time_text("2024年2月30日")[0] is None


def test_month_and_day_use_current_year():
    today = date(2026, 11, 20)
    assert parse_time_text("6月6日", today=today) == (date(2026, 6, 6), "6月6日")
    assert parse_time_text("发布于6月6日", today=today)[0] == date(2026, 6, 6)
    assert parse_time_text("12月1日", today=today)[0] is None


def test_window_has_an_inclusive_cutoff_and_excludes_future_dates():
    today = date(2026, 11, 20)
    assert is_within_window(date(2026, 5, 20), 6, today=today)
    assert not is_within_window(date(2026, 5, 19), 6, today=today)
    assert not is_within_window(date(2026, 11, 21), 6, today=today)
    assert not is_within_window(None, 6, today=today)
