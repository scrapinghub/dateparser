import dateparser


def test_lithuanian_day_suffix_with_period():
    assert dateparser.parse("2020 m. gruodžio 10 d.") == dateparser.parse(
        "2020 m. gruodžio 10"
    )
