"""End-to-end render pipeline tests with a real FFmpeg encode.

The success test needs an FFmpeg executable that provides ``libopenh264`` or
``libx264`` plus an ``ffprobe`` from the same installation. It skips with an
actionable reason when those tools are unavailable locally; CI provides them.
The failure-path test uses a missing FFmpeg executable and always runs.
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Final, TypedDict, cast

import pytest

from datareels.encoder import FFmpegNotFoundError, H264EncoderUnavailableError
from datareels.encoder_factory import (
    FFMPEG_BINARY_ENV_VAR,
    resolve_ffmpeg_binary,
)
from datareels.ffmpeg_encoder import FFmpegVideoEncoder
from datareels.preparation import validate_source
from datareels.render import RenderRequest, render_video
from datareels.theme import TEST_PRESET_NAME

_DURATION_SECONDS: Final[int] = 1
_FPS: Final[int] = 3
_FRAME_COUNT: Final[int] = _DURATION_SECONDS * _FPS
_WIDTH: Final[int] = 180
_HEIGHT: Final[int] = 320
_SOURCE_CSV: Final[str] = (
    "timestamp,series,value\n"
    "2024-01-01T00:00:00Z,Alpha,1.0\n"
    "2024-01-02T00:00:00Z,Alpha,3.0\n"
    "2024-01-03T00:00:00Z,Alpha,2.0\n"
    "2024-01-01T00:00:00Z,Beta,4.0\n"
    "2024-01-02T00:00:00Z,Beta,2.0\n"
    "2024-01-03T00:00:00Z,Beta,5.0\n"
)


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


class _ProbeResult(TypedDict, total=False):
    streams: list[_StreamProbe]


@pytest.fixture(scope="module")
def ffmpeg_binary() -> str:
    """Resolve FFmpeg or skip with the actionable installation reason."""

    configured = resolve_ffmpeg_binary()
    resolved = shutil.which(configured)
    if resolved is None:
        pytest.skip(
            f"FFmpeg executable {configured!r} was not found or is not "
            "executable; install FFmpeg or set FFMPEG_BINARY to run the "
            "render pipeline integration test"
        )
    return resolved


@pytest.fixture(scope="module")
def h264_codec(ffmpeg_binary: str) -> str:
    """Ensure the resolved FFmpeg can produce H.264 before the real render."""

    encoder = FFmpegVideoEncoder(ffmpeg_binary)
    try:
        return encoder._select_h264_encoder()
    except H264EncoderUnavailableError as exc:
        pytest.skip(
            f"FFmpeg executable {ffmpeg_binary!r} provides neither "
            f"libopenh264 nor libx264: {exc}"
        )
    except FFmpegNotFoundError as exc:
        pytest.skip(f"FFmpeg executable {ffmpeg_binary!r} could not be started: {exc}")
    finally:
        encoder.close()


@pytest.fixture(scope="module")
def ffprobe_binary(ffmpeg_binary: str) -> str:
    """Locate ffprobe beside FFmpeg or on PATH, skipping when unavailable."""

    sibling = Path(ffmpeg_binary).with_name("ffprobe")
    for candidate in (str(sibling), "ffprobe"):
        resolved = shutil.which(candidate)
        if resolved is not None:
            return resolved
    pytest.skip(
        f"ffprobe was not found beside {ffmpeg_binary!r} or on PATH; install "
        "the FFmpeg tools to inspect the rendered MP4"
    )


def _write_canonical_source(directory: Path) -> Path:
    source = directory / "source.csv"
    source.write_text(_SOURCE_CSV, encoding="utf-8", newline="")
    return source


def _probe(ffprobe_binary: str, destination: Path) -> _ProbeResult:
    completed = subprocess.run(
        [
            ffprobe_binary,
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,codec_name,pix_fmt,width,height,"
            "r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames",
            "-of",
            "json",
            str(destination),
        ],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        diagnostic = completed.stderr.decode("utf-8", errors="replace").strip()
        pytest.fail(
            f"ffprobe could not inspect {destination} "
            f"(exit status {completed.returncode}): {diagnostic}"
        )
    try:
        payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        pytest.fail(f"ffprobe returned invalid JSON for {destination}: {exc}")
    return cast(_ProbeResult, payload)


def test_real_render_publishes_probeable_h264_video(
    ffmpeg_binary: str,
    h264_codec: str,
    ffprobe_binary: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert h264_codec in {"libopenh264", "libx264"}
    monkeypatch.setenv(FFMPEG_BINARY_ENV_VAR, ffmpeg_binary)
    source = _write_canonical_source(tmp_path)
    dataset = validate_source(source)
    output = tmp_path / "out.mp4"

    request = RenderRequest(
        dataset=dataset,
        source_path=source,
        output_path=output,
        theme=TEST_PRESET_NAME,
        title="Pipeline",
        duration_seconds=_DURATION_SECONDS,
        fps=_FPS,
    )
    result = render_video(request)

    assert result.output_path == output
    assert (result.width, result.height) == (_WIDTH, _HEIGHT)
    assert result.frame_count == _FRAME_COUNT
    assert result.fps == result.frame_rate == _FPS
    assert result.duration == result.duration_seconds == _DURATION_SECONDS

    assert output.is_file()
    assert {path.name for path in tmp_path.iterdir()} == {
        source.name,
        output.name,
    }

    probe = _probe(ffprobe_binary, output)
    streams = probe.get("streams", [])
    assert [stream.get("codec_type") for stream in streams] == ["video"]

    video = streams[0]
    assert video.get("codec_name") == "h264"
    assert video.get("pix_fmt") == "yuv420p"
    assert (video.get("width"), video.get("height")) == (_WIDTH, _HEIGHT)
    assert video.get("r_frame_rate") == f"{_FPS}/1"
    assert video.get("avg_frame_rate") == f"{_FPS}/1"
    nb_frames = video.get("nb_frames")
    if nb_frames is not None:
        assert nb_frames == str(_FRAME_COUNT)
    else:
        assert video.get("nb_read_frames") == str(_FRAME_COUNT)


def test_encoding_failure_preserves_existing_output_and_removes_temp_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = _write_canonical_source(tmp_path)
    dataset = validate_source(source)
    output = tmp_path / "out.mp4"
    original_contents = b"existing video"
    output.write_bytes(original_contents)
    original_stat = output.stat()
    missing_ffmpeg = tmp_path / "missing-ffmpeg"
    monkeypatch.setenv(FFMPEG_BINARY_ENV_VAR, str(missing_ffmpeg))

    request = RenderRequest(
        dataset=dataset,
        source_path=source,
        output_path=output,
        theme=TEST_PRESET_NAME,
        duration_seconds=_DURATION_SECONDS,
        fps=2,
        overwrite=True,
    )

    with pytest.raises(FFmpegNotFoundError) as caught:
        render_video(request)

    message = str(caught.value)
    assert str(missing_ffmpeg) in message
    assert "could not be started" in message
    assert output.read_bytes() == original_contents
    output_stat = output.stat()
    assert (output_stat.st_ino, output_stat.st_size, output_stat.st_mtime_ns) == (
        original_stat.st_ino,
        original_stat.st_size,
        original_stat.st_mtime_ns,
    )
    assert {path.name for path in tmp_path.iterdir()} == {
        source.name,
        output.name,
    }
