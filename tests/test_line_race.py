"""Tests for progressive line-race rendering and RGB frame output."""

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pytest
from matplotlib import dates as mdates
from matplotlib import get_data_path
from matplotlib.colors import to_hex
from matplotlib.font_manager import FontProperties
from matplotlib.image import imsave
from numpy.typing import NDArray

from datareels.charts.line_race import (
    LineRaceRenderer,
    compute_axis_ranges,
    horizontal_limits,
    select_frame_samples,
    vertical_limits,
)
from datareels.interpolate import FrameDataset
from datareels.theme import (
    TEST_PRESET_NAME,
    Theme,
    Watermark,
    WatermarkCorner,
    get_theme_preset,
)

_DEFAULT_TIMESTAMPS: tuple[str, ...] = (
    "2024-01-01",
    "2024-01-02",
    "2024-01-03",
    "2024-01-04",
)


def make_frame_data(
    values: Mapping[str, Sequence[float]],
    available: Mapping[str, Sequence[bool]] | None = None,
    *,
    timestamps: Sequence[str] = _DEFAULT_TIMESTAMPS,
) -> FrameDataset:
    """Build a prepared frame dataset with a UTC frame index."""

    index = pd.DatetimeIndex(
        [pd.Timestamp(timestamp, tz="UTC") for timestamp in timestamps]
    )
    series_ids = list(values)
    value_frame = pd.DataFrame(
        {
            series_id: pd.Series(
                values[series_id],
                index=index,
                dtype="float64",
            )
            for series_id in series_ids
        },
        index=index,
        columns=series_ids,
    )
    availability = (
        {series_id: [True] * len(index) for series_id in series_ids}
        if available is None
        else available
    )
    available_frame = pd.DataFrame(
        {
            series_id: pd.Series(
                availability[series_id],
                index=index,
                dtype=bool,
            )
            for series_id in series_ids
        },
        index=index,
        columns=series_ids,
    )
    return FrameDataset(values=value_frame, available=available_frame)


def make_theme(base: Theme, **overrides: Any) -> Theme:
    """Return a copy of ``base`` with selected values replaced."""

    values: dict[str, Any] = {
        "width": base.width,
        "height": base.height,
        "background": base.background,
        "palette": base.palette,
        "font_family": base.font_family,
        "font_path": base.font_path,
        "font_scale": base.font_scale,
        "safe_area": base.safe_area,
        "watermark": base.watermark,
        "text_colour": base.text_colour,
        "grid_colour": base.grid_colour,
    }
    values.update(overrides)
    return Theme(**values)


def frame_pixels(frame: bytes, theme: Theme) -> NDArray[np.uint8]:
    """Decode row-major RGB bytes into a height-by-width-by-three array."""

    assert len(frame) == theme.width * theme.height * 3
    return np.frombuffer(frame, dtype=np.uint8).reshape(
        theme.height,
        theme.width,
        3,
    )


def numeric_dates(timestamps: Sequence[pd.Timestamp]) -> list[float]:
    """Convert UTC timestamps to Matplotlib's horizontal axis units."""

    converted = mdates.date2num(list(timestamps))  # type: ignore[no-untyped-call]
    return [float(value) for value in converted]


def write_rgba_image(path: Path, rgba: NDArray[np.uint8]) -> Path:
    """Write a small RGBA PNG that can be loaded by the renderer."""

    imsave(path, rgba)
    return path


def test_frames_have_preset_dimensions_and_exact_rgb_layout() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0), "B": (4.0, 3.0, 2.0, 1.0)})
    theme = get_theme_preset(TEST_PRESET_NAME)

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer.frame_size == (180, 320)
        assert renderer.frame_count == len(frame_data.values.index) == 4
        frames = [renderer.render_frame(index) for index in range(renderer.frame_count)]

    for frame in frames:
        assert isinstance(frame, bytes)
        assert len(frame) == 180 * 320 * 3
        pixels = frame_pixels(frame, theme)
        assert pixels.shape == (320, 180, 3)
        assert pixels.flags.c_contiguous
        assert np.count_nonzero(pixels) > 0


def test_frame_iteration_matches_indexed_render_order() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 4.0, 8.0)})

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        frames = tuple(renderer.frames())
        indexed = tuple(
            renderer.render_frame(index) for index in range(renderer.frame_count)
        )

    assert len(frames) == renderer.frame_count
    assert frames == indexed
    assert len(set(frames)) == len(frames)


