import re
from datetime import date, timedelta
from dateutil.relativedelta import relativedelta


FULL_DATES = (
    re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})"),
    re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日"),
)
MONTH_AND_DAY = re.compile(r"(\d{1,2})月(\d{1,2})日")
YEAR_AND_MONTH = re.compile(r"(\d{4})年(\d{1,2})月")
RELATIVE_DATE = re.compile(r"(\d+)\s*(秒|分钟|小时|天|周|个月|年)前")
RELATIVE_DAYS = {"刚刚": 0, "秒前": 0, "今天": 0, "昨天": 1, "前天": 2}


def parse_time_text(text: str | None, *, today: date | None = None) -> tuple[date | None, str]:
    raw = str(text).strip() if text is not None else ""
    value = raw.removeprefix("发布于").strip()
    today = today or date.today()

    try:
        for pattern in FULL_DATES:
            if match := pattern.fullmatch(value):
                return date(*map(int, match.groups())), raw
        if match := MONTH_AND_DAY.fullmatch(value):
            month, day = map(int, match.groups())
            published = date(today.year, month, day)
            return (published if published <= today else None), raw
        if match := YEAR_AND_MONTH.fullmatch(value):
            year, month = map(int, match.groups())
            return date(year, month, 1), raw

        if value in RELATIVE_DAYS:
            return today - timedelta(days=RELATIVE_DAYS[value]), raw
        if match := RELATIVE_DATE.fullmatch(value):
            amount, unit = match.groups()
            count = int(amount)
            if unit in ("秒", "分钟", "小时"):
                return today, raw
            if unit == "天":
                return today - timedelta(days=count), raw
            if unit == "周":
                return today - timedelta(weeks=count), raw
            if unit == "个月":
                return today - relativedelta(months=count), raw
            return today - relativedelta(years=count), raw
    except (ValueError, OverflowError):
        pass

    return None, raw


def is_within_window(d: date | None, months: int, *, today: date | None = None) -> bool:
    today = today or date.today()
    cutoff = today - relativedelta(months=months)
    return d is not None and cutoff <= d <= today
