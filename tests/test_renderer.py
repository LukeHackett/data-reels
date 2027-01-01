"""Tests for the structural frame-renderer contract."""

from collections.abc import Iterator

import pytest

from datareels.charts import FrameRenderer
from datareels.charts.renderer import FrameRenderer as RendererProtocol

_WIDTH = 2
_HEIGHT = 1
_FRAMES = (
    b"\x00\x00\x00\xff\xff\xff",
    b"\x10\x20\x30\x40\x50\x60",
)


class _FakeRenderer(FrameRenderer):
    """Minimal renderer that inherits the protocol's context-manager support."""

    def __init__(self) -> None:
        self.close_calls = 0

    @property
    def frame_count(self) -> int:
        return len(_FRAMES)

    @property
    def frame_size(self) -> tuple[int, int]:
        return (_WIDTH, _HEIGHT)

    def render_frame(self, index: int) -> bytes:
        if not 0 <= index < self.frame_count:
            raise IndexError(index)
        return _FRAMES[index]

    def frames(self) -> Iterator[bytes]:
        for index in range(self.frame_count):
            yield self.render_frame(index)

    def close(self) -> None:
        self.close_calls += 1


def test_protocol_is_exported_from_charts_package() -> None:
    assert FrameRenderer is RendererProtocol


def test_renderer_exposes_ordered_rgb_frames_and_dimensions() -> None:
    renderer = _FakeRenderer()

    assert isinstance(renderer, FrameRenderer)
    assert renderer.frame_count == len(_FRAMES)
    assert renderer.frame_size == (_WIDTH, _HEIGHT)
    assert renderer.render_frame(0) == _FRAMES[0]
    assert tuple(renderer.frames()) == _FRAMES


def test_context_manager_closes_renderer() -> None:
    renderer = _FakeRenderer()

    with renderer as entered:
        assert entered is renderer
        assert renderer.close_calls == 0

    assert renderer.close_calls == 1
    renderer.close()
    assert renderer.close_calls == 2


def test_context_manager_closes_renderer_when_body_raises() -> None:
    renderer = _FakeRenderer()

    with pytest.raises(RuntimeError, match="render failed"):
        with renderer:
            raise RuntimeError("render failed")

    assert renderer.close_calls == 1
