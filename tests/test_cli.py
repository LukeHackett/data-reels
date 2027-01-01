import csv
import os
import shutil
import subprocess
from collections.abc import Iterable
from os import PathLike
from pathlib import Path

import pytest

import datareels.cli as cli_module
import datareels.render as render_module
from datareels.cli import main
from datareels.encoder import (
    VideoEncoderError,
    VideoEncodingError,
)
from datareels.encoder_factory import FFMPEG_BINARY_ENV_VAR
from datareels.render import (
    RenderError,
    RenderRequest,
    RenderResult,
)
from datareels.theme import (
    DEFAULT_PRESET_NAME,
    TEST_PRESET_NAME,
    Theme,
    get_theme_preset,
)

VALID_SOURCE = """timestamp,series,value
2025-01-01T00:00:00Z,Alpha,1
2025-01-01T00:00:00Z,Beta,-2.5
2025-01-02T00:00:00Z,Alpha,3
2025-01-03T00:00:00Z,Beta,4
"""

INVALID_VALUE_SOURCE = """timestamp,series,value
2025-01-01T00:00:00Z,Alpha,nope
2025-01-02T00:00:00Z,Alpha,2
"""

INVALID_VALUE_MESSAGE = (
    "value must be a finite number in ASCII decimal or scientific notation"
)


def write_source(tmp_path: Path, content: str = VALID_SOURCE) -> Path:
    source = tmp_path / "observations.csv"
    source.write_text(content, encoding="utf-8")
    return source


def read_csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


def run_console_script(
    *arguments: str,
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("datareels")
    if executable is None:
        pytest.skip("the datareels console script is not installed")
    return subprocess.run(
        [executable, *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def test_console_script_succeeds_end_to_end(tmp_path: Path) -> None:
    source = write_source(tmp_path)

    result = run_console_script("validate", str(source), cwd=tmp_path)

    assert result.returncode == 0
    assert result.stdout == (
        "Validated 4 observations, 2 distinct series, 3 distinct timestamps.\n"
    )
    assert result.stderr == ""


def test_console_script_reports_failure_end_to_end(tmp_path: Path) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)

    result = run_console_script("validate", str(source), cwd=tmp_path)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == (
        f"{source}:2:value: invalid_value: {INVALID_VALUE_MESSAGE} "
        "(value: 'nope')\n"
        "1 validation issue detected.\n"
    )


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["unknown"],
        ["validate"],
        ["validate", "observations.csv", "extra.csv"],
        ["validate", "observations.csv", "--error-report"],
    ],
)
def test_argument_errors_return_status_two_and_write_stderr(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(argv)

    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert "usage:" in captured.err
    assert "error:" in captured.err


def test_valid_input_writes_counts_to_stdout_and_returns_zero(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path)

    status = main(["validate", str(source)])

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        "Validated 4 observations, 2 distinct series, 3 distinct timestamps.\n"
    )
    assert captured.err == ""


