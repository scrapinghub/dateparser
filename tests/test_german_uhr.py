from datetime import datetime

import pytest

import dateparser


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10 Uhr", datetime(2026, 1, 10, 10, 0)),
        ("18 Uhr", datetime(2026, 1, 10, 18, 0)),
        ("1. Januar 2020 um 10 Uhr", datetime(2020, 1, 1, 10, 0)),
        ("23. März 18.37 Uhr", datetime(2026, 3, 23, 18, 37)),
    ],
)
def test_german_uhr_times(text, expected):
    assert dateparser.parse(
        text,
        languages=["de"],
        settings={"RELATIVE_BASE": datetime(2026, 1, 10, 12, 0)},
    ) == expected
