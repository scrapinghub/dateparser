import contextlib
from dataclasses import dataclass, fields
from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any

import regex as re
from dateutil.relativedelta import relativedelta
from pytz.tzinfo import DstTzInfo

from dateparser.utils import (
    _get_localzone,
    apply_timezone,
    localize_timezone,
    set_correct_day_from_settings,
    set_correct_month_from_settings,
    strip_braces,
)

from .parser import time_parser
from .timezone_parser import pop_tz_offset_from_string

if TYPE_CHECKING:
    from .conf import Settings
    from .date import DateData

_UNITS = r"century|decade|fortnight|year|month|week|day|hour|minute|second"
# A number that continues a date or a time, e.g. the year in "03/06/2020 year",
# is not a quantity, and a string with one is not a relative date.
PATTERN = re.compile(
    rf"(?<![\d/.:])((?:[+-]\s*+)?\d++[.,]?\d*+)\s*({_UNITS})\b", re.I | re.S | re.U
)
_GLUED_QUANTITY = re.compile(rf"\d\s*(?:{_UNITS})\b", re.I)

_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
# "first"/"third"/"fourth"/"fifth" never reach this regex as words: en.yaml's
# simplifications convert them to digit ordinals ("1st"/"3rd"/"4th"/"5th"),
# but *only* when immediately followed by a weekday name, so that they stay
# literal (and thus unrecognized, i.e. harmless) everywhere else. This is
# deliberately not done by making them dictionary tokens instead (self-
# mapping words, like weekday/month names): a word that is recognized but
# has no date meaning of its own confuses search_dates's chunk-splitting,
# which can then drop a neighboring day number, e.g. "the first 12 June
# 2021" (see dateparser#1624's review). "second" needs no such handling:
# it's already a dictionary token, for free, as the time unit of the same
# name, and "last Friday"/"last day" -- already real text today -- isn't
# reached by it either, only through the pre-existing "last <weekday>"
# phrase translations, so neither is affected by that same failure mode.
_ORDINAL_WORDS = {"second": 2}

# Matches the leading "<ordinal> [day] [<weekday>] [every]" prefix of an "Nth
# (day|weekday) of month" phrase, e.g.:
#   "the 1st of last month"       -> " 1 1 month ago"
#   "2nd Friday of the month"     -> "2 friday month"
#   "first Friday of the month"   -> "1 friday month" (via the simplification
#                                    above, since "first" survives as a
#                                    literal, unrecognized word otherwise)
#   "last Friday of every month"  -> "last friday month"
# A lookahead is used (instead of consuming the period phrase) so that the
# existing duration engine (PATTERN/get_kwargs, below) still computes the
# "in N month"/"N month ago" part by itself; only a bare "month"/"every
# month" (no such digit) is consumed here directly, since that engine has
# nothing to compute for it (see the ``bare_text`` handling in ``_parse``).
_NTH_OF_MONTH = re.compile(
    (
        r"^\s*(?:(?P<ordinal_digit>\d{{1,2}})|(?P<ordinal_word>{}))"
        r"\s+(?:day\s+)?"
        r"(?:(?P<weekday>{})\s+)?"
        r"(?=(?:in\s+)?\d+\s+month\b|(?P<bare>(?:every\s+)?month\b))"
    ).format("|".join(_ORDINAL_WORDS) + "|last", "|".join(_WEEKDAYS)),
    re.I,
)


def _nth_weekday_in_range(
    start: datetime, end: datetime, weekday_index: int, ordinal: int | None
) -> datetime:
    """The ``ordinal``-th occurrence of ``weekday_index`` (Monday=0) within
    [``start``, ``end``], or its *last* occurrence when ``ordinal`` is
    ``None``. Raises ``ValueError`` if there's no such occurrence."""
    if ordinal is None:
        last = end - timedelta(days=(end.weekday() - weekday_index) % 7)
        if last < start:
            raise ValueError("no such weekday in this range")
        return last

    if ordinal < 1:
        raise ValueError("ordinal must be at least 1")
    first = start + timedelta(days=(weekday_index - start.weekday()) % 7)
    candidate = first + timedelta(weeks=ordinal - 1)
    if candidate > end:
        raise ValueError("no such Nth weekday in this range")
    return candidate


