# Requirements Document

## Introduction

DataReels will generate short-form videos from user-provided data and run in AWS Lambda through a Docker image. This specification covers the initial project foundation: Python project metadata, uv-based dependency management, core runtime dependencies, a Lambda-compatible container image, version-control hygiene, MIT licensing, code-quality tooling, tests, documentation, and GitHub Actions validation. Chart rendering, data ingestion, FFmpeg integration, video generation, Lambda handlers, and image publishing or deployment are outside this specification's scope and will be covered by separate specifications. Wheel and source-distribution artifacts are not part of the foundation workflow.

## Glossary

- **DataReels**: The Python application and repository being established by this specification.
- **Development_Environment**: An isolated Python 3.15 virtual environment managed by uv and containing DataReels, its Runtime_Dependencies, and its development dependencies.
- **Runtime_Dependencies**: The pandas, matplotlib, pydantic, and boto3 libraries used by DataReels data and video workflows.
- **Dependency_Lock**: The `uv.lock` file that records the exact resolved dependency versions for DataReels.
- **Validation_Suite**: The collection of formatting verification, linting, static type checking, and automated tests used to validate DataReels.
- **Container_Image**: The Linux ARM64 Docker image built from the AWS Lambda Python 3.15 base image, DataReels source, and locked Runtime_Dependencies.
- **CI_Workflow**: The pull-request-only GitHub Actions workflow in `.github/workflows/build.yml` that validates DataReels and builds the Container_Image without publishing or deploying it.
- **Dependabot_Configuration**: The `.github/dependabot.yml` file that controls GitHub Actions and uv dependency updates.
- **Build_Status**: The aggregate GitHub Actions job named `Build status` that evaluates the lint, test, and build job results and serves as the only required branch-ruleset check.
- **Coverage_Comment**: The single sticky pull request comment that reports combined statement and branch coverage.

## Requirements

### Requirement 1: Python Project Structure

**User Story:** As a developer, I want a conventional Python project structure and package metadata, so that DataReels can be installed locally and copied consistently into the Container_Image.

#### Acceptance Criteria

1.1 THE DataReels project SHALL declare its package metadata and local installation configuration in a `pyproject.toml` file.

1.2 THE DataReels project SHALL declare `datareels` as its distribution name.

1.3 THE DataReels project SHALL declare Python 3.15 as its minimum supported Python version.

1.4 THE DataReels project SHALL use a `src/datareels` source layout for importable code and a `tests` directory for automated tests.

### Requirement 2: Local Development Environment

**User Story:** As a developer, I want a documented uv workflow and locked dependencies, so that I can reproduce the project environment without affecting other Python projects.

#### Acceptance Criteria

2.1 THE DataReels project SHALL document how to install uv and use it to create a Python 3.15 virtual environment.

2.2 WHEN a developer sets up DataReels, THE DataReels project SHALL support installing the locked Runtime_Dependencies and development dependencies through uv.

2.3 THE DataReels repository SHALL exclude virtual environments, Python caches, tool caches, build outputs, local environment files, generated media, and temporary local data files from version control.

2.4 THE DataReels repository SHALL include a `.gitattributes` file that normalizes text file line endings and identifies common media and archive formats as binary.

2.5 THE DataReels repository SHALL include an `.editorconfig` file that defines UTF-8 encoding, LF line endings, final newlines, and language-appropriate indentation for supported text files.

2.6 THE DataReels repository SHALL exclude Kiro execution history and local workspace state from version control while retaining shareable spec documents and stable spec configuration.

### Requirement 3: Code Quality Tooling

**User Story:** As a developer, I want consistent automated quality checks, so that formatting, linting, type errors, and test failures are detected before changes are merged.

#### Acceptance Criteria

3.1 THE DataReels project SHALL declare development dependencies for code formatting, linting, static type checking, automated testing, test watching, coverage measurement, and task execution.

3.2 WHERE a selected tool supports configuration in `pyproject.toml`, THE DataReels project SHALL keep that tool's configuration in `pyproject.toml`.

3.3 THE DataReels project SHALL provide named task-runner commands for code formatting, formatting verification, linting, static type checking, automated testing, test watching, coverage reporting, Container_Image building, and running all local validation.

3.4 IF any check in the Validation_Suite fails, THEN THE DataReels project SHALL return a non-zero exit status.

### Requirement 4: Automated Test Validation

**User Story:** As a developer, I want automated tests to run locally and in CI, so that broken code is detected consistently before an image is built.

#### Acceptance Criteria

4.1 WHEN a developer runs the documented test command, THE DataReels project SHALL discover and execute automated tests in the `tests` directory.

