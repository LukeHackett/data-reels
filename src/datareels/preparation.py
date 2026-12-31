"""Canonical CSV ingestion, validation, and observation normalisation.

The source reader preserves raw field values and physical source lines so
normalisation can report precise, stable diagnostics. Dataset-level validation
produces a Canonical_Dataset only after every source check succeeds.
"""

import csv
import io
import math
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

import pandas as pd  # type: ignore[import-untyped]

from datareels.errors import IssueCode, ValidationIssue, ValidationReport

REQUIRED_SOURCE_COLUMNS: Final[tuple[str, ...]] = ("timestamp", "series", "value")
type CanonicalDataset = pd.DataFrame

_MIN_UTC_TIMESTAMP: Final[pd.Timestamp] = pd.Timestamp.min.tz_localize("UTC")
_MAX_UTC_TIMESTAMP: Final[pd.Timestamp] = pd.Timestamp.max.tz_localize("UTC")
_ASCII_DECIMAL_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z",
    re.ASCII,
)
_STRUCTURAL_ISSUE_CODES: Final[frozenset[IssueCode]] = frozenset(
    {
        IssueCode.FILE_EMPTY,
        IssueCode.FILE_UNREADABLE,
        IssueCode.FILE_DECODE_ERROR,
        IssueCode.CSV_PARSE_ERROR,
        IssueCode.MISSING_COLUMN,
        IssueCode.DUPLICATE_COLUMN,
    }
)
_EMPTY_REPORT: Final[ValidationReport] = ValidationReport()


class DataValidationError(Exception):
    """A failed source validation carrying its complete validation report."""

    report: ValidationReport

    def __init__(self, report: ValidationReport) -> None:
        self.report = report
        issue_count = len(report)
        noun = "issue" if issue_count == 1 else "issues"
        super().__init__(f"source validation failed with {issue_count} {noun}")


# A concise alias for callers that describe the gate as a validation failure.
ValidationFailure = DataValidationError


@dataclass(frozen=True, slots=True, kw_only=True)
class RawSourceRecord:
    """The required raw fields and physical starting line of one source record."""

    source_name: str
    source_line: int
    timestamp_raw: str
    series_raw: str
    value_raw: str


@dataclass(frozen=True, slots=True)
class SourceReadResult:
    """The records and issues produced by reading one canonical CSV source."""

    records: tuple[RawSourceRecord, ...] = ()
    report: ValidationReport = ValidationReport()
    source_name: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class NormalisedSourceRecord:
    """Normalised field values and source identity for one raw source record.

    A field that failed normalisation is ``None``. Other fields remain available
    so later dataset-level checks can use independently valid timestamp and
    series values without resurrecting the failed observation.
    """

    source_name: str
    source_line: int
    timestamp: pd.Timestamp | None
    series: str | None
    value: float | None


@dataclass(frozen=True, slots=True)
class NormalisationResult:
    """Normalised records and all field-level issues from raw source records."""

    records: tuple[NormalisedSourceRecord, ...] = ()
    report: ValidationReport = ValidationReport()


@dataclass(frozen=True, slots=True)
class ValidatedObservations:
    """Normalised records that passed every source-validation check.

    This success-only token is the input to canonical dataset construction.
    Validation gates return the resulting Canonical_Dataset rather than these
    internal records.
    """

    records: tuple[NormalisedSourceRecord, ...] = ()
    source_name: str = ""


def build_canonical_dataset(
    observations: ValidatedObservations,
) -> CanonicalDataset:
    """Build the deterministic pandas representation of validated observations.

    The input token is produced only by a successful validation gate. This
    function still checks the canonical invariants so a manually assembled
    token cannot silently create a dataset with incomplete, non-finite,
    duplicate, or naive-timestamp observations.
    """

    rows: list[tuple[pd.Timestamp, str, float]] = []
    seen: set[tuple[pd.Timestamp, str]] = set()

    for record in observations.records:
        if record.timestamp is None or record.series is None or record.value is None:
            raise ValueError("validated observations contain incomplete fields")
        if not record.series:
            raise ValueError("validated observations contain an empty series")
        if not math.isfinite(record.value):
            raise ValueError("validated observations contain a non-finite value")

        key = (record.timestamp, record.series)
        if key in seen:
            raise ValueError(
                "validated observations contain duplicate timestamp and series pairs"
            )
        seen.add(key)
        rows.append((record.timestamp, record.series, record.value))

    rows.sort(key=lambda row: (row[0], row[1]))

    if rows and any(timestamp.tzinfo is None for timestamp, _, _ in rows):
        raise ValueError("validated observations contain a naive timestamp")

    try:
        timestamps = pd.Series(
            [row[0] for row in rows],
            dtype="datetime64[ns, UTC]",
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("validated observations contain a naive timestamp") from exc

    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "series": pd.Series([row[1] for row in rows], dtype=str),
            "value": pd.Series([row[2] for row in rows], dtype="float64"),
        },
        columns=["timestamp", "series", "value"],
    )