@dataclass(frozen=True)
class RelativeDelta:
    """Offset from the current date that a relative date string expresses,
    e.g. ``RelativeDelta(hours=-2)`` for ``"2 hours ago"``.

    See :attr:`DateData.relative_delta
    <dateparser.date.DateData.relative_delta>`.

    .. versionadded:: VERSION
    """

    years: float = 0
    months: float = 0
    weeks: float = 0
    days: float = 0
    hours: float = 0
    minutes: float = 0
    seconds: float = 0

    def __repr__(self) -> str:
        args = ", ".join(
            f"{field.name}={value!r}"
            for field in fields(self)
            if (value := getattr(self, field.name))
        )
        return f"RelativeDelta({args})"


class FreshnessDateDataParser:
    """Parses date string like "1 year, 2 months ago" and "3 hours, 50 minutes ago"."""

    def _are_all_words_units(self, date_string: str) -> bool:
        skip = [_UNITS, r"ago|in|\d+", r":|[ap]m"]

        if _GLUED_QUANTITY.search(PATTERN.sub("", date_string)):
            return False

        date_string = re.sub(r"\s+", " ", date_string.strip())

        words = [x for x in re.split(r"\W", date_string) if x]
        words = [x for x in words if not re.match("|".join(skip), x)]
        return not words

    def _parse_time(self, date_string: str, settings: "Settings") -> time | None:
        """Attempts to parse time part of date strings like '1 day ago, 2 PM'"""
        date_string = PATTERN.sub("", date_string)
        date_string = re.sub(r"\b(?:ago|in)\b", "", date_string)
        with contextlib.suppress(Exception):
            return time_parser(date_string)
        return None

    def get_local_tz(self) -> tzinfo:
        return _get_localzone()

    def parse(
        self, date_string: str, settings: "Settings"
    ) -> tuple[datetime | None, str | None]:
        date, period, _, _ = self._parse(date_string, settings)
        return date, period

    def _parse(  # noqa: PLR0912, PLR0915
        self, date_string: str, settings: "Settings"
    ) -> tuple[datetime | None, str | None, tuple[str, ...], RelativeDelta | None]:
        date_string = strip_braces(date_string)
        date_string, ptz = pop_tz_offset_from_string(date_string, settings=settings)
        # `day`: a plain "Nth day of month" override (no weekday).
        # `weekday_index`/`nth_weekday`: "the nth <weekday> of month" (Monday
        # =0); `nth_weekday` is None for "last <weekday> of month". "last"
        # with no weekday (e.g. "last day of month") isn't supported: unlike
        # "last <weekday>", a bare "last" isn't a dictionary-recognized
        # token on its own, so real text in that shape can't reach here.
        day, weekday_index, nth_weekday = None, None, None
        if match := _NTH_OF_MONTH.match(date_string):
            ordinal_digit = match["ordinal_digit"]
            ordinal_word = match["ordinal_word"]
            weekday_name = match["weekday"]
            is_last = ordinal_word is not None and ordinal_word.lower() == "last"
            ordinal = (
                int(ordinal_digit)
                if ordinal_digit is not None
                else (None if is_last else _ORDINAL_WORDS[ordinal_word.lower()])
            )
            # A bare digit ordinal with no weekday to anchor it (e.g. "1st of
            # the month") is, after translation, indistinguishable from an
            # unrelated plain count/duration phrase (e.g. "3 years"): both end
            # up as "<digit> ... month"-free text. A weekday name or a *word*
            # ordinal never appears in that kind of prose, so only those two
            # are safe to read from a bare "month"/"every month" with no
            # explicit "in N"/"N ago" signal. "last" with no weekday is
            # never actually reachable (see above), but is rejected here too,
            # defensively, rather than silently misreading it if it ever is.
            unsafe_bare_digit = (
                ordinal_digit is not None
                and weekday_name is None
                and match["bare"] is not None
            )
            unsafe_last_without_weekday = is_last and weekday_name is None
            is_safe = not unsafe_bare_digit and not unsafe_last_without_weekday
            if is_safe:
                rest = date_string[match.end() :]
                if (bare_text := match["bare"]) is not None:
                    # Nothing for PATTERN/get_kwargs to compute from a bare
                    # "month"/"every month" (there's no digit at all), so
                    # substitute the equivalent, already-supported explicit
                    # form ("this month") before handing off to them.
                    rest = "0 month ago" + rest[len(bare_text) :]
                date_string = rest

                if weekday_name is not None:
                    weekday_index = _WEEKDAYS.index(weekday_name.lower())
                    nth_weekday = ordinal
                else:
                    day = ordinal
        _time = self._parse_time(date_string, settings)

        _settings_tz = settings.TIMEZONE.lower()

        def apply_time(dateobj: datetime, timeobj: time | None) -> datetime:
            if not isinstance(timeobj, time):
                return dateobj

            return dateobj.replace(
                hour=timeobj.hour,
                minute=timeobj.minute,
                second=timeobj.second,
                microsecond=timeobj.microsecond,
            )

        if settings.RELATIVE_BASE:
            now = settings.RELATIVE_BASE

            if "local" not in _settings_tz:
                now = localize_timezone(now, settings.TIMEZONE)

            if ptz:
                now = now.astimezone(ptz) if now.tzinfo else ptz.localize(now)

            if not now.tzinfo:
                now = now.replace(tzinfo=self.get_local_tz())

        elif ptz:
            localized_now = datetime.now(ptz)

            if "local" in _settings_tz:
                now = localized_now
            else:
                now = apply_timezone(localized_now, settings.TIMEZONE)

        elif "local" not in _settings_tz:
            utc_dt = datetime.now(tz=UTC)
            now = apply_timezone(utc_dt, settings.TIMEZONE)
        else:
            now = datetime.now(self.get_local_tz())

        date, period, parts, delta = self._parse_date(
            date_string,
            now,
            settings.PREFER_DATES_FROM,
            settings.RETURN_TIME_AS_PERIOD,
        )
        # Hours/minutes/seconds are elapsed-time units: "1 hour ago" means 3600
        # seconds earlier, not "the same wall-clock hour label a day/calendar
        # unit away". Only calendar units (day and up) get DST re-localization
        # below, further down.
        is_elapsed_time_unit = "time" in parts

        if date and (day is not None or weekday_index is not None):
            if period != "month":
                return None, None, (), None
            month_start = date.replace(day=1)
            month_end = (month_start + relativedelta(months=1)) - timedelta(days=1)
            try:
                if weekday_index is not None:
                    date = _nth_weekday_in_range(
                        month_start, month_end, weekday_index, nth_weekday
                    )
                else:
                    assert day is not None
                    if day < 1:
                        raise ValueError("ordinal day must be at least 1")
                    date = month_start + timedelta(days=day - 1)
                    if date > month_end:
                        raise ValueError("ordinal day out of range for month")
            except ValueError:
                return None, None, (), None
            period = "day"
            parts += ("day",)

        if date:
            if period == "year":
                date = set_correct_month_from_settings(date, settings, date.month)
            if period in ("year", "month"):
                date = set_correct_day_from_settings(date, settings, date.day)
            old_date = date
            date = apply_time(date, _time)
            if settings.RETURN_TIME_AS_PERIOD and old_date != date:
                period = "time"
            if isinstance(_time, time) and "time" not in parts:
                parts += ("time",)

            # Date arithmetic keeps the UTC offset `now` was localized with, which
            # is wrong once the result lands on the other side of a DST transition.
            # Re-localizing the resulting wall time recomputes the correct offset.
            if not is_elapsed_time_unit and isinstance(date.tzinfo, DstTzInfo):
                date = date.tzinfo.localize(date.replace(tzinfo=None))

            if settings.TO_TIMEZONE:
                date = apply_timezone(date, settings.TO_TIMEZONE)

            if not settings.RETURN_AS_TIMEZONE_AWARE or (
                settings.RETURN_AS_TIMEZONE_AWARE
                and "default" == settings.RETURN_AS_TIMEZONE_AWARE
                and not ptz
            ):
                date = date.replace(tzinfo=None)

        return date, period, parts, delta

    def _parse_date(  # noqa: PLR0912
        self,
        date_string: str,
        now: datetime,
        prefer_dates_from: str,
        return_time_as_period: bool,
    ) -> (
        tuple[datetime, str, tuple[str, ...], RelativeDelta]
        | tuple[None, None, tuple[()], None]
    ):
        if not self._are_all_words_units(date_string):
            return None, None, (), None

        result = self.get_kwargs(date_string)
        if isinstance(result, tuple):
            kwargs, explicit_signs = result
        else:
            kwargs = result
            explicit_signs = {}

        if not kwargs:
            return None, None, (), None
        period = "day"
        if return_time_as_period and any(
            unit in kwargs for unit in ("hours", "minutes", "seconds")
        ):
            period = "time"
        elif "days" not in kwargs:
            for k in ["weeks", "fortnights", "months", "years", "decades", "centuries"]:
                if k in kwargs:
                    period = {
                        "fortnights": "week",
                        "decades": "year",
                        "centuries": "year",
                    }.get(k, k[:-1])
                    break

        going_forward = re.search(r"\bin\b", date_string) or (
            re.search(r"\bfuture\b", prefer_dates_from)
            and not re.search(r"\bago\b", date_string)
        )

        adjusted_kwargs: dict[str, Any] = {}
        for key, value in kwargs.items():
            if explicit_signs.get(key, False) or going_forward:
                adjusted_kwargs[key] = value
            else:
                adjusted_kwargs[key] = -value

        # Fold ``decades`` into ``years`` after each component's sign has been
        # resolved, since components of the same string can have different
        # signs.
        for unit, factor, base in (
            ("centuries", 100, "years"),
            ("decades", 10, "years"),
            ("fortnights", 2, "weeks"),
        ):
            if unit in adjusted_kwargs:
                adjusted_kwargs[base] = adjusted_kwargs.get(
                    base, 0
                ) + factor * adjusted_kwargs.pop(unit)

        date = now + relativedelta(**adjusted_kwargs)

        # The smallest unit in the string determines which parts of the
        # resulting date are meaningful.
        parts: tuple[str, ...]
        if kwargs.keys() & {"seconds", "minutes", "hours"}:
            parts = ("year", "month", "day", "time")
        elif kwargs.keys() & {"days", "weeks", "fortnights"}:
            parts = ("year", "month", "day")
        elif "months" in kwargs:
            parts = ("year", "month")
        else:
            parts = ("year",)

        delta = RelativeDelta(
            **{
                key: int(value) if value.is_integer() else value
                for key, value in adjusted_kwargs.items()
            }
        )
        return date, period, parts, delta

    def get_kwargs(
        self, date_string: str
    ) -> tuple[dict[str, float], dict[str, bool]] | dict[str, float]:
        m = PATTERN.findall(date_string)
        if not m:
            return {}

        kwargs: dict[str, float] = {}
        explicit_signs: dict[str, bool] = {}
        sign = ""

        for raw_num, unit in m:
            num = raw_num.replace(",", ".").replace(" ", "")
            if num[0] in "+-":
                sign = num[0]
            else:
                # "+1d2h" means "+1d +2h".
                num = sign + num
            key = "centuries" if unit.lower() == "century" else unit.lower() + "s"
            explicit_signs[key] = bool(sign)
            kwargs[key] = float(num)

        return kwargs, explicit_signs

    def get_date_data(self, date_string: str, settings: "Settings") -> "DateData":
        from dateparser.date import DateData  # noqa: PLC0415

        date, period, parts, delta = self._parse(date_string, settings)
        date_data = DateData(date_obj=date, period=period, parts=parts)
        if delta is not None:
            date_data.relative_delta = delta
        return date_data


freshness_date_parser = FreshnessDateDataParser()
