import math
from pathlib import Path

import pandas as pd  # type: ignore[import-untyped]
import pytest

from datareels.errors import IssueCode, ValidationIssue, ValidationReport
from datareels.preparation import (
    DataValidationError,
    NormalisedSourceRecord,
    RawSourceRecord,
    ValidatedObservations,
    build_canonical_dataset,
    normalise_record,
    normalise_records,
    normalise_series,
    normalise_timestamp,
    normalise_value,
    read_csv_source,
    require_valid,
    validate_normalised_observations,
    validate_observations,
    validate_records,
    validate_source,
    validate_source_result,
)


def write_source(
    tmp_path: Path,
    content: str | bytes,
    *,
    name: str = "source.csv",
) -> Path:
    path = tmp_path / name
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8", newline="")
    return path


def make_raw_record(
    source_line: int,
    timestamp_raw: str,
    series_raw: str,
    value_raw: str,
    *,
    source_name: str = "source.csv",
) -> RawSourceRecord:
    return RawSourceRecord(
        source_name=source_name,
        source_line=source_line,
        timestamp_raw=timestamp_raw,
        series_raw=series_raw,
        value_raw=value_raw,
    )


def make_normalised_record(
    source_line: int,
    timestamp: pd.Timestamp | None,
    series: str | None,
    value: float | None,
    *,
    source_name: str = "source.csv",
) -> NormalisedSourceRecord:
    return NormalisedSourceRecord(
        source_name=source_name,
        source_line=source_line,
        timestamp=timestamp,
        series=series,
        value=value,
    )


def test_read_csv_source_reads_required_columns_and_ignores_additional_columns(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value,note,ignored\n"
        "2024-01-01T00:00:00Z, Alpha ,1,first,10\n"
        "2024-01-02,Beta,-2.5,second,20\n",
    )

    result = read_csv_source(path)

    assert result.report == ValidationReport()
    assert result.source_name == str(path)
    assert [
        (
            record.source_line,
            record.timestamp_raw,
            record.series_raw,
            record.value_raw,
        )
        for record in result.records
    ] == [
        (2, "2024-01-01T00:00:00Z", " Alpha ", "1"),
        (3, "2024-01-02", "Beta", "-2.5"),
    ]


def test_additional_columns_and_required_column_order_do_not_change_dataset(
    tmp_path: Path,
) -> None:
    base_path = write_source(
        tmp_path,
        "timestamp,series,value\n2024-01-01,A,1\n2024-01-02,B,2\n2024-01-03,A,-3\n",
        name="base.csv",
    )
    extended_path = write_source(
        tmp_path,
        "note,series,timestamp,value,extra\n"
        "first,B,2024-01-02,2,100\n"
        "second,A,2024-01-03,-3,200\n"
        "third,A,2024-01-01,1,300\n",
        name="extended.csv",
    )

    pd.testing.assert_frame_equal(
        validate_source(base_path),
        validate_source(extended_path),
    )


@pytest.mark.parametrize(
    "missing_column",
    ["timestamp", "series", "value"],
)
def test_missing_required_column_is_structural_and_stops_row_validation(
    tmp_path: Path,
    missing_column: str,
) -> None:
    remaining_columns = [
        column
        for column in ("timestamp", "series", "value")
        if column != missing_column
    ]
    path = write_source(
        tmp_path,
        ",".join(remaining_columns) + "\n" + ",".join(["bad"] * 3) + "\n",
    )

    result = read_csv_source(path)

    assert result.records == ()
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.MISSING_COLUMN
    assert issue.line == 1
    assert issue.column == missing_column

    with pytest.raises(DataValidationError) as caught:
        validate_source(path)
    assert caught.value.report == result.report


def test_missing_and_duplicate_required_columns_are_all_reported(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,timestamp,series,series,extra\n2024-01-01,2024-01-01,A,A,x\n",
    )

    result = read_csv_source(path)

    assert result.records == ()
    assert {(issue.column, issue.code) for issue in result.report} == {
        ("value", IssueCode.MISSING_COLUMN),
        ("timestamp", IssueCode.DUPLICATE_COLUMN),
        ("series", IssueCode.DUPLICATE_COLUMN),
    }
    assert len(result.report) == 3
    assert all(issue.line == 1 for issue in result.report)


