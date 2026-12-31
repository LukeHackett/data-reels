# Implementation Plan

## Overview

Implement data preparation in four layers: structured error reporting, CSV validation and canonicalisation, frame preparation, and the CLI adapter. Architecture and property tests are part of the required work, not optional follow-up. Each implementation task should be completed with its focused tests before the next integration checkpoint.

## Tasks

- [x] 1. Development tooling
  - [x] 1.1 Add compatible `archunitpython` and `hypothesis` constraints to the development dependency group and update the locked dependencies. _Requirements: 8.2, 8.3_
  - [x] 1.2 Verify both tools install and run under Python 3.15, and verify the production dependency export excludes both development tools. _Requirements: 8.2, 8.3_

- [x] 2. Error models and reporting
  - [x] 2.1 Implement immutable ValidationIssue and ValidationReport models with stable codes, optional source locations, raw values, and deterministic issue ordering. _Requirements: 5.2, 5.3, 5.4_
  - [x] 2.2 Implement the console reporter with complete issue output, count summary, and standard-error formatting. _Requirements: 5.1, 5.5_
  - [x] 2.3 Implement the six-column CSV error-report writer, including standard quoting, empty optional fields, resolved-path and same-file collision handling, and output-failure diagnostics. _Requirements: 6.2, 6.3, 6.4, 6.5, 6.7, 6.9_
  - [x] 2.4 Add unit tests for console and CSV reporting, including stderr versus stdout, all issue fields, special-character quoting, resolved-path and same-file collisions, and write failures. _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 6.2, 6.3, 6.4, 6.5, 6.7, 6.9_
  - [x] 2.5 Write the property test for Property 9: CSV error reporting round-trips the complete report, with at least 100 generated examples. _Requirements: 6.2, 6.3, 6.4, 6.5_

- [x] 3. CSV ingestion, validation, and canonical data
  - [x] 3.1 Implement the strict standard-library CSV source reader with fixed comma delimiting, UTF-8 and BOM handling, blank-record skipping, row-width validation, additional-column exclusion, physical Source_Line tracking, and structural failure handling. _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 4.1, 4.3_
  - [x] 3.2 Implement in-range UTC timestamp, trimmed series, and whitespace-trimmed strict decimal or scientific floating-point value normalisation with field-level issues and rejection of forbidden numeric notation. _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 8.1_
  - [x] 3.3 Implement aggregate row validation, duplicate detection over all rows with valid timestamp and series keys despite unrelated errors, timestamp-count validation when all timestamps are valid, and the failure gate that blocks downstream processing. _Requirements: 3.1, 3.2, 3.3, 4.2, 4.4_
  - [x] 3.4 Implement deterministic Canonical_Dataset construction with the required column order, unique timestamp and series pairs, and timestamp-then-series sorting. _Requirements: 3.4, 3.5_
  - [x] 3.5 Add unit tests for UTF-8 and BOM handling, blank records, row-width mismatches, strict CSV parsing, structural failures, source lines, all field and numeric-notation rules including surrounding whitespace, additional columns, duplicate groups alongside unrelated errors, timestamp counts, deterministic ordering, and rejection of partial output. _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 3.1, 3.2, 3.3, 3.4, 3.5, 4.1, 4.2, 4.3, 4.4, 8.1_
  - [x] 3.6 Write the property test for Property 1: additional columns do not change canonical observations, with at least 100 generated examples. _Requirements: 1.1, 1.2_
  - [x] 3.7 Write the property test for Property 2: timestamp normalisation preserves the represented instant, with at least 100 generated examples. _Requirements: 2.1, 2.2_
  - [x] 3.8 Write the property test for Property 3: series normalisation changes only surrounding whitespace, with at least 100 generated examples. _Requirements: 2.4_
  - [x] 3.9 Write the property test for Property 4: finite numeric values retain their value after surrounding whitespace is trimmed, with at least 100 generated examples. _Requirements: 2.6, 2.8, 8.1_
  - [x] 3.10 Write the property test for Property 5: validation completely and accurately reports independent field failures, including forbidden numeric notation, with at least 100 generated examples. _Requirements: 2.3, 2.5, 2.7, 2.9, 4.1, 4.2, 4.4, 5.2, 5.3, 5.4_
  - [x] 3.11 Write the property test for Property 6: duplicate detection covers exactly the affected valid-key source rows even when unrelated fields or rows are invalid, with at least 100 generated examples. _Requirements: 3.1, 3.2, 4.2, 4.4_
  - [x] 3.12 Write the property test for Property 7: timestamp-count validation matches distinct timestamp coverage when all timestamp fields are valid, with at least 100 generated examples. _Requirements: 3.3, 4.4_
  - [x] 3.13 Write the property test for Property 8: canonicalisation is deterministic and permutation-invariant, with at least 100 generated examples. _Requirements: 3.4, 3.5_

