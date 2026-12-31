"""Property 11: availability matches the observed range without extrapolation.

For every generated series and valid Frame_Timeline, availability is true
exactly within that series' first and last Observation timestamps, inclusive.
Interior gaps and real zero values remain available. Frames outside the
observed range are unavailable and have no extrapolated value. A
single-Observation series is available only at its exact Observation
timestamp.

**Validates: Requirements 7.5, 7.6, 7.9**
"""

import math
from dataclasses import dataclass
from itertools import pairwise

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.interpolate import FrameTimeline, prepare_frame_data
from datareels.preparation import (
    NormalisedSourceRecord,
    ValidatedObservations,
    build_canonical_dataset,
)

_SOURCE_NAME = "observations.csv"
_BASE_TIMESTAMP = pd.Timestamp("2024-01-01T00:00:00Z")
_ONE_SECOND = pd.Timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class GeneratedSeries:
    name: str
    offsets_seconds: tuple[int, ...]
    values: tuple[float, ...]

    @property
    def timestamps(self) -> tuple[pd.Timestamp, ...]:
        return tuple(
            _BASE_TIMESTAMP + pd.Timedelta(seconds=offset)
            for offset in self.offsets_seconds
        )


@dataclass(frozen=True, slots=True)
class GeneratedCase:
    series: tuple[GeneratedSeries, ...]
    frame_timestamps: tuple[pd.Timestamp, ...]


def _offset_seconds() -> SearchStrategy[int]:
    return st.integers(min_value=0, max_value=1_000_000)


def _finite_value() -> SearchStrategy[float]:
    return st.floats(
        min_value=-1_000_000.0,
        max_value=1_000_000.0,
        allow_nan=False,
        allow_infinity=False,
        width=64,
    )


@st.composite
def _availability_cases(draw: DrawFn) -> GeneratedCase:
    """Generate one single-Observation series and multi-Observation series.

    Every multi-Observation series starts with a real zero value. The
    timeline contains every Observation timestamp, the midpoint of every
    adjacent Observation pair, and one frame immediately outside each
    series' observed range.
    """

    single_offset = draw(_offset_seconds())
    series = [
        GeneratedSeries(
            name="single",
            offsets_seconds=(single_offset,),
            values=(0.0,),
        )
    ]

    for series_index in range(draw(st.integers(min_value=1, max_value=3))):
        observation_count = draw(st.integers(min_value=2, max_value=5))
        offsets = tuple(
            sorted(
                draw(
                    st.lists(
                        _offset_seconds(),
                        min_size=observation_count,
                        max_size=observation_count,
                        unique=True,
                    )
                )
            )
        )
        remaining_values = draw(
            st.lists(
                _finite_value(),
                min_size=observation_count - 1,
                max_size=observation_count - 1,
            )
        )
        series.append(
            GeneratedSeries(
                name=f"series_{series_index}",
                offsets_seconds=offsets,
                values=(0.0, *remaining_values),
            )
        )

    frame_points: set[pd.Timestamp] = set()
    for generated_series in series:
        timestamps = generated_series.timestamps
        frame_points.update(timestamps)
        frame_points.add(timestamps[0] - _ONE_SECOND)
        frame_points.add(timestamps[-1] + _ONE_SECOND)
        for start, end in pairwise(timestamps):
            frame_points.add(start + (end - start) / 2)

    return GeneratedCase(
        series=tuple(series),
        frame_timestamps=tuple(sorted(frame_points)),
    )


def _canonical_dataset(series: tuple[GeneratedSeries, ...]) -> pd.DataFrame:
    records = tuple(
        NormalisedSourceRecord(
            source_name=_SOURCE_NAME,
            source_line=source_line,
            timestamp=timestamp,
            series=generated_series.name,
            value=value,
        )
        for source_line, (generated_series, timestamp, value) in enumerate(
            (
                (generated_series, timestamp, value)
                for generated_series in series
                for timestamp, value in zip(
                    generated_series.timestamps,
                    generated_series.values,
                    strict=True,
                )
            ),
            start=2,
        )
    )
    return build_canonical_dataset(
        ValidatedObservations(records=records, source_name=_SOURCE_NAME)
    )


@settings(max_examples=100, deadline=None)
@given(case=_availability_cases())
def test_availability_matches_observed_range_without_extrapolation(
    case: GeneratedCase,
) -> None:
    timeline = FrameTimeline(case.frame_timestamps)
    frames = prepare_frame_data(_canonical_dataset(case.series), timeline)

    for generated_series in case.series:
        timestamps = generated_series.timestamps
        observed_values = dict(zip(timestamps, generated_series.values, strict=True))
        first_timestamp = timestamps[0]
        last_timestamp = timestamps[-1]

        for frame_timestamp in timeline:
            expected = first_timestamp <= frame_timestamp <= last_timestamp
            available = bool(
                frames.available.at[frame_timestamp, generated_series.name]
            )
            value = float(frames.values.at[frame_timestamp, generated_series.name])

            assert available is expected

            if frame_timestamp in observed_values:
                assert available
                assert value == observed_values[frame_timestamp]
            elif expected:
                assert available
                assert math.isfinite(value)
            else:
                assert not available
                assert math.isnan(value)

        if len(timestamps) == 1:
            assert all(
                bool(frames.available.at[frame_timestamp, generated_series.name])
                is (frame_timestamp == timestamps[0])
                for frame_timestamp in timeline
            )
