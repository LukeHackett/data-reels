# Design Document

## Overview

This design hardens DataReels' GitHub Actions supply chain and code-scanning posture with four changes:

1. A `Security` workflow (`.github/workflows/security.yml`) that runs zizmor over the repository's workflows and Ruff over the Python source, then uploads both SARIF reports to GitHub code scanning.
2. A zizmor configuration (`.github/zizmor.yml`) that accepts the repository's version-tag pinning convention and suppresses the one audit that conflicts with it.
3. Workflow and shell linting (actionlint and shellcheck) in the existing Build workflow's lint job.
4. A `SECURITY.md` policy plus README documentation of the security checks.

### Key decisions

- **Ruff SARIF is included.** Ruff is DataReels' Python linter and already gates every pull request through `poe lint` in the Build workflow, so the upload adds reporting, not detection. The job is deliberately report-only and is skipped on the weekly schedule. The configured rule set (`E4`, `E7`, `E9`, `F`, `I`, `B`, `UP`) is correctness and style rather than security, a deliberate trade-off accepted in exchange for persistent code-scanning history and pull request annotations.
- **Ruff needs a path rewrite before upload.** Ruff writes absolute `file://` URIs such as `file:///home/runner/work/data-reels/data-reels/src/datareels/__init__.py`. The job strips the workspace prefix so code scanning can match findings to repository files.
- **The Security workflow is not part of the `Build status` required check.** The foundation specification makes `Build status` the only required check, and that stays unchanged. Security findings surface in the Security tab and as pull request annotations; a failing Security run is visible without being added to the branch ruleset.
- **Version tags remain the pinning convention.** Requirement 5.17 of the foundation specification requires Version_Tag_Reference pins, so the zizmor `unpinned-uses` audit is configured to accept them rather than disabled.
- **Fix `artipacked` in the Build workflow rather than suppress it.** The three existing checkout steps persist credentials, which zizmor flags as low-severity findings. None of the jobs needs a git credential, so `persist-credentials: false` is safe and keeps the Security workflow's baseline clean.
- **`ubuntu-latest` runs the Security workflow.** The audit does not build the Lambda image, so it does not need the ARM64 target runner used by the Build workflow.

## Architecture

```mermaid
flowchart TD
    PR[Pull request to main] --> SEC[Security workflow]
    PUSH[Push to main] --> SEC
    SCHED[Weekly schedule: Sunday 08:00 Europe/London] --> SEC
    SEC --> ZIZ[zizmor job: contents read, security-events write]
    ZIZ -->|SARIF category: zizmor| CS[GitHub code scanning / Security tab]
    SEC -->|pull request and push events only| RUFFJOB[Ruff SARIF job]
    RUFFJOB -->|normalize paths, SARIF category: ruff| CS

    PR --> BUILD[Build workflow]
    BUILD --> LINT[Lint job]
    LINT --> RUFF[format:check, ruff, mypy]
    LINT --> AL[actionlint: workflow files]
    LINT --> SC[shellcheck: local action scripts]
    LINT -->|job result| BS[Build status]
```

The Security workflow runs on pull requests, on pushes to `main` so findings attach to the default branch, and weekly so newly released zizmor audits are applied to existing workflow files without a code change. The Ruff SARIF job is skipped for scheduled events because a schedule introduces no code change to lint. The Build workflow keeps its pull-request-only trigger.

## Components and Interfaces

### 1. Security workflow (`.github/workflows/security.yml`)

Covers Requirements 1.1–1.6, 2.1–2.5, and 7.1–7.8.

