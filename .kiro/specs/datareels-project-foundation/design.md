# Design Document

## Overview

This design establishes DataReels as a Python 3.15 project with a `src` layout, uv-managed local environments, locked runtime and development dependencies, quality tooling, and a Lambda-compatible ARM64 container image. The image installs runtime dependencies from `uv.lock` and copies the source tree directly. It does not build or contain a wheel or source distribution.

The runtime dependency set includes pandas, matplotlib, pydantic, and boto3. It excludes `bar-chart-race` and its legacy pandas and matplotlib constraints. Chart rendering, data ingestion, FFmpeg integration, the Lambda handler, image publishing, and deployment are separate features.

## Key Decisions

| Concern | Decision | Rationale and alternatives |
| --- | --- | --- |
| Python | Python 3.15, declared as `>=3.15` | Uses the newest stable Python supported by Lambda and the selected tooling. Lambda provides the ARM64 base image, and current pandas, matplotlib, NumPy, pydantic, mypy, and Ruff releases support Python 3.15. |
| Local environment and dependencies | uv | Creates `.venv`, installs dependencies, maintains `uv.lock`, and runs quality commands. |
| Development dependencies | uv `dev` dependency group | Keeps development tools out of the Lambda image. |
| Runtime dependencies | pandas, matplotlib, pydantic 2+, and boto3 | Supports the planned data, rendering, configuration, and S3 workflows. |
| Boto3 packaging | Bundle the locked boto3 in `/var/task` | Lambda already includes boto3, but bundling the locked version keeps S3 behavior deterministic across local development, CI, and the container image. The duplicate package is an accepted trade-off for reproducibility. |
| Renderer | Internal implementation, specified separately | Avoids `bar-chart-race`. Start with bar races behind a narrow interface and add other chart types when specified. |
| Dependency versions | Compatible constraints in `pyproject.toml`, exact resolution in `uv.lock` | Avoids legacy pins while keeping local and container environments reproducible. |
| Local package installation | Hatchling through uv | Supports editable local installation without producing wheel or sdist artifacts in local validation, CI, or the container build. |
| Container runtime | AWS Lambda Python 3.15 ARM64 base image | Provides Python, the Lambda runtime interface client, and a consistent deployment runtime. |
| Container dependency installation | Multi-stage Docker build with uv export | Installs locked runtime dependencies into the Lambda task root. The final image has no uv, development dependencies, or build tools. |
| Wheel and sdist artifacts | Not produced | Docker is the deployment artifact. `uv build` and `python -m build` are not part of local or CI validation. |
| Formatting and linting | Ruff | Handles formatting, import sorting, and linting in one tool. Configuration lives in `pyproject.toml`, as supported by the [Ruff documentation](https://docs.astral.sh/ruff/configuration). |
| Static typing | mypy in strict mode | Types the first-party renderer directly instead of wrapping an untyped third-party renderer. |
| Tests | pytest | Provides discovery, strict configuration checks, and clear failure output. |
| Test watching | pytest-watcher | Runs `ptw .` for local reruns on Python and `pyproject.toml` changes without making CI depend on a watcher. |
| Coverage | coverage.py through pytest-cov | Measures statement and branch coverage with a terminal report and fails `test:cov` below 80 percent combined coverage. Explicit failure-path and visual tests remain necessary. |
| Architecture testing | Defer import-linter to the first module-bearing feature | The foundation has only one package, so there are no meaningful boundaries to enforce. [Import Linter](https://import-linter.readthedocs.io/en/stable/) provides forbidden, layers, independence, private-module, and acyclic contracts for future renderer and Lambda boundaries. |
| Editor defaults | `.editorconfig` | Gives editors consistent encoding, line endings, whitespace, and indentation without adding a project dependency. Ruff remains responsible for Python formatting. |
| Task execution | poethepoet through uv | Keeps named commands in `pyproject.toml` and uses `uv run poe` without a Makefile or separate task configuration. [Poe the Poet](https://poethepoet.natn.io/) supports uv and sequential task references. |
| License | MIT with SPDX metadata | Uses `license = "MIT"` and `license-files = ["LICENSE"]`, following [PyPA license metadata guidance](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/#license-and-license-files). |
| CI shape | Separate lint, test, and build jobs plus one Build status job | Runs only for pull requests targeting `main`. The aggregate `Build status` job is the only branch-ruleset check and fails on any non-success result, including skipped or cancelled jobs. |
| Action references | Version tags instead of commit hashes | Uses readable tags such as `actions/checkout@v7.0.1`, as requested for maintainability. |
| Shared CI setup | Local composite action | `.github/actions/setup-python-uv/action.yml` uses setup-python with `.python-version`, setup-uv with cache, and `uv sync --locked`; lint and test share it, while the image build installs no Python dependencies. |
| Dependency updates | Dependabot with grouped Actions and uv PRs | Mirrors the standard weekly Sunday 08:00 Europe/London schedule, seven-day cooldown, `chore` commit prefix, and `dependencies` label. Uses one uv group because Dependabot's uv support does not reliably separate production and development dependency groups. |
| Community files | Standard GitHub templates adapted to DataReels | Uses the project's issue, pull request, contribution, and Contributor Covenant conventions with Python/uv commands and DataReels-specific fields. Security-policy work stays in its dedicated spec. |

Hatchling 1.27 or later is required for the standardized license fields. The [Hatch metadata documentation](https://hatch.pypa.io/dev/config/metadata/) describes these fields.

## Architecture

```mermaid
flowchart LR
    Developer[Developer] --> UV[uv]
    UV --> Venv[Python 3.15 .venv]
    UV --> Lock[uv.lock]
    Venv --> Quality[Ruff, mypy, and pytest]

    Lock --> DockerBuilder[Docker dependency stage]
    DockerBuilder --> Export["uv export --frozen --no-dev"]
    Export --> Install["uv pip install --target /var/task"]
    Install --> Image[Lambda ARM64 runtime image]
    Source[src/datareels] --> Image

    GitHub[Pull request targeting main] --> CI[ARM64 CI jobs]
    CI --> CIQuality[Formatting, linting, types, and tests]
    CI --> CIImage[Build Linux ARM64 image]
    CIImage -. No registry push or deployment .-> End[Workflow completes]
```

### Repository Layout

```text
.
├── .github/
│   ├── ISSUE_TEMPLATE/
│   │   ├── bug_report.yml
│   │   └── feature_request.yml
│   ├── actions/
│   │   └── setup-python-uv/
│   │       └── action.yml
│   ├── workflows/
│   │   └── build.yml
│   └── dependabot.yml
├── .dockerignore
├── .editorconfig
├── .gitattributes
├── .gitignore
├── .python-version
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md
├── Dockerfile
├── LICENSE
├── README.md
├── pyproject.toml
├── uv.lock
├── src/
│   └── datareels/
│       └── __init__.py
└── tests/
    └── test_package.py
```

`.python-version` contains `3.15`. `src/datareels/__init__.py` contains only package-level documentation at this stage. The Dockerfile has no handler `CMD` until the Lambda handler feature is specified. `tests/test_package.py` verifies that the installed package can be imported.

## Components and Interfaces

### Project Metadata and Tool Configuration

`pyproject.toml` remains the source of truth for runtime dependencies, development dependencies, local installation, and tool settings.

```toml
[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[project]
name = "datareels"
version = "0.1.0"
description = "Generate short-form videos from data."
readme = "README.md"
requires-python = ">=3.15"
license = "MIT"
license-files = ["LICENSE"]
dependencies = [
    "boto3",
    "matplotlib",
    "pandas",
    "pydantic>=2.0",
]

[dependency-groups]
dev = [
    "mypy",
    "poethepoet",
    "pytest",
    "pytest-cov",
    "pytest-watcher",
    "ruff",
]

[tool.hatch.build.targets.wheel]
packages = ["src/datareels"]

[tool.ruff]
target-version = "py315"
line-length = 88

[tool.ruff.lint]
select = ["E4", "E7", "E9", "F", "I", "B", "UP"]

[tool.mypy]
python_version = "3.15"
strict = true
files = ["src", "tests"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = ["--strict-config", "--strict-markers"]

[tool.coverage.run]
branch = true
source = ["datareels"]

[tool.coverage.report]
show_missing = true
skip_covered = true
fail_under = 80

[tool.pytest-watcher]
now = true
clear = true
patterns = ["*.py", "pyproject.toml"]

[tool.poe.tasks]
format = "ruff format src tests"
"format:check" = "ruff format --check src tests"
lint = "ruff check src tests"
"lint:fix" = "ruff check --fix src tests"
"type:check" = "mypy"
test = "pytest"
"test:watch" = "ptw ."
"test:cov" = "pytest --cov=datareels --cov-report=term-missing --cov-report=json:coverage.json"
check = ["format:check", "lint", "type:check", "test:cov"]
build = "docker buildx build --platform linux/arm64 -t datareels:local ."
validate = ["check", "build"]
```

The Hatchling configuration supports `uv sync` and editable local installation only. It is not an instruction to build or publish wheels. There are no exact pandas or matplotlib pins in `pyproject.toml`; `uv.lock` records direct and transitive versions for local development and Docker builds.

### Local Development Interface

The README documents these setup commands:

```bash
uv python install 3.15
uv sync
```

`uv sync` creates `.venv`, installs the locked runtime dependencies and `dev` group, and installs DataReels in editable mode. The first sync writes `uv.lock` if it does not exist.

The documented task-runner commands are:

| Purpose | Command | Result |
| --- | --- | --- |
| Format source and tests | `uv run poe format` | Rewrites Python files |
| Verify formatting | `uv run poe format:check` | Checks without modifying files |
| Lint source and tests | `uv run poe lint` | Reports lint violations |
| Apply safe lint fixes | `uv run poe lint:fix` | Modifies Python files |
| Check static types | `uv run poe type:check` | Runs mypy |
| Run tests | `uv run poe test` | Runs pytest without coverage |
| Watch tests locally | `uv run poe test:watch` | Reruns pytest on Python or `pyproject.toml` changes until stopped |
| Run tests with coverage | `uv run poe test:cov` | Runs pytest and prints statement and branch coverage; writes `coverage.json` |
| Run all quality checks | `uv run poe check` | Runs formatting verification, linting, typing, and coverage-enabled tests in sequence |
| Build the Lambda image | `uv run poe build` | Builds the local ARM64 image |
| Run complete local validation | `uv run poe validate` | Runs `check`, then `build` |
| Refresh the dependency lock | `uv lock` | Updates `uv.lock` |

`uv run` synchronizes the environment before invoking Poe. Poe executes each command in the project environment, and its sequence tasks stop on the first failure. CI invokes individual quality tasks so failures remain visible in separate workflow steps.

### Lambda Container Image

The Dockerfile follows the locked multi-stage pattern in the [uv Lambda guide](https://docs.astral.sh/uv/guides/integration/aws-lambda/), with the source copied directly instead of installing a wheel.

```dockerfile
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM public.ecr.aws/lambda/python:3.15-arm64 AS builder

ENV UV_COMPILE_BYTECODE=1
ENV UV_NO_INSTALLER_METADATA=1
ENV UV_LINK_MODE=copy

WORKDIR /build

COPY pyproject.toml uv.lock README.md LICENSE ./

RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-workspace -o requirements.txt && \
    uv pip install --target /var/task -r requirements.txt

FROM public.ecr.aws/lambda/python:3.15-arm64

ENV MPLBACKEND=Agg
ENV MPLCONFIGDIR=/tmp/matplotlib

COPY --from=builder /var/task /var/task
COPY src/datareels /var/task/datareels
```

The first stage supplies only the uv binary. The builder resolves no new versions: `uv export --frozen` reads the committed lock. `--no-dev` excludes Ruff, mypy, poethepoet, pytest, pytest-cov, and pytest-watcher. `--no-emit-workspace` prevents the local project from being installed as a package. The final stage copies runtime dependencies and source, so it contains no uv, wheel, sdist, tests, or dependency cache.

`MPLBACKEND=Agg` selects matplotlib's non-interactive backend for Lambda. `MPLCONFIGDIR=/tmp/matplotlib` keeps matplotlib's cache in Lambda's writable temporary storage rather than the read-only home directory.

The image does not define `CMD` yet. The Lambda handler feature will add the handler module and `CMD`. The renderer feature will add FFmpeg and fonts required for MP4 output.

`.dockerignore` excludes:

```text
.git
.venv
.kiro
.mypy_cache
.pytest_cache
.ruff_cache
.coverage
.coverage.*
coverage.json
htmlcov
coverage.xml
__pycache__
build
dist
outputs
tests
data/local
.env
.env.*
*.mp4
*.mov
*.webm
```

`pyproject.toml`, `uv.lock`, `README.md`, `LICENSE`, and `src/datareels` remain in the build context because the Dockerfile needs them.

### Repository Hygiene

`.gitignore` covers:

- Virtual environments: `.venv/` and `venv/`.
- Python outputs: `__pycache__/`, `*.py[cod]`, and `*.egg-info/`.
- Tool caches: `.mypy_cache/`, `.pytest_cache/`, and `.ruff_cache/`.
- Coverage outputs: `.coverage`, `.coverage.*`, `coverage.json`, `htmlcov/`, and `coverage.xml`.
- Build outputs: `build/` and `dist/`.
- Local secrets and settings: `.env` and `.env.*`, with an exception for `.env.example`.
- Generated media: `*.mp4`, `*.mov`, `*.webm`, and `outputs/`.
- Temporary local input data: `data/local/`.
- macOS metadata: `.DS_Store`.
- Kiro local execution state: `.kiro/specs/**/tasks.meta.json`, `.kiro/sessions/`, `.kiro/cache/`, `.kiro/logs/`, and `.kiro/**/*.local.*`.

The patterns do not exclude all CSV, JSON, image, or sample-data files. Curated fixtures and examples remain possible to commit intentionally.

### Kiro Spec Sharing

Kiro specs are version-controlled project artifacts, so the repository keeps the human-readable documents and stable spec identity while excluding execution state:

| File or directory | Version-control decision |
| --- | --- |
| `.kiro/specs/<feature>/requirements.md` | Commit; shared requirements and review history. |
| `.kiro/specs/<feature>/design.md` | Commit; shared technical decisions. |
| `.kiro/specs/<feature>/tasks.md` | Commit; shared task breakdown and completion state. |
| `.kiro/specs/<feature>/.config.kiro` | Commit; stable spec identifier and workflow type. |
| `.kiro/specs/<feature>/tasks.meta.json` | Ignore; local execution IDs, chat sessions, timestamps, and property-test results. |
| `.kiro/sessions/`, `.kiro/cache/`, `.kiro/logs/`, and `*.local.*` | Ignore; machine-local state and diagnostics. |

Shared `.kiro/steering/`, `.kiro/hooks/`, or other team configuration can be committed after review, but it is not part of this foundation. Credentials and machine-specific settings must stay out of version control.

`.gitattributes` establishes repository-wide behavior:

```gitattributes
* text=auto eol=lf
*.png binary
*.jpg binary
*.jpeg binary
*.gif binary
*.webp binary
*.mp4 binary
*.mov binary
*.webm binary
*.mp3 binary
*.wav binary
*.pdf binary
*.zip binary
*.gz binary
```

### Editor Defaults

`.editorconfig` provides editor-level defaults before language-specific formatting runs:

```editorconfig
root = true

[*]
charset = utf-8
end_of_line = lf
insert_final_newline = true
trim_trailing_whitespace = true

[*.py]
indent_style = space
indent_size = 4

[*.{json,toml,yml,yaml}]
indent_style = space
indent_size = 2

[*.md]
trim_trailing_whitespace = false

[Dockerfile]
indent_style = space
indent_size = 4
```

Markdown trailing whitespace is preserved for authors who use hard line breaks. Editors without built-in EditorConfig support may need an EditorConfig extension; this is editor setup, not a project dependency. Ruff remains the authoritative Python formatter.

### License

`LICENSE` contains the standard MIT License with:

```text
Copyright (c) 2026 DataReels contributors
```

The README links to `LICENSE` and identifies the project as MIT-licensed. Python source files do not require license headers. Distribution metadata uses the SPDX expression and `license-files` field.

### Continuous Integration Workflow

`.github/actions/setup-python-uv/action.yml` contains the shared setup used by the lint and test jobs:

```yaml
name: Set up Python and uv
description: Install the pinned Python version, uv, and locked project dependencies.

runs:
  using: composite
  steps:
    - name: Set up Python
      uses: actions/setup-python@v7.0.0
      with:
        python-version-file: .python-version

    - name: Install uv
      uses: astral-sh/setup-uv@v10.4.0
      with:
        version: latest-known
        require-checksums: true
        enable-cache: true
        cache-dependency-glob: uv.lock

    - name: Install locked dependencies
      shell: bash
      run: uv sync --locked
```

`.github/workflows/build.yml` runs only for pull requests targeting `main`. Separate lint, test, and build jobs feed one aggregate `Build status` job, which is the only check the branch ruleset needs to require.

```yaml
name: Build

on:
  pull_request:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  lint:
    name: Lint
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 10
    steps:
      - name: Check out repository
        uses: actions/checkout@v7.0.1

      - name: Set up Python and uv
        uses: ./.github/actions/setup-python-uv

      - name: Verify formatting
        run: uv run --locked poe format:check

      - name: Lint
        run: uv run --locked poe lint

      - name: Check static types
        run: uv run --locked poe type:check

  test:
    name: Test
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 10
    permissions:
      contents: read
      pull-requests: write
    steps:
      - name: Check out repository
        uses: actions/checkout@v7.0.1

      - name: Set up Python and uv
        uses: ./.github/actions/setup-python-uv

      - name: Run tests with coverage
        run: uv run --locked poe test:cov

      - name: Comment coverage on pull request
        if: ${{ !cancelled() && github.event_name == 'pull_request' }}
        continue-on-error: true
        uses: actions/github-script@v8
        with:
          script: |
            const fs = require("fs");
            const marker = "<!-- datareels-coverage -->";

            if (!fs.existsSync("coverage.json")) {
              core.warning("coverage.json was not generated");
              return;
            }

            const totals = JSON.parse(fs.readFileSync("coverage.json", "utf8")).totals;
            const percent = (covered, total) =>
              total === 0 ? "100.00" : (covered * 100 / total).toFixed(2);
            const statements = percent(totals.covered_lines, totals.num_statements);
            const branches = percent(totals.covered_branches, totals.num_branches);
            const combined = totals.percent_covered.toFixed(2);
            const body = [
              marker,
              "## Coverage",
              "",
              `**${combined}% combined statement/branch coverage** (minimum 80%).`,
              "",
              "| Statements | Branches |",
              "| ---: | ---: |",
              `| ${statements}% | ${branches}% |`,
            ].join("\n");

            const { owner, repo } = context.repo;
            const issue_number = context.issue.number;
            const comments = await github.paginate(github.rest.issues.listComments, {
              owner,
              repo,
              issue_number,
              per_page: 100,
            });
            const existing = comments.find((comment) => comment.body?.includes(marker));

            if (existing) {
              await github.rest.issues.updateComment({
                owner,
                repo,
                comment_id: existing.id,
                body,
              });
            } else {
              await github.rest.issues.createComment({
                owner,
                repo,
                issue_number,
                body,
              });
            }

  build:
    name: Build
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 15
    steps:
      - name: Check out repository
        uses: actions/checkout@v7.0.1

      - name: Set up Docker Buildx
        uses: docker/setup-buildx-action@v3

      - name: Build Lambda image
        uses: docker/build-push-action@v6
        with:
          context: .
          platforms: linux/arm64
          push: false
          tags: datareels:ci

  build-status:
    name: Build status
    if: ${{ always() }}
    needs: [lint, test, build]
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 5
    permissions:
      contents: read
      actions: read
    steps:
      - name: Summarise job results
        continue-on-error: true
        env:
          GH_TOKEN: ${{ github.token }}
          REPOSITORY: ${{ github.repository }}
          RUN_ID: ${{ github.run_id }}
        shell: bash
        run: |
          set -euo pipefail
          {
            echo "## Build results"
            echo
            echo "| Job | Result |"
            echo "| --- | --- |"
            gh api "repos/$REPOSITORY/actions/runs/$RUN_ID/jobs" --paginate \
              --jq '.jobs[] | select(.name != "Build status") | "| \(.name) | \(.conclusion // .status) |"'
          } >> "$GITHUB_STEP_SUMMARY"

      - name: Check job results
        env:
          RESULTS: ${{ join(needs.*.result, ' ') }}
        shell: bash
        run: |
          set -euo pipefail
          for result in $RESULTS; do
            if [[ "$result" != "success" ]]; then
              echo "::error::A required job finished with '$result'"
              exit 1
            fi
          done
```

Direct pushes do not run the workflow. The lint, test, and build jobs run independently and feed `Build status`. The shared setup action uses `actions/setup-python` with `.python-version`, then setup-uv and `uv sync --locked`; lint and test reuse it. The build job checks out the repository and builds the image without installing Python, uv, or project dependencies. The summary step is best-effort and cannot change the result. The final result check treats failed, cancelled, and skipped upstream jobs as failures, so `Build status` is the only required branch-ruleset check.

The test job writes `coverage.json` and creates or updates one coverage comment identified by a hidden marker. Fork and Dependabot pull requests may receive a read-only token; the comment step uses `continue-on-error`, so a comment failure does not affect the test result. Only the test job receives `pull-requests: write`, and only `Build status` receives `actions: read`.

The workflow references actions by version tag instead of commit hash to match the project's maintenance preference. The `ubuntu-26.04-arm` runner builds the image natively without QEMU. There is no ECR login, registry push, Lambda deployment, image upload, wheel, or sdist.

### Dependency Update Automation

`.github/dependabot.yml` mirrors the project's standard grouped update policy:

```yaml
version: 2

updates:
  - package-ecosystem: "github-actions"
    directories:
      - "/"
      - "/.github/actions/*"
    open-pull-requests-limit: 10
    schedule:
      interval: "weekly"
      day: sunday
      time: "08:00"
      timezone: "Europe/London"
    cooldown:
      default-days: 7
    commit-message:
      prefix: "chore"
      include: "scope"
    labels:
      - "dependencies"
    groups:
      github-actions:
        patterns:
          - "*"

  - package-ecosystem: "uv"
    directory: "/"
    open-pull-requests-limit: 10
    schedule:
      interval: "weekly"
      day: sunday
      time: "08:00"
      timezone: "Europe/London"
    cooldown:
      default-days: 7
      semver-major-days: 14
    commit-message:
      prefix: "chore"
      include: "scope"
    labels:
      - "dependencies"
    groups:
      python-dependencies:
        patterns:
          - "*"
```

The `github-actions` entry covers both workflow files and the local composite action. The `uv` entry updates `pyproject.toml` and `uv.lock`; there is no separate `pip` entry.

The uv group intentionally contains all Python updates. Dependabot's uv support does not reliably honor production/development `dependency-type` grouping, so the npm-style split would be misleading. The group still avoids one pull request per package.

Dependabot pull requests target `main` and therefore pass through the same `Build status` gate. Coverage comments remain best-effort because Dependabot receives a read-only token. There is no auto-merge or auto-approval.

### Community Contribution Files

The repository includes standard GitHub contribution files adapted to DataReels:

| File | Contents |
| --- | --- |
| `.github/PULL_REQUEST_TEMPLATE.md` | Summary, change-type labels, contributing-guide link, `uv run poe validate` check, tests, and documentation checklist. |
| `.github/ISSUE_TEMPLATE/bug_report.yml` | Required description, reproduction steps, DataReels version or commit, Python/runtime environment, and optional logs. |
| `.github/ISSUE_TEMPLATE/feature_request.yml` | Required problem and proposed solution, plus optional alternatives. |
| `CONTRIBUTING.md` | Fork/branch/pull-request workflow, Python 3.15 and uv setup, task-runner commands, labels, review process, and test/coverage expectations. |
| `CODE_OF_CONDUCT.md` | Contributor Covenant 2.1 with a DataReels enforcement link. |
| `README.md` | Contributing and Issues sections linking to `CONTRIBUTING.md` and the DataReels issue tracker, plus the MIT license reference. |

The change-type labels remain `bug`, `enhancement`, `breaking-change`, `security`, `documentation`, `dependencies`, `chore`, and `ignore-for-release`. Release automation is not configured, so the source project's release instructions are omitted. Security-policy files are intentionally left to the dedicated security spec.

Repository links use `https://github.com/LukeHackett/data-reels`. If the eventual repository slug differs, these links must be updated.

### Future Renderer and Lambda Handler Constraints

The next feature specs should preserve these decisions:

- Keep the chart renderer inside DataReels initially. Start with bar races behind a narrow renderer interface and add line or pie charts when their behavior is defined.
- Add import-linter architecture contracts with the first renderer or handler modules. Keep configuration and domain code independent of rendering and AWS adapters, prevent rendering from importing the Lambda entry point or S3 adapter, and reject dependency cycles. Do not add the tool to the skeleton before those boundaries exist.
- Use pydantic models for job configuration, with a discriminated union for chart-specific settings when multiple chart types exist.
- Add FFmpeg and fonts to the Docker image for MP4 encoding. Matplotlib does not provide an encoder by itself.
- Add a Lambda handler module and Dockerfile `CMD` in the handler feature.
- Keep image publishing and deployment separate from this validation workflow. A future deployment workflow can authenticate to ECR with OIDC and least-privilege IAM permissions.

## Data Models

There are no application data models in this foundation. The structured configuration consists of:

| Model | Contents |
| --- | --- |
| Project metadata | Distribution name, version, Python requirement, runtime dependencies, development dependency group, README, and MIT license metadata. |
| Dependency lock | Exact direct and transitive dependency versions resolved by uv. |
| Tool configuration | Ruff target and rules, mypy strictness and input paths, pytest discovery and strict options, coverage branch/report settings, pytest-watcher behavior, Poe task definitions, and Hatchling editable-install package selection. |
| Container definition | Lambda ARM64 base image, locked dependency export, runtime task-root installation, and source copy. |
| Workflow triggers | Pull requests targeting `main` only; direct pushes do not run the workflow. |
| Shared CI setup | Local composite action that installs Python from `.python-version`, uv with cache, and locked project dependencies for lint/test. |
| Dependency update configuration | GitHub Actions and uv ecosystems, weekly schedule, cooldowns, pull request limits, grouping, labels, and commit-message style. |
| Validation results | Process exit statuses from dependency installation, quality checks, tests, the ARM64 image build, the aggregate Build_Status result, and best-effort coverage comments. |

## Error Handling

The foundation relies on command exit statuses rather than custom error-handling code.

| Failure | Result |
| --- | --- |
| Dependency resolution or installation fails | uv exits non-zero and the local command or CI job fails. |
| `uv.lock` is missing or inconsistent | `uv sync --locked` or `uv export --frozen` fails instead of silently updating the lock. |
| Formatting differs from Ruff output | `ruff format --check` exits non-zero. A developer runs `ruff format src tests` and reviews the changes. |
| Lint rule fails | `ruff check` exits non-zero and identifies the file and rule. |
| Type checking fails | mypy exits non-zero and reports the type error. |
| Test collection or execution fails | pytest exits non-zero. |
| Combined statement and branch coverage is below 80 percent | `test:cov` exits non-zero, and CI fails when it runs that task. |
| Docker dependency installation fails | The image build exits non-zero and CI fails. |
| Docker source copy or final-stage assembly fails | The image build exits non-zero and CI fails. |
| A CI step fails | GitHub marks the job failed. No publishing or deployment step exists. |
| Coverage comment cannot be written | The comment step fails without affecting the test job or Build_Status because it is best-effort. |
| An upstream job fails, is cancelled, or is skipped | Build_Status runs and fails its explicit result check. |

No failure is converted into a successful status, and the workflow does not use `continue-on-error`.

## Testing Strategy

### Automated Tests

The initial pytest suite contains one smoke test:

```python
def test_package_can_be_imported() -> None:
    import datareels

    assert datareels is not None
```

This test verifies that the package is installed and discoverable through the `src` layout. Future feature tests will sit alongside it under `tests/`.

### Local and CI Validation

The implementation is complete when these checks pass:

1. `uv run --locked poe format:check`
2. `uv run --locked poe lint`
3. `uv run --locked poe type:check`
4. `uv run --locked poe test:cov`
5. `uv run --locked poe build`

`uv run --locked poe check` runs the first four checks in sequence. `uv run --locked poe validate` runs those checks and then builds the image. `uv run poe test:watch` is local-only and is not used in CI.

`test:cov` fails when combined statement and branch coverage is below 80 percent and writes `coverage.json` for the pull-request coverage comment. The foundation may report 100 percent because it contains only an import smoke test, which is not a meaningful measure of future feature coverage. Coverage does not establish rendering correctness. Feature specs must still require explicit tests for validation failures, malformed input, S3 and FFmpeg error paths, and visual or golden-frame rendering behavior.

The Docker build must complete without producing or installing a wheel or source distribution. CI runs the same quality checks and builds the same ARM64 image definition.

### Property-Based Testing

Property-based testing is not applicable to this foundation. The behavior consists of repository structure, declarative tool configuration, locked dependency resolution, process exit statuses, and a package-import smoke test. Future data transformations and configuration validation may justify property-based tests, but those behaviors are outside this spec.

## Requirements Coverage

| Requirements | Design coverage |
| --- | --- |
| 1.1-1.4 | `pyproject.toml`, distribution metadata, Python 3.15 requirement, `src/datareels`, and `tests`. |
| 2.1-2.2 | Documented uv setup and locked runtime/development dependency installation. |
| 2.3, 2.6 | `.gitignore` rules for environments, caches, outputs, local settings, generated media, temporary local data, and Kiro execution/local state while retaining shareable specs. |
| 2.4-2.5 | `.gitattributes` line-ending and binary handling plus `.editorconfig` editor defaults. |
| 3.1-3.4 | Development dependency group with formatting, linting, typing, testing, test watching, coverage, and Poe task execution; centralized tool and task configuration; documented commands; native non-zero command exits. |
| 4.1-4.5 | pytest discovery, package-import smoke test, local file-watching test reruns, terminal and JSON coverage reporting, and the 80 percent coverage gate. |
| 5.1-5.20 | Pull-request-only triggers; separate lint, test, and build jobs on ARM64; shared Python/uv setup action for lint/test; lean image-only build job; least-privilege permissions; native image build; best-effort sticky coverage comments; aggregate Build_Status with explicit non-success checks and result summary; tagged action versions; no publishing or deployment. |
| 6.1-6.3 | README setup, task-runner command reference including watch and the 80 percent coverage gate, image-build instructions, PR-only job structure, Build_Status gate, and CI/publishing behavior. |
| 7.1-7.3 | MIT `LICENSE`, SPDX and license-file metadata, and README license identification. |
| 8.1-8.5 | pandas, matplotlib, pydantic 2+, and boto3 runtime dependencies; Python 3.15-compatible constraints; no `bar-chart-race`; committed `uv.lock`; no legacy pandas or matplotlib pins. |
| 9.1-9.8 | Dockerfile and `.dockerignore`, Lambda ARM64 base, multi-stage uv dependency export/install, runtime dependencies and source in the task root, excluded development/cache/coverage artifacts, no wheel/sdist production, and headless matplotlib with a writable `/tmp` cache. |
| 10.1-10.11 | Version 2 Dependabot configuration for GitHub Actions and uv, local action directories, weekly Europe/London schedule, pull request limits, cooldowns, grouped updates, commit style, labels, and no duplicate pip entry. |
| 11.1-11.9 | Pull request template, bug and feature issue forms, DataReels-specific contribution guide, Contributor Covenant, and README Contributing/Issues/License links with project commands and coverage expectations. |