import math
import sys
from collections.abc import Iterable
from datetime import datetime

import pandas as pd  # type: ignore[import-untyped]
import pytest

from datareels.interpolate import (
    FrameDataset,
    FrameTimeline,
    FrameTimelineError,
    prepare_frame_data,
)
from datareels.preparation import CanonicalDataset


def utc(value: str) -> pd.Timestamp:
    return pd.Timestamp(value, tz="UTC")


def make_dataset(
    *observations: tuple[str, str, float],
) -> CanonicalDataset:
    dataset = pd.DataFrame(
        {
            "timestamp": pd.Series(
                [utc(timestamp) for timestamp, _, _ in observations],
                dtype="datetime64[ns, UTC]",
            ),
            "series": pd.Series(
                [series for _, series, _ in observations],
                dtype=str,
            ),
            "value": pd.Series(
                [value for _, _, value in observations],
                dtype="float64",
            ),
        },
        columns=["timestamp", "series", "value"],
    )
    return dataset.sort_values(
        ["timestamp", "series"],
        ignore_index=True,
    )


def assert_frame_data(
    frame_data: FrameDataset,
    *,
    timestamps: Iterable[pd.Timestamp],
    columns: Iterable[str],
    values: Iterable[Iterable[float]],
    available: Iterable[Iterable[bool]],
) -> None:
    expected_index = pd.DatetimeIndex(tuple(timestamps))
    expected_columns = list(columns)
    expected_values = pd.DataFrame(
        values,
        index=expected_index,
        columns=expected_columns,
        dtype="float64",
    )
    expected_available = pd.DataFrame(
        available,
        index=expected_index,
        columns=expected_columns,
        dtype=bool,
    )

    assert isinstance(frame_data, FrameDataset)
    pd.testing.assert_frame_equal(frame_data.values, expected_values)
    pd.testing.assert_frame_equal(frame_data.available, expected_available)


def test_irregular_intervals_use_elapsed_time_weights() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01 00:30:00",
            "2024-01-01 02:00:00",
            "2024-01-01 03:00:00",
        )
    )
    dataset = make_dataset(
        ("2024-01-01 00:00:00", "A", 0.0),
        ("2024-01-01 01:00:00", "A", 10.0),
        ("2024-01-01 04:00:00", "A", 40.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["A"],
        values=[(5.0,), (20.0,), (30.0,)],
        available=[(True,), (True,), (True,)],
    )


def test_exact_observation_timestamps_preserve_source_values() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01 00:00:00",
            "2024-01-01 01:00:00",
            "2024-01-01 02:00:00",
        )
    )
    dataset = make_dataset(
        ("2024-01-01 00:00:00", "A", 0.0),
        ("2024-01-01 01:00:00", "A", 7.0),
        ("2024-01-01 02:00:00", "A", 100.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert frame_data.values["A"].tolist() == [0.0, 7.0, 100.0]
    assert frame_data.available["A"].tolist() == [True, True, True]


def test_interior_gaps_are_interpolated() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
        )
    )
    dataset = make_dataset(
        ("2024-01-01", "A", 10.0),
        ("2024-01-05", "A", 50.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["A"],
        values=[(20.0,), (30.0,), (40.0,)],
        available=[(True,), (True,), (True,)],
    )


def test_series_are_prepared_independently() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01",
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
        )
    )
    dataset = make_dataset(
        ("2024-01-01", "B", 100.0),
        ("2024-01-02", "B", 200.0),
        ("2024-01-04", "B", 400.0),
        ("2024-01-01", "A", 0.0),
        ("2024-01-03", "A", 10.0),
    )

    combined = prepare_frame_data(dataset, timeline)
    alpha_only = prepare_frame_data(
        dataset.loc[dataset["series"] == "A"],
        timeline,
    )
    beta_only = prepare_frame_data(
        dataset.loc[dataset["series"] == "B"],
        timeline,
    )

    assert combined.values.columns.tolist() == ["A", "B"]
    pd.testing.assert_frame_equal(
        combined.values.loc[:, ["A"]],
        alpha_only.values,
    )
    pd.testing.assert_frame_equal(
        combined.available.loc[:, ["A"]],
        alpha_only.available,
    )
    pd.testing.assert_frame_equal(
        combined.values.loc[:, ["B"]],
        beta_only.values,
    )
    pd.testing.assert_frame_equal(
        combined.available.loc[:, ["B"]],
        beta_only.available,
    )


