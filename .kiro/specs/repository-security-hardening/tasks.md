# Implementation Plan

## Overview

This plan adds the zizmor and Ruff SARIF jobs in a new Security workflow, the zizmor configuration, actionlint and shellcheck checks in the Build workflow, checkout credential hardening in the Build workflow, the security policy, and README documentation, then verifies the setup locally and through a pull request. Tasks are ordered so all configuration files exist before the local validation checkpoint, and end-to-end verification happens after the local checks pass.

## Tasks

- [x] 1. Create the zizmor configuration
  - Create `.github/zizmor.yml` configuring the `unpinned-uses` audit with the `ref-pin` policy for all actions and suppressing the `self-repository` audit for `build.yml` and `security.yml` only. Include comments explaining the version-tag convention and the actionlint `$/` limitation. Leave all other audits at their defaults.
  - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [x] 2. Create the Security workflow with the zizmor job
  - Create `.github/workflows/security.yml` named `Security`, triggered by pull requests targeting `main`, pushes to `main`, and a weekly schedule at 08:00 on Sunday in Europe/London. Set top-level `permissions: {}` and a concurrency group keyed by workflow and ref that cancels in-progress runs only for pull request events.
  - Add a `zizmor` job on `ubuntu-latest` with a 10-minute timeout and only `contents: read` and `security-events: write`. Check out with `actions/checkout@v7.0.1` and `persist-credentials: false`, then run `zizmorcore/zizmor-action@v0.9.2` with its default SARIF upload.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.1, 2.2, 2.3, 2.4, 2.5_

- [x] 3. Add the Ruff SARIF job to the Security workflow
  - Add a `ruff-sarif` job that runs on `ubuntu-latest` with a 10-minute timeout and only `contents: read` and `security-events: write`, and skips scheduled events with `if: ${{ github.event_name != 'schedule' }}`.
  - Check out with `persist-credentials: false`, set up the project with `./.github/actions/setup-python-uv`, and run `uv run --locked ruff check --output-format sarif --output-file ruff.sarif src tests` with `continue-on-error: true`.
  - Add a `jq` step guarded by `if: ${{ !cancelled() && hashFiles('ruff.sarif') != '' }}` that rewrites absolute `file://$GITHUB_WORKSPACE/` URIs to repository-relative paths in place. Upload the result with `github/codeql-action/upload-sarif@v4.39.7`, the same guard, and `category: ruff`.
  - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8_

- [x] 4. Add actionlint to the Build workflow lint job
  - Add a `Lint GitHub Actions workflows` step after the existing type-check step in `.github/workflows/build.yml`, using `raven-actions/actionlint@v2.3.0` with `if: ${{ !cancelled() }}` so it runs even when an earlier check fails.
  - _Requirements: 4.1, 4.4, 4.5_

- [x] 5. Add shellcheck to the Build workflow lint job
  - Add a `Lint shell scripts` step after actionlint with `if: ${{ !cancelled() }}` and a bash guard that enables `nullglob`, collects `.github/actions/*/*.sh`, exits 0 with a message when no scripts exist, and otherwise runs `shellcheck` on them. A shellcheck failure must fail the lint job.
  - _Requirements: 4.2, 4.3, 4.4_

- [x] 6. Harden the Build workflow checkouts
  - Add `persist-credentials: false` to all three `actions/checkout@v7.0.1` steps in `.github/workflows/build.yml` (lint, test, and build) so zizmor's `artipacked` audit reports no findings. Leave job permissions, triggers, and the `Build status` gate unchanged.
  - _Requirements: 8.1_

- [x] 7. Create the security policy
  - Create `SECURITY.md` at the repository root stating that only the latest release receives security fixes, directing reporters to `https://github.com/LukeHackett/data-reels/security/advisories/new` instead of public issues, and stating aims to acknowledge reports within 7 days and share a fix or mitigation plan within 30 days.
  - _Requirements: 5.1, 5.2, 5.3, 5.4_

