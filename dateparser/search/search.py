from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime
from itertools import chain, islice
from typing import Any, TypedDict

import regex as re
from dateutil.relativedelta import relativedelta

from dateparser.conf import Settings, apply_settings, check_settings
from dateparser.custom_language_detection.language_mapping import map_languages
from dateparser.date import DateData, DateDataParser
from dateparser.freshness_date_parser import _UNITS
from dateparser.languages.loader import LocaleDataLoader
from dateparser.languages.locale import _WEEKDAY_MODIFIERS, PUNCTUATION, Locale
from dateparser.search.ngram_search import _DateResult, _NgramDateSearch
from dateparser.search.text_detection import FullTextLanguageDetector
from dateparser.utils import _get_localzone, _now, apply_timezone, localize_timezone
from dateparser.utils.time_spans import detect_time_span, generate_time_span

RELATIVE_REG = re.compile("(ago|in|from now|tomorrow|today|yesterday)")

# How a relative expression looks once translated. A single word such as "today"
# turns into several words ("0 day ago"), which is why the translation of a
# chunk can hold more words than the text it was translated from.
TRANSLATED_RELATIVE_REG = re.compile(
    rf"\bin \d+ (?:{_UNITS})s?\b|\b\d+ (?:{_UNITS})s? ago\b"
)

# Drop "am" unless it follows a 12-hour time: German "am" ("on the") also
# translates to "am", and an AM written before the hour, as in Chinese
# "上午8点", would otherwise be read as the AM of the number before it.
_NON_MERIDIEM_AM_REG = re.compile(
    r"(?<!\b(?:0?[1-9]|1[0-2])(?:[:.][0-5]\d)?\s*)\bam\b|\bam(?=\d)"
)

# A lone word this short that translates into a bare weekday, month or unit
# name is too weak a signal to trust the language detected from it, e.g.
# "car" is an abbreviation of Wednesday in Turkish.
_AMBIGUOUS_ABBREVIATION_REG = re.compile(r"[a-zA-Z]{1,3}")

# A fragment made up of just a (possibly ordinal) day number, with at most a
# connector word before it, e.g. "12th" in "12th - 13th April 2019", or "the
# 28th" in "from the 28th to the 2nd of January 2024": the first half of an
# explicit date range whose month/year must be filled in from the second,
# complete, half.
_BARE_DAY_REG = re.compile(
    r"(?:^|\b(?:the|from|between|on)\s+)(\d{1,2})(?:st|nd|rd|th)?\.?$",
    re.IGNORECASE,
)

# What has to separate the bare day fragment above from the full date after
# it, in the original text, for the two to count as one explicit range, e.g.
# "-" in "12th - 13th April 2019" or "to" in "from the 28th to the 2nd of
# January 2024". Anything else between them, e.g. a new sentence, means the
# two dates are unrelated.
_RANGE_CONNECTOR_REG = re.compile(r"\A\s*(?:[-–—]|to|until)\s*\Z", re.IGNORECASE)


# A quantity of time ending a translated chunk, e.g. "50 year in" from "50
# years after".
_TRAILING_QUANTITY_REG = re.compile(
    rf"\s((?:in )?(\d+) ((?:{_UNITS})s?(?: (?:ago|in))?))$"
)

# A relative expression as translated, e.g. "in 2 day" from Chinese "后天",
# which no space separates from a number before it in languages written without
# spaces, e.g. "2020-9-1in 2 day" from "2020年9月1日后天", nor its number from
# its unit, e.g. "2day ago" from "2天前".
_GLUED_RELATIVE_REG = re.compile(
    rf"in \d+ (?:{_UNITS})s?(?![a-z])|(?<![\d.])\d+ ?(?:{_UNITS})s? ago(?![a-z])"
)
_NUMERIC_DATE_REG = re.compile(r"\d[-/.]\d+[-/.]\d")
_BARE_UNIT_REG = re.compile(rf"(?:{_UNITS})[,:]?")
_SEPARATORS = f"{PUNCTUATION}，、 "

_MAX_TRAILING_WORDS = 3
"""Words after a relative expression, e.g. "5 pm" after "in 1 day", that
:meth:`_ExactLanguageSearch.split_by_relative_expression` keeps with it."""

_MAX_CONTEXT_WORDS = 3
"""Skipped words before a word, e.g. "a las" before "13h", that
:meth:`_ExactLanguageSearch.split_around_skipped_words` translates it with."""

_MAX_QUANTITY_SPLITS = 8
"""Quantities, e.g. "fifty years after" in "Sep 15, 2026 10:50 AM fifty years
after fifty years after", that :meth:`_ExactLanguageSearch.parse_found_objects`
splits off the end of a chunk, one after the other, before it treats what is
left like any other chunk that does not parse."""

_MAX_EXPRESSION_CUTS = 50
"""Positions, closest to the end of a chunk opposite to a numeric date first,
at which :meth:`_ExactLanguageSearch.split_off_numeric_date` tries to split a
relative expression, e.g. "后天", off the chunk."""

_MAX_QUANTITY_WORDS = 16
"""Words, not counting the skipped ones at the end of a chunk, among which
:meth:`_ExactLanguageSearch.split_off_trailing_quantity` looks for the words a
quantity is written with, e.g. "in just about twenty five years from now"."""


def _is_weekday_modifier(word: str) -> bool:
    return word.strip().strip(PUNCTUATION) in _WEEKDAY_MODIFIERS


def _has_weekday_modifier(text: str) -> bool:
    return any(_is_weekday_modifier(word) for word in text.split())


_STRIPPED_CHARS = " .,:：，、-'\""


