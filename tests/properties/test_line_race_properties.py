"""Progressive frame-selection and fixed axis-range properties.

Property 4: for every Frame_Dataset and zero-based frame index, the selection
contains only available samples from the current and earlier frames. A series
that is unavailable at the current frame has an empty selection.

Property 5: horizontal limits are identical for every frame and cover the
complete source time range, vertical limits are identical for every frame and
contain every available source value, and a constant finite value receives a
deterministic finite expansion that strictly contains it.

**Validates: Requirements 4.2, 4.3, 4.4, 4.5**
"""

import math
from dataclasses import dataclass
from typing import Final

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.charts.line_race import (
    compute_axis_ranges,
    horizontal_limits,
    select_frame_samples,
    vertical_limits,
)
from datareels.interpolate import FrameDataset

_BASE_TIMESTAMP: Final[pd.Timestamp] = pd.Timestamp("2000-01-01T00:00:00Z")
_DAY_NS: Final[int] = 24 * 60 * 60 * 1_000_000_000
_MAX_START_OFFSET_NS: Final[int] = 20 * 365 * _DAY_NS
_MAX_STEP_NS: Final[int] = 30 * _DAY_NS


@dataclass(frozen=True, slots=True)
class FrameSelectionCase:
    frame_data: FrameDataset
    frame_index: int


@dataclass(frozen=True, slots=True)
class AxisRangeCase:
    frame_data: FrameDataset
    constant_value: float | None


def _series_ids() -> SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="-_.",
        ),
        min_size=1,
        max_size=12,
    )


def _finite_values() -> SearchStrategy[float]:
    """Generate finite values across a wide, expansion-safe range."""

    return st.floats(
        min_value=-1e308,
        max_value=1e308,
        allow_nan=False,
        allow_infinity=False,
    )


@st.composite
def _frame_timestamps(draw: DrawFn) -> tuple[pd.Timestamp, ...]:
    frame_count = draw(st.integers(min_value=1, max_value=8))
    start_offset_ns = draw(st.integers(min_value=0, max_value=_MAX_START_OFFSET_NS))
    steps_ns = draw(
        st.lists(
            st.integers(min_value=1, max_value=_MAX_STEP_NS),
            min_size=frame_count - 1,
            max_size=frame_count - 1,
        )
    )

    offsets_ns = [0]
    for step_ns in steps_ns:
        offsets_ns.append(offsets_ns[-1] + step_ns)

    start = _BASE_TIMESTAMP + pd.Timedelta(nanoseconds=start_offset_ns)
    return tuple(
        start + pd.Timedelta(nanoseconds=offset_ns) for offset_ns in offsets_ns
    )