@pytest.mark.parametrize("content", [b"", b"\n", b"\r\n\n"])
def test_empty_or_blank_only_source_is_file_empty(
    tmp_path: Path,
    content: bytes,
) -> None:
    path = write_source(tmp_path, content)

    result = read_csv_source(path)

    assert result.records == ()
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.FILE_EMPTY
    assert issue.file == str(path)
    assert issue.line is None


def test_unreadable_source_reports_file_level_failure(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.csv"

    result = read_csv_source(missing_path, source_name="alias.csv")

    assert result.records == ()
    assert result.source_name == "alias.csv"
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.FILE_UNREADABLE
    assert issue.file == "alias.csv"
    assert issue.line is None
    assert "could not read source CSV" in issue.message


def test_invalid_utf8_reports_decode_failure(tmp_path: Path) -> None:
    path = write_source(
        tmp_path,
        b"timestamp,series,value\n2024-01-01,A,\xff\n",
    )

    result = read_csv_source(path)

    assert result.records == ()
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.FILE_DECODE_ERROR
    assert issue.file == str(path)
    assert issue.line is None
    assert "not valid UTF-8" in issue.message


def test_utf8_bom_is_accepted_and_removed_from_first_column(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        b"\xef\xbb\xbf" + "timestamp,series,value\n2024-01-01,caf\u00e9,1\n".encode(),
    )

    result = read_csv_source(path)

    assert result.report == ValidationReport()
    assert len(result.records) == 1
    assert result.records[0].timestamp_raw == "2024-01-01"
    assert result.records[0].series_raw == "caf\u00e9"


@pytest.mark.parametrize(
    "content",
    [
        'timestamp,series,value\n2024-01-01,"A"x,1\n',
        'timestamp,series,value\n"2024-01-01,A,1\n',
    ],
)
def test_strict_csv_parsing_rejects_malformed_quotes(
    tmp_path: Path,
    content: str,
) -> None:
    path = write_source(tmp_path, content)

    result = read_csv_source(path)

    assert result.records == ()
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.CSV_PARSE_ERROR
    assert issue.file == str(path)
    assert issue.line is None


def test_blank_records_are_skipped_without_losing_physical_source_lines(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        b"timestamp,series,value\n\n2024-01-01,A,1\n\r\n2024-01-02,A,2\n",
    )

    result = read_csv_source(path)

    assert result.report == ValidationReport()
    assert [record.source_line for record in result.records] == [3, 5]


def test_whitespace_only_record_is_not_a_blank_record(tmp_path: Path) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value\n   \n2024-01-01,A,1\n",
    )

    result = read_csv_source(path)

    assert len(result.records) == 1
    assert len(result.report) == 1
    issue = result.report.issues[0]
    assert issue.code is IssueCode.INVALID_ROW_WIDTH
    assert issue.line == 2
    assert "expected 3 fields, found 1 fields" in issue.message


def test_multiline_records_keep_their_physical_starting_line(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value,note\n"
        '2024-01-01,A,1,"first\nsecond"\n'
        "\n"
        "2024-01-02,A,2,last\n",
    )

    result = read_csv_source(path)

    assert result.report == ValidationReport()
    assert [record.source_line for record in result.records] == [2, 5]
    assert [record.value_raw for record in result.records] == ["1", "2"]


def test_row_width_issues_preserve_valid_records_and_source_lines(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value\n"
        "2024-01-01,A,1\n"
        "2024-01-02,A\n"
        "not-a-time,A,3,extra\n"
        "2024-01-01,B,2\n",
    )

    result = read_csv_source(path)

    assert [record.source_line for record in result.records] == [2, 5]
    assert [issue.line for issue in result.report] == [3, 4]
    assert all(issue.code is IssueCode.INVALID_ROW_WIDTH for issue in result.report)
    assert "expected 3 fields, found 2 fields" in result.report.issues[0].message
    assert "expected 3 fields, found 4 fields" in result.report.issues[1].message

    report = validate_observations(result.records, prior_report=result.report)
    assert {issue.code for issue in report} == {IssueCode.INVALID_ROW_WIDTH}
    assert IssueCode.INSUFFICIENT_TIMESTAMPS not in {issue.code for issue in report}


