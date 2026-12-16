import re
import threading
import warnings
from datetime import UTC, datetime, timedelta, tzinfo
from functools import cache
from typing import TYPE_CHECKING, Literal, NamedTuple, TypedDict, overload

import pytz
import regex

from .timezones import timezone_info_list

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from .conf import Settings

_MAX_EXTRA_TZ = 2
"""Timezone tokens equivalent to the first one, e.g. "CDT" and "(CDT)" after
"-0500", that :func:`pop_tz_offset_from_string` also removes."""

_NUMERIC_OFFSET_BEFORE_YEAR = re.compile(r"[+-]\d{1,2}(?::?\d{2})?\s?(\d{4})$")
"""Matches a numeric offset immediately followed by a trailing 4-digit year,
e.g. Twitter's "Fri Jan 26 16:32:21 +0000 2018" (GH-375), where the offset
regexes in :data:`~dateparser.timezones.timezone_info_list` (anchored to the
true end of the string, so that search stays fast for the common case) would
otherwise miss it. This is a single, cheap, non-alternating pattern checked
only once the normal lookup already failed, so it adds no cost there."""

_pytz_zone_names = {name.lower(): name for name in pytz.all_timezones}
_region_tz_regex = re.compile(
    r"(\s)([A-Za-z]+(?:[_-][A-Za-z]+)*(?:\s*/\s*[A-Za-z]+(?:[_-][A-Za-z]+)*)+)$"
)
"""Matches a trailing pytz region/city timezone name, e.g. "Australia/Sydney",
possibly with stray whitespace around the "/" left by locale translation."""


class _TzOffsetInfo(TypedDict):
    regex: regex.Pattern[str]
    offset: timedelta


class StaticTzInfo(tzinfo):
    def __init__(self, name: str, offset: timedelta) -> None:
        self.__offset = offset
        self.__name = name

    def tzname(self, dt: datetime | None) -> str:
        return self.__name

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self.__offset

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} '{self.__name}'>"

    def localize(self, dt: datetime, is_dst: bool = False) -> datetime:
        if dt.tzinfo is not None:
            raise ValueError("Not naive datetime (tzinfo is already set)")
        return dt.replace(tzinfo=self)

    def __getinitargs__(self) -> tuple[str, timedelta]:
        return self.__name, self.__offset


def _search_and_pop_tz(date_string: str) -> tuple[str, str, timedelta] | None:
    """Find and remove the first timezone token from ``date_string``.

    Returns a ``(new_string, name, offset)`` tuple, or ``None`` if no timezone
    token is present.
    """
    found = _find_tz(date_string)
    if found is None:
        return _search_and_pop_tz_before_year(date_string)
    (start, stop), name, offset = found
    # A token glued to the digits that follow, as in
    # 2019-09-28WIB19:17:34, leaves a space so that the date and time
    # digits stay apart.
    glued = stop < len(date_string) and date_string[stop - 1].isalpha()
    separator = " " if glued else ""
    return date_string[: start + 1] + separator + date_string[stop:], name, offset


def _search_and_pop_region_tz(date_string: str) -> tuple[str, str] | None:
    """Find and remove a trailing pytz region/city timezone name (e.g.
    "Australia/Sydney") from ``date_string``.

    Returns a ``(new_string, zone_name)`` tuple, or ``None`` if none is
    present. Unlike :func:`_search_and_pop_tz`, the zone name is matched
    case-insensitively against ``pytz.all_timezones`` because locale
    translation may have already lowercased the string by the time this runs.
    """
    region_match = _region_tz_regex.search(date_string)
    if region_match is None:
        return None
    candidate = re.sub(r"\s*/\s*", "/", region_match.group(2))
    name = _pytz_zone_names.get(candidate.lower())
    if name is None:
        return None
    start, stop = region_match.start(1), region_match.end(2)
    return date_string[: start + 1] + date_string[stop:], name


def _search_and_pop_tz_before_year(
    date_string: str,
) -> tuple[str, str, timedelta] | None:
    """Like :func:`_search_and_pop_tz`, but for a numeric offset immediately
    followed by a trailing year instead of being at the very end."""
    year_match = _NUMERIC_OFFSET_BEFORE_YEAR.search(date_string)
    if year_match is None:
        return None
    trimmed = date_string[: year_match.start(1)].rstrip()
    found = _find_tz(trimmed)
    if found is None:
        return None
    (start, stop), name, offset = found
    rest = trimmed[: start + 1] + trimmed[stop:]
    if rest and not rest[-1].isspace():
        rest += " "
    return rest + year_match.group(1), name, offset


