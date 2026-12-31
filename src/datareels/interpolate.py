"""Frame-timeline and frame-dataset models for prepared chart data.

Frame timelines are caller-owned inputs. They are validated without changing
their order and without producing source validation issues. Frame datasets keep
numeric values and their authoritative boolean availability mask on the same
frame index and series columns.
"""

import math
from bisect import bisect_left
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import pandas as pd  # type: ignore[import-untyped]

from datareels.preparation import CanonicalDataset

_ZERO_OFFSET: Final[timedelta] = timedelta(0)


class FrameTimelineError(ValueError):
    """A caller-facing error for an invalid frame timeline."""


def _validate_timeline_timestamp(value: object, index: int) -> pd.Timestamp:
    """Return one UTC timestamp or raise a caller-facing timeline error."""

    if isinstance(value, pd.Timestamp):
        timestamp = value
    elif isinstance(value, datetime):
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise FrameTimelineError(
                f"frame timeline timestamp at index {index} is invalid: {value!r}"
            ) from exc
    else:
        raise FrameTimelineError(
            "frame timeline timestamp at index "
            f"{index} must be a timezone-aware UTC timestamp"
        )

    if timestamp is pd.NaT or timestamp.tzinfo is None:
        raise FrameTimelineError(
            f"frame timeline timestamp at index {index} is naive; "
            "expected a timezone-aware UTC timestamp"
        )

    try:
        offset = timestamp.utcoffset()
        timezone_name = timestamp.tzname()
    except (TypeError, ValueError, OverflowError) as exc:
        raise FrameTimelineError(
            f"frame timeline timestamp at index {index} has an invalid timezone"
        ) from exc

    if offset is None:
        raise FrameTimelineError(
            f"frame timeline timestamp at index {index} is naive; "
            "expected a timezone-aware UTC timestamp"
        )
    if offset != _ZERO_OFFSET or timezone_name != "UTC":
        raise FrameTimelineError(
            f"frame timeline timestamp at index {index} is not UTC; "
            "expected a timezone-aware UTC timestamp"
        )
    return timestamp


@dataclass(frozen=True, slots=True, init=False)
class FrameTimeline:
    """A non-empty, strictly increasing sequence of UTC frame timestamps.

    The caller's order is preserved. Empty, naive, non-UTC, decreasing, and
    repeated timestamps are caller errors; they are never repaired or sorted.
    """

    timestamps: tuple[pd.Timestamp, ...]

    def __init__(self, timestamps: Iterable[pd.Timestamp | datetime]) -> None:
        try:
            supplied = tuple(timestamps)
        except TypeError as exc:
            raise FrameTimelineError(
                "frame timeline must be an iterable of timezone-aware UTC timestamps"
            ) from exc

        if not supplied:
            raise FrameTimelineError(
                "frame timeline is empty; at least one timestamp is required"
            )

        validated = tuple(
            _validate_timeline_timestamp(value, index)
            for index, value in enumerate(supplied)
        )

        for index in range(1, len(validated)):
            previous = validated[index - 1]
            current = validated[index]
            if current == previous:
                raise FrameTimelineError(
                    "frame timeline timestamps must be strictly increasing; "
                    f"timestamp at index {index} repeats the previous timestamp"
                )
            if current < previous:
                raise FrameTimelineError(
                    "frame timeline timestamps must be strictly increasing; "
                    f"timestamp at index {index} is earlier than the previous "
                    "timestamp"
                )

        object.__setattr__(self, "timestamps", validated)

    def __iter__(self) -> Iterator[pd.Timestamp]:
        return iter(self.timestamps)

    def __len__(self) -> int:
        return len(self.timestamps)


@dataclass(frozen=True, slots=True)
class FrameDataset:
    """Frame values and their equally shaped boolean availability mask.

    The DataFrame index is the frame timeline and the columns are series. Both
    frames must have exactly the same shape, index order, and column order so
    an availability cell always refers to the value cell at the same position.
    """

    values: pd.DataFrame
    available: pd.DataFrame

    def __post_init__(self) -> None:
        if not isinstance(self.values, pd.DataFrame) or not isinstance(
            self.available, pd.DataFrame
        ):
            raise TypeError("values and available must be pandas DataFrames")
        if self.values.shape != self.available.shape:
            raise ValueError("values and available must have the same shape")
        if not self.values.index.equals(self.available.index):
            raise ValueError("values and available must have the same frame index")
        if not self.values.columns.equals(self.available.columns):
            raise ValueError("values and available must have the same series columns")
        if any(
            not pd.api.types.is_bool_dtype(dtype) for dtype in self.available.dtypes
        ):
            raise TypeError("available must contain only boolean values")

    @property
    def availability(self) -> pd.DataFrame:
        """Return the boolean availability frame."""

        return self.available


