import csv
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy

from datareels.errors import (
    IssueCode,
    ValidationIssue,
    ValidationReport,
    format_console_issue,
    format_console_report,
    write_console_report,
    write_error_report,
)

SOURCE_CONTENT = "timestamp,series,value\n2025-01-01T00:00:00Z,Alpha,1\n"


def make_issue(
    *,
    file: str = "observations.csv",
    line: int | None = 2,
    column: str | None = "value",
    code: IssueCode = IssueCode.INVALID_VALUE,
    message: str = "Value must be a finite number.",
    value: str | None = "NaN",
) -> ValidationIssue:
    return ValidationIssue(
        file=file,
        line=line,
        column=column,
        code=code,
        message=message,
        value=value,
    )


def read_csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


def write_source(tmp_path: Path) -> Path:
    source = tmp_path / "observations.csv"
    source.write_text(SOURCE_CONTENT, encoding="utf-8")
    return source


def test_console_report_writes_all_issue_fields_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    issue = ValidationIssue(
        file="data/input.csv",
        line=12,
        column="timestamp",
        code=IssueCode.INVALID_TIMESTAMP,
        message="Timestamp is not valid ISO 8601.",
        value="yesterday",
    )

    write_console_report(ValidationReport((issue,)))

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "data/input.csv:12:timestamp: invalid_timestamp: "
        "Timestamp is not valid ISO 8601. (value: 'yesterday')\n"
        "1 validation issue detected.\n"
    )


def test_console_report_writes_every_issue_and_plural_summary() -> None:
    report = ValidationReport(
        (
            make_issue(line=2, message="First invalid value."),
            make_issue(line=3, message="Second invalid value."),
        )
    )

    assert format_console_report(report).splitlines() == [
        "observations.csv:2:value: invalid_value: First invalid value. (value: 'NaN')",
        "observations.csv:3:value: invalid_value: Second invalid value. (value: 'NaN')",
        "2 validation issues detected.",
    ]


def test_console_issue_omits_unavailable_location_and_value() -> None:
    issue = ValidationIssue(
        file="observations.csv",
        code=IssueCode.FILE_EMPTY,
        message="Input file is empty.",
    )

    assert (
        format_console_issue(issue)
        == "observations.csv: file_empty: Input file is empty."
    )