def _clean_substring(substring: str, skip: AbstractSet[str]) -> str:
    """Strip the punctuation around *substring*, including that of *skip*,
    e.g. "/", but keep a closing bracket opened within it, e.g. in
    "May 5 (5pm)".

    A closing bracket is dropped as long as the text has more of them than of
    the opening brackets of its kind. The text is only ever shortened at its
    ends, so it is tracked as the span ``[start, end)`` of *substring*, along
    with the number of brackets in it, instead of being cut, and counted, over
    and over: dropping a lot of brackets, or words, takes a time linear in the
    length of *substring*.
    """
    start, end = 0, len(substring)
    brackets = {char: substring.count(char) for char in "()[]"}

    def drop(first: int, last: int) -> None:
        for char in brackets:
            brackets[char] -= substring.count(char, first, last)

    first_space = -1
    first_is_skipped: tuple[int, int, bool] | None = None
    while True:
        while start < end and substring[start] in _STRIPPED_CHARS:
            start += 1
        while end > start and substring[end - 1] in _STRIPPED_CHARS:
            end -= 1
        while start < end and substring[start] in "([":
            brackets[substring[start]] -= 1
            start += 1
        closing = substring[end - 1] if end > start else ""
        if (
            closing in {")", "]"}
            and brackets[closing] > brackets["(" if closing == ")" else "["]
        ):
            brackets[closing] -= 1
            end -= 1
            continue
        if first_space < start:
            first_space = substring.find(" ", start, end)
        if not start <= first_space < end:
            return substring[start:end]  # no space, so no word to skip
        if first_space + 1 < end:
            if first_is_skipped is None or first_is_skipped[:2] != (start, first_space):
                first = substring[start:first_space]
                first_is_skipped = (
                    start,
                    first_space,
                    first in skip and not any(char.isalnum() for char in first),
                )
            if first_is_skipped[2]:
                drop(start, first_space + 1)
                start = first_space + 1
                continue
        last_space = substring.rfind(" ", start, end)
        if last_space > start:
            last = substring[last_space + 1 : end]
            if last in skip and not any(char.isalnum() for char in last):
                drop(last_space, end)
                end = last_space
                continue
        return substring[start:end]


def _trim_connectors(
    text: str, substrings: Sequence[str], skip: AbstractSet[str]
) -> list[str]:
    """Strip the words of *skip* that end each of *substrings* followed right
    away in *text* by the next one, e.g. "and" in "yesterday and"."""
    positions = []
    start = 0
    for substring in substrings:
        position = text.find(substring, start)
        positions.append(position)
        if position != -1:
            start = position + len(substring)
    trimmed = list(substrings)
    for index, (substring, position, next_position) in enumerate(
        zip(substrings, positions, positions[1:], strict=False)
    ):
        if position == -1 or next_position == -1:
            continue
        if text[position + len(substring) : next_position].strip(" ([{\"'"):
            # Words such as German "Uhr" are skipped as well, and are part of
            # the date unless another date follows them.
            continue
        words = substring.split(" ")
        while len(words) > 1 and words[-1].lower() in skip:
            words.pop()
        trimmed[index] = " ".join(words)
    return trimmed


def _join_weekday_modifiers(
    item_units: Sequence[str], original_units: Sequence[str], separator: str
) -> tuple[list[str], list[str]]:
    """Join each weekday modifier of *item_units* to the unit after it, and
    the matching *original_units* likewise, so that a group of units cannot
    separate a modifier from its weekday."""
    item_joined: list[str] = []
    original_joined: list[str] = []
    after_modifier = False
    for item_unit, original_unit in zip(item_units, original_units, strict=True):
        if after_modifier:
            item_joined[-1] += separator + item_unit
            original_joined[-1] += separator + original_unit
        else:
            item_joined.append(item_unit)
            original_joined.append(original_unit)
        after_modifier = _is_weekday_modifier(item_unit)
    return item_joined, original_joined


def _last_relative_base(
    parsed: Iterable[tuple[DateData, bool]], relative_base: datetime | None
) -> datetime | None:
    """Return the date that a date written after *parsed* is relative to: that
    of the last of them that is a date and not relative itself, or else
    *relative_base*, the one that applied before them.

    Handing over each date as it is found, instead of looking for the last one
    in the list of all of them, keeps the time spent on a date from growing with
    the number of words before it that are not dates.
    """
    for date_data, is_relative in parsed:
        if not is_relative and date_data["date_obj"] is not None:
            relative_base = date_data["date_obj"]
    return relative_base


class _SearchResult(TypedDict):
    Language: str | None
    Dates: list[tuple[str, datetime]] | None


def date_is_relative(translation: str) -> bool:
    return re.search(RELATIVE_REG, translation) is not None


def _time_span_base_date(settings: Settings) -> datetime:
    """Return the base date of a time span.

    Unless TO_TIMEZONE or RETURN_AS_TIMEZONE_AWARE=True needs an aware date,
    it is RELATIVE_BASE or the current time in TIMEZONE, as given. Otherwise
    it is made aware the way FreshnessDateParser makes the base date of a
    relative date such as "1 day ago".
    """
    if not (settings.TO_TIMEZONE or settings.RETURN_AS_TIMEZONE_AWARE is True):
        return settings.RELATIVE_BASE or _now(settings)
    local = "local" in settings.TIMEZONE.lower()
    if settings.RELATIVE_BASE:
        base_date = settings.RELATIVE_BASE
        if not local:
            base_date = localize_timezone(base_date, settings.TIMEZONE)
        if not base_date.tzinfo:
            base_date = base_date.replace(tzinfo=_get_localzone())
        return base_date
    if local:
        return datetime.now(_get_localzone())
    return apply_timezone(datetime.now(UTC), settings.TIMEZONE)


