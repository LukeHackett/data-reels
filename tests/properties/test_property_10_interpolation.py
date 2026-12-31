"""Property 10: frame preparation is independent, exact, and time-weighted.

For every valid multi-series Canonical_Dataset with absent timestamp and
series combinations and every valid Frame_Timeline, frame preparation
preserves exact observations, uses the stable elapsed-time-weighted convex
combination inside each series' interior gaps, keeps series independent, and
never overflows for finite float64 endpoints.

**Validates: Requirements 7.1, 7.2, 7.3, 7.4**
"""

import math
import sys
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.interpolate import FrameTimeline, prepare_frame_data
from datareels.preparation import RawSourceRecord, validate_records

_SOURCE_NAME = "observations.csv"
_BASE_TIMESTAMP = pd.Timestamp("2024-01-01T00:00:00Z")
_MAX_OFFSET_SECONDS = 366 * 24 * 60 * 60
_MAX_FLOAT = sys.float_info.max
_MIN_SUBNORMAL = float.fromhex("0x0.0000000000001p-1022")


@dataclass(frozen=True, slots=True)
class Observation:
    series: str
    offset_seconds: int
    value: float


@dataclass(frozen=True, slots=True)
class InterpolationCase:
    observations: tuple[Observation, ...]
    timeline_offsets: tuple[int, ...]


def _series_core() -> SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="_-",
        ),
        min_size=1,
        max_size=12,
    )


def _value_strategy(mode: str) -> SearchStrategy[float]:
    if mode == "positive_extreme":
        return st.sampled_from(
            (_MAX_FLOAT, _MAX_FLOAT / 2.0, _MAX_FLOAT / 4.0, _MIN_SUBNORMAL, 0.0)
        )
    if mode == "negative_extreme":
        return st.sampled_from(
            (-_MAX_FLOAT, -_MAX_FLOAT / 2.0, -_MAX_FLOAT / 4.0, -_MIN_SUBNORMAL, -0.0)
        )
    if mode == "opposite_extreme":
        return st.sampled_from(
            (
                _MAX_FLOAT,
                -_MAX_FLOAT,
                _MAX_FLOAT / 2.0,
                -_MAX_FLOAT / 2.0,
                _MIN_SUBNORMAL,
                -_MIN_SUBNORMAL,
            )
        )
    return st.floats(allow_nan=False, allow_infinity=False, width=64)


@st.composite
def _interpolation_cases(draw: DrawFn) -> InterpolationCase:
    """Generate valid multi-series observations and a shared frame timeline.

    The first series always omits at least one interior timestamp while
    retaining its earliest and latest observations, so missing combinations
    and interior gaps are present. Every series has at least two observations
    so each is independently valid.
    """

    series_ids = draw(st.lists(_series_core(), min_size=2, max_size=4, unique=True))
    base_offsets = sorted(
        draw(
            st.lists(
                st.integers(min_value=0, max_value=_MAX_OFFSET_SECONDS),
                min_size=3,
                max_size=6,
                unique=True,
            )
        )
    )
    value_mode = draw(
        st.sampled_from(
            ("finite", "positive_extreme", "negative_extreme", "opposite_extreme")
        )
    )

    observations: list[Observation] = []
    for series_index, series in enumerate(series_ids):
        if series_index == 0:
            interior = base_offsets[1:-1]
            retained_count = draw(st.integers(min_value=0, max_value=len(interior) - 1))
            retained_interior = draw(
                st.lists(
                    st.sampled_from(interior),
                    min_size=retained_count,
                    max_size=retained_count,
                    unique=True,
                )
            )
            selected = sorted({base_offsets[0], base_offsets[-1], *retained_interior})
        else:
            observation_count = draw(
                st.integers(min_value=2, max_value=len(base_offsets))
            )
            selected = sorted(
                draw(
                    st.lists(
                        st.sampled_from(base_offsets),
                        min_size=observation_count,
                        max_size=observation_count,
                        unique=True,
                    )
                )
            )

        for offset in selected:
            observations.append(
                Observation(
                    series=series,
                    offset_seconds=offset,
                    value=draw(_value_strategy(value_mode)),
                )
            )

    extra_offsets = draw(
        st.lists(
            st.integers(
                min_value=base_offsets[0],
                max_value=base_offsets[-1],
            ),
            min_size=0,
            max_size=4,
        )
    )
    timeline_offsets = tuple(sorted({*base_offsets, *extra_offsets}))
    return InterpolationCase(
        observations=tuple(observations),
        timeline_offsets=timeline_offsets,
    )


def _timestamp(offset_seconds: int) -> pd.Timestamp:
    return _BASE_TIMESTAMP + pd.Timedelta(seconds=offset_seconds)


def _raw_records(
    observations: tuple[Observation, ...],
) -> tuple[RawSourceRecord, ...]:
    return tuple(
        RawSourceRecord(
            source_name=_SOURCE_NAME,
            source_line=source_line,
            timestamp_raw=_timestamp(observation.offset_seconds).isoformat(),
            series_raw=observation.series,
            value_raw=repr(observation.value),
        )
        for source_line, observation in enumerate(observations, start=2)
    )


