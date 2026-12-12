import calendar
import contextlib
import itertools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from parameterized import param, parameterized
from pytz import UnknownTimeZoneError, utc
from pytz.tzinfo import BaseTzInfo
from tzlocal import reload_localzone

import dateparser
from dateparser.conf import settings
from dateparser.search import search_dates
from dateparser.timezone_parser import StaticTzInfo
from dateparser.utils import (
    apply_timezone,
    apply_timezone_from_settings,
    find_date_separator,
    get_last_day_of_month,
    get_next_leap_year,
    get_previous_leap_year,
    localize_timezone,
    registry,
)
from dateparser.utils.strptime import patch_strptime
from dateparser.utils.time_spans import generate_time_span, get_week_end, get_week_start
from tests import BaseTestCase


class TestUtils(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.date_format: str | None = None
        self.result: str | None = None

    def test_patch_strptime_preserves_global_calendar(self) -> None:
        before = vars(calendar).copy()
        patch_strptime()
        self.assertEqual(set(vars(calendar)), set(before))
        for name, value in before.items():
            self.assertIs(getattr(calendar, name), value, name)

    def given_date_format(self, date_format: str) -> None:
        self.date_format = date_format

    def when_date_separator_is_parsed(self) -> None:
        assert self.date_format is not None
        self.result = find_date_separator(self.date_format)

    def then_date_separator_is(self, sep: str | None) -> None:
        self.assertEqual(self.result, sep)

    @parameterized.expand(
        [
            param(date_format=fmt.format(sep=sep), expected_sep=sep)
            for (fmt, sep) in itertools.product(
                ["%d{sep}%m{sep}%Y", "%d{sep}%m{sep}%Y %H:%M"], ["/", ".", "-", ":"]
            )
        ]
    )
    def test_separator_extraction(self, date_format: str, expected_sep: str) -> None:
        self.given_date_format(date_format)
        self.when_date_separator_is_parsed()
        self.then_date_separator_is(expected_sep)

    def test_separator_extraction_without_separator(self) -> None:
        self.given_date_format("%Y")
        self.when_date_separator_is_parsed()
        self.then_date_separator_is(None)

    @parameterized.expand(
        [
            param(datetime(2015, 12, 12), timezone="UTC", zone="UTC"),
            param(datetime(2015, 12, 12), timezone="Asia/Karachi", zone="Asia/Karachi"),
            param(datetime(2015, 12, 12, tzinfo=utc), timezone="UTC", zone="UTC"),
        ]
    )
    def test_localize_timezone_function(
        self, date: datetime, timezone: str, zone: str
    ) -> None:
        tzaware_dt = localize_timezone(date, timezone)
        assert isinstance(tzaware_dt.tzinfo, BaseTzInfo)
        self.assertEqual(tzaware_dt.tzinfo.zone, zone)

    @parameterized.expand(
        [
            param(datetime(2015, 12, 12), timezone="UTB"),
            param(datetime(2015, 12, 12), timezone="Asia/Karach"),
        ]
    )
    def test_localize_timezone_function_raise_error(
        self, date: datetime, timezone: str
    ) -> None:
        self.assertRaises(UnknownTimeZoneError, localize_timezone, date, timezone)

    @parameterized.expand(
        [
            param(datetime(2015, 12, 12), timezone="UTC+3", zone=r"UTC\+03:00"),
        ]
    )
    def test_localize_timezone_function_exception(
        self, date: datetime, timezone: str, zone: str
    ) -> None:
        tzaware_dt = localize_timezone(date, timezone)
        assert isinstance(tzaware_dt.tzinfo, StaticTzInfo)
        self.assertEqual(tzaware_dt.tzinfo.tzname(None), zone)

    @parameterized.expand(
        [
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="Asia/Karachi",
                expected=datetime(2015, 12, 12, 15, 12),
            ),
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="-0500",
                expected=datetime(2015, 12, 12, 5, 12),
            ),
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="CEST",
                expected=datetime(2015, 12, 12, 12, 12),
            ),
            # The earliest entry of timezone_info_list wins.
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="CET/CEST",
                expected=datetime(2015, 12, 12, 12, 12),
            ),
        ]
    )
    def test_apply_timezone_function(
        self, date: datetime, timezone: str, expected: datetime
    ) -> None:
        result = apply_timezone(date, timezone)
        result = result.replace(tzinfo=None)
        self.assertEqual(expected, result)

    @parameterized.expand(
        [
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="Asia/Karachi",
                expected=datetime(2015, 12, 12, 15, 12),
            ),
            param(
                datetime(2015, 12, 12, 10, 12),
                timezone="-0500",
                expected=datetime(2015, 12, 12, 5, 12),
            ),
        ]
    )
    def test_apply_timezone_from_settings_function(
        self, date: datetime, timezone: str, expected: datetime
    ) -> None:
        result = apply_timezone_from_settings(
            date, settings.replace(TO_TIMEZONE=timezone, TIMEZONE="UTC")
        )
        self.assertEqual(expected, result)

    @parameterized.expand(
        [
            param(
                datetime(2015, 12, 12, 10, 12), expected=datetime(2015, 12, 12, 10, 12)
            ),
        ]
    )
    def test_apply_timezone_from_settings_function_none_settings(
        self, date: datetime, expected: datetime
    ) -> None:
        result = apply_timezone_from_settings(date, None)
        self.assertEqual(expected, result)

    @parameterized.expand(
        [
            param(
                datetime(2015, 12, 12, 10, 12),
            ),
            param(
                datetime(2015, 12, 12, 10, 12),
            ),
        ]
    )
    def test_apply_timezone_from_settings_function_should_return_tz(
        self, date: datetime
    ) -> None:
        result = apply_timezone_from_settings(
            date, settings.replace(RETURN_AS_TIMEZONE_AWARE=True)
        )
        self.assertTrue(bool(result.tzinfo))

    @parameterized.expand(
        [
            param(2111, 1, 31),
            param(1999, 2, 28),  # normal year
            param(1996, 2, 29),  # leap and not centurial year
            param(2000, 2, 29),  # leap and centurial year
            param(1700, 2, 28),  # no leap and centurial year (exception)
            param(2020, 3, 31),
            param(1987, 4, 30),
            param(1000, 5, 31),
            param(1534, 6, 30),
            param(1777, 7, 31),
            param(1234, 8, 31),
            param(1678, 9, 30),
            param(1947, 10, 31),
            param(2015, 11, 30),
            param(2300, 12, 31),
        ]
    )
    def test_get_last_day_of_month(
        self, year: int, month: int, expected_last_day: int
    ) -> None:
        assert get_last_day_of_month(year, month) == expected_last_day


