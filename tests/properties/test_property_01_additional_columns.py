import csv
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd  # type: ignore[import-untyped]
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.preparation import validate_source


@dataclass(frozen=True, slots=True)
class RawObservation:
    timestamp_raw: str
    series_raw: str
    value_raw: str


@dataclass(frozen=True, slots=True)
class ExtraColumns:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class CsvTable:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def csv_text() -> SearchStrategy[str]:
    """Generate arbitrary UTF-8 field content, including CSV delimiters."""

    return st.text(alphabet=st.characters(codec="utf-8"), max_size=16)


def timestamp_text() -> SearchStrategy[str]:
    return st.datetimes(
        min_value=datetime(2000, 1, 1),
        max_value=datetime(2030, 12, 31, 23, 59, 59, 999999),
    ).map(lambda value: f"{value.isoformat()}Z")


def series_core() -> SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="_-",
        ),
        min_size=1,
        max_size=12,
    )


def surrounding_whitespace() -> SearchStrategy[str]:
    return st.sampled_from(("", " ", "\t", "  "))


def value_text() -> SearchStrategy[str]:
    return st.floats(
        allow_nan=False,
        allow_infinity=False,
        width=64,
    ).map(repr)


@st.composite
def raw_observations(draw: DrawFn) -> tuple[RawObservation, ...]:
    """Generate observations with unique keys and two distinct timestamps."""

    timestamps = draw(st.lists(timestamp_text(), min_size=2, max_size=5, unique=True))
    series_cores = draw(st.lists(series_core(), min_size=1, max_size=4, unique=True))

    observations: list[RawObservation] = []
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
                draw(surrounding_whitespace()) + core + draw(surrounding_whitespace())
            )
            observations.append(
                RawObservation(
                    timestamp_raw=timestamp,
                    series_raw=series,
                    value_raw=draw(value_text()),
                )
            )

    return tuple(observations)


@st.composite
def extra_columns(draw: DrawFn, row_count: int) -> ExtraColumns:
    column_count = draw(st.integers(min_value=0, max_value=4))
    generated_names = draw(
        st.lists(
            csv_text(),
            min_size=column_count,
            max_size=column_count,
        )
    )
    header = tuple(
        f"extra_{index}_{name}" for index, name in enumerate(generated_names)
    )
    rows = draw(
        st.lists(
            st.lists(
                csv_text(),
                min_size=column_count,
                max_size=column_count,
            ),
            min_size=row_count,
            max_size=row_count,
        )
    )
    return ExtraColumns(
        header=header,
        rows=tuple(tuple(row) for row in rows),
    )


def baseline_table(observations: tuple[RawObservation, ...]) -> CsvTable:
    return CsvTable(
        header=("timestamp", "series", "value"),
        rows=tuple(
            (
                observation.timestamp_raw,
                observation.series_raw,
                observation.value_raw,
            )
            for observation in observations
        ),
    )


def extended_table(
    observations: tuple[RawObservation, ...],
    extra: ExtraColumns,
    order: Sequence[int],
) -> CsvTable:
    columns: list[tuple[str, tuple[str, ...]]] = [
        (
            "timestamp",
            tuple(observation.timestamp_raw for observation in observations),
        ),
        (
            "series",
            tuple(observation.series_raw for observation in observations),
        ),
        (
            "value",
            tuple(observation.value_raw for observation in observations),
        ),
    ]
    columns.extend(
        (name, tuple(row[index] for row in extra.rows))
        for index, name in enumerate(extra.header)
    )

    ordered_columns = [columns[index] for index in order]
    return CsvTable(
        header=tuple(name for name, _ in ordered_columns),
        rows=tuple(
            tuple(values[row_index] for _, values in ordered_columns)
            for row_index in range(len(observations))
        ),
    )


@st.composite
def equivalent_tables(draw: DrawFn) -> tuple[CsvTable, CsvTable, CsvTable]:
    """Generate one required-column table and two tables with extra columns."""

    observations = draw(raw_observations())
    baseline = baseline_table(observations)

    first_extra = draw(extra_columns(len(observations)))
    first_order = draw(st.permutations(tuple(range(3 + len(first_extra.header)))))
    second_extra = draw(extra_columns(len(observations)))
    second_order = draw(st.permutations(tuple(range(3 + len(second_extra.header)))))

    return (
        baseline,
        extended_table(observations, first_extra, first_order),
        extended_table(observations, second_extra, second_order),
    )


def write_csv(path: Path, table: CsvTable) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(table.header)
        writer.writerows(table.rows)


@settings(max_examples=100, deadline=None)
@given(tables=equivalent_tables())
def test_additional_columns_do_not_change_canonical_observations(
    tables: tuple[CsvTable, CsvTable, CsvTable],
) -> None:
    """Property 1: additional columns do not change canonical observations.

    **Validates: Requirements 1.1, 1.2**
    """

    baseline_table_data, first_extended, second_extended = tables

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        baseline_path = root / "baseline.csv"
        first_path = root / "first-extended.csv"
        second_path = root / "second-extended.csv"
        write_csv(baseline_path, baseline_table_data)
        write_csv(first_path, first_extended)
        write_csv(second_path, second_extended)

        baseline = validate_source(
            baseline_path,
            source_name="observations.csv",
        )
        first = validate_source(
            first_path,
            source_name="observations.csv",
        )
        second = validate_source(
            second_path,
            source_name="observations.csv",
        )

        pd.testing.assert_frame_equal(first, baseline)
        pd.testing.assert_frame_equal(second, baseline)