- [x] 4. Checkpoint validation and reporting
  - [x] 4.1 Run the focused error-reporting and preparation tests, including all completed property tests, and resolve failures before starting frame preparation. _Requirements: 4.2, 4.4_

- [x] 5. Frame data preparation
  - [x] 5.1 Implement FrameTimeline and FrameDataset models with non-empty, strictly increasing UTC timeline validation, caller-facing timeline errors, aligned value frames, and boolean availability frames. _Requirements: 7.2, 7.6, 7.7, 7.8_
  - [x] 5.2 Implement independent per-series, time-weighted linear interpolation using a stable convex combination, with exact observation values, interior-gap filling, no extrapolation, unavailable markers outside observed ranges, and single-observation availability. _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_
  - [x] 5.3 Add unit tests for irregular intervals, multi-series independence, exact timestamps, interior gaps, range boundaries, real zero values, single-observation series, invalid frame timelines, extreme finite values, missing combinations, and frame-order preservation. _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_
  - [x] 5.4 Write the property test for Property 10: frame preparation is independent, exact, and time-weighted without overflow for finite endpoints, with at least 100 generated examples. _Requirements: 7.1, 7.2, 7.3, 7.4_
  - [x] 5.5 Write the property test for Property 11: availability matches the observed range without extrapolation, including single-observation series, with at least 100 generated examples. _Requirements: 7.5, 7.6, 7.9_

- [x] 6. Checkpoint frame preparation
  - [x] 6.1 Run all preparation, reporting, and interpolation tests and resolve failures before connecting the CLI adapter. _Requirements: 7.2, 7.5, 7.6_

- [x] 7. CLI adapter integration
  - [x] 7.1 Add the `datareels` console script and implement the `validate <csv> [--error-report PATH]` command, including console reporting, non-zero failure statuses, output-write failures, same-file protection, successful count summaries on stdout, zero success status, and no report creation or truncation on success. _Requirements: 4.4, 5.1, 5.5, 5.6, 6.1, 6.6, 6.7, 6.8, 6.9, 9.1, 9.2, 9.3_
  - [x] 7.2 Add console-command integration tests for argument handling, captured stdout and stderr, success and failure exit statuses, count summaries, error-report creation, report-write failure, equivalent and linked source-path collisions, no report creation or truncation on success, and prevention of downstream processing after failure. _Requirements: 4.4, 5.1, 5.5, 5.6, 6.1, 6.6, 6.7, 6.8, 6.9, 9.1, 9.2, 9.3_

- [x] 8. Architecture fitness tests
  - [x] 8.1 Add ArchUnitPython tests scanning `src/` for no import cycles, the designed module dependency directions, and forbidden chart, encoder, Matplotlib, and boto3 dependencies from `preparation.py`, `interpolate.py`, and `errors.py`, while allowing the CLI composition root to orchestrate future renderers. _Requirements: 8.2, 8.3_

- [x] 9. Final checkpoint
  - [x] 9.1 Run the complete quality suite, including formatting, linting, strict typing, unit tests, architecture tests, property tests, console-command integration tests, and the coverage gate; confirm development-only tools remain outside the production dependency export. _Requirements: 4.4, 5.6, 6.6, 6.9, 7.6, 8.2, 8.3, 9.1, 9.2, 9.3_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "2.3"] },
    { "id": 3, "tasks": ["2.4", "2.5", "3.1"] },
    { "id": 4, "tasks": ["3.2"] },
    { "id": 5, "tasks": ["3.3"] },
    { "id": 6, "tasks": ["3.4"] },
    { "id": 7, "tasks": ["3.5", "3.6", "3.7", "3.8", "3.9", "3.10", "3.11", "3.12", "3.13"] },
    { "id": 8, "tasks": ["4.1"] },
    { "id": 9, "tasks": ["5.1"] },
    { "id": 10, "tasks": ["5.2"] },
    { "id": 11, "tasks": ["5.3", "5.4", "5.5"] },
    { "id": 12, "tasks": ["6.1"] },
    { "id": 13, "tasks": ["7.1"] },
    { "id": 14, "tasks": ["7.2"] },
    { "id": 15, "tasks": ["8.1"] },
    { "id": 16, "tasks": ["9.1"] }
  ]
}
```
## Notes

Property tests are required regression coverage, not optional tasks. Architecture-test failures should be resolved by restoring the intended dependency direction rather than weakening the rules. No chart rendering, video encoding, or Lambda handler work is part of this plan. Lambda input and error-report size limits must be specified before deployment; local validation is bounded by available memory.