def test_progressive_reveal_contains_only_current_and_past_samples() -> None:
    frame_data = make_frame_data(
        {"A": (10.0, 20.0, 30.0, 40.0)},
        {"A": (True, False, True, True)},
    )
    index = frame_data.values.index

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        for frame_index, frame_timestamp in enumerate(index):
            renderer.render_frame(frame_index)
            selected = select_frame_samples(frame_data, frame_index)["A"]
            line = renderer._lines["A"]

            if not frame_data.available.iat[frame_index, 0]:
                expected_indices = []
            else:
                expected_indices = [
                    sample_index
                    for sample_index in range(frame_index + 1)
                    if frame_data.available.iat[sample_index, 0]
                ]
            expected_timestamps = tuple(
                index[sample_index] for sample_index in expected_indices
            )
            expected_values = tuple(
                frame_data.values.iat[sample_index, 0]
                for sample_index in expected_indices
            )

            assert selected.timestamps == expected_timestamps
            assert selected.values == expected_values
            assert all(
                timestamp <= frame_timestamp for timestamp in selected.timestamps
            )
            np.testing.assert_allclose(
                np.asarray(line.get_xdata(), dtype=float),
                numeric_dates(expected_timestamps),
            )
            np.testing.assert_allclose(
                np.asarray(line.get_ydata(), dtype=float),
                expected_values,
            )


def test_unavailable_current_series_omits_line_and_marker() -> None:
    frame_data = make_frame_data(
        {
            "A": (1.0, 2.0, 3.0, 4.0),
            "B": (5.0, 6.0, 7.0, 8.0),
            "C": (9.0, 9.0, 9.0, 9.0),
        },
        {
            "A": (True, True, True, True),
            "B": (True, True, False, False),
            "C": (False, False, False, False),
        },
    )

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        renderer.render_frame(1)
        assert np.asarray(renderer._lines["B"].get_xydata()).shape == (2, 2)
        assert np.asarray(renderer._markers["B"].get_xydata()).shape == (1, 2)

        renderer.render_frame(2)
        assert np.asarray(renderer._lines["B"].get_xydata()).size == 0
        assert np.asarray(renderer._markers["B"].get_xydata()).size == 0
        assert select_frame_samples(frame_data, 2)["B"].empty

        renderer.render_frame(3)
        assert np.asarray(renderer._lines["C"].get_xydata()).size == 0
        assert np.asarray(renderer._markers["C"].get_xydata()).size == 0
        assert np.asarray(renderer._lines["A"].get_xydata()).shape == (4, 2)
        assert np.asarray(renderer._markers["A"].get_xydata()).shape == (1, 2)


def test_axes_are_fixed_and_cover_full_time_and_available_values() -> None:
    frame_data = make_frame_data(
        {
            "A": (1.0, 2.0, 3.0, 4.0),
            "B": (100.0, -50.0, 2.0, 2.0),
        },
        {
            "A": (True, True, True, True),
            "B": (False, True, True, True),
        },
    )
    index = frame_data.values.index

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        x_limits = []
        y_limits = []
        for frame_index in range(renderer.frame_count):
            renderer.render_frame(frame_index)
            x_limits.append(tuple(float(value) for value in renderer.axes.get_xlim()))
            y_limits.append(tuple(float(value) for value in renderer.axes.get_ylim()))

        assert x_limits == [x_limits[0]] * renderer.frame_count
        assert y_limits == [y_limits[0]] * renderer.frame_count
        assert x_limits[0] == pytest.approx(numeric_dates((index[0], index[-1])))
        assert y_limits[0] == pytest.approx((-50.0, 4.0))
        assert renderer.axis_ranges.x_limits == (index[0], index[-1])
        assert renderer.axis_ranges.y_limits == (-50.0, 4.0)

    assert horizontal_limits(frame_data, 0) == (index[0], index[-1])
    assert horizontal_limits(frame_data, 3) == (index[0], index[-1])
    assert vertical_limits(frame_data, 0) == (-50.0, 4.0)
    assert vertical_limits(frame_data, 3) == (-50.0, 4.0)
    assert compute_axis_ranges(frame_data, 1) == compute_axis_ranges(frame_data, 3)


@pytest.mark.parametrize(
    ("constant", "expected"),
    [(5.0, (4.75, 5.25)), (0.0, (-1.0, 1.0))],
)
def test_equal_value_vertical_range_expands_deterministically(
    constant: float,
    expected: tuple[float, float],
) -> None:
    frame_data = make_frame_data({"A": (constant, constant, constant, constant)})

    assert vertical_limits(frame_data) == expected
    assert vertical_limits(frame_data, 0) == expected
    assert vertical_limits(frame_data, 3) == expected
    assert compute_axis_ranges(frame_data).y_limits == expected
    assert expected[0] < constant < expected[1]

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        for frame_index in range(renderer.frame_count):
            renderer.render_frame(frame_index)
            assert tuple(renderer.axes.get_ylim()) == pytest.approx(expected)


