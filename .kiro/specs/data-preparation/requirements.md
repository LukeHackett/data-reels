# Requirements Document

## Introduction

This specification defines the data-preparation stage for DataReels. It covers canonical CSV ingestion, validation and normalisation of time-series observations, console and CSV error reporting, preparation of validated observations for a requested frame timeline, and a minimal CLI validation command. Chart rendering, rank smoothing, video encoding, data acquisition, render-command options, Lambda handlers, and Lambda input and error-report size limits are outside this specification's scope.

## Glossary

- **Data_Preparation_Component**: The component that validates and normalises source observations and prepares them for chart rendering.
- **Canonical_CSV**: A CSV file containing the required `timestamp`, `series`, and `value` columns.
- **Observation**: One measurement of one series at one timestamp.
- **Canonical_Dataset**: The validated, normalised, and deterministically ordered collection of Observations.
- **Source_Line**: The one-based physical line number of a record in the original CSV file. The header is line 1, so the first data record is normally line 2.
- **Validation_Issue**: A structured record of one validation failure, including its available source location and diagnostic details.
- **Validation_Report**: The complete collection of Validation_Issues produced while validating an input.
- **Frame_Timeline**: The ordered timestamps for which chart values are required.
- **Frame_Dataset**: The values and availability information for each series at each timestamp in a Frame_Timeline.
- **Interior_Gap**: A Frame_Timeline timestamp between a series' first and last observed timestamps where no source Observation exists.
- **Error_Report**: An optional CSV file containing the Validation_Issues from a failed validation.
- **CLI**: The DataReels command-line interface.
- **Downstream_Processing**: Frame preparation, chart rendering, and video encoding that depend on successful validation.

## Requirements

### Requirement 1: Canonical CSV Ingestion

**User Story:** As a user, I want to provide time-series data in a simple CSV format, so that different chart types can consume the same canonical input.

#### Acceptance Criteria

1.1 WHEN a CSV file contains the required `timestamp`, `series`, and `value` columns, THE Data_Preparation_Component SHALL read Observations from those columns.

1.2 WHERE a CSV file contains columns beyond the required columns, THE Data_Preparation_Component SHALL ignore the additional columns.

1.3 IF any required column is absent, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue identifying each missing column.

1.4 IF a required column name appears more than once, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue identifying the duplicated column.

1.5 IF the input file is empty or unreadable, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue describing the file-level failure.

1.6 WHEN the input starts with a UTF-8 byte-order mark, THE Data_Preparation_Component SHALL accept the file and exclude the byte-order mark from the first column name.

1.7 IF the input cannot be decoded as UTF-8, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue describing the decoding failure.

1.8 WHEN the CSV contains completely blank records, THE Data_Preparation_Component SHALL ignore those records without changing Source_Line tracking.

1.9 IF a data record contains a different number of fields than the header, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue containing its Source_Line, expected field count, and actual field count.

1.10 THE Data_Preparation_Component SHALL use a comma delimiter and standard CSV quoting without inferring an alternative dialect.

### Requirement 2: Observation Normalisation

**User Story:** As a user, I want timestamps, series identifiers, and values normalised consistently, so that equivalent inputs produce the same canonical data.

#### Acceptance Criteria

2.1 WHEN an Observation contains an ISO 8601 date or datetime within the supported timestamp range, THE Data_Preparation_Component SHALL parse the timestamp and normalise it to UTC.

2.2 WHEN an Observation contains a date-only or naive datetime value, THE Data_Preparation_Component SHALL interpret the value as UTC.

2.3 IF an Observation contains an invalid timestamp, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue containing the Source_Line, `timestamp` column, and offending value.

2.4 WHEN an Observation contains a series identifier, THE Data_Preparation_Component SHALL trim surrounding whitespace and preserve the identifier's case.

2.5 IF an Observation contains an empty series identifier after trimming, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue containing the Source_Line and `series` column.

2.6 WHEN an Observation contains a finite numeric value in ASCII decimal or scientific notation after surrounding whitespace is trimmed, THE Data_Preparation_Component SHALL store the value as a floating-point number.

2.7 IF an Observation contains a blank, non-numeric, or non-finite value, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue containing the Source_Line, `value` column, and offending value.

2.8 WHEN an Observation contains a finite negative numeric value, THE Data_Preparation_Component SHALL accept the value in the Canonical_Dataset.

2.9 IF a value uses underscores, locale-specific separators, or other non-decimal notation, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue containing the Source_Line, `value` column, and offending value.

### Requirement 3: Dataset Integrity

**User Story:** As a user, I want invalid or ambiguous observations rejected, so that chart output is not based on silent data corrections.

#### Acceptance Criteria

3.1 IF multiple Observations with valid timestamp and series fields have the same normalised timestamp and series identifier, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue for each affected Source_Line, including when unrelated fields or rows have errors.

3.2 IF multiple Observations have the same normalised timestamp and series identifier, THEN THE Data_Preparation_Component SHALL NOT aggregate or silently replace those Observations.

3.3 IF all timestamp fields are valid and the input contains fewer than two distinct normalised timestamps, THEN THE Data_Preparation_Component SHALL produce a Validation_Issue stating that at least two distinct timestamps are required.

3.4 WHEN validation succeeds, THE Data_Preparation_Component SHALL produce a Canonical_Dataset ordered deterministically by normalised timestamp and series identifier.

3.5 WHEN equivalent Observations are supplied in different row orders, THE Data_Preparation_Component SHALL produce equivalent Canonical_Datasets.

### Requirement 4: Complete Validation Before Processing

