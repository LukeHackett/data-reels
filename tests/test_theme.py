"""Tests for the immutable theme model, presets, assets, and colour assignment."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from matplotlib import get_data_path
from pydantic import ValidationError

from datareels.theme import (
    DEFAULT_PRESET_NAME,
    PRESETS,
    TEST_PRESET_NAME,
    THEME_PRESETS,
    VERTICAL_PRESET_NAME,
    SafeArea,
    Theme,
    ThemeNotFoundError,
    ThemeValidationError,
    Watermark,
    WatermarkCorner,
    assign_series_colours,
    colour_for_series,
    default_theme,
    get_preset,
    get_theme_preset,
    preset_names,
)


def make_theme(**overrides: Any) -> Theme:
    values: dict[str, Any] = {
        "width": 320,
        "height": 568,
        "background": "#101010",
        "palette": ("#ff0000", "#00ff00"),
    }
    values.update(overrides)
    return Theme(**values)


def make_image(tmp_path: Path, name: str = "watermark.png") -> Path:
    path = tmp_path / name
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def make_watermark(image_path: Path, **overrides: Any) -> Watermark:
    values: dict[str, Any] = {
        "image_path": image_path,
        "opacity": 0.5,
        "position": "top-left",
        "width_fraction": 0.25,
    }
    values.update(overrides)
    return Watermark(**values)


def bundled_font_path() -> Path:
    return Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"


def test_vertical_preset_has_expected_dimensions_and_defaults() -> None:
    theme = get_theme_preset(VERTICAL_PRESET_NAME)

    assert (theme.width, theme.height) == (1080, 1920)
    assert theme.background == "#ffffff"
    assert theme.palette == (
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
    assert theme.font_family == "DejaVu Sans"
    assert theme.font_path is None
    assert theme.font_scale is None
    assert theme.safe_area == SafeArea(top=0.06, right=0.06, bottom=0.06, left=0.06)
    assert theme.text_colour is None
    assert theme.grid_colour is None
    assert theme.watermark is None


def test_test_preset_has_expected_dimensions() -> None:
    theme = get_theme_preset(TEST_PRESET_NAME)

    assert (theme.width, theme.height) == (180, 320)
    assert theme.palette == get_theme_preset(VERTICAL_PRESET_NAME).palette
    assert theme.watermark is None


def test_preset_registry_contains_both_presets_in_order() -> None:
    assert preset_names() == (VERTICAL_PRESET_NAME, TEST_PRESET_NAME)
    assert tuple(THEME_PRESETS) == (VERTICAL_PRESET_NAME, TEST_PRESET_NAME)
    assert PRESETS is THEME_PRESETS
    assert get_preset is get_theme_preset


def test_default_theme_is_the_vertical_preset() -> None:
    assert DEFAULT_PRESET_NAME == VERTICAL_PRESET_NAME
    assert default_theme() is get_theme_preset(VERTICAL_PRESET_NAME)
    assert Theme.from_preset(DEFAULT_PRESET_NAME) is default_theme()


@pytest.mark.parametrize(
    "lookup",
    [
        lambda: get_theme_preset("missing_preset"),
        lambda: get_preset("missing_preset"),
        lambda: Theme.from_preset("missing_preset"),
        lambda: Theme.preset("missing_preset"),
    ],
)
def test_unknown_preset_raises_theme_not_found_error(
    lookup: Callable[[], Theme],
) -> None:
    with pytest.raises(ThemeNotFoundError) as caught:
        lookup()

    assert caught.value.name == "missing_preset"
    assert "missing_preset" in str(caught.value)


def test_custom_theme_exposes_supplied_values(tmp_path: Path) -> None:
    font_path = tmp_path / "custom-font.ttf"
    shutil.copyfile(bundled_font_path(), font_path)
    image_path = make_image(tmp_path)

    theme = Theme(
        width=720,
        height=1280,
        background="navy",
        palette=cast(Any, ["red", "#00ff00"]),
        font_family="DejaVu Serif",
        font_path=font_path,
        font_scale=1.25,
        safe_area=SafeArea(top=0.1, right=0.05, bottom=0.15, left=0.02),
        watermark=Watermark.model_validate(
            {
                "image_path": image_path,
                "opacity": 0.5,
                "corner": "top-left",
                "width": 0.25,
            }
        ),
        text_colour="#eeeeee",
        grid_colour="#333333",
    )

    assert theme.width == 720
    assert theme.height == 1280
    assert theme.background == "#000080"
    assert theme.palette == ("#ff0000", "#00ff00")
    assert theme.font_family == "DejaVu Serif"
    assert theme.font_path == font_path
    assert theme.font_scale == 1.25
    assert theme.safe_area == SafeArea(top=0.1, right=0.05, bottom=0.15, left=0.02)
    assert theme.text_colour == "#eeeeee"
    assert theme.grid_colour == "#333333"
    assert theme.watermark is not None
    assert theme.watermark.image_path == image_path
    assert theme.watermark.opacity == 0.5
    assert theme.watermark.position is WatermarkCorner.TOP_LEFT
    assert theme.watermark.corner is WatermarkCorner.TOP_LEFT
    assert theme.watermark.width_fraction == 0.25
    assert theme.watermark.width == 0.25


def test_theme_is_frozen() -> None:
    theme = make_theme()

    with pytest.raises(ValidationError, match="frozen"):
        theme.width = 640


def test_theme_can_be_built_without_archives_or_asset_files() -> None:
    theme = Theme(
        width=640,
        height=480,
        background="#000000",
        palette=("#ffffff",),
        safe_area=SafeArea(),
    )

    assert theme.font_path is None
    assert theme.watermark is None
    assert set(theme.model_dump(mode="json")) == {
        "width",
        "height",
        "background",
        "palette",
        "font_family",
        "font_path",
        "font_scale",
        "safe_area",
        "watermark",
        "text_colour",
        "grid_colour",
    }


def test_default_font_family_is_bundled_with_matplotlib() -> None:
    theme = default_theme()

    assert theme.font_family == "DejaVu Sans"
    assert theme.font_path is None
    assert bundled_font_path().is_file()


def test_readable_custom_font_file_is_accepted(tmp_path: Path) -> None:
    font_path = tmp_path / "custom.ttf"
    font_path.write_bytes(b"font data")

    theme = make_theme(font_path=font_path)

    assert theme.font_path == font_path


def test_missing_font_file_is_rejected(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.ttf"

    with pytest.raises(ThemeValidationError, match="font_path"):
        make_theme(font_path=missing_path)


def test_font_path_that_is_not_a_regular_file_is_rejected(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "fonts"
    directory.mkdir()

    with pytest.raises(ThemeValidationError, match="font_path"):
        make_theme(font_path=directory)


@pytest.mark.parametrize("field", ["width", "height"])
@pytest.mark.parametrize("value", [0, -2, 3, 1080.0, True, "1080"])
def test_theme_rejects_invalid_dimensions(field: str, value: object) -> None:
    with pytest.raises(ThemeValidationError, match=field):
        make_theme(**{field: value})


@pytest.mark.parametrize("field", ["top", "right", "bottom", "left"])
@pytest.mark.parametrize("value", [-0.01, 1.0, 1.5])
def test_safe_area_rejects_out_of_range_insets(field: str, value: object) -> None:
    with pytest.raises(ThemeValidationError, match=field):
        SafeArea(**cast(Any, {field: value}))


@pytest.mark.parametrize(
    ("insets", "expected_message"),
    [
        ({"top": 0.5, "bottom": 0.5}, "top and bottom"),
        ({"top": 0.75, "bottom": 0.5}, "top and bottom"),
        ({"left": 0.6, "right": 0.4}, "left and right"),
        ({"left": 0.9, "right": 0.2}, "left and right"),
    ],
)
def test_safe_area_rejects_opposing_insets_without_a_renderable_region(
    insets: dict[str, float], expected_message: str
) -> None:
    with pytest.raises(ThemeValidationError, match=expected_message):
        SafeArea(**cast(Any, insets))


@pytest.mark.parametrize(
    "palette",
    [(), [], "", "red", 42, {"red": "#ff0000"}],
)
def test_theme_rejects_empty_or_non_sequence_palettes(palette: object) -> None:
    with pytest.raises(ThemeValidationError, match="palette"):
        make_theme(palette=palette)


@pytest.mark.parametrize(
    "palette",
    [("not-a-colour",), ("#ff0000", "also-not-a-colour")],
)
def test_theme_rejects_invalid_palette_colours(palette: object) -> None:
    with pytest.raises(ThemeValidationError, match="colour"):
        make_theme(palette=palette)


def test_watermark_defaults_to_bottom_right_full_opacity(
    tmp_path: Path,
) -> None:
    watermark = Watermark(image_path=make_image(tmp_path))

    assert watermark.position is WatermarkCorner.BOTTOM_RIGHT
    assert watermark.corner is WatermarkCorner.BOTTOM_RIGHT
    assert watermark.opacity == 1.0
    assert watermark.width_fraction == 0.2


@pytest.mark.parametrize("opacity", [0.0, 1.0])
def test_watermark_accepts_inclusive_opacity_bounds(
    tmp_path: Path, opacity: float
) -> None:
    watermark = make_watermark(make_image(tmp_path), opacity=opacity)

    assert watermark.opacity == opacity


@pytest.mark.parametrize("opacity", [-0.01, 1.01, float("nan"), float("inf")])
def test_watermark_rejects_opacity_outside_zero_to_one(
    tmp_path: Path, opacity: float
) -> None:
    with pytest.raises(ThemeValidationError, match="opacity"):
        make_watermark(make_image(tmp_path), opacity=opacity)


@pytest.mark.parametrize("width_fraction", [0.0, -0.1, 1.01])
def test_watermark_rejects_invalid_width_fraction(
    tmp_path: Path, width_fraction: float
) -> None:
    with pytest.raises(ThemeValidationError, match="width_fraction"):
        make_watermark(make_image(tmp_path), width_fraction=width_fraction)


@pytest.mark.parametrize("position", ["centre", "", "top", 3])
def test_watermark_rejects_unknown_position(tmp_path: Path, position: object) -> None:
    with pytest.raises(ThemeValidationError, match="position"):
        make_watermark(make_image(tmp_path), position=position)


def test_missing_watermark_image_is_rejected(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.png"

    with pytest.raises(ThemeValidationError, match="image_path"):
        make_watermark(missing_path)


def test_watermark_image_that_is_not_a_regular_file_is_rejected(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "images"
    directory.mkdir()

    with pytest.raises(ThemeValidationError, match="image_path"):
        make_watermark(directory)


def test_theme_without_watermark_settings_has_no_watermark() -> None:
    theme = make_theme()

    assert theme.watermark is None
    assert theme.model_dump(mode="json")["watermark"] is None


def test_theme_serializes_to_json_compatible_values_and_round_trips(
    tmp_path: Path,
) -> None:
    font_path = tmp_path / "font.ttf"
    shutil.copyfile(bundled_font_path(), font_path)
    image_path = make_image(tmp_path)
    theme = make_theme(
        background="#123456",
        palette=("#abcdef", "#fedcba"),
        font_path=font_path,
        font_scale=1.5,
        safe_area=SafeArea(top=0.1, bottom=0.2),
        watermark=Watermark(
            image_path=image_path,
            opacity=0.4,
            position=WatermarkCorner.BOTTOM_LEFT,
            width_fraction=0.3,
        ),
        text_colour="#ffffff",
        grid_colour="#000000",
    )

    payload = theme.model_dump(mode="json")
    encoded = json.dumps(payload)
    restored = Theme.model_validate(json.loads(encoded))

    assert payload["background"] == "#123456"
    assert payload["palette"] == ["#abcdef", "#fedcba"]
    assert payload["font_path"] == str(font_path)
    assert payload["safe_area"] == {
        "top": 0.1,
        "right": 0.0,
        "bottom": 0.2,
        "left": 0.0,
    }
    assert payload["watermark"] == {
        "image_path": str(image_path),
        "opacity": 0.4,
        "position": "bottom-left",
        "width_fraction": 0.3,
    }
    assert restored == theme


def test_colour_assignment_is_sorted_and_independent_of_input_order() -> None:
    palette = ("#ff0000", "#00ff00", "#0000ff")

    first = assign_series_colours(["Gamma", "Alpha", "Beta"], palette)
    second = assign_series_colours(["Beta", "Gamma", "Alpha"], palette)
    with_duplicates = assign_series_colours(
        ["Alpha", "Beta", "Gamma", "Alpha"], palette
    )

    assert first == {"Alpha": "#ff0000", "Beta": "#00ff00", "Gamma": "#0000ff"}
    assert tuple(first) == ("Alpha", "Beta", "Gamma")
    assert second == first
    assert with_duplicates == first


def test_colour_assignment_cycles_through_palette_deterministically() -> None:
    palette = ("#ff0000", "#00ff00")

    assignments = assign_series_colours(
        ["delta", "alpha", "charlie", "bravo", "echo"], palette
    )

    assert assignments == {
        "alpha": "#ff0000",
        "bravo": "#00ff00",
        "charlie": "#ff0000",
        "delta": "#00ff00",
        "echo": "#ff0000",
    }
    assert assign_series_colours(assignments, palette) == assignments


def test_colour_assignment_does_not_depend_on_series_rank() -> None:
    theme = make_theme(palette=("#111111", "#222222", "#333333"))
    alphabetical = ["Alpha", "Beta", "Gamma"]
    ranked = ["Gamma", "Beta", "Alpha"]

    assert theme.series_colours(alphabetical) == theme.series_colours(ranked)
    assert assign_series_colours(alphabetical, theme) == {
        "Alpha": "#111111",
        "Beta": "#222222",
        "Gamma": "#333333",
    }


def test_theme_colour_helpers_use_the_same_assignment() -> None:
    theme = make_theme(palette=("#111111", "#222222"))
    series_ids = ["Beta", "Alpha"]

    assert theme.series_colours(series_ids) == {
        "Alpha": "#111111",
        "Beta": "#222222",
    }
    assert theme.series_colour_map(series_ids) == theme.series_colours(series_ids)
    assert theme.colour_map(series_ids) == theme.series_colours(series_ids)
    assert theme.assign_colours(series_ids) == theme.series_colours(series_ids)
    assert theme.colour_for("Beta", series_ids) == "#222222"
    assert colour_for_series("Alpha", series_ids, theme) == "#111111"

    with pytest.raises(KeyError, match="not present"):
        colour_for_series("missing", series_ids, theme)


def test_colour_assignment_handles_empty_series_and_rejects_bad_inputs() -> None:
    theme = make_theme()

    assert assign_series_colours([], theme) == {}
    with pytest.raises(ThemeValidationError, match="palette"):
        assign_series_colours(["Alpha"], [])
    with pytest.raises(TypeError, match="single string"):
        assign_series_colours("Alpha", theme)
    with pytest.raises(TypeError, match="strings"):
        assign_series_colours(cast(Any, ["Alpha", 1]), theme)
