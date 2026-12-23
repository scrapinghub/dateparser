import pytest

import dateparser


@pytest.mark.parametrize(
    ("date_string", "expected_month"),
    [
        ("10 MAYIS 2024", 5),
        ("10 KASIM 2024", 11),
        ("10 ARALIK 2024", 12),
    ],
)
def test_turkish_uppercase_months_with_dotless_i(date_string, expected_month):
    result = dateparser.parse(date_string, languages=["tr"])
    assert result is not None
    assert result.month == expected_month
    assert result.year == 2024