@pytest.mark.parametrize(
    ("year", "expected_previous_leap_year"),
    [
        (2020, 2016),
        (2000, 1996),  # leap and centurial year
        (2104, 2096),  # missing no leap centurial year
        (1704, 1696),
        (2396, 2392),
        (0, -4),  # even if this is not a valid year, it is the expected result
    ],
)
def test_get_previous_leap_year(year: int, expected_previous_leap_year: int) -> None:
    assert get_previous_leap_year(year) == expected_previous_leap_year


@pytest.mark.parametrize(
    ("year", "expected_next_leap_year"),
    [
        (2020, 2024),
        (1996, 2000),  # leap and centurial year
        (2096, 2104),  # missing no leap centurial year
        (1696, 1704),
        (2396, 2400),
        (0, 4),
    ],
)
def test_get_next_leap_year(year: int, expected_next_leap_year: int) -> None:
    assert get_next_leap_year(year) == expected_next_leap_year


@pytest.mark.parametrize(
    ("parse", "outcome"),
    [
        (lambda: dateparser.parse("4 October 1957"), contextlib.nullcontext()),
        (lambda: dateparser.parse("yesterday"), contextlib.nullcontext()),
        (
            lambda: dateparser.parse("1570308760"),
            pytest.raises(ValueError, match="absolute paths"),
        ),
        (
            lambda: search_dates(
                "It was launched on 4 October 1957.", languages=["en"]
            ),
            contextlib.nullcontext(),
        ),
    ],
)
def test_broken_local_timezone(
    parse: Callable[[], object], outcome: contextlib.AbstractContextManager[object]
) -> None:
    with (
        patch(
            "dateparser.utils.get_localzone",
            side_effect=ValueError("ZoneInfo keys may not be absolute paths"),
        ),
        pytest.warns(FutureWarning, match="Could not determine the local timezone"),
        outcome,
    ):
        assert parse() is None