4.2 THE DataReels test suite SHALL verify that the `datareels` package can be imported.

4.3 WHEN a developer runs the `test:watch` task, THE DataReels project SHALL rerun automated tests when Python source or test files change until the developer stops the task.

4.4 WHEN a developer or the CI_Workflow runs the `test:cov` task, THE DataReels project SHALL measure statement and branch coverage for the `datareels` package, display a terminal coverage report, and write a JSON coverage report to `coverage.json`.

4.5 IF the combined statement and branch coverage measured by `test:cov` is below 80 percent, THEN THE `test:cov` task SHALL return a non-zero exit status.

### Requirement 5: GitHub Actions Automation

**User Story:** As a maintainer, I want separate pull-request checks and one aggregate gate, so that failures are easy to locate and the main branch requires only one stable status check.

#### Acceptance Criteria

5.1 WHEN a pull request targeting the main branch is opened, updated, or reopened, THE CI_Workflow SHALL run.

5.2 THE CI_Workflow SHALL NOT run for direct pushes to the main branch.

5.3 THE CI_Workflow SHALL use Python 3.15 on a GitHub-hosted Ubuntu ARM64 runner.

5.4 WHEN the lint job or test job runs, THE CI_Workflow SHALL use the shared setup action to set up Python 3.15 and install the locked Runtime_Dependencies and development dependencies with uv.

5.5 THE lint job SHALL execute formatting verification, linting, and static type checking.

5.6 THE test job SHALL execute automated tests with coverage.

5.7 THE build job SHALL build the Container_Image for Linux ARM64 without pushing it to a registry.

5.8 THE CI_Workflow SHALL request read access to repository contents.

5.9 THE CI_Workflow SHALL grant `pull-requests: write` only to the test job and `actions: read` only to the Build_Status job.

5.10 THE CI_Workflow SHALL NOT publish distributions or container images, create releases, deploy Lambda functions, or require registry credentials.

5.11 WHERE the GitHub token permits pull request comments, THE test job SHALL create or update a single Coverage_Comment containing combined statement and branch coverage.

5.12 IF the Coverage_Comment cannot be created or updated, THEN THE CI_Workflow SHALL continue without failing the test job or the Build_Status job.

5.13 THE CI_Workflow SHALL provide a Build_Status job that depends on the lint, test, and build jobs and can be used as the only required branch-ruleset check.

5.14 IF any job required by the Build_Status job finishes with a result other than success, THEN THE Build_Status job SHALL fail.

5.15 WHEN the lint, test, and build jobs finish in any state, THE Build_Status job SHALL run and evaluate their results.

5.16 THE Build_Status job SHALL write a summary of upstream job results to the workflow run.

5.17 THE CI_Workflow SHALL reference GitHub Actions by version tag rather than commit hash.

5.18 THE CI_Workflow SHALL use one shared composite action to set up Python and uv for the lint and test jobs.

5.19 THE shared setup action SHALL read the Python version from `.python-version`, enable the uv cache, and install the locked dependencies.

5.20 THE build job SHALL NOT install Python, uv, or project dependencies.

### Requirement 6: Developer Documentation

**User Story:** As a new contributor, I want concise setup, validation, and image-build instructions, so that I can reproduce the project's checks without guessing commands.

#### Acceptance Criteria

6.1 THE DataReels project SHALL provide a README containing the Python 3.15 and uv prerequisites, virtual environment setup, and locked dependency installation instructions.

6.2 THE DataReels project SHALL document the task-runner commands for formatting, linting, static type checking, testing, test watching, coverage reporting, Container_Image building, and running all local validation in the README, including the 80 percent coverage threshold.

6.3 THE DataReels project SHALL document that the CI_Workflow runs only for pull requests, uses separate lint, test, and build jobs, exposes the Build_Status job as the single required check, and builds the Container_Image without publishing distributions or container images and without deploying Lambda functions.

### Requirement 7: License Declaration

**User Story:** As a maintainer and prospective user, I want DataReels to declare its license clearly, so that contributors and users can understand the terms for using and modifying the project.

#### Acceptance Criteria

7.1 THE DataReels project SHALL include a `LICENSE` file containing the full MIT License text.

7.2 THE DataReels project SHALL declare the MIT License and reference the `LICENSE` file in its `pyproject.toml` metadata.

7.3 THE DataReels project SHALL identify the MIT License in the README.

### Requirement 8: Runtime Dependencies and Locked Resolution

**User Story:** As a developer, I want explicit runtime libraries and reproducible dependency resolution, so that local development and Lambda image builds use compatible versions without legacy renderer constraints.

#### Acceptance Criteria

