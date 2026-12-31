"""Property 7: timestamp-count validation matches distinct timestamp coverage.

For every raw table with valid timestamp fields and unique timestamp and
series pairs, an ``insufficient_timestamps`` issue is present exactly when
the table contains fewer than two distinct normalised timestamps. Any
resulting non-empty report prevents canonical output.

**Validates: Requirements 3.3, 4.4**
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.errors import IssueCode
from datareels.preparation import (
    DataValidationError,
    RawSourceRecord,
    normalise_timestamp,
    validate_observations,
    validate_records,
)

_SOURCE_NAME = "observations.csv"
_MIN_DATETIME = datetime(2000, 1, 1, tzinfo=UTC)
_MAX_DATETIME = datetime(2030, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
_WHITESPACE = st.sampled_from(("", " ", "\t", "  "))


def _series_core() -> SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="_-"
        ),
        min_size=1,
        max_size=12,
    )


def _value_text() -> SearchStrategy[str]:
    return st.floats(
        allow_nan=False,
        allow_infinity=False,
        width=64,
    ).map(repr)


def _timestamp_representation(moment: datetime) -> SearchStrategy[str]:
    """Represent one UTC instant using several valid ISO 8601 forms."""

    utc_moment = moment.astimezone(UTC)
    naive = utc_moment.replace(tzinfo=None)
    fixed_forms = (
        naive.isoformat(),
        utc_moment.isoformat(),
        f"{naive.isoformat()}Z",
    )

    def with_offset(offset_minutes: int) -> str:
        offset = timezone(timedelta(minutes=offset_minutes))
        return utc_moment.astimezone(offset).isoformat()

    return st.one_of(
        st.sampled_from(fixed_forms),
        st.integers(min_value=-14 * 60, max_value=14 * 60).map(with_offset),
    )


@st.composite
def timestamp_count_records(draw: DrawFn) -> tuple[RawSourceRecord, ...]:
    """Generate valid records with unique pairs and a controlled timestamp count."""

    distinct_count = draw(st.integers(min_value=0, max_value=4))
    if distinct_count == 0:
        return ()

    instants = draw(
        st.lists(
            st.datetimes(
                min_value=_MIN_DATETIME,
                max_value=_MAX_DATETIME,
                timezones=st.just(UTC),
            ),
            min_size=distinct_count,
            max_size=distinct_count,
            unique=True,
        )
    )
    series_pool = draw(st.lists(_series_core(), min_size=1, max_size=4, unique=True))

    fields: list[tuple[str, str, str]] = []
    for instant in instants:
        present_series = draw(
            st.lists(
                st.sampled_from(series_pool),
                min_size=1,
                max_size=len(series_pool),
                unique=True,
            )
        )
        for core in present_series:
            series = f"{draw(_WHITESPACE)}{core}{draw(_WHITESPACE)}"
            fields.append(
                (
                    draw(_timestamp_representation(instant)),
                    series,
                    draw(_value_text()),
                )
            )

    ordered_fields = draw(st.permutations(fields))
    return tuple(
        RawSourceRecord(
            source_name=_SOURCE_NAME,
            source_line=source_line,
            timestamp_raw=timestamp_raw,
            series_raw=series_raw,
            value_raw=value_raw,
        )
        for source_line, (timestamp_raw, series_raw, value_raw) in enumerate(
            ordered_fields,
            start=2,
        )
    )


@settings(max_examples=100, deadline=None)
@given(records=timestamp_count_records())
def test_timestamp_count_matches_distinct_normalized_timestamp_coverage(
    records: tuple[RawSourceRecord, ...],
) -> None:
    normalised_timestamps = [
        normalise_timestamp(record.timestamp_raw) for record in records
    ]
    assert all(timestamp is not None for timestamp in normalised_timestamps)
    distinct_timestamps = {
        timestamp for timestamp in normalised_timestamps if timestamp is not None
    }
    expect_insufficient = len(distinct_timestamps) < 2

    report = validate_observations(records, source_name=_SOURCE_NAME)
    issue_codes = [issue.code for issue in report]

    assert (IssueCode.INSUFFICIENT_TIMESTAMPS in issue_codes) is expect_insufficient
    assert all(code is IssueCode.INSUFFICIENT_TIMESTAMPS for code in issue_codes)

    if expect_insufficient:
        with pytest.raises(DataValidationError) as caught:
            validate_records(records, source_name=_SOURCE_NAME)
        assert caught.value.report == report
    else:
        dataset = validate_records(records, source_name=_SOURCE_NAME)
        assert len(dataset) == len(records)
        assert dataset["timestamp"].nunique() == len(distinct_timestamps)