def test_source_name_override_is_used_for_records_and_issues(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value\n2024-01-01,A,1\nshort\n",
    )

    result = read_csv_source(path, source_name="alias.csv")

    assert result.source_name == "alias.csv"
    assert result.records[0].source_name == "alias.csv"
    assert result.report.issues[0].file == "alias.csv"


def test_validate_source_result_does_not_reread_source(tmp_path: Path) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value\n2024-01-02,B,2\n2024-01-01,A,1\n",
    )
    result = read_csv_source(path)
    assert result.report == ValidationReport()
    path.unlink()

    dataset = validate_source_result(result)

    assert dataset["series"].tolist() == ["A", "B"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2024-01-02", pd.Timestamp("2024-01-02 00:00:00", tz="UTC")),
        (
            "2024-01-02 03:04:05",
            pd.Timestamp("2024-01-02 03:04:05", tz="UTC"),
        ),
        (
            "2024-01-02T03:04:05+02:30",
            pd.Timestamp("2024-01-02 00:34:05", tz="UTC"),
        ),
        (
            "2023-12-31T19:04:05-05:00",
            pd.Timestamp("2024-01-01 00:04:05", tz="UTC"),
        ),
        (
            "2024-01-02T03:04:05.123456789Z",
            pd.Timestamp("2024-01-02 03:04:05.123456789", tz="UTC"),
        ),
    ],
)
def test_normalise_timestamp_preserves_instant_and_uses_utc(
    raw: str,
    expected: pd.Timestamp,
) -> None:
    normalised = normalise_timestamp(raw)

    assert normalised is not None
    assert normalised == expected
    assert str(normalised.tz) == "UTC"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not-a-date",
        "01/02/2024",
        "2024-02-30",
        "2024-01-01T25:00:00Z",
        "2024-01-01T00:00:00+25:00",
        "1600-01-01",
        "2262-04-12",
        "2300-01-01",
    ],
)
def test_normalise_timestamp_rejects_invalid_or_out_of_range_values(
    raw: str,
) -> None:
    assert normalise_timestamp(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "1677-09-21T00:12:43.145224193Z",
            pd.Timestamp.min.tz_localize("UTC"),
        ),
        (
            "2262-04-11T23:47:16.854775807Z",
            pd.Timestamp.max.tz_localize("UTC"),
        ),
    ],
)
def test_normalise_timestamp_accepts_supported_nanosecond_bounds(
    raw: str,
    expected: pd.Timestamp,
) -> None:
    assert normalise_timestamp(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Alpha", "Alpha"),
        ("  Alpha  ", "Alpha"),
        ("\tA l p h a\n", "A l p h a"),
        ("  aLPHA beta  ", "aLPHA beta"),
        ("", ""),
        (" \t\n ", ""),
    ],
)
def test_normalise_series_trims_only_surrounding_whitespace(
    raw: str,
    expected: str,
) -> None:
    assert normalise_series(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", 0.0),
        ("+12", 12.0),
        ("-12.5", -12.5),
        ("  +12.5\t", 12.5),
        (".5", 0.5),
        ("1.", 1.0),
        ("007", 7.0),
        ("1.25e2", 125.0),
        ("-2E-3", -0.002),
        ("1e-400", 0.0),
        ("1.7976931348623157e308", float.fromhex("0x1.fffffffffffffp+1023")),
    ],
)
def test_normalise_value_accepts_finite_ascii_decimal_notation(
    raw: str,
    expected: float,
) -> None:
    normalised = normalise_value(raw)

    assert normalised is not None
    assert normalised == expected
    assert math.isfinite(normalised)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "NaN",
        "nan",
        "inf",
        "+Infinity",
        "-inf",
        "1_000",
        "1,000",
        "1 000",
        "0x10",
        "1.2.3",
        "1,5",
        "1.234,56",
        "1e309",
        "-1e309",
        "\u0661.\u0662",
        "1\n2",
        "1_0.5",
    ],
)
def test_normalise_value_rejects_blank_non_numeric_non_finite_or_non_decimal_values(
    raw: str,
) -> None:
    assert normalise_value(raw) is None