def test_registry_deprecated() -> None:
    class Registered:
        @classmethod
        def get_key(cls, value: int) -> str:
            return str(value)

        def __init__(self, value: int) -> None:
            self.value = value

    with pytest.warns(FutureWarning, match="registry"):
        registry(Registered)
    assert Registered(value=1) is Registered(value=1)
    assert Registered(value=1) is not Registered(value=2)

    class Unregistrable:
        pass

    with (
        pytest.warns(FutureWarning, match="registry"),
        pytest.raises(NotImplementedError, match="get_key"),
    ):
        registry(Unregistrable)


def test_week_start_and_end_deprecated() -> None:
    date = datetime(2020, 1, 1)  # Wednesday
    with pytest.warns(FutureWarning, match="get_week_start"):
        assert get_week_start(date) == datetime(2019, 12, 30)
    with pytest.warns(FutureWarning, match="get_week_end"):
        assert get_week_end(date, "sunday") == datetime(2020, 1, 4)


def test_generate_time_span_without_base_date_or_settings_deprecated() -> None:
    span_info = {"type": "month", "direction": "past"}
    with pytest.warns(FutureWarning, match="without base_date"):
        start, end = generate_time_span(span_info, settings=settings)
    assert end - start == timedelta(days=settings.DEFAULT_DAYS_IN_MONTH)
    with pytest.warns(FutureWarning, match="without settings"):
        assert generate_time_span(span_info, datetime(2020, 1, 31)) == (
            datetime(2020, 1, 1),
            datetime(2020, 1, 31),
        )


@pytest.mark.parametrize(
    ("date_string", "offset"),
    [("15 January 2024 12:00", 1), ("15 June 2024 12:00", 2)],
)
def test_local_timezone_offset(
    date_string: str, offset: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", "Europe/Warsaw")
    reload_localzone()
    try:
        date_obj = dateparser.parse(
            date_string,
            settings={"TIMEZONE": "local", "RETURN_AS_TIMEZONE_AWARE": True},
        )
    finally:
        monkeypatch.undo()
        reload_localzone()
    assert date_obj is not None
    assert date_obj.utcoffset() == timedelta(hours=offset)


@pytest.mark.parametrize(
    ("date", "tz_string", "offset"),
    [
        (datetime(1, 1, 1), "Asia/Tokyo", timedelta(hours=9, minutes=19)),
        (datetime(9999, 12, 31, 23), "America/New_York", timedelta(hours=-5)),
        (datetime(9999, 12, 31, 23), "Australia/Sydney", timedelta(hours=11)),
    ],
)
def test_localize_timezone_range_edges(
    date: datetime, tz_string: str, offset: timedelta
) -> None:
    tzaware_dt = localize_timezone(date, tz_string)
    assert tzaware_dt.replace(tzinfo=None) == date
    assert tzaware_dt.utcoffset() == offset


def test_static_tzinfo_has_pytz_compatible_normalize() -> None:
    """StaticTzInfo.normalize mirrors pytz: converts aware datetimes, raises on naive. See #1591."""
    tz = StaticTzInfo("IST", timedelta(hours=5, minutes=30))
    assert hasattr(tz, "normalize")

    utc_dt = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    normalized = tz.normalize(utc_dt)
    assert normalized == utc_dt
    assert normalized.utcoffset() == timedelta(hours=5, minutes=30)

    with pytest.raises(ValueError, match="Naive"):
        tz.normalize(datetime(2026, 1, 1))
