"""Theme validation and deterministic series colour properties.

Property 1: a Theme candidate with readable or absent assets is constructible
exactly when its dimensions are positive even integers, its safe area leaves a
renderable region, its palette is non-empty and contains valid colours, and its
watermark opacity is in [0, 1]. Accepted candidates expose the supplied custom
values.

Property 2: series colour assignment is independent of input order and follows
sorted series identifiers, cycling through the palette deterministically when
there are more series than colours.

**Validates: Requirements 1.2, 1.9, 1.10, 2.1, 2.2, 2.3, 2.5, 4.6**
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from datareels.theme import (
    SafeArea,
    Theme,
    ThemeValidationError,
    Watermark,
    WatermarkCorner,
    assign_series_colours,
)

_INVALID_COLOUR = "notacolour"

type _UnicodeCategory = Literal["L", "M", "N", "P", "S", "Z"]

_UNICODE_CATEGORIES: tuple[_UnicodeCategory, ...] = ("L", "M", "N", "P", "S", "Z")
_VALID_COLOURS = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)


@dataclass(frozen=True, slots=True)
class SafeAreaValues:
    top: float
    right: float
    bottom: float
    left: float


@dataclass(frozen=True, slots=True)
class WatermarkValues:
    opacity: float
    position: WatermarkCorner
    width_fraction: float


@dataclass(frozen=True, slots=True)
class ThemeCandidate:
    width: object
    height: object
    safe_area: SafeAreaValues
    palette: tuple[str, ...]
    watermark: WatermarkValues | None


@dataclass(frozen=True, slots=True)
class ColourAssignmentCase:
    series_ids: tuple[str, ...]
    palette: tuple[str, ...]
    permuted_series_ids: tuple[str, ...]


@st.composite
def _valid_dimensions(draw: DrawFn) -> int:
    return draw(st.integers(min_value=1, max_value=2048).map(lambda value: value * 2))


@st.composite
def _invalid_dimensions(draw: DrawFn) -> object:
    return draw(
        st.one_of(
            st.integers(max_value=0),
            st.integers(min_value=1, max_value=4095).filter(
                lambda value: value % 2 == 1
            ),
            st.just(2.0),
            st.just(True),
            st.just("1080"),
            st.none(),
        )
    )


@st.composite
def _valid_safe_areas(draw: DrawFn) -> SafeAreaValues:
    return SafeAreaValues(
        top=draw(st.floats(min_value=0.0, max_value=0.49)),
        right=draw(st.floats(min_value=0.0, max_value=0.49)),
        bottom=draw(st.floats(min_value=0.0, max_value=0.49)),
        left=draw(st.floats(min_value=0.0, max_value=0.49)),
    )


@st.composite
def _invalid_safe_areas(draw: DrawFn) -> SafeAreaValues:
    kind = draw(
        st.sampled_from(("negative", "too_large", "vertical_sum", "horizontal_sum"))
    )
    values = draw(_valid_safe_areas())

    if kind == "negative":
        field = draw(st.sampled_from(("top", "right", "bottom", "left")))
        return SafeAreaValues(
            top=draw(st.floats(min_value=-2.0, max_value=-0.0001))
            if field == "top"
            else values.top,
            right=draw(st.floats(min_value=-2.0, max_value=-0.0001))
            if field == "right"
            else values.right,
            bottom=draw(st.floats(min_value=-2.0, max_value=-0.0001))
            if field == "bottom"
            else values.bottom,
            left=draw(st.floats(min_value=-2.0, max_value=-0.0001))
            if field == "left"
            else values.left,
        )

    if kind == "too_large":
        field = draw(st.sampled_from(("top", "right", "bottom", "left")))
        return SafeAreaValues(
            top=draw(st.floats(min_value=1.0, max_value=2.0))
            if field == "top"
            else values.top,
            right=draw(st.floats(min_value=1.0, max_value=2.0))
            if field == "right"
            else values.right,
            bottom=draw(st.floats(min_value=1.0, max_value=2.0))
            if field == "bottom"
            else values.bottom,
            left=draw(st.floats(min_value=1.0, max_value=2.0))
            if field == "left"
            else values.left,
        )

    if kind == "vertical_sum":
        top = draw(st.floats(min_value=0.5, max_value=0.999))
        bottom = draw(st.floats(min_value=1.0 - top, max_value=0.999))
        return SafeAreaValues(
            top=top,
            right=values.right,
            bottom=bottom,
            left=values.left,
        )

    left = draw(st.floats(min_value=0.5, max_value=0.999))
    right = draw(st.floats(min_value=1.0 - left, max_value=0.999))
    return SafeAreaValues(
        top=values.top,
        right=right,
        bottom=values.bottom,
        left=left,
    )


@st.composite
def _valid_palettes(draw: DrawFn) -> tuple[str, ...]:
    return tuple(
        draw(
            st.lists(
                st.sampled_from(_VALID_COLOURS),
                min_size=1,
                max_size=8,
            )
        )
    )


@st.composite
def _invalid_palettes(draw: DrawFn) -> tuple[str, ...]:
    if draw(st.booleans()):
        return ()

    colours = draw(st.lists(st.sampled_from(_VALID_COLOURS), max_size=6))
    insertion_index = draw(st.integers(min_value=0, max_value=len(colours)))
    return (
        *colours[:insertion_index],
        _INVALID_COLOUR,
        *colours[insertion_index:],
    )


@st.composite
def _valid_opacities(draw: DrawFn) -> float:
    return draw(
        st.one_of(
            st.sampled_from((0.0, 1.0)),
            st.floats(min_value=0.0, max_value=1.0),
        )
    )


@st.composite
def _invalid_opacities(draw: DrawFn) -> float:
    return draw(
        st.one_of(
            st.floats(min_value=-10.0, max_value=-0.0001),
            st.floats(min_value=1.0001, max_value=10.0),
            st.sampled_from((-1.0, 2.0)),
        )
    )


@st.composite
def _watermark_values(
    draw: DrawFn, *, invalid_opacity: bool, force_present: bool
) -> WatermarkValues | None:
    if not force_present and not draw(st.booleans()):
        return None
    return WatermarkValues(
        opacity=draw(_invalid_opacities() if invalid_opacity else _valid_opacities()),
        position=draw(st.sampled_from(tuple(WatermarkCorner))),
        width_fraction=draw(st.sampled_from((0.1, 0.2, 0.5, 1.0))),
    )


@st.composite
def _theme_candidates(draw: DrawFn) -> ThemeCandidate:
    invalid_field = draw(
        st.sampled_from(
            (
                "none",
                "width",
                "height",
                "safe_area",
                "palette",
                "watermark_opacity",
                "multiple",
            )
        )
    )

    def is_invalid(field: str) -> bool:
        if invalid_field == field:
            return True
        if invalid_field == "multiple":
            return draw(st.booleans())
        return False

    invalid_width = is_invalid("width")
    invalid_height = is_invalid("height")
    invalid_safe_area = is_invalid("safe_area")
    invalid_palette = is_invalid("palette")
    invalid_opacity = is_invalid("watermark_opacity")

    return ThemeCandidate(
        width=draw(_invalid_dimensions() if invalid_width else _valid_dimensions()),
        height=draw(_invalid_dimensions() if invalid_height else _valid_dimensions()),
        safe_area=draw(
            _invalid_safe_areas() if invalid_safe_area else _valid_safe_areas()
        ),
        palette=draw(_invalid_palettes() if invalid_palette else _valid_palettes()),
        watermark=draw(
            _watermark_values(
                invalid_opacity=invalid_opacity,
                force_present=invalid_opacity,
            )
        ),
    )


def _valid_dimension(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, int)
        and value > 0
        and value % 2 == 0
    )


def _valid_safe_area(values: SafeAreaValues) -> bool:
    insets = (values.top, values.right, values.bottom, values.left)
    return (
        all(0.0 <= inset < 1.0 for inset in insets)
        and values.top + values.bottom < 1.0
        and values.left + values.right < 1.0
    )


def _valid_palette(palette: tuple[str, ...]) -> bool:
    return bool(palette) and all(colour in _VALID_COLOURS for colour in palette)


def _valid_watermark(watermark: WatermarkValues | None) -> bool:
    if watermark is None:
        return True
    return (
        0.0 <= watermark.opacity <= 1.0
        and 0.0 < watermark.width_fraction <= 1.0
        and watermark.position in tuple(WatermarkCorner)
    )


def _candidate_is_valid(candidate: ThemeCandidate) -> bool:
    return (
        _valid_dimension(candidate.width)
        and _valid_dimension(candidate.height)
        and _valid_safe_area(candidate.safe_area)
        and _valid_palette(candidate.palette)
        and _valid_watermark(candidate.watermark)
    )


def _construct_theme(candidate: ThemeCandidate, watermark_path: Path) -> Theme:
    safe_area = SafeArea(
        top=candidate.safe_area.top,
        right=candidate.safe_area.right,
        bottom=candidate.safe_area.bottom,
        left=candidate.safe_area.left,
    )
    watermark = (
        None
        if candidate.watermark is None
        else Watermark(
            image_path=watermark_path,
            opacity=candidate.watermark.opacity,
            position=candidate.watermark.position,
            width_fraction=candidate.watermark.width_fraction,
        )
    )
    return Theme(
        # Invalid candidates deliberately pass non-integer runtime values.
        width=cast(int, candidate.width),
        height=cast(int, candidate.height),
        background="#ffffff",
        palette=candidate.palette,
        font_family="DejaVu Sans",
        safe_area=safe_area,
        watermark=watermark,
    )


def _series_ids() -> SearchStrategy[str]:
    return st.text(
        alphabet=st.characters(whitelist_categories=_UNICODE_CATEGORIES),
        min_size=1,
        max_size=16,
    )


def _palette_colours() -> SearchStrategy[str]:
    return st.integers(min_value=0, max_value=0xFFFFFF).map(
        lambda value: f"#{value:06x}"
    )


@st.composite
def _colour_assignment_cases(draw: DrawFn) -> ColourAssignmentCase:
    palette = tuple(draw(st.lists(_palette_colours(), min_size=1, max_size=6)))
    ensure_cycling = draw(st.booleans())
    minimum_series = len(palette) + 1 if ensure_cycling else 1
    series_ids = tuple(
        draw(
            st.lists(
                _series_ids(),
                min_size=minimum_series,
                max_size=max(24, minimum_series),
                unique=True,
            )
        )
    )
    permuted_series_ids = tuple(draw(st.permutations(series_ids)))
    return ColourAssignmentCase(
        series_ids=series_ids,
        palette=palette,
        permuted_series_ids=permuted_series_ids,
    )


@pytest.fixture(scope="module")
def readable_watermark_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("theme-properties") / "watermark.bin"
    path.write_bytes(b"readable watermark asset")
    return path


@settings(max_examples=100, deadline=None)
@given(candidate=_theme_candidates())
def test_theme_validation_accepts_exactly_valid_candidates(
    candidate: ThemeCandidate, readable_watermark_path: Path
) -> None:
    """Property 1: Theme construction matches the validation contract.

    **Validates: Requirements 1.2, 2.1, 2.2, 2.3, 2.5**
    """

    if not _candidate_is_valid(candidate):
        with pytest.raises(ThemeValidationError):
            _construct_theme(candidate, readable_watermark_path)
        return

    theme = _construct_theme(candidate, readable_watermark_path)

    assert theme.width == candidate.width
    assert theme.height == candidate.height
    assert theme.safe_area.top == candidate.safe_area.top
    assert theme.safe_area.right == candidate.safe_area.right
    assert theme.safe_area.bottom == candidate.safe_area.bottom
    assert theme.safe_area.left == candidate.safe_area.left
    assert theme.palette == candidate.palette

    if candidate.watermark is None:
        assert theme.watermark is None
    else:
        assert theme.watermark is not None
        assert theme.watermark.opacity == candidate.watermark.opacity
        assert theme.watermark.position == candidate.watermark.position
        assert theme.watermark.width_fraction == candidate.watermark.width_fraction


@settings(max_examples=100, deadline=None)
@given(case=_colour_assignment_cases())
def test_series_colour_assignment_is_order_independent_and_cycles(
    case: ColourAssignmentCase,
) -> None:
    """Property 2: sorted, stable, deterministic series colour assignment.

    **Validates: Requirements 1.9, 1.10, 4.6**
    """

    sorted_ids = tuple(sorted(case.series_ids))
    expected = {
        series_id: case.palette[index % len(case.palette)]
        for index, series_id in enumerate(sorted_ids)
    }

    assignments = assign_series_colours(case.series_ids, case.palette)
    permuted_assignments = assign_series_colours(case.permuted_series_ids, case.palette)

    assert tuple(assignments) == sorted_ids
    assert assignments == expected
    assert permuted_assignments == expected

    theme = Theme(
        width=180,
        height=320,
        background="#ffffff",
        palette=case.palette,
    )
    assert theme.series_colours(case.series_ids) == expected
    assert theme.series_colours(case.permuted_series_ids) == expected

    for series_id in sorted_ids:
        assert theme.colour_for(series_id, case.series_ids) == expected[series_id]
        assert (
            theme.colour_for(series_id, case.permuted_series_ids) == expected[series_id]
        )
