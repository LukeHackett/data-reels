import csv
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from datareels.cli import main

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
