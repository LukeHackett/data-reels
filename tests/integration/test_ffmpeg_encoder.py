"""Integration tests for the FFmpeg encoder with real short MP4 encodes.

The real-encode tests need an FFmpeg executable that provides ``libopenh264``
or ``libx264`` and an ``ffprobe`` from the same installation. They skip only
when FFmpeg cannot be found or started, or when neither supported H.264
encoder is available; CI installs FFmpeg so those tests run there. Tests that
exercise executable failures with controlled stand-ins do not need FFmpeg and
always run.
"""

import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import BinaryIO, Final, TypedDict, cast

import pytest

from datareels import ffmpeg_encoder
from datareels.encoder import (
    FFmpegNotFoundError,
    H264EncoderUnavailableError,
    VideoEncodingError,
)
from datareels.encoder_factory import (
    FFMPEG_BINARY_ENV_VAR,
    create_video_encoder,
    resolve_ffmpeg_binary,
)
from datareels.ffmpeg_encoder import FFmpegVideoEncoder

_WIDTH: Final[int] = 64
_HEIGHT: Final[int] = 64
_FPS: Final[int] = 5
_FRAME_COUNT: Final[int] = 6
_FRAME_SIZE: Final[int] = _WIDTH * _HEIGHT * 3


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
    duration: str


class _FormatProbe(TypedDict, total=False):
    duration: str


class _ProbeResult(TypedDict, total=False):
    streams: list[_StreamProbe]
    format: _FormatProbe


def _valid_frame() -> bytes:
    return bytes(_FRAME_SIZE)


def _frame_stream(produced: list[int]) -> Iterator[bytes]:
    """Yield a short sequence of distinct solid RGB frames lazily."""

    for index in range(_FRAME_COUNT):
        produced.append(index)
        yield bytes((index * 40 % 256, 32, 224)) * (_WIDTH * _HEIGHT)


@pytest.fixture(scope="module")
def ffmpeg_binary() -> str:
    """Resolve FFmpeg or skip with the actionable installation reason."""

    configured = resolve_ffmpeg_binary()
    resolved = shutil.which(configured)
    if resolved is None:
        pytest.skip(
            f"FFmpeg executable {configured!r} was not found or is not "
            "executable; install FFmpeg or set FFMPEG_BINARY to run the "
            "encoder integration tests"
        )
    return resolved


@pytest.fixture(scope="module")
def h264_codec(ffmpeg_binary: str) -> str:
    """Ensure the resolved FFmpeg can produce H.264 before real encodes."""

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
    """Locate ffprobe beside FFmpeg or on PATH; it is required to verify output."""

    sibling = Path(ffmpeg_binary).with_name("ffprobe")
    for candidate in (str(sibling), "ffprobe"):
        resolved = shutil.which(candidate)
        if resolved is not None:
            return resolved
    pytest.fail(
        f"ffprobe was not found beside {ffmpeg_binary!r} or on PATH; install "
        "the FFmpeg tools so encoder integration tests can inspect the MP4"
    )


