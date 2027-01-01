"""Tests for the encoder contract and FFmpeg adapter without real encodes.

The FFmpeg adapter is exercised with a scripted ``subprocess.run``/``Popen``
pair. That keeps these tests independent of an FFmpeg installation while still
covering codec discovery, command construction, streaming, diagnostics,
process cleanup, and destination handling.
"""

import os
import subprocess
from collections.abc import Iterable, Iterator
from os import PathLike
from pathlib import Path
from typing import BinaryIO, Final, cast

import pytest

from datareels import ffmpeg_encoder
from datareels.encoder import (
    FFmpegNotFoundError,
    H264EncoderUnavailableError,
    VideoEncoder,
    VideoEncoderError,
    VideoEncodingError,
)
from datareels.encoder_factory import (
    DEFAULT_FFMPEG_BINARY,
    FFMPEG_BINARY_ENV_VAR,
    create_video_encoder,
    resolve_ffmpeg_binary,
)
from datareels.ffmpeg_encoder import _ENCODER_CACHE, FFmpegVideoEncoder

_WIDTH: Final[int] = 2
_HEIGHT: Final[int] = 2
_FRAME_SIZE: Final[int] = _WIDTH * _HEIGHT * 3
_FPS: Final[int] = 5


class FakeEncoder(VideoEncoder):
    """In-memory encoder used to verify substitution at the protocol boundary."""

    def __init__(self) -> None:
        self.frame_sizes: list[int] = []
        self.destinations: list[str] = []
        self.close_calls = 0

    def encode(
        self,
        frames: Iterable[bytes],
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str | PathLike[str],
    ) -> None:
        del fps, width, height
        frame_iterator = iter(frames)
        for _ in range(frame_count):
            self.frame_sizes.append(len(next(frame_iterator)))
        self.destinations.append(os.fspath(destination))

    def close(self) -> None:
        self.close_calls += 1


class _FakeStdin:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> int:
        if self.closed:
            raise ValueError("stdin is closed")
        self.chunks.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


class _FakeProcess:
    """Controllable ``Popen`` result for one encoder invocation."""

    def __init__(self, exit_code: int) -> None:
        self.stdin = _FakeStdin()
        self.exit_code = exit_code
        self.returncode: int | None = None
        self.terminate_calls = 0
        self.kill_calls = 0
        self.wait_calls = 0

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        self.wait_calls += 1
        if self.returncode is None:
            self.returncode = self.exit_code
        return self.returncode

    def terminate(self) -> None:
        self.terminate_calls += 1
        if self.returncode is None:
            self.returncode = -15

    def kill(self) -> None:
        self.kill_calls += 1
        if self.returncode is None:
            self.returncode = -9


class _FakePopen:
    """Record Popen arguments and emulate FFmpeg's observable behaviour."""

    def __init__(
        self,
        *,
        exit_code: int = 0,
        stderr_output: bytes = b"",
        create_destination: bool = True,
    ) -> None:
        self.exit_code = exit_code
        self.stderr_output = stderr_output
        self.create_destination = create_destination
        self.arguments: list[str] = []
        self.keyword_arguments: dict[str, object] = {}
        self.stderr_file: BinaryIO | None = None
        self.process = _FakeProcess(exit_code)

    def __call__(self, arguments: list[str], **kwargs: object) -> _FakeProcess:
        self.arguments = list(arguments)
        self.keyword_arguments = kwargs
        if self.create_destination:
            Path(arguments[-1]).write_bytes(b"encoded video")
        stderr = kwargs.get("stderr")
        if stderr is not None:
            self.stderr_file = cast(BinaryIO, stderr)
            self.stderr_file.write(self.stderr_output)
            self.stderr_file.flush()
        return self.process


@pytest.fixture(autouse=True)
def clear_encoder_cache() -> Iterator[None]:
    """Keep the process-lifetime codec cache isolated between tests."""

    _ENCODER_CACHE.clear()
    yield
    _ENCODER_CACHE.clear()


