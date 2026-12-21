import pytest

pytest.importorskip("convertdate")

from datetime import datetime

from parameterized import param, parameterized

from dateparser.calendars.french_republican import (
    FrenchRepublicanCalendar,
    _french_republican_parser,
)
from dateparser.conf import settings
from tests import BaseTestCase
from tests.linear_time import assert_fast


class TestFrenchRepublicanCalendar(BaseTestCase):
    @parameterized.expand(
        [
            param("18 brumaire an VIII", datetime(1799, 11, 9)),
            param("1er Vendémiaire an II", datetime(1793, 9, 22)),
            param("6 jours complémentaires an iii", datetime(1795, 9, 22)),
            param("1 Floréal an. 79", datetime(1871, 4, 21)),
            param("18 brumaire an VIII [1799]", datetime(1799, 11, 9)),
        ]
    )
    def test_dates(self, date_string: str, expected: datetime) -> None:
        date_data = FrenchRepublicanCalendar(date_string).get_date()
        assert date_data is not None
        self.assertEqual(date_data.date_obj, expected)
        self.assertEqual(date_data.period, "day")
        self.assertEqual(date_data.parts, ("year", "month", "day"))

    @parameterized.expand(
        [
            param("An XIV", datetime(1805, 9, 23), "year", ("year",)),
            param("An 3.eme", datetime(1794, 9, 22), "year", ("year",)),
            param("An IVme.", datetime(1795, 9, 23), "year", ("year",)),
            param("An Quatrième", datetime(1795, 9, 23), "year", ("year",)),
            param("Anno VI. [1797/98]", datetime(1797, 9, 22), "year", ("year",)),
            param("An 9(1801)", datetime(1800, 9, 23), "year", ("year",)),
            param("An III, 1794/95", datetime(1794, 9, 22), "year", ("year",)),
            param("An X. = 1802", datetime(1801, 9, 23), "year", ("year",)),
            param(
                "An 2. de la République française, une et indivisible [i.e. 1793/94]",
                datetime(1793, 9, 22),
                "year",
                ("year",),
            ),
            param(
                "Sans-culottides an I",
                datetime(1793, 9, 17),
                "month",
                ("year", "month"),
            ),
        ]
    )
    def test_prefer_first(
        self,
        date_string: str,
        expected: datetime,
        period: str,
        parts: tuple[str, ...],
    ) -> None:
        first = settings.replace(
            PREFER_DAY_OF_MONTH="first", PREFER_MONTH_OF_YEAR="first"
        )
        self.assertEqual(
            _french_republican_parser._parse_with_parts(date_string, first),
            (expected, period, parts),
        )

    def test_prefer_current(self) -> None:
        current = settings.replace(RELATIVE_BASE=datetime(2026, 9, 29))
        self.assertEqual(
            _french_republican_parser._parse_with_parts("an VIII", current),
            (datetime(1799, 9, 29), "year", ("year",)),
        )

    def test_prefer_last(self) -> None:
        last = settings.replace(PREFER_DAY_OF_MONTH="last", PREFER_MONTH_OF_YEAR="last")
        self.assertEqual(
            _french_republican_parser._parse_with_parts("an III", last),
            (datetime(1795, 9, 22), "year", ("year",)),
        )

    @parameterized.expand(
        [
            param("31 brumaire an VIII"),
            param("6 sansculottides an II"),
            param("An 0"),
            param("An"),
            param("An XIIII"),
            param("An X [bis]"),
            param("Anno 1499"),
            param("brumaire"),
            param("18 brumaire 1799"),
        ]
    )
    def test_invalid(self, date_string: str) -> None:
        self.assertIsNone(FrenchRepublicanCalendar(date_string).get_date())


SETUP = """
from dateparser.calendars.french_republican import FrenchRepublicanCalendar
"""


@pytest.mark.parametrize(
    "date_string",
    [
        '"an 1 (" + "1" * 30_000',
        '"an 1 [" + "1" * 30_000 + "x"',
        '"an 1 de la republ " + "1" * 30_000 + " (" + "1" * 30_000',
        '"an 1 de la republ" + " " * 30_000 + "(" + "1" * 30_000',
        '"an 1 de la republ" + " " * 30_000 + ")"',
        '"an 1" + " " * 30_000 + "(" + "1" * 30_000',
        '"an 1" + " " * 30_000 + "z"',
        '"an" + " " * 30_000 + "z"',
    ],
)
def test_text_that_does_not_match_does_not_take_quadratic_time(
    date_string: str,
) -> None:
    assert_fast(SETUP, [f"FrenchRepublicanCalendar({date_string}).get_date()"])