**User Story:** As a user, I want all independent data problems reported together, so that I can correct the input without repeated validation runs.

#### Acceptance Criteria

4.1 THE Data_Preparation_Component SHALL preserve each Observation's Source_Line until validation completes.

4.2 WHEN the input has a readable structure and required columns, THE Data_Preparation_Component SHALL validate all rows and collect independent Validation_Issues instead of stopping at the first invalid row.

4.3 IF a file-level or structural error prevents meaningful row validation, THEN THE Data_Preparation_Component SHALL stop validation after reporting that error.

4.4 IF the Validation_Report contains any Validation_Issue, THEN THE Data_Preparation_Component SHALL NOT produce a Canonical_Dataset or permit Downstream_Processing.

### Requirement 5: Console Error Reporting

**User Story:** As a CLI user, I want clear diagnostics for every detected data problem, so that I can locate and correct invalid input.

#### Acceptance Criteria

5.1 THE CLI SHALL write validation diagnostics to standard error rather than standard output.

5.2 THE Validation_Report SHALL associate every Validation_Issue with the source filename, a stable error code, and a human-readable message.

5.3 WHERE a Validation_Issue has an applicable source location, THE Validation_Report SHALL include its Source_Line and column name.

5.4 WHERE a Validation_Issue has an offending field value, THE Validation_Report SHALL include that raw value.

5.5 IF validation fails, THEN THE CLI SHALL display all Validation_Issues and a summary stating the number of detected issues.

5.6 IF validation fails, THEN THE CLI SHALL return a non-zero exit status.

### Requirement 6: CSV Error Report

**User Story:** As a user, I want validation failures available as CSV, so that I can inspect and process them with other tools.

#### Acceptance Criteria

6.1 WHERE the user supplies an Error_Report destination through the `--error-report` option and validation fails, THE CLI SHALL write the Validation_Issues to that destination as CSV.

6.2 THE Error_Report SHALL contain the columns `file`, `line`, `column`, `code`, `message`, and `value` in that order.

6.3 THE Error_Report SHALL contain one row per Validation_Issue.

6.4 WHERE a Validation_Issue has no applicable source line, column, or offending value, THE Error_Report SHALL leave the corresponding field empty.

6.5 THE Error_Report SHALL use standard CSV quoting for values containing commas, quotes, or newlines.

6.6 WHERE an Error_Report destination is supplied and validation fails, THE CLI SHALL still display a console summary and return a non-zero exit status.

6.7 IF the Error_Report cannot be written, THEN THE CLI SHALL report the output failure separately without hiding the original Validation_Issues.

6.8 WHEN validation succeeds, THE CLI SHALL NOT require an Error_Report.

6.9 IF the Error_Report destination identifies the same file as the Canonical_CSV source, THEN THE CLI SHALL report an output failure, leave the source unchanged, and preserve the original Validation_Issues.

### Requirement 7: Frame Data Preparation

**User Story:** As a chart renderer, I want validated observations aligned to a requested frame timeline, so that animation behaviour is consistent across chart types.

#### Acceptance Criteria

7.1 WHEN a valid Canonical_Dataset has absent timestamp and series combinations, THE Data_Preparation_Component SHALL accept the Canonical_Dataset.

7.2 WHEN a Frame_Timeline is supplied, THE Data_Preparation_Component SHALL prepare each series independently using time-weighted linear interpolation of its valid Observations.

7.3 WHEN a Frame_Timeline timestamp matches an Observation timestamp for a series, THE Data_Preparation_Component SHALL preserve that Observation's exact value.

7.4 WHEN a Frame_Timeline timestamp falls within an Interior_Gap, THE Data_Preparation_Component SHALL interpolate the series value from its surrounding valid Observations.

7.5 IF a Frame_Timeline timestamp falls before a series' first Observation or after its last Observation, THEN THE Data_Preparation_Component SHALL NOT extrapolate a value.

7.6 WHERE a series has no interpolated value at a Frame_Timeline timestamp, THE Frame_Dataset SHALL mark the series as unavailable at that timestamp.

7.7 IF a Frame_Timeline is empty, contains a naive or non-UTC timestamp, or is not strictly increasing, THEN THE Data_Preparation_Component SHALL report a caller-facing timeline error without adding a source Validation_Issue.

7.8 THE Data_Preparation_Component SHALL NOT reorder a Frame_Timeline.

7.9 WHEN a series contains exactly one Observation, THE Frame_Dataset SHALL mark that series available only at the Observation's exact timestamp.

### Requirement 8: Preparation Boundaries

**User Story:** As a developer, I want data preparation separated from chart-specific behaviour, so that the canonical dataset remains reusable across chart types.

#### Acceptance Criteria

8.1 THE Data_Preparation_Component SHALL accept finite negative values without applying chart-specific value restrictions.

8.2 THE Data_Preparation_Component SHALL leave chart-specific validation to the chart components.

8.3 THE Data_Preparation_Component SHALL leave rank smoothing to chart rendering.
### Requirement 9: CLI Validation Command

**User Story:** As a CLI user, I want to validate a Canonical_CSV without starting a render, so that I can check input data and collect diagnostics directly.

#### Acceptance Criteria

9.1 THE DataReels project SHALL expose a `datareels` console command with a `validate` subcommand that accepts one Canonical_CSV path.

9.2 WHEN validation succeeds, THE CLI SHALL write a summary containing the Observation, distinct series, and distinct timestamp counts to standard output and return exit status zero.

9.3 WHEN validation succeeds and an Error_Report destination was supplied, THE CLI SHALL NOT create or truncate that destination.