def test_invalid_input_writes_diagnostics_to_stderr_and_returns_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)

    status = main(["validate", str(source)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == (
        f"{source}:2:value: invalid_value: {INVALID_VALUE_MESSAGE} "
        "(value: 'nope')\n"
        "1 validation issue detected.\n"
    )


def test_failure_writes_csv_error_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    destination = tmp_path / "error-report.csv"

    status = main(["validate", str(source), "--error-report", str(destination)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "invalid_value" in captured.err
    assert read_csv_rows(destination) == [
        ["file", "line", "column", "code", "message", "value"],
        [
            str(source),
            "2",
            "value",
            "invalid_value",
            INVALID_VALUE_MESSAGE,
            "nope",
        ],
    ]


def test_report_write_failure_preserves_original_diagnostics(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    destination = tmp_path / "reports"
    destination.mkdir()

    status = main(["validate", str(source), "--error-report", str(destination)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert f"{source}:2:value: invalid_value:" in captured.err
    assert "1 validation issue detected." in captured.err
    assert f"{destination}: error_report_write_failed:" in captured.err


def test_equivalent_source_path_is_rejected_without_overwriting_source(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    nested = tmp_path / "nested"
    nested.mkdir()
    equivalent_source = nested / ".." / source.name

    status = main(["validate", str(source), "--error-report", str(equivalent_source)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert f"{source}:2:value: invalid_value:" in captured.err
    assert f"{equivalent_source}: error_report_write_failed:" in captured.err
    assert source.read_text(encoding="utf-8") == INVALID_VALUE_SOURCE


@pytest.mark.parametrize("link_kind", ["symlink", "hardlink"])
def test_linked_source_path_is_rejected_without_overwriting_source(
    link_kind: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    linked_source = tmp_path / f"{link_kind}.csv"
    if link_kind == "symlink":
        linked_source.symlink_to(source.name)
    else:
        os.link(source, linked_source)

    status = main(["validate", str(source), "--error-report", str(linked_source)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert f"{source}:2:value: invalid_value:" in captured.err
    assert f"{linked_source}: error_report_write_failed:" in captured.err
    assert source.read_text(encoding="utf-8") == INVALID_VALUE_SOURCE


def test_success_does_not_create_error_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path)
    destination = tmp_path / "error-report.csv"

    status = main(["validate", str(source), "--error-report", str(destination)])

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        "Validated 4 observations, 2 distinct series, 3 distinct timestamps.\n"
    )
    assert captured.err == ""
    assert not destination.exists()


def test_success_does_not_truncate_existing_error_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = write_source(tmp_path)
    destination = tmp_path / "error-report.csv"
    destination.write_text("existing report contents\n", encoding="utf-8")

    status = main(["validate", str(source), "--error-report", str(destination)])

    captured = capsys.readouterr()
    assert status == 0
    assert captured.err == ""
    assert destination.read_text(encoding="utf-8") == "existing report contents\n"


def test_failure_prevents_canonical_dataset_construction(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("canonical dataset construction was attempted")

    monkeypatch.setattr(
        "datareels.preparation.build_canonical_dataset",
        fail_if_called,
    )

    status = main(["validate", str(source)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "invalid_value" in captured.err


_FAKE_ENCODED_VIDEO = b"fake cli encoded video"


def fail_if_render_is_called(request: RenderRequest) -> RenderResult:
    raise AssertionError(f"render_video must not be called; got {request!r}")


def install_render_result(
    monkeypatch: pytest.MonkeyPatch,
    result: RenderResult,
) -> list[RenderRequest]:
    requests: list[RenderRequest] = []

    def fake_render(request: RenderRequest) -> RenderResult:
        requests.append(request)
        return result

    monkeypatch.setattr(cli_module, "render_video", fake_render)
    return requests


class FakeCliEncoder:
    """VideoEncoder test double that writes a sentinel or fails."""

    def __init__(self, *, error: VideoEncoderError | None = None) -> None:
        self.encode_calls = 0
        self.close_calls = 0
        self.frame_count = 0
        self.fps = 0
        self.width = 0
        self.height = 0
        self.destination: Path | None = None
        self.frames: list[bytes] = []
        self._error = error

    def encode(
        self,
        frames: Iterable[bytes],
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str | PathLike[str],
    ) -> None:
        self.encode_calls += 1
        self.frame_count = frame_count
        self.fps = fps
        self.width = width
        self.height = height
        self.destination = Path(destination)
        self.frames = list(frames)
        self.destination.write_bytes(_FAKE_ENCODED_VIDEO)
        if self._error is not None:
            raise self._error

    def close(self) -> None:
        self.close_calls += 1


def install_fake_encoder(
    monkeypatch: pytest.MonkeyPatch,
    encoder: FakeCliEncoder,
) -> None:
    monkeypatch.setattr(
        render_module,
        "create_video_encoder",
        lambda: encoder,
    )


def temporary_siblings(output_path: Path) -> list[Path]:
    return sorted(output_path.parent.glob(f".{output_path.name}.*.mp4"))


@pytest.mark.parametrize(
    "argv",
    [
        ["render"],
        ["render", "observations.csv"],
        ["render", "--output", "output.mp4"],
        ["render", "observations.csv", "--output"],
        ["render", "observations.csv", "--output", "output.mp4", "extra.csv"],
        [
            "render",
            "observations.csv",
            "--output",
            "output.mp4",
            "--duration",
            "soon",
        ],
    ],
)
def test_render_argument_errors_return_status_two_and_write_stderr(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(argv)

    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert "usage:" in captured.err
    assert "error:" in captured.err


def test_render_defaults_reach_render_request_and_print_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    result = RenderResult(
        output_path=output,
        width=1080,
        height=1920,
        frame_count=300,
        fps=30,
        duration=10,
    )
    requests = install_render_result(monkeypatch, result)

    status = main(["render", str(source), "--output", str(output)])

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        f"Rendered {output}: 1080x1920, 300 frames, 30 fps, 10 seconds.\n"
    )
    assert captured.err == ""
    assert len(requests) == 1
    request = requests[0]
    assert request.output_path == output
    assert request.source_path == source
    assert request.error_report_path is None
    assert request.title is None
    assert request.duration_seconds == 10
    assert request.fps == 30
    assert request.frame_count == 300
    assert request.overwrite is False
    assert isinstance(request.theme, Theme)
    assert (request.theme.width, request.theme.height) == (1080, 1920)
    assert request.theme == get_theme_preset(DEFAULT_PRESET_NAME)


def test_render_custom_options_reach_render_request(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "custom.mp4"
    error_report = tmp_path / "errors.csv"
    result = RenderResult(
        output_path=output,
        width=180,
        height=320,
        frame_count=24,
        fps=12,
        duration=2,
    )
    requests = install_render_result(monkeypatch, result)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--duration",
            "2",
            "--fps",
            "12",
            "--theme",
            "test_180x320",
            "--title",
            "Data race",
            "--error-report",
            str(error_report),
            "--overwrite",
        ]
    )

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        f"Rendered {output}: 180x320, 24 frames, 12 fps, 2 seconds.\n"
    )
    assert captured.err == ""
    assert len(requests) == 1
    request = requests[0]
    assert request.output_path == output
    assert request.error_report_path == error_report
    assert request.title == "Data race"
    assert request.duration_seconds == 2
    assert request.fps == 12
    assert request.frame_count == 24
    assert request.overwrite is True
    assert isinstance(request.theme, Theme)
    assert (request.theme.width, request.theme.height) == (180, 320)
    assert request.theme == get_theme_preset(TEST_PRESET_NAME)


def test_unknown_theme_is_reported_without_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    monkeypatch.setattr(cli_module, "render_video", fail_if_render_is_called)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "missing",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == "unknown theme preset: missing\n"
    assert not output.exists()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (
            ["--duration", "0"],
            "invalid render request: duration_seconds must be from 1 through 60 "
            "seconds inclusive; got 0",
        ),
        (
            ["--duration", "61"],
            "invalid render request: duration_seconds must be from 1 through 60 "
            "seconds inclusive; got 61",
        ),
        (
            ["--fps", "0"],
            "invalid render request: fps must be from 1 through 60 frames per "
            "second inclusive; got 0",
        ),
        (
            ["--fps", "61"],
            "invalid render request: fps must be from 1 through 60 frames per "
            "second inclusive; got 61",
        ),
        (
            ["--duration", "1", "--fps", "1"],
            "invalid render request: frame_count must be at least 2 frames; "
            "duration_seconds=1 and fps=1 produce 1 frame",
        ),
    ],
)
def test_invalid_timing_is_reported_before_rendering(
    options: list[str],
    message: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    monkeypatch.setattr(cli_module, "render_video", fail_if_render_is_called)

    status = main(["render", str(source), "--output", str(output), *options])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == f"{message}\n"
    assert not output.exists()


@pytest.mark.parametrize("existing_output", [False, True])
def test_source_validation_failure_leaves_output_untouched(
    existing_output: bool,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    output = tmp_path / "output.mp4"
    if existing_output:
        output.write_bytes(b"previous video")
    monkeypatch.setattr(cli_module, "render_video", fail_if_render_is_called)

    status = main(["render", str(source), "--output", str(output)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == (
        f"{source}:2:value: invalid_value: {INVALID_VALUE_MESSAGE} "
        "(value: 'nope')\n"
        "1 validation issue detected.\n"
    )
    if existing_output:
        assert output.read_bytes() == b"previous video"
    else:
        assert not output.exists()


def test_source_validation_failure_writes_error_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    output = tmp_path / "output.mp4"
    error_report = tmp_path / "error-report.csv"
    monkeypatch.setattr(cli_module, "render_video", fail_if_render_is_called)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--error-report",
            str(error_report),
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "invalid_value" in captured.err
    assert not output.exists()
    assert read_csv_rows(error_report) == [
        ["file", "line", "column", "code", "message", "value"],
        [
            str(source),
            "2",
            "value",
            "invalid_value",
            INVALID_VALUE_MESSAGE,
            "nope",
        ],
    ]


def test_error_report_matching_output_is_rejected_before_report_write(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path, INVALID_VALUE_SOURCE)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    monkeypatch.setattr(cli_module, "render_video", fail_if_render_is_called)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--error-report",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert f"{source}:2:value: invalid_value:" in captured.err
    assert "error_report_path" in captured.err
    assert "must not identify the same file as output_path" in captured.err
    assert output.read_bytes() == b"previous video"


def test_output_matching_source_is_rejected_before_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(source),
            "--overwrite",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "output_path" in captured.err
    assert "must not identify the same file as source_path" in captured.err
    assert source.read_text(encoding="utf-8") == VALID_SOURCE
    assert fake.encode_calls == 0


def test_error_report_matching_output_is_rejected_before_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--error-report",
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "error_report_path" in captured.err
    assert "must not identify the same file as output_path" in captured.err
    assert not output.exists()
    assert fake.encode_calls == 0


def test_error_report_matching_source_is_rejected_before_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--error-report",
            str(source),
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "error_report_path" in captured.err
    assert "must not identify the same file as source_path" in captured.err
    assert source.read_text(encoding="utf-8") == VALID_SOURCE
    assert not output.exists()
    assert fake.encode_calls == 0


def test_missing_output_parent_is_reported_before_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    missing_parent = tmp_path / "missing"
    output = missing_parent / "output.mp4"
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "test_180x320",
            "--duration",
            "1",
            "--fps",
            "2",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == (
        f"output parent directory does not exist: {missing_parent}\n"
    )
    assert not output.exists()
    assert fake.encode_calls == 0


def test_existing_output_requires_overwrite_before_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "test_180x320",
            "--duration",
            "1",
            "--fps",
            "2",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == (
        f"output video {output} already exists; pass --overwrite to replace it\n"
    )
    assert output.read_bytes() == b"previous video"
    assert fake.encode_calls == 0
    assert temporary_siblings(output) == []


def test_overwrite_replaces_existing_output_after_successful_render(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    fake = FakeCliEncoder()
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "test_180x320",
            "--duration",
            "1",
            "--fps",
            "2",
            "--overwrite",
        ]
    )

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        f"Rendered {output}: 180x320, 2 frames, 2 fps, 1 seconds.\n"
    )
    assert captured.err == ""
    assert fake.encode_calls == 1
    assert fake.frame_count == 2
    assert fake.fps == 2
    assert (fake.width, fake.height) == (180, 320)
    assert len(fake.frames) == 2
    assert output.read_bytes() == _FAKE_ENCODED_VIDEO
    assert temporary_siblings(output) == []


def test_render_failure_is_reported_and_leaves_existing_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")

    def fail_render(request: RenderRequest) -> RenderResult:
        raise RenderError("renderer exploded")

    monkeypatch.setattr(cli_module, "render_video", fail_render)

    status = main(["render", str(source), "--output", str(output)])

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == "renderer exploded\n"
    assert output.read_bytes() == b"previous video"


def test_encoding_failure_leaves_existing_output_and_removes_temp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    fake = FakeCliEncoder(error=VideoEncodingError("encoder exploded"))
    install_fake_encoder(monkeypatch, fake)

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "test_180x320",
            "--duration",
            "1",
            "--fps",
            "2",
            "--overwrite",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert captured.err == "encoder exploded\n"
    assert fake.encode_calls == 1
    assert output.read_bytes() == b"previous video"
    assert temporary_siblings(output) == []


def test_invalid_ffmpeg_binary_is_reported_without_replacing_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_source(tmp_path)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    missing_ffmpeg = tmp_path / "missing-ffmpeg"
    monkeypatch.setenv(FFMPEG_BINARY_ENV_VAR, str(missing_ffmpeg))

    status = main(
        [
            "render",
            str(source),
            "--output",
            str(output),
            "--theme",
            "test_180x320",
            "--duration",
            "1",
            "--fps",
            "2",
            "--overwrite",
        ]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == ""
    assert "FFmpeg executable" in captured.err
    assert str(missing_ffmpeg) in captured.err
    assert "could not be started" in captured.err
    assert output.read_bytes() == b"previous video"
    assert temporary_siblings(output) == []
