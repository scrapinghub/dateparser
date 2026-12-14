import datetime as real_datetime
import functools
import os
import sys
import unittest
from collections.abc import Iterable
from datetime import datetime, timedelta
from datetime import timezone as dttz
from itertools import product
from time import monotonic, process_time, tzset
from typing import Any
from unittest.mock import Mock, patch

import pytest
import regex
from parameterized import param, parameterized

import dateparser
from dateparser import date
from dateparser.conf import Settings
from dateparser.date import DateData
from dateparser.languages.loader import default_loader
from dateparser.languages.locale import _MAX_TRANSLATIONS, Locale
from dateparser.search import search_dates
from tests import BaseTestCase, digits_unknown_to_int


class TestDateRangeFunction(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.result: list[datetime] = NotImplemented

    @parameterized.expand(
        [
            param(
                begin=datetime(2014, 6, 15),
                end=datetime(2014, 6, 25),
                expected_length=10,
            )
        ]
    )
    def test_date_range(
        self, begin: datetime, end: datetime, expected_length: int
    ) -> None:
        self.when_date_range_generated(begin, end)
        self.then_range_length_is(expected_length)
        self.then_all_dates_in_range_are_present(begin, end)
        self.then_range_is_in_ascending_order()

    @parameterized.expand(
        [
            param(
                begin=datetime(2014, 4, 15),
                end=datetime(2014, 6, 25),
                expected_months=[(2014, 4), (2014, 5), (2014, 6)],
            ),
            param(
                begin=datetime(2014, 4, 25),
                end=datetime(2014, 5, 5),
                expected_months=[(2014, 4), (2014, 5)],
            ),
            param(
                begin=datetime(2014, 4, 5),
                end=datetime(2014, 4, 25),
                expected_months=[(2014, 4)],
            ),
            param(
                begin=datetime(2014, 4, 25),
                end=datetime(2014, 6, 5),
                expected_months=[(2014, 4), (2014, 5), (2014, 6)],
            ),
        ]
    )
    def test_one_date_for_each_month(
        self, begin: datetime, end: datetime, expected_months: list[tuple[int, int]]
    ) -> None:
        self.when_date_range_generated(begin, end, months=1)
        self.then_expected_months_are(expected_months)

    @parameterized.expand(
        [
            "year",
            "month",
            "week",
            "day",
            "hour",
            "minute",
            "second",
        ]
    )
    def test_should_reject_easily_mistaken_dateutil_arguments(
        self, invalid_period: str
    ) -> None:
        self.when_date_range_generated(
            begin=datetime(2014, 6, 15),
            end=datetime(2014, 6, 25),
            **{invalid_period: 1},
        )
        self.then_period_was_rejected(invalid_period)

    def when_date_range_generated(
        self, begin: datetime, end: datetime, **size: int
    ) -> None:
        try:
            self.result = list(date.date_range(begin, end, **size))
        except Exception as error:
            self.error = error

    def then_expected_months_are(self, expected: list[tuple[int, int]]) -> None:
        self.assertEqual(expected, [(d.year, d.month) for d in self.result])

    def then_range_length_is(self, expected_length: int) -> None:
        self.assertEqual(expected_length, len(self.result))

    def then_all_dates_in_range_are_present(
        self, begin: datetime, end: datetime
    ) -> None:
        date_under_test = begin
        while date_under_test < end:
            self.assertIn(date_under_test, self.result)
            date_under_test += timedelta(days=1)

    def then_range_is_in_ascending_order(self) -> None:
        for i in range(len(self.result) - 1):
            self.assertLess(self.result[i], self.result[i + 1])

    def then_period_was_rejected(self, period: str) -> None:
        self.then_error_was_raised(ValueError, [f"Invalid argument: {period}"])


class TestGetIntersectingPeriodsFunction(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.result: list[datetime] = NotImplemented

    @parameterized.expand(
        [param(low=datetime(2014, 6, 15), high=datetime(2014, 6, 16), length=1)]
    )
    def test_date_arguments_and_date_range_with_default_post_days(
        self, low: datetime, high: datetime, length: int
    ) -> None:
        self.when_intersecting_period_calculated(low, high, period_size="day")
        self.then_all_dates_in_range_are_present(begin=low, end=high)
        self.then_date_range_length_is(length)

    @parameterized.expand(
        [
            param(
                low=datetime(2014, 4, 15),
                high=datetime(2014, 6, 25),
                expected_results=[
                    datetime(2014, 4, 1),
                    datetime(2014, 5, 1),
                    datetime(2014, 6, 1),
                ],
            ),
            param(
                low=datetime(2014, 4, 25),
                high=datetime(2014, 5, 5),
                expected_results=[datetime(2014, 4, 1), datetime(2014, 5, 1)],
            ),
            param(
                low=datetime(2014, 4, 5),
                high=datetime(2014, 4, 25),
                expected_results=[datetime(2014, 4, 1)],
            ),
            param(
                low=datetime(2014, 4, 25),
                high=datetime(2014, 6, 5),
                expected_results=[
                    datetime(2014, 4, 1),
                    datetime(2014, 5, 1),
                    datetime(2014, 6, 1),
                ],
            ),
            param(
                low=datetime(2014, 4, 25),
                high=datetime(2014, 4, 25),
                expected_results=[],
            ),
            param(
                low=datetime(2014, 12, 31),
                high=datetime(2015, 1, 1),
                expected_results=[datetime(2014, 12, 1)],
            ),
        ]
    )
    def test_dates_in_intersecting_period_should_use_first_day_when_period_is_month(
        self, low: datetime, high: datetime, expected_results: list[datetime]
    ) -> None:
        self.when_intersecting_period_calculated(low, high, period_size="month")
        self.then_results_are(expected_results)

    @parameterized.expand(
        [
            param(
                low=datetime(2012, 4, 18),
                high=datetime(2014, 9, 22),
                expected_results=[
                    datetime(2012, 1, 1, 0, 0),
                    datetime(2013, 1, 1, 0, 0),
                    datetime(2014, 1, 1, 0, 0),
                ],
            ),
            param(
                low=datetime(2013, 8, 5),
                high=datetime(2014, 5, 15),
                expected_results=[
                    datetime(2013, 1, 1, 0, 0),
                    datetime(2014, 1, 1, 0, 0),
                ],
            ),
            param(
                low=datetime(2008, 4, 5),
                high=datetime(2010, 1, 1),
                expected_results=[
                    datetime(2008, 1, 1, 0, 0),
                    datetime(2009, 1, 1, 0, 0),
                ],
            ),
            param(
                low=datetime(2014, 1, 1),
                high=datetime(2016, 8, 22),
                expected_results=[
                    datetime(2014, 1, 1, 0, 0),
                    datetime(2015, 1, 1, 0, 0),
                    datetime(2016, 1, 1, 0, 0),
                ],
            ),
            param(
                low=datetime(2001, 7, 11),
                high=datetime(2001, 10, 16),
                expected_results=[datetime(2001, 1, 1, 0, 0)],
            ),
            param(
                low=datetime(2017, 1, 1), high=datetime(2017, 1, 1), expected_results=[]
            ),
        ]
    )
    def test_dates_in_intersecting_period_should_use_first_month_and_first_day_when_period_is_year(
        self, low: datetime, high: datetime, expected_results: list[datetime]
    ) -> None:
        self.when_intersecting_period_calculated(low, high, period_size="year")
        self.then_results_are(expected_results)

    @parameterized.expand(
        [
            param(
                low=datetime(2014, 4, 15),
                high=datetime(2014, 5, 15),
                period_size="month",
                expected_results=[datetime(2014, 4, 1), datetime(2014, 5, 1)],
            ),
            param(
                low=datetime(2014, 10, 30, 4, 30),
                high=datetime(2014, 11, 7, 5, 20),
                period_size="week",
                expected_results=[datetime(2014, 10, 27), datetime(2014, 11, 3)],
            ),
            param(
                low=datetime(2014, 8, 13, 13, 21),
                high=datetime(2014, 8, 14, 14, 7),
                period_size="day",
                expected_results=[datetime(2014, 8, 13), datetime(2014, 8, 14)],
            ),
            param(
                low=datetime(2014, 5, 11, 22, 4),
                high=datetime(2014, 5, 12, 0, 5),
                period_size="hour",
                expected_results=[
                    datetime(2014, 5, 11, 22, 0),
                    datetime(2014, 5, 11, 23, 0),
                    datetime(2014, 5, 12, 0, 0),
                ],
            ),
            param(
                low=datetime(2014, 4, 25, 11, 11, 11),
                high=datetime(2014, 4, 25, 11, 12, 11),
                period_size="minute",
                expected_results=[
                    datetime(2014, 4, 25, 11, 11, 0),
                    datetime(2014, 4, 25, 11, 12, 0),
                ],
            ),
            param(
                low=datetime(2014, 12, 31, 23, 59, 58, 500),
                high=datetime(2014, 12, 31, 23, 59, 59, 600),
                period_size="second",
                expected_results=[
                    datetime(2014, 12, 31, 23, 59, 58, 0),
                    datetime(2014, 12, 31, 23, 59, 59, 0),
                ],
            ),
        ]
    )
    def test_periods(
        self,
        low: datetime,
        high: datetime,
        period_size: str,
        expected_results: list[datetime],
    ) -> None:
        self.when_intersecting_period_calculated(low, high, period_size=period_size)
        self.then_results_are(expected_results)

    @parameterized.expand(
        [
            param("years"),
            param("months"),
            param("days"),
            param("hours"),
            param("minutes"),
            param("seconds"),
            param("microseconds"),
            param("some_period"),
        ]
    )
    def test_should_reject_easily_mistaken_dateutil_arguments(
        self, period_size: str
    ) -> None:
        self.when_intersecting_period_calculated(
            low=datetime(2014, 6, 15),
            high=datetime(2014, 6, 25),
            period_size=period_size,
        )
        self.then_error_was_raised(ValueError, ["Invalid period: " + str(period_size)])

    @parameterized.expand(
        [
            param(
                low=datetime(2014, 4, 15),
                high=datetime(2014, 4, 14),
                period_size="month",
            ),
            param(
                low=datetime(2014, 4, 25),
                high=datetime(2014, 4, 25),
                period_size="month",
            ),
        ]
    )
    def test_empty_period(
        self, low: datetime, high: datetime, period_size: str
    ) -> None:
        self.when_intersecting_period_calculated(low, high, period_size)
        self.then_period_is_empty()

    def when_intersecting_period_calculated(
        self, low: datetime, high: datetime, period_size: str
    ) -> None:
        try:
            self.result = list(
                date.get_intersecting_periods(low, high, period=period_size)
            )
        except Exception as error:
            self.error = error

    def then_results_are(self, expected_results: list[datetime]) -> None:
        self.assertEqual(expected_results, self.result)

    def then_date_range_length_is(self, size: int) -> None:
        self.assertEqual(size, len(self.result))

    def then_all_dates_in_range_are_present(
        self, begin: datetime, end: datetime
    ) -> None:
        date_under_test = begin
        while date_under_test < end:
            self.assertIn(date_under_test, self.result)
            date_under_test += timedelta(days=1)

    def then_period_is_empty(self) -> None:
        self.assertEqual([], self.result)


class TestParseWithFormatsFunction(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.result: DateData = NotImplemented

    @parameterized.expand(
        [
            param(date_string="yesterday", date_formats=["%Y-%m-%d"]),
        ]
    )
    def test_date_with_not_matching_format_is_not_parsed(
        self, date_string: str, date_formats: list[str]
    ) -> None:
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_not_parsed()

    @parameterized.expand(
        [
            param(
                date_string="25-03-14",
                date_formats=["%d-%m-%y"],
                expected_result=datetime(2014, 3, 25),
            ),
        ]
    )
    def test_should_parse_date(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_parsed_period_is("day")
        self.then_parsed_date_is(expected_result)

    @parameterized.expand(
        [
            ("01.24-1", "%W.%y-%w", datetime(2024, 1, 1)),
            ("2024-01-1", "%Y-%U-%w", datetime(2024, 1, 8)),
            ("2023-00-1", "%Y-%W-%w", datetime(2022, 12, 26)),
            ("2024-09-4", "%Y-%W-%u", datetime(2024, 2, 29)),
            ("2024-09-Thu", "%Y-%W-%a", datetime(2024, 2, 29)),
            ("2024-08-Thursday", "%Y-%U-%A", datetime(2024, 2, 29)),
            ("01.2024-1", "%V.%G-%u", datetime(2024, 1, 1)),
            ("2019-W01-1", "%G-W%V-%u", datetime(2018, 12, 31)),
            ("2020-W53-5", "%G-W%V-%u", datetime(2021, 1, 1)),
            ("2020-W53-Fri", "%G-W%V-%a", datetime(2021, 1, 1)),
            ("2020-W53-Friday", "%G-W%V-%A", datetime(2021, 1, 1)),
            ("2020-W53-5", "%G-W%V-%w", datetime(2021, 1, 1)),
        ]
    )
    def test_should_preserve_complete_week_date(
        self, text: str, fmt: str, expected: datetime
    ) -> None:
        self.given_now(2026, 9, 15)
        for preference in ("first", "last", "current"):
            with self.subTest(preference=preference):
                settings = {
                    "RELATIVE_BASE": datetime(2026, 9, 15),
                    "PREFER_DAY_OF_MONTH": preference,
                    "PREFER_MONTH_OF_YEAR": preference,
                    "PARSERS": ["custom-formats"],
                }
                parsed = date.DateDataParser(settings=settings).get_date_data(
                    text, date_formats=[fmt]
                )
                self.assertEqual(parsed.date_obj, expected)
                self.assertEqual(parsed.period, "day")
                self.assertEqual(
                    dateparser.parse(text, date_formats=[fmt], settings=settings),
                    expected,
                )

    @parameterized.expand(
        [
            ("2024-09", "%Y-%W", 2024),
            ("2024-1", "%Y-%w", 2024),
            ("2024-%W-1", "%Y-%%W-%w", 2024),
            ("2024-01-%w", "%Y-%W-%%w", 2024),
            ("09-1", "%W-%w", 2026),
        ]
    )
    def test_incomplete_week_date_keeps_date_preferences(
        self, text: str, fmt: str, year: int
    ) -> None:
        self.given_now(2026, 9, 15)
        settings = Settings().replace(
            RELATIVE_BASE=datetime(2026, 9, 15),
            PREFER_DAY_OF_MONTH="last",
            PREFER_MONTH_OF_YEAR="last",
        )
        self.when_date_is_parsed_with_formats(text, [fmt], settings)
        self.then_parsed_date_is(datetime(year, 12, 31))
        self.then_parsed_period_is("year")

    @parameterized.expand(
        [
            ("2024-W01", "%G-W%V"),
            ("2024-W01-1", "%Y-W%V-%u"),
            ("2024-W01-1", "%G-W%W-%u"),
            ("2024-W01-8", "%G-W%V-%u"),
        ]
    )
    def test_invalid_iso_week_date_is_not_parsed(self, text: str, fmt: str) -> None:
        self.when_date_is_parsed_with_formats(text, [fmt])
        self.then_date_was_not_parsed()

    @parameterized.expand(
        [
            param(
                date_string="2023-100",
                date_formats=["%Y-%j"],
                expected_result=datetime(2023, 4, 10),
            ),
            param(
                date_string="2024-060",
                date_formats=["%Y-%j"],
                expected_result=datetime(2024, 2, 29),
            ),
            param(
                date_string="2023 060",
                date_formats=["%Y %j"],
                expected_result=datetime(2023, 3, 1),
            ),
        ]
    )
    def test_should_parse_day_of_year_format(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        """Format %%j (day of year) should correctly set both month and day."""
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_parsed_period_is("day")
        self.then_parsed_date_is(expected_result)

    @parameterized.expand(
        [
            param(
                date_string="1999001",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 1, 1),
            ),
            param(
                date_string="1999050",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 2, 19),
            ),
            param(
                date_string="1999032",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 2, 1),
            ),
            param(
                date_string="1999059",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 2, 28),
            ),
            param(
                date_string="1999060",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 3, 1),
            ),
            param(
                date_string="1999365",
                date_formats=["%Y%j"],
                expected_result=datetime(1999, 12, 31),
            ),
            param(
                date_string="2000060",
                date_formats=["%Y%j"],
                expected_result=datetime(2000, 2, 29),
            ),
            param(
                date_string="2000366",
                date_formats=["%Y%j"],
                expected_result=datetime(2000, 12, 31),
            ),
        ]
    )
    def test_should_parse_day_of_year_boundaries(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        """Format %%j (day of year) should handle month and leap year edges."""
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_parsed_period_is("day")
        self.then_parsed_date_is(expected_result)

    @parameterized.expand(
        [
            # 366 is only a valid day of year in leap years, and must not be
            # rolled over into the next year.
            param(date_string="1999366", date_formats=["%Y%j"]),
            param(date_string="2023-366", date_formats=["%Y-%j"]),
            param(date_string="1900366", date_formats=["%Y%j"]),
            param(date_string="2100 366", date_formats=["%Y %j"]),
            # Values that are out of the %j range altogether.
            param(date_string="1999000", date_formats=["%Y%j"]),
            param(date_string="1999367", date_formats=["%Y%j"]),
            param(date_string="1999777", date_formats=["%Y%j"]),
        ]
    )
    def test_should_not_parse_out_of_range_day_of_year(
        self, date_string: str, date_formats: list[str]
    ) -> None:
        """Format %%j (day of year) should reject days the year does not have."""
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_not_parsed()

    @parameterized.expand(
        [
            param(
                date_string="09.16",
                date_formats=["%m.%d"],
                expected_month=9,
                expected_day=16,
            ),
        ]
    )
    def test_should_use_current_year_for_dates_without_year(
        self,
        date_string: str,
        date_formats: list[str],
        expected_month: int,
        expected_day: int,
    ) -> None:
        self.given_now(2015, 2, 4)
        self.when_date_is_parsed_with_formats(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_parsed_period_is("day")
        self.then_parsed_date_is(datetime(2015, expected_month, expected_day))

    @parameterized.expand(
        [
            param(
                date_string="August 2014",
                date_formats=["%B %Y"],
                expected_year=2014,
                expected_month=8,
                today_day=12,
                prefer_day_of_month="first",
                expected_day=1,
            ),
            param(
                date_string="August 2014",
                date_formats=["%B %Y"],
                expected_year=2014,
                expected_month=8,
                today_day=12,
                prefer_day_of_month="last",
                expected_day=31,
            ),
            param(
                date_string="August 2014",
                date_formats=["%B %Y"],
                expected_year=2014,
                expected_month=8,
                today_day=12,
                prefer_day_of_month="current",
                expected_day=12,
            ),
        ]
    )
    def test_should_use_correct_day_from_settings_for_dates_without_day(
        self,
        date_string: str,
        date_formats: list[str],
        expected_year: int,
        expected_month: int,
        today_day: int,
        prefer_day_of_month: str,
        expected_day: int,
    ) -> None:
        self.given_now(2014, 8, today_day)
        settings_mod = Settings()
        settings_mod.PREFER_DAY_OF_MONTH = prefer_day_of_month
        self.when_date_is_parsed_with_formats(date_string, date_formats, settings_mod)
        self.then_date_was_parsed()
        self.then_parsed_period_is("month")
        self.then_parsed_date_is(
            datetime(year=expected_year, month=expected_month, day=expected_day)
        )

    @parameterized.expand(
        [
            param(
                date_string="2014",
                date_formats=["%Y"],
                expected_year=2014,
                prefer_month_of_year="first",
                current_month=7,
                expected_month=1,
                expected_day=1,
            ),
            param(
                date_string="2014",
                date_formats=["%Y"],
                expected_year=2014,
                prefer_month_of_year="current",
                current_month=7,
                expected_month=7,
                expected_day=1,
            ),
            param(
                date_string="2014",
                date_formats=["%Y"],
                expected_year=2014,
                prefer_month_of_year="last",
                current_month=7,
                expected_month=12,
                expected_day=1,
            ),
        ]
    )
    def test_should_use_correct_month_from_settings_for_dates_without_month(
        self,
        date_string: str,
        date_formats: list[str],
        expected_year: int,
        prefer_month_of_year: str,
        current_month: int,
        expected_month: int,
        expected_day: int,
    ) -> None:
        self.given_now(2014, current_month, 1)
        settings_mod = Settings()
        settings_mod.PREFER_MONTH_OF_YEAR = prefer_month_of_year
        self.when_date_is_parsed_with_formats(date_string, date_formats, settings_mod)
        self.then_date_was_parsed()
        self.then_parsed_period_is("year")
        self.then_parsed_date_is(
            datetime(year=expected_year, month=expected_month, day=expected_day)
        )

    @parameterized.expand(
        [
            param(
                date_string="2014",
                date_formats=["%Y"],
                current_day=15,
                current_month=4,
                prefer_day_of_month="last",
                prefer_month_of_year="last",
                expected_year=2014,
                expected_month=12,
                expected_day=31,
            )
        ]
    )
    def test_should_use_correct_day_n_month_from_settings_for_dates_without_day_n_month(
        self,
        date_string: str,
        date_formats: list[str],
        current_day: int,
        current_month: int,
        prefer_day_of_month: str,
        prefer_month_of_year: str,
        expected_year: int,
        expected_month: int,
        expected_day: int,
    ) -> None:
        self.given_now(2014, current_month, current_day)
        settings_mod = Settings()
        settings_mod.PREFER_DAY_OF_MONTH = prefer_day_of_month
        settings_mod.PREFER_MONTH_OF_YEAR = prefer_month_of_year
        self.when_date_is_parsed_with_formats(date_string, date_formats, settings_mod)
        self.then_date_was_parsed()
        self.then_parsed_period_is("year")
        self.then_parsed_date_is(
            datetime(year=expected_year, month=expected_month, day=expected_day)
        )

    def given_now(self, year: int, month: int, day: int, **time: Any) -> None:
        now = datetime(year, month, day, **time)
        datetime_mock = Mock(wraps=datetime)
        datetime_mock.utcnow = Mock(return_value=now)
        datetime_mock.now = Mock(return_value=now)
        datetime_mock.today = Mock(return_value=now)
        self.add_patch(patch("dateparser.date.datetime", new=datetime_mock))
        self.add_patch(patch("dateparser.utils.datetime", new=datetime_mock))

    def when_date_is_parsed_with_formats(
        self,
        date_string: str,
        date_formats: Iterable[str],
        custom_settings: Settings | None = None,
    ) -> None:
        self.result = date.parse_with_formats(
            date_string, date_formats, custom_settings or Settings()
        )

    def then_date_was_not_parsed(self) -> None:
        self.assertIsNotNone(self.result)
        self.assertIsNone(self.result["date_obj"])

    def then_date_was_parsed(self) -> None:
        self.assertIsNotNone(self.result)
        self.assertIsNotNone(self.result["date_obj"])

    def then_parsed_date_is(self, date_obj: datetime) -> None:
        self.assertEqual(date_obj.date(), self.result["date_obj"].date())

    def then_parsed_period_is(self, period: str) -> None:
        self.assertEqual(period, self.result["period"])


@functools.cache
def _english_letter_variants() -> tuple[tuple[str, str], ...]:
    """Return the pairs of a letter of the English month and weekday names and
    a letter that the regex module takes for it when ignoring case and that
    ``str.lower()`` does not turn into it."""
    letters = sorted({c for w in (*date._MONTHS, *date._WEEKDAYS) for c in w})
    candidates = [
        c
        for c in map(chr, range(sys.maxunicode + 1))
        if (c.lower() != c or c.upper() != c or c.casefold() != c)
        and regex.fullmatch(r"\w", c)
    ]
    return tuple(
        (letter, c)
        for letter in letters
        for c in candidates
        if c.lower() != letter
        and regex.fullmatch(regex.escape(letter), c, flags=regex.IGNORECASE)
    )


class TestDateDataParser(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.parser: date.DateDataParser = NotImplemented
        self.result: DateData = NotImplemented
        self.multiple_results: list[DateData | Exception] = NotImplemented

    @parameterized.expand(
        [
            param("10:04am EDT"),
            param("9pm UTC"),
        ]
    )
    def test_time_without_date_should_use_today(self, date_string: str) -> None:
        self.given_parser(settings={"RELATIVE_BASE": datetime(2020, 7, 19)})
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_parsed()
        self.then_parsed_date_is(datetime(2020, 7, 19).date())

    @parameterized.expand(
        [
            # Today
            param("today", days_ago=0),
            param("Today", days_ago=0),
            param("TODAY", days_ago=0),
            param("Сегодня", days_ago=0),
            param("Hoje", days_ago=0),
            param("Oggi", days_ago=0),
            # Yesterday
            param("yesterday", days_ago=1),
            param(" Yesterday \n", days_ago=1),
            param("Ontem", days_ago=1),
            param("Ieri", days_ago=1),
            param("вчера", days_ago=1),
            param("снощи", days_ago=1),
            # Day before yesterday
            param("the day before yesterday", days_ago=2),
            param("The DAY before Yesterday", days_ago=2),
            param("Anteontem", days_ago=2),
            param("Avant-hier", days_ago=2),
            param("вчера", days_ago=1),
            param("снощи", days_ago=1),
        ]
    )
    def test_temporal_nouns_are_parsed(self, date_string: str, days_ago: int) -> None:
        self.given_parser()
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_parsed()
        self.then_date_is_n_days_ago(days=days_ago)

    def test_should_not_assume_language_too_early(self) -> None:
        dates_to_parse = {
            "07/07/2014": datetime(2014, 7, 7).date(),  # any language
            "07.jul.2014 | 12:52": datetime(2014, 7, 7).date(),  # en, es, pt, nl
            "07.ago.2014 | 12:52": datetime(2014, 8, 7).date(),  # es, it, pt
            "07.feb.2014 | 12:52": datetime(
                2014, 2, 7
            ).date(),  # en, de, es, it, nl, ro
            "07.ene.2014 | 12:52": datetime(2014, 1, 7).date(),  # es
        }

        self.given_parser(
            restrict_to_languages=["en", "de", "fr", "it", "pt", "nl", "ro", "es", "ru"]
        )
        self.when_multiple_dates_are_parsed(dates_to_parse.keys())
        self.then_all_results_were_parsed()
        self.then_parsed_dates_are(list(dates_to_parse.values()))

    @parameterized.expand(
        [
            param(date_string="11 Marzo, 2014", locale="es"),
            param(date_string="13 Septiembre, 2014", locale="es"),
            param(date_string="Сегодня", locale="ru"),
            param(date_string="Avant-hier", locale="fr"),
            param(date_string="Anteontem", locale="pt"),
            param(date_string="ธันวาคม 11, 2014, 08:55:08 PM", locale="th"),
            param(date_string="Anteontem", locale="pt"),
            param(date_string="14 aprilie 2014", locale="ro"),
            param(date_string="11 Ağustos, 2014", locale="tr"),
            param(date_string="pon 16. čer 2014 10:07:43", locale="cs"),
            param(date_string="24 януари 2015г.", locale="bg"),
        ]
    )
    def test_returned_detected_locale_should_be(
        self, date_string: str, locale: str
    ) -> None:
        self.given_parser()
        self.when_date_string_is_parsed(date_string)
        self.then_detected_locale(locale)

    def test_try_previous_locales_false(self) -> None:
        self.given_parser(try_previous_locales=False)
        self.when_date_string_is_parsed("Mañana")  # es
        self.then_detected_locale("es")
        self.when_date_string_is_parsed("2020-05-01")
        self.then_detected_locale("en")

    def test_try_previous_locales_true(self) -> None:
        self.given_parser(try_previous_locales=True)
        self.when_date_string_is_parsed("Mañana")  # es
        self.then_detected_locale("es")
        self.when_date_string_is_parsed("2020-05-01")
        self.then_detected_locale("es")

    @parameterized.expand(
        [
            param(date_string="2020-13-45"),
            param(date_string="2020-13-45 pm"),
        ]
    )
    def test_failed_attempts_skip_equivalent_locales(self, date_string: str) -> None:
        # Locales that translate the string identically and share a date
        # order can only fail the same way, so a failing string is tried once
        # per date order, not on every one of the 200+ locales.
        max_attempts = len(
            {locale.info.get("date_order") for locale in default_loader.get_locales()}
        )
        self.given_parser()
        with patch.object(
            date._DateLocaleParser,
            "_parse_translation",
            autospec=True,
            side_effect=date._DateLocaleParser._parse_translation,
        ) as parse:
            self.when_date_string_is_parsed(date_string)
        self.then_date_was_not_parsed()
        self.assertLessEqual(parse.call_count, max_attempts)

    @parameterized.expand(
        [param("MMX"), param("the MCC,"), param("Jan MMM"), param("12 MCC")]
    )
    def test_short_roman_numeral_is_not_parsed_without_a_month(
        self, date_string: str
    ) -> None:
        self.given_parser(restrict_to_languages=["en"])
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_not_parsed()

    def test_try_previous_locales_order_deterministic(self) -> None:
        self.given_parser(try_previous_locales=True)
        self.when_date_string_is_parsed("Mañana")  # es
        self.then_detected_locale("es")
        self.when_date_string_is_parsed("Понедельник")  # ru
        self.then_detected_locale("ru")
        self.then_previous_locales_is(["es", "ru"])

    @parameterized.expand(
        [
            param("2014-10-09T17:57:39+00:00"),
        ]
    )
    def test_get_date_data_should_not_strip_timezone_info(
        self, date_string: str
    ) -> None:
        self.given_parser()
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_parsed()
        self.then_parsed_date_has_timezone()

    def test_ignore_surrounding_text_setting_parses_wrapped_date(self) -> None:
        # Issue #518: a date wrapped in harmless extra text is parsed when the
        # ``IGNORE_SURROUNDING_TEXT`` setting is enabled.
        self.given_parser(
            restrict_to_languages=["fr"], settings={"IGNORE_SURROUNDING_TEXT": True}
        )
        self.when_date_string_is_parsed("Actualisé le 17 avril 2019")
        self.then_date_was_parsed()
        self.then_parsed_datetime_is(datetime(2019, 4, 17))
        self.then_detected_locale("fr")
        self.then_period_is("day")

    def test_get_date_data_ignores_surrounding_text_only_when_enabled(self) -> None:
        # The safety property of the ``IGNORE_SURROUNDING_TEXT`` setting: by
        # default, ``get_date_data`` keeps requiring the whole string to be a
        # date, so language detection and ``search_dates`` are unaffected.
        self.given_parser(restrict_to_languages=["fr"])
        self.when_date_string_is_parsed("Actualisé le 17 avril 2019")
        self.then_date_was_not_parsed()

    def test_ignore_surrounding_text_with_try_previous_locales(self) -> None:
        self.given_parser(
            restrict_to_languages=["fr", "en"],
            try_previous_locales=True,
            settings={"IGNORE_SURROUNDING_TEXT": True},
        )
        self.when_date_string_is_parsed("Actualisé le 17 avril 2019")
        self.then_parsed_datetime_is(datetime(2019, 4, 17))
        self.then_previous_locales_is(["fr"])
        self.when_date_string_is_parsed("Publié le 16 avril 2019")
        self.then_parsed_datetime_is(datetime(2019, 4, 16))
        self.then_previous_locales_is(["fr"])

    @parameterized.expand(
        [
            param(
                date_string="14 giu 13",
                date_formats=["%y %B %d"],
                expected_result=datetime(2014, 6, 13),
            ),
            param(
                date_string="14_luglio_15",
                date_formats=["%y_%B_%d"],
                expected_result=datetime(2014, 7, 15),
            ),
            param(
                date_string="14_LUGLIO_15",
                date_formats=["%y_%B_%d"],
                expected_result=datetime(2014, 7, 15),
            ),
            param(
                date_string="10.01.2016, 20:35",
                date_formats=["%d.%m.%Y, %H:%M"],
                expected_result=datetime(2016, 1, 10, 20, 35),
            ),
        ]
    )
    def test_parse_date_using_format(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser()
        self.when_date_string_is_parsed(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_period_is("day")
        self.then_parsed_datetime_is(expected_result)

    @parameterized.expand(
        [
            param("xxxx junio 2020", ["xxxx %B %Y"], datetime(2020, 6, 1)),
            param(
                "el 15 de junio de 2020", ["el %d de %B de %Y"], datetime(2020, 6, 15)
            ),
            param(
                "15 ENE, semana 3, 2020", ["%d %b, semana 3, %Y"], datetime(2020, 1, 15)
            ),
            param("mar, 16 jun 2020", ["%a, %d %b %Y"], datetime(2020, 6, 16)),
        ]
    )
    def test_parse_date_using_format_with_literal_text(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        self.given_parser(
            restrict_to_languages=["es"], settings={"PREFER_DAY_OF_MONTH": "first"}
        )
        self.when_date_string_is_parsed(date_string, date_formats)
        self.then_parsed_datetime_is(expected_result)
        self.then_detected_locale("es")

    def test_translate_names_yields_a_bounded_number_of_readings(self) -> None:
        # Spanish "mar" is both "martes" and "marzo", so each "mar" doubles
        # the number of possible readings of the string.
        locale = default_loader.get_locale("es")
        date_string = " ".join(["mar"] * 12)
        readings = list(date._translate_names(date_string, "%a %d %b %Y", locale))
        assert len(readings) == _MAX_TRANSLATIONS
        assert len(set(readings)) == _MAX_TRANSLATIONS

    @parameterized.expand(
        [
            param("5 September 2020", ["%d %B %Y"], "en"),
            param("5 SEPTEMBER 2020", ["%d %B %Y"], "en"),
            param("5 sEpTeMbEr 2020", ["%d %B %Y"], "en"),
            param("5 Sep 2020", ["%d %b %Y"], "en"),
            param("SATURDAY 5 September 2020", ["%A %d %B %Y"], "en"),
            param("Sat 5 September 2020", ["%a %d %B %Y"], "en"),
            param(
                "5 \u03bc\u03ac\u03c1 2020", ["%d %B %Y"], "el", datetime(2020, 3, 5)
            ),
            param(
                "5 \u039c\u03ac\u03c1 2020", ["%d %B %Y"], "el", datetime(2020, 3, 5)
            ),
            param("5 Aral\u0131k 2020", ["%d %B %Y"], "tr", datetime(2020, 12, 5)),
        ]
    )
    def test_parse_date_using_format_with_names_of_known_spelling(
        self,
        date_string: str,
        date_formats: list[str],
        language: str,
        expected_result: datetime = datetime(2020, 9, 5),
    ) -> None:
        result = dateparser.parse(
            date_string, date_formats=date_formats, languages=[language]
        )
        assert result == expected_result

    @parameterized.expand(
        [
            # (date string, date formats, language, letter, the letter that
            # the pattern of the names takes it for, expected result)
            param("\u017feptember 5 2020", ["%B %d %Y"], "en", "\u017f", "s"),
            param("5 \u017fep 2020", ["%d %b %Y"], "en", "\u017f", "s"),
            param(
                "\u017faturday 5 September 2020", ["%A %d %B %Y"], "en", "\u017f", "s"
            ),
            param("\u017fat 5 September 2020", ["%a %d %B %Y"], "en", "\u017f", "s"),
            param(
                "5 \u03c2\u03b5\u03c0\u03c4\u03b5\u03bc\u03b2\u03c1\u03af\u03bf\u03c5 2020",
                ["%d %B %Y"],
                "el",
                "\u03c2",
                "\u03c3",
            ),
            param(
                "5 \u00b5\u03ac\u03c1 2020",
                ["%d %B %Y"],
                "el",
                "\u00b5",
                "\u03bc",
                datetime(2020, 3, 5),
            ),
            param(
                "5 APR\u0130L 2020",
                ["%d %B %Y"],
                "en",
                "\u0130",
                "i",
                datetime(2020, 4, 5),
            ),
            param(
                "5 ARALIK 2020",
                ["%d %B %Y"],
                "tr",
                "I",
                "\u0131",
                datetime(2020, 12, 5),
            ),
        ]
    )
    def test_parse_date_using_format_with_a_letter_equal_to_another_in_names(
        self,
        date_string: str,
        date_formats: list[str],
        language: str,
        letter: str,
        same_as: str,
        expected_result: datetime = datetime(2020, 9, 5),
    ) -> None:
        # The regex module ignores case in a way that str.lower() does not
        # follow, e.g. it takes "\u017f" for "s", which "\u017f".lower() does not.
        flags = regex.IGNORECASE
        if not regex.fullmatch(regex.escape(same_as), letter, flags=flags):
            self.skipTest(f"the regex module does not take {letter!r} for {same_as!r}")
        result = dateparser.parse(
            date_string, date_formats=date_formats, languages=[language]
        )
        assert result == expected_result

    def test_translate_names_reads_every_spelling_that_the_pattern_matches(
        self,
    ) -> None:
        variants = _english_letter_variants()
        if not variants:
            self.skipTest("the regex module takes no such letter for an English one")
        locale = default_loader.get_locale("en")
        date_format = "%A %B"
        for letter, variant in variants:
            word = next(w for w in (*date._MONTHS, *date._WEEKDAYS) if letter in w)
            expected = list(date._translate_names(f"5 {word}", date_format, locale))
            assert expected
            spelled = f"5 {word.replace(letter, variant, 1)}"
            assert list(date._translate_names(spelled, date_format, locale)) == expected
        if ("s", "\u017f") in variants:
            # An expected value that does not come from the function itself.
            assert list(date._translate_names("5 \u017feptember", "%d %B", locale)) == [
                "5 september"
            ]

    def test_translate_names_yields_nothing_for_a_name_it_cannot_map(self) -> None:
        locale = default_loader.get_locale("en")
        names = (regex.compile("x", flags=regex.IGNORECASE), {"y": ["may"]})
        with patch.object(date, "_get_name_translations", return_value=names):
            assert list(date._translate_names("5 X 2020", "%d %B %Y", locale)) == []

    @parameterized.expand(
        [
            param(
                date_string="11/09/2007", date_formats={"date_formats": ["%d/%m/%Y"]}
            ),
            param(date_string="16.09.03 11:55", date_formats=111),
            param(date_string="08-01-1998", date_formats=12.56),
        ]
    )
    def test_parsing_date_using_invalid_type_date_format_must_raise_error(
        self, date_string: str, date_formats: object
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser()
        self.when_date_string_is_parsed(date_string, date_formats)  # type: ignore[arg-type]
        self.then_error_was_raised(
            TypeError,
            [
                "Date formats should be list, tuple or set of strings",
                f"'{type(date_formats).__name__}' object is not iterable",
            ],
        )

    @parameterized.expand(
        [
            param(date_string={"date": "12/11/1998"}),
            param(date_string=[2017, 12, 1]),
            param(date_string=2018),
            param(date_string=12.2000),
            param(date_string=datetime(year=2009, month=12, day=7)),
        ]
    )
    def test_parsing_date_using_invalid_type_date_string_must_raise_error(
        self, date_string: object
    ) -> None:
        self.given_parser()
        self.when_date_string_is_parsed(date_string)  # type: ignore[arg-type]
        self.then_error_was_raised(TypeError, ["Input type must be str"])

    @parameterized.expand(
        [
            param(
                date_string="2014/11/17 14:56 EDT",
                expected_result=datetime(2014, 11, 17, 18, 56),
            ),
        ]
    )
    def test_parse_date_with_timezones_not_using_formats(
        self, date_string: str, expected_result: datetime
    ) -> None:
        self.given_parser(settings={"TO_TIMEZONE": "UTC"})
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_parsed()
        self.then_period_is("day")
        self.result["date_obj"] = self.result["date_obj"].replace(tzinfo=None)
        self.then_parsed_datetime_is(expected_result)

    @parameterized.expand(
        [
            param(
                date_string="2014/11/17 14:56 EDT",
                date_formats=["%Y/%m/%d %H:%M EDT"],
                expected_result=datetime(2014, 11, 17, 14, 56),
            ),
        ]
    )
    def test_parse_date_with_timezones_using_formats_ignore_timezone(
        self, date_string: str, date_formats: list[str], expected_result: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser()
        self.when_date_string_is_parsed(date_string, date_formats)
        self.then_date_was_parsed()
        self.then_period_is("day")
        self.then_parsed_datetime_is(expected_result)

    @parameterized.expand(
        [
            param(
                settings={},
                expected_result=datetime(
                    2021, 9, 22, 12, 30, tzinfo=dttz(-timedelta(hours=10.5))
                ),
            ),
            param(
                settings={"TO_TIMEZONE": "UTC"},
                expected_result=datetime(2021, 9, 22, 23, 0, tzinfo=real_datetime.UTC),
            ),
            param(
                settings={"TIMEZONE": "Asia/Tokyo"},
                expected_result=datetime(
                    2021, 9, 23, 8, 0, tzinfo=dttz(timedelta(hours=9))
                ),
            ),
            param(
                settings={"RETURN_AS_TIMEZONE_AWARE": False},
                expected_result=datetime(2021, 9, 22, 12, 30),
            ),
            param(
                settings={},
                expected_result=datetime(
                    1999, 1, 26, 16, 32, 21, tzinfo=dttz(timedelta(hours=1))
                ),
                date_string="26 Jan 99 16:32:21 +0100",
                date_format="%d %b %y %H:%M:%S %z",
            ),
            param(
                settings={"PREFER_DATES_FROM": "future"},
                expected_result=datetime(
                    2099, 1, 26, 16, 32, 21, tzinfo=dttz(timedelta(hours=1))
                ),
                date_string="26 Jan 99 16:32:21 +0100",
                date_format="%d %b %y %H:%M:%S %z",
            ),
        ]
    )
    def test_parse_date_with_offset_using_formats(
        self,
        settings: dict[str, Any],
        expected_result: datetime,
        date_string: str = "2021-09-22 12:30-1030",
        date_format: str = "%Y-%m-%d %H:%M%z",
    ) -> None:
        self.given_parser(settings=settings)
        self.when_date_string_is_parsed(date_string, [date_format])
        self.then_date_was_parsed()
        date_obj = self.result["date_obj"]
        self.assertEqual(
            (expected_result, expected_result.utcoffset()),
            (date_obj, date_obj.utcoffset()),
        )

    @parameterized.expand(
        [
            param(
                date_string="08-08-2014\xa018:29",
                expected_result=datetime(2014, 8, 8, 18, 29),
            ),
        ]
    )
    def test_should_parse_with_no_break_space_in_dates(
        self, date_string: str, expected_result: datetime
    ) -> None:
        self.given_parser()
        self.when_date_string_is_parsed(date_string)
        self.then_date_was_parsed()
        self.then_period_is("day")
        self.then_parsed_datetime_is(expected_result)

    @parameterized.expand(
        [
            param(
                date_string="12 jan 1876",
                expected_result=(datetime(1876, 1, 12, 0, 0), "day", "en"),
            ),
            param(
                date_string="02/09/16",
                expected_result=(datetime(2016, 2, 9, 0, 0), "day", "en"),
            ),
            param(
                date_string="10 giu 2018",
                expected_result=(datetime(2018, 6, 10, 0, 0), "day", "it"),
            ),
            param(
                date_string="2 hours ago",
                expected_result=(datetime(2000, 1, 1, 10, 0), "day", "en"),
            ),
            param(
                date_string="tonight",
                expected_result=(datetime(2000, 1, 1, 20, 0), "day", "en"),
            ),
        ]
    )
    def test_get_date_tuple(
        self, date_string: str, expected_result: tuple[datetime, str, str]
    ) -> None:
        self.given_parser(settings={"RELATIVE_BASE": datetime(2000, 1, 1, 12, 0)})
        self.when_get_date_tuple_is_called(date_string)
        self.then_returned_tuple_is(expected_result)

    @parameterized.expand(
        [
            param(
                "Mo",
                datetime(2025, 7, 28, 0, 0),
            ),
            param(
                "Tu",
                datetime(2025, 7, 29, 0, 0),
            ),
            param(
                "We",
                datetime(2025, 7, 30, 0, 0),
            ),
            param(
                "Th",
                datetime(2025, 7, 31, 0, 0),
            ),
            param(
                "Fr",
                datetime(2025, 8, 1, 0, 0),
            ),
            param(
                "Sa",
                datetime(2025, 7, 26, 0, 0),
            ),
            param(
                "Su",
                datetime(2025, 7, 27, 0, 0),
            ),
        ]
    )
    def test_short_weekday_names(self, date_string: str, expected: datetime) -> None:
        if "Mo" in date_string:
            pytest.xfail(
                "Known bug: 'Mo' is being interpreted as a month instead of a weekday and needs to be fixed."
            )

        self.given_parser(["en"])
        self.given_now(2025, 8, 1)
        self.when_date_string_is_parsed(date_string)
        self.then_parsed_datetime_is(expected)

    def given_now(self, year: int, month: int, day: int, **time: Any) -> None:
        now = real_datetime.datetime(year, month, day, **time)

        # Patch the datetime *class* in each target module
        class DateParserDateTime(real_datetime.datetime):
            @classmethod
            def now(  # type: ignore[override]
                cls, tz: real_datetime.tzinfo | None = None
            ) -> real_datetime.datetime:
                return now.replace(tzinfo=tz) if tz else now

            @classmethod
            def utcnow(cls) -> real_datetime.datetime:  # type: ignore[override]
                return now

            @classmethod
            def today(cls) -> real_datetime.datetime:  # type: ignore[override]
                return now

        self.add_patch(patch("dateparser.date.datetime", DateParserDateTime))
        self.add_patch(patch("dateparser.parser.datetime", DateParserDateTime))
        self.add_patch(patch("dateparser.utils.datetime", DateParserDateTime))

    def given_parser(
        self, restrict_to_languages: list[str] | None = None, **params: Any
    ) -> None:
        self.parser = date.DateDataParser(languages=restrict_to_languages, **params)

    def given_local_tz_offset(self, offset: int) -> None:
        self.add_patch(
            patch.object(
                dateparser.timezone_parser,
                "local_tz_offset",
                new=timedelta(seconds=3600 * offset),
            )
        )

    def when_date_string_is_parsed(
        self, date_string: str, date_formats: Iterable[str] | None = None
    ) -> None:
        try:
            self.result = self.parser.get_date_data(date_string, date_formats)
        except Exception as error:
            self.error = error

    def when_multiple_dates_are_parsed(self, date_strings: Iterable[str]) -> None:
        self.multiple_results = []
        for date_string in date_strings:
            result: DateData | Exception
            try:
                result = self.parser.get_date_data(date_string)
            except Exception as error:
                result = error
            finally:
                self.multiple_results.append(result)

    def when_get_date_tuple_is_called(self, date_string: str) -> None:
        self.date_tuple = self.parser.get_date_tuple(date_string)

    def then_date_was_parsed(self) -> None:
        self.assertIsNotNone(self.result["date_obj"])

    def then_date_was_not_parsed(self) -> None:
        self.assertIsNone(self.result["date_obj"])

    def then_date_locale(self) -> None:
        self.assertIsNotNone(self.result["locale"])

    def then_date_is_n_days_ago(self, days: int) -> None:
        today = datetime.now().date()
        expected_date = today - timedelta(days=days)
        self.assertEqual(expected_date, self.result["date_obj"].date())

    def then_all_results_were_parsed(self) -> None:
        self.assertNotIn(None, self.multiple_results)

    def then_parsed_dates_are(self, expected_dates: list[real_datetime.date]) -> None:
        self.assertEqual(
            expected_dates,
            [
                result["date_obj"].date()
                for result in self.multiple_results
                if isinstance(result, DateData)
            ],
        )

    def then_detected_locale(self, locale: str) -> None:
        self.assertEqual(locale, self.result["locale"])

    def then_period_is(self, day: str) -> None:
        self.assertEqual(day, self.result["period"])

    def then_parsed_datetime_is(self, expected_datetime: datetime) -> None:
        self.assertEqual(expected_datetime, self.result["date_obj"])

    def then_parsed_date_is(self, expected_date: real_datetime.date) -> None:
        self.assertEqual(expected_date, self.result["date_obj"].date())

    def then_parsed_date_has_timezone(self) -> None:
        self.assertTrue(hasattr(self.result["date_obj"], "tzinfo"))

    def then_returned_tuple_is(self, expected_tuple: tuple[datetime, str, str]) -> None:
        self.assertEqual(expected_tuple, self.date_tuple)

    def then_previous_locales_is(self, expected_list: list[str]) -> None:
        self.assertEqual(
            expected_list, [locale.shortname for locale in self.parser.previous_locales]
        )


class TestParserInitialization(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.parser: date.DateDataParser = NotImplemented

    @parameterized.expand(
        [
            param(languages="en"),
            param(languages={"languages": ["en", "he", "it"]}),
        ]
    )
    def test_error_raised_for_invalid_languages_argument(
        self, languages: object
    ) -> None:
        self.when_parser_is_initialized(languages=languages)  # type: ignore[arg-type]
        self.then_error_was_raised(
            TypeError,
            [f"languages argument must be a list ({type(languages)!r} given)"],
        )

    @parameterized.expand(
        [
            param(locales="en-001"),
            param(locales={"locales": ["zh-Hant-HK", "ha-NE", "se-SE"]}),
        ]
    )
    def test_error_raised_for_invalid_locales_argument(self, locales: object) -> None:
        self.when_parser_is_initialized(locales=locales)  # type: ignore[arg-type]
        self.then_error_was_raised(
            TypeError, [f"locales argument must be a list ({type(locales)!r} given)"]
        )

    @parameterized.expand(
        [
            param(region=["AW", "BE"]),
            param(region=150),
        ]
    )
    def test_error_raised_for_invalid_region_argument(self, region: object) -> None:
        self.when_parser_is_initialized(region=region)  # type: ignore[arg-type]
        self.then_error_was_raised(
            TypeError, [f"region argument must be str ({type(region)!r} given)"]
        )

    @parameterized.expand(
        [
            param(try_previous_locales=["ar-OM", "pt-PT", "fr-CG", "uk"]),
            param(try_previous_locales="uk"),
            param(try_previous_locales={"try_previous_locales": True}),
            param(try_previous_locales=0),
        ]
    )
    def test_error_raised_for_invalid_try_previous_locales_argument(
        self, try_previous_locales: object
    ) -> None:
        self.when_parser_is_initialized(try_previous_locales=try_previous_locales)  # type: ignore[arg-type]
        self.then_error_was_raised(
            TypeError,
            [
                f"try_previous_locales argument must be a boolean ({type(try_previous_locales)!r} given)"
            ],
        )

    @parameterized.expand(
        [
            param(use_given_order=["da", "pt", "ja", "sv"]),
            param(use_given_order="uk"),
            param(use_given_order={"use_given_order": True}),
            param(use_given_order=1),
        ]
    )
    def test_error_raised_for_invalid_use_given_order_argument(
        self, use_given_order: object
    ) -> None:
        self.when_parser_is_initialized(
            locales=["en", "es"],
            use_given_order=use_given_order,  # type: ignore[arg-type]
        )
        self.then_error_was_raised(
            TypeError,
            [
                f"use_given_order argument must be a boolean ({type(use_given_order)!r} given)"
            ],
        )

    def test_error_is_raised_when_use_given_order_is_True_and_locales_and_languages_is_None(
        self,
    ) -> None:
        self.when_parser_is_initialized(use_given_order=True)
        self.then_error_was_raised(
            ValueError,
            ["locales or languages must be given if use_given_order is True"],
        )

    def test_no_error_for_order_with_languages_without_locales(self) -> None:
        self.when_parser_is_initialized(languages=["en", "fr"], use_given_order=True)

    def when_parser_is_initialized(
        self,
        languages: Iterable[str] | None = None,
        locales: Iterable[str] | None = None,
        region: str | None = None,
        try_previous_locales: bool = True,
        use_given_order: bool = False,
    ) -> None:
        try:
            self.parser = date.DateDataParser(
                languages=languages,
                locales=locales,
                region=region,
                try_previous_locales=try_previous_locales,
                use_given_order=use_given_order,
            )
        except Exception as error:
            self.error = error


class TestSanitizeDate(BaseTestCase):
    def test_remove_year_in_russian(self) -> None:
        self.assertEqual(date.sanitize_date("2005г."), "2005")
        self.assertEqual(date.sanitize_date("2005г. 20:37"), "2005 20:37")
        self.assertEqual(date.sanitize_date("2005 г."), "2005")
        self.assertEqual(date.sanitize_date("2005 г. 15:24"), "2005 15:24")
        self.assertEqual(date.sanitize_date("Авг."), "Авг")

    def test_sanitize_long_digit_run(self) -> None:
        start = monotonic()
        date.sanitize_date("9" * 32000 + ".")
        self.assertLess(monotonic() - start, 0.5)

    def test_sanitize_date_roman_numeral_years(self) -> None:
        self.assertEqual(date.sanitize_date("Anno MDCCXVII."), "Anno 1717")
        self.assertEqual(date.sanitize_date("© MMX"), "© 2010")
        self.assertEqual(date.sanitize_date("(c) MCC"), "(c) 1200")
        for date_string in (
            "MD",
            "MIXED",
            "mdccxvii",
            "MDCLXXXIIX",
            "CMXCIX",
            "MMM",
            "MCC",
            "MMDC",
        ):
            self.assertEqual(date.sanitize_date(date_string), date_string)

    @parameterized.expand(
        [
            param("2021-04-29T06+02:00", "2021-04-29T06:00+02:00"),
            param("2021-04-29T00Z", "2021-04-29T00:00Z"),
            param("2021-04-29T23", "2021-04-29T23:00"),
            param("2021-04-29T24+02:00", "2021-04-29T24+02:00"),
            param("2021-04-29T6+02:00", "2021-04-29T6+02:00"),
            param("2021-04-29T06:30+02:00", "2021-04-29T06:30+02:00"),
            param("2021-04-29T06:30:45Z", "2021-04-29T06:30:45Z"),
            param("2021-04-29 06", "2021-04-29 06"),
            param("2021-04-29T0612", "2021-04-29T0612"),
            param("2021-04-29T06 words", "2021-04-29T06 words"),
        ]
    )
    def test_sanitize_iso_hour_precision(self, date_string: str, expected: str) -> None:
        assert date.sanitize_date(date_string) == expected

    def test_sanitize_date_decimal_comma(self) -> None:
        self.assertEqual(date.sanitize_date("06:38:49,946"), "06:38:49.946")
        self.assertEqual(date.sanitize_date("06:38:49,12 June"), "06:38:49,12 June")
        self.assertEqual(
            date.sanitize_date("Tue Jan 5 10:00:00,2021"), "Tue Jan 5 10:00:00,2021"
        )
        self.assertEqual(
            date.sanitize_date("2021-01-05 10:00:00,2021"), "2021-01-05 10:00:00.2021"
        )
        self.assertEqual(date.sanitize_date("10:00:00,2021 PM"), "10:00:00.2021 PM")

    def test_sanitize_date_many_decimal_commas(self) -> None:
        start = process_time()
        date.sanitize_date("a" * 200_000 + " 2021 " + "10:00:00,1234 " * 8000)
        self.assertLess(process_time() - start, 0.5)

    def test_sanitize_date_long_roman_numeral_run(self) -> None:
        start = process_time()
        date.sanitize_date("MCC " * 32000)
        self.assertLess(process_time() - start, 0.5)

    def test_sanitize_date_colons(self) -> None:
        self.assertEqual(date.sanitize_date("2019:"), "2019")
        self.assertEqual(date.sanitize_date("31/07/2019:"), "31/07/2019")

    def test_sanitize_date_long_colon_run(self) -> None:
        start = monotonic()
        self.assertEqual(
            date.sanitize_date("a" + ":" * 100_000 + "b"), "a" + ":" * 100_000 + "b"
        )
        self.assertLess(monotonic() - start, 1.0)

    def test_sanitize_date_dash_look_alikes(self) -> None:
        for dash in date.DASH_LOOK_ALIKE_CHARS:
            self.assertEqual(
                date.sanitize_date(f"UTC{dash}06:00"),
                "UTC-06:00",
            )


class TestQuarter(BaseTestCase):
    @parameterized.expand(
        [
            param("2025Q1", datetime(2025, 1, 1), "quarter"),
            param("2025q02", datetime(2025, 4, 1), "quarter"),
            param("2025-Q3", datetime(2025, 7, 1), "quarter"),
            param("Q4 2025", datetime(2025, 10, 1), "quarter"),
            param("2025Q5", None, "day"),
            param("X2025Q2", None, "day"),
            param("Q2", None, "day"),
            param("Q2 1530", None, "day"),
            param("1 Q2 2025", None, "day"),
            param("Q2 2025 and 3", None, "day"),
            param("2025Q2 2025Q3", None, "day"),
        ]
    )
    def test_quarter(
        self, date_string: str, expected_date: datetime | None, expected_period: str
    ) -> None:
        date_data = date.DateDataParser(
            languages=["ru"],
            settings={"PREFER_DAY_OF_MONTH": "first", "PREFER_MONTH_OF_YEAR": "first"},
        ).get_date_data(date_string)
        self.assertEqual(date_data.date_obj, expected_date)
        self.assertEqual(date_data.period, expected_period)
        if expected_date:
            self.assertEqual(date_data.parts, ("year",))

    def test_search(self) -> None:
        self.assertEqual(
            search_dates(
                "Sales grew in Q2 2025 compared to 2024Q1.",
                settings={
                    "PREFER_DAY_OF_MONTH": "first",
                    "PREFER_MONTH_OF_YEAR": "first",
                },
            ),
            [
                ("in Q2 2025", datetime(2025, 4, 1)),
                ("2024Q1", datetime(2024, 1, 1)),
            ],
        )

    @parameterized.expand(
        [
            param("first", datetime(2026, 9, 23), datetime(2025, 4, 30)),
            param("last", datetime(2026, 9, 23), datetime(2025, 6, 30)),
            param("current", datetime(2026, 9, 23), datetime(2025, 6, 30)),
            param("current", datetime(2026, 8, 23), datetime(2025, 5, 31)),
            param("current", datetime(2026, 1, 23), datetime(2025, 4, 30)),
        ]
    )
    def test_quarter_month_preference(
        self, prefer_month: str, relative_base: datetime, expected: datetime
    ) -> None:
        settings = {
            "PREFER_DAY_OF_MONTH": "last",
            "PREFER_MONTH_OF_YEAR": prefer_month,
            "RELATIVE_BASE": relative_base,
        }
        self.assertEqual(dateparser.parse("2025Q2", settings=settings), expected)

    @parameterized.expand(
        [
            param("UTC", datetime(2025, 6, 1)),
            param("+0200", datetime(2025, 4, 1)),
        ]
    )
    def test_quarter_current_month_timezone(
        self, timezone: str, expected: datetime
    ) -> None:
        datetime_mock = Mock(wraps=datetime)
        datetime_mock.now = Mock(
            return_value=datetime(2026, 3, 31, 23, tzinfo=real_datetime.UTC)
        )
        self.add_patch(patch("dateparser.utils.datetime", new=datetime_mock))
        settings = {
            "PREFER_DAY_OF_MONTH": "first",
            "PREFER_MONTH_OF_YEAR": "current",
            "TIMEZONE": timezone,
        }
        self.assertEqual(dateparser.parse("2025Q2", settings=settings), expected)


class TestDateLocaleParser(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()

    @parameterized.expand(
        [
            param(
                date_data=DateData(date_obj=datetime(1999, 10, 1, 0, 0))
            ),  # missing period
            param(date_data=DateData(period="day")),  # missing date_obj
            param(
                date_data={"date": datetime(2007, 1, 22, 0, 0), "period": "day"}
            ),  # wrong format (dict)
            param(
                date_data=DateData(date_obj=datetime(2020, 10, 29, 0, 0), period="hour")
            ),  # wrong period
            param(
                date_data=[datetime(2007, 1, 22, 0, 0), "day"]
            ),  # wrong format (list)
            param(date_data=DateData(date_obj=None, period="day")),  # date_obj is None
            param(
                date_data=DateData(date_obj="29/05/1994", period="day")  # type: ignore[arg-type]
            ),  # wrong date_obj format
        ]
    )
    def test_is_valid_date_data(self, date_data: object) -> None:
        self.given_parser(
            language=["en"],  # type: ignore[arg-type]
            date_string="10 jan 2000",
            date_formats=None,
            settings=Settings(),
        )
        self.when_date_object_is_validated(date_data)
        self.then_date_object_is_invalid()

    def given_parser(
        self,
        language: Locale,
        date_string: str,
        date_formats: Iterable[str] | None,
        settings: Settings,
    ) -> None:
        self.parser = date._DateLocaleParser(
            language, date_string, date_formats, settings
        )

    def when_date_object_is_validated(self, date_data: object) -> None:
        self.is_valid_date_obj = self.parser._is_valid_date_data(date_data)

    def then_date_object_is_invalid(self) -> None:
        self.assertFalse(self.is_valid_date_obj)


class TestTimestampParser(BaseTestCase):
    def given_parser(self, **params: Any) -> None:
        self.parser = date.DateDataParser(**params)

    def given_tzstr(self, tzstr: str | None) -> None:
        # Save the existing value
        self.old_tzstr: str | None = os.environ.get("TZ", None)

        # Overwrite the value, or remove it
        if tzstr is not None:
            os.environ["TZ"] = tzstr
        elif "TZ" in os.environ:
            del os.environ["TZ"]

        # Call tzset
        tzset()

    def reset_tzstr(self) -> None:
        # If we never set it with given_tzstr, don't bother resetting it
        if not hasattr(self, "old_tzstr"):
            return

        # Restore the old value, or remove it if null
        if self.old_tzstr is not None:
            os.environ["TZ"] = self.old_tzstr
        elif "TZ" in os.environ:
            del os.environ["TZ"]

        # Remove the local attribute
        del self.old_tzstr

        # Restore the old timezone behavior
        tzset()

    @parameterized.expand(
        [
            ("-1570308760263", -1570308760263000),
            ("-1570308760999", -1570308760999000),
            ("-1570308760000", -1570308760000000),
            ("-1570308760263111", -1570308760263111),
            ("-1570308760000001", -1570308760000001),
            ("-1570308760999999", -1570308760999999),
            ("-1570308760000000", -1570308760000000),
        ]
    )
    def test_negative_subsecond_timestamp(
        self, timestamp: str, microseconds: int
    ) -> None:
        self.given_parser(
            settings={"PARSERS": ["negative-timestamp"], "TIMEZONE": "UTC"}
        )
        self.assertEqual(
            self.parser.get_date_data(timestamp)["date_obj"],
            datetime(1970, 1, 1) + timedelta(microseconds=microseconds),
        )

    def test_timestamp_in_milliseconds(self) -> None:
        self.assertEqual(
            date.get_date_from_timestamp("1570308760263", None),
            datetime.fromtimestamp(1570308760).replace(microsecond=263000),
        )

    @parameterized.expand(
        product(
            ["1570308760"],
            ["EDT", "EST", "PDT", "PST", "UTC", "local"],
            [None, "EDT", "EST", "PDT", "PST", "UTC"],
            ["EST5EDT4", "UTC0", "PST8PDT7", None],
        )
    )
    def test_timestamp_with_different_timestr(
        self, timestamp: str, timezone: str, to_timezone: str | None, tzstr: str | None
    ) -> None:
        settings: dict[str, object] = {
            "RETURN_AS_TIMEZONE_AWARE": True,
            "TIMEZONE": timezone,
        }

        # is TO_TIMEZONE supposed to be allowed to be False, or None ???
        if to_timezone is not None:
            settings["TO_TIMEZONE"] = to_timezone

        self.given_parser(settings=settings)

        self.given_tzstr(tzstr)

        self.assertEqual(
            self.parser.get_date_data(timestamp)["date_obj"],
            datetime.fromtimestamp(int(timestamp), real_datetime.UTC),
        )

        self.reset_tzstr()

    def test_timestamp_in_microseconds(self) -> None:
        self.assertEqual(
            date.get_date_from_timestamp("1570308760263111", None),
            datetime.fromtimestamp(1570308760).replace(microsecond=263111),
        )

    @parameterized.expand(
        [
            param(
                input_timestamp="-1570308760",
                negative=True,
                result=datetime.fromtimestamp(-1570308760),
            ),
            param(input_timestamp="-1570308760", negative=False, result=None),
            param(input_timestamp="1570308760", negative=True, result=None),
            param(
                input_timestamp="1570308760",
                negative=False,
                result=datetime.fromtimestamp(1570308760),
            ),
        ]
    )
    def test_timestamp_with_negative(
        self, input_timestamp: str, negative: bool, result: datetime | None
    ) -> None:
        self.assertEqual(
            date.get_date_from_timestamp(input_timestamp, None, negative=negative),
            result,
        )

    @parameterized.expand(
        [
            param(date_string="15703087602631"),
            param(date_string="157030876026xx"),
            param(date_string="1570308760263x"),
            param(date_string="157030876026311"),
            param(date_string="15703087602631x"),
            param(date_string="15703087602631xx"),
            param(date_string="15703087602631111"),
            param(date_string="1570308760263111x"),
            param(date_string="1570308760263111xx"),
            param(date_string="1570308760263111222"),
        ]
    )
    def test_timestamp_with_wrong_length(self, date_string: str) -> None:
        self.assertEqual(date.get_date_from_timestamp(date_string, None), None)

    @parameterized.expand([param(negative=False), param(negative=True)])
    def test_timestamp_is_none_when_int_rejects_its_digits(
        self, negative: bool
    ) -> None:
        """int() knows the digits of the Unicode version of this Python only,
        and the regular expression of the regex module may know more."""
        with patch("dateparser.date.int", side_effect=ValueError, create=True):
            self.assertIsNone(
                date.get_date_from_timestamp(
                    ("-" if negative else "") + "1570308760263",
                    # An invalid timezone is not looked up for such a text.
                    Settings(settings={"TIMEZONE": "Not/A_Zone"}),
                    negative=negative,
                )
            )

    @parameterized.expand([param(negative=False), param(negative=True)])
    def test_timestamp_with_digits_that_int_rejects(self, negative: bool) -> None:
        digits = digits_unknown_to_int()
        if not digits:
            self.skipTest("int() knows every digit that the regex module knows")
        digit = digits[0]
        sign = "-" if negative else ""
        for date_string in (
            digit * 10,
            "123456789" + digit,
            "1570308760" + digit * 3,
            "1570308760263" + digit * 3,
        ):
            with self.subTest(date_string=date_string):
                self.assertIsNone(
                    date.get_date_from_timestamp(
                        sign + date_string, None, negative=negative
                    )
                )

    def test_parse_digits_that_int_rejects(self) -> None:
        digits = digits_unknown_to_int()
        if not digits:
            self.skipTest("int() knows every digit that the regex module knows")
        digit = digits[0]
        settings = {"DEFAULT_LANGUAGES": ["en"]}
        for date_string in (digit * 10, "123456789" + digit):
            with self.subTest(date_string=date_string):
                self.assertIsNone(dateparser.parse(date_string, settings=settings))
                self.assertIsNone(search_dates(date_string, settings=settings))

    def test_parse_digits_that_int_rejects_when_ignoring_surrounding_text(
        self,
    ) -> None:
        digits = digits_unknown_to_int()
        if not digits:
            self.skipTest("int() knows every digit that the regex module knows")
        date_string = digits[0] + "123456789.5"
        settings = {"IGNORE_SURROUNDING_TEXT": True}
        # Not a timestamp, so it is parsed like any other text.
        self.assertIsInstance(
            dateparser.parse(date_string, settings=settings), (datetime, type(None))
        )
        self.assertIsInstance(
            search_dates(date_string, settings=settings), (list, type(None))
        )


class TestLeapSecondDateData(BaseTestCase):
    """A leap second (`:60`) is clamped to `:59`, but only when it matches one
    of the 27 real leap seconds IERS has inserted (all 23:59:60 UTC on June
    30 or December 31). `:61`, and a `:60` on any other date/time, fail to
    parse. `DateData.leap_second` carries the original raw second (60), since
    the returned `date_obj` does not distinguish the clamp from a plain
    `:59`.
    """

    def test_leap_second_is_flagged_on_date_data(self) -> None:
        result = date.DateDataParser().get_date_data("December 31st, 2016 23:59:60 UTC")
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_get_date_tuple_fields_stay_fixed_for_a_leap_second(self) -> None:
        date_tuple = date.DateDataParser().get_date_tuple(
            "December 31st, 2016 23:59:60 UTC"
        )
        self.assertEqual(
            date_tuple._fields,  # type: ignore[attr-defined]
            ("date_obj", "period", "locale"),
        )
        date_obj, _period, _locale = date_tuple
        self.assertEqual(date_obj.second, 59)

    def test_60_seconds_on_a_non_leap_second_date_fails_to_parse(self) -> None:
        result = date.DateDataParser().get_date_data("March 15th, 2017 12:34:60")
        self.assertIsNone(result["date_obj"])

    def test_leap_second_is_validated_in_utc_with_explicit_offset(self) -> None:
        result = date.DateDataParser().get_date_data("December 31st, 2016 18:59:60 EST")
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_regular_second_is_not_flagged(self) -> None:
        result = date.DateDataParser().get_date_data("December 31st, 2016 23:59:59 UTC")
        self.assertEqual(result["date_obj"].second, 59)
        self.assertNotIn("leap_second", result.__dict__)
        self.assertIsNone(result["leap_second"])

    def test_leap_second_is_flagged_with_custom_date_formats(self) -> None:
        result = date.DateDataParser().get_date_data(
            "2016-12-31 23:59:60", date_formats=["%Y-%m-%d %H:%M:%S"]
        )
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_with_custom_date_formats_offset_and_timezone_setting(
        self,
    ) -> None:
        # The format's own %z already makes date_obj tz-aware; a configured
        # TIMEZONE must not be localized onto it a second time.
        settings = {"TIMEZONE": "UTC"}
        result = date.DateDataParser(settings=settings).get_date_data(
            "2016-12-31 23:59:60 +0000", date_formats=["%Y-%m-%d %H:%M:%S %z"]
        )
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

        result = date.DateDataParser(settings=settings).get_date_data(
            "1986-12-31 23:59:60 +0000", date_formats=["%Y-%m-%d %H:%M:%S %z"]
        )
        self.assertIsNone(result["date_obj"])

    def test_leap_second_is_validated_after_year_is_filled_in(self) -> None:
        # A format missing only the year parses month/day straight from the
        # string, defaulting the year to 1900 until a later correction fills
        # in the real one.
        settings = {
            "RELATIVE_BASE": datetime(2016, 6, 1),
            "PARSERS": ["custom-formats"],
        }
        result = date.DateDataParser(settings=settings).get_date_data(
            "12-31 23:59:60", date_formats=["%m-%d %H:%M:%S"]
        )
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 23, 59, 59))
        self.assertEqual(result["leap_second"], 60)

        settings["RELATIVE_BASE"] = datetime(2017, 6, 1)
        result = date.DateDataParser(settings=settings).get_date_data(
            "03-15 12:34:60", date_formats=["%m-%d %H:%M:%S"]
        )
        self.assertIsNone(result["date_obj"])

    def test_leap_second_is_validated_after_prefer_dates_from_shifts_the_day(
        self,
    ) -> None:
        # A bare time-only string has no date tokens, so PREFER_DATES_FROM can
        # shift the day. "past" shifts 2016-12-31 back to 2016-12-30, which
        # was never a real leap second.
        settings = {
            "RELATIVE_BASE": datetime(2016, 12, 31, 12, 0, 0),
            "PREFER_DATES_FROM": "past",
        }
        result = date.DateDataParser(settings=settings).get_date_data("23:59:60")
        self.assertIsNone(result["date_obj"])

        settings["PREFER_DATES_FROM"] = "future"
        result = date.DateDataParser(settings=settings).get_date_data("23:59:60")
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 23, 59, 59))
        self.assertEqual(result["leap_second"], 60)

    def test_60_seconds_wrong_time_on_a_leap_second_date_fails_to_parse(self) -> None:
        # Dec 31, 2016 was a real leap second, but only at 23:59:60.
        result = date.DateDataParser().get_date_data("December 31st, 2016 12:34:60 UTC")
        self.assertIsNone(result["date_obj"])

    def test_60_seconds_right_time_wrong_year_fails_to_parse(self) -> None:
        # June 30 / Dec 31 at 23:59 is the right shape, but 1980 and 1986
        # never actually had a leap second.
        result = date.DateDataParser().get_date_data("June 30th, 1980 23:59:60 UTC")
        self.assertIsNone(result["date_obj"])
        result = date.DateDataParser().get_date_data("December 31st, 1986 23:59:60 UTC")
        self.assertIsNone(result["date_obj"])

    def test_60_seconds_before_the_first_leap_second_fails_to_parse(self) -> None:
        # The leap second mechanism did not exist before 1972.
        result = date.DateDataParser().get_date_data("December 31st, 1971 23:59:60 UTC")
        self.assertIsNone(result["date_obj"])

    def test_61_seconds_on_a_real_leap_second_date_fails_to_parse(self) -> None:
        # :61 is never valid, even on a date that had a real :60.
        result = date.DateDataParser().get_date_data("December 31st, 2016 23:59:61 UTC")
        self.assertIsNone(result["date_obj"])

    def test_leap_second_with_meridian_time(self) -> None:
        result = date.DateDataParser().get_date_data(
            "December 31st, 2016 11:59:60 PM UTC"
        )
        self.assertEqual(
            result["date_obj"],
            datetime(2016, 12, 31, 23, 59, 59, tzinfo=real_datetime.UTC),
        )
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_with_microseconds(self) -> None:
        result = date.DateDataParser().get_date_data("2016-12-31 23:59:60.123456")
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 23, 59, 59, 123456))
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_with_no_spaces_parser(self) -> None:
        settings = {"PARSERS": ["no-spaces-time"], "DATE_ORDER": "YMD"}
        result = date.DateDataParser(settings=settings).get_date_data("20161231235960")
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 23, 59, 59))
        self.assertEqual(result["leap_second"], 60)

        result = date.DateDataParser(settings=settings).get_date_data("20170315123460")
        self.assertIsNone(result["date_obj"])

        result = date.DateDataParser(settings=settings).get_date_data("20161231235961")
        self.assertIsNone(result["date_obj"])

    def test_leap_second_with_no_spaces_parser_and_explicit_offset(self) -> None:
        # The no-spaces-time parser must validate against the string's own
        # offset, not just settings.TIMEZONE, same as the absolute-time
        # parser does.
        settings = {"PARSERS": ["no-spaces-time"], "DATE_ORDER": "YMD"}
        # 23:59:60 +03:00 is 20:59:60 UTC: not a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "20150630235960+0300"
        )
        self.assertIsNone(result["date_obj"])

        # 23:59:60 +00:00 is a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "20161231235960+0000"
        )
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_rejected_when_its_own_tz_abbreviation_is_mistranslated(
        self,
    ) -> None:
        # "EST" (-05:00) makes "2016-12-31 23:59:60 EST" 2017-01-01 04:59:60
        # UTC: not a real leap second. With no `languages` restriction, a
        # locale whose dictionary reads "EST" as an unrelated word (e.g. guz
        # reads it as a weekday name) can translate it away before the
        # timezone is ever detected, wrongly validating the clamped second
        # against `settings.TIMEZONE` (UTC by default) instead.
        for abbreviation in ("EST", "CET", "MST"):
            result = date.DateDataParser().get_date_data(
                f"2016-12-31 23:59:60 {abbreviation}"
            )
            self.assertIsNone(result["date_obj"], abbreviation)

    def test_leap_second_offset_rolls_over_to_the_next_utc_day(self) -> None:
        # Local time is Jan 1st, but the +01:00 offset makes the UTC instant
        # Dec 31st 23:59:60 — a real leap second.
        result = date.DateDataParser().get_date_data(
            "January 1st, 2017 00:59:60 +01:00"
        )
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_offset_rolls_over_to_the_previous_utc_day(self) -> None:
        # Local time is Jul 1st, but the +02:00 offset makes the UTC instant
        # Jun 30th 23:59:60 — a real leap second in 2015.
        result = date.DateDataParser().get_date_data("July 1st, 2015 01:59:60 +02:00")
        self.assertEqual(result["date_obj"].second, 59)
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_validated_through_configured_timezone(self) -> None:
        # settings.TIMEZONE is the zone naive input is localized in, so it
        # must be used to convert to UTC for leap-second validation too —
        # for the absolute-time parser and custom date_formats alike.
        settings = {
            "TIMEZONE": "America/New_York",
            "RETURN_AS_TIMEZONE_AWARE": True,
        }
        # 18:59:60 New York time is 23:59:60 UTC: a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "December 31st, 2016 18:59:60"
        )
        self.assertEqual(result["leap_second"], 60)

        # 23:59:60 New York time is 04:59:60 UTC the next day: not one.
        result = date.DateDataParser(settings=settings).get_date_data(
            "December 31st, 2016 23:59:60"
        )
        self.assertIsNone(result["date_obj"])

        settings["PARSERS"] = ["custom-formats"]
        result = date.DateDataParser(settings=settings).get_date_data(
            "2016-12-31 18:59:60", date_formats=["%Y-%m-%d %H:%M:%S"]
        )
        self.assertEqual(result["leap_second"], 60)
        result = date.DateDataParser(settings=settings).get_date_data(
            "2016-12-31 23:59:60", date_formats=["%Y-%m-%d %H:%M:%S"]
        )
        self.assertIsNone(result["date_obj"])

    def test_leap_second_flag_does_not_leak_across_parses(self) -> None:
        parser = date.DateDataParser()
        leap = parser.get_date_data("December 31st, 2016 23:59:60 UTC")
        self.assertEqual(leap["leap_second"], 60)

        ordinary = parser.get_date_data("Friday")
        self.assertNotIn("leap_second", ordinary.__dict__)
        self.assertIsNone(ordinary["leap_second"])

    def test_leap_second_validated_in_relative_dates(self) -> None:
        settings = {
            "RELATIVE_BASE": datetime(2017, 1, 2),
            "PARSERS": ["relative-time"],
        }
        result = date.DateDataParser(settings=settings).get_date_data(
            "2 days ago at 23:59:60"
        )
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 23, 59, 59))
        self.assertEqual(result["leap_second"], 60)

    def test_leap_second_validated_against_the_parsed_dates_own_dst_offset(
        self,
    ) -> None:
        # A relative shift can move the date across a DST change; `now`'s
        # offset (EDT, in effect on the RELATIVE_BASE date) must not be
        # reused to validate a leap second landing in EST, or a real one
        # gets rejected and a fake one on the same wall-clock time (just one
        # day off) gets wrongly validated against the stale offset instead.
        settings = {
            "TIMEZONE": "America/New_York",
            "RELATIVE_BASE": datetime(2017, 7, 2, 12, 0, 0),
            "PARSERS": ["relative-time"],
        }
        # 183 days before the (EDT) RELATIVE_BASE is Dec 31, 2016 (EST);
        # 18:59:60 EST is 23:59:60 UTC, a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "183 days ago at 18:59:60"
        )
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 18, 59, 59))
        self.assertEqual(result["leap_second"], 60)

        # One day off (Dec 30 EST) was never a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "182 days ago at 18:59:60"
        )
        self.assertIsNone(result["date_obj"])

    def test_60_seconds_in_a_relative_date_fails_without_a_real_leap_second(
        self,
    ) -> None:
        result = date.DateDataParser(
            settings={"PARSERS": ["relative-time"]}
        ).get_date_data("2 days ago at 12:34:60")
        self.assertIsNone(result["date_obj"])

    def test_leap_second_in_a_relative_date_through_configured_timezone(
        self,
    ) -> None:
        settings = {
            "RELATIVE_BASE": datetime(2017, 1, 2),
            "TIMEZONE": "America/New_York",
            "PARSERS": ["relative-time"],
        }
        # 18:59:60 New York time is 23:59:60 UTC: a real leap second.
        result = date.DateDataParser(settings=settings).get_date_data(
            "2 days ago at 18:59:60"
        )
        self.assertEqual(result["date_obj"], datetime(2016, 12, 31, 18, 59, 59))
        self.assertEqual(result["leap_second"], 60)

        # 23:59:60 New York time is 04:59:60 UTC the next day: not one.
        result = date.DateDataParser(settings=settings).get_date_data(
            "2 days ago at 23:59:60"
        )
        self.assertIsNone(result["date_obj"])


