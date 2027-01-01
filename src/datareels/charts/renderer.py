"""Structural interface for progressive RGB frame renderers.

A frame renderer consumes prepared frame values and their availability mask;
it never reads source CSV files or invokes source validation. Renderers yield
one contiguous RGB byte string per frame, using row-major
``width * height * 3`` byte layout, so the same contract can feed video
encoders without exposing chart-specific details.

Implementations own a fixed frame count and frame size for their lifetime.
They release figure and image resources through :meth:`FrameRenderer.close`,
which is safe to call repeatedly and is also invoked when the renderer is used
as a context manager.
"""

from collections.abc import Iterator
from types import TracebackType
from typing import Protocol, Self, runtime_checkable


@runtime_checkable
class FrameRenderer(Protocol):
    """Produce an ordered sequence of fixed-size RGB frames.

    ``render_frame(index)`` returns the zero-based frame at ``index`` as
    ``width * height * 3`` RGB bytes. ``frames()`` yields exactly
    :attr:`frame_count` frames in index order. Implementations must derive
    their pixels from prepared frame data, not from CSV files or validation
    state, so callers can render values and availability without repeating
    source ingestion.
    """

    @property
    def frame_count(self) -> int:
        """Return the exact number of frames available in render order."""
        ...

    @property
    def frame_size(self) -> tuple[int, int]:
        """Return the frame dimensions as ``(width, height)`` in pixels."""
        ...

    def render_frame(self, index: int) -> bytes:
        """Return one frame as contiguous ``width * height * 3`` RGB bytes.

        Args:
            index: Zero-based frame index in ``[0, frame_count)``.

        Returns:
            Row-major RGB bytes with exactly three bytes per pixel.
        """
        ...

    def frames(self) -> Iterator[bytes]:
        """Yield exactly :attr:`frame_count` RGB frames in index order."""
        ...

    def close(self) -> None:
        """Release renderer resources; safe to call more than once."""
        ...

    def __enter__(self) -> Self:
        """Enter a renderer scope and return this renderer."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the renderer without suppressing an active exception."""
        self.close()


__all__ = ["FrameRenderer"]
