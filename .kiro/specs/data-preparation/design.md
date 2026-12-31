# Design Document

## Overview

This design separates source-data validation from frame preparation. The first phase reads Canonical_CSV, validates every independently checkable row, and either returns a Canonical_Dataset or raises a validation failure containing the complete Validation_Report. The second phase aligns a valid Canonical_Dataset to a Frame_Timeline without extrapolation. Console and CSV error reporting share the same Validation_Issue records.

The design is limited to data preparation and a minimal `datareels validate` command. It does not define chart APIs, rank smoothing, video encoding, render-command options, Lambda handlers, or Lambda input and error-report size limits. Local validation is bounded by available memory; deployment limits must be defined before the Lambda entrypoint is implemented.

## Key Decisions

| Concern | Decision | Rationale and alternatives |
| --- | --- | --- |
| Pipeline shape | Validate and normalise first, then prepare frame data | A validated dataset can be reused at different frame rates. Combining the phases would make validation depend on rendering options. |
| CSV parsing | Use Python's standard-library CSV reader in strict mode for source ingestion | It preserves raw fields and physical source-line positions, including records spanning multiple lines. UTF-8 decoding, BOM handling, blank records, and row-width checks are explicit. A direct pandas import would be shorter but would make strict raw-value handling and source-line reporting less direct. |
| Canonical representation | Use a pandas DataFrame with `timestamp`, `series`, and `value` columns | This matches the project's runtime dependencies and supports deterministic sorting and later time-based preparation. Chart-specific wide formats remain outside the canonical representation. |
| Validation model | Treat every Validation_Issue as an error; there are no warnings in this version | A partial dataset must never reach a renderer. Adding warning severity before it is needed would complicate the failure contract. |
| Validation policy | Collect all independent row issues, then stop before Downstream_Processing | This avoids repeated correction cycles. Structural errors that prevent meaningful row interpretation stop validation because additional errors would be speculative. |
| Timestamp handling | Parse ISO 8601 values, interpret naive values as UTC, and convert aware values to UTC | Rendering must not depend on the host timezone. More permissive date parsing was rejected because ambiguous dates could silently select the wrong instant. |
| Numeric handling | Parse ASCII decimal or scientific notation as floating point and require finite results | This accepts ordinary decimal, fractional, signed, and exponent forms while rejecting blanks, NaN, infinities, underscores, and locale-specific separators. |
| Duplicate handling | Reject duplicate normalised timestamp and series pairs | Silent summation or replacement would change the meaning of the data. Aggregation can be an explicit future operation. |
| Internal result types | Use typed internal records for issues, reports, and frame results, with DataFrames for tabular values | This keeps reporting independent of pandas and gives the CLI and future Lambda adapter the same structured errors. |
| Interpolation | Use a stable convex combination for time-weighted linear interpolation independently per series | It accounts for irregular observation intervals and avoids overflow when finite endpoints have opposite signs and large magnitudes. Index-based interpolation was rejected because it treats uneven time gaps as equal. |
| Availability | Return an explicit boolean availability frame alongside interpolated values | Callers can distinguish an unavailable value from a real zero. Values outside an observed range use an unavailable marker rather than NaN alone. |
| Error outputs | Write console diagnostics to stderr and optionally write the same issues as CSV | stdout remains available for successful command results. Both formats are projections of one Validation_Report. |
| CLI scope | Expose `datareels validate <csv> [--error-report PATH]` | A concrete validation command is independently useful and makes stream and exit-status requirements testable. Render commands, video options, and Lambda events belong to later specifications. |
| Runtime dependencies | Add no runtime dependency for this feature | The standard library covers CSV, dates, numeric checks, and internal records; pandas covers tabular operations. |
| Architecture testing | Use ArchUnitPython as a development-only dependency | Architecture rules run as ordinary pytest tests in the existing quality gate. The library supports cycle, internal dependency, and external dependency rules and has no runtime dependencies. This supersedes the foundation design's deferred Import Linter option for the first module-bearing feature. |
| Property testing | Use Hypothesis as a development-only dependency | Validation, ordering, CSV round trips, and interpolation have useful universal properties. Hypothesis is not needed in the Lambda runtime. |

## Architecture

```mermaid
flowchart LR
    CSV[Canonical CSV] --> Reader[CSV source reader]
    Reader -->|Structural issue| Report[Validation report]
    Reader -->|Raw rows and source lines| Validator[Observation validator]
    Validator -->|Row or dataset issues| Report
    Validator -->|Valid observations| Canonical[Canonical dataset]
    Report --> Console[Console reporter on stderr]
    Report --> ErrorCSV[Optional CSV error reporter]
    Canonical --> Frames[Frame preparer]
    Timeline[Frame timeline] --> Frames
    Frames --> FrameData[Frame values and availability]
    FrameData --> Charts[Later chart renderers]
```

