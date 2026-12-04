from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import regex as re
from dateutil.relativedelta import relativedelta

from dateparser.utils import apply_timezone
from dateparser.utils.relative_base import resolve_relative_now
from dateparser.utils.time_spans import _get_week_start

if TYPE_CHECKING:
    from .conf import Settings
    from .date import DateData

_WEEKDAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]
_PERIOD_UNITS = r"month|week|year"

# Matches a compositional phrase like "1 friday in 1 month", the canonical
# shape produced by the locale translation layer for English input such as
# "1st Friday of next month". A weekday name is *required*: after
# translation, the literal words "day"/"of" and the ordinal suffix are
# dropped as noise, so a bare "<ordinal> of <period>" phrase (no weekday,
# e.g. "1st day of next week") collapses to the exact same shape as an
# unrelated plain duration/count phrase (e.g. "3 in 1 year", "2 in 3 weeks
# ago" -- a very ordinary way to phrase a statistic). There is no leftover
# lexical signal to tell those apart once translated, so this parser only
# claims ownership when a weekday name -- which never appears in that kind
# of prose -- anchors the match.
ORDINAL_TARGET_PATTERN = re.compile(
    r"^\s*(?P<ordinal>\d{{1,2}})\s+(?P<weekday>{})\s+(?P<remainder>.+?)\s*$".format(
        "|".join(_WEEKDAYS)
    ),
    re.I | re.U,
)

# A cheap, unanchored pre-check for the mandatory "<ordinal> <weekday>"
# adjacency (a trailing inline timezone offset, if any, never sits between
# them). The overwhelming majority of date strings -- including every plain
# absolute date and every plain relative-time expression -- don't contain a
# weekday name right after a 1-2 digit number at all, so this lets `parse()`
# skip the comparatively expensive `resolve_relative_now()` call (braces/
# timezone stripping) for all of them, instead of paying for it on every
# single parse attempt regardless of input shape.
_QUICK_CHECK_PATTERN = re.compile(
    r"\d{{1,2}}\s+(?:{})\b".format("|".join(_WEEKDAYS)), re.I
)

# Matches the relative-period remainder: "in 1 month" (next) or "1 month
# ago" / "0 month ago" (last / this).
REMAINDER_PATTERN = re.compile(
    (
        r"^(?:"
        rf"in\s+(?P<in_n>\d+)\s*(?P<in_unit>{_PERIOD_UNITS})"
        rf"|(?P<ago_n>\d+)\s*(?P<ago_unit>{_PERIOD_UNITS})\s*ago"
        r")$"
    ),
    re.I,
)


def _match_parts(date_string: str) -> tuple[int, str, "re.Match[str]"] | None:
    """Returns ``(ordinal, weekday, rem_match)`` if ``date_string`` has the
    shape this module recognizes, or ``None`` otherwise."""
    match = ORDINAL_TARGET_PATTERN.match(date_string)
    if not match:
        return None

    remainder = re.sub(r"\s+", " ", match.group("remainder").strip())
    rem_match = REMAINDER_PATTERN.match(remainder)
    if not rem_match:
        return None

    return int(match.group("ordinal")), match.group("weekday"), rem_match


def is_relative_ordinal_phrase(date_string: str) -> bool:
    """Whether ``date_string`` has a shape this module owns (e.g. "1 friday
    in 1 month"), regardless of whether the ordinal/period combination
    actually resolves to a valid date.

    Used by :mod:`dateparser.freshness_date_parser` to avoid mis-parsing
    phrases that belong to this parser (e.g. summing "1" + "1 month" as a
    plain compound duration) when they turn out to be invalid (e.g. "35th
    Friday of next month" has no such occurrence) rather than falling
    through to another parser with a wrong result.
    """
    if not _QUICK_CHECK_PATTERN.search(date_string):
        return False
    return _match_parts(date_string) is not None


def _resolve_offset(rem_match: "re.Match[str]") -> tuple[int, str]:
    if rem_match.group("in_n") is not None:
        return int(rem_match.group("in_n")), rem_match.group("in_unit").lower()
    return -int(rem_match.group("ago_n")), rem_match.group("ago_unit").lower()


class RelativeOrdinalParser:
    """Parses compositional relative-date expressions like "1st Friday of
    next month" or "2nd Friday of last month" (see
    https://github.com/scrapinghub/dateparser/issues/871).

    Relies on the existing locale translation layer to normalize phrases
    such as "next month"/"last week"/"this year" into a canonical
    "in N <unit>" / "N <unit> ago" shape before this parser ever sees the
    string, so it only needs to recognize that shape plus a leading ordinal
    and a weekday name.
    """

    def get_date_data(
        self, date_string: str, settings: "Settings | None" = None
    ) -> "DateData":
        from dateparser.date import DateData  # noqa: PLC0415

        assert settings is not None
        date_obj = self.parse(date_string, settings)
        return DateData(date_obj=date_obj, period="day")

    def parse(self, date_string: str, settings: "Settings") -> datetime | None:
        if not _QUICK_CHECK_PATTERN.search(date_string):
            return None

        # Must strip any inline timezone offset (e.g. "... +0500") *before*
        # matching, not after: it would otherwise trail the remainder text
        # and break the anchored match.
        date_string, now, ptz = resolve_relative_now(date_string, settings)

        parts = _match_parts(date_string)
        if parts is None:
            return None

        ordinal, weekday, rem_match = parts
        if ordinal < 1:
            return None

        offset, unit = _resolve_offset(rem_match)

        try:
            date_obj = self._nth_weekday_of_period(
                now, unit, offset, ordinal, weekday.lower(), settings
            )
        except ValueError:
            return None

        if settings.TO_TIMEZONE:
            date_obj = apply_timezone(date_obj, settings.TO_TIMEZONE)

        if not settings.RETURN_AS_TIMEZONE_AWARE or (
            settings.RETURN_AS_TIMEZONE_AWARE
            and "default" == settings.RETURN_AS_TIMEZONE_AWARE
            and not ptz
        ):
            date_obj = date_obj.replace(tzinfo=None)

        return date_obj

    def _bounds_for_unit(
        self, now: datetime, unit: str, offset: int, settings: "Settings"
    ) -> tuple[datetime, datetime]:
        if unit == "month":
            start = now.replace(day=1) + relativedelta(months=offset)
            end = (start + relativedelta(months=1)) - timedelta(days=1)
        elif unit == "week":
            start = _get_week_start(now, settings.DEFAULT_START_OF_WEEK) + timedelta(
                weeks=offset
            )
            end = start + timedelta(days=6)
        elif unit == "year":
            start = now.replace(month=1, day=1) + relativedelta(years=offset)
            end = start.replace(month=12, day=31)
        else:  # pragma: no cover -- REMAINDER_PATTERN only ever yields month/week/year
            raise ValueError(f"unsupported relative-ordinal unit: {unit}")
        return start, end

    def _nth_weekday_of_period(
        self,
        now: datetime,
        unit: str,
        offset: int,
        ordinal: int,
        weekday_name: str,
        settings: "Settings",
    ) -> datetime:
        if unit == "week" and ordinal != 1:
            raise ValueError("a weekday occurs at most once per week")

        start, end = self._bounds_for_unit(now, unit, offset, settings)
        weekday_index = _WEEKDAYS.index(weekday_name)
        delta = (weekday_index - start.weekday()) % 7
        first_occurrence = start + timedelta(days=delta)
        candidate = first_occurrence + timedelta(weeks=ordinal - 1)
        if candidate > end:
            raise ValueError("no such Nth weekday in this period")
        return candidate


relative_ordinal_parser = RelativeOrdinalParser()