def test_normalise_record_reports_each_invalid_field_with_source_details() -> None:
    record = make_raw_record(
        7,
        "not-a-date",
        "   ",
        "1_000",
        source_name="input.csv",
    )

    normalised, issues = normalise_record(record)

    assert normalised == NormalisedSourceRecord(
        source_name="input.csv",
        source_line=7,
        timestamp=None,
        series=None,
        value=None,
    )
    assert len(issues) == 3
    issues_by_column = {issue.column: issue for issue in issues}
    assert set(issues_by_column) == {"timestamp", "series", "value"}
    for column, code, raw_value in (
        ("timestamp", IssueCode.INVALID_TIMESTAMP, "not-a-date"),
        ("series", IssueCode.EMPTY_SERIES, "   "),
        ("value", IssueCode.INVALID_VALUE, "1_000"),
    ):
        issue = issues_by_column[column]
        assert (issue.file, issue.line, issue.code, issue.value) == (
            "input.csv",
            7,
            code,
            raw_value,
        )
        assert issue.message


def test_normalise_records_preserves_valid_fields_and_collects_all_row_issues() -> None:
    expected_timestamp = pd.Timestamp("2024-01-03", tz="UTC")
    records = (
        make_raw_record(2, "2024-01-01", "A", "1"),
        make_raw_record(3, "bad", " B ", "2.5"),
        make_raw_record(4, "2024-01-03", "   ", "2_000"),
    )

    result = normalise_records(records)

    assert len(result.records) == 3
    assert result.records[0].timestamp == pd.Timestamp("2024-01-01", tz="UTC")
    assert result.records[1].timestamp is None
    assert result.records[1].series == "B"
    assert result.records[1].value == 2.5
    assert result.records[2].timestamp == expected_timestamp
    assert result.records[2].series is None
    assert result.records[2].value is None
    assert {
        (issue.line, issue.column, issue.code, issue.value) for issue in result.report
    } == {
        (3, "timestamp", IssueCode.INVALID_TIMESTAMP, "bad"),
        (4, "series", IssueCode.EMPTY_SERIES, "   "),
        (4, "value", IssueCode.INVALID_VALUE, "2_000"),
    }


def test_duplicate_detection_covers_valid_keys_despite_unrelated_errors() -> None:
    records = (
        make_raw_record(2, "2024-01-01T00:00:00Z", " A ", "not-a-number"),
        make_raw_record(3, "2024-01-01T01:00:00+01:00", "A", "2"),
        make_raw_record(4, "2024-01-02T00:00:00Z", "A", "3"),
        make_raw_record(5, "2024-01-01T00:00:00Z", "A", "4"),
        make_raw_record(6, "not-a-time", "A", "5"),
        make_raw_record(7, "2024-01-03T00:00:00Z", "   ", "6"),
        make_raw_record(8, "2024-01-01T00:00:00Z", "B", "bad"),
        make_raw_record(9, "2024-01-01T00:00:00Z", " B ", "7"),
        make_raw_record(10, "2024-01-01T00:00:00Z", "a", "8"),
    )

    report = validate_observations(records)

    assert [
        issue.line for issue in report if issue.code is IssueCode.DUPLICATE_OBSERVATION
    ] == [2, 3, 5, 8, 9]
    assert [
        issue.line for issue in report if issue.code is IssueCode.INVALID_VALUE
    ] == [2, 8]
    assert [
        issue.line for issue in report if issue.code is IssueCode.INVALID_TIMESTAMP
    ] == [6]
    assert [issue.line for issue in report if issue.code is IssueCode.EMPTY_SERIES] == [
        7
    ]
    assert IssueCode.INSUFFICIENT_TIMESTAMPS not in {issue.code for issue in report}


@pytest.mark.parametrize(
    "records",
    [
        (
            make_raw_record(2, "bad", "A", "1"),
            make_raw_record(3, "bad", "A", "2"),
        ),
        (
            make_raw_record(2, "2024-01-01", "   ", "1"),
            make_raw_record(3, "2024-01-01", "\t", "2"),
        ),
    ],
)
def test_rows_with_invalid_keys_are_not_speculatively_grouped(
    records: tuple[RawSourceRecord, ...],
) -> None:
    report = validate_observations(records)

    assert IssueCode.DUPLICATE_OBSERVATION not in {issue.code for issue in report}


def test_duplicate_detection_preserves_series_case() -> None:
    records = (
        make_raw_record(2, "2024-01-01", "A", "1"),
        make_raw_record(3, "2024-01-02", "a", "2"),
    )

    report = validate_observations(records)

    assert report == ValidationReport()