Any non-empty Validation_Report prevents construction of a Canonical_Dataset and blocks the path to frame preparation. The console and CSV reporters do not participate in validation decisions.

### Proposed module boundaries

```text
src/datareels/
├── preparation.py    # CSV reading, validation, normalisation, and orchestration
├── interpolate.py    # Frame-timeline alignment and availability
├── errors.py         # Validation issues, reports, and report writers
└── cli.py            # `datareels validate` command and exit-status adapter

tests/
├── test_architecture.py
├── test_preparation.py
├── test_interpolate.py
├── test_error_reporting.py
└── test_cli.py
```

These boundaries keep validation independent of Matplotlib and FFmpeg. Later chart and encoder modules can depend on the prepared data without depending on the CLI.

### Architecture Fitness Tests

ArchUnitPython will be added to the development dependency group, not the runtime dependencies. Its package metadata requires Python 3.10 or later and declares no runtime dependencies. The project's Python 3.15 quality gate will verify compatibility when the dependency is locked and installed. The [ArchUnitPython documentation](https://lukasniessen.github.io/ArchUnitPython/) describes its pytest integration and rule API.

`tests/test_architecture.py` will scan `src/` explicitly because this repository uses a `src` layout. The tests will use the library's pytest assertion helper and `.because(...)` explanations. The initial rules are:

| Rule | Purpose |
| --- | --- |
| `datareels` modules have no import cycles | Prevents circular coupling as chart and encoder modules are added. |
| `errors.py` does not depend on `preparation.py`, `interpolate.py`, or `cli.py` | Keeps issue and report types independent of their producers and consumers. |
| `preparation.py` does not depend on `interpolate.py` or `cli.py` | Keeps source validation independent of frame preparation and command handling. |
| `interpolate.py` does not depend on `cli.py` | Keeps frame preparation reusable by non-CLI callers. |
| Data-preparation core modules do not depend on chart, encoder, Matplotlib, or boto3 modules | Keeps validation and frame preparation testable without rendering, cloud, or video dependencies. The CLI composition root is excluded so it can orchestrate future chart and encoder modules. |

The intended dependency direction is `cli` → `interpolate` → `preparation` → `errors`, with the CLI also depending directly on preparation and error reporting. `interpolate` may use the CanonicalDataset type from preparation; preparation must not import frame-preparation code. The rendering and cloud dependency restrictions apply to the three core modules, not to the CLI composition root. Future specifications may add rules for their own boundaries, but must not weaken these rules merely to accommodate an implementation shortcut.

ArchUnitPython was selected over Import Linter for this feature because its rules are ordinary pytest tests, run through the existing `test` and `test:cov` commands, and provide dependency-direction, cycle, and external-module checks without adding another task or configuration format. Import Linter remains a viable alternative if the project later prefers a separate contract-linting step.

## Components and Interfaces

### CSV Source Reader

The reader accepts a source path and returns raw required fields together with their Source_Line values. It reads fields as strings so normalisation can produce precise diagnostics rather than inheriting parser coercions.

Its responsibilities are:

- Open the source without modifying it, using UTF-8 decoding and accepting a leading UTF-8 byte-order mark.
- Use a fixed comma delimiter and standard CSV quoting in strict parsing mode.
- Detect empty input, unreadable input, decoding failures, CSV syntax failures, missing required columns, and duplicated required column names.
- Ignore completely blank records without losing physical line positions.
- Detect records whose field count differs from the header and report a row-level width issue.
- Retain additional columns only long enough to exclude them from processing.
- Record the physical starting line of every record, including records with quoted newlines.
- Stop row processing when a structural failure prevents reliable interpretation.

A structural failure produces a Validation_Report containing that failure. No partially interpreted rows are passed to the validator. Row-width failures affect only their own records; other records remain eligible for validation.

### Observation Validator and Normaliser

The validator accepts raw rows and validates all independent row fields. It normalises successful fields even when another row has failed, allowing one pass to find all useful issues.

Timestamp normalisation uses ISO 8601 parsing with these rules:

- A date-only value represents midnight UTC on that date.
- A naive datetime is interpreted as UTC.
- An offset-aware datetime is converted to the same instant in UTC.
- A value outside the range representable by the Canonical_Dataset timestamp dtype is an invalid timestamp.