def _failure(
    source_name: str,
    code: IssueCode,
    message: str,
    *,
    line: int | None = None,
) -> SourceReadResult:
    return SourceReadResult(
        report=ValidationReport(
            (ValidationIssue(file=source_name, line=line, code=code, message=message),)
        ),
        source_name=source_name,
    )


def _parse_records(text: str) -> tuple[tuple[int, list[str]], ...]:
    """Parse non-blank CSV records with their one-based physical start lines."""

    stream = io.StringIO(text, newline="")
    reader = csv.reader(
        stream,
        delimiter=",",
        quotechar='"',
        doublequote=True,
        skipinitialspace=False,
        strict=True,
    )
    records: list[tuple[int, list[str]]] = []
    previous_line = 0
    for row in reader:
        source_line = previous_line + 1
        previous_line = reader.line_num
        if not row:
            continue
        records.append((source_line, row))
    return tuple(records)


def read_csv_source(
    source: str | os.PathLike[str],
    *,
    source_name: str | None = None,
) -> SourceReadResult:
    """Read and structurally validate a canonical CSV source.

    Structural failures return no records. Row-width failures affect only their
    own records; all other raw records remain available for field validation.
    """

    display_name = str(source) if source_name is None else source_name
    source_path = Path(source)

    try:
        encoded = source_path.read_bytes()
    except (OSError, ValueError) as exc:
        return _failure(
            display_name,
            IssueCode.FILE_UNREADABLE,
            f"could not read source CSV: {exc}",
        )

    try:
        text = encoded.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return _failure(
            display_name,
            IssueCode.FILE_DECODE_ERROR,
            f"source CSV is not valid UTF-8: {exc}",
        )

    try:
        parsed_records = _parse_records(text)
    except csv.Error as exc:
        return _failure(
            display_name,
            IssueCode.CSV_PARSE_ERROR,
            f"could not parse source CSV: {exc}",
        )

    if not parsed_records:
        return _failure(
            display_name,
            IssueCode.FILE_EMPTY,
            "source CSV is empty",
        )

    (header_line, header), *data_records = parsed_records

    header_issues: list[ValidationIssue] = []
    for column in REQUIRED_SOURCE_COLUMNS:
        occurrences = header.count(column)
        if occurrences == 0:
            header_issues.append(
                ValidationIssue(
                    file=display_name,
                    line=header_line,
                    column=column,
                    code=IssueCode.MISSING_COLUMN,
                    message=f"required column is missing: {column}",
                )
            )
        elif occurrences > 1:
            header_issues.append(
                ValidationIssue(
                    file=display_name,
                    line=header_line,
                    column=column,
                    code=IssueCode.DUPLICATE_COLUMN,
                    message=f"required column appears more than once: {column}",
                )
            )

    if header_issues:
        return SourceReadResult(
            report=ValidationReport(tuple(header_issues)),
            source_name=display_name,
        )

    column_indexes = {
        column: header.index(column) for column in REQUIRED_SOURCE_COLUMNS
    }
    expected_width = len(header)
    records: list[RawSourceRecord] = []
    row_issues: list[ValidationIssue] = []

    for source_line, row in data_records:
        actual_width = len(row)
        if actual_width != expected_width:
            row_issues.append(
                ValidationIssue(
                    file=display_name,
                    line=source_line,
                    code=IssueCode.INVALID_ROW_WIDTH,
                    message=(
                        f"expected {expected_width} fields, found {actual_width} fields"
                    ),
                )
            )
            continue

        records.append(
            RawSourceRecord(
                source_name=display_name,
                source_line=source_line,
                timestamp_raw=row[column_indexes["timestamp"]],
                series_raw=row[column_indexes["series"]],
                value_raw=row[column_indexes["value"]],
            )
        )

    return SourceReadResult(
        records=tuple(records),
        report=ValidationReport(tuple(row_issues)),
        source_name=display_name,
    )


