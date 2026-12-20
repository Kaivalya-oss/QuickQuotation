"""Input types shared by both APIs."""
from datetime import date, datetime
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

FIRST_YEAR, LAST_YEAR = 2000, 2100


def _sensible_year(value):
    # Far-off years (1, 9999) overflow when India time is turned into UTC and crashed the request.
    if value is not None and not FIRST_YEAR <= value.year <= LAST_YEAR:
        raise ValueError(f"Choose a date between the years {FIRST_YEAR} and {LAST_YEAR}.")
    return value


Day = Annotated[date, AfterValidator(_sensible_year)]
Moment = Annotated[datetime, AfterValidator(_sensible_year)]


def Text(max_length: int, min_length: int = 1):  # noqa: N802 - used like a type
    """Text with spaces trimmed first, so "   " counts as empty and a name can't be saved blank."""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length)]
