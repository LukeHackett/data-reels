"""Property 3: frame timing preserves count, endpoints, order, and input.

For every valid Canonical_Dataset, valid duration and frame rate with
Frame_Count of at least two, and a source range wide enough for distinct
nanosecond timestamps, the Frame_Timeline contains exactly
``duration_seconds * fps`` timestamps distributed from the earliest through
the latest source timestamp inclusive, is strictly increasing, and leaves the
Canonical_Dataset unchanged.

**Validates: Requirements 3.5, 3.6, 3.7**
"""

from dataclasses import dataclass
from typing import Final

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn

from datareels.render import (
    MAX_DURATION_SECONDS,
    MAX_FPS,
    MIN_DURATION_SECONDS,
    build_frame_timeline,
)

_BASE_TIMESTAMP: Final[pd.Timestamp] = pd.Timestamp("2000-01-01T00:00:00Z")
_DAY_NS: Final[int] = 24 * 60 * 60 * 1_000_000_000
_MAX_START_OFFSET_NS: Final[int] = 20 * 365 * _DAY_NS
_MIN_SPAN_NS: Final[int] = _DAY_NS
_MAX_SPAN_NS: Final[int] = 30 * _DAY_NS


@dataclass(frozen=True, slots=True)
class FrameTimingCase:
    dataset: pd.DataFrame
    duration_seconds: int
    fps: int


def _series_ids() -> st.SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="_-",
        ),
        min_size=1,
        max_size=12,
    )


def _finite_values() -> st.SearchStrategy[float]:
    return st.floats(allow_nan=False, allow_infinity=False, width=64)


@st.composite
def _frame_timing_cases(draw: DrawFn) -> FrameTimingCase:
    """Generate a canonical dataset and timing with a representable range."""

    duration_seconds = draw(
        st.integers(
            min_value=MIN_DURATION_SECONDS,
            max_value=MAX_DURATION_SECONDS,
        )
    )
    # duration=1, fps=1 would produce only one frame; keep every generated
    # timing valid while still covering the full 1..60 fps range elsewhere.
    minimum_fps = 2 if duration_seconds == MIN_DURATION_SECONDS else 1
    fps = draw(st.integers(min_value=minimum_fps, max_value=MAX_FPS))

    start_offset_ns = draw(st.integers(min_value=0, max_value=_MAX_START_OFFSET_NS))
    span_ns = draw(st.integers(min_value=_MIN_SPAN_NS, max_value=_MAX_SPAN_NS))
    start = _BASE_TIMESTAMP + pd.Timedelta(nanoseconds=start_offset_ns)

    series_ids = draw(st.lists(_series_ids(), min_size=1, max_size=4, unique=True))
    rows: list[tuple[pd.Timestamp, str, float]] = []
    for series in series_ids:
        interior_offsets = draw(
            st.lists(
                st.integers(min_value=1, max_value=span_ns - 1),
                max_size=3,
                unique=True,
            )
        )
        # Every series includes the global endpoints, so the dataset's source
        # range is exactly [start, start + span_ns].
        offsets = (0, *sorted(interior_offsets), span_ns)
        for offset_ns in offsets:
            timestamp = start + pd.Timedelta(nanoseconds=offset_ns)
            rows.append((timestamp, series, draw(_finite_values())))

    rows.sort(key=lambda row: (row[0], row[1]))
    dataset = pd.DataFrame(
        {
            "timestamp": pd.Series(
                [row[0] for row in rows],
                dtype="datetime64[ns, UTC]",
            ),
            "series": pd.Series([row[1] for row in rows], dtype=str),
            "value": pd.Series([row[2] for row in rows], dtype="float64"),
        },
        columns=["timestamp", "series", "value"],
    )
    return FrameTimingCase(
        dataset=dataset,
        duration_seconds=duration_seconds,
        fps=fps,
    )


@settings(max_examples=100, deadline=None)
@given(case=_frame_timing_cases())
def test_frame_timeline_preserves_count_endpoints_order_and_input(
    case: FrameTimingCase,
) -> None:
    """Property 3: frame count, inclusive endpoints, order, and immutability.

    **Validates: Requirements 3.5, 3.6, 3.7**
    """

    dataset = case.dataset
    baseline = dataset.copy(deep=True)
    expected_count = case.duration_seconds * case.fps
    assert expected_count >= 2

    timeline = build_frame_timeline(
        dataset,
        duration_seconds=case.duration_seconds,
        fps=case.fps,
    )

    source_start = dataset["timestamp"].min()
    source_end = dataset["timestamp"].max()
    timestamps = timeline.timestamps

    assert len(timeline) == expected_count
    assert timestamps[0] == source_start
    assert timestamps[-1] == source_end
    assert all(
        current > previous
        for previous, current in zip(timestamps, timestamps[1:], strict=False)
    )
    assert all(source_start <= timestamp <= source_end for timestamp in timestamps)

    pd.testing.assert_frame_equal(dataset, baseline, check_exact=True)
