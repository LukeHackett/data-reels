"""Immutable validation issues and ordered validation reports.

This module is intentionally limited to the standard library so validation
results can be shared by the preparation, reporting, CLI, and future adapter
layers without introducing rendering or cloud dependencies.
"""

import csv
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from pathlib import Path
from typing import Final

ERROR_REPORT_COLUMNS: Final[tuple[str, ...]] = (
    "file",
    "line",
    "column",
    "code",
    "message",
    "value",
)


class IssueCode(StrEnum):
    """Stable machine-readable codes for validation and output diagnostics."""

    FILE_EMPTY = "file_empty"
    FILE_UNREADABLE = "file_unreadable"
    FILE_DECODE_ERROR = "file_decode_error"
    CSV_PARSE_ERROR = "csv_parse_error"
    MISSING_COLUMN = "missing_column"
    DUPLICATE_COLUMN = "duplicate_column"
    INVALID_TIMESTAMP = "invalid_timestamp"
    EMPTY_SERIES = "empty_series"
    INVALID_VALUE = "invalid_value"
    INVALID_ROW_WIDTH = "invalid_row_width"
    DUPLICATE_OBSERVATION = "duplicate_observation"
    INSUFFICIENT_TIMESTAMPS = "insufficient_timestamps"
    ERROR_REPORT_WRITE_FAILED = "error_report_write_failed"


class _IssuePhase(IntEnum):
    STRUCTURAL = 0
    ROW = 1
    DATASET = 2
    OUTPUT = 3


_ISSUE_PHASES: Final[dict[IssueCode, _IssuePhase]] = {
    IssueCode.FILE_EMPTY: _IssuePhase.STRUCTURAL,
    IssueCode.FILE_UNREADABLE: _IssuePhase.STRUCTURAL,
    IssueCode.FILE_DECODE_ERROR: _IssuePhase.STRUCTURAL,
    IssueCode.CSV_PARSE_ERROR: _IssuePhase.STRUCTURAL,
    IssueCode.MISSING_COLUMN: _IssuePhase.STRUCTURAL,
    IssueCode.DUPLICATE_COLUMN: _IssuePhase.STRUCTURAL,
    IssueCode.INVALID_TIMESTAMP: _IssuePhase.ROW,
    IssueCode.EMPTY_SERIES: _IssuePhase.ROW,
    IssueCode.INVALID_VALUE: _IssuePhase.ROW,
    IssueCode.INVALID_ROW_WIDTH: _IssuePhase.ROW,
    IssueCode.DUPLICATE_OBSERVATION: _IssuePhase.DATASET,
    IssueCode.INSUFFICIENT_TIMESTAMPS: _IssuePhase.DATASET,
    IssueCode.ERROR_REPORT_WRITE_FAILED: _IssuePhase.OUTPUT,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class ValidationIssue:
    """One validation failure with its available source location and value.

    ``line`` is the one-based physical source line. Optional fields are ``None``
    when the issue has no applicable source line, column, or offending value.
    """

    file: str
    line: int | None = None
    column: str | None = None
    code: IssueCode
    message: str
    value: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.file, str):
            raise TypeError("file must be a string")
        if self.line is not None and (
            isinstance(self.line, bool) or not isinstance(self.line, int)
        ):
            raise TypeError("line must be a positive integer or None")
        if self.line is not None and self.line <= 0:
            raise ValueError("line must be a positive integer")
        if self.column is not None and not isinstance(self.column, str):
            raise TypeError("column must be a string or None")
        if not isinstance(self.code, IssueCode):
            try:
                object.__setattr__(self, "code", IssueCode(self.code))
            except ValueError as exc:
                raise ValueError(f"unknown issue code: {self.code!r}") from exc
        if not isinstance(self.message, str):
            raise TypeError("message must be a string")
        if self.value is not None and not isinstance(self.value, str):
            raise TypeError("value must be a string or None")


