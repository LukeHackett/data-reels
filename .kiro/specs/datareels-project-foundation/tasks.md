# Implementation Plan

## Overview

This plan creates the DataReels Python 3.15 foundation with uv-managed dependencies and a Lambda-compatible ARM64 Docker image. It does not produce wheels or source distributions. It also does not implement the chart renderer, data ingestion, FFmpeg integration, Lambda handler, video generation, image publishing, or deployment. Tasks 1 through 5 establish independent repository files, tasks 6 and 7 add the container and documentation, task 8 validates the local toolchain and lock, task 9 adds GitHub Actions, and task 10 performs the final integration check. Tasks 11 through 14 refine the workflow into separate pull-request jobs with a single Build_Status gate and a sticky coverage comment. Tasks 15 and 16 extract shared CI setup into a local composite action and validate the final workflow. Tasks 17 and 18 add grouped Dependabot updates for GitHub Actions and uv. Tasks 19 and 20 add the standard community contribution files. Task 21 adds the README community links. Task 22 separates shareable Kiro spec files from local execution state.

## Tasks

- [x] 1. Create `.python-version` and `pyproject.toml` with Python 3.15, the `datareels` distribution metadata, Hatchling configuration for editable local installation only, pandas/matplotlib/pydantic/boto3 runtime dependencies, a uv `dev` group containing mypy/poethepoet/pytest/pytest-cov/pytest-watcher/ruff, MIT license metadata, Ruff/mypy/pytest/coverage/pytest-watcher configuration, and Poe tasks for formatting, linting, type checking, testing, test watching, coverage, Lambda image building, and aggregate validation. Enforce 80 percent combined statement and branch coverage through coverage configuration. Do not add `bar-chart-race`, legacy pandas/matplotlib pins, or wheel-building commands. _Requirements: 1.1, 1.2, 1.3, 1.4, 3.1, 3.2, 3.3, 4.5, 7.2, 8.1, 8.2, 8.3, 8.5_
- [x] 2. Create `src/datareels/__init__.py` and `tests/test_package.py`, including a pytest smoke test that verifies the installed `datareels` package can be imported. _Requirements: 1.4, 4.1, 4.2_
- [x] 3. Create `.gitignore` with the designed exclusions for virtual environments, Python and tool caches, coverage outputs, build outputs, local environment files, generated media, temporary local data, and macOS metadata. _Requirements: 2.3_
- [x] 4. Create `.gitattributes` with LF normalization and binary handling for the designed media and archive formats, and create `.editorconfig` with UTF-8, LF, final-newline, whitespace, and language-appropriate indentation defaults. _Requirements: 2.4, 2.5_
- [x] 5. Create `LICENSE` containing the full MIT License text with `Copyright (c) 2026 DataReels contributors`. _Requirements: 7.1_
- [x] 6. Create `Dockerfile` and `.dockerignore` using a multi-stage AWS Lambda Python 3.15 ARM64 image, uv export/install from `uv.lock` into `/var/task`, a direct copy of `src/datareels`, `MPLBACKEND=Agg`, and `MPLCONFIGDIR=/tmp/matplotlib`. Exclude development dependencies, uv, caches, coverage outputs, tests, local data, and generated media from the final image, and do not build a wheel or sdist. _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8_
- [x] 7. Create `README.md` with Python 3.15 and uv prerequisites, `uv python install 3.15` and `uv sync` setup, the `uv run poe` commands including `format:check`, `lint`, `lint:fix`, `type:check`, `test`, `test:watch`, `test:cov`, `check`, `build`, and `validate`, lockfile behavior, the 80 percent combined statement/branch coverage threshold, CI behavior without image publishing or Lambda deployment, and MIT license identification. _Requirements: 2.1, 2.2, 3.3, 4.3, 4.4, 4.5, 6.1, 6.2, 6.3, 7.3_
- [x] 8. Checkpoint: install uv if needed, install Python 3.15 through uv, run `uv sync` to create `.venv` and `uv.lock`, run `uv run --locked poe check` to execute quality checks and coverage-enabled tests, and confirm that `test:watch` is available for local reruns and the 80 percent coverage gate is configured. Confirm that no wheel or source-distribution artifact is required. _Requirements: 2.1, 2.2, 3.4, 4.1, 4.2, 4.3, 4.4, 4.5, 8.4, 9.7_
- [x] 9. Create `.github/workflows/ci.yml` with pull-request and main-branch triggers, pinned checkout and setup-uv actions, an Ubuntu ARM64 runner, Python 3.15 setup, uv caching, `uv sync --locked`, individual Poe `format:check`, `lint`, `type:check`, and `test:cov` tasks, Buildx setup, a native ARM64 Docker image build with `push: false`, read-only repository permissions, and no QEMU, wheel, sdist, ECR, or deployment steps. _Requirements: 4.4, 4.5, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9_
- [x] 10. Checkpoint: review the completed repository against the design, run `uv run --locked poe validate`, and confirm that the image definition and CI workflow contain no wheel/sdist generation, image push, registry credentials, or Lambda deployment behavior. _Requirements: 3.3, 3.4, 4.1, 4.2, 4.3, 4.4, 4.5, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 6.1, 6.2, 6.3, 7.1, 7.2, 7.3, 8.1, 8.2, 8.3, 8.4, 8.5, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8_