Series normalisation trims surrounding whitespace and preserves case. Value normalisation trims surrounding whitespace, accepts ASCII decimal and scientific notation with an optional sign, and checks that the parsed float is finite. Underscores, locale-specific separators, hexadecimal, NaN, and infinities are rejected. A finite negative number remains valid at this stage. Each invalid field produces one row issue rather than separate issues for each failed rule.

After row checks, duplicate detection runs over every row with valid timestamp and series fields, even when another field or row has an error. This reports known duplicates without speculating about rows whose keys could not be parsed. Timestamp-count validation runs when all timestamp fields are valid; if any timestamp is invalid, that check is skipped because correcting it could change the distinct count. Duplicate and timestamp-count checks can both be meaningful for otherwise valid rows and are not mutually exclusive.

A successful validation returns a Canonical_Dataset. Any issue raises a data-validation failure containing the complete report; there is no partially valid dataset.

### Validation Report and Writers

`Validation_Report` is an ordered, immutable collection of issues. Writers preserve issue order. Structural issues come first, followed by row issues in Source_Line and column order, then dataset issues in deterministic order.

The console writer formats all issues and a count summary for standard error. The CSV writer emits the agreed six-column schema and uses standard CSV quoting. A CSV output failure is reported separately and does not replace or suppress the source Validation_Report.

The Error_Report destination must not identify the source CSV path or the same underlying file. The CLI compares resolved absolute paths and uses file-identity comparison when the destination exists, covering symlinks and hard links. The check occurs before the destination is opened for writing. Refusing that collision prevents a diagnostic report from overwriting the user's input.

### Frame Preparer

The frame preparer accepts only a Canonical_Dataset and a Frame_Timeline. A Frame_Timeline must be non-empty, strictly increasing, and contain only timezone-aware UTC timestamps. Invalid timelines raise a caller-facing error and do not add source Validation_Issues. The preparer preserves the caller's frame order and does not re-sort or otherwise repair the timeline. Each series is prepared independently.

For a target timestamp between observations at `(t0, v0)` and `(t1, v1)`, let `alpha` be the elapsed-time fraction `(target - t0) / (t1 - t0)`. The interpolated value uses the numerically stable convex combination:

```text
v0 × (1 - alpha) + v1 × alpha
```

The calculation uses elapsed time, not row positions. Exact observation timestamps take their original values before interpolation is considered. Targets before the first observation or after the last observation are unavailable and receive no extrapolated value. A series with one Observation is available only at that Observation's exact timestamp.

An algebraically equivalent difference-based form may be used for same-sign endpoints when it avoids rounding overflow near float64 limits. The invariant is a finite result within the endpoint range.

The result contains two equally shaped DataFrames: numeric values and boolean availability. The availability frame is authoritative when a numeric cell is unavailable.

### CLI Adapter

The CLI adapter implements the `datareels validate <csv> [--error-report PATH]` command and orchestrates source reading, validation, reporting, and exit-status selection. The project exposes a `datareels` console script backed by this adapter. It passes an optional `--error-report` destination to the CSV writer and never writes validation diagnostics to stdout.

On validation failure, it emits the complete console report and a count summary to standard error and returns a non-zero status. An error-report write failure adds a separate diagnostic while retaining the original failure status. On validation success, it writes an Observation, series, and timestamp count summary to standard output and returns exit status zero. A supplied Error_Report destination is not created or truncated on success.

The adapter returns validated data to its caller for later use. Render commands, video options, and Lambda events belong to later specifications.

## Data Models

### Raw Source Records

Raw source records contain:

| Field | Meaning |
| --- | --- |
| `source_name` | Display name or path of the source CSV |
| `source_line` | One-based physical starting line in the source CSV |
| `timestamp_raw` | Unmodified timestamp field |
| `series_raw` | Unmodified series field |
| `value_raw` | Unmodified value field |

Additional source columns are excluded after header validation.

### ValidationIssue

Each issue contains:

| Field | Type | Presence |
| --- | --- | --- |
| `file` | string | Always |
| `line` | positive integer or absent | When a source line is available |
| `column` | string or absent | When a field is responsible |
| `code` | stable string identifier | Always |
| `message` | human-readable explanation | Always |
| `value` | raw string or absent | When an offending field value is useful |

Issue codes are part of the machine-readable contract. Initial codes are:

| Code | Category |
| --- | --- |
| `file_empty` | Structural |
| `file_unreadable` | Structural |
| `file_decode_error` | Structural |
| `csv_parse_error` | Structural |
| `missing_column` | Structural |
| `duplicate_column` | Structural |
| `invalid_timestamp` | Row |
| `empty_series` | Row |
| `invalid_value` | Row |
| `invalid_row_width` | Row |
| `duplicate_observation` | Dataset |
| `insufficient_timestamps` | Dataset |
| `error_report_write_failed` | Output |

`error_report_write_failed` is a CLI output diagnostic, not a source Validation_Issue, and is not written into the failed report it describes.

### ValidationReport

A ValidationReport contains zero or more ValidationIssue records. A non-empty report is a failed validation. Reports are immutable once validation completes so console output, CSV output, exceptions, and future Lambda responses all describe the same result.

### CanonicalDataset

The CanonicalDataset is a DataFrame with columns in this order:

| Column | Representation |
| --- | --- |
| `timestamp` | Timezone-aware UTC datetime values |
| `series` | Non-empty, case-preserved strings with surrounding whitespace removed |
| `value` | Finite float64 values |

The dataset is sorted by `timestamp` then `series`. The pair is unique. The row index has no semantic meaning. Negative values and uneven timestamp coverage are valid.

### FrameTimeline and FrameDataset

A FrameTimeline is a non-empty, strictly increasing sequence of timezone-aware UTC timestamps supplied by the caller. Empty, naive, non-UTC, or non-monotonic timelines are caller errors. Data preparation does not reorder or repair them. A FrameDataset contains:

- `values`: a DataFrame indexed like the FrameTimeline, with one column per series and float64 cells.
- `available`: a boolean DataFrame with the same index and columns.

For every cell, `available=False` means no value may be consumed. This applies before a series starts and after it ends. Interior gaps are interpolated and available.

## Error Handling

- File opening, UTF-8 decoding, and CSV syntax failures become structural issues and stop row validation.
- Missing or duplicated required columns become structural issues and stop row validation.
- Completely blank records are ignored, while records with a header-width mismatch produce row issues without stopping other rows.
- Invalid row fields produce issues while validation continues for other rows.
- Duplicate checks run over rows with valid timestamp and series keys even when other fields or rows have errors.
- Timestamp-count checks run only when all timestamp fields are valid, avoiding speculative results from unparseable timestamps.
- Any source issue prevents CanonicalDataset creation and Downstream_Processing.
- Invalid Frame_Timelines produce caller-facing errors without modifying the source Validation_Report.
- Error-report writing is attempted only after source validation has failed and the user supplied a destination. Successful validation does not create or truncate that destination.
- Error-report destination collision checks compare resolved paths and file identity before opening the destination, and a destination identifying the source is rejected as an output failure without changing the source.
- Error-report write failures are shown on standard error and do not erase the original source issues.
- All validation failures use the same non-zero CLI status; output-report failures also leave the command failed.

## Testing Strategy

### Architecture tests

Architecture tests run with the normal pytest suite in local development and CI. They verify the module and external-dependency rules above, including the no-cycle rule. A violation fails the existing test task; no separate architecture-lint command is required.

### Unit tests

Unit tests cover structural failures, UTF-8 decoding and BOM handling, blank records, row-width mismatches, strict CSV parsing, required-column handling, additional-column exclusion, source-line preservation, every field normalisation rule, whitespace-trimmed numeric parsing, decimal-notation restrictions, duplicate detection alongside unrelated row errors, timestamp-count validation, deterministic ordering, negative values, and prevention of downstream processing after any issue.

Interpolation tests cover irregular observation spacing, exact observation timestamps, interior gaps, independent series ranges, unavailable cells outside observed ranges, real zero values, single-observation series, invalid frame timelines, extreme finite values, and preservation of frame order.

Reporting tests cover all console and CSV fields, stderr versus stdout, summary counts, empty optional fields, one-row-per-issue output, standard CSV quoting, resolved-path and same-file collision handling, and report-write failures.

### Integration tests

CLI integration tests invoke the `datareels validate` command with temporary CSV and report paths, capture both output streams, and assert exit status and produced files. They verify that invalid input creates no prepared dataset, successful validation writes the count summary to stdout, a supplied report destination is not created or truncated on success, and equivalent or linked paths cannot overwrite the source.

### Property-based tests

Hypothesis will be added to the development dependency group and locked. Each correctness property below maps to one property test configured for at least 100 generated examples. Generators will produce small datasets with valid and invalid fields, irregular timestamps, repeated timestamp and series pairs, CSV-special characters, single-observation series, and extreme finite numeric values. Property tests will avoid filesystem and chart rendering so failures remain fast and reproducible.

## Correctness Properties

