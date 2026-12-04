from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from typing import TYPE_CHECKING

from dateparser.timezone_parser import StaticTzInfo, pop_tz_offset_from_string
from dateparser.utils import (
    _get_localzone,
    apply_timezone,
    localize_timezone,
    strip_braces,
)

if TYPE_CHECKING:
    from dateparser.conf import Settings


def _resolve_now_from_relative_base(
    relative_base: datetime,
    settings: "Settings",
    ptz: StaticTzInfo | None,
    get_local_tz: Callable[[], tzinfo],
) -> datetime:
    now = relative_base

    if "local" not in settings.TIMEZONE.lower():
        now = localize_timezone(now, settings.TIMEZONE)

    if ptz:
        now = now.astimezone(ptz) if now.tzinfo else ptz.localize(now)

    if not now.tzinfo:
        now = now.replace(tzinfo=get_local_tz())

    return now


def _resolve_now_without_relative_base(
    settings: "Settings",
    ptz: StaticTzInfo | None,
    get_local_tz: Callable[[], tzinfo],
) -> datetime:
    _settings_tz = settings.TIMEZONE.lower()

    if ptz:
        localized_now = datetime.now(ptz)
        return (
            localized_now
            if "local" in _settings_tz
            else apply_timezone(localized_now, settings.TIMEZONE)
        )

    if "local" not in _settings_tz:
        return apply_timezone(datetime.now(tz=UTC), settings.TIMEZONE)

    return datetime.now(get_local_tz())


def resolve_relative_now(
    date_string: str,
    settings: "Settings",
    get_local_tz: Callable[[], tzinfo] = _get_localzone,
) -> tuple[str, datetime, StaticTzInfo | None]:
    """Strip any inline timezone from ``date_string`` and resolve the "now"
    datetime that relative-date parsers should compute their offsets from,
    honoring ``settings.RELATIVE_BASE`` and ``settings.TIMEZONE``.

    Returns a ``(date_string, now, ptz)`` tuple, where ``date_string`` has had
    its inline timezone (if any) stripped.
    """
    date_string = strip_braces(date_string)
    date_string, ptz = pop_tz_offset_from_string(date_string, settings=settings)

    if settings.RELATIVE_BASE:
        now = _resolve_now_from_relative_base(
            settings.RELATIVE_BASE, settings, ptz, get_local_tz
        )
    else:
        now = _resolve_now_without_relative_base(settings, ptz, get_local_tz)

    return date_string, now, ptz
