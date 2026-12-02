from datetime import datetime, tzinfo
from typing import Any
from unittest.mock import Mock, patch

from parameterized import param, parameterized

import dateparser
import dateparser.utils.relative_base
from dateparser.conf import SettingValidationError
from dateparser.date import DateDataParser
from tests import BaseTestCase


class TestRelativeOrdinalParser(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.relative_base = datetime(2026, 3, 15)  # a Sunday
        self.date_string: str = NotImplemented
        self.result: datetime | None = NotImplemented

    def given_date_string(self, date_string: str) -> None:
        self.date_string = date_string

    def when_date_is_parsed(self, **extra_settings: Any) -> None:
        merged_settings: dict[str, Any] = {"RELATIVE_BASE": self.relative_base}
        merged_settings.update(extra_settings)
        self.result = dateparser.parse(self.date_string, settings=merged_settings)

    def then_date_is(self, expected: datetime) -> None:
        self.assertEqual(self.result, expected)

    def then_date_is_none(self) -> None:
        self.assertIsNone(self.result)

    @parameterized.expand(
        [
            # These are the issue's "Nth weekday of a relative period"
            # examples, which FreshnessDateDataParser cannot express at all
            # (it only ever produces a single relativedelta offset).
            param("1st Friday of next month", datetime(2026, 4, 3)),
            param("2nd Friday of next month", datetime(2026, 4, 10)),
            param("1st Friday of next week", datetime(2026, 3, 20)),
            param("1st Monday of next week", datetime(2026, 3, 16)),
            param("1st Monday of next year", datetime(2027, 1, 4)),
            param("1st Monday of this month", datetime(2026, 3, 2)),
            # "day of month" (no weekday) is already handled by upstream's
            # own FreshnessDateDataParser._DAY_OF_MONTH, unaffected by this
            # parser (it defers for the "month" unit).
            param("1st day of next month", datetime(2026, 4, 1)),
            param("1st day of this month", datetime(2026, 3, 1)),
            param("3rd day of last month", datetime(2026, 2, 3)),
        ]
    )
    def test_issue_871_examples(self, date_string: str, expected: datetime) -> None:
        self.given_date_string(date_string)
        self.when_date_is_parsed()
        self.then_date_is(expected)

    @parameterized.expand(
        [
            # April 2026 has only 4 Fridays.
            param("5th Friday of next month"),
            # Invalid / out-of-range ordinals.
            param("0th Friday of next month"),
            param("35th Friday of next month"),
            # A weekday can only occur once in a given week.
            param("2nd Friday of next week"),
        ]
    )
    def test_invalid_or_out_of_range_expressions_return_none(
        self, date_string: str
    ) -> None:
        self.given_date_string(date_string)
        self.when_date_is_parsed()
        self.then_date_is_none()

    def test_leap_year_is_handled_correctly(self) -> None:
        self.relative_base = datetime(2024, 1, 15)  # January, leap year
        self.given_date_string("29th day of next month")
        self.when_date_is_parsed()
        self.then_date_is(datetime(2024, 2, 29))

    def test_non_leap_year_rejects_feb_29(self) -> None:
        self.relative_base = datetime(2025, 1, 15)  # January, non-leap year
        self.given_date_string("29th day of next month")
        self.when_date_is_parsed()
        self.then_date_is_none()

    def test_month_end_rollover(self) -> None:
        self.relative_base = datetime(2026, 1, 31)
        self.given_date_string("1st day of next month")
        self.when_date_is_parsed()
        self.then_date_is(datetime(2026, 2, 1))

    def test_respects_default_start_of_week_setting(self) -> None:
        self.given_date_string("1st Monday of next week")
        self.when_date_is_parsed(DEFAULT_START_OF_WEEK="sunday")
        # 2026-03-15 is a Sunday; the week start under "sunday" is itself,
        # so "next week" starts the following Sunday, and its Monday is the
        # day after that.
        self.then_date_is(datetime(2026, 3, 23))

    def test_opt_out_via_parsers_setting(self) -> None:
        # "1st Friday of next month" is only handled by the new
        # "relative-ordinal" parser -- "relative-time" alone has no concept
        # of weekdays at all and can't express this.
        self.given_date_string("1st Friday of next month")
        self.when_date_is_parsed(PARSERS=["relative-time"])
        self.then_date_is_none()

    @parameterized.expand(
        [
            # These phrase an ordinary count/statistic ("<small number> in
            # <N> <month|week|year>"), with no weekday name anywhere -- the
            # same shape a "<ordinal> day of next/last <period>" phrase
            # collapses to after locale translation (the literal words
            # "day"/"of" are stripped as noise). Without requiring a
            # weekday name to anchor the match, this parser would
            # previously (silently and wrongly) read them as "the Nth day
            # of that period" instead of leaving them to whatever
            # (possibly also imperfect) interpretation the rest of the
            # pipeline already gives them.
            param("3 in 1 year"),
            param("2 in 3 weeks ago"),
            param("1 in 1 month"),
        ]
    )
    def test_bare_count_phrases_are_not_claimed_as_ordinal_dates(
        self, date_string: str
    ) -> None:
        with_ordinal = dateparser.parse(
            date_string, settings={"RELATIVE_BASE": self.relative_base}
        )
        without_ordinal = dateparser.parse(
            date_string,
            settings={
                "RELATIVE_BASE": self.relative_base,
                "PARSERS": ["relative-time"],
            },
        )
        # The "relative-ordinal" parser must not change the outcome for
        # these inputs at all, whatever relative-time alone would do with
        # them.
        self.assertEqual(with_ordinal, without_ordinal)

    def test_known_limitation_bare_ambiguous_day_of_month_is_not_supported(
        self,
    ) -> None:
        # "1st day of month" (no next/last/this) collapses, after locale
        # translation, to the exact same shape as an unrelated plain
        # duration like "forty years" ("<number> <unit>"), so it can't be
        # safely claimed by this parser without risking corrupting unrelated
        # text. It therefore still hits FreshnessDateDataParser's
        # pre-existing (and separately tracked) mis-parse of a bare
        # "<N> <unit>" as "N <unit> ago".
        self.given_date_string("1st day of month")
        self.when_date_is_parsed()
        self.then_date_is(datetime(2026, 2, 15))

    def test_known_limitation_bare_day_of_week_or_year_is_not_supported(self) -> None:
        # Same trade-off as the "of month" case above, but for "week"/
        # "year": "1st day of next week" has no weekday to anchor it, so
        # claiming it would also risk claiming an unrelated phrase like
        # "3 in 1 year" (see
        # test_bare_count_phrases_are_not_claimed_as_ordinal_dates). It
        # therefore still hits relative-time's pre-existing silent drop of
        # the leading ordinal.
        self.given_date_string("1st day of next week")
        self.when_date_is_parsed()
        self.then_date_is(datetime(2026, 3, 22))

    def test_bare_weekday_period_without_this_next_or_last_is_ambiguous(self) -> None:
        # "1st Friday of month" (no next/last/this) has no "in N"/"N ago"
        # second number, so REMAINDER_PATTERN rejects it rather than
        # guessing at the current period.
        self.given_date_string("1st Friday of month")
        self.when_date_is_parsed()
        self.then_date_is_none()

    def test_respects_to_timezone_setting(self) -> None:
        self.given_date_string("1st Friday of next month")
        self.when_date_is_parsed(
            TIMEZONE="UTC", TO_TIMEZONE="US/Eastern", RETURN_AS_TIMEZONE_AWARE=True
        )
        assert self.result is not None
        self.assertEqual(self.result.replace(tzinfo=None), datetime(2026, 4, 2, 20, 0))

    def test_plain_freshness_strings_are_unaffected(self) -> None:
        for date_string, expected in [
            ("3 days ago", self.relative_base.replace(day=12)),
            ("in 2 weeks", self.relative_base.replace(day=29)),
            ("yesterday", self.relative_base.replace(day=14)),
        ]:
            self.given_date_string(date_string)
            self.when_date_is_parsed()
            self.then_date_is(expected)


class TestRelativeOrdinalParserNowResolution(BaseTestCase):
    """Exercises resolve_relative_now()'s branches (RELATIVE_BASE unset,
    non-local TIMEZONE, and an inline UTC-offset in the date string) that
    test_issue_871_examples's always-set RELATIVE_BASE never reaches."""

    def setUp(self) -> None:
        super().setUp()
        self.now = datetime(2026, 3, 15, 10, 30)

    def now_with_timezone(self, tz: tzinfo | None) -> datetime:
        now = self.now
        return datetime(now.year, now.month, now.day, now.hour, now.minute, tzinfo=tz)

    def given_frozen_now(self) -> None:
        dt_mock = Mock(wraps=dateparser.utils.relative_base.datetime)  # type: ignore[attr-defined]
        dt_mock.now = Mock(side_effect=self.now_with_timezone)
        self.add_patch(patch("dateparser.utils.relative_base.datetime", new=dt_mock))

    def test_without_relative_base_default_timezone(self) -> None:
        self.given_frozen_now()
        result = dateparser.parse("1st Friday of next month")
        assert result is not None
        self.assertEqual(result.date(), datetime(2026, 4, 3).date())

    def test_without_relative_base_non_local_timezone(self) -> None:
        self.given_frozen_now()
        result = dateparser.parse(
            "1st Friday of next month", settings={"TIMEZONE": "UTC"}
        )
        assert result is not None
        self.assertEqual(result.date(), datetime(2026, 4, 3).date())

    def test_without_relative_base_inline_utc_offset(self) -> None:
        self.given_frozen_now()
        result = dateparser.parse("1st Friday of next month +0500")
        assert result is not None
        self.assertEqual(result.date(), datetime(2026, 4, 3).date())
        offset = result.utcoffset()
        assert offset is not None
        self.assertEqual(offset.total_seconds(), 5 * 3600)

    def test_with_relative_base_non_local_timezone(self) -> None:
        result = dateparser.parse(
            "1st Friday of next month",
            settings={
                "RELATIVE_BASE": datetime(2026, 3, 15),
                "TIMEZONE": "US/Eastern",
            },
        )
        self.assertEqual(result, datetime(2026, 4, 3))

    def test_with_relative_base_and_inline_utc_offset(self) -> None:
        result = dateparser.parse(
            "1st Friday of next month +0500",
            settings={"RELATIVE_BASE": datetime(2026, 3, 15)},
        )
        assert result is not None
        self.assertEqual(result.replace(tzinfo=None), datetime(2026, 4, 3))
        offset = result.utcoffset()
        assert offset is not None
        self.assertEqual(offset.total_seconds(), 5 * 3600)


class TestRelativeOrdinalParserSettings(BaseTestCase):
    def test_relative_ordinal_is_accepted_by_parsers_setting(self) -> None:
        DateDataParser(settings={"PARSERS": ["relative-ordinal", "relative-time"]})

    def test_unknown_parser_name_is_still_rejected(self) -> None:
        with self.assertRaises(SettingValidationError):
            DateDataParser(settings={"PARSERS": ["not-a-real-parser"]})