def test_available_series_have_leading_markers_and_stable_colours() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0), "B": (4.0, 3.0, 2.0, 1.0)})
    theme = get_theme_preset(TEST_PRESET_NAME)

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer.series_colours == theme.series_colours(("A", "B"))
        for frame_index in range(renderer.frame_count):
            renderer.render_frame(frame_index)
            for series_id in ("A", "B"):
                marker = renderer._markers[series_id]
                selected = select_frame_samples(frame_data, frame_index)[series_id]
                points = np.asarray(marker.get_xydata(), dtype=float)

                assert points.shape == (1, 2)
                assert points[0, 0] == pytest.approx(
                    numeric_dates((selected.timestamps[-1],))[0]
                )
                assert points[0, 1] == pytest.approx(selected.values[-1])
                assert marker.get_marker() == "o"
                assert (
                    to_hex(marker.get_markerfacecolor())
                    == (renderer.series_colours[series_id])
                )
                assert (
                    to_hex(marker.get_markeredgecolor())
                    == (renderer.series_colours[series_id])
                )
                assert (
                    to_hex(renderer._lines[series_id].get_color())
                    == (renderer.series_colours[series_id])
                )


def test_series_colours_use_sorted_ids_and_palette_cycling() -> None:
    frame_data = make_frame_data(
        {
            "C": (3.0, 3.0, 3.0, 3.0),
            "A": (1.0, 1.0, 1.0, 1.0),
            "B": (2.0, 2.0, 2.0, 2.0),
        }
    )
    theme = make_theme(
        get_theme_preset(TEST_PRESET_NAME),
        palette=("#ff0000", "#00ff00"),
    )

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer.series_colours == {
            "A": "#ff0000",
            "B": "#00ff00",
            "C": "#ff0000",
        }
        for line in renderer._lines.values():
            assert to_hex(line.get_color()) in {"#ff0000", "#00ff00"}


def test_title_is_rendered_inside_safe_area() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})
    theme = get_theme_preset(TEST_PRESET_NAME)

    with LineRaceRenderer(frame_data, theme) as untitled:
        untitled_frame = untitled.render_frame(0)
        assert untitled.title is None
        assert untitled._title_artist is None

    with LineRaceRenderer(frame_data, theme, title="Race Title") as renderer:
        titled_frame = renderer.render_frame(0)
        title_artist = renderer._title_artist

        assert renderer.title == "Race Title"
        assert title_artist is not None
        assert title_artist.get_text() == "Race Title"
        bounds = title_artist.get_window_extent()
        safe = theme.safe_area
        assert bounds.x0 >= safe.left * theme.width
        assert bounds.x1 <= (1.0 - safe.right) * theme.width
        assert bounds.y0 >= safe.bottom * theme.height
        assert bounds.y1 <= (1.0 - safe.top) * theme.height

    assert titled_frame != untitled_frame


def test_watermark_is_composited_into_every_frame(tmp_path: Path) -> None:
    rgba = np.zeros((8, 8, 4), dtype=np.uint8)
    rgba[:, :, 0] = 255
    rgba[:, :, 3] = 255
    image_path = write_rgba_image(tmp_path / "watermark.png", rgba)
    watermark = Watermark(
        image_path=image_path,
        opacity=1.0,
        position=WatermarkCorner.BOTTOM_RIGHT,
        width_fraction=0.5,
    )
    base = get_theme_preset(TEST_PRESET_NAME)
    theme = make_theme(base, watermark=watermark)
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, base) as plain_renderer:
        plain_frame = plain_renderer.render_frame(0)
        assert plain_renderer.theme.watermark is None
        assert plain_renderer._watermark is None

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer._watermark is not None
        for frame_index in range(renderer.frame_count):
            frame = renderer.render_frame(frame_index)
            pixels = frame_pixels(frame, theme)
            assert frame != plain_frame
            assert tuple(int(channel) for channel in pixels[-1, -1]) == (255, 0, 0)


