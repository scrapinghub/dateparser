from datetime import datetime

import pytest

import dateparser


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("خلال يومين", datetime(2026, 1, 12, 12, 0)),
        ("بعد يومين", datetime(2026, 1, 12, 12, 0)),
        ("خلال ساعتين", datetime(2026, 1, 10, 14, 0)),
        ("بعد 2 يوم", datetime(2026, 1, 12, 12, 0)),
        ("خلال 3 أيام", datetime(2026, 1, 13, 12, 0)),
    ],
)
def test_arabic_relative_future(text, expected):
    assert dateparser.parse(
        text,
        languages=["ar"],
        settings={"RELATIVE_BASE": datetime(2026, 1, 10, 12, 0)},
    ) == expected