def _availability_patterns(frame_count: int) -> SearchStrategy[tuple[bool, ...]]:
    random_pattern = st.lists(
        st.booleans(),
        min_size=frame_count,
        max_size=frame_count,
    ).map(tuple)
    special_patterns = [
        (True,) * frame_count,
        (False,) * frame_count,
        tuple(index % 2 == 0 for index in range(frame_count)),
        tuple(index % 2 == 1 for index in range(frame_count)),
        tuple(index < frame_count // 2 for index in range(frame_count)),
        tuple(index >= frame_count // 2 for index in range(frame_count)),
    ]
    return st.one_of(random_pattern, st.sampled_from(special_patterns))


def _build_frame_data(
    timestamps: tuple[pd.Timestamp, ...],
    series_ids: tuple[str, ...],
    patterns: list[tuple[bool, ...]],
    constant_value: float | None,
    draw: DrawFn,
) -> FrameDataset:
    frame_count = len(timestamps)
    columns = list(series_ids)
    index = pd.DatetimeIndex(timestamps)

    availability_columns: dict[str, list[bool]] = {}
    value_columns: dict[str, list[float]] = {}
    for series_id, pattern in zip(series_ids, patterns, strict=True):
        availability_columns[series_id] = list(pattern)
        if constant_value is not None:
            value_columns[series_id] = [constant_value] * frame_count
        else:
            value_columns[series_id] = [
                draw(_finite_values()) for _ in range(frame_count)
            ]

    values = pd.DataFrame(
        value_columns,
        index=index,
        columns=columns,
        dtype="float64",
    )
    available = pd.DataFrame(
        availability_columns,
        index=index,
        columns=columns,
        dtype=bool,
    )
    return FrameDataset(values=values, available=available)


@st.composite
def _frame_selection_cases(draw: DrawFn) -> FrameSelectionCase:
    """Generate multi-series frame data with varied availability and values."""

    timestamps = draw(_frame_timestamps())
    frame_count = len(timestamps)
    series_ids = tuple(
        draw(st.lists(_series_ids(), min_size=1, max_size=4, unique=True))
    )
    patterns = [draw(_availability_patterns(frame_count)) for _ in series_ids]
    frame_data = _build_frame_data(
        timestamps,
        series_ids,
        patterns,
        constant_value=None,
        draw=draw,
    )
    frame_index = draw(st.integers(min_value=0, max_value=frame_count - 1))
    return FrameSelectionCase(frame_data=frame_data, frame_index=frame_index)


@st.composite
def _axis_range_cases(draw: DrawFn) -> AxisRangeCase:
    """Generate frame data, with a constant-valued mode when requested."""

    timestamps = draw(_frame_timestamps())
    frame_count = len(timestamps)
    series_ids = tuple(
        draw(st.lists(_series_ids(), min_size=1, max_size=4, unique=True))
    )
    patterns = [list(draw(_availability_patterns(frame_count))) for _ in series_ids]
    use_constant = draw(st.booleans())
    constant_value = draw(_finite_values()) if use_constant else None

    if constant_value is not None and not any(any(pattern) for pattern in patterns):
        # A constant is only a source value when at least one cell exposing it
        # is available; otherwise the vertical range is the empty-data range.
        patterns[0][0] = True

    frame_data = _build_frame_data(
        timestamps,
        series_ids,
        [tuple(pattern) for pattern in patterns],
        constant_value=constant_value,
        draw=draw,
    )
    return AxisRangeCase(frame_data=frame_data, constant_value=constant_value)


@settings(max_examples=100, deadline=None)
@given(case=_frame_selection_cases())
def test_progressive_selection_never_exposes_future_or_unavailable_samples(
    case: FrameSelectionCase,
) -> None:
    """Property 4: frame selection uses only available past samples.

    **Validates: Requirements 4.2**
    """

    frame_data = case.frame_data
    frame_index = case.frame_index
    index = frame_data.values.index
    assert isinstance(index, pd.DatetimeIndex)
    current_timestamp = index[frame_index]

    selection = select_frame_samples(frame_data, frame_index)

    expected_series_order = tuple(
        sorted(str(column) for column in frame_data.values.columns)
    )
    assert tuple(selection) == expected_series_order

    for position, raw_series_id in enumerate(frame_data.values.columns):
        series_id = str(raw_series_id)
        currently_available = bool(frame_data.available.iat[frame_index, position])
        if currently_available:
            expected_pairs = tuple(
                (
                    index[sample_index],
                    float(frame_data.values.iat[sample_index, position]),
                )
                for sample_index in range(frame_index + 1)
                if bool(frame_data.available.iat[sample_index, position])
            )
        else:
            # Current unavailability hides the series even when earlier
            # frames exposed it.
            expected_pairs = ()

        samples = selection[series_id]

        assert samples.timestamps == tuple(timestamp for timestamp, _ in expected_pairs)
        assert samples.values == tuple(value for _, value in expected_pairs)
        assert all(timestamp <= current_timestamp for timestamp in samples.timestamps)

        if not currently_available:
            assert samples.empty
            assert samples.timestamps == ()
            assert samples.values == ()
        else:
            assert len(samples) == len(expected_pairs)


@settings(max_examples=100, deadline=None)
@given(case=_axis_range_cases())
def test_axis_ranges_are_fixed_and_cover_available_data(
    case: AxisRangeCase,
) -> None:
    """Property 5: fixed horizontal and vertical ranges cover the source data.

    **Validates: Requirements 4.3, 4.4, 4.5**
    """

    frame_data = case.frame_data
    index = frame_data.values.index
    assert isinstance(index, pd.DatetimeIndex)

    source_start = index.min()
    source_end = index.max()
    expected_horizontal = (source_start, source_end)

    numeric_values = frame_data.values.to_numpy(dtype=float, copy=False)
    availability = frame_data.available.to_numpy(dtype=bool, copy=False)
    available_values = tuple(
        float(value)
        for value in numeric_values[availability]
        if math.isfinite(float(value))
    )

    reference_vertical = vertical_limits(frame_data)
    assert reference_vertical[0] <= reference_vertical[1]
    assert all(
        reference_vertical[0] <= value <= reference_vertical[1]
        for value in available_values
    )

    for frame_index in range(len(index)):
        horizontal = horizontal_limits(frame_data, frame_index)
        vertical = vertical_limits(frame_data, frame_index)
        ranges = compute_axis_ranges(frame_data, frame_index)

        assert horizontal == expected_horizontal
        assert horizontal[0] <= source_start
        assert horizontal[1] >= source_end
        assert vertical == reference_vertical
        assert ranges.x_limits == expected_horizontal
        assert ranges.y_limits == reference_vertical

    if case.constant_value is not None:
        constant = case.constant_value
        lower, upper = reference_vertical
        assert math.isfinite(lower)
        assert math.isfinite(upper)
        assert lower < constant < upper
        # Repeated computation is deterministic, including across frame
        # indices, so the expanded range cannot oscillate between frames.
        assert vertical_limits(frame_data, 0) == reference_vertical
        assert vertical_limits(frame_data, len(index) - 1) == reference_vertical
