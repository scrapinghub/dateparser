import copy
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from itertools import chain, islice, product
from string import punctuation
from typing import TYPE_CHECKING, Any, TypeVar

import regex as re

from dateparser.timezone_parser import (
    is_timezone_token,
    pop_tz_offset_from_string,
    word_is_tz,
)
from dateparser.utils import combine_dicts, normalize_unicode

from .dictionary import (
    ALWAYS_KEEP_TOKENS,
    KNOWN_WORD_TOKENS,
    Dictionary,
    NormalizedDictionary,
)

if TYPE_CHECKING:
    from dateparser.conf import Settings

_D = TypeVar("_D", bound=Dictionary)
_T = TypeVar("_T")

_MONTH_KEYS = KNOWN_WORD_TOKENS[
    KNOWN_WORD_TOKENS.index("january") : KNOWN_WORD_TOKENS.index("december") + 1
]

NUMERAL_PATTERN = re.compile(r"(\d+)", re.U)
_NUMBER_TOKEN = re.compile(r"[\d.,]+")
_MAX_TRANSLATIONS = 16

_ENGLISH_UNITS = [
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
]
_ENGLISH_TEENS = [
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_ENGLISH_TENS = [
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]
_ENGLISH_NUMBER_WORDS = {
    **{word: value for value, word in enumerate(_ENGLISH_UNITS, 1)},
    **{word: value for value, word in enumerate(_ENGLISH_TEENS, 10)},
    **{word: value * 10 for value, word in enumerate(_ENGLISH_TENS, 2)},
}
_ENGLISH_UNIT = f"(?:{'|'.join(_ENGLISH_UNITS)})"
_ENGLISH_TENS_UNIT = rf"(?:{'|'.join(_ENGLISH_TENS)})(?:[\s-]{_ENGLISH_UNIT})?"
_ENGLISH_10_99 = f"(?:{_ENGLISH_TENS_UNIT}|{'|'.join(_ENGLISH_TEENS)})"
_ENGLISH_1_99 = f"(?:{_ENGLISH_10_99}|{_ENGLISH_UNIT})"
# Pairs starting below thirteen, like "ten twenty", are times of the day.
_ENGLISH_13_99 = f"(?:{_ENGLISH_TENS_UNIT}|{'|'.join(_ENGLISH_TEENS[3:])})"
_ENGLISH_YEAR = (
    rf"(?P<year>{_ENGLISH_UNIT}\s+thousand"
    rf"(?:\s+(?:and\s+)?{_ENGLISH_UNIT}\s+hundred)?\s+(?:and\s+)?{_ENGLISH_1_99}"
    rf"|{_ENGLISH_10_99}\s+hundred\s+(?:and\s+)?{_ENGLISH_1_99}"
    rf"|(?P<century>{_ENGLISH_13_99})\s+(?P<rest>oh\s+{_ENGLISH_UNIT}|{_ENGLISH_10_99})"
    r")"
)
_ENGLISH_MONTH = (
    "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    "|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_ENGLISH_TIME_UNIT = "(?:year|month|week|day|hour|minute|second)s?"
_ENGLISH_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
# Number words are only read as a year on their own, or after "year" or a
# month name, since they are otherwise usually amounts.
_RE_ENGLISH_YEAR = re.compile(rf"\s*{_ENGLISH_YEAR}\s*")
_RE_ENGLISH_YEAR_IN_DATE = re.compile(
    rf"(\b(?:year|{_ENGLISH_DAY}\s+(?:of\s+)?(?:{_ENGLISH_MONTH})\.?,?"
    rf"|(?:{_ENGLISH_MONTH})\.?(?:\s+{_ENGLISH_DAY},?)?)\s+)"
    rf"{_ENGLISH_YEAR}\b(?!-|\s+(?:hundred|thousand|{_ENGLISH_TIME_UNIT})\b)"
)


def _english_year_to_digits(match: re.Match[str]) -> str:
    words = match["year"]
    if match["century"]:
        words = f"{match['century']} hundred {match['rest']}"
    total = current = 0
    for word in re.split(r"[\s-]+", words):
        if word == "thousand":
            total += current * 1000
            current = 0
        elif word == "hundred":
            current *= 100
        else:
            current += _ENGLISH_NUMBER_WORDS.get(word, 0)
    return str(total + current)


def _simplify_english_years(date_string: str) -> str:
    if match := _RE_ENGLISH_YEAR.fullmatch(date_string):
        return _english_year_to_digits(match)
    return _RE_ENGLISH_YEAR_IN_DATE.sub(
        lambda match: match[1] + _english_year_to_digits(match), date_string
    )


# Arabic and Persian text is often typed with the yeh and kaf of the other
# language, so both the language data and the input of these languages use the
# Arabic letters, which are also what Unicode normalization turns ئ into.
_LETTER_VARIANTS = str.maketrans("یک", "يك")
_VARIANT_LETTERS = frozenset("یکيك")
_LETTER_VARIANT_LANGUAGES = {"ar", "fa"}


def _translate_letters(value: Any) -> Any:
    if isinstance(value, str):
        return value.translate(_LETTER_VARIANTS)
    if isinstance(value, dict):
        return {
            _translate_letters(key): _translate_letters(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_translate_letters(item) for item in value]
    return value


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return False


# Chinese dates are written with numerals, and those have to be read as a whole:
# a year is read digit by digit (二〇一七 is 2017), while 十 marks a tens place in
# a month or a day (二十三 is 23, not 2 and 3). The dictionary cannot translate
# those forms and a substitution cannot do arithmetic, so whole dates are
# converted in one pass, before the other simplifications format them.
_CHINESE_ZEROS = "〇零○◯"
_CHINESE_DIGITS = {
    **dict.fromkeys(_CHINESE_ZEROS, "0"),
    **{char: str(value) for value, char in enumerate("一二三四五六七八九", 1)},
}
_CHINESE_NUMERALS = f"{_CHINESE_ZEROS}一二三四五六七八九十"
_CHINESE_DIGIT_CLASS = f"0-9{_CHINESE_ZEROS}一二三四五六七八九"
# Months and days are matched as the numbers they can only be, so a date that
# does not match is left to behave exactly as it would without this code.
_CHINESE_MONTH = r"(?:十[一二]?|[一二三四五六七八九]|0?[1-9]|1[0-2])"
_CHINESE_DAY = (
    r"(?:三十一?|二十[一二三四五六七八九]?|十[一二三四五六七八九]?"
    r"|[一二三四五六七八九]|0?[1-9]|[12][0-9]|3[01])"
)
# A year needs at least two digits and only full dates are converted, so counts
# and phrases that merely look like a date (一年十二月五日, 去年三月五日) are
# left alone, as they are without this code.
_RE_CHINESE_NUMERAL_DATE = re.compile(
    rf"(?<![{_CHINESE_DIGIT_CLASS}])"
    rf"(?P<year>[{_CHINESE_DIGIT_CLASS}]{{2,4}})年"
    rf"(?P<month>{_CHINESE_MONTH})月"
    rf"(?P<day>{_CHINESE_DAY})日"
)
_RE_CHINESE_NUMERAL = re.compile(f"[{_CHINESE_NUMERALS}]")


def _has_chinese_numeral_date(text: str) -> bool:
    """True if text contains a full date written with Chinese numerals."""
    if not _RE_CHINESE_NUMERAL.search(text):
        return False
    # A date written with digits can come first, so every match has to be
    # checked before the exact alignment can be skipped.
    return any(
        _RE_CHINESE_NUMERAL.search(match[0])
        for match in _RE_CHINESE_NUMERAL_DATE.finditer(text)
    )


def _chinese_digits(text: str) -> str:
    """Convert digits written one at a time, as in a year: 二〇一七 -> 2017."""
    return "".join(_CHINESE_DIGITS.get(char, char) for char in text)


def _chinese_number(text: str) -> int:
    """Convert a month or a day: 二十三 -> 23."""
    if "十" not in text:
        return int(_chinese_digits(text))
    tens, _, ones = text.partition("十")
    return int(_chinese_digits(tens) or 1) * 10 + int(_chinese_digits(ones) or 0)


def _replace_chinese_numeral_date(match: "re.Match[str]") -> str:
    year, month, day = match["year"], match["month"], match["day"]
    return (
        f"{_chinese_digits(year)}年"
        f"{month if month.isascii() else _chinese_number(month)}月"
        f"{day if day.isascii() else _chinese_number(day)}日"
    )


def _simplify_chinese_numeral_dates(date_string: str) -> str:
    if not _RE_CHINESE_NUMERAL.search(date_string):
        return date_string
    return _RE_CHINESE_NUMERAL_DATE.sub(_replace_chinese_numeral_date, date_string)


def _sub_with_spans(
    pattern: "re.Pattern[str]",
    replacement: "str | Callable[[re.Match[str]], str]",
    text: str,
    spans: list[int],
) -> tuple[str, list[int]]:
    """Apply one simplification, recording where each resulting character comes
    from, so that a token of the result can be traced back to the original text.
    """
    out: list[str] = []
    out_spans: list[int] = []
    cursor = 0
    for match in pattern.finditer(text):
        out.append(text[cursor : match.start()])
        out_spans.extend(spans[cursor : match.start()])
        expanded = (
            replacement(match) if callable(replacement) else match.expand(replacement)
        )
        out.append(expanded)
        out_spans.extend([spans[match.start()]] * len(expanded))
        cursor = match.end()
    out.append(text[cursor:])
    out_spans.extend(spans[cursor:])
    return "".join(out), [*out_spans, spans[-1]]


def _compile_simplification(pattern: str, no_word_spacing: bool) -> re.Pattern[str]:
    if no_word_spacing:
        # Without word boundaries, a match could still start within a number,
        # and trying one from every digit of a long number takes quadratic time.
        pattern = rf"(?!(?<=\d)\d){pattern}"
    else:
        pattern = rf"(?<=\A|\W|_){pattern}(?=\Z|\W|_)"
    return re.compile(pattern, flags=re.I | re.U)


# Punctuation a word can be written next to without ceasing to be that word:
# it is looked up in the dictionary without it, and the translation carries
# it on so the text and its translation keep the same separators.
PUNCTUATION = "()\"'{}[],.،"

_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_WEEKDAY_MODIFIERS = ("last", "this", "next")
_WEEKDAY_MODIFIER_ENTRIES = {
    f"{modifier} {weekday}" for modifier in _WEEKDAY_MODIFIERS for weekday in _WEEKDAYS
}
"""Translations of the entries that put a modifier before a weekday."""

_OPENING_MARKS = ("(", "[", "{", '"')
_CLOSING_MARKS = (")", "]", "}", '"')
_ENCLOSED_TIME = re.compile(r"\d{1,2}(?::\d{2}(?::\d{2})?)?(?:am|pm)?")
_ENCLOSED_WORDS = {"am", "pm", *_WEEKDAYS}
_BLANK_OR_WEEKDAYS = {"", *_WEEKDAYS}

# The longest relative-date expression in any locale's "relative-type-regex"
# data is 7 words (Ewe's "le ƒe ... si va yi me"); this bounds how many
# simplified tokens _match_relative_phrase tries to join into one.
_MAX_RELATIVE_PHRASE_WORDS = 8

_FRESHNESS_WORDS = {
    "century",
    "decade",
    "fortnight",
    "day",
    "week",
    "month",
    "year",
    "hour",
    "minute",
    "second",
}


def _first_non_weekday(chunk: Sequence[str | None], start: int) -> int:
    """Return the index of the first token of *chunk*, from index *start* on,
    that holds more than punctuation and a weekday, e.g. "5pm" or "UTC".
    Empty tokens are skipped over. Return the length of *chunk* if there is no
    such token."""
    while start < len(chunk):
        token = chunk[start]
        if token and token.strip(PUNCTUATION + " ") not in _BLANK_OR_WEEKDAYS:
            break
        start += 1
    return start


class Locale:
    """
    Class that deals with applicability and translation from a locale.

    :param shortname:
        A locale code, e.g. 'fr-PF', 'qu-EC', 'af-NA'.
    :type shortname: str

    :param language_info:
        Language info (translation data) of the language the locale belongs to.
    :type language_info: dict

    :return: A Locale instance
    """

    _dictionary: Dictionary | None = None
    _normalized_dictionary: NormalizedDictionary | None = None
    _simplifications: list[dict[re.Pattern[str], str]] | None = None
    _normalized_simplifications: list[dict[re.Pattern[str], str]] | None = None
    _splitters: dict[str, set[str]] | None = None
    _wordchars: set[str] | None = None
    _relative_translations: dict[re.Pattern[str], str] | None = None
    _normalized_relative_translations: dict[re.Pattern[str], str] | None = None
    _relative_phrase_triggers: tuple[set[str], set[str]] | None = None
    _normalized_relative_phrase_triggers: tuple[set[str], set[str]] | None = None
    _dictionary_phrase_starts: frozenset[str] | None = None
    _normalized_dictionary_phrase_starts: frozenset[str] | None = None
    _abbreviations: list[str] | None = None
    _sentence_splitter: re.Pattern[str] | None = None
    _split_dictionary: dict[str, str | None] | None = None
    _wordchars_for_detection: set[str] | None = None

    def __init__(
        self,
        shortname: str,
        language_info: Mapping[str, Any],
        _letter_variants: bool = True,
    ) -> None:
        self.shortname = shortname
        locale_specific_info = language_info.get("locale_specific", {}).get(
            shortname, {}
        )
        self.info = combine_dicts(language_info, locale_specific_info)
        self.info.pop("locale_specific", None)
        self._translates_letters = (
            _letter_variants
            and shortname.split("-", maxsplit=1)[0] in _LETTER_VARIANT_LANGUAGES
        )
        if self._translates_letters:
            self._language_info = language_info
            self.info = _translate_letters(self.info)
        # This locale instance is cached and shared across threads; the lock
        # guards lazy initialisation of the cached attributes below.
        self._lock = threading.RLock()

    @cached_property
    def _native(self) -> "Locale":
        """Same locale without letter variants, to tell text written in this
        language apart from text that only matches thanks to them."""
        if not self._translates_letters:
            return self
        native = Locale(self.shortname, self._language_info, _letter_variants=False)
        # Dictionary caches are keyed by name.
        native.info["name"] += "~native"
        return native

    @cached_property
    def _uses_chinese_numeral_dates(self) -> bool:
        """Whether full dates are written with numerals that name their digits."""
        return self.shortname.split("-")[0] == "zh"

    def is_applicable(
        self,
        date_string: str,
        strip_timezone: bool = False,
        settings: "Settings | None" = None,
        ignore_surrounding_text: bool = False,
    ) -> bool:
        """
        Check if the locale is applicable to translate date string.

        :param date_string:
            A string representing date and/or time in a recognizably valid format.
        :type date_string: str

        :param strip_timezone:
            If True, timezone is stripped from date string.
        :type strip_timezone: bool

        :param ignore_surrounding_text:
            If True, tokens that the locale does not recognise are ignored at
            the edges of the date string (``IGNORE_SURROUNDING_TEXT`` setting).
        :type ignore_surrounding_text: bool

        :return: boolean value representing if the locale is applicable for the date string or not.
        """
        if strip_timezone:
            date_string, _ = pop_tz_offset_from_string(
                date_string, as_offset=False, settings=settings
            )

        date_string = self._translate_numerals(date_string)
        assert settings is not None
        if settings.NORMALIZE:
            date_string = normalize_unicode(date_string)
        date_string = self._simplify(date_string, settings=settings)
        dictionary = self._get_dictionary(settings)
        date_tokens = dictionary.split(date_string)
        if ignore_surrounding_text:
            date_tokens = dictionary._strip_unknown_edge_tokens(date_tokens)
        return dictionary.are_tokens_valid(date_tokens)

    def count_applicability(
        self,
        text: str,
        strip_timezone: bool = False,
        settings: "Settings | None" = None,
    ) -> list[int]:
        if strip_timezone:
            text, _ = pop_tz_offset_from_string(
                text, as_offset=False, settings=settings
            )

        text = self._simplify(text, settings=settings)
        sentences = self._sentence_split(text, settings=settings)
        tokens = []
        for sent in sentences:
            tokens.extend(self._split(sent, keep_formatting=False, settings=settings))
        return self._count_words_present_in_the_dictionary(tokens, settings)

    def _count_words_present_in_the_dictionary(
        self, words: Iterable[str], settings: "Settings | None" = None
    ) -> list[int]:
        dictionary = self.clean_dictionary(
            self._get_split_dictionary(settings=settings)
        )
        dict_cnt = 0
        skip_cnt = 0
        # The splitter keeps a weekday modifier and its weekday, e.g. "next
        # friday", as a single token, so count each of their words.
        split_words = set()
        for word in words:
            if " " in word and self._is_weekday_modifier_entry(
                word, self._get_dictionary(settings)
            ):
                split_words.update(word.split())
            else:
                split_words.add(word)
        for word in split_words:
            if word in dictionary:
                if dictionary[word]:
                    dict_cnt += 1
                else:
                    skip_cnt += 1
            elif word.isdigit():
                skip_cnt += 1
        return [dict_cnt, skip_cnt]

    @staticmethod
    def clean_dictionary(
        dictionary: dict[str, _T], threshold: int = 2
    ) -> dict[str, _T]:
        del_keys = [key for key in dictionary if len(key) < threshold]
        for del_key in del_keys:
            del dictionary[del_key]
        return dictionary

    def translate(
        self,
        date_string: str,
        keep_formatting: bool = False,
        settings: "Settings | None" = None,
        ignore_surrounding_text: bool = False,
    ) -> str:
        """
        Translate the date string to its English equivalent.

        :param date_string:
            A string representing date and/or time in a recognizably valid format.
        :type date_string: str

        :param keep_formatting:
            If True, retain formatting of the date string after translation.
        :type keep_formatting: bool

        :param ignore_surrounding_text:
            If True, tokens that the locale does not recognise are dropped from
            the edges of the date string before translation
            (``IGNORE_SURROUNDING_TEXT`` setting).
        :type ignore_surrounding_text: bool

        :return: translated date string.
        """
        translation = self._translate(
            date_string,
            keep_formatting=keep_formatting,
            settings=settings,
            ignore_surrounding_text=ignore_surrounding_text,
        )
        assert translation is not None
        return translation

    def _translate(  # noqa: PLR0912, PLR0915
        self,
        date_string: str,
        keep_formatting: bool = False,
        settings: "Settings | None" = None,
        ignore_surrounding_text: bool = False,
        alternative: int = 0,
    ) -> str | None:
        """Return the translation of *date_string* that reads its words with
        several meanings according to the combination of meanings with index
        *alternative*, where 0 is the combination that :meth:`translate` uses,
        or ``None`` if there is no such combination."""
        if alternative >= _MAX_TRANSLATIONS:
            return None
        date_string = self._translate_numerals(date_string)
        assert settings is not None
        if settings.NORMALIZE:
            date_string = normalize_unicode(date_string)
        date_string = self._simplify(date_string, settings=settings)
        dictionary = self._get_dictionary(settings)
        date_string_tokens = dictionary.split(date_string, keep_formatting)
        if ignore_surrounding_text:
            date_string_tokens = dictionary._strip_unknown_edge_tokens(
                date_string_tokens
            )

        relative_translations = self._get_relative_translations(settings=settings)

        ambiguous_tokens: dict[int, list[str]] = {}
        # A token that could be either a weekday or a month abbreviation (see
        # Dictionary._weekday_month_conflicts) can only be the weekday if another,
        # unambiguous month is present elsewhere in the string - otherwise it keeps
        # meaning a month, as it does everywhere else in the string's locale.
        has_unambiguous_month = any(
            dictionary._is_unambiguous_month(token.lower())
            for token in date_string_tokens
        )

        for i, token in enumerate(date_string_tokens):
            word = token.lower()
            for pattern, replacement in relative_translations.items():
                if pattern.match(word):
                    date_string_tokens[i] = pattern.sub(replacement, word)
                    break
            else:
                if (
                    has_unambiguous_month
                    and word in dictionary._weekday_month_conflicts
                ):
                    date_string_tokens[i] = dictionary._weekday_month_conflicts[word]
                elif word in dictionary:
                    fallback = word if keep_formatting and not word.isalpha() else ""
                    date_string_tokens[i] = dictionary[word] or fallback
                    meanings = dictionary._get_meanings(word)
                    if len(meanings) > 1:
                        ambiguous_tokens[i] = meanings
        if alternative:
            combinations = product(*ambiguous_tokens.values())
            combination = next(islice(combinations, alternative, None), None)
            if combination is None:
                return None
            for i, meaning in zip(ambiguous_tokens, combination, strict=True):
                date_string_tokens[i] = meaning
        if "in" in date_string_tokens:
            date_string_tokens = self._clear_future_words(date_string_tokens)

        # Remove empty tokens (skip words) and handle adjacent whitespace
        # When a skip token is removed between spaces, keep the maximum number of spaces
        filtered_tokens: list[str] = []
        # Number of ' ' tokens at the end of filtered_tokens, kept up to date
        # instead of counted again for every skip word.
        trailing_spaces = 0
        i = 0
        while i < len(date_string_tokens):
            token = date_string_tokens[i]

            # Skip empty tokens (removed skip words)
            if not token:
                # Count following spaces in the remaining tokens
                next_spaces = 0
                j = i + 1
                while j < len(date_string_tokens) and date_string_tokens[j] == " ":
                    next_spaces += 1
                    j += 1

                # If surrounded by spaces, keep max(trailing_spaces, next_spaces)
                if trailing_spaces > 0 and next_spaces > 0:
                    # Add the spaces missing to reach the maximum
                    if next_spaces > trailing_spaces:
                        filtered_tokens.extend(" " * (next_spaces - trailing_spaces))
                        trailing_spaces = next_spaces

                    # Skip the empty token and all following spaces
                    i += next_spaces + 1
                    continue

                i += 1
                continue

            filtered_tokens.append(token)
            if date_string_tokens[i] == " ":
                trailing_spaces += 1
            else:
                trailing_spaces = 0
            i += 1

        return self._join(
            filtered_tokens,
            separator="" if keep_formatting else " ",
            settings=settings,
        )

    def _translate_numerals(self, date_string: str) -> str:
        date_string_tokens = NUMERAL_PATTERN.split(date_string)
        for i, token in enumerate(date_string_tokens):
            if token.isdecimal() and not token.isascii():
                date_string_tokens[i] = "".join(
                    str(unicodedata.decimal(c)) for c in token
                )
        return "".join(date_string_tokens)

    def _get_relative_translations(
        self, settings: "Settings | None" = None
    ) -> dict[re.Pattern[str], str]:
        assert settings is not None
        with self._lock:
            if settings.NORMALIZE:
                if self._normalized_relative_translations is None:
                    self._normalized_relative_translations = (
                        self._generate_relative_translations(normalize=True)
                    )
                return self._normalized_relative_translations
            if self._relative_translations is None:
                self._relative_translations = self._generate_relative_translations(
                    normalize=False
                )
            return self._relative_translations

    def _generate_relative_translations(
        self, normalize: bool = False
    ) -> dict[re.Pattern[str], str]:
        relative_translations = self.info.get("relative-type-regex", {})
        relative_dictionary = {}
        for key, value in relative_translations.items():
            translations = map(normalize_unicode, value) if normalize else value
            pattern = "|".join(sorted(translations, key=len, reverse=True))
            pattern = pattern.replace(r"(\d+", r"(?P<n>\d+")
            compiled_pattern = re.compile(
                rf"^(?:{pattern})$", re.UNICODE | re.IGNORECASE
            )
            relative_dictionary[compiled_pattern] = key
        return relative_dictionary

    def _translate_search_word(
        self,
        tokens: list[str],
        index: int,
        dictionary: Dictionary,
        word_meanings: list[tuple[re.Pattern[str], str]],
    ) -> str | None:
        # A word that relative-type-regex gives a meaning of its own, e.g.
        # Indonesian "minggu" as Sunday, has that meaning unless a number
        # comes before it, e.g. "2 minggu" ("2 weeks").
        word = tokens[index]
        if word_meanings and (index == 0 or not tokens[index - 1].isdigit()):
            stripped = word.strip(PUNCTUATION)
            for pattern, meaning in word_meanings:
                if pattern.match(stripped):
                    start = len(word) - len(word.lstrip(PUNCTUATION))
                    end = len(word.rstrip(PUNCTUATION))
                    return word[:start] + meaning + word[end:]
        return self._translate_token(word, dictionary)

    def _get_relative_phrase_triggers(
        self, settings: "Settings | None" = None
    ) -> tuple[set[str], set[str]]:
        r"""Return two lowercased word sets built from every
        "relative-type-regex" pattern, used to cheaply rule out, before
        :meth:`_match_relative_phrase` joins and regex-tests a whole window
        of tokens, a token that could not possibly start a relative-date
        phrase:

        - the pattern's own first word (e.g. "za" from Czech "za (\d+)
          minutu"), checked against a non-digit token;
        - for a pattern that instead starts with the digit group itself
          (e.g. Azerbaijani "(\d+) gün öncə"), the word right after it
          ("gün"), checked against the token *following* a digit token,
          since the digit itself is too common in ordinary text (e.g. a
          year) to be a useful trigger on its own."""
        assert settings is not None
        with self._lock:
            if settings.NORMALIZE:
                if self._normalized_relative_phrase_triggers is None:
                    self._normalized_relative_phrase_triggers = (
                        self._generate_relative_phrase_triggers(normalize=True)
                    )
                return self._normalized_relative_phrase_triggers
            if self._relative_phrase_triggers is None:
                self._relative_phrase_triggers = (
                    self._generate_relative_phrase_triggers(normalize=False)
                )
            return self._relative_phrase_triggers

    def _generate_relative_phrase_triggers(
        self, normalize: bool = False
    ) -> tuple[set[str], set[str]]:
        leading_triggers: set[str] = set()
        post_digit_triggers: set[str] = set()
        for patterns in self.info.get("relative-type-regex", {}).values():
            for pattern in patterns:
                words = pattern.split(" ")
                if words[0].startswith(("(", "\\d")):
                    # The pattern starts with the digit group itself; the
                    # word right after it is the trigger instead.
                    if len(words) < 2:
                        continue
                    trigger_set, word = post_digit_triggers, words[1]
                else:
                    trigger_set, word = leading_triggers, words[0]
                if normalize:
                    word = normalize_unicode(word)
                trigger_set.add(word.lower())
        return leading_triggers, post_digit_triggers

    def _get_dictionary_phrase_starts(
        self, settings: "Settings | None" = None
    ) -> frozenset[str]:
        r"""Return the first word of every dictionary entry of more than two
        words, e.g. English "day after tomorrow", used to cheaply rule out,
        before :meth:`_match_dictionary_phrase` joins and looks up a whole
        window of tokens, a token that could not possibly start such a
        phrase. An entry of two words or fewer, such as a weekday-modifier
        one, is matched separately, without this method's help."""
        assert settings is not None
        with self._lock:
            if settings.NORMALIZE:
                if self._normalized_dictionary_phrase_starts is None:
                    self._normalized_dictionary_phrase_starts = (
                        self._generate_dictionary_phrase_starts(settings=settings)
                    )
                return self._normalized_dictionary_phrase_starts
            if self._dictionary_phrase_starts is None:
                self._dictionary_phrase_starts = (
                    self._generate_dictionary_phrase_starts(settings=settings)
                )
            return self._dictionary_phrase_starts

    def _generate_dictionary_phrase_starts(
        self, settings: "Settings | None" = None
    ) -> frozenset[str]:
        assert settings is not None
        dictionary = self._get_dictionary(settings=settings)
        # SKIP_TOKENS is a per-call settings value, unlike the rest of
        # *dictionary*, which this method's own cache (keyed only on
        # NORMALIZE) assumes is fixed for the locale: leaving a SKIP_TOKENS
        # entry's first word in the result would make a later call, with a
        # different SKIP_TOKENS, see a stale one.
        return frozenset(
            entry.split(" ", 1)[0]
            for entry in dictionary
            if entry.count(" ") >= 2 and entry not in settings.SKIP_TOKENS
        )

    def translate_search(  # noqa: PLR0912, PLR0915
        self, search_string: str, settings: "Settings | None" = None
    ) -> tuple[list[str], list[str]]:
        dashes = ["-", "——", "—", "～"]
        word_joint_unsupported_languages = ["zh", "ja"]
        sentences = self._sentence_split(search_string, settings=settings)
        dictionary = self._get_dictionary(settings=settings)
        relative_translations = self._get_relative_translations(settings=settings)
        word_meanings = [
            (pattern, meaning)
            for pattern, meaning in relative_translations.items()
            if "\\" not in meaning
        ]
        leading_triggers, post_digit_triggers = self._get_relative_phrase_triggers(
            settings=settings
        )
        dictionary_phrase_starts = self._get_dictionary_phrase_starts(settings=settings)
        translated: list[Any] = []
        original: list[Any] = []
        for sentence in sentences:
            original_tokens, simplified_tokens = self._simplify_split_align(
                sentence, settings=settings
            )
            translated_chunk: list[str | None] = []
            original_chunk: list[str] = []
            last_token_index = len(simplified_tokens) - 1
            skip_until = -1
            # Without spaces between words, brackets enclose parts of a date,
            # e.g. the weekday of "2016年3月21日(月)".
            enclosed_dates = "no_word_spacing" not in self.info
            attached_group_end = None
            known_group_ends: dict[int, int | None] = {}
            weekday_chunk: list[str | None] | None = None
            weekdays_checked = 0
            for i, word in enumerate(simplified_tokens):
                next_word = simplified_tokens[i + 1] if i < last_token_index else ""
                current_and_next_joined = self._join_chunk(
                    [word, next_word], settings=settings
                )
                if i <= skip_until:
                    continue

                if (
                    enclosed_dates
                    and translated_chunk
                    and word.startswith(_OPENING_MARKS)
                ):
                    attached_group_end = self._attached_group_end(
                        simplified_tokens,
                        original_tokens,
                        i,
                        dictionary,
                        known_group_ends,
                    )
                    if translated_chunk is not weekday_chunk:
                        weekday_chunk = translated_chunk
                        weekdays_checked = 0
                    if attached_group_end is None:
                        # Only tokens added since the last bracket are looked
                        # at: the chunk only ever grows until it is replaced.
                        weekdays_checked = _first_non_weekday(
                            translated_chunk, weekdays_checked
                        )
                    if attached_group_end is None and weekdays_checked < len(
                        translated_chunk
                    ):
                        # Brackets and quotes enclose a date of their own,
                        # unless they only add a time, a timezone or a weekday
                        # to the preceding date, e.g. "8 May 2020 (16:05)", or
                        # the preceding date is only a weekday, e.g.
                        # "Thu (12 Feb 2016)".
                        translated.append(translated_chunk)
                        translated_chunk = []
                        original.append(original_chunk)
                        original_chunk = []

                relative_phrase = (
                    relative_translations
                    and word not in dashes
                    and (
                        word.lower() in leading_triggers
                        or (word.isdigit() and next_word.lower() in post_digit_triggers)
                    )
                    and self._match_relative_phrase(
                        simplified_tokens,
                        i,
                        relative_translations,
                        dictionary,
                        settings=settings,
                    )
                )
                dictionary_phrase = (
                    word not in dashes
                    and word.strip(PUNCTUATION) in dictionary_phrase_starts
                    and self.shortname.split("-")[0]
                    not in word_joint_unsupported_languages
                    and self._match_dictionary_phrase(
                        simplified_tokens, i, dictionary, settings=settings
                    )
                )
                if word in {"", " "}:
                    translated_chunk.append(word)
                    original_chunk.append(original_tokens[i])
                elif relative_phrase:
                    translated_text, consumed = relative_phrase
                    translated_chunk.append(translated_text)
                    original_chunk.append(
                        self._join_chunk(
                            [
                                token
                                for token in original_tokens[i : i + consumed]
                                if token
                            ],
                            settings=settings,
                        )
                    )
                    skip_until = i + consumed - 1
                elif dictionary_phrase:
                    translated_text, consumed = dictionary_phrase
                    if translated_chunk and not self._in_dictionary(word, dictionary):
                        # The first word would end the chunk on its own, e.g.
                        # "il" in "30 septembre 2026 il y a 20 heures", so the
                        # entry starts a new chunk.
                        translated.append(translated_chunk)
                        translated_chunk = []
                        original.append(original_chunk)
                        original_chunk = []
                    translated_chunk.append(translated_text)
                    original_chunk.append(
                        self._join_chunk(
                            [
                                token
                                for token in original_tokens[i : i + consumed]
                                if token
                            ],
                            settings=settings,
                        )
                    )
                    skip_until = i + consumed - 1
                elif (
                    next_word
                    and (
                        current_and_next_joined in dictionary
                        or self._is_weekday_modifier_entry(
                            current_and_next_joined.strip(PUNCTUATION), dictionary
                        )
                    )
                    and word not in dashes
                    and self.shortname.split("-")[0]
                    not in word_joint_unsupported_languages
                ):
                    if (
                        translated_chunk
                        and self._is_weekday_modifier_entry(
                            current_and_next_joined.strip(PUNCTUATION), dictionary
                        )
                        and not self._in_dictionary(word, dictionary)
                    ):
                        # The first word would end the chunk on its own, e.g.
                        # "last" in "yesterday and last friday", so the entry
                        # starts a new chunk.
                        translated.append(translated_chunk)
                        translated_chunk = []
                        original.append(original_chunk)
                        original_chunk = []
                    translated_chunk.append(
                        self._translate_token(current_and_next_joined, dictionary)
                    )
                    original_chunk.append(
                        self._join_chunk(
                            [original_tokens[i], original_tokens[i + 1]],
                            settings=settings,
                        )
                    )
                    skip_until = i + 1
                elif (
                    word in dictionary or word.strip(PUNCTUATION) in dictionary
                ) and word not in dashes:
                    translated_chunk.append(
                        self._translate_search_word(
                            simplified_tokens, i, dictionary, word_meanings
                        )
                    )
                    original_chunk.append(original_tokens[i])
                elif word.rstrip(PUNCTUATION).endswith("%"):
                    # The number before a lone percent sign is a percentage,
                    # e.g. "5,8 %", or "5.8%" where languages without word
                    # spacing see 5, ., 8 and %.
                    if word.rstrip(PUNCTUATION) == "%":
                        end = len(translated_chunk)
                        while end and (translated_chunk[end - 1] or "").isspace():
                            end -= 1
                        start = end
                        while start and _NUMBER_TOKEN.fullmatch(
                            translated_chunk[start - 1] or ""
                        ):
                            start -= 1
                            if "no_word_spacing" not in self.info:
                                break
                        del translated_chunk[start:]
                        del original_chunk[start:]
                    if translated_chunk:
                        translated.append(translated_chunk)
                        translated_chunk = []
                        original.append(original_chunk)
                        original_chunk = []
                elif self._token_with_digits_is_ok(word) or (
                    translated_chunk and word_is_tz(original_tokens[i])
                ):
                    translated_chunk.append(word)
                    original_chunk.append(original_tokens[i])
                elif translated_chunk:
                    translated.append(translated_chunk)
                    translated_chunk = []
                    original.append(original_chunk)
                    original_chunk = []
                last_index = max(skip_until, i)
                if (
                    enclosed_dates
                    and translated_chunk
                    and last_index != attached_group_end
                    and simplified_tokens[last_index]
                    .rstrip(",.;:")
                    .endswith(_CLOSING_MARKS)
                ):
                    translated.append(translated_chunk)
                    translated_chunk = []
                    original.append(original_chunk)
                    original_chunk = []
            if translated_chunk:
                translated.append(translated_chunk)
                original.append(original_chunk)
        for i in range(len(translated)):
            if "in" in translated[i]:
                translated[i] = self._clear_future_words(translated[i])
            tokens = list(filter(bool, translated[i]))
            if "no_word_spacing" in self.info and tokens:
                # "1hour ago" parses, "1hourago" does not.
                tokens = [
                    " ago" if j and word == "ago" else word
                    for j, word in enumerate(tokens)
                ]
                # Digits from two tokens, e.g. "2020-9-1" and "2 day ago", stay apart.
                tokens = [
                    f" {word}"
                    if j and word[:1].isdigit() and tokens[j - 1][-1:].isdigit()
                    else word
                    for j, word in enumerate(tokens)
                ]
                # The full-width colon of a label, e.g. "日期：2020年12月28日",
                # sticks to the date that follows it.
                if tokens[0] == ":":
                    start = 1
                    while start < len(tokens) and tokens[start].isspace():
                        start += 1
                    if tokens[start : start + 1] and tokens[start][:1].isdigit():
                        tokens = tokens[start:]
            translated[i] = self._join_chunk(tokens, settings=settings)
            original[i] = self._join_chunk(
                list(filter(bool, original[i])), settings=settings
            )
        return translated, original

    def _get_abbreviations(self, settings: "Settings | None") -> list[str]:
        dictionary = self._get_dictionary(settings=settings)
        with self._lock:
            if self._abbreviations is None:
                self._abbreviations = [
                    item for item in dictionary if item.endswith(".") and len(item) > 1
                ]
            return self._abbreviations

    def _get_sentence_splitter(self, settings: "Settings | None") -> re.Pattern[str]:
        with self._lock:
            if self._sentence_splitter is not None:
                return self._sentence_splitter

            abbreviations = self._get_abbreviations(settings=settings)
            digit_abbreviations = ["[0-9]"]  # numeric date with full stop
            abbreviation_string = ""

            for abbreviation in abbreviations:
                abbreviation_string += (
                    "(?<! " + abbreviation[:-1] + ")"
                )  # negative lookbehind

            # The full stop of an abbreviated month name, e.g. "31 Jul. 1999"
            # or French "5 déc. 2020".
            #
            # Which spellings of a month are abbreviations is not something the
            # translation data records, and it cannot be inferred from their
            # length: a shorter spelling is as likely to be another full form,
            # e.g. Russian "август" beside the genitive "августа". So every
            # spelling is accepted here, and the full stop is kept only where a
            # day number or a year around it makes the whole a date. That is
            # what keeps a sentence ending in a month name, e.g. "The event is
            # in May. 12 people attended.", splitting as before.
            month_names = [
                name for key in _MONTH_KEYS for name in self.info.get(key, [])
            ]
            if month_names:
                months = "(?i:" + "|".join(map(re.escape, month_names)) + ")"
                space = r"[^\S\r\n]"
                abbreviation_string += (
                    # "31 Jul. 1999", and "10. jul. 2017" for the locales whose
                    # day number keeps its own full stop below.
                    r"(?!(?<=\b\d{1,2}\.?" + space + r"{1,3}" + months + r")"
                    r"\.(?=" + space + r"*\d{4}\b))"
                    # "Jan. 5, 2020"
                    r"(?!(?<=\b" + months + r")\."
                    r"(?="
                    + space
                    + r"*\d{1,2}(?:st|nd|rd|th)?,?"
                    + space
                    + r"*\d{4}\b))"
                )
            # "a.m."/"p.m." in either case, which the splitter would otherwise
            # treat as the ends of two separate one-letter sentences.
            abbreviation_string += (
                r"(?!(?<=\b(?i:[ap]))\.(?=(?i:m\.)))"
                r"(?!(?<=\b(?i:[ap]\.m))\.)"
            )

            if self.shortname in ["fi", "cs", "hu", "de", "da"]:
                for digit_abbreviation in digit_abbreviations:
                    abbreviation_string += (
                        "(?<!" + digit_abbreviation + ")"
                    )  # negative lookbehind

            # Lookbehinds make groups 3, 4 and 6 match a punctuation run only
            # from its start, so that a long run not followed by whitespace is
            # scanned once.
            splitters_dict = {
                1: r"[\.!?;…\r\n]+(?:\s|$)*",  # most European, Tagalog, Hebrew,
                # Georgian, Indonesian, Vietnamese
                2: r"[\.!?;…\r\n]+(\s*[¡¿]*|$)|[¡¿]+",  # Spanish
                3: r"(?<![|!?;])[|!?;\r\n]+(?:\s|$)+",  # Hindi and Bangla
                4: r"(?<![。…‥\.!?？！;])[。…‥\.!?？！;\r\n]+(?:\s|$)+",  # Japanese
                # and Chinese
                5: r"[\r\n]+",  # Thai
                6: r"(?<![؟!\.…])[\r\n؟!\.…]+(?:\s|$)+",
            }  # Arabic and Farsi
            # Full stops of fractional seconds, of dates like 13.07.2016 and of
            # times like 01.44 PM.
            abbreviation_string += (
                r"(?!(?<=:\d\d)\.\d|(?<=\d)\.\d+\.\d|(?<=\d\.\d+)\.\d"
                r"|(?<=\b\d{1,2})\.\d\d[^\S\r\n]*(?i:[ap]\.?m)\b)"
            )
            split_reg = (
                abbreviation_string
                + splitters_dict[self.info.get("sentence_splitter_group", 1)]
            )
            self._sentence_splitter = re.compile(split_reg)
            return self._sentence_splitter

    def _sentence_split(
        self, string: str, settings: "Settings | None"
    ) -> Iterator[str]:
        return filter(
            None, self._get_sentence_splitter(settings=settings).split(string)
        )

    def _simplify_split_align(
        self, original: str, settings: "Settings | None"
    ) -> tuple[list[str], list[str]]:
        if self._uses_chinese_numeral_dates and _has_chinese_numeral_date(
            normalize_unicode(original)
        ):
            return self._simplify_split_align_exact(original, settings=settings)
        return self._simplify_split_align_original(original, settings=settings)

    def _simplify_split_align_original(
        self, original: str, settings: "Settings | None"
    ) -> tuple[list[str], list[str]]:
        # TODO: Switch to new split method.
        original_tokens = self._word_split(
            self._break_standalone_marks(original), settings=settings
        )
        # A year made of several words would leave fewer words in the
        # translation than in the original text, which search_dates() splits
        # in parallel.
        simplified_tokens = self._word_split(
            self._simplify(
                normalize_unicode(original), settings=settings, english_year_words=False
            ),
            settings=settings,
        )
        if len(original_tokens) == len(simplified_tokens):
            return original_tokens, simplified_tokens

        original_keys = [normalize_unicode(token.lower()) for token in original_tokens]
        if len(original_tokens) < len(simplified_tokens):
            original_tokens = self._pad_with_empties(
                original_tokens, original_keys, simplified_tokens
            )
        else:
            simplified_tokens = self._pad_with_empties(
                simplified_tokens, simplified_tokens, original_keys
            )
        return original_tokens, simplified_tokens

    @staticmethod
    def _pad_with_empties(
        tokens: list[str], keys: list[str], other_keys: list[str]
    ) -> list[str]:
        """Return ``tokens``, the shorter of two lists, padded with empty
        strings to ``len(other_keys)`` items so that it lines up with the other
        list. ``keys[i]`` and ``other_keys[j]`` are the forms of ``tokens[i]``
        and of the other list's j-th token that are compared.

        A token is held back by an empty string when it does not match the
        other list's token at its position, but only after one token that
        did not match has been kept in place. The empty strings are appended,
        never inserted into the list, and the surplus ones, if any, are dropped
        in one more pass, so the time grows linearly with the lengths.
        """
        padded: list[str] = []
        position = 0
        add_empty = False
        for key in other_keys:
            if position < len(tokens):
                if keys[position] == key:
                    add_empty = False
                elif add_empty:
                    padded.append("")
                    continue
                else:
                    add_empty = True
                padded.append(tokens[position])
                position += 1
            else:
                padded.append("")
        # Tokens left over make the list too long: the first empty strings
        # go, which there are enough of, as the other list is longer.
        surplus = len(tokens) - position
        padded.extend(tokens[position:])
        if not surplus:
            return padded
        kept: list[str] = []
        for token in padded:
            if surplus and not token:
                surplus -= 1
            else:
                kept.append(token)
        return kept

    def _simplify_split_align_exact(
        self, original: str, settings: "Settings | None"
    ) -> tuple[list[str], list[str]]:
        normalized = normalize_unicode(original)
        simplified = self._simplify(
            normalized, settings=settings, english_year_words=False
        )
        simplified_tokens = self._word_split(simplified, settings=settings)

        # Map each original character to the simplified text it becomes, then
        # recover the exact source span of every simplified token. Simplification
        # replaces runs of text, so track positions while applying each rule.
        normalized_lower = normalized.lower()
        text = normalized_lower
        spans = list(range(len(text) + 1))
        text, spans = _sub_with_spans(
            _RE_CHINESE_NUMERAL_DATE, _replace_chinese_numeral_date, text, spans
        )
        for rule in self._get_simplifications(settings=settings):
            pattern, replacement = next(iter(rule.items()))
            text, spans = _sub_with_spans(pattern, replacement, text, spans)

        # The replay must reproduce _simplify exactly. If a future rule breaks
        # that invariant, fall back to the original alignment rather than emit
        # spans derived from a mismatched string.
        if text != simplified:
            return self._simplify_split_align_original(original, settings=settings)

        # Normalization only moves positions when it changes the length, so in
        # the usual case the tokens can be read from the text as it was written.
        lowered = original.lower()
        source = lowered if len(lowered) == len(normalized_lower) else normalized_lower
        aligned: list[str] = []
        cursor = 0
        for token in simplified_tokens:
            pos = text.find(token, cursor)
            if pos < 0:
                aligned.append("")
                continue
            cursor = pos + len(token)
            start = spans[pos]
            end = spans[min(cursor, len(spans) - 1)]
            aligned.append(source[start:end] if end > start else "")
        return aligned, simplified_tokens

    def _get_split_dictionary(
        self, settings: "Settings | None"
    ) -> dict[str, str | None]:
        assert settings is not None
        with self._lock:
            if self._split_dictionary is None:
                # The split dictionary is always built from the normalized
                # dictionary, regardless of the ``NORMALIZE`` setting.
                dictionary = self._bind_settings(
                    self._get_normalized_dictionary(settings), settings
                )
                self._split_dictionary = self._split_dict(dictionary)
            return self._split_dictionary

    def _split_dict(self, dictionary: Dictionary) -> dict[str, str | None]:
        newdict = {}
        for item in dictionary:
            if " " in item:
                items = item.split()
                for i in items:
                    newdict[i] = dictionary[item]
            else:
                newdict[item] = dictionary[item]
        return newdict

    @staticmethod
    def _break_standalone_marks(string: str) -> str:
        """Insert a word break after a standalone spacing-modifier mark
        (e.g. the acute accent "´" in "C´1997") when it is glued to
        non-space characters on both sides.
        """
        last = len(string) - 1
        pieces: list[str] = []
        for i, char in enumerate(string):
            pieces.append(char)
            if (
                0 < i < last
                and not char.isspace()
                and normalize_unicode(char) == " "
                and not string[i - 1].isspace()
                and not string[i + 1].isspace()
            ):
                pieces.append(" ")
        return "".join(pieces)

    def _word_split(self, string: str, settings: "Settings | None") -> list[str]:
        if "no_word_spacing" in self.info:
            return self._split(string, keep_formatting=True, settings=settings)
        return string.split()

    def _split(
        self,
        date_string: str,
        keep_formatting: bool,
        settings: "Settings | None" = None,
    ) -> list[str]:
        tokens = [date_string]
        tokens = list(self._split_tokens_with_regex(tokens, r"(\d+)"))
        return list(
            self._split_tokens_by_known_words(
                tokens, keep_formatting, settings=settings
            )
        )

    def _split_tokens_with_regex(self, tokens: list[Any], regex: str) -> Iterator[str]:
        tokens = tokens[:]
        for i, token in enumerate(tokens):
            tokens[i] = re.split(regex, token)
        return filter(bool, chain.from_iterable(tokens))

    def _split_tokens_by_known_words(
        self,
        tokens: list[Any],
        keep_formatting: bool,
        settings: "Settings | None" = None,
    ) -> list[str]:
        dictionary = self._get_dictionary(settings)
        for i, token in enumerate(tokens):
            tokens[i] = dictionary.split(token, keep_formatting)
        return list(chain.from_iterable(tokens))

    @staticmethod
    def _is_weekday_modifier_entry(token: str, dictionary: Dictionary) -> bool:
        return token in dictionary and dictionary[token] in _WEEKDAY_MODIFIER_ENTRIES

    @staticmethod
    def _in_dictionary(token: str, dictionary: Dictionary) -> bool:
        return token in dictionary or token.strip(PUNCTUATION) in dictionary

    @staticmethod
    def _translate_token(token: str, dictionary: Dictionary) -> str | None:
        """Translate *token*, keeping the punctuation around it if *dictionary*
        only knows it without punctuation."""
        if token in dictionary:
            return dictionary[token]
        translation = dictionary[token.strip(PUNCTUATION)]
        if not translation:
            return translation
        start = len(token) - len(token.lstrip(PUNCTUATION))
        end = len(token.rstrip(PUNCTUATION))
        return token[:start] + translation + token[end:]

    def _match_relative_phrase(
        self,
        simplified_tokens: list[str],
        start: int,
        relative_translations: dict[re.Pattern[str], str],
        dictionary: Dictionary,
        settings: "Settings | None",
    ) -> tuple[str, int] | None:
        """Return the English translation and the number of tokens consumed
        for the relative-date phrase (e.g. Czech "za 1 minutu") that starts
        at *start* in *simplified_tokens*, matched with the same per-phrase
        regexes :meth:`_translate` applies to a single token that
        :class:`Dictionary` kept whole for the same reason - or None if no
        such phrase starts there.

        A window that already has, anywhere in it, a plain dictionary word
        for a unit of time (e.g. "hodinu", or "weeks'" in "in three weeks'
        time") is skipped: the existing word-by-word translation already
        completes the "quantity + unit" meaning there on its own, and stops
        in the same place without this method's help. Only a window whose
        unit word the dictionary never resolves by itself anywhere (e.g.
        "minutu") needs the whole phrase matched at once. The longest window
        that passes this check wins, since a shorter prefix of a phrase can
        itself be a different, shorter phrase."""
        last = min(len(simplified_tokens), start + _MAX_RELATIVE_PHRASE_WORDS)
        for end in range(last, start, -1):
            window = simplified_tokens[start:end]
            if any(token in ("", " ") for token in window):
                continue
            if any(
                dictionary[token.strip(PUNCTUATION)] in _FRESHNESS_WORDS
                for token in window
                if token.strip(PUNCTUATION) in dictionary
            ):
                continue
            joined = self._join_chunk(window, settings=settings)
            for pattern, replacement in relative_translations.items():
                if pattern.match(joined):
                    return pattern.sub(replacement, joined), end - start
        return None

    def _match_dictionary_phrase(
        self,
        tokens: list[str],
        start: int,
        dictionary: Dictionary,
        settings: "Settings | None",
    ) -> tuple[str, int] | None:
        """Return the translation and the number of tokens consumed for the
        longest fixed dictionary entry of more than two words (e.g. English
        "day after tomorrow") that starts at *start* in *tokens*, with any
        punctuation around it kept the way :meth:`_translate_token` keeps it
        for a single token - or None if no such entry starts there. An entry
        of two words or fewer, such as a weekday-modifier one, is matched by
        the caller instead."""
        last = min(len(tokens), start + _MAX_RELATIVE_PHRASE_WORDS)
        for end in range(last, start + 2, -1):
            window = tokens[start:end]
            if any(token in ("", " ") for token in window):
                continue
            joined = self._join_chunk(window, settings=settings)
            if not self._in_dictionary(joined, dictionary):
                continue
            translation = self._translate_token(joined, dictionary)
            if translation:
                return translation, end - start
        return None

    @staticmethod
    def _attached_group_end(
        simplified_tokens: list[str],
        original_tokens: list[str],
        start: int,
        dictionary: Dictionary,
        known_ends: dict[int, int | None],
    ) -> int | None:
        """Return the index of the token that closes the group *start* opens,
        if the group only holds a time, a timezone or a weekday, which belong
        to the date before it.

        *known_ends* is filled with every result found on the way, so that
        passing the same dictionary for several groups of the same tokens
        looks at each token only a constant number of times, instead of
        scanning to the end of the tokens for every group.
        """
        if start in known_ends:
            return known_ends[start]
        end = None
        last = len(simplified_tokens) - 1
        for i in range(start, len(simplified_tokens)):
            token = simplified_tokens[i].rstrip(",.;:")
            bare = token.strip(PUNCTUATION)
            original_bare = original_tokens[i].strip(PUNCTUATION + ",.;:")
            if bare and not (
                _ENCLOSED_TIME.fullmatch(bare)
                or (
                    bare in dictionary
                    and (not dictionary[bare] or dictionary[bare] in _ENCLOSED_WORDS)
                )
                or (original_bare.isupper() and is_timezone_token(original_bare))
            ):
                last = i
                break
            if token.endswith(_CLOSING_MARKS) and (i > start or len(token) > 1):
                end = i
                last = i if i == start else i - 1
                break
        # Each group that opens between *start* and *last* is scanned over the
        # same tokens, to the same end: no token in between closes a group, or
        # the scan would have stopped there. *last* is the token where the scan
        # stopped, except for a closing token: a lone quote or bracket closes
        # a group only if it does not open it, so it is not *last* then.
        for i in range(start, last + 1):
            known_ends[i] = end
        return end

    def _join_chunk(self, chunk: Sequence[str], settings: "Settings | None") -> str:
        if "no_word_spacing" in self.info:
            return self._join(chunk, separator="", settings=settings)
        return re.sub(r"\s{2,}", " ", " ".join(chunk))

    def _token_with_digits_is_ok(self, token: str) -> bool:
        if "no_word_spacing" in self.info:
            return re.search(r"[\d\.:\-/]+", token) is not None

        return re.search(r"\d+", token) is not None

    def _simplify(
        self,
        date_string: str,
        settings: "Settings | None" = None,
        english_year_words: bool = True,
    ) -> str:
        date_string = date_string.lower()
        if english_year_words and self.shortname.split("-")[0] == "en":
            date_string = _simplify_english_years(date_string)
        if self._uses_chinese_numeral_dates:
            date_string = _simplify_chinese_numeral_dates(date_string)
        if self._translates_letters:
            date_string = _translate_letters(date_string)
        simplifications = self._get_simplifications(settings=settings)

        if self.info.get("name") == "ru":
            date_string = self._process_russian_compound_ordinals(
                date_string, simplifications
            )
        else:
            date_string = self._apply_simplifications(date_string, simplifications)

        return date_string

    def _apply_simplifications(
        self,
        date_string: str,
        simplifications: Iterable[Mapping[re.Pattern[str], str]],
    ) -> str:
        for simplification in simplifications:
            pattern, replacement = next(iter(simplification.items()))
            date_string = pattern.sub(replacement, date_string).lower()
        return date_string

    def _process_russian_compound_ordinals(
        self,
        date_string: str,
        simplifications: Iterable[Mapping[re.Pattern[str], str]],
    ) -> str:
        """Process Russian compound ordinals mathematically (двадцать + первое = 21)."""
        date_string = self._apply_simplifications(date_string, simplifications)

        def replace_number_pairs(match: re.Match[str]) -> str:
            first, second = match.groups()
            # Numbers can be too long for int(), so check their digits first.
            if first not in ("20", "30") or len(second) != 1:
                return match.group(0)
            try:
                result = int(first) + int(second)
            except ValueError:
                # A digit that the regular expression matches but int() does not
                # know, e.g. one added to Unicode after this Python version.
                return match.group(0)
            if second != "0" and result <= 31:
                return str(result)
            return match.group(0)

        number_pair_pattern = r"\b(\d+)\s+(\d+)\b"
        return re.sub(number_pair_pattern, replace_number_pairs, date_string)

    def _get_simplifications(
        self, settings: "Settings | None" = None
    ) -> list[dict[re.Pattern[str], str]]:
        no_word_spacing = _parse_bool(self.info.get("no_word_spacing", False))
        assert settings is not None
        with self._lock:
            if settings.NORMALIZE:
                if self._normalized_simplifications is None:
                    normalized_simplifications = []
                    simplifications = self._generate_simplifications(normalize=True)
                    for simplification in simplifications:
                        pattern, replacement = next(iter(simplification.items()))
                        compiled_pattern = _compile_simplification(
                            pattern, no_word_spacing
                        )
                        normalized_simplifications.append(
                            {compiled_pattern: replacement}
                        )
                    # Assign only once fully built so other threads never observe
                    # a partially-populated list.
                    self._normalized_simplifications = normalized_simplifications
                return self._normalized_simplifications

            if self._simplifications is None:
                simplifications_built = []
                simplifications = self._generate_simplifications(normalize=False)
                for simplification in simplifications:
                    pattern, replacement = next(iter(simplification.items()))
                    compiled_pattern = _compile_simplification(pattern, no_word_spacing)
                    simplifications_built.append({compiled_pattern: replacement})
                self._simplifications = simplifications_built
            return self._simplifications

    def _generate_simplifications(
        self, normalize: bool = False
    ) -> list[dict[str, str]]:
        simplifications = []
        for simplification in self.info.get("simplifications", []):
            c_simplification: dict[str, str] = {}
            key, value = next(iter(simplification.items()))
            if normalize:
                key = normalize_unicode(key)

            if isinstance(value, int):
                c_simplification[key] = str(value)
            else:
                c_simplification[key] = normalize_unicode(value) if normalize else value

            simplifications.append(c_simplification)
        return simplifications

    def _clear_future_words(self, words: list[str]) -> list[str]:
        # A unit keeps the punctuation it was written next to, so "2 hours,"
        # becomes "hour,". That is still the unit of a future expression, and
        # dropping the "in" of one is what turns it into a past date.
        bare_words = {word.strip(PUNCTUATION) for word in words if word}
        if bare_words.isdisjoint(_FRESHNESS_WORDS):
            words[words.index("in")] = ""
        return words

    def _join(
        self,
        tokens: Sequence[str],
        separator: str = " ",
        settings: "Settings | None" = None,
    ) -> str:
        if not tokens:
            return ""

        capturing_splitters = self._get_splitters(settings)["capturing"]
        joined = tokens[0]
        for i in range(1, len(tokens)):
            left, right = tokens[i - 1], tokens[i]
            if left not in capturing_splitters and right not in capturing_splitters:
                joined += separator
            joined += right

        return joined

    def _get_dictionary(self, settings: "Settings | None" = None) -> Dictionary:
        assert settings is not None
        if not settings.NORMALIZE:
            return self._bind_settings(self._get_base_dictionary(), settings)
        return self._bind_settings(self._get_normalized_dictionary(settings), settings)

    def _get_base_dictionary(self) -> Dictionary:
        with self._lock:
            if self._dictionary is None:
                self._generate_dictionary()
            assert self._dictionary is not None
            return self._dictionary

    def _get_normalized_dictionary(
        self, settings: "Settings | None" = None
    ) -> NormalizedDictionary:
        with self._lock:
            if self._normalized_dictionary is None:
                self._generate_normalized_dictionary()
            assert self._normalized_dictionary is not None
            return self._normalized_dictionary

    @staticmethod
    def _bind_settings(dictionary: _D, settings: "Settings") -> _D:
        # A shallow copy shares the heavy state (translations, regex caches) by
        # reference but gets its own settings, so the shared, cached dictionary
        # instance is not mutated per call.
        bound = copy.copy(dictionary)
        bound._settings = settings
        return bound

    def _get_wordchars(self, settings: "Settings | None" = None) -> set[str]:
        with self._lock:
            if self._wordchars is None:
                self._set_wordchars(settings)
            assert self._wordchars is not None
            return self._wordchars

    def _get_splitters(self, settings: "Settings | None" = None) -> dict[str, set[str]]:
        with self._lock:
            if self._splitters is None:
                self._set_splitters(settings)
            assert self._splitters is not None
            return self._splitters

    def _set_splitters(self, settings: "Settings | None" = None) -> None:
        splitters: dict[str, set[str]] = {
            # The ones that split string only if they are not surrounded by letters from both sides:
            "wordchars": set(),
            # The ones that are not filtered out from tokens after split:
            "capturing": set(),
        }
        splitters["capturing"] |= set(ALWAYS_KEEP_TOKENS)

        wordchars = self._get_wordchars(settings)
        skip = set(self.info.get("skip", [])) | splitters["capturing"]
        for token in skip:
            if not re.match(r"^\W+$", token, re.UNICODE):
                continue
            if token in wordchars:
                splitters["wordchars"].add(token)

        self._splitters = splitters

    def _set_wordchars(self, settings: "Settings | None" = None) -> None:
        wordchars: set[str] = set()
        for word in self._get_dictionary(settings):
            if re.match(r"^[\W\d_]+$", word, re.UNICODE):
                continue
            for char in word:
                wordchars.add(char.lower())

        self._wordchars = wordchars - {" "} | {
            "0",
            "1",
            "2",
            "3",
            "4",
            "5",
            "6",
            "7",
            "8",
            "9",
        }

    def get_wordchars_for_detection(self, settings: "Settings | None") -> set[str]:
        with self._lock:
            if self._wordchars_for_detection is not None:
                return self._wordchars_for_detection
            wordchars: set[str] = set()
            for word in self._get_dictionary(settings):
                if re.match(r"^[\W\d_]+$", word, re.UNICODE):
                    continue
                for char in word:
                    wordchars.add(char.lower())
            self._wordchars_for_detection = wordchars - {
                "0",
                "1",
                "2",
                "3",
                "4",
                "5",
                "6",
                "7",
                "8",
                "9",
                "q",
                "a",
                "m",
                "p",
                " ",
                *punctuation,
            }
        return self._wordchars_for_detection

    def _generate_dictionary(self, settings: "Settings | None" = None) -> None:
        self._dictionary = Dictionary(self.info, settings=settings)

    def _generate_normalized_dictionary(
        self, settings: "Settings | None" = None
    ) -> None:
        self._normalized_dictionary = NormalizedDictionary(self.info, settings=settings)