def _parse_iso_timestamp(raw: str) -> pd.Timestamp:
    """Parse one ISO 8601 value as an in-range, timezone-aware UTC timestamp."""

    # datetime.fromisoformat is the standard-library ISO 8601 parser. Using it
    # as a gate prevents pandas from accepting non-ISO values such as "now" or
    # locale-style slash-separated dates. Keep the pandas parse as well so
    # nanosecond precision is retained where pandas supports the ISO form.
    parsed_datetime = datetime.fromisoformat(raw)
    try:
        parsed = pd.Timestamp(raw)
    except (ValueError, TypeError, OverflowError) as exc:
        # An out-of-range error must not be retried through the microsecond-
        # precision datetime parser: truncation could make an invalid value
        # appear to fall inside the canonical nanosecond range.
        if isinstance(exc, pd.errors.OutOfBoundsDatetime):
            raise
        parsed = pd.Timestamp(parsed_datetime)

    if parsed.tzinfo is None:
        parsed = parsed.tz_localize("UTC")
    else:
        parsed = parsed.tz_convert("UTC")

    parsed = parsed.as_unit("ns")
    if parsed < _MIN_UTC_TIMESTAMP or parsed > _MAX_UTC_TIMESTAMP:
        raise ValueError("timestamp is outside the canonical pandas range")
    return parsed


def normalise_timestamp(raw: str) -> pd.Timestamp | None:
    """Return an in-range UTC timestamp, or ``None`` for an invalid value."""

    try:
        return _parse_iso_timestamp(raw)
    except ValueError, TypeError, OverflowError:
        return None


def normalise_series(raw: str) -> str:
    """Trim surrounding whitespace while preserving the identifier's case."""

    return raw.strip()


def normalise_value(raw: str) -> float | None:
    """Return a finite float64 value, or ``None`` for forbidden notation."""

    candidate = raw.strip()
    if _ASCII_DECIMAL_PATTERN.fullmatch(candidate) is None:
        return None

    try:
        value = float(candidate)
    except ValueError, OverflowError:
        return None
    return value if math.isfinite(value) else None


def _normalisation_issue(
    record: RawSourceRecord,
    *,
    column: str,
    code: IssueCode,
    message: str,
) -> ValidationIssue:
    raw_value = {
        "timestamp": record.timestamp_raw,
        "series": record.series_raw,
        "value": record.value_raw,
    }[column]
    return ValidationIssue(
        file=record.source_name,
        line=record.source_line,
        column=column,
        code=code,
        message=message,
        value=raw_value,
    )


def normalise_record(
    record: RawSourceRecord,
) -> tuple[NormalisedSourceRecord, tuple[ValidationIssue, ...]]:
    """Normalise each field independently and report one issue per failure."""

    timestamp = normalise_timestamp(record.timestamp_raw)
    series = normalise_series(record.series_raw)
    value = normalise_value(record.value_raw)

    issues: list[ValidationIssue] = []
    if timestamp is None:
        issues.append(
            _normalisation_issue(
                record,
                column="timestamp",
                code=IssueCode.INVALID_TIMESTAMP,
                message=(
                    "timestamp must be an ISO 8601 date or datetime within "
                    "the supported range"
                ),
            )
        )
    if not series:
        issues.append(
            _normalisation_issue(
                record,
                column="series",
                code=IssueCode.EMPTY_SERIES,
                message="series identifier is empty after trimming whitespace",
            )
        )
    if value is None:
        issues.append(
            _normalisation_issue(
                record,
                column="value",
                code=IssueCode.INVALID_VALUE,
                message=(
                    "value must be a finite number in ASCII decimal or "
                    "scientific notation"
                ),
            )
        )

    return (
        NormalisedSourceRecord(
            source_name=record.source_name,
            source_line=record.source_line,
            timestamp=timestamp,
            series=None if not series else series,
            value=value,
        ),
        tuple(issues),
    )


def normalise_records(records: Iterable[RawSourceRecord]) -> NormalisationResult:
    """Normalise all raw records and collect their independent field issues."""

    normalised_records: list[NormalisedSourceRecord] = []
    issues: list[ValidationIssue] = []
    for record in records:
        normalised, record_issues = normalise_record(record)
        normalised_records.append(normalised)
        issues.extend(record_issues)

    return NormalisationResult(
        records=tuple(normalised_records),
        report=ValidationReport(tuple(issues)),
    )


def _has_structural_issue(report: ValidationReport) -> bool:
    return any(issue.code in _STRUCTURAL_ISSUE_CODES for issue in report)


def _resolve_source_name(
    records: Iterable[RawSourceRecord | NormalisedSourceRecord],
    source_name: str | None,
) -> str:
    if source_name is not None:
        return source_name
    for record in records:
        return record.source_name
    return ""