- [x] 11. Update the `test:cov` task in `pyproject.toml` to write `coverage.json` alongside the terminal report, keep coverage outputs ignored by Git and Docker, and verify the task passes the 80 percent gate. _Requirements: 2.3, 4.4, 4.5_
- [x] 12. Rename `.github/workflows/ci.yml` to `.github/workflows/build.yml` and replace the single validation job with separate lint, test, and build jobs. Make the workflow pull-request-only, use the Ubuntu ARM64 runner and tagged action versions, keep the image build native and unpublished, and grant only the required job-level permissions. _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.17_
- [x] 13. Add a best-effort sticky Coverage_Comment step to the test job and a `Build status` job that depends on lint, test, and build, always evaluates their results, writes a job-result summary, and fails on any non-success result. _Requirements: 5.11, 5.12, 5.13, 5.14, 5.15, 5.16_
- [x] 14. Update README documentation for the pull-request-only workflow, separate jobs, Build_Status ruleset gate, coverage comment behavior, and tagged action versions, then run `uv run --locked poe validate` and inspect the final workflow for publishing, deployment, QEMU, and wheel/sdist regressions. _Requirements: 3.4, 4.4, 4.5, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 5.12, 5.13, 5.14, 5.15, 5.16, 5.17, 6.1, 6.2, 6.3, 9.7_

- [x] 15. Create `.github/actions/setup-python-uv/action.yml` as a composite action using `actions/setup-python@v7.0.0` with `.python-version`, `astral-sh/setup-uv@v10.4.0` with cache settings, and `uv sync --locked`. Update the lint and test jobs to use the local action after checkout, remove their duplicated setup steps, and keep Python/uv/dependency installation out of the build job. _Requirements: 5.4, 5.7, 5.17, 5.18, 5.19, 5.20_
- [x] 16. Update README documentation for the shared setup action and run `uv run --locked poe validate`, then inspect the final workflow to confirm the build job installs no Python dependencies and no publishing, deployment, QEMU, or wheel/sdist regressions were introduced. _Requirements: 5.4, 5.7, 5.18, 5.19, 5.20, 6.1, 6.2, 6.3, 9.7_

- [x] 17. Create `.github/dependabot.yml` with version 2, grouped GitHub Actions updates covering `/` and `/.github/actions/*`, grouped uv updates for the repository root, weekly Sunday 08:00 Europe/London scheduling, a 10-PR limit per entry, seven-day default cooldowns, a 14-day uv major-version cooldown, `chore` commit prefixes with scope, and the `dependencies` label. Use one uv group rather than production/development dependency-type groups, do not add a `pip` entry, and document the policy in README.md. _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10, 10.11_
- [x] 18. Checkpoint: parse and inspect `.github/dependabot.yml` against the design, confirm it contains only the intended Actions and uv entries, and run `uv run --locked poe validate` to confirm the new configuration does not affect the application checks or image build. _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10, 10.11_

- [x] 19. Create `.github/PULL_REQUEST_TEMPLATE.md`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `CONTRIBUTING.md`, and `CODE_OF_CONDUCT.md` using the design's DataReels-specific content. Use `uv run poe validate` in the PR checklist, adapt contribution guidance to Python 3.15/uv/Docker and the 80 percent coverage gate, retain the standard change labels, use Contributor Covenant 2.1, and ensure no source-project npm commands or names remain. _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8_
- [x] 20. Checkpoint: parse the issue forms as YAML, verify the required community files and DataReels references, check for stale `vite-plugin-build-info-file` or npm-specific content, and run `uv run --locked poe validate` to confirm the repository changes did not affect application checks or the image build. _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8_

- [x] 21. Add Contributing and Issues sections near the bottom of `README.md`, linking to `CONTRIBUTING.md` and the DataReels issue tracker while retaining the MIT license section, then verify the rendered links and run `uv run --locked poe check`. _Requirements: 11.9_

- [x] 22. Update `.gitignore` to exclude `tasks.meta.json`, Kiro sessions/caches/logs, and local Kiro state while leaving `.kiro/specs/<feature>/requirements.md`, `design.md`, `tasks.md`, and `.config.kiro` trackable, then verify the decisions with `git check-ignore` and `git status --short --ignored`. _Requirements: 2.6_

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 0,
      "tasks": ["1", "2", "3", "4", "5"]
    },
    {
      "id": 1,
      "tasks": ["6", "7"]
    },
    {
      "id": 2,
      "tasks": ["8"]
    },
    {
      "id": 3,
      "tasks": ["9"]
    },
    {
      "id": 4,
      "tasks": ["10"]
    },
    {
      "id": 5,
      "tasks": ["11", "12"]
    },
    {
      "id": 6,
      "tasks": ["13"]
    },
    {
      "id": 7,
      "tasks": ["14"]
    },
    {
      "id": 8,
      "tasks": ["15"]
    },
    {
      "id": 9,
      "tasks": ["16"]
    },
    {
      "id": 10,
      "tasks": ["17"]
    },
    {
      "id": 11,
      "tasks": ["18"]
    },
    {
      "id": 12,
      "tasks": ["19"]
    },
    {
      "id": 13,
      "tasks": ["20"]
    },
    {
      "id": 14,
      "tasks": ["21"]
    },
    {
      "id": 15,
      "tasks": ["22"]
    }
  ]
}
```

## Notes

- This plan covers the project foundation and container-image build validation only. Chart rendering, other chart types, data ingestion, FFmpeg integration, the Lambda handler, video generation, image publishing, and deployment require separate specifications.
- The renderer should remain an internal DataReels module initially. Start with bar races behind a narrow renderer interface, then add line or pie charts only after their data and animation requirements are defined.
- The image does not define a Lambda `CMD` yet. The handler feature will add the handler module and command. The renderer feature will add FFmpeg and fonts.
- Property-based tests are intentionally omitted from this foundation because the work is declarative configuration and process-level validation. Future data transformations and pydantic job models should be evaluated for property-based testing in their own specs.
- The GitHub Actions workflow runs only for pull requests targeting `main`. The `Build status` job is the single required branch-ruleset check, and the coverage comment is best-effort for tokens without comment permission. Local task validation does not push code, images, or deployments.