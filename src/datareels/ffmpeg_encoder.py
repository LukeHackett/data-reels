"""FFmpeg subprocess implementation of the :class:`VideoEncoder` protocol.

The adapter streams raw RGB frames to FFmpeg's stdin and writes an H.264 MP4
with ``yuv420p`` pixels and no audio. FFmpeg-specific details stay inside this
module: the executable path, encoder discovery, bitrate, process lifecycle,
and stderr capture are not exposed through the encoder protocol.

The caller supplies a temporary destination path. A successful encode leaves
the completed MP4 at that path so the orchestrator can publish it atomically.
On failure the adapter removes a destination created or modified by the
attempt, while a pre-existing destination that was never touched is preserved.
"""

import os
import subprocess
import tempfile
from collections.abc import Iterable
from os import PathLike
from typing import BinaryIO, Final

from datareels.encoder import (
    FFmpegNotFoundError,
    H264EncoderUnavailableError,
    VideoEncoderError,
    VideoEncodingError,
)

_H264_ENCODER_PREFERENCE: Final[tuple[str, ...]] = ("libopenh264", "libx264")
_MIN_BITRATE_BPS: Final[int] = 200_000
_STDERR_TAIL_BYTES: Final[int] = 4096
_TERMINATE_TIMEOUT_SECONDS: Final[float] = 5.0

# Codec selection depends only on the executable path, so it is shared by all
# encoder instances for the lifetime of the process.
_ENCODER_CACHE: dict[str, str] = {}

_DestinationState = tuple[bool, tuple[int, int, int, int] | None]


def _decode_output(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _available_encoder_names(encoders_output: str) -> set[str]:
    """Extract encoder names from ``ffmpeg -encoders`` output.

    Encoder rows begin with a six-character capability field followed by the
    encoder name. Header and separator rows do not have a name in that
    position, so tokenising is sufficient and avoids matching names that only
    appear in an encoder's descriptive text.
    """

    names: set[str] = set()
    for line in encoders_output.splitlines():
        fields = line.split()
        if len(fields) >= 2:
            names.add(fields[1])
    return names


def _tail_text(text: str, limit: int = _STDERR_TAIL_BYTES) -> str:
    return text.strip()[-limit:]


def _read_stderr_tail(stderr_file: BinaryIO) -> str:
    """Read at most the final ``_STDERR_TAIL_BYTES`` of a stderr file."""

    try:
        stderr_file.flush()
        stderr_file.seek(0, os.SEEK_END)
        end = stderr_file.tell()
        stderr_file.seek(max(0, end - _STDERR_TAIL_BYTES), os.SEEK_SET)
        data = stderr_file.read(_STDERR_TAIL_BYTES)
    except OSError, ValueError:
        return ""
    return _tail_text(_decode_output(data))


def _close_stdin(process: subprocess.Popen[bytes]) -> None:
    stdin = process.stdin
    if stdin is None:
        return
    try:
        stdin.close()
    except OSError, ValueError:
        pass


def _finish_stdin(process: subprocess.Popen[bytes]) -> None:
    """Flush and close FFmpeg's frame input, surfacing write failures."""

    stdin = process.stdin
    if stdin is None:
        return
    try:
        stdin.close()
    except (OSError, ValueError) as exc:
        raise VideoEncodingError(
            f"could not finish writing frames to FFmpeg: {exc}"
        ) from exc


def _terminate_and_reap(process: subprocess.Popen[bytes]) -> None:
    """Close stdin, terminate a running process, and reap it.

    Cleanup is best-effort so it never masks the encoding error that caused
    it. A process that already exited is simply waited on.
    """

    _close_stdin(process)

    try:
        running = process.poll() is None
    except OSError:
        running = False

    if running:
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=_TERMINATE_TIMEOUT_SECONDS)
            return
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
        except OSError:
            pass

    try:
        process.wait(timeout=_TERMINATE_TIMEOUT_SECONDS)
    except OSError, subprocess.TimeoutExpired:
        pass


def _snapshot_destination(path: str) -> _DestinationState:
    """Return whether ``path`` exists and a fingerprint of its current state."""

    try:
        stat_result = os.stat(path)
    except FileNotFoundError:
        return False, None
    except OSError:
        # The path appears to exist but cannot be inspected. Treat it as
        # pre-existing and never remove it on a failed encode.
        return True, None
    fingerprint = (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
    )
    return True, fingerprint