```yaml
name: Security
on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  schedule:
    # Weekly, so new zizmor audits can flag existing workflows without a code change.
    - cron: "0 8 * * 0" # Every Sunday at 08:00
      timezone: "Europe/London"
permissions: {}
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
jobs:
  zizmor:
    name: Zizmor
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      contents: read
      security-events: write
    steps:
      - name: Checkout repository
        uses: actions/checkout@v7.0.1
        with:
          persist-credentials: false
      - name: Run zizmor
        uses: zizmorcore/zizmor-action@v0.9.2
  ruff-sarif:
    name: Ruff code scanning
    # Scheduled runs only re-audit workflows, so there is nothing new for Ruff to report.
    if: ${{ github.event_name != 'schedule' }}
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      contents: read
      security-events: write
    steps:
      - name: Checkout repository
        uses: actions/checkout@v7.0.1
        with:
          persist-credentials: false
      - name: Set up Python and uv
        uses: ./.github/actions/setup-python-uv
      - name: Ruff SARIF report
        # The Build workflow already gates on Ruff, so only the report matters here.
        continue-on-error: true
        run: uv run --locked ruff check --output-format sarif --output-file ruff.sarif src tests
      # Ruff writes absolute file:// URIs, which code scanning cannot match to repository files.
      - name: Make Ruff SARIF paths relative
        if: ${{ !cancelled() && hashFiles('ruff.sarif') != '' }}
        run: |
          set -euo pipefail
          jq --arg root "file://$GITHUB_WORKSPACE/" '
            walk(if type == "object" and ((.uri? | type) == "string") then .uri |= ltrimstr($root) else . end)
          ' ruff.sarif > ruff.relative.sarif
          mv ruff.relative.sarif ruff.sarif
      - name: Publish Ruff SARIF report
        if: ${{ !cancelled() && hashFiles('ruff.sarif') != '' }}
        uses: github/codeql-action/upload-sarif@v4.39.7
        with:
          sarif_file: ruff.sarif
          category: ruff
```

Interface notes:

- `permissions: {}` at workflow level denies all token scopes by default; each job opts back into exactly `contents: read` and `security-events: write` (1.4, 1.5, 7.3).
- `zizmorcore/zizmor-action@v0.9.2` defaults `advanced-security` to `true`, so it runs zizmor in SARIF mode and uploads the report through `github/codeql-action/upload-sarif` with `category: zizmor` (2.2, 2.3). No separate upload step is needed.
- The action defaults `inputs` to `.`, which collects workflow files, local actions, and Dependabot configuration. `online-audits` stays enabled so audits such as known-vulnerable-actions and ref-confusion use the GitHub API with the workflow token.
- `persist-credentials: false` removes the checkout token from the local git config; zizmor receives the token through the action's `token` input instead.
- The zizmor job has no event condition, so scheduled runs re-audit existing workflows (2.4).
- The `ruff-sarif` job runs `uv run --locked ruff check` through the shared `setup-python-uv` action, so it uses the Ruff version pinned in `uv.lock` and the same `src tests` targets as `poe lint` (7.1, 7.4).
- `continue-on-error: true` keeps the job successful when Ruff reports findings, because the Build workflow already gates on them. The following steps still run and publish the report (7.7).
- Ruff writes absolute `file://` URIs, so the `jq` step strips `file://$GITHUB_WORKSPACE/` and leaves repository-relative paths that code scanning can match to files (7.5). The upload uses `category: ruff` to keep the results separate from zizmor (7.6).
- The `ruff-sarif` job is skipped for scheduled events, so the weekly run only performs the zizmor audit (7.2).

### 2. Zizmor configuration (`.github/zizmor.yml`)

Covers Requirements 3.1–3.4.

```yaml
rules:
  unpinned-uses:
    config:
      policies:
        # Allow version tags (e.g. actions/checkout@v7.0.1) instead of requiring commit SHAs.
        "*": ref-pin
  self-repository:
    ignore:
      # Prefer "uses: $/…" once actionlint supports it (rhysd/actionlint#711, #780).
      # Until then actionlint rejects "$/" and fails the Build workflow, so both workflows keep "./…".
      - build.yml
      - security.yml
```

Interface notes:

- The action auto-discovers `.github/zizmor.yml`, so no `config` input is needed.
- `unpinned-uses` with the `ref-pin` policy accepts every Version_Tag_Reference while still rejecting branch references such as `@main` (3.2).
- `self-repository` is suppressed for `build.yml` and `security.yml` only, because both reference `./.github/actions/setup-python-uv` and actionlint does not yet accept the `$/` alternative (3.3). No other audit is disabled or reconfigured (3.4).

### 3. Build workflow lint additions (`.github/workflows/build.yml`)

Covers Requirements 4.1–4.5.

The lint job gains two steps after the existing format, lint, and type checks:

```yaml
      - name: Lint GitHub Actions workflows
        if: ${{ !cancelled() }}
        uses: raven-actions/actionlint@v2.3.0
      - name: Lint shell scripts
        if: ${{ !cancelled() }}
        shell: bash
        run: |
          set -euo pipefail
          shopt -s nullglob
          scripts=(.github/actions/*/*.sh)
          if ((${#scripts[@]} == 0)); then
            echo "No shell scripts to lint."
            exit 0
          fi
          shellcheck "${scripts[@]}"
```

