from collections.abc import Callable
from datetime import datetime
from typing import Any

from .conf import Settings, apply_settings
from .timezone_parser import pop_tz_offset_from_string
from .utils import _get_localzone, apply_timezone, localize_timezone, strip_braces
from .utils.strptime import _get_clamped_leap_second, _validate_leap_second


class DateParser:
    def parse(
        self,
        date_string: str,
        parse_method: Callable[
            ...,
            tuple[datetime, str | None] | tuple[datetime, str | None, tuple[str, ...]],
        ],
        settings: Settings | dict[str, Any] | None = None,
        date_order: str | None = None,
    ) -> tuple[datetime, str | None]:
        date_obj, period, _ = self._parse_with_parts(
            date_string, parse_method, settings=settings, date_order=date_order
        )
        return date_obj, period

    @apply_settings
    def _parse_with_parts(
        self,
        date_string: str,
        parse_method: Callable[
            ...,
            tuple[datetime, str | None] | tuple[datetime, str | None, tuple[str, ...]],
        ],
        settings: Settings | dict[str, Any] | None = None,
        date_order: str | None = None,
        raw_date_string: str | None = None,
    ) -> tuple[datetime, str | None, tuple[str, ...]]:
        assert isinstance(settings, Settings)
        date_string = str(date_string)

        if not date_string.strip():
            raise ValueError("Empty string")

        date_string = strip_braces(date_string)
        date_string, ptz = pop_tz_offset_from_string(date_string, settings=settings)

        result = parse_method(
            date_string, settings=settings, tz=ptz, date_order=date_order
        )
        date_obj, period = result[:2]
        parts = result[2] if len(result) == 3 else ()

        if (
            ptz is None
            and raw_date_string is not None
            and _get_clamped_leap_second() is not None
        ):
            # Translating the date string into English can turn its own
            # timezone abbreviation into an unrelated dictionary word in
            # another locale (e.g. "EST" reads as a weekday name in guz),
            # silently dropping it before it ever reaches the pop above.
            # Re-derive it from the untranslated string, which regex-matches
            # it regardless of locale, and reject a clamped leap second that
            # does not hold against that offset instead of wrongly accepting
            # it against `settings.TIMEZONE`.
            _, raw_ptz = pop_tz_offset_from_string(raw_date_string, settings=settings)
            if raw_ptz is not None:
                _validate_leap_second(date_obj, raw_ptz)

        _settings_tz = settings.TIMEZONE.lower()

        if ptz:
            if hasattr(ptz, "localize"):
                date_obj = ptz.localize(date_obj)
            else:
                date_obj = date_obj.replace(tzinfo=ptz)
            if "local" not in _settings_tz:
                date_obj = apply_timezone(date_obj, settings.TIMEZONE)
        elif "local" in _settings_tz:
            date_obj = date_obj.replace(tzinfo=_get_localzone())
        else:
            date_obj = localize_timezone(date_obj, settings.TIMEZONE)

        if settings.TO_TIMEZONE:
            date_obj = apply_timezone(date_obj, settings.TO_TIMEZONE)

        if not settings.RETURN_AS_TIMEZONE_AWARE or (
            settings.RETURN_AS_TIMEZONE_AWARE
            and "default" == settings.RETURN_AS_TIMEZONE_AWARE
            and not ptz
        ):
            date_obj = date_obj.replace(tzinfo=None)

        return date_obj, period, parts


date_parser = DateParser()