def _apply_output_timezone(date_obj: datetime, settings: Settings) -> datetime:
    """Apply TO_TIMEZONE and RETURN_AS_TIMEZONE_AWARE to a time span date, as
    FreshnessDateParser applies them to a relative date found in text without
    a time zone. One difference: with the default RETURN_AS_TIMEZONE_AWARE,
    a span from an aware RELATIVE_BASE stays aware, as it was before these
    settings applied to spans."""
    if settings.TO_TIMEZONE:
        date_obj = apply_timezone(date_obj, settings.TO_TIMEZONE)
    aware = settings.RETURN_AS_TIMEZONE_AWARE
    aware_base = bool(settings.RELATIVE_BASE and settings.RELATIVE_BASE.tzinfo)
    if not aware or (aware == "default" and not aware_base):
        date_obj = date_obj.replace(tzinfo=None)
    return date_obj


def _add_time_span_results(
    results: list[_DateResult], text: str, settings: Settings
) -> list[_DateResult]:
    """Append time span start/end dates if RETURN_TIME_SPAN is enabled."""
    if getattr(settings, "RETURN_TIME_SPAN", False):
        span_info = detect_time_span(text)
        if span_info:
            try:
                start_date, end_date = generate_time_span(
                    span_info, _time_span_base_date(settings), settings
                )
                start_date = _apply_output_timezone(start_date, settings)
                end_date = _apply_output_timezone(end_date, settings)
            except (OverflowError, ValueError):
                # The quantity is too large for the span to be a date: an
                # end before the year 1 or after 9999 raises ValueError, and
                # a time zone change past those years raises OverflowError.
                # A local time zone that cannot be determined raises
                # ValueError too (after a FutureWarning), and the span is not
                # returned, as a relative date is not.
                return results
            matched_text = span_info["matched_text"]
            results.append((matched_text + " (start)", start_date, "day"))
            results.append((matched_text + " (end)", end_date, "day"))
    return results