def test_rgb_channel_order_matches_configured_background() -> None:
    theme = make_theme(get_theme_preset(TEST_PRESET_NAME), background="#123456")
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, theme) as renderer:
        frame = renderer.render_frame(0)

    assert len(frame) == theme.width * theme.height * 3
    pixels = frame_pixels(frame, theme)
    background_pixel = tuple(int(channel) for channel in pixels[theme.height // 2, 2])
    assert background_pixel == (0x12, 0x34, 0x56)
    assert np.any(np.all(pixels == (0x12, 0x34, 0x56), axis=2))


def test_explicit_background_text_and_grid_colours_are_applied() -> None:
    theme = make_theme(
        get_theme_preset(TEST_PRESET_NAME),
        background="#101010",
        text_colour="#eeeeee",
        grid_colour="#333333",
    )
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, theme, title="Colours") as renderer:
        frame = renderer.render_frame(0)
        assert renderer.background_colour == "#101010"
        assert renderer.text_colour == "#eeeeee"
        assert renderer.grid_colour == "#333333"
        assert to_hex(renderer.figure.get_facecolor()) == "#101010"
        assert to_hex(renderer.axes.get_facecolor()) == "#101010"
        for label in (
            *renderer.axes.get_xticklabels(),
            *renderer.axes.get_yticklabels(),
        ):
            assert label.get_color() == "#eeeeee"
        for spine in renderer.axes.spines.values():
            assert to_hex(spine.get_edgecolor()) == "#333333"
        grid_lines = (
            *renderer.axes.xaxis.get_gridlines(),
            *renderer.axes.yaxis.get_gridlines(),
        )
        assert grid_lines
        for grid_line in grid_lines:
            assert to_hex(grid_line.get_color()) == "#333333"
        assert renderer._title_artist is not None
        assert to_hex(renderer._title_artist.get_color()) == "#eeeeee"

    pixels = frame_pixels(frame, theme)
    assert np.any(np.all(pixels == (0x10, 0x10, 0x10), axis=2))


@pytest.mark.parametrize(
    ("background", "text_colour", "grid_colour"),
    [
        ("#ffffff", "#000000", "#d9d9d9"),
        ("#101010", "#ffffff", "#404040"),
    ],
)
def test_text_and_grid_colours_are_derived_from_background(
    background: str,
    text_colour: str,
    grid_colour: str,
) -> None:
    theme = make_theme(get_theme_preset(TEST_PRESET_NAME), background=background)
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer.text_colour == text_colour
        assert renderer.grid_colour == grid_colour


def test_custom_font_path_is_registered_for_renderer(tmp_path: Path) -> None:
    source = Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
    font_path = tmp_path / "custom-font.ttf"
    shutil.copyfile(source, font_path)
    theme = make_theme(get_theme_preset(TEST_PRESET_NAME), font_path=font_path)
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, theme) as renderer:
        assert renderer.theme.font_path == font_path
        assert renderer.font_family == FontProperties(fname=str(font_path)).get_name()
        assert len(renderer.render_frame(0)) == theme.width * theme.height * 3


def test_renderer_uses_a_private_snapshot_of_frame_data() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})
    theme = get_theme_preset(TEST_PRESET_NAME)

    with LineRaceRenderer(frame_data, theme) as renderer:
        pd.testing.assert_frame_equal(renderer.frame_data.values, frame_data.values)
        pd.testing.assert_frame_equal(
            renderer.frame_data.available,
            frame_data.available,
        )
        assert renderer.frame_data.values is not frame_data.values
        assert renderer.frame_data.available is not frame_data.available

        frame_data.values.iloc[0, 0] = 999.0
        renderer.render_frame(0)
        assert np.asarray(renderer._lines["A"].get_ydata()) == pytest.approx([1.0])


def test_close_is_idempotent_and_releases_render_resources() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})
    renderer = LineRaceRenderer(frame_data, TEST_PRESET_NAME)

    renderer.close()
    renderer.close()

    assert renderer.is_closed
    assert renderer._lines == {}
    assert renderer._markers == {}
    assert renderer._watermark is None
    with pytest.raises(RuntimeError, match="closed"):
        renderer.render_frame(0)
    with pytest.raises(RuntimeError, match="closed"):
        tuple(renderer.frames())


def test_context_manager_closes_on_success_and_exception() -> None:
    frame_data = make_frame_data({"A": (1.0, 2.0, 3.0, 4.0)})

    with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as renderer:
        assert not renderer.is_closed
        assert len(renderer.render_frame(0)) == 180 * 320 * 3
    assert renderer.is_closed

    with pytest.raises(RuntimeError, match="render failed"):
        with LineRaceRenderer(frame_data, TEST_PRESET_NAME) as scoped:
            raise RuntimeError("render failed")
    assert scoped.is_closed