@overload
def pop_tz_offset_from_string(
    date_string: str,
    as_offset: Literal[True] = True,
    settings: "Settings | None" = None,
) -> tuple[str, StaticTzInfo | pytz.BaseTzInfo | None]: ...


@overload
def pop_tz_offset_from_string(
    date_string: str,
    as_offset: Literal[False],
    settings: "Settings | None" = None,
) -> tuple[str, str | None]: ...


def pop_tz_offset_from_string(
    date_string: str, as_offset: bool = True, settings: "Settings | None" = None
) -> tuple[str, StaticTzInfo | pytz.BaseTzInfo | str | None]:
    region_match = _search_and_pop_region_tz(date_string)
    if region_match is not None:
        date_string, name = region_match
        return date_string, (pytz.timezone(name) if as_offset else name)

    overrides = settings.TIMEZONE_ABBREVIATIONS if settings else {}
    match = _search_and_pop_tz(date_string)
    if match is None:
        return date_string, None

    date_string, name, offset = match
    offset = overrides.get(name, offset)
    result = StaticTzInfo(name, offset) if as_offset else name

    # A date string may carry both a numeric UTC offset and a redundant,
    # equivalent timezone abbreviation, e.g. the RFC 2822 email form
    # ``-0500 (CDT)`` (the parenthesised name is informational and the numeric
    # offset is authoritative). Only one token is removed above; strip up to
    # _MAX_EXTRA_TZ more, equivalent ones so the leftover does not break the
    # rest of the parser. The remainder is right-stripped first because the
    # numeric-offset regexes are anchored at the end of the string.
    for _ in range(_MAX_EXTRA_TZ):
        extra = _search_and_pop_tz(date_string.rstrip())
        if extra is None or overrides.get(extra[1], extra[2]) != offset:
            break
        date_string = extra[0]

    return date_string, result


_time_suffix_regex = re.compile(
    r"(?:\d:\d{2}(?::\d{2})?(?:\s*[ap]\.?m\.?)?|\d\s*[ap]\.?m\.?)\s*$",
    re.IGNORECASE,
)


def _strip_tz(
    date_string: str, settings: "Settings | None" = None
) -> tuple[str | None, str | None]:
    """Return *date_string* without its timezone, or ``None`` if it has none,
    and that timezone if it is ambiguous, i.e. it may be a word of some
    language instead, like the Turkish month ``Mart``, as opposed to ``MART``,
    ``+03:00`` or ``4:30 pm est``."""
    found = _find_tz(date_string)
    if not found:
        return None, None
    (start, stop), _, _ = found
    before, tz = date_string[: start + 1], date_string[start + 1 : stop]
    unambiguous = tz == tz.upper() or bool(_time_suffix_regex.search(before))
    stripped, _ = pop_tz_offset_from_string(
        date_string, as_offset=False, settings=settings
    )
    return stripped, None if unambiguous else re.sub(r"^\W+|\W+$", "", tz)


def word_is_tz(word: str) -> bool:
    return bool(_tz_regexes().names.match(word))


def is_timezone_token(token: str) -> bool:
    """Whether ``token`` is, on its own, a recognized timezone abbreviation.

    Unlike :func:`word_is_tz` (a case-sensitive prefix match used while
    scanning original-cased text), this trims surrounding whitespace and does a
    case-insensitive *full* match, so it recognizes an already-lowercased,
    space-padded token such as ``" est"``. Because the match is anchored, an
    ordinary word that merely begins with a timezone abbreviation is not
    treated as a timezone (e.g. ``"actualisé"`` is not the ``ACT`` zone). This
    is used only on single edge tokens, so the trailing ``.*`` in the UTC/GMT
    numeric-offset patterns (which a full match would otherwise let absorb
    following text) is not a concern here.
    """
    return bool(_tz_regexes().names_ignorecase.fullmatch(token.strip()))


def convert_to_local_tz(
    datetime_obj: datetime, datetime_tz_offset: timedelta
) -> datetime:
    warnings.warn(
        "dateparser.timezone_parser.convert_to_local_tz is deprecated and "
        "will be removed in a future version.",
        FutureWarning,
        stacklevel=2,
    )
    return datetime_obj - datetime_tz_offset + local_tz_offset


