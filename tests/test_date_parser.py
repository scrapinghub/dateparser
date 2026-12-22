import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from functools import wraps
from typing import Any
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest
import pytz
from parameterized import param, parameterized

import dateparser.timezone_parser
from dateparser import parse
from dateparser.conf import settings
from dateparser.date import DateData, DateDataParser
from dateparser.date_parser import DateParser, date_parser
from dateparser.freshness_date_parser import freshness_date_parser
from dateparser.parser import _parse_absolute
from dateparser.timezone_parser import StaticTzInfo
from dateparser.utils import normalize_unicode
from tests import BaseTestCase


class TestDateParser(BaseTestCase):
    @parameterized.expand(
        [
            (2024, "first", 1),
            (2024, "current", 15),
            (2024, "last", 29),
            (2023, "last", 28),
        ]
    )
    def test_yearless_format_uses_reference_day_preference(
        self, year: int, preference: str, day: int
    ) -> None:
        result = parse(
            "February",
            date_formats=["%B"],
            settings={
                "RELATIVE_BASE": datetime(year, 6, 15),
                "PREFER_DAY_OF_MONTH": preference,
                "PARSERS": ["custom-formats"],
            },
        )
        self.assertEqual(result, datetime(year, 2, day))

    @parameterized.expand([("first", 1), ("current", 7), ("last", 12)])
    def test_year_only_format_uses_reference_month_and_day(
        self, preference: str, month: int
    ) -> None:
        result = parse(
            "2030",
            date_formats=["%Y"],
            settings={
                "RELATIVE_BASE": datetime(2024, 7, 17),
                "PREFER_MONTH_OF_YEAR": preference,
                "PREFER_DAY_OF_MONTH": "current",
                "PARSERS": ["custom-formats"],
            },
        )
        self.assertEqual(result, datetime(2030, month, 17))

    @parameterized.expand([(2024, datetime(2024, 2, 29)), (2023, None)])
    def test_yearless_leap_day_respects_reference_year(
        self, year: int, expected: datetime | None
    ) -> None:
        result = parse(
            "29 February",
            date_formats=["%d %B"],
            settings={
                "RELATIVE_BASE": datetime(year, 6, 15),
                "PARSERS": ["custom-formats"],
            },
        )
        self.assertEqual(result, expected)

    def test_yearless_format_without_relative_base_uses_current_date(self) -> None:
        with patch("dateparser.date._now", return_value=datetime(2024, 7, 17)):
            result = parse(
                "February",
                date_formats=["%B"],
                settings={
                    "PREFER_DAY_OF_MONTH": "current",
                    "PARSERS": ["custom-formats"],
                },
            )
        self.assertEqual(result, datetime(2024, 2, 17))

    def setUp(self) -> None:
        super().setUp()
        self.parser: DateDataParser = NotImplemented
        self.result: DateData = NotImplemented
        self.date_parser: Mock = NotImplemented
        self.date_result: tuple[datetime, str | None, tuple[str, ...]] = NotImplemented

    @parameterized.expand(
        [
            # English dates
            param("[Sept] 04, 2014.", datetime(2014, 9, 4)),
            param("Tuesday Jul 22, 2014", datetime(2014, 7, 22)),
            param("Tues 9th Aug, 2015", datetime(2015, 8, 9)),
            param("the 1st day of March 2015", datetime(2015, 3, 1)),
            param("the 20 day of September 2021", datetime(2021, 9, 20)),
            param("10:04am", datetime(2012, 11, 13, 10, 4)),
            param("Friday", datetime(2012, 11, 9)),
            param("November 19, 2014 at noon", datetime(2014, 11, 19, 12, 0)),
            param("December 13, 2014 at midnight", datetime(2014, 12, 13, 0, 0)),
            param("Nov 25 2014 10:17 pm", datetime(2014, 11, 25, 22, 17)),
            param("Wed Aug 05 12:00:00 2015", datetime(2015, 8, 5, 12, 0)),
            param("Tue Jan 5 10:00:00,2021", datetime(2021, 1, 5, 10, 0)),
            param("April 9, 2013 at 6:11 a.m.", datetime(2013, 4, 9, 6, 11)),
            param("Aug. 9, 2012 at 2:57 p.m.", datetime(2012, 8, 9, 14, 57)),
            param("December 10, 2014, 11:02:21 pm", datetime(2014, 12, 10, 23, 2, 21)),
            param("8:25 a.m. Dec. 12, 2014", datetime(2014, 12, 12, 8, 25)),
            param("2:21 p.m., December 11, 2014", datetime(2014, 12, 11, 14, 21)),
            param("Fri, 12 Dec 2014 10:55:50", datetime(2014, 12, 12, 10, 55, 50)),
            param("20 Mar 2013 10h11", datetime(2013, 3, 20, 10, 11)),
            param("10:06am Dec 11, 2014", datetime(2014, 12, 11, 10, 6)),
            param("19 February 2013 year 09:10", datetime(2013, 2, 19, 9, 10)),
            param(
                "21 January 2012 13:11:23.678",
                datetime(2012, 1, 21, 13, 11, 23, 678000),
            ),
            param("1/1/16 9:02:43.1", datetime(2016, 1, 1, 9, 2, 43, 100000)),
            param("29.02.2020 13.12", datetime(2020, 2, 29, 13, 12)),
            param("26. 10.21", datetime(2021, 10, 26, 0, 0)),
            param("26. 10.21 14.12", datetime(2021, 10, 26, 14, 12)),
            param("26 . 10.21", datetime(2021, 10, 26, 0, 0)),
            param("30 . 09 . 22 12.12", datetime(2022, 9, 30, 12, 12)),
            param("1 a.m 20.07.2021", datetime(2021, 7, 20, 1, 0)),
            param(
                "Wednesday, 22nd June, 2016, 12.16 pm.", datetime(2016, 6, 22, 12, 16)
            ),
            param("2020/10/9 PM 2:26", datetime(2020, 10, 9, 14, 26)),
            param("5 May 2020 CE", datetime(2020, 5, 5)),
            param("5 May 2020 C.E.", datetime(2020, 5, 5)),
            # French dates
            param("11 Mai 2014", datetime(2014, 5, 11)),
            param("11 sept. 2014", datetime(2014, 9, 11)),
            param("dimanche, 11 Mai 2014", datetime(2014, 5, 11)),
            param("22 janvier 2015 à 14h40", datetime(2015, 1, 22, 14, 40)),
            param("Dimanche 1er Février à 21:24", datetime(2012, 2, 1, 21, 24)),
            param("vendredi, décembre 5 2014.", datetime(2014, 12, 5, 0, 0)),
            param("le 08 Déc 2014 15:11", datetime(2014, 12, 8, 15, 11)),
            param("Le 11 Décembre 2014 à 09:00", datetime(2014, 12, 11, 9, 0)),
            param("fév 15, 2013", datetime(2013, 2, 15, 0, 0)),
            param("Jeu 15:12", datetime(2012, 11, 8, 15, 12)),
            param("5 mai 2020 apr. J.-C.", datetime(2020, 5, 5)),
            param("5 mai 2020 ap. J.-C.", datetime(2020, 5, 5)),
            param("5 mai 2020 après J.-C.", datetime(2020, 5, 5)),
            param("5 mai 2020 ap. JC", datetime(2020, 5, 5)),
            # Spanish dates
            param("Martes 21 de Octubre de 2014", datetime(2014, 10, 21)),
            param("Miércoles 20 de Noviembre de 2013", datetime(2013, 11, 20)),
            param("12 de junio del 2012", datetime(2012, 6, 12)),
            param("13 Ago, 2014", datetime(2014, 8, 13)),
            param("13 Septiembre, 2014", datetime(2014, 9, 13)),
            param("11 Marzo, 2014", datetime(2014, 3, 11)),
            param("julio 5, 2015 en 1:04 pm", datetime(2015, 7, 5, 13, 4)),
            param("Vi 17:15", datetime(2012, 11, 9, 17, 15)),
            param("5 de mayo de 2020 d.C.", datetime(2020, 5, 5)),
            param("5 de mayo de 2020 d. C.", datetime(2020, 5, 5)),
            param("5 de mayo de 2020 d. de C.", datetime(2020, 5, 5)),
            # Dutch dates
            param("11 augustus 2014", datetime(2014, 8, 11)),
            param("14 januari 2014", datetime(2014, 1, 14)),
            param("vr jan 24, 2014 12:49", datetime(2014, 1, 24, 12, 49)),
            # Italian dates
            param("16 giu 2014", datetime(2014, 6, 16)),
            param("26 gennaio 2014", datetime(2014, 1, 26)),
            param("Ven 18:23", datetime(2012, 11, 9, 18, 23)),
            param("5 maggio 2020 d.C.", datetime(2020, 5, 5)),
            param("5 maggio 2020 d. C.", datetime(2020, 5, 5)),
            # Portuguese dates
            param(
                "sexta-feira, 10 de junho de 2014 14:52", datetime(2014, 6, 10, 14, 52)
            ),
            param("13 Setembro, 2014", datetime(2014, 9, 13)),
            param("Sab 3:03", datetime(2012, 11, 10, 3, 3)),
            # Russian dates
            param("10 мая", datetime(2012, 5, 10)),  # forum.codenet.ru
            param("26 апреля", datetime(2012, 4, 26)),
            param("20 ноября 2013", datetime(2013, 11, 20)),
            param("28 октября 2014 в 07:54", datetime(2014, 10, 28, 7, 54)),
            param("13 января 2015 г. в 13:34", datetime(2015, 1, 13, 13, 34)),
            param("09 августа 2012", datetime(2012, 8, 9, 0, 0)),
            param("Авг 26, 2015 15:12", datetime(2015, 8, 26, 15, 12)),
            param("2 Декабрь 95 11:15", datetime(1995, 12, 2, 11, 15)),
            param("13 янв. 2005 19:13", datetime(2005, 1, 13, 19, 13)),
            param("13 авг. 2005 19:13", datetime(2005, 8, 13, 19, 13)),
            param("13 авг. 2005г. 19:13", datetime(2005, 8, 13, 19, 13)),
            param("13 авг. 2005 г. 19:13", datetime(2005, 8, 13, 19, 13)),
            param("21 сентября 2021г., вторник", datetime(2021, 9, 21, 0, 0)),
            param("Пнд, 07 янв. 2019 г. 12:15", datetime(2019, 1, 7, 12, 15)),
            param("Срд, 09 янв. 2019 г. 12:15", datetime(2019, 1, 9, 12, 15)),
            param("чтв, 1 сентября 2022 г. 09:00", datetime(2022, 9, 1, 9, 00)),
            param("Птн, 11 янв. 2019 г. 12:15", datetime(2019, 1, 11, 12, 15)),
            param("сбт, 1 окт. 2022 г. 10:22", datetime(2022, 10, 1, 10, 22)),
            param("вск, 2 окт. 2022 г. 11:17", datetime(2022, 10, 2, 11, 17)),
            # Turkish dates
            param("11 Ağustos, 2014", datetime(2014, 8, 11)),
            param(
                "08.Haziran.2014, 11:07", datetime(2014, 6, 8, 11, 7)
            ),  # forum.andronova.net
            param("17.Şubat.2014, 17:51", datetime(2014, 2, 17, 17, 51)),
            param(
                "14-Aralık-2012, 20:56", datetime(2012, 12, 14, 20, 56)
            ),  # forum.ceviz.net
            # Romanian dates
            param("13 iunie 2013", datetime(2013, 6, 13)),
            param("14 aprilie 2014", datetime(2014, 4, 14)),
            param("18 martie 2012", datetime(2012, 3, 18)),
            param("12-Iun-2013", datetime(2013, 6, 12)),
            # German dates
            param("21. Dezember 2013", datetime(2013, 12, 21)),
            param("19. Februar 2012", datetime(2012, 2, 19)),
            param("26. Juli 2014", datetime(2014, 7, 26)),
            param("1. Sept 2000", datetime(2000, 9, 1)),
            param("18.10.14 um 22:56 Uhr", datetime(2014, 10, 18, 22, 56)),
            param("12-Mär-2014", datetime(2014, 3, 12)),
            param("Mi 13:14", datetime(2012, 11, 7, 13, 14)),
            param("23. März 18.37 Uhr", datetime(2012, 3, 23, 18, 37)),
            param("5. Mai 2020 n. Chr.", datetime(2020, 5, 5)),
            param("5. Mai 2020 n.Chr.", datetime(2020, 5, 5)),
            # Czech dates
            param("pon 16. čer 2014 10:07:43", datetime(2014, 6, 16, 10, 7, 43)),
            param("13 Srpen, 2014", datetime(2014, 8, 13)),
            param("čtv 14. lis 2013 12:38:43", datetime(2013, 11, 14, 12, 38, 43)),
            # Thai dates
            param("ธันวาคม 11, 2014, 08:55:08 PM", datetime(2014, 12, 11, 20, 55, 8)),
            param("22 พฤษภาคม 2012, 22:12", datetime(2012, 5, 22, 22, 12)),
            param("11 กุมภา 2020, 8:13 AM", datetime(2020, 2, 11, 8, 13)),
            param("1 เดือนตุลาคม 2005, 1:00 AM", datetime(2005, 10, 1, 1, 0)),
            param("11 ก.พ. 2020, 1:13 pm", datetime(2020, 2, 11, 13, 13)),
            # Vietnamese dates
            param("Thứ năm", datetime(2012, 11, 8)),  # Thursday
            param("Thứ sáu", datetime(2012, 11, 9)),  # Friday
            param(
                "Tháng Mười Hai 29, 2013, 14:14", datetime(2013, 12, 29, 14, 14)
            ),  # bpsosrcs.wordpress.com
            param("05 Tháng một 2015 - 03:54 AM", datetime(2015, 1, 5, 3, 54)),
            param("15 Tháng năm 2020", datetime(2020, 5, 15)),  # May
            # Belarusian dates
            param("11 траўня", datetime(2012, 5, 11)),
            param("4 мая", datetime(2012, 5, 4)),
            param("Чацвер 06 жніўня 2015", datetime(2015, 8, 6)),
            param(
                "Нд 14 сакавіка 2015 у 7 гадзін 10 хвілін", datetime(2015, 3, 14, 7, 10)
            ),
            param("5 жніўня 2015 года у 13:34", datetime(2015, 8, 5, 13, 34)),
            # Ukrainian dates
            param("2015-кві-12", datetime(2015, 4, 12)),
            param("2020-берез-11", datetime(2020, 3, 11)),
            param("21 чер 2013 3:13", datetime(2013, 6, 21, 3, 13)),
            param("17 верес 2015 6:17", datetime(2015, 9, 17, 6, 17)),
            param("12 лютого 2012, 13:12:23", datetime(2012, 2, 12, 13, 12, 23)),
            param("10 листоп 2017, 10:00:00", datetime(2017, 11, 10, 10, 00, 00)),
            param("вів о 14:04", datetime(2012, 11, 13, 14, 4)),
            # Tagalog dates
            param("12 Hulyo 2003 13:01", datetime(2003, 7, 12, 13, 1)),
            param("1978, 1 Peb, 7:05 PM", datetime(1978, 2, 1, 19, 5)),
            param("2 hun", datetime(2012, 6, 2)),
            param("Lin 16:16", datetime(2012, 11, 11, 16, 16)),
            # Japanese dates
            param("2016年3月20日(日) 21時40分", datetime(2016, 3, 20, 21, 40)),
            param("2016年3月20日 21時40分", datetime(2016, 3, 20, 21, 40)),
            param("2016 年 3 月 20 日 21 時 40 分", datetime(2016, 3, 20, 21, 40)),
            # Numeric dates
            param("06-17-2014", datetime(2014, 6, 17)),
            param("13/03/2014", datetime(2014, 3, 13)),
            param("11. 12. 2014, 08:45:39", datetime(2014, 11, 12, 8, 45, 39)),
            # Miscellaneous dates
            param("1 Ni 2015", datetime(2015, 4, 1, 0, 0)),
            param("1 Mar 2015", datetime(2015, 3, 1, 0, 0)),
            param("1 сер 2015", datetime(2015, 8, 1, 0, 0)),
            # Chinese dates
            param("2015年04月08日10:05", datetime(2015, 4, 8, 10, 5)),
            param("2012年12月20日10:35", datetime(2012, 12, 20, 10, 35)),
            param("2016年06月30日09时30分", datetime(2016, 6, 30, 9, 30)),
            param("2016年6月2911:30", datetime(2016, 6, 29, 11, 30)),
            param("2016年6月29", datetime(2016, 6, 29, 0, 0)),
            param("2016年 2月 5日", datetime(2016, 2, 5, 0, 0)),
            param("2019 年 10 月 30 日", datetime(2019, 10, 30, 0, 0)),
            param("2016 年 6 月 30 日 9 时 30 分", datetime(2016, 6, 30, 9, 30)),
            param("2016年9月14日晚8:00", datetime(2016, 9, 14, 20, 0)),
            param("2020/10/9 下午 02:26:26", datetime(2020, 10, 9, 14, 26, 26)),
            param("2020/10/9 上午 02:26:26", datetime(2020, 10, 9, 2, 26, 26)),
            # Korean dates
            param("2020/10/9 오후 2:26", datetime(2020, 10, 9, 14, 26)),
            param("2023년 2월 10일 오전 3시 30분", datetime(2023, 2, 10, 3, 30)),
            param("2000년 1월 1일 19:30", datetime(2000, 1, 1, 19, 30)),
            param("12월 31일", datetime(2012, 12, 31)),
            param("2023. 3. 18 오후 10:58", datetime(2023, 3, 18, 22, 58)),
            param("2013년 08월 14일", datetime(2013, 8, 14)),
            param("2013.08.14 23시 54분", datetime(2013, 8, 14, 23, 54)),
            param("2023년02월10일 오후3시30분", datetime(2023, 2, 10, 15, 30)),
            # Bulgarian
            param("25 ян 2016", datetime(2016, 1, 25, 0, 0)),
            param("23 декември 2013 15:10:01", datetime(2013, 12, 23, 15, 10, 1)),
            # Bangla dates
            param("[সেপ্টেম্বর] 04, 2014.", datetime(2014, 9, 4)),
            param("মঙ্গলবার জুলাই 22, 2014", datetime(2014, 7, 22)),
            param("শুক্রবার", datetime(2012, 11, 9)),
            param("শুক্র, 12 ডিসেম্বর 2014 10:55:50", datetime(2014, 12, 12, 10, 55, 50)),
            param("1লা জানুয়ারী 2015", datetime(2015, 1, 1)),
            param("25শে মার্চ 1971", datetime(1971, 3, 25)),
            param("8ই মে 2002", datetime(2002, 5, 8)),
            param("10:06am ডিসেম্বর 11, 2014", datetime(2014, 12, 11, 10, 6)),
            param("19 ফেব্রুয়ারী 2013 সাল 09:10", datetime(2013, 2, 19, 9, 10)),
            # Hindi dates
            param("11 जुलाई 1994, 11:12", datetime(1994, 7, 11, 11, 12)),
            param("१७ अक्टूबर २०१८", datetime(2018, 10, 17, 0, 0)),
            param("12 जनवरी  1997 11:08 अपराह्न", datetime(1997, 1, 12, 23, 8)),
            # Georgian dates
            param("2011 წლის 17 მარტი, ოთხშაბათი", datetime(2011, 3, 17, 0, 0)),
            param("2015 წ. 12 ივნ, 15:34", datetime(2015, 6, 12, 15, 34)),
            # Finnish dates
            param("5.7.2018 5.45 ip.", datetime(2018, 7, 5, 17, 45)),
            param("5 .7 .2018 5.45 ip.", datetime(2018, 7, 5, 17, 45)),
            param("28 maalis klo 9:37", datetime(2012, 3, 28, 9, 37)),
            param("28 maalis 9:37", datetime(2012, 3, 28, 9, 37)),
            param("15 tammi klo 14:30", datetime(2012, 1, 15, 14, 30)),
            param("5 kesä klo 18:00", datetime(2012, 6, 5, 18, 0)),
            param("12.5.2020 klo 16:45", datetime(2020, 5, 12, 16, 45)),
            # Croatian dates
            param("06. travnja 2021.", datetime(2021, 4, 6, 0, 0)),
            param("13. svibanj 2022.", datetime(2022, 5, 13, 0, 0)),
            param("24.03.2019. u 22:22", datetime(2019, 3, 24, 22, 22)),
            param("20. studenoga 2010. @ 07:28", datetime(2010, 11, 20, 7, 28)),
            param("13. studenog 1989.", datetime(1989, 11, 13, 0, 0)),
            param("29.01.2008. 00:00", datetime(2008, 1, 29, 0, 0)),
            param("27. 05. 2022. u 14:34", datetime(2022, 5, 27, 14, 34)),
            param("28. u studenom 2017.", datetime(2017, 11, 28, 0, 0)),
            param("13. veljače 1999. u podne", datetime(1999, 2, 13, 12, 0)),
            param("27. siječnja 1994. u ponoć", datetime(1994, 1, 27, 0, 0)),
            # Day ranges
            param("June 12-14, 2021", datetime(2021, 6, 12, 0, 0)),
            param("Jun 12–14 2021", datetime(2021, 6, 12, 0, 0)),
            param("12-14 June 2021", datetime(2021, 6, 12, 0, 0)),
            param("12.-14. Juni 2021", datetime(2021, 6, 12, 0, 0)),
            param("12.-14.06.2021", datetime(2021, 6, 12, 0, 0)),
            param("12-14 июня 2021", datetime(2021, 6, 12, 0, 0)),
            param("12-12 июня 2021", datetime(2021, 6, 12, 0, 0)),
            param("5-5 juin 2021", datetime(2021, 6, 5, 0, 0)),
            param("12 - 14 czerwca 2021", datetime(2021, 6, 12, 0, 0)),
            # 24-hour times without a colon
            param("Jul 20, 2019, 1313", datetime(2019, 7, 20, 13, 13)),
            param("2019-07-20 0800", datetime(2019, 7, 20, 8, 0)),
            param("6/4/25 0730", datetime(2025, 6, 4, 7, 30)),
            param("June 16-18, 1815", datetime(1815, 6, 16, 0, 0)),
            param("03/06/2010a", datetime(2010, 6, 3, 0, 0)),
            param("01.02.2011, godz. 08:39", datetime(2011, 2, 1, 8, 39)),
            param("22/09/2010 alle ore 14:31", datetime(2010, 9, 22, 14, 31)),
            param("28/08/2012 20:43h", datetime(2012, 8, 28, 20, 43)),
        ]
    )
    def test_dates_parsing(self, date_string: str, expected: datetime) -> None:
        self.given_parser(
            settings={"NORMALIZE": False, "RELATIVE_BASE": datetime(2012, 11, 13)}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("hr", "02/10/2016 u 17:20", datetime(2016, 10, 2, 17, 20)),
            param("cs", "23.12.", datetime(2012, 12, 23)),
            param("cs", "23. 12.", datetime(2012, 12, 23)),
            param("cs", "23.12", datetime(2012, 11, 13, 23, 12)),
            param("de", "01.01.", datetime(2012, 1, 1)),
            param("de", "13.01.", datetime(2012, 1, 13)),
            param("de", "um 18.30.", datetime(2012, 11, 13, 18, 30)),
            param("de", "12.06.2020 18.30.", datetime(2020, 6, 12, 18, 30)),
            param("de", "23. März 18.37.", datetime(2012, 3, 23, 18, 37)),
            param("fi", "klo 12.30.", datetime(2012, 11, 13, 12, 30)),
        ]
    )
    def test_dates_parsing_with_language(
        self, language: str, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(
            languages=[language],
            settings={
                "NORMALIZE": False,
                "RELATIVE_BASE": datetime(2012, 11, 13),
            },
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("2016020417:10", datetime(2016, 2, 4, 17, 10)),
        ]
    )
    def test_dates_parsing_no_spaces(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(
            settings={
                "NORMALIZE": False,
                "RELATIVE_BASE": datetime(2012, 11, 13),
                "PARSERS": ["no-spaces-time"],
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected)

    def test_stringified_datetime_should_parse_fine(self) -> None:
        expected_date = datetime(2012, 11, 13, 10, 15, 5, 330256)
        self.given_parser(settings={"RELATIVE_BASE": expected_date})
        date_string = str(self.parser.get_date_data("today")["date_obj"])
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected_date)

    @parameterized.expand(
        [
            # English dates
            param("[Sept] 04, 2014.", datetime(2014, 9, 4)),
            param("Tuesday Jul 22, 2014", datetime(2014, 7, 22)),
            param("10:04am", datetime(2012, 11, 13, 10, 4)),
            param("Friday", datetime(2012, 11, 9)),
            param("November 19, 2014 at noon", datetime(2014, 11, 19, 12, 0)),
            param("December 13, 2014 at midnight", datetime(2014, 12, 13, 0, 0)),
            param("Nov 25 2014 10:17 pm", datetime(2014, 11, 25, 22, 17)),
            param("Wed Aug 05 12:00:00 2015", datetime(2015, 8, 5, 12, 0)),
            param("April 9, 2013 at 6:11 a.m.", datetime(2013, 4, 9, 6, 11)),
            param("Aug. 9, 2012 at 2:57 p.m.", datetime(2012, 8, 9, 14, 57)),
            param("December 10, 2014, 11:02:21 pm", datetime(2014, 12, 10, 23, 2, 21)),
            param("8:25 a.m. Dec. 12, 2014", datetime(2014, 12, 12, 8, 25)),
            param("2:21 p.m., December 11, 2014", datetime(2014, 12, 11, 14, 21)),
            param("Fri, 12 Dec 2014 10:55:50", datetime(2014, 12, 12, 10, 55, 50)),
            param("20 Mar 2013 10h11", datetime(2013, 3, 20, 10, 11)),
            param("10:06am Dec 11, 2014", datetime(2014, 12, 11, 10, 6)),
            param("19 February 2013 year 09:10", datetime(2013, 2, 19, 9, 10)),
            # French dates
            param("11 Mai 2014", datetime(2014, 5, 11)),
            param("dimanche, 11 Mai 2014", datetime(2014, 5, 11)),
            param("22 janvier 2015 à 14h40", datetime(2015, 1, 22, 14, 40)),  # wrong
            param("Dimanche 1er Février à 21:24", datetime(2012, 2, 1, 21, 24)),
            param("vendredi, décembre 5 2014.", datetime(2014, 12, 5, 0, 0)),
            param("le 08 Déc 2014 15:11", datetime(2014, 12, 8, 15, 11)),
            param("Le 11 Décembre 2014 à 09:00", datetime(2014, 12, 11, 9, 0)),
            param("fév 15, 2013", datetime(2013, 2, 15, 0, 0)),
            param("Jeu 15:12", datetime(2012, 11, 8, 15, 12)),
            # Spanish dates
            param("Martes 21 de Octubre de 2014", datetime(2014, 10, 21)),
            param("Miércoles 20 de Noviembre de 2013", datetime(2013, 11, 20)),
            param("12 de junio del 2012", datetime(2012, 6, 12)),
            param("13 Ago, 2014", datetime(2014, 8, 13)),
            param("13 Septiembre, 2014", datetime(2014, 9, 13)),
            param("11 Marzo, 2014", datetime(2014, 3, 11)),
            param("julio 5, 2015 en 1:04 pm", datetime(2015, 7, 5, 13, 4)),
            param("Vi 17:15", datetime(2012, 11, 9, 17, 15)),
            # Dutch dates
            param("11 augustus 2014", datetime(2014, 8, 11)),
            param("14 januari 2014", datetime(2014, 1, 14)),
            param("vr jan 24, 2014 12:49", datetime(2014, 1, 24, 12, 49)),
            # Italian dates
            param("16 giu 2014", datetime(2014, 6, 16)),
            param("26 gennaio 2014", datetime(2014, 1, 26)),
            param("Ven 18:23", datetime(2012, 11, 9, 18, 23)),
            # Portuguese dates
            param(
                "sexta-feira, 10 de junho de 2014 14:52", datetime(2014, 6, 10, 14, 52)
            ),
            param("13 Setembro, 2014", datetime(2014, 9, 13)),
            param("Sab 3:03", datetime(2012, 11, 10, 3, 3)),
            # Russian dates
            param("10 мая", datetime(2012, 5, 10)),  # forum.codenet.ru
            param("26 апреля", datetime(2012, 4, 26)),
            param("20 ноября 2013", datetime(2013, 11, 20)),
            param("28 октября 2014 в 07:54", datetime(2014, 10, 28, 7, 54)),
            param("13 января 2015 г. в 13:34", datetime(2015, 1, 13, 13, 34)),
            param("09 августа 2012", datetime(2012, 8, 9, 0, 0)),
            param("Авг 26, 2015 15:12", datetime(2015, 8, 26, 15, 12)),
            param("2 Декабрь 95 11:15", datetime(1995, 12, 2, 11, 15)),
            param("13 янв. 2005 19:13", datetime(2005, 1, 13, 19, 13)),
            param("13 авг. 2005 19:13", datetime(2005, 8, 13, 19, 13)),
            param("13 авг. 2005г. 19:13", datetime(2005, 8, 13, 19, 13)),
            param("13 авг. 2005 г. 19:13", datetime(2005, 8, 13, 19, 13)),
            # Turkish dates
            param("11 Ağustos, 2014", datetime(2014, 8, 11)),
            param(
                "08.Haziran.2014, 11:07", datetime(2014, 6, 8, 11, 7)
            ),  # forum.andronova.net
            param("17.Şubat.2014, 17:51", datetime(2014, 2, 17, 17, 51)),
            param(
                "14-Aralık-2012, 20:56", datetime(2012, 12, 14, 20, 56)
            ),  # forum.ceviz.net
            # Romanian dates
            param("13 iunie 2013", datetime(2013, 6, 13)),
            param("14 aprilie 2014", datetime(2014, 4, 14)),
            param("18 martie 2012", datetime(2012, 3, 18)),
            param("S 14:14", datetime(2012, 11, 10, 14, 14)),
            param("12-Iun-2013", datetime(2013, 6, 12)),
            # German dates
            param("21. Dezember 2013", datetime(2013, 12, 21)),
            param("19. Februar 2012", datetime(2012, 2, 19)),
            param("26. Juli 2014", datetime(2014, 7, 26)),
            param("18.10.14 um 22:56 Uhr", datetime(2014, 10, 18, 22, 56)),
            param("12-Mär-2014", datetime(2014, 3, 12)),
            param("Mi 13:14", datetime(2012, 11, 7, 13, 14)),
            # Czech dates
            param("pon 16. čer 2014 10:07:43", datetime(2014, 6, 16, 10, 7, 43)),
            param("13 Srpen, 2014", datetime(2014, 8, 13)),
            param("čtv 14. lis 2013 12:38:43", datetime(2013, 11, 14, 12, 38, 43)),
            param("14Unr'21", datetime(2021, 2, 14)),
            param("02Bre'21", datetime(2021, 3, 2)),
            # Thai dates
            param("ธันวาคม 11, 2014, 08:55:08 PM", datetime(2014, 12, 11, 20, 55, 8)),
            param("22 พฤษภาคม 2012, 22:12", datetime(2012, 5, 22, 22, 12)),
            param("11 กุมภา 2020, 8:13 AM", datetime(2020, 2, 11, 8, 13)),
            param("1 เดือนตุลาคม 2005, 1:00 AM", datetime(2005, 10, 1, 1, 0)),
            param("11 ก.พ. 2020, 1:13 pm", datetime(2020, 2, 11, 13, 13)),
            # Vietnamese dates
            param("Thứ năm", datetime(2012, 11, 8)),  # Thursday
            param("Thứ sáu", datetime(2012, 11, 9)),  # Friday
            param(
                "Tháng Mười Hai 29, 2013, 14:14", datetime(2013, 12, 29, 14, 14)
            ),  # bpsosrcs.wordpress.com
            param("05 Tháng một 2015 - 03:54 AM", datetime(2015, 1, 5, 3, 54)),
            param("15 Tháng năm 2020", datetime(2020, 5, 15)),  # May
            # Belarusian dates
            param("11 траўня", datetime(2012, 5, 11)),
            param("4 мая", datetime(2012, 5, 4)),
            param("Чацвер 06 жніўня 2015", datetime(2015, 8, 6)),
            param(
                "Нд 14 сакавіка 2015 у 7 гадзін 10 хвілін", datetime(2015, 3, 14, 7, 10)
            ),
            param("5 жніўня 2015 года у 13:34", datetime(2015, 8, 5, 13, 34)),
            # Ukrainian dates
            param("2015-кві-12", datetime(2015, 4, 12)),
            param("2020-берез-11", datetime(2020, 3, 11)),
            param("21 чер 2013 3:13", datetime(2013, 6, 21, 3, 13)),
            param("17 верес 2015 6:17", datetime(2015, 9, 17, 6, 17)),
            param("12 лютого 2012, 13:12:23", datetime(2012, 2, 12, 13, 12, 23)),
            param("10 листоп 2017, 10:00:00", datetime(2017, 11, 10, 10, 00, 00)),
            param("вів о 14:04", datetime(2012, 11, 13, 14, 4)),
            # Filipino dates
            param("12 Hulyo 2003 13:01", datetime(2003, 7, 12, 13, 1)),
            param("1978, 1 Peb, 7:05 PM", datetime(1978, 2, 1, 19, 5)),
            param("2 hun", datetime(2012, 6, 2)),
            param("Lin 16:16", datetime(2012, 11, 11, 16, 16)),
            # Japanese dates
            param("2016年3月20日(日) 21時40分", datetime(2016, 3, 20, 21, 40)),
            param("2016年3月20日 21時40分", datetime(2016, 3, 20, 21, 40)),
            # Bangla dates
            param("[সেপ্টেম্বর] 04, 2014.", datetime(2014, 9, 4)),
            param("মঙ্গলবার জুলাই 22, 2014", datetime(2014, 7, 22)),
            param("শুক্রবার", datetime(2012, 11, 9)),
            param("শুক্র, 12 ডিসেম্বর 2014 10:55:50", datetime(2014, 12, 12, 10, 55, 50)),
            param("1লা জানুয়ারী 2015", datetime(2015, 1, 1)),
            param("25শে মার্চ 1971", datetime(1971, 3, 25)),
            param("8ই মে 2002", datetime(2002, 5, 8)),
            param("10:06am ডিসেম্বর 11, 2014", datetime(2014, 12, 11, 10, 6)),
            param("19 ফেব্রুয়ারী 2013 সাল 09:10", datetime(2013, 2, 19, 9, 10)),
            # Numeric dates
            param("06-17-2014", datetime(2014, 6, 17)),
            param("13/03/2014", datetime(2014, 3, 13)),
            param("11. 12. 2014, 08:45:39", datetime(2014, 11, 12, 8, 45, 39)),
            # Miscellaneous dates
            param("1 Ni 2015", datetime(2015, 4, 1, 0, 0)),
            param("1 Mar 2015", datetime(2015, 3, 1, 0, 0)),
            param("1 сер 2015", datetime(2015, 8, 1, 0, 0)),
            # Bulgarian
            param("24 ян 2015г.", datetime(2015, 1, 24, 0, 0)),
            # Hindi dates
            param("बुधवार 24 मई 1997 12:09", datetime(1997, 5, 24, 12, 9)),
            param("28 दिसम्बर 2000 , 01:09:08", datetime(2000, 12, 28, 1, 9, 8)),
            param("१६ दिसम्बर १९७१", datetime(1971, 12, 16, 0, 0)),
            param("सन् 1989 11 फ़रवरी 09:43", datetime(1989, 2, 11, 9, 43)),
        ]
    )
    def test_dates_parsing_with_normalization(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={"NORMALIZE": True, "RELATIVE_BASE": datetime(2012, 11, 13)}
        )
        self.when_date_is_parsed(normalize_unicode(date_string))
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("Sep 03 2014 | 4:32 pm EDT", datetime(2014, 9, 3, 20, 32)),
            param("17th October, 2034 @ 01:08 am PDT", datetime(2034, 10, 17, 8, 8)),
            param("15 May 2004 23:24 EDT", datetime(2004, 5, 16, 3, 24)),
            param("08/17/14 17:00 (PDT)", datetime(2014, 8, 18, 0, 0)),
            param("5 May 2020 10:00 CET", datetime(2020, 5, 5, 9, 0)),
        ]
    )
    def test_parsing_with_time_zones_and_converting_to_UTC(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(settings={"TO_TIMEZONE": "UTC"})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_timezone_parsed_is("UTC")
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("Sep 03 2014 | 4:32 pm EDT", "EDT", datetime(2014, 9, 3, 16, 32)),
            param(
                "17th October, 2034 @ 01:08 am PDT", "PDT", datetime(2034, 10, 17, 1, 8)
            ),
            param("15 May 2004 23:24 EDT", "EDT", datetime(2004, 5, 15, 23, 24)),
            param("08/17/14 17:00 (PDT)", "PDT", datetime(2014, 8, 17, 17, 0)),
            param("15 May 2004 16:10 -0400", "-04:00", datetime(2004, 5, 15, 16, 10)),
            param("1999-12-31 19:00:00 -0500", "-05:00", datetime(1999, 12, 31, 19, 0)),
            param("1999-12-31 19:00:00 +0500", "+05:00", datetime(1999, 12, 31, 19, 0)),
            param(
                "Fri, 09 Sep 2005 13:51:39 -0700",
                "-07:00",
                datetime(2005, 9, 9, 13, 51, 39),
            ),
            param(
                "Fri, 09 Sep 2005 13:51:39 +0000",
                "+00:00",
                datetime(2005, 9, 9, 13, 51, 39),
            ),
            param(
                "Mon, 25 Jun 2018 10:37:47 +0530 ",
                "+05:30",
                datetime(2018, 6, 25, 10, 37, 47),
            ),  # Trailing space
        ]
    )
    def test_dateparser_should_return_tzaware_date_when_tz_info_present_in_date_string(
        self, date_string: str, timezone_str: str, expected: datetime
    ) -> None:
        self.given_parser()
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_timezone_parsed_is(timezone_str)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("15 May 2004 16:10 -0400", "UTC", datetime(2004, 5, 15, 20, 10)),
            param("1999-12-31 19:00:00 -0500", "UTC", datetime(2000, 1, 1, 0, 0)),
            param("1999-12-31 19:00:00 +0500", "UTC", datetime(1999, 12, 31, 14, 0)),
            param(
                "Fri, 09 Sep 2005 13:51:39 -0700",
                "GMT",
                datetime(2005, 9, 9, 20, 51, 39),
            ),
            param(
                "Fri, 09 Sep 2005 13:51:39 +0000",
                "GMT",
                datetime(2005, 9, 9, 13, 51, 39),
            ),
        ]
    )
    def test_dateparser_should_return_date_in_setting_timezone_if_timezone_info_present_in_datestring_and_in_settings(
        self, date_string: str, setting_timezone: str, expected: datetime
    ) -> None:
        self.given_parser(settings={"TIMEZONE": setting_timezone})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_timezone_parsed_is(setting_timezone)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("15 May 2004 16:10 -0400", datetime(2004, 5, 15, 20, 10)),
            param("1999-12-31 19:00:00 -0500", datetime(2000, 1, 1, 0, 0)),
            param("1999-12-31 19:00:00 +0500", datetime(1999, 12, 31, 14, 0)),
            param("Fri, 09 Sep 2005 13:51:39 -0700", datetime(2005, 9, 9, 20, 51, 39)),
            param("Fri, 09 Sep 2005 13:51:39 +0000", datetime(2005, 9, 9, 13, 51, 39)),
            param(
                "Fri Sep 23 2016 10:34:51 GMT+0800 (CST)",
                datetime(2016, 9, 23, 2, 34, 51),
            ),
            param("2021/06/05 19:36:22 -5:00", datetime(2021, 6, 6, 0, 36, 22)),
            param("2021-01-15T10:30:00.000+13:45", datetime(2021, 1, 14, 20, 45)),
            param("Thu, 19 Jan 2023 10:45:00 +03", datetime(2023, 1, 19, 7, 45)),
            param("19 Jan 2023 10:45:00 -04", datetime(2023, 1, 19, 14, 45)),
            # RFC 2822 email dates carry a numeric offset plus a redundant,
            # equivalent timezone abbreviation in parentheses.
            param(
                "Thu, 30 May 2024 10:13:10 -0500 (CDT)",
                datetime(2024, 5, 30, 15, 13, 10),
            ),
            param(
                "30 May 2024 10:13:10 -0500 CDT",
                datetime(2024, 5, 30, 15, 13, 10),
            ),
            param(
                "Thu, 30 May 2024 10:13:10 -0500 CDT (CDT)",
                datetime(2024, 5, 30, 15, 13, 10),
            ),
            param(
                "Mon, 15 Jan 2024 09:30:00 +0000 (UTC)",
                datetime(2024, 1, 15, 9, 30, 0),
            ),
            param("2019-09-28WIB19:17:34+07:00", datetime(2019, 9, 28, 12, 17, 34)),
            # Twitter-style date format, with the offset before the trailing
            # year instead of at the end of the string, see GH-375.
            param(
                "Fri Jan 26 16:32:21 +0000 2018",
                datetime(2018, 1, 26, 16, 32, 21),
            ),
        ]
    )
    def test_parsing_with_utc_offsets(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(settings={"TO_TIMEZONE": "utc"})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")
        self.then_timezone_parsed_is("UTC")
        self.then_date_obj_exactly_is(expected)

    def test_empty_dates_string_is_not_parsed(self) -> None:
        self.when_date_is_parsed_by_date_parser("")
        self.then_error_was_raised(ValueError, ["Empty string"])

    def test_string_without_tokens_is_not_parsed(self) -> None:
        # Only the braces are left once they are stripped.
        self.when_date_is_parsed_by_date_parser("()")
        self.then_error_was_raised(ValueError, ["Nothing to parse"])

    @parameterized.expand(
        [
            param("invalid date string", "Unable to parse: invalid"),
            param("Aug 7, 2014Aug 7, 2014", "Unable to parse: Aug"),
            param("24h ago", "Unable to parse: h"),
            param(
                "2015-03-17t16:37:51+00:002015-03-17t15:24:37+00:00",
                "Unable to parse: 00:002015",
            ),
            param(
                "8 enero 2013 martes 7:03 AM EST 8 enero 2013 martes 7:03 AM EST",
                "Unable to parse: 8",
            ),
            param("12/09/18567", "Unable to parse: 18567"),
            param("year", "Nothing to parse"),
            param("hour minute", "Nothing to parse"),
            param("t", "Nothing to parse"),
            param("5 06 Mar 2009", "Unable to parse: march"),
            param("Mar 5 06 2009", "Too many numbers in date string"),
            param("Sep 25, 2026 2014", "Too many numbers in date string"),
        ]
    )
    def test_dates_not_parsed(self, date_string: str, message: str) -> None:
        self.when_date_is_parsed_by_date_parser(date_string)
        self.then_error_was_raised(ValueError, message)

    @parameterized.expand([param("2 day of May"), param("the 32 day of May")])
    def test_number_of_days_before_a_month_is_not_parsed(
        self, date_string: str
    ) -> None:
        self.assertIsNone(parse(date_string, languages=["en"]))

    @parameterized.expand(
        [
            param("5 May 2020 BC"),
            param("5 May 2020 BCE"),
            param("5. Mai 2020 v. Chr."),
            param("5 mai 2020 av. J.-C."),
            param("5 maggio 2020 a.C."),
            param("5 de mayo de 2020 a.C."),
        ]
    )
    def test_bc_dates_are_not_parsed(self, date_string: str) -> None:
        self.assertIsNone(parse(date_string))

    @parameterized.expand(
        [
            param("5 CE"),
            param("5 May 79 CE"),
            param("5. Mai 79 n. Chr."),
            param("5 mai 79 apr. J.-C."),
            param("5 maggio 79 d.C."),
            param("5 de mayo de 79 d.C."),
        ]
    )
    def test_short_years_with_an_era_marker_are_not_parsed(
        self, date_string: str
    ) -> None:
        # "79 CE" is the year 79, not 1979.
        self.assertIsNone(parse(date_string))

    @parameterized.expand(
        [
            param("10 December", datetime(2014, 12, 10)),
            param("March", datetime(2014, 3, 15)),
            param("Friday", datetime(2015, 2, 13)),
            param("Monday", datetime(2015, 2, 9)),
            param("Mon", datetime(2015, 2, 9)),
            param("Sunday", datetime(2015, 2, 8)),  # current day
            param("10:00PM", datetime(2015, 2, 14, 22, 0)),
            param("16:10", datetime(2015, 2, 14, 16, 10)),
            param("14:05", datetime(2015, 2, 15, 14, 5)),
            param("15 february 15:00", datetime(2015, 2, 15, 15, 0)),
            param("3/3/50", datetime(1950, 3, 3)),
            param("3/3/94", datetime(1994, 3, 3)),
        ]
    )
    def test_preferably_past_dates(self, date_string: str, expected: datetime) -> None:
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "past",
                "RELATIVE_BASE": datetime(2015, 2, 15, 15, 30),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    def test_aware_relative_base_in_local_timezone(self) -> None:
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "past",
                "RELATIVE_BASE": datetime(2021, 10, 19, 18, 0, tzinfo=UTC),
            }
        )
        with patch(
            "dateparser.parser._get_localzone",
            return_value=ZoneInfo("America/Los_Angeles"),
        ):
            self.when_date_is_parsed("4pm")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(datetime(2021, 10, 18, 16, 0))

    @parameterized.expand([param("past"), param("future")])
    def test_two_digit_year_on_the_relative_base_day(self, prefer: str) -> None:
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": prefer,
                "RELATIVE_BASE": datetime(2021, 4, 1, 14),
            }
        )
        self.when_date_is_parsed("16:16 04/01/21")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(datetime(2021, 4, 1, 16, 16))

    @parameterized.expand(
        [
            param("1am", "past", datetime(2021, 4, 1, 0, 30), datetime(2021, 3, 31, 1)),
            param(
                "11pm",
                "future",
                datetime(2021, 3, 31, 23, 30),
                datetime(2021, 4, 1, 23),
            ),
        ]
    )
    def test_time_shifted_into_another_month(
        self, date_string: str, prefer: str, base: datetime, expected: datetime
    ) -> None:
        self.given_parser(settings={"PREFER_DATES_FROM": prefer, "RELATIVE_BASE": base})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(
                "10:30",
                datetime(1, 1, 1, tzinfo=UTC),
                {"TIMEZONE": "America/New_York"},
                datetime(1, 1, 1, 10, 30),
            ),
            param(
                "10:30 JST",
                datetime(9999, 12, 31, 23, 59, tzinfo=UTC),
                {},
                datetime(9999, 12, 31, 10, 30),
            ),
        ]
    )
    def test_relative_base_at_the_edge_of_the_year_range(
        self,
        date_string: str,
        base: datetime,
        settings: dict[str, Any],
        expected: datetime,
    ) -> None:
        self.given_parser(
            settings={
                "RELATIVE_BASE": base,
                "RETURN_AS_TIMEZONE_AWARE": False,
                **settings,
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("10 December", datetime(2015, 12, 10)),
            param("March", datetime(2015, 3, 15)),
            param("Friday", datetime(2015, 2, 20)),
            param("Sunday", datetime(2015, 2, 22)),  # current day
            param("Monday", datetime(2015, 2, 16)),
            param("10:00PM", datetime(2015, 2, 15, 22, 0)),
            param("16:10", datetime(2015, 2, 15, 16, 10)),
            param("14:05", datetime(2015, 2, 16, 14, 5)),
            param("3/3/50", datetime(2050, 3, 3)),
            param("3/3/94", datetime(2094, 3, 3)),
        ]
    )
    def test_preferably_future_dates(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": datetime(2015, 2, 15, 15, 30),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("Monday", datetime(2015, 3, 2)),
        ]
    )
    def test_preferably_future_dates_relative_last_week_of_month(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": datetime(2015, 2, 24, 15, 30),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("10 December", datetime(2015, 12, 10)),
            param("March", datetime(2015, 3, 15)),
            param("Friday", datetime(2015, 2, 13)),
            param("Sunday", datetime(2015, 2, 15)),  # current weekday
            param("10:00PM", datetime(2015, 2, 15, 22, 00)),
            param("16:10", datetime(2015, 2, 15, 16, 10)),
            param("14:05", datetime(2015, 2, 15, 14, 5)),
        ]
    )
    def test_dates_without_preference(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "current_period",
                "RELATIVE_BASE": datetime(2015, 2, 15, 15, 30),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("29 Feb", datetime(2020, 1, 1), datetime(2016, 2, 29)),
            param("29/02", datetime(2020, 3, 30), datetime(2020, 2, 29)),
            param("02/29", datetime(1702, 1, 1), datetime(1696, 2, 29)),
        ]
    )
    def test_preferably_past_dates_leap_year(
        self, date_string: str, relative_base: datetime, expected: datetime
    ) -> None:
        self.given_parser(
            settings={"PREFER_DATES_FROM": "past", "RELATIVE_BASE": relative_base}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("29 Feb", datetime(2020, 1, 1), datetime(2020, 2, 29)),
            param("29/02", datetime(2020, 3, 30), datetime(2024, 2, 29)),
            param("02/29", datetime(1696, 3, 1), datetime(1704, 2, 29)),
        ]
    )
    def test_preferably_future_dates_leap_year(
        self, date_string: str, relative_base: datetime, expected: datetime
    ) -> None:
        self.given_parser(
            settings={"PREFER_DATES_FROM": "future", "RELATIVE_BASE": relative_base}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("3pm", "past", datetime(2020, 6, 15, 18, 0)),
            param("3pm", "future", datetime(2020, 6, 15, 12, 0)),
        ]
    )
    def test_time_only_with_timezone_aware_relative_base(
        self, date_string: str, prefer_dates_from: str, relative_base: datetime
    ) -> None:
        tz = pytz.timezone("America/Los_Angeles")
        self.given_parser(
            settings={
                "TIMEZONE": "America/Los_Angeles",
                "PREFER_DATES_FROM": prefer_dates_from,
                "RELATIVE_BASE": tz.localize(relative_base),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_period_is("day")

    @parameterized.expand(
        [
            param("29 Feb", datetime(2020, 1, 1), datetime(2020, 2, 29)),
            param("29/02", datetime(2020, 3, 30), datetime(2020, 2, 29)),
            param("29 Feb", datetime(1702, 3, 1), datetime(1704, 2, 29)),
            param("02/29", datetime(1699, 3, 1), datetime(1696, 2, 29)),
        ]
    )
    def test_dates_without_preference_leap_year(
        self, date_string: str, relative_base: datetime, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": "current_period",
                "RELATIVE_BASE": relative_base,
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(
                "February 2015",
                today=datetime(2015, 1, 31),
                expected=datetime(2015, 2, 28),
            ),
            param(
                "February 2012",
                today=datetime(2015, 1, 31),
                expected=datetime(2012, 2, 29),
            ),
            param(
                "March 2015",
                today=datetime(2015, 1, 25),
                expected=datetime(2015, 3, 25),
            ),
            param(
                "April 2015",
                today=datetime(2015, 1, 31),
                expected=datetime(2015, 4, 30),
            ),
            param(
                "April 2015",
                today=datetime(2015, 2, 28),
                expected=datetime(2015, 4, 28),
            ),
            param(
                "December 2014",
                today=datetime(2015, 2, 15),
                expected=datetime(2014, 12, 15),
            ),
        ]
    )
    def test_dates_with_day_missing_preferring_current_day_of_month(
        self,
        date_string: str,
        today: datetime | None = None,
        expected: datetime | None = None,
    ) -> None:
        self.given_parser(
            settings={"PREFER_DAY_OF_MONTH": "current", "RELATIVE_BASE": today}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(
                "February 2015",
                today=datetime(2015, 1, 1),
                expected=datetime(2015, 2, 28),
            ),
            param(
                "February 2012",
                today=datetime(2015, 1, 1),
                expected=datetime(2012, 2, 29),
            ),
            param(
                "March 2015",
                today=datetime(2015, 1, 25),
                expected=datetime(2015, 3, 31),
            ),
            param(
                "April 2015",
                today=datetime(2015, 1, 15),
                expected=datetime(2015, 4, 30),
            ),
            param(
                "April 2015",
                today=datetime(2015, 2, 28),
                expected=datetime(2015, 4, 30),
            ),
            param(
                "December 2014",
                today=datetime(2015, 2, 15),
                expected=datetime(2014, 12, 31),
            ),
        ]
    )
    def test_dates_with_day_missing_preferring_last_day_of_month(
        self,
        date_string: str,
        today: datetime | None = None,
        expected: datetime | None = None,
    ) -> None:
        self.given_parser(
            settings={"PREFER_DAY_OF_MONTH": "last", "RELATIVE_BASE": today}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(
                "February 2015",
                today=datetime(2015, 1, 8),
                expected=datetime(2015, 2, 1),
            ),
            param(
                "February 2012",
                today=datetime(2015, 1, 7),
                expected=datetime(2012, 2, 1),
            ),
            param(
                "March 2015", today=datetime(2015, 1, 25), expected=datetime(2015, 3, 1)
            ),
            param(
                "April 2015", today=datetime(2015, 1, 15), expected=datetime(2015, 4, 1)
            ),
            param(
                "April 2015", today=datetime(2015, 2, 28), expected=datetime(2015, 4, 1)
            ),
            param(
                "December 2014",
                today=datetime(2015, 2, 15),
                expected=datetime(2014, 12, 1),
            ),
        ]
    )
    def test_dates_with_day_missing_preferring_first_day_of_month(
        self,
        date_string: str,
        today: datetime | None = None,
        expected: datetime | None = None,
    ) -> None:
        self.given_parser(
            settings={"PREFER_DAY_OF_MONTH": "first", "RELATIVE_BASE": today}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(prefer_day_of_month="current"),
            param(prefer_day_of_month="last"),
            param(prefer_day_of_month="first"),
        ]
    )
    def test_that_day_preference_does_not_affect_dates_with_explicit_day(
        self, prefer_day_of_month: str | None = None
    ) -> None:
        self.given_parser(
            settings={
                "PREFER_DAY_OF_MONTH": prefer_day_of_month,
                "RELATIVE_BASE": datetime(2015, 2, 12),
            }
        )
        self.when_date_is_parsed("24 April 2012")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(datetime(2012, 4, 24))

    @parameterized.expand(
        [
            param("past", "first", datetime(2025, 4, 1)),
            param("past", "current", datetime(2025, 4, 4)),
            param("past", "last", datetime(2024, 4, 30)),
            param("future", "first", datetime(2026, 4, 1)),
            param("future", "current", datetime(2026, 4, 4)),
            param("future", "last", datetime(2025, 4, 30)),
        ]
    )
    def test_day_preference_decides_if_current_month_is_past_or_future(
        self, prefer_dates_from: str, prefer_day_of_month: str, expected: datetime
    ) -> None:
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": prefer_dates_from,
                "PREFER_DAY_OF_MONTH": prefer_day_of_month,
                "RELATIVE_BASE": datetime(2025, 4, 4, 12),
            }
        )
        self.when_date_is_parsed("April")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("past", datetime(2024, 2, 1), datetime(2023, 2, 28)),
            param("future", datetime(2024, 3, 1), datetime(2025, 2, 28)),
        ]
    )
    def test_last_day_of_february_moved_to_another_year(
        self, prefer_dates_from: str, today: datetime, expected: datetime
    ) -> None:
        self.given_parser(
            settings={
                "PREFER_DATES_FROM": prefer_dates_from,
                "PREFER_DAY_OF_MONTH": "last",
                "RELATIVE_BASE": today,
            }
        )
        self.when_date_is_parsed("February")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("2021-04-29T06+02:00", datetime(2021, 4, 29, 6), 120),
            param("2021-04-29T06-03:30", datetime(2021, 4, 29, 6), -210),
            param("2021-04-29T00Z", datetime(2021, 4, 29), 0),
            param("2021-04-29T23+0530", datetime(2021, 4, 29, 23), 330),
            param("2021-04-29T06", datetime(2021, 4, 29, 6), None),
            param("2021-04-29T06Z", datetime(2021, 4, 29, 6), 0),
            param("2021-04-29T06+00:00", datetime(2021, 4, 29, 6), 0),
        ]
    )
    def test_iso_hour_precision(
        self, date_string: str, expected: datetime, offset_minutes: int | None
    ) -> None:
        if offset_minutes is not None:
            expected = expected.replace(
                tzinfo=timezone(timedelta(minutes=offset_minutes))
            )
        assert parse(date_string, languages=["en"]) == expected

    @parameterized.expand(
        [
            param({}, datetime(2021, 4, 29, 6, tzinfo=timezone(timedelta(hours=2)))),
            param({"TO_TIMEZONE": "UTC"}, datetime(2021, 4, 29, 4, tzinfo=UTC)),
            param({"RETURN_AS_TIMEZONE_AWARE": False}, datetime(2021, 4, 29, 6)),
        ]
    )
    def test_iso_hour_precision_uses_timezone_settings(
        self, parser_settings: dict[str, Any], expected: datetime
    ) -> None:
        for languages in [None, ["en"], ["fr"]]:
            with self.subTest(languages=languages):
                assert (
                    parse(
                        "2021-04-29T06+02:00",
                        languages=languages,
                        settings=parser_settings,
                    )
                    == expected
                )

    def test_date_is_parsed_when_skip_tokens_are_supplied(self) -> None:
        self.given_parser(
            settings={"SKIP_TOKENS": ["de"], "RELATIVE_BASE": datetime(2015, 2, 12)}
        )
        self.when_date_is_parsed("24 April 2012 de")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(datetime(2012, 4, 24))

    @parameterized.expand(
        [
            param("29 February 2015", "day must be in 1..28"),
            param("32 January 2015", "day must be in 1..31"),
            param("31 April 2015", "day must be in 1..30"),
            param("31 June 2015", "day must be in 1..30"),
            param("31 September 2015", "day must be in 1..30"),
        ]
    )
    def test_error_should_be_raised_for_invalid_dates_with_too_large_day_number(
        self, date_string: str, message: str
    ) -> None:
        self.when_date_is_parsed_by_date_parser(date_string)
        self.then_error_was_raised(
            ValueError, ["day is out of range for month", "must be in range", message]
        )

    @parameterized.expand(
        [
            param(
                "2015-05-02T10:20:19+0000",
                languages=["fr"],
                expected=datetime(2015, 5, 2, 10, 20, 19),
            ),
            param(
                "2015-05-02T10:20:19+0000",
                languages=["en"],
                expected=datetime(2015, 5, 2, 10, 20, 19),
            ),
            param(
                "2021-04-29T06:38:49,946902974+02:00",
                languages=["fr"],
                expected=datetime(2021, 4, 29, 6, 38, 49, 946902),
            ),
        ]
    )
    def test_iso_datestamp_format_should_always_parse(
        self, date_string: str, languages: list[str], expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            languages=languages, settings={"PREFER_LOCALE_DATE_ORDER": False}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.result["date_obj"] = self.result["date_obj"].replace(tzinfo=None)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("2017-06-22", languages=["it"], expected=datetime(2017, 6, 22)),
            param("2017-06-10", languages=["it"], expected=datetime(2017, 6, 10)),
            param("2017-06-22", languages=["fr"], expected=datetime(2017, 6, 22)),
            param("20170622", languages=None, expected=datetime(2017, 6, 22)),
            param("20170610", languages=["fr"], expected=datetime(2017, 6, 10)),
            param(
                "2015-05-02T10:20:19+0000",
                languages=["fr"],
                expected=datetime(2015, 5, 2, 10, 20, 19),
            ),
        ]
    )
    def test_iso_datestamp_format_should_parse_with_locale_date_order(
        self, date_string: str, languages: list[str], expected: datetime
    ) -> None:
        # Regression test for #360: dates starting with a four-digit year
        # (e.g. ISO 8601 dates) must parse even when the locale date order
        # is not year-first (Italian and French use DMY), without needing
        # the PREFER_LOCALE_DATE_ORDER=False workaround.
        self.given_local_tz_offset(0)
        self.given_parser(languages=languages)
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.result["date_obj"] = self.result["date_obj"].replace(tzinfo=None)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("2023-11-08", date_order="DMY", expected=datetime(2023, 11, 8)),
            param("1960-12-23", date_order="DMY", expected=datetime(1960, 12, 23)),
            param("2023-11-08", date_order="MDY", expected=datetime(2023, 11, 8)),
            param("2023-11-08", date_order="YDM", expected=datetime(2023, 8, 11)),
        ]
    )
    def test_year_first_date_with_explicit_date_order(
        self, date_string: str, date_order: str, expected: datetime
    ) -> None:
        self.given_parser(languages=["en"], settings={"DATE_ORDER": date_order})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("05/2020", date_order="DMY", expected=datetime(2020, 5, 1)),
            param("5-2020", date_order="YMD", expected=datetime(2020, 5, 1)),
            param(
                "05/2020 10:00", date_order="YDM", expected=datetime(2020, 5, 28, 10)
            ),
        ]
    )
    def test_month_and_year_with_explicit_date_order(
        self, date_string: str, date_order: str, expected: datetime
    ) -> None:
        self.given_parser(
            settings={
                "DATE_ORDER": date_order,
                "PREFER_DAY_OF_MONTH": "first",
                "RELATIVE_BASE": datetime(2020, 9, 28),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("23 2019"),
            param("2019 23"),
            param("23, 2019"),
            param("13/2020", date_order="DMY"),
        ]
    )
    def test_day_and_year_without_month(
        self, date_string: str, date_order: str | None = None
    ) -> None:
        settings = {"DATE_ORDER": date_order} if date_order else {}
        self.given_parser(settings=settings)
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(None)

    def test_day_and_year_with_preferred_month(self) -> None:
        self.given_parser(settings={"PREFER_MONTH_OF_YEAR": "first"})
        self.when_date_is_parsed("23 2019")
        self.then_date_obj_exactly_is(datetime(2019, 1, 23))

    @parameterized.expand(
        [
            # Epoch timestamps.
            param("1484823450", expected=datetime(2017, 1, 19, 10, 57, 30)),
            param("1436745600000", expected=datetime(2015, 7, 13, 0, 0)),
            param("1015673450", expected=datetime(2002, 3, 9, 11, 30, 50)),
            param(
                "2016-09-23T02:54:32.845Z",
                expected=datetime(
                    2016,
                    9,
                    23,
                    2,
                    54,
                    32,
                    845000,
                    tzinfo=StaticTzInfo("Z", timedelta(0)),
                ),
            ),
        ]
    )
    def test_parse_timestamp(self, date_string: str, expected: datetime) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(settings={"TO_TIMEZONE": "UTC"})
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)
        self.then_period_is("day")

    @parameterized.expand(
        [
            param("-1484823450", expected=datetime(1922, 12, 13, 13, 2, 30)),
            param("-1436745600000", expected=datetime(1924, 6, 22, 0, 0)),
            param(
                "-1015673450000001", expected=datetime(1937, 10, 25, 12, 29, 9, 999999)
            ),
        ]
    )
    def test_parse_negative_timestamp(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={"TO_TIMEZONE": "UTC", "PARSERS": ["negative-timestamp"]}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)
        self.then_period_is("day")

    @parameterized.expand(
        [
            # Epoch timestamps.
            param("1484823450", expected=datetime(2017, 1, 19, 10, 57, 30)),
            param("1436745600000", expected=datetime(2015, 7, 13, 0, 0)),
            param("1015673450", expected=datetime(2002, 3, 9, 11, 30, 50)),
            param(
                "2016-09-23T02:54:32.845Z",
                expected=datetime(
                    2016,
                    9,
                    23,
                    2,
                    54,
                    32,
                    845000,
                    tzinfo=StaticTzInfo("Z", timedelta(0)),
                ),
            ),
        ]
    )
    def test_parse_timestamp_with_time_as_period(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(
            settings={"TO_TIMEZONE": "UTC", "RETURN_TIME_AS_PERIOD": True}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

        self.then_period_is("time")

    @parameterized.expand(
        [
            param("10 December", expected=datetime(2015, 12, 10), period="day"),
            param("March", expected=datetime(2015, 3, 15), period="month"),
            param("April", expected=datetime(2015, 4, 15), period="month"),
            param("December", expected=datetime(2015, 12, 15), period="month"),
            param("Friday", expected=datetime(2015, 2, 13), period="day"),
            param("Monday", expected=datetime(2015, 2, 9), period="day"),
            param("10:00PM", expected=datetime(2015, 2, 15, 22, 00), period="day"),
            param("16:10", expected=datetime(2015, 2, 15, 16, 10), period="day"),
            param("1000", expected=datetime(1000, 2, 15), period="year"),
            param("2008", expected=datetime(2008, 2, 15), period="year"),
            param("2014", expected=datetime(2014, 2, 15), period="year"),
            # subscript and superscript dates
            param("²⁰¹⁵", expected=datetime(2015, 2, 15), period="year"),
            param("²⁹/⁰⁵/²⁰¹⁵", expected=datetime(2015, 5, 29), period="day"),
            param("₁₅/₀₂/₂₀₂₀", expected=datetime(2020, 2, 15), period="day"),
            param("₃₁ December", expected=datetime(2015, 12, 31), period="day"),
            # Roman numeral years
            param("MCMXCIX", expected=datetime(1999, 2, 15), period="year"),
            param("M.DC.LXXIX.", expected=datetime(1679, 2, 15), period="year"),
            param(
                "April MCCCCLXXVIIII", expected=datetime(1479, 4, 15), period="month"
            ),
            param("April MMX", expected=datetime(2010, 4, 15), period="month"),
            # English year words
            param(
                "26th day of August, in the year Two Thousand Eight",
                expected=datetime(2008, 8, 26),
                period="day",
            ),
            param(
                "1 May, one thousand nine hundred and ninety-nine",
                expected=datetime(1999, 5, 1),
                period="day",
            ),
            param(
                "May nineteen ninety nine",
                expected=datetime(1999, 5, 15),
                period="month",
            ),
            param("nineteen oh five", expected=datetime(1905, 2, 15), period="year"),
            # Russian
            param("1000 год", expected=datetime(1000, 2, 15), period="year"),
            param("1001 год", expected=datetime(1001, 2, 15), period="year"),
            param("2000 год", expected=datetime(2000, 2, 15), period="year"),
            param("2000год", expected=datetime(2000, 2, 15), period="year"),
            param("год2000", expected=datetime(2000, 2, 15), period="year"),
            param("год 2000", expected=datetime(2000, 2, 15), period="year"),
            param("2000г.", expected=datetime(2000, 2, 15), period="year"),
            param("2000 г.", expected=datetime(2000, 2, 15), period="year"),
            param("2001 год", expected=datetime(2001, 2, 15), period="year"),
            param("2001год", expected=datetime(2001, 2, 15), period="year"),
            # English
            param("2010 Year", expected=datetime(2010, 2, 15), period="year"),
        ]
    )
    def test_extracted_period(
        self,
        date_string: str,
        expected: datetime | None = None,
        period: str | None = None,
    ) -> None:
        self.given_local_tz_offset(0)
        self.given_parser(settings={"RELATIVE_BASE": datetime(2015, 2, 15, 15, 30)})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)
        self.then_period_is(period)

    @parameterized.expand(
        [
            param(
                "12th December 2019 19:00",
                expected=datetime(2019, 12, 12, 19, 0),
                period="time",
            ),
            param("9 Jan 11 0:00", expected=datetime(2011, 1, 9, 0, 0), period="time"),
        ]
    )
    def test_period_is_time_if_return_time_as_period_setting_applied_and_time_component_present(
        self,
        date_string: str,
        expected: datetime | None = None,
        period: str | None = None,
    ) -> None:
        self.given_parser(settings={"RETURN_TIME_AS_PERIOD": True})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)
        self.then_period_is(period)

    @parameterized.expand(
        [
            param("16:00", expected=datetime(2018, 12, 13, 16, 0), period="time"),
            param(
                "Monday 7:15 AM", expected=datetime(2018, 12, 10, 7, 15), period="time"
            ),
            param("Mon 19:43", expected=datetime(2018, 12, 10, 19, 43), period="time"),
        ]
    )
    def test_period_is_time_if_return_time_as_period_and_relative_base_settings_applied_and_time_component_present(
        self,
        date_string: str,
        expected: datetime | None = None,
        period: str | None = None,
    ) -> None:
        self.given_parser(
            settings={
                "RETURN_TIME_AS_PERIOD": True,
                "RELATIVE_BASE": datetime(2018, 12, 13, 15, 15),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)
        self.then_period_is(period)

    @parameterized.expand(
        [
            param(
                "12th March 2010", expected=datetime(2010, 3, 12, 0, 0), period="day"
            ),
            param("21-12-19", expected=datetime(2019, 12, 21, 0, 0), period="day"),
        ]
    )
    def test_period_is_day_if_return_time_as_period_setting_applied_and_time_component_is_not_present(
        self,
        date_string: str,
        expected: datetime | None = None,
        period: str | None = None,
    ) -> None:
        self.given_parser(settings={"RETURN_TIME_AS_PERIOD": True})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)
        self.then_period_is(period)

    @parameterized.expand(
        [
            param("16:00", expected=datetime(2017, 1, 10, 16, 0), period="day"),
            param("Monday 7:15 AM", expected=datetime(2017, 1, 9, 7, 15), period="day"),
        ]
    )
    def test_period_is_day_if_return_time_as_period_setting_not_applied(
        self,
        date_string: str,
        expected: datetime | None = None,
        period: str | None = None,
    ) -> None:
        self.given_parser(
            settings={
                "RETURN_TIME_AS_PERIOD": False,
                "RELATIVE_BASE": datetime(2017, 1, 10, 15, 15),
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)
        self.then_period_is(period)

    @parameterized.expand(
        [
            param("15-12-18 06:00", expected=datetime(2015, 12, 18, 6, 0), order="YMD"),
            param("15-18-12 06:00", expected=datetime(2015, 12, 18, 6, 0), order="YDM"),
            param("10-11-12 06:00", expected=datetime(2012, 10, 11, 6, 0), order="MDY"),
            param("10-11-12 06:00", expected=datetime(2011, 10, 12, 6, 0), order="MYD"),
            param("10-11-12 06:00", expected=datetime(2011, 12, 10, 6, 0), order="DYM"),
            param("15-12-18 06:00", expected=datetime(2018, 12, 15, 6, 0), order="DMY"),
            param(
                "12/09/08 04:23:15.567",
                expected=datetime(2008, 9, 12, 4, 23, 15, 567000),
                order="DMY",
            ),
            param(
                "10/9/1914 03:07:09.788888 pm",
                expected=datetime(1914, 10, 9, 15, 7, 9, 788888),
                order="MDY",
            ),
            param(
                "1-8-09 07:12:49 AM",
                expected=datetime(2009, 1, 8, 7, 12, 49),
                order="MDY",
            ),
            param("2016 july 13.", expected=datetime(2016, 7, 13, 0, 0), order="YMD"),
            param("16 july 13.", expected=datetime(2016, 7, 13, 0, 0), order="YMD"),
            param(
                "Sunday 23 May 1856 12:09:08 AM",
                expected=datetime(1856, 5, 23, 0, 9, 8),
                order="DMY",
            ),
            # A day and month that do not fit the date order are swapped.
            param("2021-13-01", expected=datetime(2021, 1, 13), order="YMD"),
            param("2021-01-13", expected=datetime(2021, 1, 13), order="YDM"),
            param("13/01/2021", expected=datetime(2021, 1, 13), order="MDY"),
            param("01/13/2021", expected=datetime(2021, 1, 13), order="DMY"),
            param("01/13/21", expected=datetime(2021, 1, 13), order="DMY"),
            param("13-2021-01", expected=datetime(2021, 1, 13), order="MYD"),
            param("01-2021-13", expected=datetime(2021, 1, 13), order="DYM"),
            param("13/01/2021", expected=datetime(2021, 1, 13), order="YDM"),
            param("01/13/2021", expected=datetime(2021, 1, 13), order="DYM"),
            param("12 13 December", expected=datetime(2013, 12, 12), order="DMY"),
        ]
    )
    def test_order(
        self,
        date_string: str,
        expected: datetime | None = None,
        order: str | None = None,
    ) -> None:
        self.given_parser(settings={"DATE_ORDER": order})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    def test_locale_order_is_not_swapped(self) -> None:
        self.given_parser(languages=["fr"])
        self.when_date_is_parsed("01/13/2021")
        self.then_date_obj_exactly_is(None)

    @parameterized.expand(
        [
            param("08 أكتوبر 2020 08:15 م", datetime(2020, 10, 8, 20, 15), "ar"),
            param("10 اکتوبر 2020", datetime(2020, 10, 10), "fa"),
            param("۳ یولیو ۲۰۱۴", datetime(2014, 7, 3), "ar"),
            param("1 اكتبر 2020", datetime(2020, 10, 1), "fa"),
        ]
    )
    def test_letter_variant_locale_detection(
        self, date_string: str, expected: datetime, locale: str
    ) -> None:
        self.given_parser()
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)
        self.assertEqual(self.result["locale"], locale)

    def test_previous_locale_with_letter_variants(self) -> None:
        self.given_parser(try_previous_locales=True)
        self.when_date_is_parsed("10 اکتوبر 2020")
        self.assertEqual(self.result["locale"], "fa")
        self.when_date_is_parsed("5 أكتوبر 2020")
        self.then_date_obj_exactly_is(datetime(2020, 10, 5))
        self.assertEqual(self.result["locale"], "ar")

    def test_order_is_not_swapped_with_a_month_name(self) -> None:
        self.given_parser(languages=["en"], settings={"DATE_ORDER": "DMY"})
        self.when_date_is_parsed("12/24, Monday 15 March 2021")
        self.then_date_obj_exactly_is(None)

    @parameterized.expand(
        [
            # Japanese dates without a year: the day must not be read as
            # a two-digit year just because the year comes first (#519).
            param(
                "4月20日 18:10",
                expected=datetime(2019, 4, 20, 18, 10),
                languages=["ja"],
            ),
            param(
                "3月8日",
                expected=datetime(2019, 3, 8, 0, 0),
                languages=["ja"],
            ),
            # The root cause is locale-independent: any year-first date
            # order must not consume the day as a year either.
            param(
                "4-20 18:10",
                expected=datetime(2019, 4, 20, 18, 10),
                settings={"DATE_ORDER": "YMD"},
            ),
            # A number that cannot be a day is still parsed as a year.
            param(
                "4-99",
                expected=datetime(1999, 4, 27, 0, 0),
                settings={"DATE_ORDER": "YMD"},
            ),
            # Fully specified dates keep their meaning.
            param(
                "2020年4月20日 18:10",
                expected=datetime(2020, 4, 20, 18, 10),
                languages=["ja"],
            ),
            param(
                "19年4月20日",
                expected=datetime(2019, 4, 20, 0, 0),
                languages=["ja"],
            ),
        ]
    )
    def test_two_digit_day_is_not_confused_with_year(
        self,
        date_string: str,
        expected: datetime | None = None,
        languages: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.given_parser(
            languages=languages,
            settings={"RELATIVE_BASE": datetime(2019, 6, 27), **(settings or {})},
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("201508", expected=datetime(2015, 8, 20, 0, 0), order="DYM"),
            param("201508", expected=datetime(2020, 8, 15, 0, 0), order="YDM"),
            param("201108", expected=datetime(2008, 11, 20, 0, 0), order="DMY"),
        ]
    )
    def test_order_no_spaces(
        self,
        date_string: str,
        expected: datetime | None = None,
        order: str | None = None,
    ) -> None:
        self.given_parser(settings={"DATE_ORDER": order, "PARSERS": ["no-spaces-time"]})
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("20240201", datetime(2024, 2, 1)),
            param("20240201\n", datetime(2024, 2, 1)),
            param("19000101", datetime(1900, 1, 1)),
            param("20991231", datetime(2099, 12, 31)),
            param("18991231", None),
            param("21000101", None),
            param("10111213", None),
            param("01022024", None),
            param("01022024", datetime(2024, 2, 1), {"DATE_ORDER": "DMY"}),
            param("20240201", datetime(2024, 2, 1), {"DATE_ORDER": "MDY"}),
            param("20240201", datetime(2024, 1, 2), {"DATE_ORDER": "YDM"}),
            param("10111213", None, {"DATE_ORDER": "MDY"}),
            param("20240213", None, {"DATE_ORDER": "YDM", "STRICT_DATE_ORDER": "all"}),
        ]
    )
    def test_eight_digits(
        self,
        date_string: str,
        expected: datetime | None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.assertEqual(expected, parse(date_string, settings=settings))

    @parameterized.expand(
        [
            param(
                "10.1.2019",
                expected=datetime(2019, 1, 10, 0, 0),
                languages=["de"],
                settings={"PREFER_DAY_OF_MONTH": "first"},
            ),
            param("10.1.2019", expected=datetime(2019, 1, 10, 0, 0), languages=["de"]),
            param(
                "10.1.2019",
                expected=datetime(2019, 10, 1, 0, 0),
                settings={"DATE_ORDER": "MDY"},
            ),
            param(
                "03/11/2559 05:13",
                datetime(2559, 3, 11, 5, 13),
                languages=["th"],
                settings={"DATE_ORDER": "MDY"},
            ),
            param(
                "03/15/2559 05:13",
                datetime(2559, 3, 15, 5, 13),
                languages=["th"],
                settings={"DATE_ORDER": "MDY"},
            ),
        ]
    )
    def test_if_settings_provided_date_order_is_retained(
        self,
        date_string: str,
        expected: datetime | None = None,
        languages: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.given_parser(languages=languages, settings=settings)
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("::", None),
            param("..", None),
            param("  ", None),
            param("--", None),
            param("//", None),
            param("++", None),
        ]
    )
    def test_parsing_strings_containing_only_separator_tokens(
        self, date_string: str, expected: None
    ) -> None:
        self.given_parser()
        self.when_date_is_parsed(date_string)
        self.then_period_is("day")
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("9am AEDT", datetime(2021, 10, 19, 22, 0), {"TIMEZONE": "UTC"}),
            param(
                "4pm EDT",
                datetime(2021, 10, 19, 20, 0),
                {"PREFER_DATES_FROM": "future"},
            ),
            param(
                "10pm EDT",
                datetime(2021, 10, 20, 2, 0),
                {"PREFER_DATES_FROM": "future"},
            ),
            param(
                "8am AEDT",
                datetime(2021, 10, 18, 21, 0),
                {"PREFER_DATES_FROM": "past"},
            ),
            param(
                "11pm AEDT",
                datetime(2021, 10, 19, 12, 0),
                {"PREFER_DATES_FROM": "past"},
            ),
            param(
                "4pm",
                datetime(2021, 10, 20, 20, 0),
                {"PREFER_DATES_FROM": "future", "TIMEZONE": "EDT"},
            ),
            param(
                "4pm",
                datetime(2021, 10, 19, 20, 0),
                {
                    "PREFER_DATES_FROM": "future",
                    "TIMEZONE": "EDT",
                    "RELATIVE_BASE": datetime(2021, 10, 19, 18, 0, tzinfo=UTC),
                },
            ),
            param(
                "10pm",
                datetime(2021, 10, 20, 2, 0),
                {"PREFER_DATES_FROM": "future", "TIMEZONE": "EDT"},
            ),
            param(
                "8am",
                datetime(2021, 10, 18, 21, 0),
                {"PREFER_DATES_FROM": "past", "TIMEZONE": "AEDT"},
            ),
            param(
                "11pm",
                datetime(2021, 10, 18, 12, 0),
                {"PREFER_DATES_FROM": "past", "TIMEZONE": "AEDT"},
            ),
            param(
                "1:30am",
                datetime(2021, 11, 7, 6, 30),
                {
                    "PREFER_DATES_FROM": "past",
                    "TIMEZONE": "America/New_York",
                    "RELATIVE_BASE": datetime(2021, 11, 7, 8, 30),
                },
            ),
        ]
    )
    def test_prefer_dates_from_with_timezone(
        self, date_string: str, expected: datetime, test_settings: dict[str, Any]
    ) -> None:
        self.given_parser(
            settings={
                "TO_TIMEZONE": "etc/utc",
                "RETURN_AS_TIMEZONE_AWARE": False,
                "RELATIVE_BASE": datetime(2021, 10, 19, 18, 0),
                **test_settings,
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param(
                "2015",
                prefer_day="current",
                prefer_month="current",
                today=datetime(2010, 2, 10),
                expected=datetime(2015, 2, 10),
            ),
            param(
                "2015",
                prefer_day="last",
                prefer_month="current",
                today=datetime(2010, 2, 10),
                expected=datetime(2015, 2, 28),
            ),
            param(
                "2015",
                prefer_day="first",
                prefer_month="current",
                today=datetime(2010, 2, 10),
                expected=datetime(2015, 2, 1),
            ),
            param(
                "2015",
                prefer_day="current",
                prefer_month="last",
                today=datetime(2010, 2, 10),
                expected=datetime(2015, 12, 10),
            ),
            param(
                "2015",
                prefer_day="last",
                prefer_month="last",
                today=datetime(2010, 2, 10),
                expected=datetime(2015, 12, 31),
            ),
            param(
                "2020",  # Leap year last day test
                prefer_day="last",
                prefer_month="current",
                today=datetime(2010, 2, 10),
                expected=datetime(2020, 2, 29),
            ),
        ]
    )
    def test_dates_with_no_day_or_month(
        self,
        date_string: str,
        prefer_day: str,
        prefer_month: str,
        today: datetime | None = None,
        expected: datetime | None = None,
    ) -> None:
        self.given_parser(
            settings={
                "PREFER_DAY_OF_MONTH": prefer_day,
                "PREFER_MONTH_OF_YEAR": prefer_month,
                "RELATIVE_BASE": today,
            }
        )
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    def test_dates_with_no_day_or_month_use_same_current_date_for_month_and_day(
        self,
    ) -> None:
        class UtilsDateTime(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
                return datetime(2026, 6, 1, 12, 0, tzinfo=tz)

        with (
            patch("dateparser.parser._now", return_value=datetime(2026, 5, 31, 12)),
            patch("dateparser.utils.datetime", UtilsDateTime),
        ):
            self.assertEqual(parse("2014"), datetime(2014, 5, 31))

    @parameterized.expand(
        [
            param("Monday", {}, datetime(2023, 11, 6)),
            param("Tuesday", {}, datetime(2023, 10, 31)),
            param("Tuesday", {"PREFER_DATES_FROM": "future"}, datetime(2023, 11, 7)),
            param("Monday", {"PREFER_DATES_FROM": "past"}, datetime(2023, 10, 30)),
            param("November 7", {"PREFER_DATES_FROM": "past"}, datetime(2022, 11, 7)),
            param("9pm", {"PREFER_DATES_FROM": "past"}, datetime(2023, 11, 5, 21)),
        ]
    )
    def test_current_date_is_taken_from_timezone(
        self, date_string: str, settings: dict[str, Any], expected: datetime
    ) -> None:
        class UtilsDateTime(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
                return datetime(2023, 11, 7, 2, 15, tzinfo=UTC).astimezone(tz)

        with patch("dateparser.utils.datetime", UtilsDateTime):
            result = parse(
                date_string,
                settings={
                    "TIMEZONE": "America/Chicago",
                    "RETURN_AS_TIMEZONE_AWARE": False,
                    **settings,
                },
            )
        self.assertEqual(result, expected)

    @parameterized.expand(
        [
            param(
                "yesterday +1h",
                lambda base: base - timedelta(days=1) + timedelta(hours=1),
                "Yesterday plus 1 hour",
            ),
            param(
                "yesterday +2h",
                lambda base: base - timedelta(days=1) + timedelta(hours=2),
                "Yesterday plus 2 hours",
            ),
            param(
                "yesterday +30m",
                lambda base: base - timedelta(days=1) + timedelta(minutes=30),
                "Yesterday plus 30 minutes",
            ),
            param(
                "yesterday -1h",
                lambda base: base - timedelta(days=1) - timedelta(hours=1),
                "Yesterday minus 1 hour",
            ),
            param(
                "yesterday -2h",
                lambda base: base - timedelta(days=1) - timedelta(hours=2),
                "Yesterday minus 2 hours",
            ),
            param(
                "yesterday -30m",
                lambda base: base - timedelta(days=1) - timedelta(minutes=30),
                "Yesterday minus 30 minutes",
            ),
            param(
                "tomorrow +1h",
                lambda base: base + timedelta(days=1) + timedelta(hours=1),
                "Tomorrow plus 1 hour",
            ),
            param(
                "tomorrow +3h",
                lambda base: base + timedelta(days=1) + timedelta(hours=3),
                "Tomorrow plus 3 hours",
            ),
            param(
                "tomorrow -1h",
                lambda base: base + timedelta(days=1) - timedelta(hours=1),
                "Tomorrow minus 1 hour",
            ),
            param(
                "tomorrow -2h",
                lambda base: base + timedelta(days=1) - timedelta(hours=2),
                "Tomorrow minus 2 hours",
            ),
        ]
    )
    def test_relative_date_with_time_offset(
        self,
        date_string: str,
        offset_calculator: Callable[[datetime], datetime],
        description: str,
    ) -> None:
        """Ensure +/- signs in time offsets are parsed correctly."""
        base_date = datetime(2026, 1, 19, 12, 0, 0)
        expected = offset_calculator(base_date)

        result = parse(
            date_string,
            settings={
                "RELATIVE_BASE": base_date,
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )

        self.assertIsNotNone(result, f"Failed to parse: {description}")
        assert result is not None
        self.assertEqual(
            expected,
            result,
            f"{description}: Expected {expected}, got {result}",
        )

    def given_local_tz_offset(self, offset: int) -> None:
        self.add_patch(
            patch.object(
                dateparser.timezone_parser,
                "local_tz_offset",
                new=timedelta(seconds=3600 * offset),
            )
        )

    def test_yesterday_plus_and_minus_expected_values(self) -> None:
        """Verify correct time offset calculations for yesterday."""
        # Base: 2026-01-08 21:38:10
        base_date = datetime(2026, 1, 8, 21, 38, 10)

        plus_result = parse(
            "yesterday +1h",
            settings={"RELATIVE_BASE": base_date, "RETURN_AS_TIMEZONE_AWARE": False},
        )
        minus_result = parse(
            "yesterday -1h",
            settings={"RELATIVE_BASE": base_date, "RETURN_AS_TIMEZONE_AWARE": False},
        )

        # Expected: 2026-01-07 22:38:10 (yesterday at same time, plus 1 hour)
        expected_plus = datetime(2026, 1, 7, 22, 38, 10)
        # Expected: 2026-01-07 20:38:10 (yesterday at same time, minus 1 hour)
        expected_minus = datetime(2026, 1, 7, 20, 38, 10)

        self.assertEqual(
            expected_plus,
            plus_result,
            f"'yesterday +1h' should be {expected_plus}, got {plus_result}",
        )
        self.assertEqual(
            expected_minus,
            minus_result,
            f"'yesterday -1h' should be {expected_minus}, got {minus_result}",
        )

    @parameterized.expand(
        [
            # USE_GIVEN_LANGUAGE_ORDER=True preserves the given order of `languages`.
            param(
                "11/12/2020",
                expected=datetime(2020, 12, 11, 0, 0),
                languages=["es", "en"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                languages=["en", "es"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
            # ... and the given order of `locales`.
            param(
                "11/12/2020",
                expected=datetime(2020, 12, 11, 0, 0),
                locales=["es", "en"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                locales=["en", "es"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
            # Default (False): the most-common-language order is used, regardless
            # of the order in which languages/locales are given.
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                languages=["es", "en"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": False},
            ),
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                locales=["es", "en"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": False},
            ),
            # No-op (no error) when no languages/locales are given: there is
            # nothing to reorder, so the default order is used.
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                languages=[],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
            param(
                "11/12/2020",
                expected=datetime(2020, 11, 12, 0, 0),
                languages=None,
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
        ]
    )
    def test_use_given_language_order_setting(
        self,
        date_string: str,
        expected: datetime | None = None,
        languages: list[str] | None = None,
        locales: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.given_parser(languages=languages, locales=locales, settings=settings)
        self.when_date_is_parsed(date_string)
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(expected)

    def test_use_given_order_parameter_still_preserves_order_without_setting(
        self,
    ) -> None:
        # The pre-existing ``use_given_order`` constructor argument must keep working
        # on its own (the new setting is OR-ed with it, not a replacement).
        self.given_parser(languages=["es", "en"], use_given_order=True)
        self.when_date_is_parsed("11/12/2020")
        self.then_date_was_parsed_by_date_parser()
        self.then_date_obj_exactly_is(datetime(2020, 12, 11, 0, 0))

    def test_use_given_language_order_setting_fixes_top_level_parse(self) -> None:
        # Regression test for https://github.com/scrapinghub/dateparser/issues/770
        # The top-level ``parse`` must honour the given language order through the
        # ``USE_GIVEN_LANGUAGE_ORDER`` setting.
        self.assertEqual(
            datetime(2020, 12, 11, 0, 0),
            parse(
                "11/12/2020",
                languages=["es", "en"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
        )
        self.assertEqual(
            datetime(2020, 11, 12, 0, 0),
            parse(
                "11/12/2020",
                languages=["en", "es"],
                settings={"USE_GIVEN_LANGUAGE_ORDER": True},
            ),
        )

    # The French tests below are relative to Wednesday 2026-10-07 09:30. A weekday
    # on its own is read as the latest such day up to that date, so "lundi" is the
    # 5th and "jeudi" is the 1st.
    @parameterized.expand(
        [
            param("mardi midi", expected=datetime(2026, 10, 6, 12, 0)),
            param("mardi à midi", expected=datetime(2026, 10, 6, 12, 0)),
            param("lundi à midi", expected=datetime(2026, 10, 5, 12, 0)),
            param("mercredi midi", expected=datetime(2026, 10, 7, 12, 0)),
            param("jeudi à midi", expected=datetime(2026, 10, 1, 12, 0)),
            param("vendredi midi", expected=datetime(2026, 10, 2, 12, 0)),
            param("samedi à midi", expected=datetime(2026, 10, 3, 12, 0)),
            param("dimanche midi", expected=datetime(2026, 10, 4, 12, 0)),
            param("midi", expected=datetime(2026, 10, 7, 12, 0)),
            param("à midi", expected=datetime(2026, 10, 7, 12, 0)),
            param("demain à midi", expected=datetime(2026, 10, 8, 12, 0)),
            param("hier midi", expected=datetime(2026, 10, 6, 12, 0)),
            param("après-demain à midi", expected=datetime(2026, 10, 9, 12, 0)),
            param("avant-hier midi", expected=datetime(2026, 10, 5, 12, 0)),
            param("12 octobre 2026 à midi", expected=datetime(2026, 10, 12, 12, 0)),
            param("le 12 midi", expected=datetime(2026, 10, 12, 12, 0)),
            param("2026-10-12 midi", expected=datetime(2026, 10, 12, 12, 0)),
            param("MARDI À MIDI", expected=datetime(2026, 10, 6, 12, 0)),
            param(
                "mardi à midi",
                settings={"PREFER_DATES_FROM": "future"},
                expected=datetime(2026, 10, 13, 12, 0),
            ),
            param(
                "mardi à midi",
                settings={"NORMALIZE": False},
                expected=datetime(2026, 10, 6, 12, 0),
            ),
        ]
    )
    def test_french_midi_is_noon(
        self,
        date_string: str,
        expected: datetime,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.given_parser(
            languages=["fr"],
            settings={
                "RELATIVE_BASE": datetime(2026, 10, 7, 9, 30),
                **(settings or {}),
            },
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("mardi à midi", expected=datetime(2026, 10, 6, 12, 0)),
            param("demain midi", expected=datetime(2026, 10, 8, 12, 0)),
        ]
    )
    def test_french_midi_is_noon_when_french_is_detected(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(settings={"RELATIVE_BASE": datetime(2026, 10, 7, 9, 30)})
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("après-midi"),
            param("après midi"),
            param("l'après-midi"),
            param("après le midi"),
            param("avant midi"),
            param("avant-midi"),
            param("demain après-midi"),
            param("lundi après-midi"),
            param("mardi avant midi"),
            param("Après-Midi"),
            param("après_midi"),
            param("demain après_midi"),
            param("après_le_midi"),
            param("après-midi", settings={"NORMALIZE": False}),
        ]
    )
    def test_french_midi_after_apres_or_avant_is_not_noon(
        self, date_string: str, settings: dict[str, Any] | None = None
    ) -> None:
        # The afternoon and before noon are not 12:00, and they are not
        # understood either.
        self.given_parser(
            languages=["fr"],
            settings={
                "RELATIVE_BASE": datetime(2026, 10, 7, 9, 30),
                **(settings or {}),
            },
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(None)

    @parameterized.expand(
        [
            param("lundi", expected=datetime(2026, 10, 5)),
            param("mardi", expected=datetime(2026, 10, 6)),
            param("mardi à 12:00", expected=datetime(2026, 10, 6, 12, 0)),
            param("mardi 14:30", expected=datetime(2026, 10, 6, 14, 30)),
            param("demain", expected=datetime(2026, 10, 8, 9, 30)),
            param("après-demain", expected=datetime(2026, 10, 9, 9, 30)),
            param("il y a 3 jours", expected=datetime(2026, 10, 4, 9, 30)),
            param(
                "18 octobre 2012 à 19 h 21 min", expected=datetime(2012, 10, 18, 19, 21)
            ),
        ]
    )
    def test_french_dates_that_were_parsed_before_midi_are_unchanged(
        self, date_string: str, expected: datetime
    ) -> None:
        self.given_parser(
            languages=["fr"], settings={"RELATIVE_BASE": datetime(2026, 10, 7, 9, 30)}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

    @parameterized.expand(
        [
            param("lundi prochain", expected=datetime(2026, 10, 12)),
            param("mardi prochain", expected=datetime(2026, 10, 13)),
            param("lundi prochain à midi", expected=datetime(2026, 10, 12, 12, 0)),
        ]
    )
    @pytest.mark.xfail(
        raises=AssertionError,
        strict=True,
        reason="'<weekday> prochain' needs 'next <weekday>' (#573) and French entries",
    )
    def test_french_next_weekday(self, date_string: str, expected: datetime) -> None:
        self.given_parser(
            languages=["fr"], settings={"RELATIVE_BASE": datetime(2026, 10, 7, 9, 30)}
        )
        self.when_date_is_parsed(date_string)
        self.then_date_obj_exactly_is(expected)

    def given_parser(self, *args: Any, **kwds: Any) -> None:
        def collecting_get_date_data(
            parse: Callable[..., tuple[datetime, str | None, tuple[str, ...]]],
        ) -> Callable[..., tuple[datetime, str | None, tuple[str, ...]]]:
            @wraps(parse)
            def wrapped(
                *args: Any, **kwargs: Any
            ) -> tuple[datetime, str | None, tuple[str, ...]]:
                self.date_result = parse(*args, **kwargs)
                return self.date_result

            return wrapped

        self.add_patch(
            patch.object(
                date_parser,
                "_parse_with_parts",
                collecting_get_date_data(date_parser._parse_with_parts),
            )
        )

        self.date_parser = Mock(wraps=date_parser)
        self.add_patch(patch("dateparser.date.date_parser", new=self.date_parser))
        self.parser = DateDataParser(*args, **kwds)

    def when_date_is_parsed(self, date_string: str) -> None:
        self.result = self.parser.get_date_data(date_string)

    def when_date_is_parsed_by_date_parser(self, date_string: str) -> None:
        try:
            DateParser().parse(date_string, parse_method=_parse_absolute)
        except Exception as error:
            self.error = error

    def then_period_is(self, period: str | None) -> None:
        self.assertEqual(period, self.result["period"])

    def then_date_obj_exactly_is(self, expected: datetime | None) -> None:
        self.assertEqual(expected, self.result["date_obj"])

    def then_date_was_parsed_by_date_parser(self) -> None:
        self.assertNotEqual(NotImplemented, self.date_result, "Date was not parsed")
        self.assertEqual(self.result["date_obj"], self.date_result[0])

    def then_timezone_parsed_is(self, tzstr: str) -> None:
        self.assertTrue(tzstr in repr(self.result["date_obj"].tzinfo))
        self.result["date_obj"] = self.result["date_obj"].replace(tzinfo=None)

    @parameterized.expand(
        [
            # Test word numbers with "later"
            param("two days later", timedelta(days=2), "two days later"),
            param("three weeks later", timedelta(weeks=3), "three weeks later"),
            param("five hours later", timedelta(hours=5), "five hours later"),
            param("ten minutes later", timedelta(minutes=10), "ten minutes later"),
            param("seven seconds later", timedelta(seconds=7), "seven seconds later"),
            param("twelve days later", timedelta(days=12), "twelve days later"),
            param("thirty days later", timedelta(days=30), "thirty days later"),
            param(
                "twenty-five minutes later",
                timedelta(minutes=25),
                "twenty-five minutes later",
            ),
            # Test numeric values still work
            param("2 days later", timedelta(days=2), "2 days later"),
            param("5 hours later", timedelta(hours=5), "5 hours later"),
            # Test other word numbers with "later"
            param("one day later", timedelta(days=1), "one day later"),
            param(
                "four months later", timedelta(days=122), "four months later (approx)"
            ),
            param("six years later", timedelta(days=2191), "six years later (approx)"),
            # Test pluralization with "later"
            param("one days later", timedelta(days=1), "one days later (with plural)"),
            param("two day later", timedelta(days=2), "two day later (without plural)"),
        ]
    )
    def test_word_numbers_with_later(
        self, date_string: str, expected_delta: timedelta, description: str
    ) -> None:
        """Test that word numbers (one, two, three, etc.) work with 'later' pattern."""
        base_date = datetime(2025, 6, 15, 12, 0, 0)
        expected = base_date + expected_delta

        result = parse(
            date_string,
            settings={
                "RELATIVE_BASE": base_date,
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )

        self.assertIsNotNone(result, f"Failed to parse: {description}")
        assert result is not None
        if "approx" in description:
            # For approximate cases, ensure the result is after the base date
            # and not later than the expected upper bound.
            self.assertGreater(result, base_date, f"{description}: should be in future")
            self.assertLessEqual(
                result,
                expected,
                f"{description}: Expected at most {expected}, got {result}",
            )
        else:
            self.assertEqual(
                expected,
                result,
                f"{description}: Expected {expected}, got {result}",
            )

    @parameterized.expand(
        [
            # Test word numbers with "from now"
            param("two days from now", timedelta(days=2), "two days from now"),
            param("five hours from now", timedelta(hours=5), "five hours from now"),
            param(
                "ten minutes from now", timedelta(minutes=10), "ten minutes from now"
            ),
            # Still works with digits
            param("2 days from now", timedelta(days=2), "2 days from now"),
            param("5 hours from now", timedelta(hours=5), "5 hours from now"),
        ]
    )
    def test_word_numbers_advanced(
        self, date_string: str, expected_delta: timedelta, description: str
    ) -> None:
        """Test number parsing with word numbers (1-12) in 'from now' phrases."""
        base_date = datetime(2025, 6, 15, 12, 0, 0)
        expected = base_date + expected_delta

        result = parse(
            date_string,
            settings={
                "RELATIVE_BASE": base_date,
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )

        self.assertIsNotNone(result, f"Failed to parse: {description}")
        assert result is not None
        self.assertEqual(
            expected,
            result,
            f"{description}: Expected {expected}, got {result}",
        )

    @parameterized.expand(
        [
            # Test PREFER_DATES_FROM='past' with 2-digit year format (Issue #445)
            param(
                date_string="1/15/64",
                date_format="%m/%d/%y",
                prefer_from="past",
                expected_year=1964,
                description="PREFER_DATES_FROM='past' with 2-digit year",
            ),
            # Test PREFER_DATES_FROM='future' with 2-digit year format
            param(
                date_string="1/15/64",
                date_format="%m/%d/%y",
                prefer_from="future",
                expected_year=2064,
                description="PREFER_DATES_FROM='future' with 2-digit year",
            ),
            # Test with past date and prefer future
            param(
                date_string="1/15/24",
                date_format="%m/%d/%y",
                prefer_from="future",
                expected_year=2124,
                description="Past date (24) with PREFER_DATES_FROM='future'",
            ),
            # Test with future date and prefer past
            param(
                date_string="1/15/35",
                date_format="%m/%d/%y",
                prefer_from="past",
                expected_year=1935,
                description="Future date (35) with PREFER_DATES_FROM='past'",
            ),
            # Test 4-digit year format (should not apply PREFER_DATES_FROM adjustment)
            param(
                date_string="1/15/2050",
                date_format="%m/%d/%Y",
                prefer_from="past",
                expected_year=2050,
                description="4-digit year format ignores PREFER_DATES_FROM",
            ),
        ]
    )
    def test_prefer_dates_from_with_date_formats(
        self,
        date_string: str,
        date_format: str,
        prefer_from: str,
        expected_year: int,
        description: str,
    ) -> None:
        """Test that PREFER_DATES_FROM setting works with date_formats parameter (Issue #445)."""
        result = parse(
            date_string,
            date_formats=[date_format],
            settings={
                "PREFER_DATES_FROM": prefer_from,
                "RELATIVE_BASE": datetime(2026, 1, 1),
            },
        )

        self.assertIsNotNone(result, f"Failed to parse: {description}")
        assert result is not None
        self.assertEqual(
            expected_year,
            result.year,
            f"{description}: Expected year {expected_year}, got {result.year}",
        )

    def test_prefer_dates_from_with_date_formats_and_relative_base(self) -> None:
        """Test that PREFER_DATES_FROM respects RELATIVE_BASE with date_formats."""
        # Use a relative base in the past (e.g., 1980-01-01)
        # When parsing '1/15/64' with RELATIVE_BASE='1980-01-01' and PREFER_DATES_FROM='past',
        # it should be interpreted as 1964 (past relative to 1980)
        relative_base = datetime(1980, 1, 1)
        result = parse(
            "1/15/64",
            date_formats=["%m/%d/%y"],
            settings={
                "PREFER_DATES_FROM": "past",
                "RELATIVE_BASE": relative_base,
            },
        )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(
            1964,
            result.year,
            f"RELATIVE_BASE not respected: Expected 1964, got {result.year}",
        )

        # Now test with a relative base in the future
        # When parsing '1/15/64' with RELATIVE_BASE='2020-01-01' and PREFER_DATES_FROM='future',
        # it should be interpreted as 2064 (future relative to 2020)
        relative_base = datetime(2020, 1, 1)
        result = parse(
            "1/15/64",
            date_formats=["%m/%d/%y"],
            settings={
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": relative_base,
            },
        )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(
            2064,
            result.year,
            f"RELATIVE_BASE not respected: Expected 2064, got {result.year}",
        )

    @parameterized.expand(
        [
            param("December 25", "%B %d", "past", datetime(2025, 12, 25)),
            param("December 25", "%B %d", "current_period", datetime(2026, 12, 25)),
            param("March 10", "%B %d", "future", datetime(2027, 3, 10)),
            param("March 10", "%B %d", "past", datetime(2026, 3, 10)),
            param("June 15", "%B %d", "future", datetime(2026, 6, 15)),
            param("June 15", "%B %d", "past", datetime(2026, 6, 15)),
            param("June", "%B", "future", datetime(2026, 6, 15)),
            param("June", "%B", "past", datetime(2026, 6, 15)),
            param("May", "%B", "future", datetime(2027, 5, 15)),
            param("20", "%d", "past", datetime(2026, 5, 20)),
            param("20", "%d", "future", datetime(2026, 6, 20)),
            param("10", "%d", "future", datetime(2026, 7, 10)),
            param("31", "%d", "past", datetime(2026, 5, 31)),
            param("13:00", "%H:%M", "past", datetime(2026, 6, 14, 13)),
            param("13:00", "%H:%M", "future", datetime(2026, 6, 15, 13)),
            param("09:00", "%H:%M", "future", datetime(2026, 6, 16, 9)),
            param("15/06/26", "%d/%m/%y", "future", datetime(2026, 6, 15)),
            param(
                "February",
                "%B",
                "future",
                datetime(2029, 2, 28),
                {"PREFER_DAY_OF_MONTH": "last", "RELATIVE_BASE": datetime(2028, 6, 1)},
            ),
            param(
                "February",
                "%B",
                "past",
                datetime(2028, 2, 29),
                {"PREFER_DAY_OF_MONTH": "last", "RELATIVE_BASE": datetime(2028, 6, 1)},
            ),
            param(
                "January 1",
                "%B %d",
                "future",
                datetime(9999, 1, 1),
                {"RELATIVE_BASE": datetime(9999, 6, 1)},
            ),
            param(
                "1",
                "%d",
                "future",
                datetime(9999, 12, 1),
                {"RELATIVE_BASE": datetime(9999, 12, 15)},
            ),
            param(
                "00:00",
                "%H:%M",
                "future",
                datetime(9999, 12, 31),
                {"RELATIVE_BASE": datetime(9999, 12, 31, 12)},
            ),
        ]
    )
    def test_prefer_dates_from_with_partial_date_formats(
        self,
        date_string: str,
        date_format: str,
        prefer_from: str,
        expected: datetime,
        settings: dict[str, Any] | None = None,
    ) -> None:
        result = parse(
            date_string,
            date_formats=[date_format],
            settings={
                "PREFER_DATES_FROM": prefer_from,
                "RELATIVE_BASE": datetime(2026, 6, 15, 10),
                **(settings or {}),
            },
        )
        self.assertEqual(expected, result)

    def test_prefer_dates_from_with_date_formats_tz_aware_relative_base(self) -> None:
        """Test that a tz-aware RELATIVE_BASE does not crash (Bug #1 fix)."""
        result = parse(
            "1/15/64",
            date_formats=["%m/%d/%y"],
            settings={
                "PREFER_DATES_FROM": "past",
                "RELATIVE_BASE": datetime(1980, 1, 1, tzinfo=UTC),
            },
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(1964, result.year)

    def test_prefer_dates_from_with_date_formats_feb29_non_leap(self) -> None:
        """Test that Feb 29 shifted to a non-leap year finds the next valid leap year (Bug #2 fix)."""
        # 2/29/00 parses as 2000-02-29; shifting +100 → 2100 which is not a leap year.
        # The next valid leap year is used instead: 2104.
        result = parse(
            "2/29/00",
            date_formats=["%m/%d/%y"],
            settings={
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": datetime(2026, 1, 1),
            },
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(2104, result.year)
        self.assertEqual(2, result.month)
        self.assertEqual(29, result.day)

    @parameterized.expand(
        [
            param(date_string="1999001", expected=datetime(1999, 1, 1)),
            param(date_string="1999050", expected=datetime(1999, 2, 19)),
            param(date_string="1999365", expected=datetime(1999, 12, 31)),
            param(date_string="2000366", expected=datetime(2000, 12, 31)),
        ]
    )
    def test_day_of_year_is_parsed(self, date_string: str, expected: datetime) -> None:
        """Test that %j maps the day of year onto the right date (Issue #271)."""
        self.assertEqual(expected, parse(date_string, date_formats=["%Y%j"]))

    @parameterized.expand(
        [
            param(date_string="1999366"),  # 1999 is not a leap year
            param(date_string="1999777"),
        ]
    )
    def test_out_of_range_day_of_year_is_not_parsed(self, date_string: str) -> None:
        """Test that an invalid %j value is not read as another date (Issue #271)."""
        self.assertIsNone(parse(date_string, date_formats=["%Y%j"]))

    @parameterized.expand(
        [
            param("friday at 22h", "en", datetime(2026, 9, 18, 22)),
            param("September 24, 2026 at 18h", "en", datetime(2026, 9, 24, 18)),
            param("September 24, 2026 18h", "en", datetime(2026, 9, 24, 18)),
            param("22h", "en", datetime(2026, 9, 23, 14)),
            param("22h ago", "en", datetime(2026, 9, 23, 14)),
            param("demain à 8h", "fr", datetime(2026, 9, 25, 8)),
            param("24 septembre 2026 à 18h", "fr", datetime(2026, 9, 24, 18)),
            param("24 septembre 2026 18h", "fr", datetime(2026, 9, 24, 18)),
            param("24/09/2026 18h", "fr", datetime(2026, 9, 24, 18)),
            param("2026-09-24 18h", "fr", datetime(2026, 9, 24, 18)),
            param("il y a 22h", "fr", datetime(2026, 9, 23, 14)),
        ]
    )
    def test_hour_after_at_or_date_is_time(
        self, date_string: str, language: str, expected: datetime
    ) -> None:
        settings = {"RELATIVE_BASE": datetime(2026, 9, 24, 12)}
        self.assertEqual(
            parse(date_string, languages=[language], settings=settings), expected
        )

    @parameterized.expand(
        [
            param("at 48h", "en", datetime(2026, 9, 22, 12)),
            param("at 22h ago", "en", datetime(2026, 9, 23, 14)),
            param("2026, 3h ago", "en", datetime(2026, 9, 24, 9)),
            param("2026-09-20 3h ago", "en", datetime(2026, 9, 24, 9)),
            param("1200 5h", "en", datetime(2026, 9, 24, 7)),
            param("à 48h", "fr", datetime(2026, 9, 22, 12)),
            param("il y a à 22h", "fr", datetime(2026, 9, 23, 14)),
            param("il y a 2026 3h", "fr", datetime(2026, 9, 24, 9)),
        ]
    )
    def test_hour_after_at_or_date_is_duration(
        self, date_string: str, language: str, expected: datetime
    ) -> None:
        settings = {"RELATIVE_BASE": datetime(2026, 9, 24, 12)}
        self.assertEqual(
            parse(date_string, languages=[language], settings=settings), expected
        )

    @parameterized.expand(
        [
            param(prefer_dates_from="current_period"),
            param(prefer_dates_from="past"),
            param(prefer_dates_from="future"),
        ]
    )
    def test_weekday_with_modifier(self, prefer_dates_from: str) -> None:
        weekdays = [
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        ]
        for base_weekday in range(7):
            relative_base = datetime(2026, 9, 21 + base_weekday, 12)
            settings = {
                "PREFER_DATES_FROM": prefer_dates_from,
                "RELATIVE_BASE": relative_base,
            }
            midnight = relative_base.replace(hour=0)
            for weekday, name in enumerate(weekdays):
                expected = {
                    "last": -((base_weekday - weekday - 1) % 7 + 1),
                    "this": (weekday - base_weekday) % 7,
                    "next": (weekday - base_weekday - 1) % 7 + 1,
                }
                for synonym in ("coming", "upcoming", "this coming", "this upcoming"):
                    expected[synonym] = expected["next"]
                for modifier, days in expected.items():
                    date_string = f"{modifier} {name}"
                    with self.subTest(date_string=date_string, base=relative_base):
                        self.assertEqual(
                            parse(date_string, settings=settings),
                            midnight + timedelta(days=days),
                        )

    @parameterized.expand(
        [
            param("Next Tuesday", datetime(2026, 9, 29)),
            param("next tues", datetime(2026, 9, 29)),
            param("last fri", datetime(2026, 9, 18)),
            param("next Friday at 5pm", datetime(2026, 9, 25, 17)),
            param("12am last monday", datetime(2026, 9, 21)),
            param("next Friday, July 4, 2025", datetime(2025, 7, 4)),
            param("This Coming Tuesday", datetime(2026, 9, 29)),
            param("upcoming fri at 5pm", datetime(2026, 9, 25, 17)),
            param("coming mon", datetime(2026, 9, 28)),
            param("this upcoming thu", datetime(2026, 9, 24)),
            param("upcoming tues", datetime(2026, 9, 29)),
        ]
    )
    def test_weekday_with_modifier_variants(
        self, date_string: str, expected: datetime
    ) -> None:
        settings = {"RELATIVE_BASE": datetime(2026, 9, 23, 12)}
        self.assertEqual(parse(date_string, settings=settings), expected)

    @parameterized.expand(
        [
            param("next"),
            param("this"),
            param("last 5pm"),
            param("thursday next"),
            param("next next friday"),
            param("last three"),
            param("next friday last monday"),
            param("last friday of may"),
            param("next friday june"),
            param("this coming"),
            param("upcoming 5pm"),
            param("coming sat"),
            param("upcoming wed"),
            param("this coming sun"),
        ]
    )
    def test_misplaced_modifier_is_not_parsed(self, date_string: str) -> None:
        self.assertIsNone(parse(date_string, languages=["en"]))

    @parameterized.expand(
        [
            param("fifteen twenty years ago"),
            param("two thousand five hundred and fifty workers"),
            param("in may, two thousand five hundred and fifty workers"),
            param("in the year two thousand eight years ago"),
            param("in the year twenty twenty-six years ago"),
        ]
    )
    def test_english_number_words_outside_dates_are_not_parsed(
        self, date_string: str
    ) -> None:
        self.assertIsNone(parse(date_string, languages=["en"]))

    @parameterized.expand([param("next 2020-05-05"), param("last 10:00")])
    def test_modifier_without_weekday_is_not_parsed_by_default_languages(
        self, date_string: str
    ) -> None:
        self.assertIsNone(parse(date_string, settings={"DEFAULT_LANGUAGES": ["en"]}))

    @parameterized.expand(
        [
            param(
                date_string="mar, 07 giu 2022 08:56:47 +0200",
                date_formats=["%a, %d %b %Y %H:%M:%S %z"],
            ),
            param(date_string="mar, 07 giu 2022 08:56:47 +0200", date_formats=None),
            param(date_string="mar 07 giu 2022 08:56:47 +0200", date_formats=None),
        ]
    )
    def test_weekday_month_abbreviation_conflict_is_read_as_weekday(
        self, date_string: str, date_formats: list[str] | None
    ) -> None:
        """Italian "mar" abbreviates both "martedì" (Tue) and "marzo" (Mar). When
        another, unambiguous month ("giu") is present in the same string, "mar" must
        be read as the weekday, comma or not, or the string fails to parse entirely
        (Issue #1061)."""
        result = parse(date_string, date_formats=date_formats, languages=["it"])
        assert result is not None
        self.assertEqual(datetime(2022, 6, 7, 8, 56, 47), result.replace(tzinfo=None))

    @parameterized.expand(
        [
            param(date_string="mar 2022", expected_year=2022, expected_month=3),
            param(date_string="mar, 2022", expected_year=2022, expected_month=3),
            param(
                date_string="mar, 7 2022",
                expected_year=2022,
                expected_month=3,
                expected_day=7,
            ),
            param(
                date_string="mar, 10, 2022",
                expected_year=2022,
                expected_month=3,
                expected_day=10,
            ),
        ]
    )
    def test_weekday_month_abbreviation_conflict_is_read_as_month(
        self,
        date_string: str,
        expected_year: int,
        expected_month: int,
        expected_day: int | None = None,
    ) -> None:
        """Without another, unambiguous month elsewhere in the string, the ambiguous
        Italian "mar" abbreviation must still be read as the month."""
        result = parse(date_string, languages=["it"])
        assert result is not None
        self.assertEqual(expected_year, result.year)
        self.assertEqual(expected_month, result.month)
        if expected_day is not None:
            self.assertEqual(expected_day, result.day)

    @parameterized.expand(
        [
            param("mar 5 mar 2019", "it", datetime(2019, 3, 5)),
            param("mar, 07 giu 2022 08:56:47", "it", datetime(2022, 6, 7, 8, 56, 47)),
            param("seg, 3 fev 2020", "pt", datetime(2020, 2, 3)),
            param("luni, 3 mar 2020", "ro", datetime(2020, 3, 3)),
            param("3월 5일 2020", "ko", datetime(2020, 3, 5)),
            param("mar 2019", "es", datetime(2019, 3, 15)),
        ]
    )
    def test_word_with_several_meanings(
        self, date_string: str, language: str, expected: datetime
    ) -> None:
        settings = {"RELATIVE_BASE": datetime(2020, 1, 15)}
        self.assertEqual(
            expected, parse(date_string, languages=[language], settings=settings)
        )

    def test_word_with_several_meanings_with_date_formats(self) -> None:
        self.assertEqual(
            datetime(2022, 6, 7, 8, 56, 47),
            parse(
                "mar, 07 giu 2022 08:56:47",
                date_formats=["%a, %d %b %Y %H:%M:%S"],
                languages=["it"],
            ),
        )

    def test_normalization_does_not_add_meanings_to_non_date_words(self) -> None:
        # Lower Sorbian "ź" (day) normalizes to "z", the UTC designator.
        self.assertEqual(
            datetime(2021, 1, 1, tzinfo=UTC),
            parse("20210101T000000Z", languages=["dsb"]),
        )

    def test_normalization_keeps_meanings_of_date_words(self) -> None:
        # Marathi "मे" (May) normalizes to "म" (month).
        self.assertEqual(
            datetime(2021, 5, 15),
            parse(
                "मे 2021",
                languages=["mr"],
                settings={"RELATIVE_BASE": datetime(2020, 6, 15)},
            ),
        )

    def test_word_with_too_many_meaning_combinations(self) -> None:
        self.assertIsNone(parse("mar mar mar mar mar", languages=["it"]))

    @parameterized.expand(
        [
            param("32 DEC 10", datetime(2032, 12, 10), order="DMY"),
            param("32/12/10", datetime(2032, 10, 12), order="DMY"),
            param("12/13/10", datetime(2013, 10, 12), order="DMY"),
            param("20 09 29", datetime(2020, 9, 29), order="MYD"),
            param("95年12月10日", datetime(1995, 12, 10), order="MDY"),
            # A day and a month in each other's place are swapped.
            param("13/12/10", datetime(2010, 12, 13), order="MDY"),
            param("01/13/21", datetime(2021, 1, 13), order="DMY"),
        ]
    )
    def test_date_order_is_a_preference_by_default(
        self, date_string: str, expected: datetime, order: str
    ) -> None:
        """Test that without STRICT_DATE_ORDER, a number that does not fit where
        DATE_ORDER puts it is read as another part of the date (Issue #868)."""
        settings = {"DATE_ORDER": order, "RELATIVE_BASE": datetime(2019, 6, 24)}
        self.assertEqual(expected, parse(date_string, settings=settings))

    @parameterized.expand(
        [
            param(*case.args, strict=strict, **case.kwargs)
            for strict in ("year", "all")
            for case in [
                param(date_string="32 DEC 10", order="DMY"),
                param(date_string="00 DEC 10", order="DMY"),
                param(date_string="32/12/10", order="DMY"),
                param(date_string="32 DEC 10 10:30", order="DMY"),
                param(date_string="32 décembre 10", order="DMY"),
                param(date_string="DEC 32 10", order="MDY"),
                param(date_string="10/32/12", order="MDY"),
                param(date_string="40 12", order="DYM"),
                # A day or month that the order puts after the year must not be
                # read before it either.
                param(date_string="10 DEC 32", order="MYD"),
                param(date_string="DEC 10 95", order="YMD"),
                # The year is the last resort here (#519), but YMD wants it first.
                param(date_string="4-99", order="YMD"),
                # The same goes for an invalid month, and the day and month are
                # not swapped instead: that reading would not be the one
                # without the setting.
                param(date_string="12/13/10", order="DMY"),
                # Translation leaves no marker of the year: "95-12-10".
                param(date_string="95年12月10日", order="MDY"),
                # Other locales must not read it differently: "ru" translates
                # "20 09 29" to "29 29" and would find 2029-06-29.
                param(date_string="20 09 29", order="MYD"),
                # Nor must the no-spaces parser, which would find 1900-01-01
                # 10:03 in the first, and read 00 as the year in the second.
                param(
                    date_string="10:30 PM 32/12/10",
                    order="DMY",
                    settings={"PARSERS": ["absolute-time", "no-spaces-time"]},
                ),
                param(
                    date_string="001210",
                    order="DMY",
                    settings={"PARSERS": ["absolute-time", "no-spaces-time"]},
                ),
            ]
        ]
    )
    def test_strict_date_order_rejects_misplaced_year(
        self,
        date_string: str,
        order: str,
        strict: str,
        settings: dict[str, Any] | None = None,
    ) -> None:
        """Test that with STRICT_DATE_ORDER, a number that is invalid where
        DATE_ORDER puts it is not read as a two-digit year instead, whether only
        the year or the whole order is enforced (Issue #868)."""
        settings = {
            "DATE_ORDER": order,
            "STRICT_DATE_ORDER": strict,
            "RELATIVE_BASE": datetime(2019, 6, 24),
            **(settings or {}),
        }
        self.assertIsNone(parse(date_string, settings=settings))

    @parameterized.expand(
        [
            param(*case.args, strict=strict, **case.kwargs)
            for strict in ("year", "all")
            for case in [
                param("31 DEC 10", datetime(2010, 12, 31), order="DMY"),
                param("10 DEC 32", datetime(2032, 12, 10), order="DMY"),
                # A year after the month is where DMY expects it.
                param("DEC 32", datetime(2032, 12, 24), order="DMY"),
                # A missing part is not checked.
                param("DEC 95", datetime(1995, 12, 24), order="MDY"),
                param("12/95", datetime(1995, 12, 24), order="MDY"),
                # A day and a year need PREFER_MONTH_OF_YEAR to fill in the
                # month (#1530).
                param(
                    "13/2020",
                    datetime(2020, 6, 13),
                    order="MDY",
                    settings={"PREFER_MONTH_OF_YEAR": "current"},
                ),
                # A two-digit year is still the last resort (#519).
                param("DEC 95", datetime(1995, 12, 24), order="YMD"),
                param("5 Dec 99", datetime(1999, 12, 5), order="DYM"),
                # A four-digit year cannot be anything else.
                param("2010 DEC 10", datetime(2010, 12, 10), order="DMY"),
                param("12/2017/10", datetime(2017, 10, 12), order="DMY"),
                param("DEC 2017 06", datetime(2017, 12, 6), order="DMY"),
                # A date that starts with a four-digit year is read as year,
                # month and day (#1419).
                param("2017-06-22", datetime(2017, 6, 22), order="DMY"),
                param("2017 06 DEC", datetime(2017, 12, 6), order="DMY"),
                # A lone number next to a four-digit year is the month (#1472).
                param("05/2020", datetime(2020, 5, 24), order="YMD"),
                # The end of a range is dropped.
                param("12-14 June 2021", datetime(2021, 6, 12), order="MDY"),
                param("June 12-14, 2021", datetime(2021, 6, 12), order="MDY"),
                param("12-12 June 2021", datetime(2021, 6, 12), order="DMY"),
                # YMD asks for the year first, and MYD between month and day.
                param("32 DEC 10", datetime(2032, 12, 10), order="YMD"),
                param("95 DEC 10", datetime(1995, 12, 10), order="YMD"),
                param("95年12月10日", datetime(1995, 12, 10), order="YMD"),
                param("DEC 32 10", datetime(2032, 12, 10), order="MYD"),
                # A month name is not checked: "12月" is translated to
                # "december".
                param("95年12月", datetime(1995, 12, 24), order="DMY"),
                param("12 13 December", datetime(2013, 12, 12), order="DMY"),
                # A word that another language reads as a date part does not
                # stop that language: "ago" is August in Spanish.
                param("12 ago 2019", datetime(2019, 8, 12), order="DMY"),
                # Nor does a word with several meanings stop its other
                # meanings: "mar" is Tuesday or March in Spanish.
                param(
                    "mar 13 mar 2010",
                    datetime(2010, 3, 13),
                    order="DMY",
                    languages=["es"],
                ),
                # Nor does a number that is no date part at all stop the
                # no-spaces parser.
                param(
                    "20101231",
                    datetime(2010, 12, 31),
                    order="YMD",
                    settings={"PARSERS": ["absolute-time", "no-spaces-time"]},
                ),
            ]
        ]
    )
    def test_strict_date_order_keeps_valid_dates(
        self,
        date_string: str,
        expected: datetime,
        strict: str,
        order: str,
        languages: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        """Test that STRICT_DATE_ORDER does not change dates whose parts are
        where DATE_ORDER puts them, or that have no ambiguous number (Issue
        #868)."""
        settings = {
            "DATE_ORDER": order,
            "STRICT_DATE_ORDER": strict,
            "RELATIVE_BASE": datetime(2019, 6, 24),
            **(settings or {}),
        }
        self.assertEqual(
            expected, parse(date_string, languages=languages, settings=settings)
        )

    @parameterized.expand(
        [
            param("13/12/10", datetime(2010, 12, 13), order="MDY"),
            param("13/12", datetime(2019, 12, 13), order="MDY"),
            # Through the retry with the day and month swapped (#1180).
            param("01/13/21", datetime(2021, 1, 13), order="DMY"),
            param("06/2017/22", datetime(2017, 6, 22), order="DMY"),
            # DYM and MYD put the year between the day and the month, so the
            # swap changes which of them is read before it.
            param("05 95 13", datetime(1995, 5, 13), order="DYM"),
            param("13 95 12", datetime(1995, 12, 13), order="MYD"),
            param("2017-06-22", datetime(2017, 6, 22), order="YDM"),
            # After a four-digit year, the month and day may be swapped too.
            param("2017-22-06", datetime(2017, 6, 22), order="DMY"),
            # A four-digit year may displace a number read as the year.
            param("31 DEC 2010", datetime(2010, 12, 31), order="MYD"),
            param("14 12 2021", datetime(2021, 12, 14), order="MYD"),
            param("22 2017 06", datetime(2017, 6, 22), order="YDM"),
            param("05 2017 12", datetime(2017, 5, 12), order="YDM"),
            # A CJK date goes through the same swap retry.
            param("10年20月00日", datetime(2000, 10, 20), order="DMY"),
        ]
    )
    def test_strict_date_order_year_keeps_day_month_swaps(
        self, date_string: str, expected: datetime, order: str
    ) -> None:
        """Test that STRICT_DATE_ORDER="year" enforces the position of the year
        only, so a day and a month in each other's place are still swapped
        (Issue #868)."""
        settings = {
            "DATE_ORDER": order,
            "STRICT_DATE_ORDER": "year",
            "RELATIVE_BASE": datetime(2019, 6, 24),
        }
        self.assertEqual(expected, parse(date_string, settings=settings))

    @parameterized.expand(
        [
            param(date_string="13/12/10", order="MDY"),
            param(date_string="13/12", order="MDY"),
            param(date_string="01/13/21", order="DMY"),
            param(date_string="06/2017/22", order="DMY"),
            param(date_string="05 95 13", order="DYM"),
            param(date_string="13 95 12", order="MYD"),
            param(date_string="2017-06-22", order="YDM"),
            param(date_string="2017-22-06", order="DMY"),
            param(date_string="31 DEC 2010", order="MYD"),
            param(date_string="14 12 2021", order="MYD"),
            param(date_string="22 2017 06", order="YDM"),
            param(date_string="05 2017 12", order="YDM"),
            # Other locales must not read it either: "zh" would read it as a
            # relative date, 10 years and 20 months ago.
            param(date_string="10年20月00日", order="DMY"),
        ]
    )
    def test_strict_date_order_all_rejects_day_month_swaps(
        self, date_string: str, order: str
    ) -> None:
        """Test that STRICT_DATE_ORDER="all" also keeps the day and month where
        DATE_ORDER puts them, instead of swapping them when they do not fit
        (Issue #868)."""
        settings = {
            "DATE_ORDER": order,
            "STRICT_DATE_ORDER": "all",
            "RELATIVE_BASE": datetime(2019, 6, 24),
        }
        self.assertIsNone(parse(date_string, settings=settings))

    @parameterized.expand([param(strict="year"), param(strict="all")])
    def test_strict_date_order_does_not_stop_other_parsers(self, strict: str) -> None:
        """Test that a reading rejected by STRICT_DATE_ORDER does not keep the
        other parsers of the locale from reading the date string (Issue #868)."""
        settings = {
            "DATE_ORDER": "DMY",
            "STRICT_DATE_ORDER": strict,
            "PARSERS": ["absolute-time", "relative-time"],
            "RELATIVE_BASE": datetime(2019, 6, 24),
        }
        # The absolute parser would read it as 2032-06-10.
        self.assertEqual(
            datetime(2019, 6, 22, 15, 50),
            parse("32 hours 10 minutes", settings=settings),
        )

    @parameterized.expand(
        [
            param(*case.args, languages=languages, **case.kwargs)
            for languages in (None, ["en"])
            for case in [
                # The absolute parser.
                param("December 31, 2020", datetime(2020, 12, 31)),
                # The relative parser.
                param("tomorrow", datetime(2019, 6, 25)),
            ]
        ]
    )
    def test_other_parsers_read_what_no_format_parses(
        self,
        date_string: str,
        expected: datetime,
        languages: list[str] | None = None,
    ) -> None:
        """Test that by default, a string that none of the date_formats parses
        is read by the other parsers (Issue #868)."""
        settings = {"RELATIVE_BASE": datetime(2019, 6, 24)}
        self.assertEqual(
            expected,
            parse(
                date_string,
                date_formats=["%d/%m/%Y"],
                languages=languages,
                settings=settings,
            ),
        )

    @parameterized.expand(
        [
            param(*case.args, languages=languages, **case.kwargs)
            for languages in (None, ["en"])
            for case in [
                param("32 DEC 10", ["%d %b %y"]),
                param("32 DEC 95", ["%d %b %y"]),
                # By default, "sv" reads it as year, month and day, "en" does not.
                param("31 FEB 10", ["%d %b %y"]),
                # By default, it is read as month, day and year.
                param("12/31/2020", ["%d/%m/%Y"]),
            ]
        ]
    )
    def test_custom_formats_only_rejects_what_no_format_parses(
        self,
        date_string: str,
        date_formats: list[str],
        languages: list[str] | None = None,
    ) -> None:
        """Test that with PARSERS set to ["custom-formats"], a string that none
        of the date_formats parses is not read by the other parsers, which would
        take a number for another part of the date (Issue #868)."""
        settings = {
            "PARSERS": ["custom-formats"],
            "RELATIVE_BASE": datetime(2019, 6, 24),
        }
        self.assertIsNone(
            parse(
                date_string,
                date_formats=date_formats,
                languages=languages,
                settings=settings,
            )
        )

    @parameterized.expand(
        [
            param(date_string, languages=languages)
            for languages in (None, ["en"])
            for date_string in ("Time", "(m)")
        ]
    )
    def test_other_parsers_reject_dateless_strings(
        self, date_string: str, languages: list[str] | None
    ) -> None:
        """Test that a string with no date in it is not parsed as today when
        none of the date_formats parses it."""
        self.assertIsNone(
            parse(date_string, date_formats=["%d.%m.%Y %H:%M"], languages=languages)
        )

    @parameterized.expand(
        [
            param(*case.args, languages=languages, **case.kwargs)
            for languages in (None, ["en"])
            for case in [
                param("31 DEC 10", ["%d %b %y"], datetime(2010, 12, 31)),
                param("31 DEC 95", ["%d %b %y"], datetime(1995, 12, 31)),
            ]
        ]
    )
    def test_custom_formats_only_keeps_what_a_format_parses(
        self,
        date_string: str,
        date_formats: list[str],
        expected: datetime,
        languages: list[str] | None = None,
    ) -> None:
        """Test that with PARSERS set to ["custom-formats"], a string that one
        of the date_formats parses is still parsed (Issue #868)."""
        settings = {
            "PARSERS": ["custom-formats"],
            "RELATIVE_BASE": datetime(2019, 6, 24),
        }
        self.assertEqual(
            expected,
            parse(
                date_string,
                date_formats=date_formats,
                languages=languages,
                settings=settings,
            ),
        )


def test_public_parse_methods_return_date_and_period() -> None:
    relative_base = datetime(2020, 1, 1)
    assert DateParser().parse(
        "2020-03-04", _parse_absolute, settings={"RELATIVE_BASE": relative_base}
    ) == (datetime(2020, 3, 4), "day")
    assert freshness_date_parser.parse(
        "2 day ago", settings.replace(RELATIVE_BASE=relative_base)
    ) == (datetime(2019, 12, 30), "day")


def test_parse_method_without_parts() -> None:
    def parse_method(date_string: str, **kwargs: Any) -> tuple[datetime, str | None]:
        return datetime(2020, 1, 2), "day"

    assert DateParser().parse("foo", parse_method) == (datetime(2020, 1, 2), "day")


if __name__ == "__main__":
    unittest.main()