class _ExactLanguageSearch:
    def __init__(self, loader: LocaleDataLoader) -> None:
        self.loader = loader

    def get_current_language(self, shortname: str) -> Locale:
        return self.loader.get_locale(shortname)

    def search(
        self, shortname: str, text: str, settings: Settings
    ) -> tuple[list[str], list[str]]:
        language = self.get_current_language(shortname)
        return language.translate_search(text, settings=settings)

    def choose_best_split(
        self,
        possible_parsed_splits: Sequence[list[tuple[DateData, bool]]],
        possible_substrings_splits: Sequence[list[str]],
    ) -> tuple[list[tuple[DateData, bool]], list[str]]:
        rating: list[list[float]] = []
        for i in range(len(possible_parsed_splits)):
            num_substrings = len(possible_substrings_splits[i])
            num_substrings_without_digits = 0
            not_parsed = 0
            for j, item in enumerate(possible_parsed_splits[i]):
                if item[0]["date_obj"] is None:
                    not_parsed += 1
                if not any(char.isdigit() for char in possible_substrings_splits[i][j]):
                    num_substrings_without_digits += 1
            rating.append(
                [
                    num_substrings,
                    0
                    if not_parsed == 0
                    else (float(not_parsed) / float(num_substrings)),
                    0
                    if num_substrings_without_digits == 0
                    else (float(num_substrings_without_digits) / float(num_substrings)),
                ]
            )
            best_index, _best_rating = min(
                enumerate(rating), key=lambda p: (p[1][1], p[1][0], p[1][2])
            )
        return (
            possible_parsed_splits[best_index],
            possible_substrings_splits[best_index],
        )

    def split_by(
        self, item: str, original: str, splitter: str
    ) -> list[list[list[str]]]:
        item_all_split, original_all_split = _join_weekday_modifiers(
            item.split(splitter), original.split(splitter), splitter
        )
        if len(item_all_split) <= 3:
            return [[item_all_split, original_all_split]]

        all_possible_splits = [[item_all_split, original_all_split]]
        for i in range(2, 4):
            item_partially_split = []
            original_partially_split = []
            for j in range(0, len(item_all_split), i):
                item_join = splitter.join(item_all_split[j : j + i])
                original_join = splitter.join(original_all_split[j : j + i])
                item_partially_split.append(item_join)
                original_partially_split.append(original_join)
            all_possible_splits.append([item_partially_split, original_partially_split])
        return all_possible_splits

    def split_by_relative_expression(
        self,
        parser: DateDataParser,
        item: str,
        original: str,
        language: Locale,
        settings: Settings,
    ) -> list[list[list[str]]]:
        """Split a chunk into a relative expression and the date next to it.

        A word translated into a multi-word relative expression gives the
        translation more separators than the text it was translated from, which
        is what keeps the splitters above from lining the two up. Cutting the
        chunk in two where the expression starts or ends lines them up again,
        once the words the expression part was translated from are known and
        the other part turns out to be the date it was written next to.
        """
        if not TRANSLATED_RELATIVE_REG.search(item):
            return []
        words = original.split()
        # Skipped words, e.g. "and", have no counterpart in the translation.
        kept = [
            index
            for index, word in enumerate(words)
            if language.translate(word, settings=settings).strip()
        ]
        possible_splits: list[list[list[str]]] = []
        for match in TRANSLATED_RELATIVE_REG.finditer(item):
            # The expression starts or ends the chunk, which leaves a single
            # boundary to cut it at. The date part keeps one word per original
            # one, the other part holds the expression, which may be translated
            # from several words, e.g. "next week", and may have a few more
            # words after it, e.g. "tomorrow at 5pm", so a date after it starts
            # at the first of those words that lines up.
            cuts = []
            if len(item[match.end() :].split()) <= _MAX_TRAILING_WORDS:
                cuts.append((match.start(), True))
            if not item[: match.start()].strip():
                later_spaces = [
                    index
                    for index, char in enumerate(item)
                    if char == " " and index > match.end()
                ]
                cuts.append((match.end(), False))
                cuts.extend(
                    (index, False) for index in later_spaces[:_MAX_TRAILING_WORDS]
                )
            date_after_found = False
            for cut, date_first in cuts:
                parts = [item[:cut].strip(), item[cut:].strip()]
                if not all(parts) or (date_after_found and not date_first):
                    continue
                date, expression_part = parts if date_first else parts[::-1]
                size = len(date.split())
                if size >= len(kept):
                    continue
                boundary = size if date_first else len(kept) - size
                # Skipped words between the two parts, e.g. "and", usually
                # belong to neither, but some only translate as part of the
                # expression, e.g. Arabic "خلال" ("within") as "in".
                gap_start = kept[boundary - 1] + 1
                gap_end = kept[boundary]
                for expression_start, expression_end in (
                    (gap_end, len(words)) if date_first else (0, gap_start),
                    (gap_start, len(words)) if date_first else (0, gap_end),
                ):
                    expression = " ".join(words[expression_start:expression_end])
                    translation = " ".join(
                        chain.from_iterable(
                            language.translate_search(expression, settings=settings)[0]
                        )
                    )
                    if translation.replace(" ", "") == expression_part.replace(" ", ""):
                        break
                else:
                    # The words next to the boundary are not the ones the
                    # expression part was translated from: some other word of
                    # the chunk also changed the word count, and only made the
                    # one above add up. Spaces are ignored because a whole
                    # chunk keeps "5pm" together, which alone gives "5 pm".
                    continue
                if any(
                    parser.get_date_data(part)["date_obj"] is None for part in parts
                ):
                    # There is no date next to the expression, so cutting the
                    # chunk would report the expression and drop the rest of
                    # it, or the words after the expression are not part of it.
                    continue
                date_original = (
                    " ".join(words[: kept[boundary - 1] + 1])
                    if date_first
                    else " ".join(words[kept[boundary] :])
                )
                if not date_first:
                    date_after_found = True
                possible_splits.append(
                    [
                        parts,
                        [date_original, expression]
                        if date_first
                        else [expression, date_original],
                    ]
                )
        return possible_splits

    def split_off_trailing_words(
        self, parser: DateDataParser, item: str, original: str
    ) -> list[list[list[str]]]:
        """Split a chunk into the longest date it starts with and the words
        after it, when those words are the same in the original text."""
        words = item.split()
        for end in range(min(len(words) - 1, 10), 0, -1):
            rest = " ".join(words[end:])
            if not original.lower().endswith(" " + rest) or all(
                word.isdigit() for word in words[:end]
            ):
                break
            date = " ".join(words[:end])
            if parser.get_date_data(date)["date_obj"] is not None:
                cut = len(original) - len(rest)
                return [[[date, rest], [original[:cut], original[cut:]]]]
        return []

    def split_around_skipped_words(
        self, item: str, original: str, language: Locale, settings: Settings
    ) -> list[list[list[str]]]:
        """Split a chunk by spaces, ignoring the words its translation skips.

        Words like "and" or "of" are left out of the translation but not of
        the original text, so splitting both by spaces does not line them up.
        Each part of the original text spans from its first word that is not
        skipped to its last one.
        """
        words = original.split()
        kept = []
        translations = []
        start = 0
        for index in range(len(words)):
            # Skipped words before a word can change how it translates, e.g.
            # "13h" is a quantity of hours but "à 13h" a time of day.
            context_start = max(start, index - _MAX_CONTEXT_WORDS)
            translation = language.translate(
                " ".join(words[context_start : index + 1]), settings=settings
            ).split()
            if len(translation) > 1:
                return []
            if translation:
                kept.append(index)
                translations.extend(translation)
                start = index + 1
        item_words = item.split()
        if len(kept) == len(words) or len(kept) != len(item_words):
            return []
        if any(word.isdigit() and word not in translations for word in item_words):
            # A number made of several words, e.g. "25" from "twenty five",
            # has no single word to line up with.
            return []
        units: list[list[int]] = []
        for k in range(len(kept)):
            # A weekday modifier and its weekday make a single unit, which also
            # takes the word after "of", e.g. "last friday of march".
            if k and (
                _is_weekday_modifier(item_words[k - 1])
                or (
                    k > 1
                    and _is_weekday_modifier(item_words[k - 2])
                    and "of"
                    in (word.lower() for word in words[kept[k - 1] + 1 : kept[k]])
                )
            ):
                units[-1].append(k)
            else:
                units.append([k])
        sizes = [1] if len(units) <= 3 else [1, 2, 3]
        possible_splits = []
        for size in sizes:
            groups = [
                [*chain.from_iterable(units[start : start + size])]
                for start in range(0, len(units), size)
            ]
            possible_splits.append(
                [
                    [
                        " ".join(item_words[group[0] : group[-1] + 1])
                        for group in groups
                    ],
                    [
                        " ".join(words[kept[group[0]] : kept[group[-1]] + 1])
                        for group in groups
                    ],
                ]
            )
        return possible_splits

    def split_months_sharing_year(
        self,
        parser: DateDataParser,
        item: str,
        original: str,
        language: Locale,
        settings: Settings,
    ) -> list[list[list[str]]]:
        """Split a chunk naming several months and one trailing year that
        applies to all of them, e.g. "April and May 2019", into one "Month
        Year" part per month, so each gets the shared year instead of only
        the last month getting it and the others the current year, or none.
        """
        aligned = self.split_around_skipped_words(item, original, language, settings)
        if not aligned:
            return []
        # The first split split_around_skipped_words returns always puts one
        # word of item in each part, however many parts there are.
        translated_words, original_words = aligned[0]
        if len(translated_words) < 3:
            return []
        *month_words, year_word = translated_words
        if parser.get_date_data(year_word)["parts"] != ("year",):
            return []
        if any(
            parser.get_date_data(word)["parts"] != ("month",) for word in month_words
        ):
            return []
        return [
            [
                [f"{word} {year_word}" for word in month_words],
                original_words[:-1],
            ]
        ]

    def split_off_trailing_quantity(
        self, item: str, original: str, language: Locale, settings: Settings
    ) -> tuple[list[str], list[str]] | None:
        """Split a chunk that ends with a quantity written in words, e.g.
        “Sep 15, 2026 10:50 AM Fifty years after”, into the rest and that
        quantity, so that the rest is searched as if the quantity were not
        there."""
        match = _TRAILING_QUANTITY_REG.search(item)
        if not match:
            return None
        quantity, number, unit = match[1], match[2], match[3]
        try:
            small = int(number) <= 12
        except ValueError:
            # More digits than int() accepts, so not a small quantity.
            small = False
        if small:
            # Small quantities, e.g. "a year", more often mean a rate or a
            # duration than a date.
            return None

        def translate(words: list[str]) -> list[str]:
            return language.translate_search(" ".join(words), settings=settings)[0]

        words = original.split()
        # Skipped words at the end of the chunk, e.g. "and", stay with the
        # quantity however many there are, so its words are looked for before
        # them, and it is not made of skipped words alone.
        skipped = 0
        while skipped < len(words) and not language.translate(
            words[-1 - skipped], settings=settings
        ):
            skipped += 1
        for size in range(
            2 + skipped, min(len(words), skipped + _MAX_QUANTITY_WORDS + 1)
        ):
            expression = words[-size:]
            if any(char.isdigit() for char in expression[0]):
                break
            # The first word is the number, e.g. "fifty", or a word before it,
            # e.g. "after", and the other words end with the unit, e.g.
            # "years after", translated as "year in".
            rest = translate(expression[1:])
            if (
                len(rest) == 1
                and rest[0] != quantity
                and f" {rest[0]}".endswith(f" {unit}")
                and translate(expression) == [quantity]
            ):
                date = words[:-size]
                # Skipped words before the quantity, e.g. "and", belong to
                # neither part.
                while date and not language.translate(date[-1], settings=settings):
                    date.pop()
                return (
                    [item[: match.start()], quantity],
                    [" ".join(date).rstrip(PUNCTUATION), " ".join(expression)],
                )
        return None

    def split_off_numeric_date(
        self,
        parser: DateDataParser,
        item: str,
        original: str,
        language: Locale,
        settings: Settings,
    ) -> list[list[list[str]]]:
        """Split a chunk made of a relative expression and a numeric date
        next to it, e.g. “2020年9月1日，后天”, which parses as the relative
        expression alone, into the two."""
        for match in _GLUED_RELATIVE_REG.finditer(item):
            before = item[: match.start()].strip(_SEPARATORS)
            after = item[match.end() :].strip(_SEPARATORS)
            if bool(before) == bool(after):
                continue
            date = before or after
            if (
                not _NUMERIC_DATE_REG.search(date)
                or _GLUED_RELATIVE_REG.search(date)
                or parser.get_date_data(date)["date_obj"] is None
            ):
                continue
            expression = match[0].replace(" ", "")
            # The expression is the shortest end of the chunk, on the side
            # opposite to the date, that translates into it.
            cuts = (
                len(original) - size if before else size
                for size in range(1, len(original))
            )
            word_cuts = (
                cut
                for cut in cuts
                if "no_word_spacing" in language.info
                or not (original[cut - 1].isalnum() and original[cut].isalnum())
            )
            for cut in islice(word_cuts, _MAX_EXPRESSION_CUTS):
                original_date, original_expression = (
                    (original[:cut], original[cut:])
                    if before
                    else (original[cut:], original[:cut])
                )
                translation = "".join(
                    chain.from_iterable(
                        language.translate_search(
                            original_expression.strip(_SEPARATORS), settings=settings
                        )[0]
                    )
                )
                if translation.replace(" ", "") == expression:
                    parts = [date, match[0]]
                    originals = [
                        original_date.strip(_SEPARATORS),
                        original_expression.strip(_SEPARATORS),
                    ]
                    if after:
                        parts.reverse()
                        originals.reverse()
                    return [[parts, originals]]
        return []

    def split_off_leading_number(
        self, parser: DateDataParser, item: str, original: str
    ) -> list[list[list[str]]]:
        """Split a chunk that starts with a number into that number and the
        rest, to find a date written after a number that is not part of it,
        e.g. the decimals of “-58.5” before “06 Mar 2009”. A unit without a
        number, e.g. the “Week” of “Week, 15 November 2020”, is dropped
        instead."""
        number, _, rest = item.partition(" ")
        original_number, _, original_rest = original.partition(" ")
        if number.isdigit() and number == original_number:
            split = [[number, rest], [original_number, original_rest]]
        elif _BARE_UNIT_REG.fullmatch(number) and len(rest.split()) == len(
            original_rest.split()
        ):
            split = [[rest], [original_rest]]
        else:
            return []
        if parser.get_date_data(rest)["date_obj"] is None:
            return []
        return [split]

    def split_if_not_parsed(
        self,
        parser: DateDataParser,
        item: str,
        original: str,
        language: Locale,
        settings: Settings,
    ) -> list[list[list[str]]]:
        splitters = [",", "،", "——", "—", "–", ".", " "]
        possible_splits = self.split_off_leading_number(parser, item, original)
        possible_splits += self.split_months_sharing_year(
            parser, item, original, language, settings
        )
        misaligned = False
        for splitter in splitters:
            if splitter not in item or item.count(splitter) != original.count(splitter):
                continue
            if (
                splitter == " "
                and item != original
                and any(
                    not language.translate(word, settings=settings).strip()
                    for word in original.split()
                )
            ):
                # A skipped word, e.g. "and", has no counterpart in the
                # translation, so the words of both only line up by chance,
                # unless the language is searched untranslated.
                misaligned = True
                continue
            possible_splits.extend(self.split_by(item, original, splitter))
        if not possible_splits or misaligned:
            # Only when no splitter lines up, or skipped words keep spaces from
            # doing so, so that a chunk which already splits keeps being split
            # exactly the way it is split today.
            possible_splits += self.split_by_relative_expression(
                parser, item, original, language, settings
            ) or self.split_around_skipped_words(item, original, language, settings)
        if not possible_splits:
            possible_splits = self.split_off_trailing_words(parser, item, original)
        return possible_splits

    def parse_item(
        self,
        parser: DateDataParser,
        item: str,
        translated_item: str,
        relative_base: datetime | None,
        need_relative_base: bool,
    ) -> tuple[DateData, bool]:
        item = item.replace("ngày", "")
        item = _NON_MERIDIEM_AM_REG.sub("", item)
        parsed_item = parser.get_date_data(item)
        is_relative = date_is_relative(translated_item)

        # A weekday modifier, e.g. "last" in "last friday", is relative to the
        # current date, not to a date found earlier in the text.
        if need_relative_base and relative_base and not _has_weekday_modifier(item):
            settings = parser._settings
            parser._settings = settings.replace(RELATIVE_BASE=relative_base)
            try:
                parsed_item = parser.get_date_data(item)
            finally:
                parser._settings = settings
        return parsed_item, is_relative

    def parse_found_objects(  # noqa: PLR0912, PLR0915
        self,
        parser: DateDataParser,
        to_parse: Sequence[str],
        original: Sequence[str],
        translated: Sequence[str],
        settings: Settings,
        language: Locale,
        relative_base: datetime | None = None,
        quantity_splits_left: int = _MAX_QUANTITY_SPLITS,
        limit: int | None = None,
    ) -> tuple[list[tuple[DateData, bool]], list[str]]:
        """Parse the chunks found in a text, and return the dates found in them
        with the text of each.

        *relative_base* is the date that the first of them is relative to, if
        any, e.g. one found before them.

        *quantity_splits_left* is how many more quantities this call and the
        calls nested in it may split off the end of a chunk, along any chain
        of nested calls.
        """
        parsed: list[tuple[DateData, bool]] = []
        substrings: list[str] = []
        skip = {word.lower() for word in language.info.get("skip", [])}
        need_relative_base = True
        if settings.RELATIVE_BASE:
            need_relative_base = False
        for i, item in enumerate(to_parse):
            if (
                limit is not None
                and len(parsed) >= limit
                # A connector that ends the last date, e.g. "and" in
                # "yesterday and", is trimmed only if another date follows,
                # and so is a bare day fragment, e.g. "12th" in "12th - 13th
                # April 2019", which needs the date after it to be resolved
                # by _fix_date_range_fragments.
                and (
                    len(parsed) > limit
                    or (
                        substrings[-1].rsplit(" ", 1)[-1].lower() not in skip
                        and not _BARE_DAY_REG.search(substrings[-1].strip())
                    )
                )
            ):
                break
            if len(item) <= 2:
                continue

            parsed_item, is_relative = self.parse_item(
                parser, item, translated[i], relative_base, need_relative_base
            )
            if parsed_item["date_obj"]:
                possible_splits = self.split_off_numeric_date(
                    parser, item, original[i], language, settings
                )
                if not possible_splits:
                    parsed.append((parsed_item, is_relative))
                    relative_base = _last_relative_base(parsed[-1:], relative_base)
                    substrings.append(_clean_substring(original[i], skip))
                    continue
            else:
                quantity_split = (
                    self.split_off_trailing_quantity(
                        item, original[i], language, settings
                    )
                    if quantity_splits_left
                    else None
                )
                if quantity_split:
                    sub_parsed, sub_substrings = self.parse_found_objects(
                        parser,
                        quantity_split[0],
                        quantity_split[1],
                        quantity_split[0],
                        settings,
                        language,
                        relative_base=relative_base,
                        quantity_splits_left=quantity_splits_left - 1,
                    )
                    parsed.extend(sub_parsed)
                    relative_base = _last_relative_base(sub_parsed, relative_base)
                    substrings.extend(sub_substrings)
                    continue

                possible_splits = self.split_if_not_parsed(
                    parser, item, original[i], language, settings
                )
                if not possible_splits:
                    continue

            possible_parsed: list[list[tuple[DateData, bool]]] = []
            possible_substrings: list[list[str]] = []
            possible_parts: list[list[tuple[str, str]]] = []
            for split_translated, split_original in possible_splits:
                current_parsed: list[tuple[DateData, bool]] = []
                current_substrings: list[str] = []
                current_parts: list[tuple[str, str]] = []
                current_base = relative_base
                for j, jtem in enumerate(split_translated):
                    if len(jtem) <= 2:
                        continue
                    parsed_jtem, is_relative_jtem = self.parse_item(
                        parser, jtem, jtem, current_base, need_relative_base
                    )
                    current_parsed.append((parsed_jtem, is_relative_jtem))
                    current_base = _last_relative_base(
                        current_parsed[-1:], current_base
                    )
                    current_substrings.append(_clean_substring(split_original[j], skip))
                    current_parts.append((jtem, split_original[j]))
                possible_parsed.append(current_parsed)
                possible_substrings.append(current_substrings)
                possible_parts.append(current_parts)
            parsed_best, substrings_best = self.choose_best_split(
                possible_parsed, possible_substrings
            )
            best_index = next(
                index
                for index, current_parsed in enumerate(possible_parsed)
                if current_parsed is parsed_best
            )
            for parsed_part, substring, (part, original_part) in zip(
                parsed_best, substrings_best, possible_parts[best_index], strict=True
            ):
                if parsed_part[0]["date_obj"]:
                    parsed.append(parsed_part)
                    relative_base = _last_relative_base(parsed[-1:], relative_base)
                    substrings.append(substring)
                    continue
                if part == item or not _has_weekday_modifier(part):
                    continue
                # A part can join several dates, e.g. "last monday and next
                # sunday" after splitting by commas, so split it again.
                sub_parsed, sub_substrings = self.parse_found_objects(
                    parser,
                    [part],
                    [original_part],
                    [part],
                    settings,
                    language,
                    relative_base=relative_base,
                    quantity_splits_left=quantity_splits_left,
                )
                parsed.extend(sub_parsed)
                relative_base = _last_relative_base(sub_parsed, relative_base)
                substrings.extend(sub_substrings)
        return parsed, substrings

    @staticmethod
    def _range_fragment_date(day: int, end_date: datetime) -> datetime | None:
        """Return *day* in the month of *end_date*, or the month before it if
        that is what it takes to land on or before *end_date*, or None if
        neither month has that day, or only the later one does."""
        for base in (end_date, end_date - relativedelta(months=1)):
            try:
                candidate = base.replace(day=day)
            except ValueError:
                continue
            if candidate <= end_date:
                return candidate
        return None

    @staticmethod
    def _fix_date_range_fragments(
        parsed: list[tuple[DateData, bool]], substrings: list[str], text: str
    ) -> tuple[list[tuple[DateData, bool]], list[str]]:
        """
        Fix bare day fragments from an explicit date range, such as "12th"
        in "12th - 13th April 2019": parsed on its own, a lone day number is
        ambiguous (it can be read as a month number) and ends up resolved
        against today's date instead of the month/year of the range it
        belongs to. When such a fragment is immediately followed, across a
        range connector such as "-" or "to", by a fully resolved date, the
        day number is applied to that date's month/year instead, rolled back
        a month if that places it after the date that closes the range. A
        fragment for which no valid day in either month would do that is
        dropped, rather than left with its first, wrong, resolution.
        """
        # The original text position of each substring, needed to tell a
        # range connector between two of them from an unrelated one, e.g. a
        # new sentence.
        positions = []
        start = 0
        for substring in substrings:
            position = text.find(substring, start)
            positions.append(position)
            if position != -1:
                start = position + len(substring)

        drop: set[int] = set()
        for i in range(len(parsed) - 1):
            current_item, current_is_relative = parsed[i]
            next_item, next_is_relative = parsed[i + 1]

            if current_is_relative or next_is_relative:
                continue
            if next_item["date_obj"] is None or next_item["period"] != "day":
                continue

            match = _BARE_DAY_REG.search(substrings[i].strip())
            if not match:
                continue

            position, next_position = positions[i], positions[i + 1]
            if position == -1 or next_position == -1:
                continue
            between = text[position + len(substrings[i]) : next_position]
            if not _RANGE_CONNECTOR_REG.search(between):
                continue

            fixed_date = _ExactLanguageSearch._range_fragment_date(
                int(match[1]), next_item["date_obj"]
            )
            if fixed_date is None:
                drop.add(i)
                continue

            parsed[i] = (
                DateData(
                    date_obj=fixed_date, period="day", locale=current_item["locale"]
                ),
                current_is_relative,
            )

        if not drop:
            return parsed, substrings
        return (
            [item for index, item in enumerate(parsed) if index not in drop],
            [
                substring
                for index, substring in enumerate(substrings)
                if index not in drop
            ],
        )

    def search_parse(
        self,
        shortname: str,
        text: str,
        settings: Settings,
        limit: int | None = None,
    ) -> list[_DateResult]:
        language = self.get_current_language(shortname)
        translated, original = self.search(shortname, text, settings)
        bad_translate_with_search = [
            "vi",
            "hu",
        ]  # splitting done by spaces and some dictionary items contain spaces
        if shortname not in bad_translate_with_search:
            languages = ["en"]
            to_parse = translated
        else:
            languages = [shortname]
            to_parse = original

        parser = DateDataParser(languages=languages, settings=settings)
        parsed, substrings = self.parse_found_objects(
            parser=parser,
            to_parse=to_parse,
            original=original,
            translated=translated,
            settings=settings,
            language=language,
            limit=limit,
        )

        skip = {word.lower() for word in language.info.get("skip", [])}
        substrings = _trim_connectors(text, substrings, skip)
        parsed, substrings = self._fix_date_range_fragments(parsed, substrings, text)
        results: list[_DateResult] = [
            (substring, date_data["date_obj"], date_data["period"])
            for substring, (date_data, _) in zip(substrings, parsed, strict=True)
        ]

        _add_time_span_results(results, text, settings)

        return results


