# Contributing to DataReels

Thank you for contributing to DataReels. These guidelines describe the expected workflow and the checks that keep changes reviewable and reliable.

Please follow the [Code of Conduct](./CODE_OF_CONDUCT.md) in all project spaces.

## How to contribute

1. **Fork the repository**

   Create your own copy by [forking DataReels on GitHub](https://github.com/LukeHackett/data-reels/fork).

2. **Clone your fork**

   Replace `your-username` with your GitHub username:

   ```bash
   git clone https://github.com/your-username/data-reels.git
   cd data-reels
   ```

3. **Create a branch**

   Branch from `main` rather than making changes directly on your fork's `main` branch:

   ```bash
   git switch -c your-branch-name
   ```

4. **Set up the development environment**

   Follow [Development setup](#development-setup), then make your changes with the project's formatting, typing, and testing conventions.

5. **Validate and commit your changes**

   Run `uv run poe validate`, review the result, and commit the changes with a clear message:

   ```bash
   git add <files>
   git commit -m "Describe the change"
   ```

6. **Push your branch**

   ```bash
   git push origin your-branch-name
   ```

7. **Open a pull request**

   [Open a pull request](https://github.com/LukeHackett/data-reels/compare) from your fork's branch to the DataReels `main` branch. Complete the pull request template, explain why the change is needed, and select the most appropriate change type. GitHub only lets maintainers apply labels, so a maintainer will apply the matching label.

## Development setup

### Prerequisites

- **Python 3.15 or later.** The [`.python-version`](./.python-version) file selects Python 3.15, and `pyproject.toml` declares it as the minimum supported version.
- **[uv](https://docs.astral.sh/uv/)** for Python installation, dependency management, and task execution. See the [official uv installation instructions](https://docs.astral.sh/uv/getting-started/installation/).
- **Docker with Buildx** for building and validating the Linux ARM64 Lambda image. Docker is only required for the `build` and `validate` tasks.

Install Python 3.15 and create the project environment:

```bash
uv python install 3.15
uv sync
```

`uv sync` creates the `.venv` virtual environment, installs the locked runtime and development dependencies, and installs DataReels in editable mode. Use `uv sync --locked` when you want to verify that the committed `uv.lock` is present and up to date without changing it.

If you intentionally change dependencies, run `uv lock`, review the resulting lockfile changes, and commit `pyproject.toml` and `uv.lock` together.

### Development commands

Run project tasks with `uv run poe`. `uv run` synchronizes the environment before invoking the task. Poe sequence tasks stop at the first failing command and return a non-zero exit status.

| Purpose | Command |
| --- | --- |
| Format source and tests | `uv run poe format` |
| Verify formatting | `uv run poe format:check` |
| Lint source and tests | `uv run poe lint` |
| Apply safe lint fixes | `uv run poe lint:fix` |
| Check static types | `uv run poe type:check` |
| Run tests | `uv run poe test` |
| Watch tests locally | `uv run poe test:watch` |
| Run tests with coverage | `uv run poe test:cov` |
| Run all quality checks | `uv run poe check` |
| Build the Lambda image | `uv run poe build` |
| Run complete local validation | `uv run poe validate` |

`uv run poe check` runs formatting verification, linting, strict mypy type checking, and coverage-enabled tests in sequence. `uv run poe validate` runs those checks and then builds the local Linux ARM64 image tagged `datareels:local` with Docker Buildx. Run `uv run poe validate` before opening or updating a pull request.

The test watcher is local-only and is not used in CI. To require an unchanged lockfile while running a task, add `--locked`, for example `uv run --locked poe check`.

## Tests and coverage

Add or update pytest tests under `tests/` for functional changes, including relevant failure paths and edge cases. Run the suite with `uv run poe test` while developing.

`uv run poe test:cov` measures statement and branch coverage for the `datareels` package, writes `coverage.json`, and prints missing lines. The combined coverage must be at least **80 percent**. The task exits non-zero below that threshold. Coverage is a minimum gate, not a substitute for tests that demonstrate correct behavior.

## Pull request labels

Every pull request should have at least one change-type label. Tick the matching type in the pull request template; a maintainer will apply the label if your fork does not allow you to do so.

| Label | Use it for |
| --- | --- |
| `bug` | Bug fixes |
| `enhancement` | New functionality or improvements |
| `breaking-change` | Changes that are not backwards compatible |
| `security` | Security fixes or hardening |
| `documentation` | Documentation-only changes |
| `dependencies` | Dependency updates |
| `chore` | Tooling, CI, or housekeeping changes that do not affect behavior |
| `ignore-for-release` | Changes that should not appear in release notes |

Add `breaking-change` whenever existing users would need to change their usage. If more than one label applies, a maintainer will choose the most appropriate one.

## Review process

The CI workflow runs for pull requests targeting `main`. It runs separate **Lint**, **Test**, and **Build** jobs and combines their results in the required **Build status** check. The Build job builds the Linux ARM64 image without publishing it or deploying a Lambda function. The Test job also attempts to update a pull request coverage comment; a comment failure does not change the test result.

Before requesting review, make sure `uv run poe validate` passes and the pull request describes the change and its purpose. A maintainer will review the pull request and may request changes. Address feedback by pushing additional commits to the same branch, then confirm that **Build status** passes. A maintainer will merge the pull request once it has been approved and all required checks pass.

## Issues

Before opening an issue, check the [existing issues](https://github.com/LukeHackett/data-reels/issues) for the same problem or request. Use the bug report form for defects and the feature request form for proposed improvements. Include enough detail for someone else to reproduce a bug or understand the motivation for a feature.

## Additional notes

- Update documentation when behavior, commands, configuration, or contributor expectations change.
- Keep changes focused and follow the existing project conventions.
- Do not commit local environment files, generated media, coverage outputs, or dependency caches.

We appreciate your contributions.