YMD = ("year", "month", "day")


@pytest.mark.parametrize(
    ("date_string", "date_formats", "settings", "expected"),
    [
        ("2017", None, None, ("year",)),
        ("January 2017", None, None, ("year", "month")),
        ("22 May", None, None, ("month", "day")),
        ("22 May 2017", None, None, YMD),
        ("22 May 2017 10:30", None, None, (*YMD, "time")),
        ("May 2017 4pm", None, None, ("year", "month", "time")),
        ("Monday", None, None, YMD),
        ("4pm", None, None, (*YMD, "time")),
        ("22/05", ["%d/%m"], None, ("month", "day")),
        ("22/05 10:30", ["%d/%m %H:%M"], None, ("month", "day", "time")),
        ("20170522", None, {"DATE_ORDER": "YMD", "PARSERS": ["no-spaces-time"]}, YMD),
        ("1439251200", None, None, (*YMD, "time")),
        ("2 years ago", None, None, ("year",)),
        ("3 months ago", None, None, ("year", "month")),
        ("yesterday", None, None, YMD),
        ("tomorrow 4pm", None, None, (*YMD, "time")),
        ("the 1st of last month", None, None, YMD),
        ("2 hours ago", None, None, (*YMD, "time")),
        ("foo", None, None, ()),
    ],
)
def test_parts(
    date_string: str,
    date_formats: list[str] | None,
    settings: dict[str, Any] | None,
    expected: tuple[str, ...],
) -> None:
    parser = date.DateDataParser(languages=["en"], settings=settings)
    assert parser.get_date_data(date_string, date_formats).parts == expected


def test_re_trim_colons_deprecated() -> None:
    with pytest.warns(FutureWarning, match="RE_TRIM_COLONS"):
        from dateparser.date import RE_TRIM_COLONS  # noqa: PLC0415
    assert RE_TRIM_COLONS.sub(r"\1", "2019::") == "2019"
    with pytest.raises(AttributeError, match="RE_NO_SUCH_NAME"):
        date.RE_NO_SUCH_NAME


if __name__ == "__main__":
    unittest.main()
