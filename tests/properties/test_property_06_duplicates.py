"""Property 6: duplicate detection covers exactly affected valid-key rows.

For generated raw tables, the Source_Lines receiving a
``duplicate_observation`` issue must be exactly the union of rows with valid
normalised timestamp and series keys in duplicate groups. Groups remain
reportable when their rows have unrelated field errors. Rows with an invalid
key component are excluded rather than speculatively grouped.

The validator must report every affected row, retain every input record,
and refuse to produce a Canonical_Dataset.

**Validates: Requirements 3.1, 3.2, 4.2, 4.4**
"""

from collections import defaultdict
from dataclasses import dataclass
from typing import Final

import pandas as pd  # type: ignore[import-untyped]
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.errors import IssueCode
from datareels.preparation import (
    DataValidationError,
    RawSourceRecord,
    normalise_records,
    validate_observations,
    validate_records,
)

type _TimestampKey = tuple[pd.Timestamp, str]

_SOURCE_NAME = "observations.csv"
_FIRST_SOURCE_LINE = 2


@dataclass(frozen=True, slots=True)
class _TimestampCase:
    normalised: pd.Timestamp
    variants: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SeriesCase:
    normalised: str
    variants: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _GeneratedRow:
    timestamp_raw: str
    series_raw: str
    value_raw: str
    key: _TimestampKey | None


_TIMESTAMP_CASES: Final[tuple[_TimestampCase, ...]] = (
    _TimestampCase(
        normalised=pd.Timestamp("2024-01-01T00:00:00Z"),
        variants=(
            "2024-01-01",
            "2024-01-01T00:00:00Z",
            "2024-01-01T00:00:00",
            "2024-01-01T01:00:00+01:00",
            "2023-12-31T19:00:00-05:00",
        ),
    ),
    _TimestampCase(
        normalised=pd.Timestamp("2024-01-02T00:00:00Z"),
        variants=(
            "2024-01-02",
            "2024-01-02T00:00:00Z",
            "2024-01-02T00:00:00",
            "2024-01-02T02:30:00+02:30",
            "2024-01-01T19:00:00-05:00",
        ),
    ),
    _TimestampCase(
        normalised=pd.Timestamp("2024-02-29T00:00:00Z"),
        variants=(
            "2024-02-29",
            "2024-02-29T00:00:00Z",
            "2024-02-29T00:00:00",
            "2024-02-29T03:00:00+03:00",
            "2024-02-28T19:00:00-05:00",
        ),
    ),
)

_SERIES_CASES: Final[tuple[_SeriesCase, ...]] = (
    _SeriesCase(normalised="A", variants=("A", " A ", "\tA\n", "  A  ")),
    _SeriesCase(normalised="a", variants=("a", " a ", "\ta\r", "  a  ")),
    _SeriesCase(
        normalised="Alpha",
        variants=("Alpha", " Alpha ", "\tAlpha\t", "  Alpha  "),
    ),
    _SeriesCase(
        normalised="Alpha beta",
        variants=("Alpha beta", " Alpha beta ", "\tAlpha beta\n"),
    ),
    _SeriesCase(normalised="B", variants=("B", " B ", "\tB\n", "  B  ")),
)

_VALID_VALUES: Final[tuple[str, ...]] = (
    "0",
    "1",
    "-2.5",
    "+4",
    " 3.5e2 ",
    "-0",
    "0.0",
)
_INVALID_VALUES: Final[tuple[str, ...]] = (
    "",
    " ",
    "bad",
    "NaN",
    "inf",
    "1_000",
    "1,000",
    "1 000",
    "0x10",
    "1.2.3",
)
_INVALID_TIMESTAMPS: Final[tuple[str, ...]] = (
    "",
    "not-a-date",
    "2024-02-30",
    "2024-01-01T25:00:00Z",
    "01/02/2024",
    "2024-01-01T00:00:00+25:00",
    "2300-01-01",
)
_INVALID_SERIES: Final[tuple[str, ...]] = ("", " ", "\t", "\n", " \t\r\n ")


def _valid_value() -> SearchStrategy[str]:
    return st.sampled_from(_VALID_VALUES)


def _invalid_value() -> SearchStrategy[str]:
    return st.sampled_from(_INVALID_VALUES)


def _any_value() -> SearchStrategy[str]:
    return st.one_of(_valid_value(), _invalid_value())


def _invalid_timestamp() -> SearchStrategy[str]:
    return st.sampled_from(_INVALID_TIMESTAMPS)


def _invalid_series() -> SearchStrategy[str]:
    return st.sampled_from(_INVALID_SERIES)


def _draw_valid_key_row(
    draw: DrawFn,
    *,
    timestamp_case: _TimestampCase,
    series_case: _SeriesCase,
    value_strategy: SearchStrategy[str],
) -> _GeneratedRow:
    return _GeneratedRow(
        timestamp_raw=draw(st.sampled_from(timestamp_case.variants)),
        series_raw=draw(st.sampled_from(series_case.variants)),
        value_raw=draw(value_strategy),
        key=(timestamp_case.normalised, series_case.normalised),
    )


