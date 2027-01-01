"""Progressive line-race rendering into fixed-size RGB frames.

The renderer consumes only prepared :class:`~datareels.interpolate.FrameDataset`
values and their availability mask. It owns one Agg figure, keeps axis limits
fixed for the lifetime of a render, reveals each series progressively, and
converts Agg's RGBA pixels to contiguous RGB bytes.

The module-level sample-selection and axis-range helpers are intentionally
independent of Matplotlib so their data semantics can be tested directly.
"""

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from numbers import Integral
from types import TracebackType
from typing import Final, Self, cast, overload

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from matplotlib import dates as mdates
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_rgb
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties, fontManager
from matplotlib.image import imread
from matplotlib.lines import Line2D

from datareels.charts.renderer import FrameRenderer
from datareels.interpolate import FrameDataset
from datareels.theme import Theme, get_theme_preset

_DPI: Final[int] = 100
_DEFAULT_TEXT_COLOUR: Final[str] = "#000000"
_DEFAULT_DARK_TEXT_COLOUR: Final[str] = "#ffffff"
_DEFAULT_LIGHT_GRID_COLOUR: Final[str] = "#d9d9d9"
_DEFAULT_DARK_GRID_COLOUR: Final[str] = "#404040"
_TITLE_BASE_SIZE: Final[float] = 32.0
_LABEL_BASE_SIZE: Final[float] = 16.0
_TICK_BASE_SIZE: Final[float] = 14.0
_LEGEND_BASE_SIZE: Final[float] = 14.0
_LINE_BASE_WIDTH: Final[float] = 3.0
_MARKER_BASE_SIZE: Final[float] = 9.0


class LineRaceRenderError(RuntimeError):
    """Raised when a line-race frame cannot be rendered."""


@dataclass(frozen=True, slots=True)
class SeriesSamples(Sequence[tuple[pd.Timestamp, float]]):
    """The available samples for one series up to and including a frame.

    The object behaves as a sequence of ``(timestamp, value)`` pairs and also
    exposes parallel timestamp and value tuples for callers that prefer
    column-oriented access. An unavailable series has an empty selection.
    """

    timestamps: tuple[pd.Timestamp, ...]
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.timestamps) != len(self.values):
            raise ValueError("sample timestamps and values must have equal lengths")

    @property
    def times(self) -> tuple[pd.Timestamp, ...]:
        """Return the selected timestamps."""

        return self.timestamps

    @property
    def samples(self) -> tuple[tuple[pd.Timestamp, float], ...]:
        """Return the selection as ``(timestamp, value)`` pairs."""

        return tuple(zip(self.timestamps, self.values, strict=True))

    @property
    def empty(self) -> bool:
        """Whether this selection contains no samples."""

        return not self.timestamps

    @property
    def index(self) -> pd.DatetimeIndex:
        """Return selected timestamps as a DatetimeIndex."""

        return pd.DatetimeIndex(self.timestamps)

    def as_tuples(self) -> tuple[tuple[pd.Timestamp, float], ...]:
        """Return the selection as ``(timestamp, value)`` pairs."""

        return self.samples

    def to_frame(self) -> pd.DataFrame:
        """Return the selection as a two-column DataFrame."""

        return pd.DataFrame(
            {
                "timestamp": pd.Series(self.timestamps, dtype="datetime64[ns, UTC]"),
                "value": pd.Series(self.values, dtype="float64"),
            }
        )

    def __len__(self) -> int:
        return len(self.timestamps)

    @overload
    def __getitem__(self, index: int) -> tuple[pd.Timestamp, float]: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[tuple[pd.Timestamp, float], ...]: ...

    def __getitem__(
        self, index: int | slice
    ) -> tuple[pd.Timestamp, float] | tuple[tuple[pd.Timestamp, float], ...]:
        return self.samples[index]