def _probe(ffprobe_binary: str, destination: Path) -> _ProbeResult:
    completed = subprocess.run(
        [
            ffprobe_binary,
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,codec_name,pix_fmt,width,height,"
            "r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames,duration:"
            "format=duration",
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


def _record_stderr_streams(monkeypatch: pytest.MonkeyPatch) -> list[BinaryIO]:
    """Record the encoder's temporary stderr files so cleanup is observable."""

    created: list[BinaryIO] = []
    real_temporary_file = tempfile.TemporaryFile

    def recording_temporary_file(
        *, prefix: str | None = None, suffix: str | None = None
    ) -> BinaryIO:
        stream = real_temporary_file(prefix=prefix, suffix=suffix)
        created.append(stream)
        return stream

    monkeypatch.setattr(
        ffmpeg_encoder,
        "tempfile",
        SimpleNamespace(TemporaryFile=recording_temporary_file),
    )
    return created


def test_real_encode_produces_h264_yuv420p_without_audio(
    ffmpeg_binary: str,
    h264_codec: str,
    ffprobe_binary: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert h264_codec in {"libopenh264", "libx264"}
    monkeypatch.setenv(FFMPEG_BINARY_ENV_VAR, ffmpeg_binary)
    destination = tmp_path / "encoded.mp4"
    produced: list[int] = []
    stderr_streams = _record_stderr_streams(monkeypatch)

    encoder = create_video_encoder()
    try:
        assert isinstance(encoder, FFmpegVideoEncoder)
        assert encoder.binary == ffmpeg_binary
        encoder.encode(
            _frame_stream(produced),
            frame_count=_FRAME_COUNT,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )
    finally:
        encoder.close()

    assert produced == list(range(_FRAME_COUNT))
    assert destination.is_file()
    assert {path.name for path in tmp_path.iterdir()} == {destination.name}
    assert len(stderr_streams) == 1
    assert stderr_streams[0].closed

    probe = _probe(ffprobe_binary, destination)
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

    duration_text = video.get("duration")
    if duration_text in (None, "N/A"):
        duration_text = probe.get("format", {}).get("duration")
    assert duration_text is not None
    assert float(duration_text) == pytest.approx(_FRAME_COUNT / _FPS, abs=1 / _FPS)


def test_frame_size_mismatch_removes_temp_output_and_stderr_file(
    ffmpeg_binary: str,
    h264_codec: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert h264_codec in {"libopenh264", "libx264"}
    destination = tmp_path / "partial.mp4"
    stderr_streams = _record_stderr_streams(monkeypatch)
    encoder = FFmpegVideoEncoder(ffmpeg_binary)

    try:
        with pytest.raises(VideoEncodingError) as caught:
            encoder.encode(
                iter([b"short"]),
                frame_count=1,
                fps=_FPS,
                width=_WIDTH,
                height=_HEIGHT,
                destination=destination,
            )
    finally:
        encoder.close()

    assert "frame-size mismatch" in str(caught.value)
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []
    assert len(stderr_streams) == 1
    assert stderr_streams[0].closed


def test_missing_ffmpeg_binary_identifies_executable_and_preserves_destination(
    tmp_path: Path,
) -> None:
    missing_binary = tmp_path / "not-installed" / "ffmpeg"
    destination = tmp_path / "output.mp4"
    destination.write_bytes(b"existing video")
    encoder = FFmpegVideoEncoder(missing_binary)

    try:
        with pytest.raises(FFmpegNotFoundError) as caught:
            encoder.encode(
                iter([_valid_frame()]),
                frame_count=1,
                fps=_FPS,
                width=_WIDTH,
                height=_HEIGHT,
                destination=destination,
            )
    finally:
        encoder.close()

    message = str(caught.value)
    assert str(missing_binary) in message
    assert "could not be started" in message
    assert destination.read_bytes() == b"existing video"


def test_non_zero_ffmpeg_exit_reports_stderr_diagnostic(tmp_path: Path) -> None:
    marker = "synthetic ffmpeg failure: could not open output"
    fake_ffmpeg = tmp_path / "fake-ffmpeg"
    fake_ffmpeg.write_text(
        "#!/bin/sh\n"
        'if [ "$2" = "-encoders" ]; then\n'
        "  printf ' V..... libx264              libx264 H.264\\n'\n"
        "  exit 0\n"
        "fi\n"
        "cat >/dev/null\n"
        'for destination in "$@"; do :; done\n'
        "printf 'partial video' > \"$destination\"\n"
        f"printf '%s\\n' '{marker}' >&2\n"
        "exit 7\n",
        encoding="utf-8",
    )
    fake_ffmpeg.chmod(0o755)
    destination = tmp_path / "output.mp4"
    encoder = FFmpegVideoEncoder(fake_ffmpeg)

    try:
        with pytest.raises(VideoEncodingError) as caught:
            encoder.encode(
                iter([_valid_frame()]),
                frame_count=1,
                fps=_FPS,
                width=_WIDTH,
                height=_HEIGHT,
                destination=destination,
            )
    finally:
        encoder.close()

    message = str(caught.value)
    assert "exit status 7" in message
    assert marker in message
    assert not destination.exists()
    assert {path.name for path in tmp_path.iterdir()} == {fake_ffmpeg.name}