class DateSearchWithDetection:
    """
    Class which executes language detection of string in a natural language, translation of a given string,
    search of substrings which represent date and/or time and parsing of these substrings.

    """

    def __init__(self) -> None:
        self.loader = LocaleDataLoader()
        self.available_language_map = self.loader.get_locale_map()
        self.search = _ExactLanguageSearch(self.loader)
        self.ngram_search = _NgramDateSearch()

    def _get_candidate_languages(
        self, detected_language: str | None, languages: Iterable[str] | None
    ) -> list[str]:
        candidates = []
        if detected_language:
            candidates.append(detected_language)

        if isinstance(languages, (list, tuple, AbstractSet)) and len(languages) > 1:
            candidates.extend(languages)

        return list(dict.fromkeys(candidates))

    def _is_ambiguous_abbreviation(
        self, substring: str, shortname: str, settings: Settings
    ) -> bool:
        if not _AMBIGUOUS_ABBREVIATION_REG.fullmatch(substring):
            return False
        translation = self.loader.get_locale(shortname).translate(
            substring, settings=settings
        )
        if not translation.isalpha():
            return False
        english = self.loader.get_locale("en")
        return english.translate(substring, settings=settings) != translation

    def _drop_ambiguous_abbreviations(
        self, dates: list[_DateResult], shortname: str, settings: Settings
    ) -> list[_DateResult]:
        return [
            date
            for date in dates
            if not self._is_ambiguous_abbreviation(date[0], shortname, settings)
        ]

    @apply_settings
    def detect_language(
        self,
        text: str,
        languages: Iterable[str] | None,
        settings: Settings | dict[str, Any] | None = None,
        detect_languages_function: Callable[..., list[str]] | None = None,
    ) -> str | None:
        assert isinstance(settings, Settings)
        if detect_languages_function and not languages:
            detected_languages = detect_languages_function(
                text,
                confidence_threshold=settings.LANGUAGE_DETECTION_CONFIDENCE_THRESHOLD,
            )
            detected_languages = (
                map_languages(detected_languages) or settings.DEFAULT_LANGUAGES
            )
            return detected_languages[0] if detected_languages else None

        locales = None
        if isinstance(languages, (list, tuple, AbstractSet)):
            if all(language in self.available_language_map for language in languages):
                locales = [
                    self.available_language_map[language] for language in languages
                ]
            else:
                unsupported_languages = set(languages) - set(
                    self.available_language_map.keys()
                )
                raise ValueError(
                    f"Unknown language(s): {', '.join(map(repr, unsupported_languages))}"
                )
        elif languages is not None:
            raise TypeError(
                f"languages argument must be a list ({type(languages)!r} given)"
            )

        if locales:
            language_detector = FullTextLanguageDetector(languages=locales)
        else:
            language_detector = FullTextLanguageDetector(
                list(self.available_language_map.values())
            )

        return language_detector._best_language(text) or (
            settings.DEFAULT_LANGUAGES[0] if settings.DEFAULT_LANGUAGES else None
        )

    @apply_settings
    def search_dates(
        self,
        text: str,
        languages: Iterable[str] | None = None,
        settings: Settings | dict[str, Any] | None = None,
        detect_languages_function: Callable[..., list[str]] | None = None,
        strategy: str = "split",
        date_formats: Iterable[str] | None = None,
    ) -> _SearchResult:
        """
        Find all substrings of the given string which represent date and/or time and parse them.

        :param text:
            A string in a natural language which may contain date and/or time expressions.
        :type text: str

        :param languages:
            A list of two letters language codes.e.g. ['en', 'es']. If languages are given, it will not attempt
            to detect the language.
        :type languages: list

        :param settings:
               Configure customized behavior using settings defined in :mod:`dateparser.conf.Settings`.
        :type settings: dict

        :param detect_languages_function:
               A function for language detection that takes as input a `text` and a `confidence_threshold`,
               returns a list of detected language codes.
        :type detect_languages_function: function

        :param strategy:
               The search strategy to use: "split" (default) translates the text and splits it
               into chunks that are likely to contain dates, while "ngram" tries to parse the
               longest possible sequences of tokens as dates. The "ngram" strategy tends to
               produce more predictable results, at the cost of more parse attempts.
        :type strategy: str

        :param date_formats:
               A list of :ref:`format strings
               <python:strftime-strptime-behavior>`. Text that matches any of
               them is found before the rest of the text is searched, as long
               as it does not start or end with whitespace or any of ``,|()@``.
               Requires ``strategy="ngram"``.
        :type date_formats: list

        :return: a dict mapping keys to two letter language code and a list of tuples of pairs:
                substring representing date expressions and corresponding :mod:`datetime.datetime` object.
            For example:
            {'Language': 'en', 'Dates': [('on 4 October 1957', datetime.datetime(1957, 10, 4, 0, 0))]}
            If language of the string isn't recognised returns:
            {'Language': None, 'Dates': None}
        :raises: ValueError - Unknown Language
        """
        language, dates = self._search_dates(
            text=text,
            languages=languages,
            settings=settings,
            detect_languages_function=detect_languages_function,
            strategy=strategy,
            date_formats=date_formats,
        )
        return {
            "Language": language,
            "Dates": None if dates is None else [date[:2] for date in dates],
        }

    @apply_settings
    def _search_dates(
        self,
        text: str,
        languages: Iterable[str] | None = None,
        settings: Settings | dict[str, Any] | None = None,
        detect_languages_function: Callable[..., list[str]] | None = None,
        strategy: str = "split",
        date_formats: Iterable[str] | None = None,
        limit: int | None = None,
    ) -> tuple[str | None, list[_DateResult] | None]:
        if strategy not in ("split", "ngram"):
            raise ValueError(
                f'strategy must be "split" or "ngram" ({strategy!r} given)'
            )
        if date_formats is not None:
            if strategy != "ngram":
                raise ValueError('date_formats requires strategy="ngram"')
            if isinstance(date_formats, str):
                raise TypeError("date_formats must be a list of strings")
            date_formats = tuple(date_formats)

        assert isinstance(settings, Settings)
        check_settings(settings)

        language_shortname = self.detect_language(
            text=text,
            languages=languages,
            settings=settings,
            detect_languages_function=detect_languages_function,
        )

        candidate_languages = self._get_candidate_languages(
            language_shortname, languages
        )
        if not candidate_languages:
            return None, None

        if strategy == "ngram":
            dates = self.ngram_search.search_parse(
                candidate_languages,
                text,
                settings=settings,
                date_formats=date_formats,
                limit=limit,
            )
            if not languages:
                dates = self._drop_ambiguous_abbreviations(
                    dates, candidate_languages[0], settings
                )
            _add_time_span_results(dates, text, settings)
            return language_shortname, dates

        for candidate_language in candidate_languages:
            dates = self.search.search_parse(
                candidate_language, text, settings=settings, limit=limit
            )
            if not languages:
                dates = self._drop_ambiguous_abbreviations(
                    dates, candidate_language, settings
                )
            if dates:
                return candidate_language, dates

        return language_shortname, []

    def preprocess_text(self, text: str, languages: Iterable[str] | None) -> str:
        """Preprocess text to handle language-specific quirks."""
        if languages and "ru" in languages:
            # Replace "с" (from) before numbers with a placeholder
            text = re.sub(r"\bс\s+(?=\d)", "[FROM] ", text)
        return text