Interface notes:

- `if: ${{ !cancelled() }}` makes both checks run even when an earlier lint step failed, so one run reports every problem (4.4). A failure still fails the lint job, which fails `Build status` through the existing result check (4.3).
- actionlint is referenced by Version_Tag_Reference (4.5). It validates workflow files and the expressions inside `run:` steps.
- The shellcheck step uses `nullglob` and an explicit empty-array check because DataReels currently has no `.sh` files under `.github/actions`. A bare `shellcheck .github/actions/*/*.sh` would pass the unmatched glob through and fail. The guard exits successfully today and starts linting automatically when a local action adds a script (4.2).
- `raven-actions/actionlint` downloads the actionlint binary and runs it against `.github/workflows`; it needs only `contents: read`, which the lint job already has.

### 4. Security policy (`SECURITY.md`)

Covers Requirements 5.1–5.4.

```markdown
# Security Policy
## Supported Versions
Only the latest release receives security fixes.
## Reporting a Vulnerability
Please do not open a public issue.
Report vulnerabilities privately through
[GitHub's private vulnerability reporting](https://github.com/LukeHackett/data-reels/security/advisories/new).
We aim to acknowledge reports within 7 days and to share a plan for a fix or mitigation within 30 days.
```

The link uses the DataReels repository path. The acknowledgement and planning targets are stated as aims, not guarantees.

### 5. README updates

Covers Requirements 6.1–6.2.

- The Continuous integration section gains a short paragraph describing the `Security` workflow: it runs on pull requests, pushes to `main`, and weekly on Sunday at 08:00 Europe/London; zizmor audits the workflows; the Ruff job uploads lint findings with a `ruff` category; both reports appear in code scanning; and actionlint and shellcheck run in the lint job.
- A Security section links to `SECURITY.md` for private vulnerability reporting.

### 6. Build workflow checkout hardening (`.github/workflows/build.yml`)

Covers Requirement 8.1.

Each of the three `actions/checkout@v7.0.1` steps in the lint, test, and build jobs gains the same setting used by the Security workflow:

```yaml
      - name: Check out repository
        uses: actions/checkout@v7.0.1
        with:
          persist-credentials: false
```

Interface notes:

- This clears the three `artipacked` findings that zizmor reports against the current Build workflow, so the Security workflow starts from a clean baseline rather than suppressing them.
- The lint and build jobs do not use git credentials after checkout. The test job's coverage comment authenticates through the `actions/github-script` token input, not through the local git config, so removing persisted credentials does not change its behaviour.
- The change is limited to the checkout steps; job permissions, triggers, and the `Build status` gate remain unchanged.

## Data Models

This feature adds no application data model. Its machine-readable artifacts are:

- **SARIF 2.1.0 reports**: produced by the zizmor action and by Ruff, then uploaded with categories `zizmor` and `ruff`. Code scanning uses the categories to keep the two scanners' results separate. Ruff's report is path-normalized from absolute `file://` URIs to repository-relative paths before upload.
- **Zizmor configuration**: the `rules` mapping shown above, consumed by zizmor at start-up. Invalid configuration fails the zizmor job before any upload.
- **Workflow trigger metadata**: the `github` context fields used by the concurrency group (`github.workflow`, `github.ref`, `github.event_name`).

## Error Handling

