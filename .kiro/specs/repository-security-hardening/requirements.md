# Requirements Document

## Introduction

This specification covers repository security hardening for DataReels. It adds a dedicated security workflow that audits the repository's GitHub Actions workflows with zizmor, lints Python source with Ruff, and pushes both sets of findings into GitHub code scanning as SARIF reports. It also adds a zizmor configuration that matches the repository's action-pinning convention, workflow and shell linting in the existing build workflow, checkout credential hardening, and a published security policy for private vulnerability reporting. Dependency update automation is already covered by the project foundation specification, so this specification does not change the Dependabot configuration. Container image hardening, Lambda runtime security, and release provenance are outside this specification's scope.

## Glossary

- **DataReels**: The Python application and repository being hardened by this specification.
- **Security_Workflow**: The GitHub Actions workflow in `.github/workflows/security.yml` that audits workflows and publishes findings to Code_Scanning.
- **Build_Workflow**: The pull-request GitHub Actions workflow in `.github/workflows/build.yml` that validates DataReels and builds the Container_Image.
- **Build_Status**: The aggregate job in the Build_Workflow named `Build status` that evaluates the lint, test, and build job results.
- **Zizmor**: The static analysis tool that audits GitHub Actions workflow files for security issues.
- **Zizmor_Configuration**: The `.github/zizmor.yml` file that configures Zizmor audit policies and suppressions.
- **SARIF_Report**: The Static Analysis Results Interchange Format output produced by Zizmor or Ruff and consumed by Code_Scanning.
- **Ruff**: The Python linter used by DataReels, whose `check` command can emit a SARIF_Report.
- **Ruff_SARIF_Job**: The Security_Workflow job that runs Ruff, normalizes its SARIF_Report paths, and uploads the report to Code_Scanning.
- **Code_Scanning**: GitHub code scanning, which displays uploaded SARIF_Report findings in the repository Security tab and on pull requests.
- **Security_Policy**: The `SECURITY.md` file that documents supported versions and how to report vulnerabilities privately.
- **Version_Tag_Reference**: A GitHub Action reference that uses a version tag such as `actions/checkout@v7.0.1` rather than a commit hash.
- **Workflow_Linting**: Validation of GitHub Actions workflow files with actionlint and of local action shell scripts with shellcheck.

## Requirements

### Requirement 1: Security Workflow Triggers and Permissions

**User Story:** As a maintainer, I want a dedicated security workflow that runs with least privilege on pull requests, pushes to main, and a weekly schedule, so that workflow security findings are continuously reported without granting unnecessary token access.

#### Acceptance Criteria

1.1 WHEN a pull request targeting the main branch is opened, updated, or reopened, THE Security_Workflow SHALL run.

1.2 WHEN a commit is pushed to the main branch, THE Security_Workflow SHALL run.

1.3 THE Security_Workflow SHALL run on a weekly schedule at 08:00 on Sunday in the Europe/London timezone.

1.4 THE Security_Workflow SHALL declare an empty top-level permissions block so that jobs receive no token permissions unless explicitly granted.

1.5 THE Security_Workflow SHALL grant the Zizmor job only `contents: read` and `security-events: write` permissions.

1.6 THE Security_Workflow SHALL use a concurrency group keyed by workflow and ref and cancel in-progress runs only for pull request events.

### Requirement 2: Zizmor Audit and Code Scanning Upload

**User Story:** As a maintainer, I want Zizmor findings uploaded to GitHub code scanning, so that workflow security issues appear in the Security tab and on pull requests.

#### Acceptance Criteria

2.1 THE Security_Workflow SHALL run Zizmor through the `zizmorcore/zizmor-action` action referenced by a Version_Tag_Reference.

2.2 WHEN the Zizmor job runs, THE Security_Workflow SHALL audit the repository's GitHub Actions workflow files and produce a SARIF_Report.

2.3 WHEN Zizmor produces a SARIF_Report, THE Security_Workflow SHALL upload it to Code_Scanning.

2.4 WHILE the Security_Workflow is running from a scheduled event, THE Security_Workflow SHALL run the Zizmor job so that newly published audits are applied to existing workflows.

2.5 THE Security_Workflow SHALL run the Zizmor job on a GitHub-hosted Ubuntu runner with a timeout of 10 minutes.

### Requirement 3: Zizmor Configuration