def test_error_report_writes_exact_header_and_all_issue_fields(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "error-report.csv"
    issue = ValidationIssue(
        file="data/input.csv",
        line=12,
        column="timestamp",
        code=IssueCode.INVALID_TIMESTAMP,
        message="Timestamp is not valid ISO 8601.",
        value="yesterday",
    )

    failure = write_error_report(ValidationReport((issue,)), destination)

    assert failure is None
    assert read_csv_rows(destination) == [
        ["file", "line", "column", "code", "message", "value"],
        [
            "data/input.csv",
            "12",
            "timestamp",
            "invalid_timestamp",
            "Timestamp is not valid ISO 8601.",
            "yesterday",
        ],
    ]


def test_error_report_leaves_unavailable_optional_fields_empty(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "error-report.csv"
    issue = ValidationIssue(
        file="observations.csv",
        code=IssueCode.FILE_EMPTY,
        message="Input file is empty.",
    )

    failure = write_error_report(ValidationReport((issue,)), destination)

    assert failure is None
    assert read_csv_rows(destination) == [
        ["file", "line", "column", "code", "message", "value"],
        ["observations.csv", "", "", "file_empty", "Input file is empty.", ""],
    ]


def test_error_report_round_trips_csv_special_characters(tmp_path: Path) -> None:
    destination = tmp_path / "error-report.csv"
    issue = ValidationIssue(
        file="observations.csv",
        line=5,
        column="value",
        code=IssueCode.INVALID_VALUE,
        message='Value must be finite, not "NaN".\nCheck the source.',
        value='1,000\n"approx"',
    )

    failure = write_error_report(ValidationReport((issue,)), destination)

    assert failure is None
    assert read_csv_rows(destination) == [
        ["file", "line", "column", "code", "message", "value"],
        [
            "observations.csv",
            "5",
            "value",
            "invalid_value",
            'Value must be finite, not "NaN".\nCheck the source.',
            '1,000\n"approx"',
        ],
    ]


def test_error_report_writes_alongside_source_without_changing_it(
    tmp_path: Path,
) -> None:
    source = write_source(tmp_path)
    destination = tmp_path / "error-report.csv"

    failure = write_error_report(
        ValidationReport((make_issue(),)),
        destination,
        source_path=source,
    )

    assert failure is None
    assert source.read_text(encoding="utf-8") == SOURCE_CONTENT
    assert read_csv_rows(destination)[1][0] == "observations.csv"


def test_error_report_rejects_resolved_source_path_without_modifying_source(
    tmp_path: Path,
) -> None:
    source = write_source(tmp_path)
    nested = tmp_path / "nested"
    nested.mkdir()
    destination = nested / ".." / "observations.csv"
    original_issues = (make_issue(),)
    report = ValidationReport(original_issues)

    failure = write_error_report(report, destination, source_path=source)

    assert failure is not None
    assert failure.code is IssueCode.ERROR_REPORT_WRITE_FAILED
    assert failure.file == str(destination)
    assert failure.message == (
        "could not write error report: destination identifies the source CSV"
    )
    assert source.read_text(encoding="utf-8") == SOURCE_CONTENT
    assert report.issues == original_issues


@pytest.mark.parametrize("link_type", ["hard link", "symbolic link"])
def test_error_report_rejects_same_file_links_without_modifying_source(
    tmp_path: Path,
    link_type: str,
) -> None:
    source = write_source(tmp_path)
    destination = tmp_path / f"{link_type.replace(' ', '-')}.csv"
    if link_type == "hard link":
        destination.hardlink_to(source)
    else:
        destination.symlink_to(source)
    original_issues = (make_issue(),)
    report = ValidationReport(original_issues)

    failure = write_error_report(report, destination, source_path=source)

    assert failure is not None
    assert failure.code is IssueCode.ERROR_REPORT_WRITE_FAILED
    assert failure.message == (
        "could not write error report: destination identifies the source CSV"
    )
    assert source.read_text(encoding="utf-8") == SOURCE_CONTENT
    assert report.issues == original_issues


def test_error_report_write_failure_is_separate_from_source_report(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "missing" / "error-report.csv"
    original_issues = (make_issue(),)
    report = ValidationReport(original_issues)

    failure = write_error_report(report, destination)

    assert failure is not None
    assert failure.code is IssueCode.ERROR_REPORT_WRITE_FAILED
    assert failure.file == str(destination)
    assert failure.line is None
    assert failure.column is None
    assert failure.value is None
    assert failure.message.startswith("could not write error report: ")
    assert not destination.exists()
    assert report.issues == original_issues


def report_text() -> SearchStrategy[str]:
    """Generate text with frequent CSV delimiters and control characters."""

    return st.text(
        alphabet=st.one_of(
            st.characters(codec="utf-8"),
            st.sampled_from([",", '"', "\n", "\r", "\t"]),
        ),
        max_size=24,
    )


def optional_report_text() -> SearchStrategy[str | None]:
    return st.one_of(st.none(), report_text())


def validation_issues() -> SearchStrategy[ValidationIssue]:
    return st.builds(
        ValidationIssue,
        file=report_text(),
        line=st.one_of(st.none(), st.integers(min_value=1, max_value=1_000_000)),
        column=optional_report_text(),
        code=st.sampled_from(list(IssueCode)),
        message=report_text(),
        value=optional_report_text(),
    )


def validation_reports() -> SearchStrategy[ValidationReport]:
    return st.lists(validation_issues(), max_size=20).map(
        lambda issues: ValidationReport(tuple(issues))
    )


@settings(max_examples=100, deadline=None)
@given(report=validation_reports())
def test_error_report_round_trips_generated_reports(
    report: ValidationReport,
) -> None:
    """Property 9: CSV error reporting round-trips the complete report.

    **Validates: Requirements 6.2, 6.3, 6.4, 6.5**
    """

    with tempfile.TemporaryDirectory() as directory:
        destination = Path(directory) / "error-report.csv"

        failure = write_error_report(report, destination)

        assert failure is None
        assert read_csv_rows(destination) == [
            ["file", "line", "column", "code", "message", "value"],
            *[
                [
                    issue.file,
                    "" if issue.line is None else str(issue.line),
                    "" if issue.column is None else issue.column,
                    issue.code.value,
                    issue.message,
                    "" if issue.value is None else issue.value,
                ]
                for issue in report
            ],
        ]