def test_timestamp_count_requires_two_distinct_timestamps_across_series(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value\n2024-01-01,A,1\n2024-01-01,B,2\n",
    )

    with pytest.raises(DataValidationError) as caught:
        validate_source(path)

    assert len(caught.value.report) == 1
    issue = caught.value.report.issues[0]
    assert issue.code is IssueCode.INSUFFICIENT_TIMESTAMPS
    assert issue.file == str(path)
    assert issue.line is None
    assert "at least two distinct timestamps" in issue.message


def test_header_only_source_has_insufficient_timestamps(
    tmp_path: Path,
) -> None:
    path = write_source(tmp_path, "timestamp,series,value\n")

    with pytest.raises(DataValidationError) as caught:
        validate_source(path)

    assert len(caught.value.report) == 1
    assert caught.value.report.issues[0].code is IssueCode.INSUFFICIENT_TIMESTAMPS


def test_timestamp_count_runs_when_other_fields_are_invalid() -> None:
    records = (
        make_raw_record(2, "2024-01-01", "A", "bad"),
        make_raw_record(3, "2024-01-01", "B", "2"),
    )

    report = validate_observations(records)

    assert {issue.code for issue in report} == {
        IssueCode.INVALID_VALUE,
        IssueCode.INSUFFICIENT_TIMESTAMPS,
    }


def test_timestamp_count_is_skipped_when_any_timestamp_is_invalid() -> None:
    records = (
        make_raw_record(2, "bad", "A", "1"),
        make_raw_record(3, "2024-01-02", "A", "2"),
    )

    report = validate_observations(records)

    assert len(report) == 1
    assert report.issues[0].code is IssueCode.INVALID_TIMESTAMP


def test_duplicate_and_timestamp_count_issues_are_both_reported() -> None:
    records = (
        make_raw_record(2, "2024-01-01", "A", "1"),
        make_raw_record(3, "2024-01-01", "A", "2"),
    )

    report = validate_observations(records)

    assert [
        issue.line for issue in report if issue.code is IssueCode.DUPLICATE_OBSERVATION
    ] == [2, 3]
    assert sum(issue.code is IssueCode.INSUFFICIENT_TIMESTAMPS for issue in report) == 1


def test_canonical_dataset_is_sorted_and_has_required_schema(
    tmp_path: Path,
) -> None:
    path = write_source(
        tmp_path,
        "timestamp,series,value,note\n"
        "2024-01-02T00:00:00Z, beta ,2,x\n"
        "2024-01-01T01:00:00+01:00,b,3,x\n"
        "2024-01-02T00:00:00Z,Alpha,-1,x\n"
        "2024-01-01T00:00:00Z,Alpha,0,x\n"
        "2023-12-31T23:30:00-01:00,alpha,4,x\n",
    )

    dataset = validate_source(path)

    assert list(dataset.columns) == ["timestamp", "series", "value"]
    assert str(dataset["timestamp"].dtype) == "datetime64[ns, UTC]"
    assert str(dataset["value"].dtype) == "float64"
    assert dataset.index.tolist() == list(range(5))
    assert dataset["timestamp"].tolist() == [
        pd.Timestamp("2024-01-01T00:00:00Z"),
        pd.Timestamp("2024-01-01T00:00:00Z"),
        pd.Timestamp("2024-01-01T00:30:00Z"),
        pd.Timestamp("2024-01-02T00:00:00Z"),
        pd.Timestamp("2024-01-02T00:00:00Z"),
    ]
    assert dataset["series"].tolist() == ["Alpha", "b", "alpha", "Alpha", "beta"]
    assert dataset["value"].tolist() == [0.0, 3.0, 4.0, -1.0, 2.0]
    assert not dataset.duplicated(["timestamp", "series"]).any()


def test_canonicalisation_is_permutation_invariant(tmp_path: Path) -> None:
    first_path = write_source(
        tmp_path,
        "timestamp,series,value\n2024-01-01,A,1\n2024-01-02,B,2\n2024-01-03,A,-3\n",
        name="first.csv",
    )
    second_path = write_source(
        tmp_path,
        "extra,value,series,timestamp\n"
        "x,2,B,2024-01-02\n"
        "y,-3,A,2024-01-03\n"
        "z,1,A,2024-01-01\n",
        name="second.csv",
    )

    pd.testing.assert_frame_equal(
        validate_source(first_path),
        validate_source(second_path),
    )