@dataclass(frozen=True, slots=True)
class AxisRanges:
    """Fixed source-time and value ranges shared by every frame."""

    x_limits: tuple[pd.Timestamp, pd.Timestamp]
    y_limits: tuple[float, float]

    @property
    def x_min(self) -> pd.Timestamp:
        """Return the first horizontal limit."""

        return self.x_limits[0]

    @property
    def x_max(self) -> pd.Timestamp:
        """Return the second horizontal limit."""

        return self.x_limits[1]

    @property
    def y_min(self) -> float:
        """Return the lower vertical limit."""

        return self.y_limits[0]

    @property
    def y_max(self) -> float:
        """Return the upper vertical limit."""

        return self.y_limits[1]

    @property
    def horizontal_limits(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        """Return the horizontal limits under a descriptive alias."""

        return self.x_limits

    @property
    def vertical_limits(self) -> tuple[float, float]:
        """Return the vertical limits under a descriptive alias."""

        return self.y_limits

    @property
    def time_limits(self) -> tuple[pd.Timestamp, pd.Timestamp]:
        """Return the source-time limits."""

        return self.x_limits

    @property
    def value_limits(self) -> tuple[float, float]:
        """Return the source-value limits."""

        return self.y_limits

    def __iter__(self) -> Iterator[tuple[object, ...]]:
        # This keeps tuple-unpacking convenient without conflating the two
        # differently typed axis ranges.
        yield self.x_limits
        yield self.y_limits


def _frame_index(frame_data: FrameDataset) -> pd.DatetimeIndex:
    """Return the frame index as a DatetimeIndex."""

    index = frame_data.values.index
    if not isinstance(index, pd.DatetimeIndex):
        raise TypeError("frame dataset index must be a pandas DatetimeIndex")
    return index


def select_frame_samples(
    frame_data: FrameDataset,
    frame_index: int,
) -> dict[str, SeriesSamples]:
    """Select available samples at or before ``frame_index`` for every series.

    A series whose availability is false at ``frame_index`` receives an empty
    selection even when it was available in earlier frames. Otherwise its
    selection contains the available samples from frame zero through the
    current frame, preserving the frame timeline order.

    Args:
        frame_data: Prepared frame values and their authoritative availability
            mask.
        frame_index: Zero-based frame position, valid in
            ``[0, len(frame_data.values.index))``.

    Raises:
        IndexError: If ``frame_index`` is outside the frame dataset.
        TypeError: If the frame index is not a DatetimeIndex.
    """

    index = _frame_index(frame_data)
    frame_count = len(index)
    if isinstance(frame_index, bool) or not isinstance(frame_index, Integral):
        raise TypeError(f"frame index must be an integer; got {frame_index!r}")
    frame_index = int(frame_index)
    if not 0 <= frame_index < frame_count:
        raise IndexError(f"frame index {frame_index} is outside [0, {frame_count})")

    values = frame_data.values
    available = frame_data.available
    selected: dict[str, SeriesSamples] = {}

    for position in sorted(
        range(len(values.columns)),
        key=lambda column_position: str(values.columns[column_position]),
    ):
        raw_series_id = values.columns[position]
        series_id = str(raw_series_id)
        currently_available = bool(available.iat[frame_index, position])
        if not currently_available:
            selected[series_id] = SeriesSamples(timestamps=(), values=())
            continue

        timestamps: list[pd.Timestamp] = []
        series_values: list[float] = []
        for sample_index in range(frame_index + 1):
            if not bool(available.iat[sample_index, position]):
                continue
            if index[sample_index] > index[frame_index]:
                continue
            timestamps.append(index[sample_index])
            series_values.append(float(values.iat[sample_index, position]))
        selected[series_id] = SeriesSamples(
            timestamps=tuple(timestamps),
            values=tuple(series_values),
        )

    return selected


def _all_available_values(frame_data: FrameDataset) -> np.ndarray:
    """Return finite values whose authoritative availability is true."""

    numeric_values = frame_data.values.to_numpy(dtype=float, copy=False)
    availability = frame_data.available.to_numpy(dtype=bool, copy=False)
    selected = numeric_values[availability & np.isfinite(numeric_values)]
    return cast(np.ndarray, selected)


def _expanded_equal_limits(value: float) -> tuple[float, float]:
    """Return deterministic finite limits that strictly contain ``value``."""

    if not math.isfinite(value):
        return (-1.0, 1.0)
    if value == 0.0:
        return (-1.0, 1.0)

    delta = abs(value) * 0.05
    if delta == 0.0 or not math.isfinite(delta):
        delta = 1.0
    lower = value - delta
    upper = value + delta

    if not math.isfinite(lower):
        lower = -float(np.finfo(np.float64).max)
    if not math.isfinite(upper):
        upper = float(np.finfo(np.float64).max)
    if lower == value:
        lower = math.nextafter(value, -math.inf)
    if upper == value:
        upper = math.nextafter(value, math.inf)
    maximum = float(np.finfo(np.float64).max)
    if not math.isfinite(lower):
        lower = -maximum
    if not math.isfinite(upper):
        upper = maximum
    return (lower, upper)


def horizontal_limits(
    frame_data: FrameDataset,
    frame_index: int | None = None,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Return the fixed inclusive source-time range for every frame.

    ``frame_index`` is accepted for symmetry with frame-oriented callers and
    deliberately does not change the result.
    """

    del frame_index
    index = _frame_index(frame_data)
    if len(index) == 0:
        raise ValueError("frame dataset contains no frames")
    return (index.min(), index.max())


def vertical_limits(
    frame_data: FrameDataset,
    frame_index: int | None = None,
) -> tuple[float, float]:
    """Return fixed finite vertical limits covering all available values.

    ``frame_index`` is accepted for symmetry with frame-oriented callers and
    deliberately does not change the result. All-equal values receive a
    deterministic expansion, while unavailable and non-finite values do not
    affect the range.
    """

    del frame_index
    available_values = _all_available_values(frame_data)
    if available_values.size == 0:
        return (-1.0, 1.0)

    lower = float(np.min(available_values))
    upper = float(np.max(available_values))
    if lower == upper:
        return _expanded_equal_limits(lower)
    if not math.isfinite(lower) or not math.isfinite(upper):
        return (-1.0, 1.0)
    return (lower, upper)


def compute_axis_ranges(
    frame_data: FrameDataset,
    frame_index: int | None = None,
) -> AxisRanges:
    """Compute the horizontal and vertical ranges shared by all frames.

    Args:
        frame_data: Prepared frame values and availability.
        frame_index: Accepted for frame-oriented callers; fixed ranges never
            vary by frame.
    """

    return AxisRanges(
        x_limits=horizontal_limits(frame_data, frame_index),
        y_limits=vertical_limits(frame_data, frame_index),
    )


def _derived_text_colour(background: str) -> str:
    """Return black or white text with readable contrast on ``background``."""

    red, green, blue = to_rgb(background)
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    if luminance > 0.5:
        return _DEFAULT_TEXT_COLOUR
    return _DEFAULT_DARK_TEXT_COLOUR


def _derived_grid_colour(background: str) -> str:
    """Return a quiet grid colour with contrast appropriate to the background."""

    red, green, blue = to_rgb(background)
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    if luminance > 0.5:
        return _DEFAULT_LIGHT_GRID_COLOUR
    return _DEFAULT_DARK_GRID_COLOUR


def _scaled_font_properties(
    theme: Theme,
    family: str,
    size: float,
) -> FontProperties:
    """Build a font specification for one renderer text element."""

    del theme
    return FontProperties(family=family, size=max(1.0, size))


def _as_rgba_image(image: np.ndarray) -> np.ndarray:
    """Return an image array as float32 RGBA values in the unit interval."""

    array = np.asarray(image)
    if array.ndim == 2:
        array = np.repeat(array[:, :, np.newaxis], 3, axis=2)
    if array.ndim != 3 or array.shape[2] not in (3, 4):
        raise LineRaceRenderError(
            "watermark image must be a greyscale, RGB, or RGBA image"
        )

    if np.issubdtype(array.dtype, np.integer):
        scale = float(np.iinfo(array.dtype).max)
        array = array.astype(np.float32) / scale
    else:
        array = array.astype(np.float32, copy=False)
        if array.size and float(np.nanmax(array)) > 1.0:
            array = array / 255.0

    array = np.clip(np.nan_to_num(array, nan=0.0), 0.0, 1.0)
    if array.shape[2] == 3:
        alpha = np.ones(array.shape[:2] + (1,), dtype=np.float32)
        array = np.concatenate((array, alpha), axis=2)
    return np.ascontiguousarray(array, dtype=np.float32)


def _resize_image(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """Resize an RGBA image with deterministic nearest-neighbour sampling."""

    if width <= 0 or height <= 0:
        raise ValueError("watermark dimensions must be positive")
    if image.shape[0] == height and image.shape[1] == width:
        return image

    source_height, source_width = image.shape[:2]
    source_y = np.floor(
        (np.arange(height, dtype=np.float64) + 0.5) * source_height / height
    ).astype(np.intp)
    source_x = np.floor(
        (np.arange(width, dtype=np.float64) + 0.5) * source_width / width
    ).astype(np.intp)
    source_y = np.clip(source_y, 0, source_height - 1)
    source_x = np.clip(source_x, 0, source_width - 1)
    return np.ascontiguousarray(image[source_y][:, source_x])


def _composite_watermark(
    frame: np.ndarray,
    watermark: np.ndarray,
    *,
    position: str,
    width_fraction: float,
    opacity: float,
) -> None:
    """Composite ``watermark`` into an RGBA frame in place.

    ``frame`` uses the top-left-origin layout returned by Agg. The watermark's
    width is its configured fraction of the frame width and its aspect ratio
    is preserved.
    """

    frame_height, frame_width = frame.shape[:2]
    target_width = max(1, min(frame_width, round(frame_width * width_fraction)))
    aspect_ratio = watermark.shape[0] / watermark.shape[1]
    target_height = max(1, round(target_width * aspect_ratio))
    if target_height > frame_height:
        target_height = frame_height
        target_width = max(1, round(target_height / aspect_ratio))
    target_width = min(target_width, frame_width)

    scaled = _resize_image(watermark, target_width, target_height)
    if "left" in position:
        x = 0
    else:
        x = frame_width - target_width
    if "top" in position:
        y = 0
    else:
        y = frame_height - target_height

    source = scaled.astype(np.float32, copy=False)
    destination = frame[y : y + target_height, x : x + target_width]
    source_alpha = source[:, :, 3:4] * float(opacity)
    source_rgb = source[:, :, :3]
    destination_rgb = destination[:, :, :3].astype(np.float32) / 255.0
    blended = source_rgb * source_alpha + destination_rgb * (1.0 - source_alpha)
    destination[:, :, :3] = np.rint(np.clip(blended, 0.0, 1.0) * 255.0).astype(np.uint8)


class LineRaceRenderer(FrameRenderer):
    """Render progressive line-race frames with one Matplotlib Agg figure.

    Args:
        frame_data: Prepared frame values and availability. The renderer only
            reads this structure and never ingests source files or runs
            validation.
        theme: Immutable visual configuration and preset values.
        title: Optional chart title rendered inside the theme's Safe_Area.

    The renderer owns its figure and canvas for its lifetime. Use the context
    manager protocol or call :meth:`close` to release them deterministically.
    """

    def __init__(
        self,
        frame_data: FrameDataset | None = None,
        theme: Theme | str | None = None,
        title: str | None = None,
        *,
        frame_dataset: FrameDataset | None = None,
        dataset: FrameDataset | None = None,
    ) -> None:
        supplied_frame_data = [
            value for value in (frame_data, frame_dataset, dataset) if value is not None
        ]
        if not supplied_frame_data:
            raise TypeError("a FrameDataset is required")
        frame_data = supplied_frame_data[0]
        if any(value is not frame_data for value in supplied_frame_data[1:]):
            raise TypeError("frame_data aliases refer to different frame data")
        if not isinstance(frame_data, FrameDataset):
            raise TypeError("frame_data must be a FrameDataset")
        if theme is None:
            raise TypeError("theme must be a Theme or a registered preset name")
        if isinstance(theme, str):
            theme = get_theme_preset(theme)
        if not isinstance(theme, Theme):
            raise TypeError("theme must be a Theme or a registered preset name")
        if title is not None and not isinstance(title, str):
            raise TypeError("title must be a string or None")

        self._frame_data = FrameDataset(
            values=frame_data.values.copy(deep=True),
            available=frame_data.available.copy(deep=True),
        )
        self._theme = theme
        self._title = title
        self._closed = False

        self._frame_count = len(self._frame_data.values.index)
        if self._frame_count == 0:
            raise ValueError("frame dataset contains no frames")
        self._frame_index = _frame_index(self._frame_data)
        self._ranges = compute_axis_ranges(self._frame_data)
        self._x_numeric_limits = tuple(
            float(value)
            for value in mdates.date2num(  # type: ignore[no-untyped-call]
                self._ranges.x_limits
            )
        )
        self._font_family = self._register_font()
        self._font_scale = (
            theme.font_scale
            if theme.font_scale is not None
            else min(theme.width, theme.height) / 1080.0
        )
        self._text_colour = theme.text_colour or _derived_text_colour(theme.background)
        self._grid_colour = theme.grid_colour or _derived_grid_colour(theme.background)
        self._series_ids = tuple(
            sorted(str(column) for column in self._frame_data.values.columns)
        )
        self._series_colours = theme.series_colours(self._series_ids)

        self._figure = Figure(
            figsize=(theme.width / _DPI, theme.height / _DPI),
            dpi=_DPI,
            facecolor=theme.background,
        )
        self._canvas = FigureCanvasAgg(self._figure)
        self._axes = self._create_axes()
        self._lines: dict[str, Line2D] = {}
        self._markers: dict[str, Line2D] = {}
        self._create_series_artists()
        self._create_legend()
        self._create_title()
        self._watermark = self._load_watermark()
        self._apply_fixed_axes()

    def _register_font(self) -> str:
        """Register an optional font file and return the usable family name."""

        if self._theme.font_path is None:
            return self._theme.font_family
        try:
            fontManager.addfont(str(self._theme.font_path))
        except (OSError, RuntimeError, ValueError) as exc:
            raise LineRaceRenderError(
                f"could not register font file {self._theme.font_path}: {exc}"
            ) from exc
        try:
            return FontProperties(fname=str(self._theme.font_path)).get_name()
        except (OSError, RuntimeError, ValueError) as exc:
            raise LineRaceRenderError(
                f"could not read font file {self._theme.font_path}: {exc}"
            ) from exc

    def _safe_axes_rectangle(self) -> tuple[float, float, float, float]:
        """Return the Safe_Area as a figure-fraction ``(x, y, w, h)`` tuple."""

        safe = self._theme.safe_area
        return (
            safe.left,
            safe.bottom,
            1.0 - safe.left - safe.right,
            1.0 - safe.bottom - safe.top,
        )

    def _create_axes(self) -> Axes:
        """Create the chart axes entirely inside the theme Safe_Area."""

        x, y, width, height = self._safe_axes_rectangle()
        if self._title:
            title_pixels = _TITLE_BASE_SIZE * self._font_scale * _DPI / 72.0
            title_fraction = min(
                height * 0.25,
                max(0.0, title_pixels * 1.8 / self._theme.height),
            )
            height -= title_fraction
        axes = self._figure.add_axes((x, y, width, height))
        axes.set_facecolor(self._theme.background)
        return axes

    def _create_series_artists(self) -> None:
        """Create one line and one leading marker per series."""

        line_width = max(1.0, _LINE_BASE_WIDTH * self._font_scale)
        marker_size = max(2.0, _MARKER_BASE_SIZE * self._font_scale)
        for series_id in self._series_ids:
            colour = self._series_colours[series_id]
            line = Line2D(
                [],
                [],
                color=colour,
                linewidth=line_width,
                solid_capstyle="round",
                solid_joinstyle="round",
                label=series_id,
            )
            marker = Line2D(
                [],
                [],
                linestyle="none",
                marker="o",
                markersize=marker_size,
                markerfacecolor=colour,
                markeredgecolor=colour,
                markeredgewidth=0.0,
                label=f"_leading_{series_id}",
            )
            self._axes.add_line(line)
            self._axes.add_line(marker)
            self._lines[series_id] = line
            self._markers[series_id] = marker

    def _create_legend(self) -> None:
        """Create a compact legend only when multiple series are present."""

        if len(self._series_ids) < 2:
            self._legend = None
            return

        handles = [
            Line2D(
                [],
                [],
                color=self._series_colours[series_id],
                linewidth=max(1.0, _LINE_BASE_WIDTH * self._font_scale),
                label=series_id,
            )
            for series_id in self._series_ids
        ]
        legend = self._axes.legend(
            handles=handles,
            loc="upper left",
            frameon=False,
            borderpad=0.2,
            labelspacing=0.25,
            handlelength=1.4,
            handletextpad=0.4,
            borderaxespad=0.2,
            prop=FontProperties(
                family=self._font_family,
                size=max(1.0, _LEGEND_BASE_SIZE * self._font_scale),
            ),
        )
        for text in legend.get_texts():
            text.set_color(self._text_colour)
        self._legend = legend

    def _create_title(self) -> None:
        """Place the optional title inside the Safe_Area."""

        if not self._title:
            self._title_artist = None
            return

        self._title_artist = self._axes.set_title(
            self._title,
            loc="center",
            pad=2.0,
            color=self._text_colour,
            fontproperties=FontProperties(
                family=self._font_family,
                size=max(1.0, _TITLE_BASE_SIZE * self._font_scale),
            ),
        )

    def _load_watermark(self) -> np.ndarray | None:
        """Load and validate the configured watermark image."""

        if self._theme.watermark is None:
            return None
        try:
            image = imread(self._theme.watermark.image_path)
        except (OSError, RuntimeError, ValueError) as exc:
            raise LineRaceRenderError(
                "could not decode watermark image "
                f"{self._theme.watermark.image_path}: {exc}"
            ) from exc
        return _as_rgba_image(np.asarray(image))

    def _apply_fixed_axes(self) -> None:
        """Apply the same source-time and value limits to the axes."""

        x_start, x_end = self._x_numeric_limits
        if x_start == x_end:
            x_start -= 0.5
            x_end += 0.5
        self._axes.set_xlim(x_start, x_end)
        self._axes.set_ylim(self._ranges.y_limits)
        self._axes.margins(x=0.0, y=0.0)
        self._axes.grid(True, color=self._grid_colour, linewidth=0.6)
        self._axes.tick_params(colors=self._text_colour)
        for label in (*self._axes.get_xticklabels(), *self._axes.get_yticklabels()):
            label.set_color(self._text_colour)
            label.set_fontproperties(
                _scaled_font_properties(
                    self._theme,
                    self._font_family,
                    _TICK_BASE_SIZE * self._font_scale,
                )
            )
        for spine in self._axes.spines.values():
            spine.set_color(self._grid_colour)

        locator = mdates.AutoDateLocator(  # type: ignore[no-untyped-call]
            minticks=2, maxticks=5
        )
        self._axes.xaxis.set_major_locator(locator)
        self._axes.xaxis.set_major_formatter(
            mdates.ConciseDateFormatter(locator)  # type: ignore[no-untyped-call]
        )
        self._axes.set_xlabel(
            "",
            fontproperties=_scaled_font_properties(
                self._theme,
                self._font_family,
                _LABEL_BASE_SIZE * self._font_scale,
            ),
        )

    @property
    def frame_count(self) -> int:
        """Return the exact number of frames in the prepared dataset."""

        return self._frame_count

    @property
    def frame_size(self) -> tuple[int, int]:
        """Return ``(width, height)`` from the Theme."""

        return (self._theme.width, self._theme.height)

    @property
    def theme(self) -> Theme:
        """Return the immutable theme used by this renderer."""

        return self._theme

    @property
    def title(self) -> str | None:
        """Return the configured chart title."""

        return self._title

    @property
    def font_family(self) -> str:
        """Return the registered family used for renderer text."""

        return self._font_family

    @property
    def font_scale(self) -> float:
        """Return the explicit or dimension-derived font scale."""

        return self._font_scale

    @property
    def background_colour(self) -> str:
        """Return the theme background colour."""

        return self._theme.background

    @property
    def frame_data(self) -> FrameDataset:
        """Return the renderer's private frame-data snapshot."""

        return self._frame_data

    @property
    def series_colours(self) -> dict[str, str]:
        """Return the stable series-to-colour assignment."""

        return dict(self._series_colours)

    @property
    def text_colour(self) -> str:
        """Return the explicit or background-derived text colour."""

        return self._text_colour

    @property
    def grid_colour(self) -> str:
        """Return the explicit or background-derived grid colour."""

        return self._grid_colour

    @property
    def axis_ranges(self) -> AxisRanges:
        """Return the fixed horizontal and vertical ranges."""

        return self._ranges

    @property
    def figure(self) -> Figure:
        """Expose the owned figure for diagnostics and resource checks."""

        return self._figure

    @property
    def axes(self) -> Axes:
        """Expose the chart axes for rendering diagnostics."""

        return self._axes

    @property
    def is_closed(self) -> bool:
        """Whether the renderer has released its figure resources."""

        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("line-race renderer is closed")

    def _update_series(self, frame_index: int) -> None:
        """Apply progressive data selection to every line and marker."""

        selection = select_frame_samples(self._frame_data, frame_index)
        for series_id in self._series_ids:
            samples = selection[series_id]
            finite_pairs = [
                (timestamp, value)
                for timestamp, value in samples
                if math.isfinite(value)
            ]
            line = self._lines[series_id]
            marker = self._markers[series_id]
            if not samples.timestamps or not finite_pairs:
                line.set_data([], [])
                marker.set_data([], [])
                continue

            timestamps = [timestamp for timestamp, _ in finite_pairs]
            values = [value for _, value in finite_pairs]
            x_values = mdates.date2num(  # type: ignore[no-untyped-call]
                timestamps
            )
            line.set_data(x_values, values)
            marker.set_data([x_values[-1]], [values[-1]])

    def render_frame(self, index: int) -> bytes:
        """Render one zero-based frame as contiguous RGB bytes.

        The returned byte string contains exactly
        ``width * height * 3`` bytes in row-major RGB order.
        """

        self._ensure_open()
        if isinstance(index, bool) or not isinstance(index, Integral):
            raise TypeError(f"frame index must be an integer; got {index!r}")
        index = int(index)
        if not 0 <= index < self._frame_count:
            raise IndexError(f"frame index {index} is outside [0, {self._frame_count})")

        self._update_series(index)
        self._apply_fixed_axes()
        self._canvas.draw()
        rgba = np.asarray(self._canvas.buffer_rgba())
        expected_shape = (self._theme.height, self._theme.width, 4)
        if rgba.shape != expected_shape:
            raise LineRaceRenderError(
                "Agg produced unexpected frame dimensions: "
                f"expected {expected_shape}, got {rgba.shape}"
            )

        if self._watermark is not None:
            frame = np.array(rgba, copy=True)
            self._composite_configured_watermark(frame)
        else:
            frame = rgba

        rgb = np.ascontiguousarray(frame[:, :, :3])
        return rgb.tobytes(order="C")

    def _composite_configured_watermark(self, frame: np.ndarray) -> None:
        """Composite the theme's watermark into an RGBA frame."""

        watermark_settings = self._theme.watermark
        if watermark_settings is None or self._watermark is None:
            return
        _composite_watermark(
            frame,
            self._watermark,
            position=watermark_settings.position.value,
            width_fraction=watermark_settings.width_fraction,
            opacity=watermark_settings.opacity,
        )

    def frames(self) -> Iterator[bytes]:
        """Yield exactly :attr:`frame_count` RGB frames in index order."""

        self._ensure_open()
        for index in range(self._frame_count):
            yield self.render_frame(index)

    def close(self) -> None:
        """Release figure resources; safe to call more than once."""

        if self._closed:
            return
        self._closed = True
        self._figure.clear()
        self._lines.clear()
        self._markers.clear()
        self._legend = None
        self._title_artist = None
        self._watermark = None

    def __enter__(self) -> Self:
        """Enter a renderer scope and return this renderer."""

        self._ensure_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the renderer without suppressing an active exception."""

        self.close()


# Descriptive aliases for callers that name selection or range computation
# after their purpose. They all expose the same data-only semantics.
select_progressive_samples = select_frame_samples
select_available_samples = select_frame_samples
select_samples_for_frame = select_frame_samples
progressive_frame_samples = select_frame_samples
frame_samples = select_frame_samples
fixed_axis_ranges = compute_axis_ranges
calculate_axis_ranges = compute_axis_ranges
compute_fixed_axis_ranges = compute_axis_ranges
axis_ranges = compute_axis_ranges
fixed_horizontal_limits = horizontal_limits
fixed_vertical_limits = vertical_limits
compute_horizontal_limits = horizontal_limits
compute_vertical_limits = vertical_limits
compute_x_limits = horizontal_limits
compute_y_limits = vertical_limits
horizontal_axis_limits = horizontal_limits
vertical_axis_limits = vertical_limits
source_time_limits = horizontal_limits
source_value_limits = vertical_limits


__all__ = [
    "AxisRanges",
    "LineRaceRenderError",
    "LineRaceRenderer",
    "SeriesSamples",
    "axis_ranges",
    "calculate_axis_ranges",
    "compute_axis_ranges",
    "compute_fixed_axis_ranges",
    "compute_horizontal_limits",
    "compute_vertical_limits",
    "compute_x_limits",
    "compute_y_limits",
    "fixed_axis_ranges",
    "fixed_horizontal_limits",
    "fixed_vertical_limits",
    "frame_samples",
    "horizontal_axis_limits",
    "horizontal_limits",
    "progressive_frame_samples",
    "select_available_samples",
    "select_frame_samples",
    "select_progressive_samples",
    "select_samples_for_frame",
    "source_time_limits",
    "source_value_limits",
    "vertical_axis_limits",
    "vertical_limits",
]