- [x] 8. Document the security checks in the README
  - Extend the Continuous integration section to describe the Security workflow triggers, the zizmor audit, the Ruff SARIF upload, the `zizmor` and `ruff` code-scanning categories, and the actionlint and shellcheck steps in the lint job. Add a Security section linking to `SECURITY.md` for private vulnerability reporting.
  - _Requirements: 6.1, 6.2_

- [x] 9. Checkpoint: validate the configuration locally
  - Run actionlint against `.github/workflows/*.yml`, exercise the shellcheck guard, and run zizmor locally from the repository root so `.github/zizmor.yml` is discovered. Confirm zero findings, confirming that version-tag references, local action references, and `persist-credentials: false` checkouts are accepted. Confirm both workflow files parse and that triggers, permissions, concurrency, and job conditions match the design.
  - Run `uv run --locked ruff check --output-format sarif --output-file /tmp/ruff.sarif src tests`, confirm the file is produced, and run the workflow's `jq` expression against it to confirm absolute `file://` URIs become repository-relative paths. Fix any findings before continuing.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3, 3.4, 4.1, 4.2, 4.3, 4.4, 4.5, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 8.1_

- [x] 10. Verify the workflows end to end on a pull request
  - Open a pull request and confirm the Security workflow runs and both jobs succeed. Confirm `zizmor` and `ruff` analyses appear using `gh api repos/LukeHackett/data-reels/code-scanning/analyses`. Confirm the Build lint job runs actionlint and shellcheck, the coverage comment still posts, and `Build status` passes after checkout hardening.
  - _Requirements: 1.1, 2.1, 2.2, 2.3, 2.4, 2.5, 4.1, 4.2, 4.3, 4.4, 4.5, 7.1, 7.3, 7.4, 7.5, 7.6, 7.8, 8.1_

- [x] 11. Confirm zizmor rejects a branch-pinned action
  - On a scratch branch, change one workflow reference to a branch pin such as `actions/checkout@main` and confirm the Security run reports an `unpinned-uses` finding. Discard the scratch branch without merging it.
  - _Requirements: 3.2_

- [x] 12. Confirm Ruff findings are reported without failing the job
  - On a scratch branch, add a Ruff violation such as an unused import under `src`. Confirm the `ruff-sarif` job still succeeds, a `ruff` analysis is uploaded, and the finding appears in code scanning against the correct file path. Discard the scratch branch without merging it.
  - _Requirements: 7.5, 7.6, 7.7_

- [x] 13. Verify behaviour after merging
  - After merging, confirm the push-to-`main` Security run completes and the Security tab shows both the zizmor and Ruff analyses. Confirm `SECURITY.md` renders with a working private reporting link. Verify the weekly cron expression and timezone by inspection and rely on the first scheduled run.
  - _Requirements: 1.2, 1.3, 5.1, 5.2, 5.3, 5.4, 6.1, 6.2_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1", "2", "6", "7"] },
    { "id": 1, "tasks": ["3", "4", "5", "8"] },
    { "id": 2, "tasks": ["9"] },
    { "id": 3, "tasks": ["10"] },
    { "id": 4, "tasks": ["11", "12"] },
    { "id": 5, "tasks": ["13"] }
  ]
}
```

## Notes

- Property-based tests are intentionally omitted: this feature is declarative CI configuration and documentation, so validation uses actionlint, shellcheck, local zizmor and Ruff runs, and end-to-end pull request checks instead.
- Ruff writes absolute `file://` URIs in SARIF. The `jq` normalization step is required for code scanning to link findings to repository files.
- The Ruff job is report-only because the Build workflow's `poe lint` already gates pull requests. Its findings do not block merging through `Build status`.
- Code scanning must be available and enabled on the repository before the SARIF uploads can succeed. A failed upload does not affect `Build status`.
- The Security workflow is not added to the branch ruleset; `Build status` remains the only required check. Findings surface in the Security tab and as pull request annotations.