- **zizmor findings**: the action exits non-zero and the Security job fails. Because the Security workflow is separate from `Build status`, this does not block merging through the ruleset; the findings remain visible in the Security tab and as pull request annotations. This is deliberate and documented in the README.
- **SARIF upload failure**: if code scanning is unavailable or not enabled for the repository, the upload step fails and the job fails visibly rather than silently succeeding. Enabling code scanning is a one-time repository prerequisite.
- **Fork pull requests**: GitHub issues a read-only token to `pull_request` runs from forks, so `security-events: write` is unavailable and the upload cannot succeed. The workflow does not special-case forks. Same-repository and Dependabot pull requests are unaffected; a failed security upload does not affect `Build status`.
- **Invalid zizmor configuration**: zizmor exits with a configuration error, the job fails, and no SARIF is uploaded.
- **actionlint or shellcheck failure**: the lint job fails, and `Build status` fails through its existing result check, blocking the merge.
- **Checkout credential hardening**: no job relies on persisted git credentials, so adding `persist-credentials: false` does not change checkout, dependency installation, Docker builds, or the coverage comment. Any regression appears as a failed Build workflow job and is caught by the end-to-end pull request check.
- **No shell scripts present**: the shellcheck step exits successfully with a message, so the lint job does not fail on an empty glob.
- **Ruff findings**: the report step is `continue-on-error`, so findings do not fail the job and the normalized report is still uploaded. The Build workflow's `poe lint` remains the gate that blocks merging.
- **Ruff path normalization failure**: if `jq` cannot process the report, the step fails, no upload occurs, and the job fails visibly.
- **Scheduled runs**: the Ruff job is skipped; no checkout credentials are persisted, so a scheduled run fails only if the zizmor audit itself fails.

## Testing Strategy

This feature is declarative CI configuration and documentation, so property-based testing does not apply. Verification uses static validation, a local zizmor run, and one end-to-end pull request.

1. **Static validation**
   - Run actionlint against `.github/workflows/*.yml` and confirm both workflow files parse.
   - Run shellcheck against any scripts matched by `.github/actions/*/*.sh`; with none present, confirm the guarded step exits 0.
   - Parse both workflow files as YAML and confirm `permissions: {}` on the Security workflow, the job-level permissions, the schedule cron and timezone, the concurrency expressions, and that every `actions/checkout` step sets `persist-credentials: false`.
2. **Local zizmor and Ruff verification**
   - Run zizmor locally (for example `uvx zizmor@1.33.1 .`) from the repository root so `.github/zizmor.yml` is discovered.
   - Confirm zero findings, proving that version-tag pins, the local action references, and the `persist-credentials: false` checkouts are accepted and that the new `security.yml` itself passes the audits.
   - Run `uv run --locked ruff check --output-format sarif --output-file /tmp/ruff.sarif src tests`, confirm the file is produced, and confirm the `jq` expression in the workflow converts the absolute `file://` URIs to repository-relative paths.
3. **End-to-end pull request verification**
   - Open a pull request and confirm the Security workflow runs, both jobs succeed, and `zizmor` and `ruff` analyses appear under code scanning via `gh api repos/LukeHackett/data-reels/code-scanning/analyses`.
   - Confirm the Build workflow's lint job runs actionlint and shellcheck and that `Build status` still passes.
   - Temporarily introduce a workflow issue on a scratch branch (for example an `actions/checkout@main` reference) and confirm zizmor reports it, then discard the branch.
   - Temporarily introduce a Ruff violation on a scratch branch and confirm the Ruff report is still uploaded, the job succeeds, and the finding appears under code scanning, then discard the branch.
4. **Post-merge verification**
   - After merging, confirm the push-to-`main` Security run completes and the Security tab shows both the zizmor and Ruff analyses.
   - Confirm `SECURITY.md` renders and its private reporting link resolves.
   - The weekly schedule cannot be triggered on demand; verify the cron expression and timezone by inspection and rely on the first scheduled run.
5. **Regression checks**
   - Confirm the Build workflow still runs only for pull requests and that its lint, test, build, and `Build status` jobs behave as before.
   - Confirm the Test job still creates or updates the coverage comment after checkout credential hardening, noting that a read-only fork or Dependabot token remains a best-effort case.
   - Confirm Dependabot configuration is unchanged.

## Requirements Traceability

| Requirement | Design component |
| --- | --- |
| 1.1–1.6 | Security workflow triggers, empty top-level permissions, job permissions, concurrency |
| 2.1–2.5 | zizmor job using `zizmorcore/zizmor-action@v0.9.2`, SARIF upload, scheduled execution, runner and timeout |
| 3.1–3.4 | `.github/zizmor.yml` with `ref-pin` policy and `self-repository` ignores for `build.yml` and `security.yml` |
| 4.1–4.5 | actionlint and guarded shellcheck steps in the Build lint job |
| 5.1–5.4 | `SECURITY.md` |
| 6.1–6.2 | README Continuous integration and Security sections |
| 7.1–7.8 | `ruff-sarif` job with locked Ruff, path normalization, `ruff` category upload, and report-only behaviour |
| 8.1 | `persist-credentials: false` on every Build workflow checkout |