def test_missing_timestamp_series_combinations_follow_series_ranges() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01",
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
        )
    )
    dataset = make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-03", "A", 3.0),
        ("2024-01-02", "B", 20.0),
        ("2024-01-04", "B", 40.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["A", "B"],
        values=[
            (1.0, math.nan),
            (2.0, 20.0),
            (3.0, 30.0),
            (math.nan, 40.0),
        ],
        available=[
            (True, False),
            (True, True),
            (True, True),
            (False, True),
        ],
    )


def test_range_boundaries_are_available_without_extrapolation() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01",
            "2024-01-02",
            "2024-01-03",
            "2024-01-04",
            "2024-01-05",
        )
    )
    dataset = make_dataset(
        ("2024-01-02", "A", 2.0),
        ("2024-01-04", "A", 4.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["A"],
        values=[(math.nan,), (2.0,), (3.0,), (4.0,), (math.nan,)],
        available=[(False,), (True,), (True,), (True,), (False,)],
    )


def test_real_zero_values_remain_available() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01 12:00:00",
            "2024-01-02",
            "2024-01-02 12:00:00",
        )
    )
    dataset = make_dataset(
        ("2024-01-01", "A", -10.0),
        ("2024-01-02", "A", 0.0),
        ("2024-01-03", "A", 10.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["A"],
        values=[(-5.0,), (0.0,), (5.0,)],
        available=[(True,), (True,), (True,)],
    )


def test_single_observation_is_available_only_at_its_timestamp() -> None:
    timeline = FrameTimeline(
        utc(value)
        for value in (
            "2024-01-01",
            "2024-01-02",
            "2024-01-03",
        )
    )
    dataset = make_dataset(("2024-01-02", "Solo", 7.0))

    frame_data = prepare_frame_data(dataset, timeline)

    assert_frame_data(
        frame_data,
        timestamps=timeline,
        columns=["Solo"],
        values=[(math.nan,), (7.0,), (math.nan,)],
        available=[(False,), (True,), (False,)],
    )


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (sys.float_info.max, sys.float_info.max / 2.0, None),
        (-sys.float_info.max, sys.float_info.max, 0.0),
    ],
)
def test_extreme_finite_values_interpolate_without_overflow(
    first: float,
    second: float,
    expected: float | None,
) -> None:
    timeline = FrameTimeline([utc("2024-01-02")])
    dataset = make_dataset(
        ("2024-01-01", "A", first),
        ("2024-01-03", "A", second),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    value = frame_data.values.at[utc("2024-01-02"), "A"]
    assert math.isfinite(value)
    assert min(first, second) <= value <= max(first, second)
    assert bool(frame_data.available.at[utc("2024-01-02"), "A"])
    if expected is not None:
        assert value == expected


def test_frame_order_and_nanosecond_timestamps_are_preserved() -> None:
    supplied = (
        utc("2024-01-01 00:00:00.000000001"),
        utc("2024-01-01 00:00:00.000000003"),
        utc("2024-01-01 00:00:01"),
    )
    timeline = FrameTimeline(supplied)
    dataset = make_dataset(
        ("2024-01-01 00:00:00.000000001", "A", 1.0),
        ("2024-01-01 00:00:00.000000003", "A", 2.0),
        ("2024-01-01 00:00:01", "A", 3.0),
    )

    frame_data = prepare_frame_data(dataset, timeline)

    assert timeline.timestamps == supplied
    assert frame_data.values.index.equals(pd.DatetimeIndex(supplied))
    assert frame_data.values["A"].tolist() == [1.0, 2.0, 3.0]


@pytest.mark.parametrize(
    ("timestamps", "message"),
    [
        ((), "empty"),
        ((pd.Timestamp("2024-01-01"),), "naive"),
        ((datetime(2024, 1, 1),), "naive"),
        (
            (pd.Timestamp("2024-01-01", tz="America/New_York"),),
            "not UTC",
        ),
        (
            (
                utc("2024-01-02"),
                utc("2024-01-01"),
            ),
            "earlier",
        ),
        (
            (
                utc("2024-01-01"),
                utc("2024-01-01"),
            ),
            "repeats",
        ),
    ],
)
def test_invalid_timelines_raise_caller_facing_errors(
    timestamps: tuple[pd.Timestamp, ...],
    message: str,
) -> None:
    with pytest.raises(FrameTimelineError, match=message):
        FrameTimeline(timestamps)


def test_invalid_timeline_does_not_change_source_data() -> None:
    dataset = make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-02", "A", 2.0),
    )
    original = dataset.copy(deep=True)

    with pytest.raises(FrameTimelineError):
        prepare_frame_data(dataset, FrameTimeline(()))

    pd.testing.assert_frame_equal(dataset, original)
