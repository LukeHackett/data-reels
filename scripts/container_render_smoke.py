#!/usr/bin/env python3
"""Validate, render, and probe a short MP4 inside the Lambda image.

The script is mounted into the built container and run with its Python
interpreter. It exercises the same CLI path users take: ``datareels validate``
first, then ``datareels render`` with the small test theme, and finally
``ffprobe`` against the produced MP4.

FFmpeg and ffprobe must resolve to the copies installed in the image. The
container's ``FFMPEG_BINARY`` override is removed for the CLI subprocesses so
the render uses the packaged binaries on ``PATH``, never a host installation.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Final, TypedDict, cast

_THEME: Final[str] = "test_180x320"
_DURATION_SECONDS: Final[int] = 1
_FPS: Final[int] = 2
_EXPECTED_FRAME_COUNT: Final[int] = _DURATION_SECONDS * _FPS
_EXPECTED_WIDTH: Final[int] = 180
_EXPECTED_HEIGHT: Final[int] = 320
_EXPECTED_FFMPEG: Final[Path] = Path("/usr/local/bin/ffmpeg")
_EXPECTED_FFPROBE: Final[Path] = Path("/usr/local/bin/ffprobe")
_DEFAULT_TASK_ROOT: Final[Path] = Path("/var/task")
_CSV_CONTENT: Final[str] = (
    "timestamp,series,value\n"
    "2024-01-01T00:00:00Z,alpha,1\n"
    "2024-01-01T00:00:01Z,alpha,3\n"
    "2024-01-01T00:00:02Z,alpha,2\n"
)


class SmokeTestError(Exception):
    """A failed container smoke-test step."""


class _StreamProbe(TypedDict, total=False):
    codec_type: str
    codec_name: str
    pix_fmt: str
    width: int
    height: int
    r_frame_rate: str
    avg_frame_rate: str
    nb_frames: str
    nb_read_frames: str


class _ProbePayload(TypedDict, total=False):
    streams: list[_StreamProbe]


def _container_environment() -> dict[str, str]:
    """Build the CLI subprocess environment for the Lambda filesystem."""

    environment = os.environ.copy()
    environment.pop("FFMPEG_BINARY", None)

    task_root = environment.get("LAMBDA_TASK_ROOT", str(_DEFAULT_TASK_ROOT))
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        task_root
        if not existing_pythonpath
        else os.pathsep.join((task_root, existing_pythonpath))
    )
    return environment


def _run(
    command: list[str],
    *,
    description: str,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            env=environment,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SmokeTestError(f"{description} could not run: {exc}") from exc

    if completed.returncode != 0:
        raise SmokeTestError(
            f"{description} failed with exit status {completed.returncode}\n"
            f"stdout:\n{completed.stdout.strip()}\n"
            f"stderr:\n{completed.stderr.strip()}"
        )
    return completed


def _run_datareels(
    arguments: list[str],
    *,
    description: str,
    environment: dict[str, str],
) -> None:
    completed = _run(
        [sys.executable, "-m", "datareels.cli", *arguments],
        description=description,
        environment=environment,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print(
            completed.stderr,
            end="" if completed.stderr.endswith("\n") else "\n",
            file=sys.stderr,
        )


def _resolve_packaged_tool(name: str, expected: Path) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        raise SmokeTestError(f"{name} was not found on PATH")

    actual_path = Path(resolved)
    if actual_path.resolve() != expected.resolve():
        raise SmokeTestError(
            f"{name} resolved to {actual_path}, expected the packaged {expected}; "
            "the smoke test must use the container's FFmpeg, not a host binary"
        )
    return str(actual_path)


def _require_libopenh264(ffmpeg: str, environment: dict[str, str]) -> None:
    completed = _run(
        [ffmpeg, "-hide_banner", "-encoders"],
        description="FFmpeg encoder inspection",
        environment=environment,
    )
    for line in completed.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == "libopenh264":
            return
    raise SmokeTestError(
        f"the packaged FFmpeg at {ffmpeg} does not provide the libopenh264 encoder"
    )


def _probe(ffprobe: str, output: Path, environment: dict[str, str]) -> _ProbePayload:
    completed = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,codec_name,pix_fmt,width,height,"
            "r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames",
            "-of",
            "json",
            str(output),
        ],
        description="ffprobe inspection",
        environment=environment,
    )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise SmokeTestError(f"ffprobe returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise SmokeTestError("ffprobe returned an unexpected JSON payload")
    return cast(_ProbePayload, payload)


def _reported_frame_count(stream: _StreamProbe) -> int | None:
    reported_counts = (stream.get("nb_frames"), stream.get("nb_read_frames"))
    for raw in reported_counts:
        if raw is None or raw == "N/A":
            continue
        try:
            return int(raw)
        except ValueError:
            continue
    return None


def _reported_fps(stream: _StreamProbe) -> Fraction | None:
    reported_rates = (stream.get("avg_frame_rate"), stream.get("r_frame_rate"))
    for raw in reported_rates:
        if not raw or raw == "0/0":
            continue
        try:
            return Fraction(raw)
        except ValueError, ZeroDivisionError:
            continue
    return None


def _verify_probe(payload: _ProbePayload, output: Path) -> None:
    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams:
        raise SmokeTestError(f"ffprobe reported no streams for {output}")

    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if len(video_streams) != 1:
        raise SmokeTestError(
            f"expected one video stream in {output}, found {len(video_streams)}"
        )

    stream = video_streams[0]
    failures: list[str] = []

    if audio_streams:
        failures.append(f"expected no audio stream, found {len(audio_streams)}")

    expected_fields = (
        ("codec", stream.get("codec_name"), "h264"),
        ("pixel format", stream.get("pix_fmt"), "yuv420p"),
        ("width", stream.get("width"), _EXPECTED_WIDTH),
        ("height", stream.get("height"), _EXPECTED_HEIGHT),
    )
    for label, actual, expected in expected_fields:
        if actual != expected:
            failures.append(f"{label}: expected {expected!r}, found {actual!r}")

    frame_count = _reported_frame_count(stream)
    if frame_count != _EXPECTED_FRAME_COUNT:
        failures.append(
            f"frame count: expected {_EXPECTED_FRAME_COUNT}, found {frame_count!r}"
        )

    fps = _reported_fps(stream)
    if fps != _FPS:
        failures.append(f"frame rate: expected {_FPS}, found {fps}")

    if failures:
        details = "\n  - ".join(failures)
        raise SmokeTestError(f"probing {output} failed:\n  - {details}")


def _run_smoke_test() -> None:
    environment = _container_environment()
    ffmpeg = _resolve_packaged_tool("ffmpeg", _EXPECTED_FFMPEG)
    ffprobe = _resolve_packaged_tool("ffprobe", _EXPECTED_FFPROBE)
    _require_libopenh264(ffmpeg, environment)

    with tempfile.TemporaryDirectory(
        prefix="datareels-container-smoke-"
    ) as temporary_directory:
        work_directory = Path(temporary_directory)
        source = work_directory / "source.csv"
        output = work_directory / "rendered.mp4"
        source.write_text(_CSV_CONTENT, encoding="utf-8")

        _run_datareels(
            ["validate", str(source)],
            description="datareels validate",
            environment=environment,
        )
        _run_datareels(
            [
                "render",
                str(source),
                "--output",
                str(output),
                "--duration",
                str(_DURATION_SECONDS),
                "--fps",
                str(_FPS),
                "--theme",
                _THEME,
            ],
            description="datareels render",
            environment=environment,
        )

        if not output.is_file() or output.stat().st_size == 0:
            raise SmokeTestError(f"render did not create a non-empty {output}")

        _verify_probe(_probe(ffprobe, output, environment), output)

    print(
        "Container render smoke test passed:\n"
        f"  ffmpeg: {ffmpeg} (libopenh264)\n"
        f"  ffprobe: {ffprobe}\n"
        f"  theme: {_THEME}\n"
        f"  output: {_EXPECTED_WIDTH}x{_EXPECTED_HEIGHT}, "
        f"{_EXPECTED_FRAME_COUNT} frames at {_FPS} fps, "
        "h264/yuv420p, no audio"
    )


def main() -> int:
    try:
        _run_smoke_test()
    except SmokeTestError as exc:
        print(f"Container render smoke test failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