def _install_encoder_listing(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout: bytes = b"",
    stderr: bytes = b"",
    returncode: int = 0,
    error: OSError | None = None,
) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(
        arguments: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        del kwargs
        calls.append(list(arguments))
        if error is not None:
            raise error
        return subprocess.CompletedProcess(
            arguments,
            returncode,
            stdout=stdout,
            stderr=stderr,
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def _install_fake_popen(
    monkeypatch: pytest.MonkeyPatch,
    **kwargs: object,
) -> _FakePopen:
    fake_popen = _FakePopen(
        exit_code=cast(int, kwargs.get("exit_code", 0)),
        stderr_output=cast(bytes, kwargs.get("stderr_output", b"")),
        create_destination=cast(bool, kwargs.get("create_destination", True)),
    )
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return fake_popen


def _force_codec(
    monkeypatch: pytest.MonkeyPatch,
    encoder: FFmpegVideoEncoder,
    codec: str = "libopenh264",
) -> None:
    monkeypatch.setattr(encoder, "_select_h264_encoder", lambda: codec)


def _valid_frame(fill: int = 0) -> bytes:
    return bytes([fill]) * _FRAME_SIZE


def test_encoder_protocol_accepts_fake_and_ffmpeg_implementations() -> None:
    assert isinstance(FakeEncoder(), VideoEncoder)
    assert isinstance(FFmpegVideoEncoder("ffmpeg"), VideoEncoder)


def test_encoder_error_hierarchy_uses_protocol_base() -> None:
    assert issubclass(FFmpegNotFoundError, VideoEncoderError)
    assert issubclass(H264EncoderUnavailableError, VideoEncoderError)
    assert issubclass(VideoEncodingError, VideoEncoderError)


def test_fake_encoder_can_be_injected_through_protocol_boundary(
    tmp_path: Path,
) -> None:
    fake = FakeEncoder()
    destination = tmp_path / "fake.mp4"

    def encode_with(encoder: VideoEncoder) -> None:
        encoder.encode(
            iter([_valid_frame(1), _valid_frame(2)]),
            frame_count=2,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )

    encode_with(fake)

    assert fake.frame_sizes == [_FRAME_SIZE, _FRAME_SIZE]
    assert fake.destinations == [os.fspath(destination)]
    fake.close()
    fake.close()
    assert fake.close_calls == 2


def test_factory_defaults_to_ffmpeg_on_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(FFMPEG_BINARY_ENV_VAR, raising=False)

    assert resolve_ffmpeg_binary() == DEFAULT_FFMPEG_BINARY == "ffmpeg"
    encoder = create_video_encoder()
    assert isinstance(encoder, FFmpegVideoEncoder)
    assert encoder.binary == "ffmpeg"
    encoder.close()


def test_factory_treats_ffmpeg_binary_override_as_one_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    override = tmp_path / "ffmpeg builds" / "ffmpeg custom"
    monkeypatch.setenv(FFMPEG_BINARY_ENV_VAR, str(override))

    assert resolve_ffmpeg_binary() == str(override)
    encoder = create_video_encoder()
    assert isinstance(encoder, FFmpegVideoEncoder)
    assert encoder.binary == str(override)
    assert " " in encoder.binary
    encoder.close()


def test_encoder_selection_prefers_libopenh264(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_encoder_listing(
        monkeypatch,
        stdout=(
            b" V..... libx264              libx264 H.264\n"
            b" V..... libopenh264          OpenH264 H.264\n"
        ),
    )
    encoder = FFmpegVideoEncoder("ffmpeg")

    assert encoder._select_h264_encoder() == "libopenh264"
    assert calls == [["ffmpeg", "-hide_banner", "-encoders"]]


def test_encoder_selection_falls_back_to_libx264(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_encoder_listing(
        monkeypatch,
        stdout=b" V..... libx264              libx264 H.264\n",
    )

    assert FFmpegVideoEncoder("ffmpeg")._select_h264_encoder() == "libx264"


def test_encoder_selection_is_cached_per_executable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_encoder_listing(
        monkeypatch,
        stdout=b" V..... libopenh264          OpenH264 H.264\n",
    )
    first = FFmpegVideoEncoder("ffmpeg-one")
    second = FFmpegVideoEncoder("ffmpeg-one")
    other = FFmpegVideoEncoder("ffmpeg-two")

    assert first._select_h264_encoder() == "libopenh264"
    assert second._select_h264_encoder() == "libopenh264"
    assert len(calls) == 1

    assert other._select_h264_encoder() == "libopenh264"
    assert len(calls) == 2


def test_encoder_selection_rejects_build_without_h264(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_encoder_listing(
        monkeypatch,
        stdout=b" A..... aac                  AAC encoder\n",
    )

    with pytest.raises(H264EncoderUnavailableError) as caught:
        FFmpegVideoEncoder("ffmpeg")._select_h264_encoder()

    assert "libopenh264 or libx264" in str(caught.value)


def test_missing_ffmpeg_executable_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_encoder_listing(
        monkeypatch,
        error=FileNotFoundError(2, "No such file or directory"),
    )
    encoder = FFmpegVideoEncoder("missing ffmpeg")

    with pytest.raises(FFmpegNotFoundError) as caught:
        encoder._select_h264_encoder()

    assert "missing ffmpeg" in str(caught.value)
    assert "could not be started" in str(caught.value)
    assert isinstance(caught.value.__cause__, FileNotFoundError)


def test_encoder_listing_failure_includes_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_encoder_listing(
        monkeypatch,
        stderr=b"encoder listing is unsupported\n",
        returncode=2,
    )

    with pytest.raises(FFmpegNotFoundError) as caught:
        FFmpegVideoEncoder("ffmpeg")._select_h264_encoder()

    message = str(caught.value)
    assert "exit status 2" in message
    assert "encoder listing is unsupported" in message


def test_ffmpeg_arguments_describe_raw_rgb_mp4_stream(tmp_path: Path) -> None:
    destination = tmp_path / "output.mp4"
    encoder = FFmpegVideoEncoder("ffmpeg")

    arguments = encoder._build_arguments(
        codec="libopenh264",
        frame_count=60,
        fps=30,
        width=180,
        height=320,
        destination=str(destination),
    )

    assert arguments == [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgb24",
        "-video_size",
        "180x320",
        "-framerate",
        "30",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libopenh264",
        "-b:v",
        "200000",
        "-pix_fmt",
        "yuv420p",
        "-fps_mode",
        "cfr",
        "-frames:v",
        "60",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(destination),
    ]


def test_bitrate_scales_with_frame_area_and_rate() -> None:
    assert ffmpeg_encoder._bitrate_for(180, 320, 30) == 200_000
    assert ffmpeg_encoder._bitrate_for(1920, 1080, 30) == 6_220_800


def test_encode_streams_exactly_the_requested_frames(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_popen = _install_fake_popen(monkeypatch)
    encoder = FFmpegVideoEncoder("ffmpeg")
    _force_codec(monkeypatch, encoder)
    destination = tmp_path / "output.mp4"
    produced: list[int] = []

    def frames() -> Iterator[bytes]:
        for index in range(3):
            produced.append(index)
            yield _valid_frame(index)

    encoder.encode(
        frames(),
        frame_count=2,
        fps=_FPS,
        width=_WIDTH,
        height=_HEIGHT,
        destination=destination,
    )

    assert produced == [0, 1]
    assert fake_popen.process.stdin.chunks == [_valid_frame(0), _valid_frame(1)]
    assert fake_popen.process.stdin.closed
    assert fake_popen.keyword_arguments["stdin"] == subprocess.PIPE
    assert fake_popen.keyword_arguments["stdout"] == subprocess.DEVNULL
    assert destination.read_bytes() == b"encoded video"
    assert fake_popen.stderr_file is not None
    assert fake_popen.stderr_file.closed
    encoder.close()


def test_frame_size_mismatch_cleans_process_and_destination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_popen = _install_fake_popen(monkeypatch)
    encoder = FFmpegVideoEncoder("ffmpeg")
    _force_codec(monkeypatch, encoder)
    destination = tmp_path / "output.mp4"

    with pytest.raises(VideoEncodingError) as caught:
        encoder.encode(
            iter([b"short"]),
            frame_count=1,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )

    message = str(caught.value)
    assert "frame-size mismatch" in message
    assert f"expected {_FRAME_SIZE} bytes" in message
    assert fake_popen.process.stdin.closed
    assert fake_popen.process.terminate_calls >= 1
    assert not destination.exists()
    assert fake_popen.stderr_file is not None
    assert fake_popen.stderr_file.closed


def test_frame_iterator_failure_preserves_cause_and_cleans_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_popen = _install_fake_popen(monkeypatch)
    encoder = FFmpegVideoEncoder("ffmpeg")
    _force_codec(monkeypatch, encoder)
    destination = tmp_path / "output.mp4"
    failure = RuntimeError("source frame stream failed")

    def frames() -> Iterator[bytes]:
        yield _valid_frame()
        raise failure

    with pytest.raises(VideoEncodingError) as caught:
        encoder.encode(
            frames(),
            frame_count=2,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )

    assert "source frame stream failed" in str(caught.value)
    assert caught.value.__cause__ is failure
    assert fake_popen.process.stdin.closed
    assert fake_popen.process.terminate_calls >= 1
    assert not destination.exists()


def test_non_zero_exit_reports_stderr_tail_and_removes_modified_destination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    diagnostic = (
        b"HEADER-MARKER-THAT-SHOULD-NOT-BE-IN-THE-TAIL\n"
        + b"x" * 5000
        + b"\nFINAL DIAGNOSTIC\n"
    )
    fake_popen = _install_fake_popen(
        monkeypatch,
        exit_code=1,
        stderr_output=diagnostic,
    )
    encoder = FFmpegVideoEncoder("ffmpeg")
    _force_codec(monkeypatch, encoder)
    destination = tmp_path / "output.mp4"
    destination.write_bytes(b"previous video")

    with pytest.raises(VideoEncodingError) as caught:
        encoder.encode(
            iter([_valid_frame()]),
            frame_count=1,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )

    message = str(caught.value)
    assert "exit status 1" in message
    assert "FINAL DIAGNOSTIC" in message
    assert "HEADER-MARKER-THAT-SHOULD-NOT-BE-IN-THE-TAIL" not in message
    assert not destination.exists()
    assert fake_popen.stderr_file is not None
    assert fake_popen.stderr_file.closed


def test_start_failure_preserves_untouched_preexisting_destination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_encoder_listing(
        monkeypatch,
        stdout=b" V..... libopenh264          OpenH264 H.264\n",
    )

    def fail_popen(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise OSError("permission denied")

    monkeypatch.setattr(subprocess, "Popen", fail_popen)
    destination = tmp_path / "output.mp4"
    destination.write_bytes(b"previous video")
    encoder = FFmpegVideoEncoder("ffmpeg")

    with pytest.raises(FFmpegNotFoundError) as caught:
        encoder.encode(
            iter([_valid_frame()]),
            frame_count=1,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=destination,
        )

    assert "could not be started" in str(caught.value)
    assert destination.read_bytes() == b"previous video"


def test_closed_encoder_rejects_encoding(tmp_path: Path) -> None:
    encoder = FFmpegVideoEncoder("ffmpeg")
    encoder.close()

    with pytest.raises(VideoEncodingError, match="closed"):
        encoder.encode(
            iter([_valid_frame()]),
            frame_count=1,
            fps=_FPS,
            width=_WIDTH,
            height=_HEIGHT,
            destination=tmp_path / "output.mp4",
        )