def build_tz_offsets(
    search_regex_parts: list[str],
) -> "Iterator[tuple[str, _TzOffsetInfo]]":
    warnings.warn(
        "dateparser.timezone_parser.build_tz_offsets() is deprecated and "
        "will be removed in a future version.",
        FutureWarning,
        stacklevel=2,
    )

    def get_offset(
        tz_obj: tuple[str, int], pattern: str, repl: str = "", replw: str = ""
    ) -> tuple[str, _TzOffsetInfo]:
        return (
            tz_obj[0],
            {
                "regex": regex.compile(
                    regex.sub(repl, replw, pattern % tz_obj[0]), regex.IGNORECASE
                ),
                "offset": timedelta(seconds=tz_obj[1]),
            },
        )

    def offsets() -> "Iterator[tuple[str, _TzOffsetInfo]]":
        for tz_info in timezone_info_list:
            for pattern in tz_info["regex_patterns"]:
                for tz_obj in tz_info["timezones"]:
                    search_regex_parts.append(tz_obj[0])
                    yield get_offset(tz_obj, pattern)
                    for replace, replacewith in tz_info.get("replace", []):
                        search_regex_parts.append(
                            regex.sub(replace, replacewith, tz_obj[0])
                        )
                        yield get_offset(tz_obj, pattern, replace, replacewith)

    return offsets()


class _TzRegexes(NamedTuple):
    families: list[tuple[regex.Pattern[str], list[tuple[str, timedelta]]]]
    """``(pattern, timezones)`` pairs, one per pattern template of
    :data:`~dateparser.timezones.timezone_info_list`, where group ``tz<i>`` of
    *pattern* matching means that ``timezones[i]``, a ``(name, offset)`` pair,
    was found."""
    names: re.Pattern[str]
    """Matches any timezone name."""
    names_ignorecase: re.Pattern[str]
    """Matches any timezone name, case-insensitively."""


_tz_regexes_lock = threading.Lock()


def _tz_regexes() -> _TzRegexes:
    """Return the timezone regexes, compiled on first use."""
    with _tz_regexes_lock:
        return _build_tz_regexes()


@cache
def _build_tz_regexes() -> _TzRegexes:
    families: list[tuple[regex.Pattern[str], list[tuple[str, timedelta]]]] = []
    names: list[str] = []
    for tz_info in timezone_info_list:
        for template in tz_info["regex_patterns"]:
            alternatives: list[str] = []
            timezones: list[tuple[str, timedelta]] = []
            for name, offset in tz_info["timezones"]:
                variants = [name] + [
                    regex.sub(replace, replacewith, name)
                    for replace, replacewith in tz_info.get("replace", [])
                ]
                for variant in variants:
                    names.append(variant)
                    alternatives.append(f"(?P<tz{len(timezones)}>{variant})")
                    timezones.append((name, timedelta(seconds=offset)))
            flags = regex.IGNORECASE
            if template.endswith("$"):
                # Every match ends at the end of the string, so searching
                # backwards finds the same match much faster.
                flags |= regex.REVERSE
            pattern = regex.compile(
                template % f"(?:{'|'.join(alternatives)})", flags, cache_pattern=False
            )
            families.append((pattern, timezones))
    # Only used for anchored matching, which re compiles and runs faster.
    names_pattern = "|".join(names)
    return _TzRegexes(
        families,
        re.compile(names_pattern),
        re.compile(names_pattern, re.IGNORECASE),
    )


def _find_tz(
    string: str,
) -> tuple[tuple[int, int], str, timedelta] | None:
    """Return the span, name and offset of the timezone found in *string*,
    or ``None``.

    Earlier pattern templates take precedence over later ones. Within a
    template, the earliest timezone wins, and ties go to the leftmost match.
    """
    for pattern, timezones in _tz_regexes().families:
        matches: Iterable[regex.Match[str]]
        if pattern.flags & regex.REVERSE:
            match = pattern.search(string)
            matches = [match] if match else []
        else:
            # overlapped: in "EST/EDT" both matches share the "/"
            matches = pattern.finditer(string, overlapped=True)
        best: tuple[int, tuple[int, int]] | None = None
        # The same timezone text always matches the same group, and finding
        # that group means checking hundreds of them, so do it once per text.
        # Group 1 and the last group match the characters around the text.
        indexes: dict[str, int] = {}
        for match in matches:
            text = string[match.end(1) : match.start(pattern.groups)].lower()
            if text not in indexes:
                group = next(k for k, v in match.groupdict().items() if v is not None)
                indexes[text] = int(group[2:])
            index = indexes[text]
            if best is None or index < best[0]:
                best = (index, match.span())
        if best:
            name, offset = timezones[best[0]]
            return best[1], name, offset
    return None


def get_local_tz_offset() -> timedelta:
    offset = datetime.now() - datetime.now(tz=UTC).replace(tzinfo=None)
    return timedelta(days=offset.days, seconds=round(offset.seconds, -1))


local_tz_offset = get_local_tz_offset()