**User Story:** As a maintainer, I want Zizmor configured to match the repository's action-pinning convention, so that audits catch real issues without flagging the accepted version-tag policy.

#### Acceptance Criteria

3.1 THE Zizmor_Configuration SHALL reside at `.github/zizmor.yml`.

3.2 THE Zizmor_Configuration SHALL configure the `unpinned-uses` audit to accept Version_Tag_Reference pins for all actions.

3.3 THE Zizmor_Configuration SHALL suppress the `self-repository` audit for `.github/workflows/build.yml` and `.github/workflows/security.yml` only.

3.4 THE Zizmor_Configuration SHALL leave all other audits enabled at their default settings.

### Requirement 4: Workflow and Shell Linting in the Build Workflow

**User Story:** As a maintainer, I want workflow files and local action scripts linted in CI, so that workflow syntax errors and shell issues are caught before changes are merged.

#### Acceptance Criteria

4.1 THE Build_Workflow lint job SHALL validate GitHub Actions workflow files with actionlint.

4.2 THE Build_Workflow lint job SHALL validate shell scripts under `.github/actions` with shellcheck.

4.3 IF actionlint or shellcheck reports a problem, THEN THE Build_Workflow lint job SHALL fail.

4.4 WHEN an earlier step in the lint job has failed, THE Build_Workflow lint job SHALL still run actionlint and shellcheck.

4.5 THE Build_Workflow SHALL reference the actionlint action by a Version_Tag_Reference.

### Requirement 5: Security Policy

**User Story:** As a maintainer and security researcher, I want a published security policy, so that vulnerabilities are reported privately and response expectations are clear.

#### Acceptance Criteria

5.1 THE DataReels repository SHALL include a Security_Policy at the repository root.

5.2 THE Security_Policy SHALL state that only the latest release receives security fixes.

5.3 THE Security_Policy SHALL direct reporters to GitHub private vulnerability reporting and ask them not to open public issues.

5.4 THE Security_Policy SHALL state target response times for acknowledging a report and for sharing a fix or mitigation plan.

### Requirement 6: Documentation

**User Story:** As a contributor, I want the README to describe the security checks and reporting route, so that I know how the repository is audited and where to report problems.

#### Acceptance Criteria

6.1 THE DataReels README SHALL document that the Security_Workflow audits GitHub Actions workflows with Zizmor and uploads both Zizmor findings and Ruff lint findings to Code_Scanning.

6.2 THE DataReels README SHALL link to the Security_Policy for vulnerability reporting.
### Requirement 7: Ruff SARIF Reporting

**User Story:** As a maintainer, I want Ruff lint findings uploaded to GitHub code scanning alongside Zizmor results, so that Python lint issues appear in the Security tab and on pull requests with a persistent history.

#### Acceptance Criteria

7.1 THE Security_Workflow SHALL include a Ruff_SARIF_Job that lints the `src` and `tests` directories with Ruff and produces a SARIF_Report.

7.2 WHEN the Security_Workflow runs from a scheduled event, THE Security_Workflow SHALL NOT run the Ruff_SARIF_Job.

7.3 THE Security_Workflow SHALL grant the Ruff_SARIF_Job only `contents: read` and `security-events: write` permissions.

7.4 THE Ruff_SARIF_Job SHALL run Ruff through uv using the committed `uv.lock` file so that it uses the same Ruff version as local validation.

7.5 THE Ruff_SARIF_Job SHALL convert absolute file URIs in the SARIF_Report to repository-relative paths before upload.

7.6 WHEN Ruff produces a SARIF_Report, THE Ruff_SARIF_Job SHALL upload it to Code_Scanning with the category `ruff`.

7.7 IF Ruff reports lint findings, THEN THE Ruff_SARIF_Job SHALL still upload the SARIF_Report and SHALL NOT fail.

7.8 THE Ruff_SARIF_Job SHALL run on a GitHub-hosted Ubuntu runner with a timeout of 10 minutes.
### Requirement 8: Build Workflow Checkout Hardening

**User Story:** As a maintainer, I want repository checkouts to avoid persisting credentials, so that the Zizmor audit of the Build_Workflow passes and workflow jobs cannot leak the GitHub token through the local git configuration.

#### Acceptance Criteria

8.1 THE Build_Workflow SHALL set `persist-credentials: false` for every `actions/checkout` step.