Each property below is universally quantified and has one corresponding Hypothesis test. Together they cover every acceptance criterion classified as PROPERTY during prework.

### Property 1: Additional columns do not change canonical observations

For every fixed-width, structurally valid raw table, adding or changing columns other than `timestamp`, `series`, and `value` SHALL leave the observations read from the required columns unchanged.

**Validates: Requirements 1.1, 1.2**

### Property 2: Timestamp normalisation preserves the represented instant

For every valid ISO 8601 date or datetime within the supported timestamp range, normalisation SHALL produce a UTC timestamp representing the same instant; date-only and naive datetime values SHALL retain their calendar fields while being interpreted as UTC.

**Validates: Requirements 2.1, 2.2**

### Property 3: Series normalisation changes only surrounding whitespace

For every raw series string, normalisation SHALL remove leading and trailing whitespace and SHALL preserve case and every non-surrounding character.

**Validates: Requirements 2.4**

### Property 4: Finite numeric values retain their value

For every raw value that is finite numeric in ASCII decimal or scientific notation after surrounding whitespace is trimmed, including a negative value, validation SHALL accept the observation and produce a float64 value equal to the parsed numeric value, without applying chart-specific restrictions.

**Validates: Requirements 2.6, 2.8, 8.1**

### Property 5: Validation completely and accurately reports independent field failures

For every fixed-width, structurally valid raw table, the Validation_Report SHALL contain exactly one issue for each independently invalid timestamp, empty normalised series, or invalid value field, including fields using forbidden numeric notation, and no field issue for a valid field. Every issue SHALL contain the source filename, stable code, human-readable message, physical Source_Line, column, and offending raw value. Validation SHALL collect issues across all rows, and any non-empty report SHALL prevent Canonical_Dataset and Frame_Dataset creation.

**Validates: Requirements 2.3, 2.5, 2.7, 2.9, 4.1, 4.2, 4.4, 5.2, 5.3, 5.4**

### Property 6: Duplicate detection covers exactly the affected source rows

For every raw table, the set of Source_Lines receiving a `duplicate_observation` issue SHALL equal the union of all rows with valid timestamp and series fields whose normalised keys belong to duplicate groups. Each affected row SHALL receive one issue even when another field or row is invalid. Rows with invalid keys SHALL NOT be speculatively grouped. The validator SHALL NOT aggregate or replace the observations, and validation SHALL prevent Canonical_Dataset and Frame_Dataset creation.

**Validates: Requirements 3.1, 3.2, 4.2, 4.4**

### Property 7: Timestamp-count validation matches distinct timestamp coverage

For every raw table with valid timestamp fields and unique timestamp and series pairs, an `insufficient_timestamps` issue SHALL be present exactly when the table contains fewer than two distinct normalised timestamps. Any resulting non-empty report SHALL prevent Canonical_Dataset and Frame_Dataset creation.

**Validates: Requirements 3.3, 4.4**

### Property 8: Canonicalisation is deterministic and permutation-invariant

For every valid observation set and every permutation of its input rows, validation SHALL produce an equal Canonical_Dataset ordered by normalised timestamp and then series, with columns in `timestamp`, `series`, `value` order and unique timestamp and series pairs.

**Validates: Requirements 3.4, 3.5**

### Property 9: CSV error reporting round-trips the complete report

For every Validation_Report, writing it as an Error_Report and reading it with a standard CSV parser SHALL produce the exact six-column header, one data row per Validation_Issue, empty fields where no value applies, and exact preservation of commas, quotes, newlines, and other field content.

**Validates: Requirements 6.2, 6.3, 6.4, 6.5**

### Property 10: Frame preparation is independent, exact, and time-weighted

For every valid multi-series Canonical_Dataset, including datasets with absent timestamp and series combinations, and every valid Frame_Timeline, frame preparation SHALL accept the dataset, preserve each exact Observation value at its observed timestamp, calculate each Interior_Gap value using the stable convex combination at the elapsed-time fraction between that series' surrounding Observations, avoid overflow for finite float64 endpoints, and prevent one series' observations from changing another series' values.

**Validates: Requirements 7.1, 7.2, 7.3, 7.4**

### Property 11: Availability matches the observed range without extrapolation

For every series and valid Frame_Timeline timestamp, availability SHALL be true exactly when the timestamp lies within that series' first and last Observation timestamps, inclusive. Values outside that range SHALL remain unavailable without extrapolation, while interpolated interior values and real zero values SHALL remain available. A series with exactly one Observation SHALL be available only at that Observation's exact timestamp.

**Validates: Requirements 7.5, 7.6, 7.9**