def _elapsed_fraction(
    start: pd.Timestamp,
    target: pd.Timestamp,
    end: pd.Timestamp,
) -> float:
    """Return the elapsed-time fraction from ``start`` to ``target``."""

    start_ns = start.value
    target_ns = target.value
    end_ns = end.value
    fraction = float((target_ns - start_ns) / (end_ns - start_ns))
    if fraction <= 0.0:
        return 0.0
    if fraction >= 1.0:
        return 1.0
    return fraction


def _interpolate_value(start: float, end: float, fraction: float) -> float:
    """Return a stable interpolation of two finite float64 endpoints.

    Equal endpoints are returned exactly. Same-sign endpoints use the
    difference form, whose difference is bounded by the float64 range, while
    opposite-sign endpoints use the convex form. Rounding at the range's
    outer edge is clamped back into the endpoint range.
    """

    if start == end:
        return start

    same_sign = (start >= 0.0 and end >= 0.0) or (start <= 0.0 and end <= 0.0)
    if same_sign:
        interpolated = start + (end - start) * fraction
    else:
        interpolated = start * (1.0 - fraction) + end * fraction

    lower = min(start, end)
    upper = max(start, end)
    if interpolated < lower:
        return lower
    if interpolated > upper:
        return upper
    return interpolated


def _observations_by_series(
    dataset: CanonicalDataset,
) -> dict[str, list[tuple[pd.Timestamp, float]]]:
    """Collect and time-sort the observations belonging to each series."""

    grouped: dict[str, list[tuple[pd.Timestamp, float]]] = {}
    columns = dataset.loc[:, ["timestamp", "series", "value"]]
    for timestamp, series, value in columns.itertuples(index=False, name=None):
        grouped.setdefault(str(series), []).append((timestamp, float(value)))

    for observations in grouped.values():
        observations.sort(key=lambda observation: observation[0])
    return grouped


def prepare_frame_data(
    dataset: CanonicalDataset,
    timeline: FrameTimeline,
) -> FrameDataset:
    """Prepare independent per-series values for a validated frame timeline.

    Exact observation values are preserved. Interior gaps use elapsed-time
    weighted linear interpolation, while frames outside a series' observed
    range are unavailable and are never extrapolated. Series columns are
    ordered deterministically by series identifier.
    """

    grouped = _observations_by_series(dataset)
    series_order = sorted(grouped)
    frame_index = pd.DatetimeIndex(timeline.timestamps)
    value_columns: dict[str, list[float]] = {}
    availability_columns: dict[str, list[bool]] = {}

    for series in series_order:
        observations = grouped[series]
        observation_timestamps = [timestamp for timestamp, _ in observations]
        observation_values = [value for _, value in observations]
        series_values: list[float] = []
        series_available: list[bool] = []

        for frame_timestamp in timeline:
            position = bisect_left(observation_timestamps, frame_timestamp)
            if (
                position < len(observation_timestamps)
                and observation_timestamps[position] == frame_timestamp
            ):
                series_values.append(observation_values[position])
                series_available.append(True)
                continue

            if position == 0 or position == len(observation_timestamps):
                series_values.append(math.nan)
                series_available.append(False)
                continue

            fraction = _elapsed_fraction(
                observation_timestamps[position - 1],
                frame_timestamp,
                observation_timestamps[position],
            )
            series_values.append(
                _interpolate_value(
                    observation_values[position - 1],
                    observation_values[position],
                    fraction,
                )
            )
            series_available.append(True)

        value_columns[series] = series_values
        availability_columns[series] = series_available

    values = pd.DataFrame(
        value_columns,
        index=frame_index,
        columns=series_order,
        dtype="float64",
    )
    available = pd.DataFrame(
        availability_columns,
        index=frame_index,
        columns=series_order,
        dtype=bool,
    )
    return FrameDataset(values=values, available=available)


# Convenient aliases for callers that name the result rather than the action.
prepare_frame_dataset = prepare_frame_data
prepare_frames = prepare_frame_data