def _cleanup_failed_destination(path: str, state: _DestinationState) -> None:
    """Remove a destination created or modified by a failed encode.

    A destination that existed before the attempt and is unchanged was not
    touched by FFmpeg, so it is left alone. This preserves pre-existing files
    when the executable cannot start.
    """

    existed, previous_fingerprint = state
    try:
        stat_result = os.stat(path)
    except FileNotFoundError:
        return
    except OSError:
        return

    if existed:
        if previous_fingerprint is None:
            return
        current_fingerprint = (
            stat_result.st_dev,
            stat_result.st_ino,
            stat_result.st_size,
            stat_result.st_mtime_ns,
        )
        if current_fingerprint == previous_fingerprint:
            return

    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _bitrate_for(width: int, height: int, fps: int) -> int:
    """Return a deterministic, dimension-aware bitrate with a small-render floor."""

    return max(_MIN_BITRATE_BPS, width * height * fps // 10)


def _validate_encode_arguments(
    frame_count: int, fps: int, width: int, height: int
) -> None:
    for label, value in (
        ("frame_count", frame_count),
        ("fps", fps),
        ("width", width),
        ("height", height),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise VideoEncodingError(f"{label} must be an integer; got {value!r}")
    if frame_count < 1:
        raise VideoEncodingError(f"frame_count must be at least one; got {frame_count}")
    if fps < 1:
        raise VideoEncodingError(f"fps must be at least one; got {fps}")
    if width < 1 or height < 1:
        raise VideoEncodingError(
            f"frame dimensions must be positive; got {width}x{height}"
        )


def _coerce_destination(destination: str | PathLike[str]) -> str:
    try:
        path = os.fspath(destination)
    except TypeError as exc:
        raise VideoEncodingError(
            f"destination must be a filesystem path; got {destination!r}"
        ) from exc
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if not path:
        raise VideoEncodingError("destination must be a non-empty filesystem path")
    return path


class FFmpegVideoEncoder:
    """Encode an incremental RGB frame stream through an FFmpeg subprocess.

    The selected H.264 encoder is discovered once per executable path and
    cached for the process lifetime. ``libopenh264`` is preferred, with
    ``libx264`` as the fallback.
    """

    def __init__(self, binary: str | PathLike[str] = "ffmpeg") -> None:
        try:
            binary_path = os.fspath(binary)
        except TypeError as exc:
            raise ValueError(
                f"FFmpeg binary must be a filesystem path; got {binary!r}"
            ) from exc
        if isinstance(binary_path, bytes):
            binary_path = os.fsdecode(binary_path)
        if not binary_path:
            raise ValueError("FFmpeg binary must be a non-empty executable path")
        self._binary = binary_path
        self._process: subprocess.Popen[bytes] | None = None
        self._closed = False

    @property
    def binary(self) -> str:
        """Return the FFmpeg executable path used by this adapter."""

        return self._binary

    def _select_h264_encoder(self) -> str:
        cached = _ENCODER_CACHE.get(self._binary)
        if cached is not None:
            return cached

        try:
            completed = subprocess.run(
                [self._binary, "-hide_banner", "-encoders"],
                capture_output=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise FFmpegNotFoundError(
                f"FFmpeg executable {self._binary!r} could not be started: {exc}"
            ) from exc

        if completed.returncode != 0:
            diagnostic = _tail_text(_decode_output(completed.stderr))
            message = (
                f"FFmpeg executable {self._binary!r} could not list encoders "
                f"(exit status {completed.returncode})"
            )
            if diagnostic:
                message = f"{message}: {diagnostic}"
            raise FFmpegNotFoundError(message)

        available = _available_encoder_names(_decode_output(completed.stdout))
        for encoder_name in _H264_ENCODER_PREFERENCE:
            if encoder_name in available:
                _ENCODER_CACHE[self._binary] = encoder_name
                return encoder_name

        supported = " or ".join(_H264_ENCODER_PREFERENCE)
        raise H264EncoderUnavailableError(
            f"FFmpeg executable {self._binary!r} provides neither {supported} "
            "H.264 encoder"
        )

    def _build_arguments(
        self,
        *,
        codec: str,
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str,
    ) -> list[str]:
        return [
            self._binary,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{width}x{height}",
            "-framerate",
            str(fps),
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            codec,
            "-b:v",
            str(_bitrate_for(width, height, fps)),
            "-pix_fmt",
            "yuv420p",
            "-fps_mode",
            "cfr",
            "-frames:v",
            str(frame_count),
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            destination,
        ]

    def _stream_frames(
        self,
        process: subprocess.Popen[bytes],
        frames: Iterable[bytes],
        frame_count: int,
        width: int,
        height: int,
    ) -> None:
        stdin = process.stdin
        if stdin is None:
            raise VideoEncodingError("FFmpeg stdin is not available for frame input")

        expected_size = width * height * 3
        frame_iterator = iter(frames)

        for frame_index in range(frame_count):
            try:
                frame = next(frame_iterator)
            except StopIteration as exc:
                raise VideoEncodingError(
                    f"frame stream ended after {frame_index} of {frame_count} frames"
                ) from exc

            try:
                actual_size = len(frame)
            except TypeError as exc:
                raise VideoEncodingError(
                    f"frame {frame_index} is not a bytes-like RGB frame"
                ) from exc
            if actual_size != expected_size:
                raise VideoEncodingError(
                    f"frame-size mismatch for frame {frame_index}: got "
                    f"{actual_size} bytes; expected {expected_size} bytes "
                    f"({width}x{height}x3)"
                )
            # Write errors (including a closed FFmpeg stdin) propagate to the
            # caller, which terminates the process and captures diagnostics.
            stdin.write(frame)

    def encode(
        self,
        frames: Iterable[bytes],
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str | PathLike[str],
    ) -> None:
        """Consume exactly ``frame_count`` RGB frames and write an MP4.

        Args:
            frames: Iterable of row-major RGB byte strings.
            frame_count: Exact number of frames to consume and encode.
            fps: Output frame rate in frames per second.
            width: Frame width in pixels.
            height: Frame height in pixels.
            destination: Temporary output media path supplied by the caller.

        Raises:
            FFmpegNotFoundError: If the selected executable cannot be started.
            H264EncoderUnavailableError: If FFmpeg has no supported H.264
                encoder.
            VideoEncodingError: If a frame is invalid, the frame stream fails,
                or FFmpeg cannot produce the output.
        """

        if self._closed:
            raise VideoEncodingError("cannot encode with a closed FFmpegVideoEncoder")
        _validate_encode_arguments(frame_count, fps, width, height)
        destination_path = _coerce_destination(destination)
        codec = self._select_h264_encoder()
        destination_state = _snapshot_destination(destination_path)

        try:
            stderr_file = tempfile.TemporaryFile(
                prefix="datareels-ffmpeg-", suffix=".stderr"
            )
        except OSError as exc:
            raise VideoEncodingError(
                f"could not create a temporary FFmpeg diagnostic file: {exc}"
            ) from exc

        process: subprocess.Popen[bytes] | None = None
        succeeded = False
        try:
            arguments = self._build_arguments(
                codec=codec,
                frame_count=frame_count,
                fps=fps,
                width=width,
                height=height,
                destination=destination_path,
            )
            try:
                process = subprocess.Popen(
                    arguments,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise FFmpegNotFoundError(
                    f"FFmpeg executable {self._binary!r} could not be started: {exc}"
                ) from exc
            self._process = process

            self._stream_frames(process, frames, frame_count, width, height)
            _finish_stdin(process)
            returncode = process.wait()
            if returncode != 0:
                diagnostic = _read_stderr_tail(stderr_file)
                message = (
                    f"FFmpeg failed while encoding {destination_path!r} "
                    f"(exit status {returncode})"
                )
                if diagnostic:
                    message = f"{message}: {diagnostic}"
                raise VideoEncodingError(message)
            succeeded = True
        except Exception as exc:
            if process is not None:
                _terminate_and_reap(process)
                if self._process is process:
                    self._process = None
            if isinstance(exc, VideoEncoderError):
                raise

            diagnostic = _read_stderr_tail(stderr_file)
            exit_status = process.poll() if process is not None else None
            message = f"video encoding failed: {exc}"
            if exit_status is not None:
                message = f"{message} (FFmpeg exit status {exit_status})"
            if diagnostic:
                message = f"{message}: {diagnostic}"
            raise VideoEncodingError(message) from exc
        finally:
            if process is not None:
                _terminate_and_reap(process)
                if self._process is process:
                    self._process = None
            try:
                stderr_file.close()
            except OSError:
                pass
            if not succeeded:
                _cleanup_failed_destination(destination_path, destination_state)

    def close(self) -> None:
        """Release encoder resources; safe to call more than once."""

        process = self._process
        self._process = None
        if process is not None:
            _terminate_and_reap(process)
        self._closed = True


__all__ = ["FFmpegVideoEncoder"]