@pytest.mark.parametrize(
    ("timestamp", "series", "value"),
    [
        (None, "A", 1.0),
        (pd.Timestamp("2024-01-01", tz="UTC"), None, 1.0),
        (pd.Timestamp("2024-01-01", tz="UTC"), "A", None),
    ],
)
def test_build_canonical_dataset_rejects_incomplete_fields(
    timestamp: pd.Timestamp | None,
    series: str | None,
    value: float | None,
) -> None:
    observations = ValidatedObservations(
        records=(make_normalised_record(2, timestamp, series, value),),
    )

    with pytest.raises(ValueError, match="incomplete fields"):
        build_canonical_dataset(observations)


def test_build_canonical_dataset_rejects_empty_series() -> None:
    observations = ValidatedObservations(
        records=(
            make_normalised_record(
                2,
                pd.Timestamp("2024-01-01", tz="UTC"),
                "",
                1.0,
            ),
        ),
    )

    with pytest.raises(ValueError, match="empty series"):
        build_canonical_dataset(observations)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_build_canonical_dataset_rejects_non_finite_values(value: float) -> None:
    observations = ValidatedObservations(
        records=(
            make_normalised_record(
                2,
                pd.Timestamp("2024-01-01", tz="UTC"),
                "A",
                value,
            ),
        ),
    )

    with pytest.raises(ValueError, match="non-finite value"):
        build_canonical_dataset(observations)


def test_build_canonical_dataset_rejects_duplicate_pairs() -> None:
    timestamp = pd.Timestamp("2024-01-01", tz="UTC")
    observations = ValidatedObservations(
        records=(
            make_normalised_record(2, timestamp, "A", 1.0),
            make_normalised_record(3, timestamp, "A", 2.0),
        ),
    )

    with pytest.raises(ValueError, match="duplicate timestamp and series"):
        build_canonical_dataset(observations)


def test_build_canonical_dataset_rejects_naive_timestamps() -> None:
    observations = ValidatedObservations(
        records=(
            make_normalised_record(
                2,
                pd.Timestamp("2024-01-01"),
                "A",
                1.0,
            ),
        ),
    )

    with pytest.raises(ValueError, match="naive timestamp"):
        build_canonical_dataset(observations)


def test_build_canonical_dataset_supports_an_empty_validated_token() -> None:
    dataset = build_canonical_dataset(ValidatedObservations())

    assert list(dataset.columns) == ["timestamp", "series", "value"]
    assert str(dataset["timestamp"].dtype) == "datetime64[ns, UTC]"
    assert str(dataset["value"].dtype) == "float64"
    assert dataset.empty


def test_validate_records_raises_complete_report_without_partial_dataset() -> None:
    records = (
        make_raw_record(2, "2024-01-01", "A", "1"),
        make_raw_record(3, "2024-01-02", "A", "bad"),
        make_raw_record(4, "bad", "A", "3"),
    )

    with pytest.raises(DataValidationError) as caught:
        validate_records(records, source_name="source.csv")

    assert str(caught.value) == "source validation failed with 2 issues"
    assert {
        (issue.line, issue.column, issue.code, issue.value)
        for issue in caught.value.report
    } == {
        (3, "value", IssueCode.INVALID_VALUE, "bad"),
        (4, "timestamp", IssueCode.INVALID_TIMESTAMP, "bad"),
    }


def test_require_valid_allows_empty_report_and_rejects_any_issue() -> None:
    require_valid(ValidationReport())

    issue = ValidationIssue(
        file="source.csv",
        code=IssueCode.INVALID_VALUE,
        message="invalid value",
    )
    with pytest.raises(DataValidationError) as caught:
        require_valid(ValidationReport((issue,)))

    assert caught.value.report.issues == (issue,)


def test_validate_normalised_observations_exposes_dataset_issues() -> None:
    timestamp = pd.Timestamp("2024-01-01", tz="UTC")
    records = (
        make_normalised_record(2, timestamp, "A", 1.0),
        make_normalised_record(3, timestamp, "B", 2.0),
    )

    report = validate_normalised_observations(records, source_name="alias.csv")

    assert len(report) == 1
    issue = report.issues[0]
    assert issue.code is IssueCode.INSUFFICIENT_TIMESTAMPS
    assert issue.file == "alias.csv"
    assert issue.line is None