def _issue_sort_key(issue: ValidationIssue) -> tuple[object, ...]:
    """Return a deterministic structural, row, dataset, output ordering key."""

    line = issue.line
    column = issue.column
    value = issue.value
    return (
        _ISSUE_PHASES[issue.code],
        line is None,
        0 if line is None else line,
        column is None,
        "" if column is None else column,
        issue.code,
        issue.file,
        issue.message,
        value is None,
        "" if value is None else value,
    )


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """An immutable, deterministically ordered collection of issues.

    Structural issues precede row issues, which are ordered by physical source
    line and column. Dataset issues follow, and output-only diagnostics are
    last. A non-empty report represents failed validation.
    """

    issues: tuple[ValidationIssue, ...] = ()

    def __post_init__(self) -> None:
        issues = tuple(self.issues)
        for issue in issues:
            if not isinstance(issue, ValidationIssue):
                raise TypeError("issues must contain only ValidationIssue values")
        object.__setattr__(self, "issues", tuple(sorted(issues, key=_issue_sort_key)))

    def __iter__(self) -> Iterator[ValidationIssue]:
        return iter(self.issues)

    def __len__(self) -> int:
        return len(self.issues)

    @property
    def has_issues(self) -> bool:
        """Whether validation produced any issues."""

        return bool(self.issues)

    @property
    def failed(self) -> bool:
        """Whether this report represents failed validation."""

        return self.has_issues


def format_console_issue(issue: ValidationIssue) -> str:
    """Format one issue with all of its available source diagnostics."""

    location = issue.file
    if issue.line is not None:
        location += f":{issue.line}"
    if issue.column is not None:
        location += f":{issue.column}"

    diagnostic = f"{location}: {issue.code.value}: {issue.message}"
    if issue.value is not None:
        diagnostic += f" (value: {issue.value!r})"
    return diagnostic


def format_console_report(report: ValidationReport) -> str:
    """Format every issue in report order followed by the issue count."""

    lines = [format_console_issue(issue) for issue in report]
    issue_count = len(report)
    noun = "issue" if issue_count == 1 else "issues"
    lines.append(f"{issue_count} validation {noun} detected.")
    return "\n".join(lines)


def write_console_report(report: ValidationReport) -> None:
    """Write the complete console report to standard error."""

    print(format_console_report(report), file=sys.stderr)


def _error_report_failure(destination: Path, message: str) -> ValidationIssue:
    """Build an output diagnostic without changing the source report."""

    return ValidationIssue(
        file=str(destination),
        code=IssueCode.ERROR_REPORT_WRITE_FAILED,
        message=message,
    )


def _source_collision_failure(
    source: str | os.PathLike[str], destination: Path
) -> ValidationIssue | None:
    """Return an output failure when the destination could overwrite the source."""

    source_path = Path(source)
    collision_message = (
        "could not write error report: destination identifies the source CSV"
    )

    try:
        if source_path.resolve() == destination.resolve():
            return _error_report_failure(destination, collision_message)
    except (OSError, RuntimeError, ValueError) as exc:
        return _error_report_failure(
            destination,
            f"could not write error report: could not verify destination safety: {exc}",
        )

    try:
        same_file = os.path.samefile(source_path, destination)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return _error_report_failure(
            destination,
            f"could not write error report: could not verify destination safety: {exc}",
        )

    if same_file:
        return _error_report_failure(destination, collision_message)
    return None


def write_error_report(
    report: ValidationReport,
    destination: str | os.PathLike[str],
    source_path: str | os.PathLike[str] | None = None,
) -> ValidationIssue | None:
    """Write a ValidationReport as a six-column CSV Error_Report.

    Issues are written in the report's deterministic order. Optional line,
    column, and value fields are empty when unavailable. If ``source_path`` is
    supplied, the destination is checked before it is opened and is rejected
    when its resolved path or file identity matches the source.

    A destination that cannot safely be written returns a separate
    ``error_report_write_failed`` issue. The source report is never modified.
    """

    destination_path = Path(destination)

    if source_path is not None:
        collision = _source_collision_failure(source_path, destination_path)
        if collision is not None:
            return collision

    try:
        with destination_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(
                stream,
                delimiter=",",
                quotechar='"',
                quoting=csv.QUOTE_MINIMAL,
            )
            writer.writerow(ERROR_REPORT_COLUMNS)
            for issue in report:
                writer.writerow(
                    (
                        issue.file,
                        "" if issue.line is None else issue.line,
                        "" if issue.column is None else issue.column,
                        issue.code.value,
                        issue.message,
                        "" if issue.value is None else issue.value,
                    )
                )
    except (OSError, UnicodeError, ValueError, csv.Error) as exc:
        return _error_report_failure(
            destination_path,
            f"could not write error report: {exc}",
        )

    return None
