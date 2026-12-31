"""Property 5: validation completely and accurately reports independent field failures.

For every fixed-width, structurally valid raw table, the Validation_Report must
contain exactly one issue for each independently invalid timestamp, empty
normalised series, or invalid value field, including fields using forbidden
numeric notation, and no field issue for a valid field. Every issue must contain
the source filename, stable code, human-readable message, physical Source_Line,
column, and offending raw value. Validation must collect issues across all rows,
and any non-empty report must prevent Canonical_Dataset and Frame_Dataset
creation.

**Validates: Requirements 2.3, 2.5, 2.7, 2.9, 4.1, 4.2, 4.4, 5.2, 5.3, 5.4**
"""

import csv
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.errors import IssueCode, ValidationReport
from datareels.preparation import (
    DataValidationError,
    read_csv_source,
    validate_observations,
    validate_source_result,
)

_SOURCE_NAME = "observations.csv"
_BASE_TIMESTAMP = datetime(2024, 1, 1, tzinfo=UTC)
_MIN_TIMESTAMP_OFFSET_SECONDS = 0
_MAX_TIMESTAMP_OFFSET_SECONDS = 10_000_000

_INVALID_TIMESTAMPS = (
    "",
    " ",
    "not-a-timestamp",
    "2024-13-40",
    "2024-01-01T25:00:00Z",
    "2024-01-01T00:00:00+99:00",
    "01/02/2024",
)
_EMPTY_SERIES = ("", " ", "   ", "\t", " \t ", "\v", "\f")
_FORBIDDEN_NUMERIC_NOTATION = (
    "1_000",
    "1_0.5",
    "1,5",
    "1.234,56",
    "1,000.0",
    "0x10",
    "0b101",
    "١.٢",
    "１２.５",
    "1 000",
)
_OTHER_INVALID_VALUES = (
    "",
    " ",
    "NaN",
    "nan",
    "inf",
    "+inf",
    "-Infinity",
    "1.2.3",
    "1e",
    "++1",
    "--1",
    "+ 1",
    ".",
    "-",
)

_SURROUNDING_WHITESPACE = st.sampled_from(("", " ", "\t", "  ", " \t "))
_SERIES_CORE = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters="_-.",
    ),
    min_size=1,
    max_size=12,
)
_VALID_SERIES = st.builds(
    lambda leading, core, trailing: f"{leading}{core}{trailing}",
    _SURROUNDING_WHITESPACE,
    _SERIES_CORE,
    _SURROUNDING_WHITESPACE,
)
_VALID_VALUE = st.builds(
    lambda leading, value, trailing: f"{leading}{value}{trailing}",
    _SURROUNDING_WHITESPACE,
    st.floats(allow_nan=False, allow_infinity=False, width=64).map(repr),
    _SURROUNDING_WHITESPACE,
)
_INVALID_TIMESTAMP_RAW = st.sampled_from(_INVALID_TIMESTAMPS)
_EMPTY_SERIES_RAW = st.sampled_from(_EMPTY_SERIES)
_INVALID_VALUE_RAW: SearchStrategy[str] = st.one_of(
    st.sampled_from(_FORBIDDEN_NUMERIC_NOTATION),
    st.sampled_from(_OTHER_INVALID_VALUES),
    _VALID_VALUE.map(lambda raw: f"{raw}_"),
    _VALID_VALUE.map(lambda raw: f"0x{raw}"),
)

type ExpectedIssue = tuple[str, int, str, IssueCode, str]


@dataclass(frozen=True, slots=True)
class GeneratedRow:
    timestamp_raw: str
    series_raw: str
    value_raw: str
    timestamp_invalid: bool
    series_empty: bool
    value_invalid: bool


@dataclass(frozen=True, slots=True)
class GeneratedTable:
    rows: tuple[GeneratedRow, ...]

    def expected_issues(self) -> tuple[ExpectedIssue, ...]:
        expected: list[ExpectedIssue] = []
        for source_line, row in enumerate(self.rows, start=2):
            if row.timestamp_invalid:
                expected.append(
                    (
                        _SOURCE_NAME,
                        source_line,
                        "timestamp",
                        IssueCode.INVALID_TIMESTAMP,
                        row.timestamp_raw,
                    )
                )
            if row.series_empty:
                expected.append(
                    (
                        _SOURCE_NAME,
                        source_line,
                        "series",
                        IssueCode.EMPTY_SERIES,
                        row.series_raw,
                    )
                )
            if row.value_invalid:
                expected.append(
                    (
                        _SOURCE_NAME,
                        source_line,
                        "value",
                        IssueCode.INVALID_VALUE,
                        row.value_raw,
                    )
                )
        return tuple(expected)