def validate_normalised_observations(
    records: Iterable[NormalisedSourceRecord],
    *,
    source_name: str | None = None,
    prior_report: ValidationReport = _EMPTY_REPORT,
) -> ValidationReport:
    """Combine prior row issues with duplicate and timestamp-count checks.

    Duplicate checks use every record with a valid timestamp and series key,
    even when another field on that record is invalid. Timestamp-count
    validation runs only when every timestamp is known to be valid; a
    structurally unreadable source, an invalid timestamp, or a row-width
    failure makes the complete timestamp set uncertain.
    """

    if _has_structural_issue(prior_report):
        return ValidationReport(prior_report.issues)

    normalised_records = tuple(records)
    resolved_source_name = _resolve_source_name(normalised_records, source_name)
    issues = list(prior_report)

    observations_by_key: dict[
        tuple[pd.Timestamp, str], list[NormalisedSourceRecord]
    ] = {}
    for record in normalised_records:
        if record.timestamp is None or record.series is None:
            continue
        key = (record.timestamp, record.series)
        observations_by_key.setdefault(key, []).append(record)

    for duplicate_records in observations_by_key.values():
        if len(duplicate_records) < 2:
            continue
        for record in duplicate_records:
            issues.append(
                ValidationIssue(
                    file=record.source_name,
                    line=record.source_line,
                    code=IssueCode.DUPLICATE_OBSERVATION,
                    message=(
                        "multiple observations have the same normalised "
                        "timestamp and series"
                    ),
                )
            )

    all_timestamps_valid = (
        all(record.timestamp is not None for record in normalised_records)
        and not any(issue.code is IssueCode.INVALID_TIMESTAMP for issue in prior_report)
        and not any(issue.code is IssueCode.INVALID_ROW_WIDTH for issue in prior_report)
    )
    if all_timestamps_valid:
        distinct_timestamps = {
            record.timestamp
            for record in normalised_records
            if record.timestamp is not None
        }
        if len(distinct_timestamps) < 2:
            issues.append(
                ValidationIssue(
                    file=resolved_source_name,
                    code=IssueCode.INSUFFICIENT_TIMESTAMPS,
                    message="at least two distinct timestamps are required",
                )
            )

    return ValidationReport(tuple(issues))


def _normalise_and_validate(
    records: Iterable[RawSourceRecord],
    *,
    source_name: str | None,
    prior_report: ValidationReport,
) -> tuple[tuple[NormalisedSourceRecord, ...], ValidationReport]:
    if _has_structural_issue(prior_report):
        return (), ValidationReport(prior_report.issues)

    normalisation = normalise_records(records)
    combined_report = ValidationReport(
        prior_report.issues + normalisation.report.issues
    )
    report = validate_normalised_observations(
        normalisation.records,
        source_name=source_name,
        prior_report=combined_report,
    )
    return normalisation.records, report


def validate_observations(
    records: Iterable[RawSourceRecord],
    *,
    source_name: str | None = None,
    prior_report: ValidationReport = _EMPTY_REPORT,
) -> ValidationReport:
    """Validate raw records and return all independent row and dataset issues."""

    _, report = _normalise_and_validate(
        records,
        source_name=source_name,
        prior_report=prior_report,
    )
    return report


def require_valid(report: ValidationReport) -> None:
    """Raise :class:`DataValidationError` when a report contains any issue."""

    if report.failed:
        raise DataValidationError(report)


def validate_records(
    records: Iterable[RawSourceRecord],
    *,
    source_name: str | None = None,
    prior_report: ValidationReport = _EMPTY_REPORT,
) -> CanonicalDataset:
    """Validate raw records and return the canonical dataset on success."""

    raw_records = tuple(records)
    normalised_records, report = _normalise_and_validate(
        raw_records,
        source_name=source_name,
        prior_report=prior_report,
    )
    require_valid(report)
    validated = ValidatedObservations(
        records=normalised_records,
        source_name=_resolve_source_name(raw_records, source_name),
    )
    return build_canonical_dataset(validated)


def validate_source_result(
    result: SourceReadResult,
    *,
    source_name: str | None = None,
) -> CanonicalDataset:
    """Validate a completed CSV read without re-reading the source file."""

    effective_source_name = result.source_name if source_name is None else source_name
    resolved_source_name = _resolve_source_name(result.records, effective_source_name)
    return validate_records(
        result.records,
        source_name=resolved_source_name,
        prior_report=result.report,
    )


def validate_source(
    source: str | os.PathLike[str],
    *,
    source_name: str | None = None,
) -> CanonicalDataset:
    """Read and validate one canonical CSV source.

    Successful validation returns a Canonical_Dataset. Any structural, row, or
    dataset issue raises :class:`DataValidationError` carrying the complete
    report, so no partial dataset reaches downstream processing.
    """

    display_name = str(source) if source_name is None else source_name
    result = read_csv_source(source, source_name=source_name)
    return validate_source_result(result, source_name=display_name)
