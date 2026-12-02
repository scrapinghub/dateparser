from datetime import datetime

import pytest

from dateparser import RelativeDelta
from dateparser.date import DateData, DateDataParser


class TestDateData:
    def test_get_item_like_dict(self) -> None:
        date = datetime(year=5432, month=3, day=1)
        dd = DateData(date_obj=date, period="day", locale="de")
        assert dd["date_obj"] == date
        assert dd["period"] == "day"
        assert dd["locale"] == "de"

    def test_get_item_like_dict_keyerror(self) -> None:
        dd = DateData(date_obj=None, period="day", locale="de")
        with pytest.raises(KeyError, match="date"):
            dd["date"]

    def test_set_item_like_dict(self) -> None:
        dd = DateData()
        assert dd.date_obj is None

        date = datetime(year=5432, month=3, day=1)
        dd["date_obj"] = date
        assert dd.date_obj == date

    def test_set_item_like_dict_keyerror(self) -> None:
        dd = DateData()
        with pytest.raises(KeyError, match="date"):
            dd["date"] = datetime(year=5432, month=3, day=1)

    @pytest.mark.parametrize(
        ("date", "period", "locale", "expected"),
        [
            (
                datetime(year=2020, month=10, day=28),
                "day",
                "en",
                "DateData(date_obj=datetime.datetime(2020, 10, 28, 0, 0), period='day', locale='en', parts=())",
            ),
            (
                datetime(year=2014, month=5, day=29, hour=3, minute=2),
                "day",
                "es",
                "DateData(date_obj=datetime.datetime(2014, 5, 29, 3, 2), period='day', locale='es', parts=())",
            ),
            (
                datetime(
                    year=2028,
                    month=7,
                    day=31,
                    hour=3,
                    minute=2,
                    second=12,
                    microsecond=601265,
                ),
                "time",
                "fr",
                "DateData(date_obj=datetime.datetime(2028, 7, 31, 3, 2, 12, 601265), period='time', locale='fr', parts=())",
            ),
            (
                datetime(year=1994, month=8, day=1),
                "month",
                "ca",
                "DateData(date_obj=datetime.datetime(1994, 8, 1, 0, 0), period='month', locale='ca', parts=())",
            ),
            (
                datetime(year=2033, month=10, day=12),
                "month",
                None,
                "DateData(date_obj=datetime.datetime(2033, 10, 12, 0, 0), period='month', locale=None, parts=())",
            ),
            (
                None,
                "day",
                None,
                "DateData(date_obj=None, period='day', locale=None, parts=())",
            ),
            (
                None,
                "year",
                "fr",
                "DateData(date_obj=None, period='year', locale='fr', parts=())",
            ),
        ],
    )
    def test_repr(
        self, date: datetime | None, period: str, locale: str | None, expected: str
    ) -> None:
        dd = DateData(date_obj=date, period=period, locale=locale)
        assert dd.__repr__() == expected

    @pytest.mark.parametrize(
        ("date_string", "expected"),
        [
            ("3 years and 6 months ago", RelativeDelta(years=-3, months=-6)),
            ("in 5 weeks", RelativeDelta(weeks=5)),
            ("-5wk", RelativeDelta(weeks=-5)),
            ("2 decades, +1 year", RelativeDelta(years=-19)),
            ("hace 2 horas", RelativeDelta(hours=-2)),
            ("in 1.5 hours", RelativeDelta(hours=1.5)),
            ("2 days ago at 5pm", RelativeDelta(days=-2)),
            ("15 in 2 months", RelativeDelta(months=2)),
            ("1 may 1990", None),
            ("next monday", None),
        ],
    )
    def test_relative_delta(
        self, date_string: str, expected: RelativeDelta | None
    ) -> None:
        parser = DateDataParser(settings={"RELATIVE_BASE": datetime(2000, 1, 1)})
        assert parser.get_date_data(date_string).relative_delta == expected