8.1 THE DataReels project SHALL declare pandas, matplotlib, pydantic version 2 or later, and boto3 as Runtime_Dependencies in `pyproject.toml`.

8.2 THE DataReels project SHALL use Runtime_Dependencies constraints that support Python 3.15.

8.3 THE DataReels project SHALL NOT depend on `bar-chart-race`.

8.4 THE DataReels repository SHALL contain a Dependency_Lock generated by uv.

8.5 THE DataReels project SHALL allow compatible pandas and matplotlib releases to be resolved in the Dependency_Lock rather than pinning legacy releases in `pyproject.toml`.

### Requirement 9: Lambda Container Image

**User Story:** As a maintainer, I want a reproducible Lambda-compatible Docker image, so that DataReels runs with the same Python version and locked dependencies locally and in AWS without distributing wheels.

#### Acceptance Criteria

9.1 THE DataReels project SHALL include a Dockerfile and `.dockerignore` for building the Container_Image.

9.2 THE Container_Image SHALL use the AWS Lambda Python 3.15 ARM64 base image.

9.3 THE Dockerfile SHALL use a multi-stage build that separates locked dependency installation from the final runtime image.

9.4 WHEN the Container_Image is built, THE build process SHALL install Runtime_Dependencies from the Dependency_Lock through uv without building a wheel or source distribution.

9.5 THE Container_Image SHALL contain the locked Runtime_Dependencies and DataReels source under the Lambda task root.

9.6 THE Container_Image SHALL exclude development dependencies, the uv executable, dependency caches, coverage outputs, tests, local environment files, temporary local data, and generated media.

9.7 THE DataReels project SHALL NOT produce wheel or source-distribution artifacts as part of local validation or the CI_Workflow.

9.8 THE Container_Image SHALL configure matplotlib for headless operation and direct its runtime cache to writable temporary storage.
### Requirement 10: Dependency Update Automation

**User Story:** As a maintainer, I want grouped, scheduled dependency updates with a cooldown period, so that routine updates arrive in a predictable batch and the branch ruleset can validate them through the same Build_Status gate.

#### Acceptance Criteria

10.1 THE Dependabot_Configuration SHALL use configuration version 2.

10.2 THE Dependabot_Configuration SHALL define a `github-actions` update entry covering the repository root and the `/.github/actions/*` local action directories.

10.3 THE Dependabot_Configuration SHALL define a `uv` update entry for the repository root so that `pyproject.toml` and `uv.lock` are updated.

10.4 THE Dependabot_Configuration SHALL schedule each update entry weekly on Sunday at 08:00 in the Europe/London timezone.

10.5 THE Dependabot_Configuration SHALL set the open pull request limit to 10 for each update entry.

10.6 THE Dependabot_Configuration SHALL set a default cooldown of seven days for each update entry.

10.7 THE Dependabot_Configuration SHALL set a semver-major cooldown of 14 days for uv updates.

10.8 THE Dependabot_Configuration SHALL set the commit message prefix to `chore` and include the dependency scope for each update entry.

10.9 THE Dependabot_Configuration SHALL apply the `dependencies` label to each update entry.

10.10 THE Dependabot_Configuration SHALL group all GitHub Actions updates into one group and all uv updates into one group.

10.11 THE Dependabot_Configuration SHALL NOT define a `pip` update entry because DataReels uses uv.
### Requirement 11: Community Contribution Files

**User Story:** As a contributor or maintainer, I want standard pull request, issue, contribution, and conduct files, so that contributions arrive with the information needed to review them and follow the project's workflow.

#### Acceptance Criteria

11.1 THE DataReels repository SHALL include a pull request template with a summary, change-type labels, and a contribution checklist.

11.2 THE DataReels repository SHALL include a bug report issue form that requires a problem description, reproduction steps, DataReels version or commit, and runtime environment.

11.3 THE DataReels repository SHALL include a feature request issue form covering the problem, proposed solution, and alternatives considered.

11.4 THE DataReels repository SHALL include a `CONTRIBUTING.md` that documents the fork and branch workflow, Python and uv setup, task-runner commands, pull request labels, review process, and coverage expectations.

11.5 THE DataReels repository SHALL include a `CODE_OF_CONDUCT.md` based on Contributor Covenant 2.1 with a DataReels enforcement contact.

11.6 THE community contribution files SHALL reference DataReels and its commands rather than the source template project's name, packages, or commands.

11.7 THE DataReels issue forms SHALL be valid GitHub issue forms with a name, description, labels, and body.

11.8 THE pull request template checklist SHALL reference `uv run poe validate`.
11.9 THE README SHALL include Contributing and Issues sections that link to `CONTRIBUTING.md` and the DataReels issue tracker.