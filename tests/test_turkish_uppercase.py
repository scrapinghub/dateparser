from datetime import datetime

import pytest

import dateparser
from dateparser.search import search_dates


@pytest.mark.parametrize(
    ("text", "expected_month"),
    [
        ("15 OCAK 2025", 1),
        ("15 ŞUBAT 2025", 2),
        ("15 MART 2025", 3),
        ("15 NİSAN 2025", 4),
        ("15 MAYIS 2025", 5),
        ("15 HAZİRAN 2025", 6),
        ("15 TEMMUZ 2025", 7),
        ("15 AĞUSTOS 2025", 8),
        ("15 EYLÜL 2025", 9),
        ("15 EKİM 2025", 10),
        ("15 KASIM 2025", 11),
        ("15 ARALIK 2025", 12),
    ],
)
def test_turkish_uppercase_months(text, expected_month):
    parsed = dateparser.parse(text, languages=["tr"])
    assert parsed == datetime(2025, expected_month, 15, 0, 0)


@pytest.mark.parametrize(
    "text",
    [
        "PAZARTESİ",
        "SALI",
        "ÇARŞAMBA",
        "PERŞEMBE",
        "CUMA",
        "CUMARTESİ",
        "PAZAR",
        "3 YIL ÖNCE",
        "5 GÜN İÇİNDE",
    ],
)
def test_turkish_uppercase_weekdays_and_relative(text):
    parsed = dateparser.parse(
        text,
        languages=["tr"],
        settings={"RELATIVE_BASE": datetime(2025, 6, 15, 12, 0)},
    )
    assert parsed is not None


def test_turkish_uppercase_search_dates():
    found = search_dates(
        "Toplantı 15 MAYIS 2025 ve 29 EKİM 2025 tarihlerinde",
        languages=["tr"],
    )
    assert found == [
        ("15 MAYIS 2025", datetime(2025, 5, 15, 0, 0)),
        ("29 EKİM 2025", datetime(2025, 10, 29, 0, 0)),
    ]


@pytest.mark.parametrize(
    ("text", "expected_month"),
    [
        ("15 İYUN 2025", 6),
        ("15 İYUL 2025", 7),
        ("15 NOYABR 2025", 11),
    ],
)
def test_azerbaijani_uppercase_months(text, expected_month):
    parsed = dateparser.parse(text, languages=["az"])
    assert parsed == datetime(2025, expected_month, 15, 0, 0)
