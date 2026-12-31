"""Property 8: canonicalisation is deterministic and permutation-invariant.

For every valid observation set and every generated input-row permutation,
validation produces equal Canonical_Datasets sorted by normalised timestamp
then series, with columns ``timestamp``, ``series``, and ``value`` and unique
timestamp and series pairs.

**Validates: Requirements 3.4, 3.5**
"""

from dataclasses import dataclass
from datetime import datetime

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn

from datareels.preparation import (
    RawSourceRecord,
    validate_records,
)

_SOURCE_NAME = "observations.csv"
_MIN_DATETIME = datetime(1800, 1, 1)
_MAX_DATETIME = datetime(2200, 12, 31, 23, 59, 59, 999999)


@dataclass(frozen=True, slots=True)
class Observation:
    timestamp_raw: str
    series_raw: str
    value_raw: str


def _timestamp_text() -> st.SearchStrategy[str]:
    return st.datetimes(
        min_value=_MIN_DATETIME,
        max_value=_MAX_DATETIME,
    ).map(lambda value: f"{value.isoformat()}Z")


def _series_core() -> st.SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="_-",
        ),
        min_size=1,
        max_size=12,
    )


def _surrounding_whitespace() -> st.SearchStrategy[str]:
    return st.sampled_from(("", " ", "\t", "  "))


def _value_text() -> st.SearchStrategy[str]:
    return st.floats(
        allow_nan=False,
        allow_infinity=False,
        width=64,
    ).map(repr)


@st.composite
def _valid_observation_sets(draw: DrawFn) -> tuple[Observation, ...]:
    """Generate valid observations with unique keys and two timestamps."""

    timestamps = draw(st.lists(_timestamp_text(), min_size=2, max_size=5, unique=True))
    series_cores = draw(st.lists(_series_core(), min_size=1, max_size=4, unique=True))

    observations: list[Observation] = []
    for timestamp in timestamps:
        present_series = draw(
            st.lists(
                st.sampled_from(series_cores),
                min_size=1,
                max_size=len(series_cores),
                unique=True,
            )
        )
        for core in present_series:
            series = (
                draw(_surrounding_whitespace()) + core + draw(_surrounding_whitespace())
            )
            observations.append(
                Observation(
                    timestamp_raw=timestamp,
                    series_raw=series,
                    value_raw=draw(_value_text()),
                )
            )

    return tuple(observations)


@st.composite
def _permuted_observation_sets(
    draw: DrawFn,
) -> tuple[tuple[Observation, ...], tuple[Observation, ...]]:
    """Generate one valid observation set and a permutation of its rows."""

    observations = draw(_valid_observation_sets())
    permuted = tuple(draw(st.permutations(observations)))
    return observations, permuted


def _raw_records(observations: tuple[Observation, ...]) -> tuple[RawSourceRecord, ...]:
    return tuple(
        RawSourceRecord(
            source_name=_SOURCE_NAME,
            source_line=source_line,
            timestamp_raw=observation.timestamp_raw,
            series_raw=observation.series_raw,
            value_raw=observation.value_raw,
        )
        for source_line, observation in enumerate(observations, start=2)
    )


@settings(max_examples=100, deadline=None)
@given(case=_permuted_observation_sets())
def test_canonicalisation_is_deterministic_and_permutation_invariant(
    case: tuple[tuple[Observation, ...], tuple[Observation, ...]],
) -> None:
    observations, permuted_observations = case

    baseline = validate_records(_raw_records(observations))
    permuted = validate_records(_raw_records(permuted_observations))

    pd.testing.assert_frame_equal(permuted, baseline)
    assert baseline.equals(permuted)
    assert list(permuted.columns) == ["timestamp", "series", "value"]

    expected_order = baseline.sort_values(
        ["timestamp", "series"],
        ignore_index=True,
    )
    pd.testing.assert_frame_equal(baseline, expected_order)

    assert not permuted.duplicated(subset=["timestamp", "series"]).any()