def _timestamp_text(offset_seconds: int) -> str:
    moment = _BASE_TIMESTAMP + timedelta(seconds=offset_seconds)
    return moment.isoformat().replace("+00:00", "Z")


@st.composite
def generated_tables(draw: DrawFn) -> GeneratedTable:
    """Generate structurally valid tables with independent field failures.

    Valid timestamps are distinct instants, so no generated table can produce a
    duplicate observation. Every row has a unique valid timestamp when its
    timestamp is valid; otherwise the timestamp-count check is skipped because
    an invalid timestamp is present. At least two rows carry an invalid field
    so every example exercises collection across rows.
    """

    row_count = draw(st.integers(min_value=2, max_value=8))
    timestamp_offsets = draw(
        st.lists(
            st.integers(
                min_value=_MIN_TIMESTAMP_OFFSET_SECONDS,
                max_value=_MAX_TIMESTAMP_OFFSET_SECONDS,
            ),
            min_size=row_count,
            max_size=row_count,
            unique=True,
        )
    )
    invalid_fields = [[draw(st.booleans()) for _ in range(3)] for _ in range(row_count)]

    rows_with_issues = {
        index for index, fields in enumerate(invalid_fields) if any(fields)
    }
    while len(rows_with_issues) < 2:
        candidates = [
            index for index in range(row_count) if index not in rows_with_issues
        ]
        row_index = draw(st.sampled_from(candidates))
        field_index = draw(st.integers(min_value=0, max_value=2))
        invalid_fields[row_index][field_index] = True
        rows_with_issues.add(row_index)

    rows: list[GeneratedRow] = []
    for index, (timestamp_invalid, series_empty, value_invalid) in enumerate(
        invalid_fields
    ):
        timestamp_raw = (
            draw(_INVALID_TIMESTAMP_RAW)
            if timestamp_invalid
            else _timestamp_text(timestamp_offsets[index])
        )
        series_raw = draw(_EMPTY_SERIES_RAW) if series_empty else draw(_VALID_SERIES)
        value_raw = draw(_INVALID_VALUE_RAW) if value_invalid else draw(_VALID_VALUE)
        rows.append(
            GeneratedRow(
                timestamp_raw=timestamp_raw,
                series_raw=series_raw,
                value_raw=value_raw,
                timestamp_invalid=timestamp_invalid,
                series_empty=series_empty,
                value_invalid=value_invalid,
            )
        )

    return GeneratedTable(rows=tuple(rows))


def _write_csv(path: Path, rows: tuple[GeneratedRow, ...]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("timestamp", "series", "value"))
        for row in rows:
            writer.writerow((row.timestamp_raw, row.series_raw, row.value_raw))


@settings(max_examples=100, deadline=None)
@given(table=generated_tables())
def test_validation_reports_each_independent_invalid_field_exactly_once(
    table: GeneratedTable,
) -> None:
    expected = table.expected_issues()
    assert expected

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "observations.csv"
        _write_csv(path, table.rows)

        read_result = read_csv_source(path, source_name=_SOURCE_NAME)
        assert read_result.report == ValidationReport()
        assert [record.source_line for record in read_result.records] == list(
            range(2, len(table.rows) + 2)
        )

        report = validate_observations(
            read_result.records,
            source_name=_SOURCE_NAME,
            prior_report=read_result.report,
        )

        actual: list[ExpectedIssue] = []
        for issue in report:
            assert issue.line is not None
            assert issue.column is not None
            assert issue.value is not None
            assert issue.message.strip()
            actual.append(
                (
                    issue.file,
                    issue.line,
                    issue.column,
                    issue.code,
                    issue.value,
                )
            )

        assert len(actual) == len(expected)
        assert set(actual) == set(expected)
        assert {issue.code for issue in report} <= {
            IssueCode.INVALID_TIMESTAMP,
            IssueCode.EMPTY_SERIES,
            IssueCode.INVALID_VALUE,
        }
        assert len({issue.line for issue in report}) >= 2

        with pytest.raises(DataValidationError) as caught:
            validate_source_result(read_result)

        assert caught.value.report == report
