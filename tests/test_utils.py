import calendar
import contextlib
import copy
import itertools
import logging
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Literal, Self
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
    apply_tzdatabase_timezone,
    combine_dicts,
    find_date_separator,
    get_last_day_of_month,
    get_next_leap_year,
    get_previous_leap_year,
    localize_timezone,
    normalize_unicode,
    registry,
    set_correct_day_from_settings,
    set_correct_month_from_settings,
    setup_logging,
    strip_braces,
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
    assert Registered(value=1).registry_key == "1"  # type: ignore[attr-defined]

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


@pytest.mark.parametrize(
    ("date_string", "expected"),
    [
        ("12 May 2020", "12 May 2020"),
        ("(12 May 2020)", "12 May 2020"),
        ("[12] {May} <2020>", "12 May 2020"),
    ],
)
def test_strip_braces(date_string: str, expected: str) -> None:
    assert strip_braces(date_string) == expected


@pytest.mark.parametrize(
    ("string", "form", "expected"),
    [
        # Accents become combining marks when decomposed, and are dropped.
        ("Ma\u00f1ana caf\u00e9", "NFKD", "Manana cafe"),
        # When composed, they are part of a letter, and are kept.
        ("cafe\u0301", "NFC", "caf\u00e9"),
        # Only the compatibility forms split a ligature into letters.
        ("\ufb01n", "NFKD", "fin"),
        ("\ufb01n", "NFD", "\ufb01n"),
    ],
)
def test_normalize_unicode(
    string: str, form: Literal["NFC", "NFD", "NFKC", "NFKD"], expected: str
) -> None:
    assert normalize_unicode(string, form) == expected


def test_normalize_unicode_default_form() -> None:
    assert normalize_unicode("caf\u00e9 \ufb01n") == "cafe fin"


def test_combine_dicts() -> None:
    language_info = {
        "name": "en",
        "date_order": "MDY",
        "skip": ["at"],
        "relative-type": {"1 day ago": ["yesterday"], "in 1 day": ["tomorrow"]},
    }
    locale_info = {
        "name": "en-GB",
        "date_order": "DMY",
        "skip": ["on"],
        "relative-type": {"1 day ago": ["yday"], "0 day ago": ["today"]},
        "pertain": ["of"],
        "in": ["in"],
    }
    original_language_info = copy.deepcopy(language_info)
    original_locale_info = copy.deepcopy(locale_info)

    combined = combine_dicts(language_info, locale_info)

    assert combined == {
        "name": "en-GB",
        "date_order": "DMY",
        "skip": ["at", "on"],
        "relative-type": {
            "1 day ago": ["yesterday", "yday"],
            "in 1 day": ["tomorrow"],
            "0 day ago": ["today"],
        },
        "pertain": ["of"],
        "in": ["in"],
    }
    # The keys of the first dict come first, then the new keys of the second
    # one, each in their order.
    assert list(combined) == [
        "name",
        "date_order",
        "skip",
        "relative-type",
        "pertain",
        "in",
    ]
    assert list(combined["relative-type"]) == ["1 day ago", "in 1 day", "0 day ago"]
    assert language_info == original_language_info
    assert locale_info == original_locale_info


def test_apply_tzdatabase_timezone() -> None:
    date = utc.localize(datetime(2015, 12, 12, 10, 12))
    converted = apply_tzdatabase_timezone(date, "Asia/Karachi")
    assert converted.utcoffset() == timedelta(hours=5)
    assert converted.replace(tzinfo=None) == datetime(2015, 12, 12, 15, 12)
    # A date that is already in UTC is returned as is.
    assert apply_tzdatabase_timezone(date, "UTC") is date
    with pytest.raises(UnknownTimeZoneError):
        apply_tzdatabase_timezone(date, "Asia/Karach")


class _FrozenDateTime(datetime):
    """A datetime class whose now() is 15 April 2020."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls(2020, 4, 15, tzinfo=tz)


@pytest.mark.parametrize(
    ("prefer_day_of_month", "current_day", "expected"),
    [
        ("first", None, datetime(2015, 2, 1)),
        ("last", None, datetime(2015, 2, 28)),
        ("current", 10, datetime(2015, 2, 10)),
        # Without a current day, the day of today is used.
        ("current", None, datetime(2015, 2, 15)),
        # February 2015 has no 30th, so its last day is used.
        ("current", 30, datetime(2015, 2, 28)),
    ],
)
def test_set_correct_day_from_settings(
    prefer_day_of_month: str, current_day: int | None, expected: datetime
) -> None:
    with patch("dateparser.utils.datetime", _FrozenDateTime):
        date = set_correct_day_from_settings(
            datetime(2015, 2, 20),
            settings.replace(PREFER_DAY_OF_MONTH=prefer_day_of_month),
            current_day,
        )
    assert date == expected


@pytest.mark.parametrize(
    ("prefer_month_of_year", "current_month", "expected"),
    [
        ("first", None, datetime(2015, 1, 30)),
        ("last", None, datetime(2015, 12, 30)),
        ("current", 6, datetime(2015, 6, 30)),
        # Without a current month, the month of today is used.
        ("current", None, datetime(2015, 4, 30)),
        # February has no 30th, so the last month is used, as it has been
        # since #1146.
        ("current", 2, datetime(2015, 12, 30)),
    ],
)
def test_set_correct_month_from_settings(
    prefer_month_of_year: str, current_month: int | None, expected: datetime
) -> None:
    with patch("dateparser.utils.datetime", _FrozenDateTime):
        date = set_correct_month_from_settings(
            datetime(2015, 8, 30),
            settings.replace(PREFER_MONTH_OF_YEAR=prefer_month_of_year),
            current_month,
        )
    assert date == expected


@pytest.mark.parametrize(
    ("handlers", "configures"),
    [
        pytest.param([], True, id="not-set-up"),
        pytest.param([logging.NullHandler()], False, id="set-up"),
    ],
)
def test_setup_logging(handlers: list[logging.Handler], configures: bool) -> None:
    """setup_logging() sets up logging only if the program has not. The
    handler, level and format it sets up are checked by
    test_get_logger_in_new_interpreter."""
    with (
        patch.object(logging.root, "handlers", handlers),
        patch("logging.config.dictConfig") as dict_config,
    ):
        setup_logging()
    assert dict_config.called is configures


def test_get_logger_in_new_interpreter() -> None:
    """In a program that has not set up logging, get_logger() logs every
    message, debug ones included, to the standard output. That works even if
    nothing has imported logging.config yet (#1457)."""
    root = Path(dateparser.__file__).resolve().parent.parent
    # A fresh interpreter: in this process, pytest has set up logging.
    code = "from dateparser.utils import get_logger; get_logger().debug('Oops')"
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} DEBUG: \[dateparser\] Oops\n",
        result.stdout,
    ), result.stdout