def _exact_interpolated_value(
    start_offset: int,
    start_value: float,
    end_offset: int,
    end_value: float,
    target_offset: int,
) -> float:
    """Return the correctly rounded convex combination at elapsed time."""

    fraction = Fraction(target_offset - start_offset, end_offset - start_offset)
    exact = Fraction(start_value) * (1 - fraction) + Fraction(end_value) * fraction
    return float(exact)


def _assert_interpolated_value(
    actual: float,
    expected: float,
    start_value: float,
    end_value: float,
) -> None:
    assert math.isfinite(actual)
    assert math.isfinite(expected)

    lower = min(start_value, end_value)
    upper = max(start_value, end_value)
    assert lower <= actual <= upper

    if start_value == end_value:
        assert actual == start_value
        return
    if actual == expected:
        return
    # The elapsed fraction is itself rounded to float64. Near cancellation,
    # that rounding can be amplified relative to the small result, so include
    # an endpoint-scaled error bound in addition to the result's own ulps.
    endpoint_magnitude = max(abs(start_value), abs(end_value))
    tolerance = max(
        math.ulp(actual),
        math.ulp(expected),
        16.0 * sys.float_info.epsilon * endpoint_magnitude,
    )
    assert abs(actual - expected) <= tolerance


@st.composite
def _equal_endpoint_cases(draw: DrawFn) -> tuple[float, tuple[int, ...]]:
    """Generate an interior gap whose two endpoint values are identical."""

    value = draw(
        st.one_of(
            st.sampled_from(
                (_MAX_FLOAT, -_MAX_FLOAT, _MIN_SUBNORMAL, -_MIN_SUBNORMAL, 0.0)
            ),
            st.floats(allow_nan=False, allow_infinity=False, width=64),
        )
    )
    start_offset = draw(st.integers(min_value=0, max_value=_MAX_OFFSET_SECONDS - 2))
    end_offset = draw(
        st.integers(min_value=start_offset + 2, max_value=_MAX_OFFSET_SECONDS)
    )
    interior_offsets = draw(
        st.lists(
            st.integers(min_value=start_offset + 1, max_value=end_offset - 1),
            min_size=1,
            max_size=4,
            unique=True,
        )
    )
    return value, (start_offset, *sorted(interior_offsets), end_offset)


@settings(max_examples=100, deadline=None)
@given(case=_interpolation_cases())
def test_frame_preparation_is_independent_exact_and_time_weighted(
    case: InterpolationCase,
) -> None:
    dataset = validate_records(_raw_records(case.observations))
    timeline = FrameTimeline(_timestamp(offset) for offset in case.timeline_offsets)
    prepared = prepare_frame_data(dataset, timeline)

    observations_by_series: dict[str, list[Observation]] = {}
    for observation in case.observations:
        observations_by_series.setdefault(observation.series, []).append(observation)

    for series, series_observations in observations_by_series.items():
        ordered = sorted(series_observations, key=lambda item: item.offset_seconds)
        offsets = [observation.offset_seconds for observation in ordered]
        values = [observation.value for observation in ordered]

        for observation in ordered:
            timestamp = _timestamp(observation.offset_seconds)
            actual = float(prepared.values.at[timestamp, series])
            assert actual == observation.value
            assert bool(prepared.available.at[timestamp, series]) is True

        for target_offset in case.timeline_offsets:
            position = bisect_left(offsets, target_offset)
            if position < len(offsets) and offsets[position] == target_offset:
                continue
            if position == 0 or position == len(offsets):
                continue

            expected = _exact_interpolated_value(
                offsets[position - 1],
                values[position - 1],
                offsets[position],
                values[position],
                target_offset,
            )
            actual = float(prepared.values.at[_timestamp(target_offset), series])
            assert (
                bool(prepared.available.at[_timestamp(target_offset), series]) is True
            )
            _assert_interpolated_value(
                actual,
                expected,
                values[position - 1],
                values[position],
            )

        # Preparing the series on its own must not change any of its values.
        single_series_dataset = validate_records(_raw_records(tuple(ordered)))
        single_series = prepare_frame_data(single_series_dataset, timeline)
        pd.testing.assert_series_equal(
            prepared.values[series],
            single_series.values[series],
            check_exact=True,
        )
        pd.testing.assert_series_equal(
            prepared.available[series],
            single_series.available[series],
            check_exact=True,
        )


@settings(max_examples=100, deadline=None)
@given(case=_equal_endpoint_cases())
def test_equal_endpoints_are_preserved_exactly(
    case: tuple[float, tuple[int, ...]],
) -> None:
    """Equal endpoints, including float64 extremes, survive interpolation.

    **Validates: Requirements 7.3, 7.4**
    """

    value, timeline_offsets = case
    observations = (
        Observation(
            series="equal",
            offset_seconds=timeline_offsets[0],
            value=value,
        ),
        Observation(
            series="equal",
            offset_seconds=timeline_offsets[-1],
            value=value,
        ),
    )
    dataset = validate_records(_raw_records(observations))
    timeline = FrameTimeline(_timestamp(offset) for offset in timeline_offsets)

    prepared = prepare_frame_data(dataset, timeline)

    for offset in timeline_offsets:
        timestamp = _timestamp(offset)
        assert float(prepared.values.at[timestamp, "equal"]) == value
        assert bool(prepared.available.at[timestamp, "equal"]) is True
