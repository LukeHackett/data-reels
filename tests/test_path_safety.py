"""Tests for shared resolved-path and file-identity checks."""

import os
from pathlib import Path

import pytest

from datareels.path_safety import PathIdentityError, paths_identify_same_file


def write_file(path: Path, content: str = "source") -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_identical_path_identifies_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")

    assert paths_identify_same_file(source, source)


def test_resolved_equivalent_paths_identify_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")
    nested = tmp_path / "nested"
    nested.mkdir()
    equivalent = nested / ".." / source.name

    assert paths_identify_same_file(source, equivalent)


def test_distinct_files_do_not_identify_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = write_file(tmp_path / "error-report.csv")

    assert not paths_identify_same_file(source, destination)


def test_hard_link_identifies_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = tmp_path / "hard-link.csv"
    destination.hardlink_to(source)

    assert paths_identify_same_file(source, destination)


def test_symbolic_link_identifies_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = tmp_path / "symbolic-link.csv"
    destination.symlink_to(source.name)

    assert paths_identify_same_file(source, destination)


def test_missing_destination_is_not_the_same_file(tmp_path: Path) -> None:
    source = write_file(tmp_path / "observations.csv")

    assert not paths_identify_same_file(source, tmp_path / "missing.csv")


def test_missing_destination_in_missing_directory_is_not_the_same_file(
    tmp_path: Path,
) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = tmp_path / "missing" / "error-report.csv"

    assert not paths_identify_same_file(source, destination)


@pytest.mark.parametrize(
    "resolution_error",
    [
        OSError("resolution failed"),
        RuntimeError("resolution failed"),
        ValueError("resolution failed"),
    ],
)
def test_path_resolution_failures_raise_path_identity_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resolution_error: Exception,
) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = tmp_path / "error-report.csv"

    def fail_resolve(self: Path, strict: bool = False) -> Path:
        raise resolution_error

    monkeypatch.setattr(Path, "resolve", fail_resolve)

    with pytest.raises(PathIdentityError, match="resolution failed"):
        paths_identify_same_file(source, destination)


def test_samefile_failures_raise_path_identity_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write_file(tmp_path / "observations.csv")
    destination = write_file(tmp_path / "error-report.csv")

    def fail_samefile(
        source_path: str | os.PathLike[str],
        destination_path: str | os.PathLike[str],
    ) -> bool:
        raise OSError("identity check failed")

    monkeypatch.setattr(os.path, "samefile", fail_samefile)

    with pytest.raises(PathIdentityError, match="identity check failed"):
        paths_identify_same_file(source, destination)
