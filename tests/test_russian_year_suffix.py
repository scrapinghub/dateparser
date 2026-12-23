import pytest

from dateparser import parse


@pytest.mark.parametrize(
    "date_string",
    [
        "09/08/2021г",
        "09/08/2021 г",
        "09/08/2021г.",
        "09/08/2021 г.",
    ],
)
def test_russian_year_suffix_with_or_without_dot(date_string):
    assert parse(date_string, languages=["ru"]) is not None
