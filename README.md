# DataReels

DataReels generates short-form videos from data. The project targets Python 3.15 and runs on AWS Lambda through a Linux ARM64 Docker image. Its runtime dependencies are pandas, NumPy, matplotlib, pydantic 2 or later, and boto3.

## Prerequisites

- Python 3.15 or later. The repository's `.python-version` file selects 3.15.
- [uv](https://docs.astral.sh/uv/) for Python installation, dependency management, and task execution. Install it using the [official uv installation instructions](https://docs.astral.sh/uv/getting-started/installation/). On macOS and Linux, the standalone installer is:

  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

- FFmpeg, including `ffprobe`, on `PATH`. `ffmpeg` encodes rendered videos; `ffprobe` is used by the media integration tests and container render smoke test. Install both with:
  ```bash
  # macOS
  brew install ffmpeg

  # Ubuntu
  sudo apt install ffmpeg
  ```
  DataReels uses `ffmpeg` from `PATH` by default. To select another executable, set `FFMPEG_BINARY` to one executable path, for example:
  ```bash
  export FFMPEG_BINARY=/opt/ffmpeg/bin/ffmpeg
  ```
  The value is not split into a command line, so it cannot contain arguments.
- Docker with Buildx for building and smoke-testing the Lambda image. Docker is required for the `build`, `container-render-smoke`, and `validate` tasks.

## Setup

Install Python 3.15 and create the project environment:

```bash
uv python install 3.15
uv sync
```

`uv sync` creates the `.venv` virtual environment, installs the locked runtime and development dependencies, and installs DataReels in editable mode. If `uv.lock` does not exist, the first sync resolves the dependencies and writes it.

### Dependency lock

`uv.lock` records the exact direct and transitive dependency versions selected by uv and must be committed. `pyproject.toml` keeps compatible version constraints, while the lock keeps local development, CI, and container builds on the same resolved versions.

- `uv sync` creates the lock if it is missing and synchronizes the environment with it.
- `uv sync --locked` verifies that `uv.lock` is present and up to date and fails instead of changing it. CI uses this mode.
- `uv lock` refreshes the locked versions after an intentional dependency change. Review and commit the resulting `uv.lock`.
- The Docker build exports runtime dependencies from the committed lock with `uv export --frozen --no-dev --no-emit-workspace`. A missing or stale lock fails the build. Development dependencies and the DataReels package itself are not installed into the image.

Local validation, CI, and the container build do not produce wheel or source-distribution artifacts. Docker is the deployment artifact.

## Development commands

Run project tasks with `uv run poe`. `uv run` synchronizes the environment before invoking the task, and each command returns a non-zero exit status on failure.

| Purpose | Command | Result |
| --- | --- | --- |
| Format source and tests | `uv run poe format` | Rewrites Python files with Ruff |
| Verify formatting | `uv run poe format:check` | Checks formatting without modifying files |
| Lint source and tests | `uv run poe lint` | Reports Ruff lint violations |
| Apply safe lint fixes | `uv run poe lint:fix` | Applies Ruff lint fixes |
| Check static types | `uv run poe type:check` | Runs mypy in strict mode |
| Run tests | `uv run poe test` | Runs pytest without coverage |
| Watch tests locally | `uv run poe test:watch` | Reruns pytest when Python source or `pyproject.toml` changes until stopped |
| Run tests with coverage | `uv run poe test:cov` | Runs pytest, prints the statement and branch coverage report, and writes `coverage.json` |
| Run all quality checks | `uv run poe check` | Runs `format:check`, `lint`, `type:check`, and `test:cov` in sequence |
| Build the Lambda image | `uv run poe build` | Builds the local Linux ARM64 image tagged `datareels:local` and loads it into Docker |
| Smoke-test the Lambda image | `uv run poe container-render-smoke` | Renders and probes a short MP4 with `test_180x320` in `datareels:local` |
| Run complete local validation | `uv run poe validate` | Runs `check`, `container-build`, and `container-render-smoke` |

To require an unchanged lockfile while running a task, add `--locked`, for example `uv run --locked poe check`. The aggregate tasks stop at the first failing command. The test watcher is local-only and is not used in CI.

## Validating and rendering

The `datareels` console script reads the canonical CSV format with `timestamp`, `series`, and `value` columns. From the project environment, invoke it as `uv run datareels`; after activating `.venv`, the examples below can use `datareels` directly. Validate a source without producing a video:

```bash
datareels validate observations.csv
datareels validate observations.csv --error-report validation-errors.csv
```

Render a source to MP4:

```text
datareels render <csv> --output <path> [--duration N] [--fps N] [--theme NAME] [--title TEXT] [--error-report PATH] [--overwrite]
```

For example:

```bash
datareels render observations.csv --output output.mp4
datareels render observations.csv --output output.mp4 \
  --duration 12 --fps 24 --theme test_180x320 \
  --title "Series comparison" --error-report validation-errors.csv --overwrite
```

`--output` is required. The other options are:

| Option | Default | Meaning |
| --- | --- | --- |
| `--duration N` | `10` | Duration in seconds, from 1 through 60 |
| `--fps N` | `30` | Frames per second, from 1 through 60 |
| `--theme NAME` | `vertical_1080x1920` | Registered theme preset |
| `--title TEXT` | none | Title rendered inside the theme safe area |
| `--error-report PATH` | none | CSV destination for source-validation issues |
| `--overwrite` | off | Replace an existing output only after a successful encode |

Duration multiplied by frame rate must produce at least two frames. A successful render prints a summary and exits with status 0:

```text
Rendered output.mp4: 1080x1920, 300 frames, 30 fps, 10 seconds.
```

Source validation, theme or timing errors, output-safety failures, rendering, and encoding failures write diagnostics to standard error and exit with status 1. Invalid command-line usage exits with status 2.

The output parent directory must exist. Without `--overwrite`, an existing output is rejected before rendering. The output must not identify the source CSV, and the output and error-report destinations must not identify each other, including through equivalent paths, symbolic links, or hard links. Existing output files are never modified by source-validation failures. If rendering or encoding fails, temporary output is removed and an existing output remains unchanged; `--overwrite` publishes the new video only after encoding succeeds.

## Themes

Two immutable theme presets are registered:

| Preset | Dimensions | Purpose |
| --- | --- | --- |
| `vertical_1080x1920` | 1080x1920 | Default portrait video |
| `test_180x320` | 180x320 | Fast rendering tests and container smoke tests |

Select a preset with `--theme`. Series colours are assigned deterministically from sorted series identifiers and cycle when the palette has fewer colours than series.

Custom themes are constructed through the Python API rather than loaded from user files by the CLI:

```python
from pathlib import Path

from datareels.theme import SafeArea, Theme, Watermark

theme = Theme(
    width=720,
    height=1280,
    background="#101820",
    palette=("#00c2ff", "#ffcc00"),
    font_family="DejaVu Sans",
    safe_area=SafeArea(top=0.08, right=0.06, bottom=0.10, left=0.06),
    # Both asset arguments are optional; supplied paths must be readable files.
    font_path=Path("fonts/CustomFont.ttf"),
    watermark=Watermark(
        image_path=Path("assets/logo.png"),
        opacity=0.65,
        position="bottom-right",
        width_fraction=0.15,
    ),
)
```

`Theme`, `SafeArea`, and `Watermark` are frozen Pydantic models. Invalid dimensions, colours, insets, opacity, or assets fail during construction. Safe-area insets are fractions of the frame; the optional watermark accepts `top-left`, `top-right`, `bottom-left`, or `bottom-right`, an opacity from 0 through 1, and a width fraction greater than 0 and at most 1.

The default font is DejaVu Sans bundled with Matplotlib, so rendering does not require host fonts. Set `font_path` to use a readable custom font file without installing it in the operating system. `font_scale`, `text_colour`, and `grid_colour` are also optional theme settings.

Theme archives, user-supplied theme files, custom font uploading, bar-race and pie/donut renderers, per-series colour overrides, audio, and transitions are outside this milestone.

## Coverage

`uv run poe test:cov` measures statement and branch coverage for the `datareels` package, prints a terminal report with missing lines, and writes the JSON report to `coverage.json`. Coverage is combined: the total must be at least 80 percent, or the task exits non-zero. The threshold is configured as `fail_under = 80` in `pyproject.toml`, with branch coverage enabled. The JSON report supplies the pull-request coverage comment described below.

## Lambda container image

Build the image locally with:

```bash
uv run poe build
```

This runs:

```bash
docker buildx build --platform linux/arm64 --load -t datareels:local .
```

The multi-stage Dockerfile uses the AWS Lambda Python 3.15 ARM64 base image (`public.ecr.aws/lambda/python:3.15-arm64`). Its build stage installs the locked runtime dependencies into `/var/task`; the final stage copies those dependencies and `src/datareels` directly. It does not build or install a wheel or source distribution.

The final image excludes development dependencies, uv, dependency caches, coverage outputs, tests, local environment files, temporary local data, and generated media. Matplotlib runs headlessly with `MPLBACKEND=Agg` and writes its cache to `MPLCONFIGDIR=/tmp/matplotlib`. The image includes `ffmpeg` and `ffprobe` on `PATH`; its FFmpeg build uses `libopenh264` for H.264 output. It supports rendering with the `test_180x320` preset, and `uv run poe container-render-smoke` verifies that path by rendering and probing a short MP4.

The image does not define a Lambda handler `CMD`. Lambda handlers and S3 output are deferred beyond this milestone: the image provides the rendering runtime, but there is no Lambda event entrypoint, S3 destination support, deployment workflow, or published container image.

## Continuous integration

The GitHub Actions workflow in `.github/workflows/build.yml` runs only for pull requests targeting `main`, including when they are opened, updated, or reopened. Direct pushes to `main` do not run it. The workflow uses the GitHub-hosted Ubuntu ARM64 runner (`ubuntu-26.04-arm`). The lint and test jobs use the local `.github/actions/setup-python-uv` composite action, which uses `actions/setup-python` with `python-version-file: .python-version` to select Python 3.15, `astral-sh/setup-uv` with caching enabled and `uv.lock` as the cache dependency file, and `uv sync --locked` to install the locked dependencies. GitHub Actions are referenced by version tag, such as `actions/checkout@v7.0.1`, rather than by commit hash.

The workflow has four jobs:

- **Lint** verifies formatting, runs Ruff linting, and checks static types with mypy.
- **Test** runs `test:cov` with the 80 percent combined statement/branch coverage gate.
- **Build** checks out the repository, sets up Docker Buildx, and builds the Linux ARM64 image natively with `push: false`. It does not install Python, uv, or project dependencies.
- **Build status** always runs after Lint, Test, and Build, writes their results to the workflow summary, and fails if any of them finishes with a result other than success. Configure `Build status` as the only required check in the `main` branch ruleset; the individual jobs do not need to be required separately.

The Test job also creates or updates one sticky pull-request comment marked for DataReels coverage. The comment reports combined statement/branch coverage and separate statement and branch percentages. This comment is best-effort: fork and Dependabot pull requests can provide a read-only token, and a comment failure does not fail Test or Build status. The coverage gate itself still fails Test when coverage is below 80 percent.

The workflow requests read-only repository contents access by default. Only Test receives `pull-requests: write`, and only Build status receives `actions: read`. It does not publish Python distributions or container images, create releases, push to a registry, use registry credentials, deploy Lambda functions, or run QEMU. It does not build wheels or source distributions; the image is built locally by the workflow and is not published.

The separate `Security` workflow in `.github/workflows/security.yml` runs on pull requests targeting `main`, pushes to `main`, and weekly on Sunday at 08:00 Europe/London. Zizmor audits the GitHub Actions workflows and the Ruff job lints the Python source; both upload SARIF reports to GitHub code scanning under the `zizmor` and `ruff` categories. The Ruff job is report-only because the Build workflow already gates on Ruff. The Build workflow's Lint job also runs actionlint over the GitHub Actions workflows and shellcheck over shell scripts in `.github/actions`.

## Dependency updates

Dependabot checks for GitHub Actions and uv updates weekly on Sunday at 08:00 Europe/London. Each update entry allows up to 10 open pull requests. The GitHub Actions entry covers the repository root and local composite actions under `.github/actions/*`, with all Actions updates collected in the `github-actions` group. The uv entry covers the repository root and updates `pyproject.toml` and `uv.lock`, with all Python updates collected in the `python-dependencies` group. There is no separate pip update entry.

Both entries have a seven-day default cooldown. The uv entry extends the cooldown for semver-major updates to 14 days. Pull requests carry the `dependencies` label, and commit messages use the `chore` prefix with the dependency scope included.

The uv updates use one group because Dependabot's uv support does not reliably separate production and development `dependency-type` groups. Grouping all Python updates together avoids a separate pull request for every package while keeping runtime and development dependencies in the same batch.

Dependabot pull requests target `main` and use the same `Build status` required check as other pull requests. Their coverage comments remain best-effort because Dependabot can receive a read-only token; a comment failure does not fail Test or Build status. Dependency pull requests are not auto-approved or auto-merged.

## Security

See [SECURITY.md](SECURITY.md) for supported versions and how to report a vulnerability privately through GitHub.

## Contributing

Contributions are what make the open source community such an amazing place to learn, inspire, and create. Any contributions you make are greatly appreciated. Please review the [Contributing Guidelines](CONTRIBUTING.md) if you would like to make a contribution to this project.

## Issues

Found a bug or have an idea for a new feature? Please report it on the [DataReels issue tracker](https://github.com/LukeHackett/data-reels/issues). Bug reports and feature requests are welcome.

## License

DataReels is licensed under the MIT License. See [LICENSE](LICENSE) for the full text.
