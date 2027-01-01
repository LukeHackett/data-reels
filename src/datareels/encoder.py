"""Structural video-encoder contract and encoder-independent errors.

The rest of DataReels depends on :class:`VideoEncoder`, not on a concrete
encoder implementation. Frames are supplied as an iterable of contiguous
RGB byte strings and must be consumed incrementally, so an encoder never needs
to hold a complete video in memory. The destination passed to ``encode`` is a
temporary media path chosen by the caller; output publication remains outside
the encoder boundary.

This module intentionally uses only the standard library. In particular, it
contains no FFmpeg-specific parameters, environment-variable handling, or
subprocess concepts. Concrete adapters live in separate modules and translate
their failures into the generic errors defined here.
"""

from collections.abc import Iterable
from os import PathLike
from typing import Protocol, runtime_checkable


class VideoEncoderError(Exception):
    """Base error raised when a video encoder cannot produce its output."""


class FFmpegNotFoundError(VideoEncoderError):
    """Raised when the selected FFmpeg executable cannot be found or started."""


class H264EncoderUnavailableError(VideoEncoderError):
    """Raised when the selected FFmpeg build has no supported H.264 encoder."""


class VideoEncodingError(VideoEncoderError):
    """Raised when encoding fails or the supplied frame stream is invalid."""


@runtime_checkable
class VideoEncoder(Protocol):
    """Consume an RGB frame stream and write one encoded video.

    Implementations must read ``frames`` lazily and release resources through
    :meth:`close`. ``close`` must be safe to call more than once. A failed
    encode raises a :class:`VideoEncoderError` subclass; the caller remains
    responsible for removing temporary output on failure.
    """

    def encode(
        self,
        frames: Iterable[bytes],
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str | PathLike[str],
    ) -> None:
        """Encode exactly ``frame_count`` RGB frames to ``destination``.

        Args:
            frames: Iterable of row-major RGB byte strings. Each frame must
                contain exactly ``width * height * 3`` bytes.
            frame_count: Exact number of frames to consume and encode.
            fps: Output frame rate in frames per second.
            width: Frame width in pixels.
            height: Frame height in pixels.
            destination: Temporary output media path supplied by the caller.

        Raises:
            VideoEncoderError: If the frame stream is invalid or encoding
                cannot be completed.
        """
        ...

    def close(self) -> None:
        """Release encoder resources; safe to call more than once."""
        ...


__all__ = [
    "FFmpegNotFoundError",
    "H264EncoderUnavailableError",
    "VideoEncoder",
    "VideoEncoderError",
    "VideoEncodingError",
]
