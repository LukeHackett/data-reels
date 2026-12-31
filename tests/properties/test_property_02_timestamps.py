"""Property 2: timestamp normalisation preserves the represented instant.

For every valid ISO 8601 date or datetime within the supported timestamp
range, normalisation produces a UTC timestamp for the same instant. Date-only
and naive datetime values retain their calendar fields and are interpreted as
UTC; offset-aware values are converted to the equivalent UTC instant.

**Validates: Requirements 2.1, 2.2**
"""

from datetime import UTC, date, datetime, timedelta, timezone

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn

from datareels.preparation import normalise_timestamp

_MIN_DATE = date(1800, 1, 1)
_MAX_DATE = date(2200, 12, 31)
_MIN_DATETIME = datetime(1800, 1, 1)
_MAX_DATETIME = datetime(2200, 12, 31, 23, 59, 59, 999999)


def _calendar_fields(value: datetime) -> tuple[int, int, int, int, int, int, int]:
    return (
        value.year,
        value.month,
        value.day,
        value.hour,
        value.minute,
        value.second,
        value.microsecond,
    )


@st.composite
def iso_timestamp_cases(
    draw: DrawFn,
) -> tuple[str, datetime, tuple[int, int, int, int, int, int, int] | None]:
    """Generate an ISO 8601 value, its expected UTC instant, and wall fields."""

    kind = draw(st.sampled_from(("date", "naive", "aware")))

    if kind == "date":
        day = draw(st.dates(min_value=_MIN_DATE, max_value=_MAX_DATE))
        expected = datetime(day.year, day.month, day.day, tzinfo=UTC)
        return day.isoformat(), expected, _calendar_fields(expected)

    moment = draw(st.datetimes(min_value=_MIN_DATETIME, max_value=_MAX_DATETIME))
    if kind == "naive":
        expected = moment.replace(tzinfo=UTC)
        return moment.isoformat(), expected, _calendar_fields(expected)

    offset_minutes = draw(
        st.one_of(
            st.just(0),
            st.integers(min_value=-23 * 60, max_value=23 * 60),
        )
    )
    offset = timezone(timedelta(minutes=offset_minutes))
    aware = moment.replace(tzinfo=offset)
    raw = aware.isoformat()
    if offset_minutes == 0 and draw(st.booleans()):
        raw = f"{raw[:-6]}Z"
    return raw, aware.astimezone(UTC), None


@settings(max_examples=100, deadline=None)
@given(case=iso_timestamp_cases())
def test_timestamp_normalisation_preserves_the_represented_instant(
    case: tuple[
        str,
        datetime,
        tuple[int, int, int, int, int, int, int] | None,
    ],
) -> None:
    raw, expected, wall_clock_fields = case

    normalised = normalise_timestamp(raw)

    assert normalised is not None
    assert normalised.tzinfo == UTC
    assert normalised.to_pydatetime() == expected
    if wall_clock_fields is not None:
        assert _calendar_fields(normalised.to_pydatetime()) == wall_clock_fields
