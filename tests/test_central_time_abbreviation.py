import dateparser


def test_central_time_abbreviation():
    result = dateparser.parse("01/26/2023 02:55PM CT")
    assert result is not None
    assert result.utcoffset().total_seconds() == -21600
    assert result.date().isoformat() == "2023-01-26"
    assert result.hour == 14
    assert result.minute == 55