@st.composite
def _arbitrary_row(draw: DrawFn) -> _GeneratedRow:
    """Generate a row whose key is valid, or a row with one invalid component."""

    kind = draw(st.sampled_from(("valid_key", "invalid_timestamp", "invalid_series")))
    if kind == "valid_key":
        return _draw_valid_key_row(
            draw,
            timestamp_case=draw(st.sampled_from(_TIMESTAMP_CASES)),
            series_case=draw(st.sampled_from(_SERIES_CASES)),
            value_strategy=_any_value(),
        )

    if kind == "invalid_timestamp":
        series_case = draw(st.sampled_from(_SERIES_CASES))
        return _GeneratedRow(
            timestamp_raw=draw(_invalid_timestamp()),
            series_raw=draw(st.sampled_from(series_case.variants)),
            value_raw=draw(_any_value()),
            key=None,
        )

    timestamp_case = draw(st.sampled_from(_TIMESTAMP_CASES))
    return _GeneratedRow(
        timestamp_raw=draw(st.sampled_from(timestamp_case.variants)),
        series_raw=draw(_invalid_series()),
        value_raw=draw(_any_value()),
        key=None,
    )


@st.composite
def _raw_tables(draw: DrawFn) -> tuple[_GeneratedRow, ...]:
    """Generate a shuffled raw table with guaranteed duplicate and bad-key rows.

    The seeded duplicate group includes an invalid value on one row, so every
    example exercises duplicate detection despite an unrelated field error.
    Paired invalid-key rows use matching raw fields to catch implementations
    that might speculatively group unparseable keys.
    """

    timestamp_case = draw(st.sampled_from(_TIMESTAMP_CASES))
    series_case = draw(st.sampled_from(_SERIES_CASES))
    rows = [
        _draw_valid_key_row(
            draw,
            timestamp_case=timestamp_case,
            series_case=series_case,
            value_strategy=_invalid_value(),
        ),
        _draw_valid_key_row(
            draw,
            timestamp_case=timestamp_case,
            series_case=series_case,
            value_strategy=_valid_value(),
        ),
    ]

    for _ in range(draw(st.integers(min_value=0, max_value=2))):
        rows.append(
            _draw_valid_key_row(
                draw,
                timestamp_case=timestamp_case,
                series_case=series_case,
                value_strategy=_any_value(),
            )
        )

    shared_invalid_timestamp = draw(_invalid_timestamp())
    invalid_timestamp_series = draw(st.sampled_from(_SERIES_CASES))
    for _ in range(2):
        rows.append(
            _GeneratedRow(
                timestamp_raw=shared_invalid_timestamp,
                series_raw=draw(st.sampled_from(invalid_timestamp_series.variants)),
                value_raw=draw(_any_value()),
                key=None,
            )
        )

    shared_invalid_series = draw(_invalid_series())
    invalid_series_timestamp = draw(st.sampled_from(_TIMESTAMP_CASES))
    for _ in range(2):
        rows.append(
            _GeneratedRow(
                timestamp_raw=draw(st.sampled_from(invalid_series_timestamp.variants)),
                series_raw=shared_invalid_series,
                value_raw=draw(_any_value()),
                key=None,
            )
        )

    for _ in range(draw(st.integers(min_value=0, max_value=6))):
        rows.append(draw(_arbitrary_row()))

    return tuple(draw(st.permutations(rows)))


def _expected_duplicate_lines(rows: tuple[_GeneratedRow, ...]) -> set[int]:
    lines_by_key: defaultdict[_TimestampKey, list[int]] = defaultdict(list)
    for source_line, row in enumerate(rows, start=_FIRST_SOURCE_LINE):
        if row.key is not None:
            lines_by_key[row.key].append(source_line)

    return {
        source_line
        for key_lines in lines_by_key.values()
        if len(key_lines) >= 2
        for source_line in key_lines
    }


@settings(max_examples=100, deadline=None)
@given(rows=_raw_tables())
def test_duplicate_detection_covers_exactly_valid_duplicate_key_rows(
    rows: tuple[_GeneratedRow, ...],
) -> None:
    records = tuple(
        RawSourceRecord(
            source_name=_SOURCE_NAME,
            source_line=source_line,
            timestamp_raw=row.timestamp_raw,
            series_raw=row.series_raw,
            value_raw=row.value_raw,
        )
        for source_line, row in enumerate(rows, start=_FIRST_SOURCE_LINE)
    )
    expected_lines = _expected_duplicate_lines(rows)

    # The generator always seeds a duplicate group, so this must not be vacuous.
    assert expected_lines

    report = validate_observations(records, source_name=_SOURCE_NAME)
    duplicate_issues = tuple(
        issue for issue in report if issue.code is IssueCode.DUPLICATE_OBSERVATION
    )

    assert all(issue.line is not None for issue in duplicate_issues)
    actual_lines = [issue.line for issue in duplicate_issues if issue.line is not None]

    # Exactly one issue per affected valid-key row, with no extra groups.
    assert len(actual_lines) == len(expected_lines)
    assert set(actual_lines) == expected_lines

    invalid_key_lines = {
        source_line
        for source_line, row in enumerate(rows, start=_FIRST_SOURCE_LINE)
        if row.key is None
    }
    assert invalid_key_lines.isdisjoint(actual_lines)

    for issue in duplicate_issues:
        assert issue.file == _SOURCE_NAME
        assert issue.line in expected_lines
        assert issue.column is None
        assert issue.value is None
        assert issue.message

    # Every record is retained; duplicate rows are not aggregated or replaced.
    normalised = normalise_records(records)
    assert len(normalised.records) == len(records)
    assert tuple(record.source_line for record in normalised.records) == tuple(
        record.source_line for record in records
    )

    # The validation gate must not emit a partial or repaired canonical dataset.
    with pytest.raises(DataValidationError) as caught:
        validate_records(records, source_name=_SOURCE_NAME)
    assert caught.value.report == report
