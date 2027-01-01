"""Immutable, validated theme configuration for DataReels renderers.

The theme model is a data contract shared by renderers, built-in presets, and
future theme-pack loaders. It normalises colours to stable Matplotlib-compatible
values, validates safe-area and watermark geometry, and verifies that optional
font and image assets are readable.

Built-in presets live in an immutable registry, and deterministic
series-to-palette assignment keeps colours stable across frames, ranks, and
input ordering. The module deliberately contains no rendering or encoding
behaviour.
"""

import math
import os
from collections.abc import Iterable, Mapping
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Final, Self, cast

from matplotlib.colors import to_hex
from pydantic import (
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

_DEFAULT_FONT_FAMILY: Final[str] = "DejaVu Sans"
_VALUE_ERROR_PREFIX: Final[str] = "Value error, "

VERTICAL_PRESET_NAME: Final[str] = "vertical_1080x1920"
TEST_PRESET_NAME: Final[str] = "test_180x320"
DEFAULT_PRESET_NAME: Final[str] = VERTICAL_PRESET_NAME


class ThemeValidationError(ValueError):
    """Raised when theme values or referenced assets are invalid."""


class ThemeNotFoundError(LookupError):
    """Raised when a named theme preset is not registered."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"unknown theme preset: {name}")


def _normalise_colour(value: object) -> str:
    """Return a stable lowercase hex representation of a Matplotlib colour."""

    candidate: object = value.strip() if isinstance(value, str) else value
    if isinstance(candidate, str) and not candidate:
        raise ValueError("colour must not be empty")
    try:
        return to_hex(cast(Any, candidate))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid colour: {value!r}") from exc


def _finite_float(value: object, label: str) -> float:
    """Return ``value`` as a finite float, rejecting booleans and non-numbers."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number; got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number; got {value!r}")
    return number


def _readable_file(value: object, *, label: str) -> Path:
    """Return a readable regular-file path or raise a field validation error."""

    if isinstance(value, bool) or not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{label} must be a filesystem path; got {value!r}")

    try:
        path = Path(cast(Any, value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is invalid: {value!r}") from exc

    try:
        is_file = path.is_file()
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} is invalid: {path}: {exc}") from exc
    if not is_file:
        raise ValueError(f"{label} does not exist or is not a regular file: {path}")

    try:
        with path.open("rb") as stream:
            stream.read(1)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} cannot be read: {path}: {exc}") from exc
    return path


type Colour = Annotated[str, BeforeValidator(_normalise_colour)]


def _format_validation_error(exc: ValidationError, *, subject: str) -> str:
    """Convert Pydantic's aggregated errors into concise diagnostics."""

    details: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"])
        if message.startswith(_VALUE_ERROR_PREFIX):
            message = message[len(_VALUE_ERROR_PREFIX) :]
        # Nested theme models already format their own validation failures.
        for nested_subject in ("theme", "safe area", "watermark"):
            prefix = f"invalid {nested_subject}: "
            if message.startswith(prefix):
                message = message[len(prefix) :]
                break
        details.append(f"{location}: {message}" if location else message)
    joined = "; ".join(details) if details else str(exc)
    return f"invalid {subject}: {joined}"


class _ThemeModel(BaseModel):
    """Frozen base that exposes theme validation through one error type."""

    model_config = ConfigDict(frozen=True)

    _error_subject: ClassVar[str] = "theme"

    def __init__(self, /, **data: Any) -> None:
        try:
            super().__init__(**data)
        except ValidationError as exc:
            raise ThemeValidationError(
                _format_validation_error(exc, subject=self._error_subject)
            ) from exc


class SafeArea(_ThemeModel):
    """Fractional frame insets that leave a non-empty renderable region."""

    _error_subject: ClassVar[str] = "safe area"

    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0
    left: float = 0.0

    @field_validator("top", "right", "bottom", "left", mode="before")
    @classmethod
    def _validate_inset(cls, value: object, info: ValidationInfo) -> float:
        inset = _finite_float(value, f"safe area {info.field_name}")
        if not 0.0 <= inset < 1.0:
            raise ValueError(
                f"safe area {info.field_name} inset must be in [0, 1); got {value!r}"
            )
        return inset

    @model_validator(mode="after")
    def _validate_renderable_region(self) -> Self:
        if self.top + self.bottom >= 1.0:
            raise ValueError("safe area top and bottom insets must sum to less than 1")
        if self.left + self.right >= 1.0:
            raise ValueError("safe area left and right insets must sum to less than 1")
        return self


class WatermarkCorner(StrEnum):
    """Supported corners for watermark placement."""

    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"


# A descriptive alias for callers that name the enum after its role.
type WatermarkPosition = WatermarkCorner


class Watermark(_ThemeModel):
    """An optional image composited into a frame corner."""

    _error_subject: ClassVar[str] = "watermark"

    image_path: Path
    opacity: float = 1.0
    position: WatermarkCorner = Field(
        default=WatermarkCorner.BOTTOM_RIGHT,
        validation_alias=AliasChoices("position", "corner"),
    )
    width_fraction: float = Field(
        default=0.2,
        validation_alias=AliasChoices("width_fraction", "width"),
    )

    @field_validator("image_path", mode="before")
    @classmethod
    def _validate_image_path(cls, value: object) -> Path:
        return _readable_file(value, label="watermark image_path")

    @field_validator("opacity", mode="before")
    @classmethod
    def _validate_opacity(cls, value: object) -> float:
        opacity = _finite_float(value, "watermark opacity")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError(f"watermark opacity must be in [0, 1]; got {value!r}")
        return opacity

    @field_validator("position", mode="before")
    @classmethod
    def _validate_position(cls, value: object) -> WatermarkCorner:
        if isinstance(value, WatermarkCorner):
            return value
        if isinstance(value, str):
            normalised = value.strip().lower().replace("_", "-")
            try:
                return WatermarkCorner(normalised)
            except ValueError as exc:
                raise ValueError(
                    f"watermark position must be one of "
                    f"{', '.join(corner.value for corner in WatermarkCorner)}; "
                    f"got {value!r}"
                ) from exc
        raise ValueError(f"watermark position must be a corner name; got {value!r}")

    @field_validator("width_fraction", mode="before")
    @classmethod
    def _validate_width_fraction(cls, value: object) -> float:
        fraction = _finite_float(value, "watermark width_fraction")
        if not 0.0 < fraction <= 1.0:
            raise ValueError(
                f"watermark width_fraction must be in (0, 1]; got {value!r}"
            )
        return fraction

    @property
    def corner(self) -> WatermarkCorner:
        """Return the configured corner under its descriptive alias."""

        return self.position

    @property
    def width(self) -> float:
        """Return the configured width fraction under its short alias."""

        return self.width_fraction


class Theme(_ThemeModel):
    """The immutable visual configuration consumed by renderers."""

    _error_subject: ClassVar[str] = "theme"

    width: int
    height: int
    background: Colour
    palette: tuple[Colour, ...]
    font_family: str = _DEFAULT_FONT_FAMILY
    font_path: Path | None = None
    font_scale: float | None = None
    safe_area: SafeArea = Field(default_factory=SafeArea)
    watermark: Watermark | None = None
    text_colour: Colour | None = None
    grid_colour: Colour | None = None

    @field_validator("width", "height", mode="before")
    @classmethod
    def _validate_dimension(cls, value: object, info: ValidationInfo) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"{info.field_name} must be a positive even integer; got {value!r}"
            )
        if value <= 0 or value % 2 != 0:
            raise ValueError(
                f"{info.field_name} must be a positive even integer; got {value!r}"
            )
        return value

    @field_validator("palette", mode="before")
    @classmethod
    def _validate_palette(cls, value: object) -> tuple[object, ...]:
        if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
            raise ValueError("palette must be a non-empty sequence of colours")
        colours = tuple(value)
        if not colours:
            raise ValueError("palette must contain at least one colour")
        return colours

    @field_validator("font_family", mode="before")
    @classmethod
    def _validate_font_family(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("font_family must be a non-empty string")
        return value

    @field_validator("font_path", mode="before")
    @classmethod
    def _validate_font_path(cls, value: object) -> Path | None:
        if value is None:
            return None
        return _readable_file(value, label="font_path")

    @field_validator("font_scale", mode="before")
    @classmethod
    def _validate_font_scale(cls, value: object) -> float | None:
        if value is None:
            return None
        scale = _finite_float(value, "font_scale")
        if scale <= 0.0:
            raise ValueError(f"font_scale must be a positive number; got {value!r}")
        return scale

    @classmethod
    def from_preset(cls, name: str) -> Self:
        """Return the registered Theme_Preset named ``name``.

        Raises:
            ThemeNotFoundError: If no preset is registered under ``name``.
        """

        return cast(Self, get_theme_preset(name))

    @classmethod
    def preset(cls, name: str) -> Self:
        """Return the registered Theme_Preset named ``name``.

        This is a convenience alias for :meth:`from_preset`.
        """

        return cls.from_preset(name)

    def series_colours(self, series_ids: Iterable[str]) -> dict[str, str]:
        """Return deterministic series-to-colour assignments for this theme.

        Identifiers are sorted before palette indices are assigned, so the
        result does not depend on input order, rank, or frame index.
        """

        return assign_series_colours(series_ids, self.palette)

    def colour_for(self, series_id: str, series_ids: Iterable[str]) -> str:
        """Return the colour assigned to ``series_id`` within ``series_ids``."""

        return colour_for_series(series_id, series_ids, self.palette)

    # Readable aliases for callers that name the mapping rather than the value.
    series_colour_map = series_colours
    colour_map = series_colours
    assign_colours = series_colours


# Matplotlib's tab10 palette, expressed as stable hex values. The presets share
# it so series colours stay consistent between full-size and test renders.
_DEFAULT_PALETTE: Final[tuple[str, ...]] = (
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
_DEFAULT_BACKGROUND: Final[str] = "#ffffff"
_DEFAULT_SAFE_AREA: Final[SafeArea] = SafeArea(
    top=0.06,
    right=0.06,
    bottom=0.06,
    left=0.06,
)

THEME_PRESETS: Final[Mapping[str, Theme]] = MappingProxyType(
    {
        VERTICAL_PRESET_NAME: Theme(
            width=1080,
            height=1920,
            background=_DEFAULT_BACKGROUND,
            palette=_DEFAULT_PALETTE,
            font_family=_DEFAULT_FONT_FAMILY,
            safe_area=_DEFAULT_SAFE_AREA,
        ),
        TEST_PRESET_NAME: Theme(
            width=180,
            height=320,
            background=_DEFAULT_BACKGROUND,
            palette=_DEFAULT_PALETTE,
            font_family=_DEFAULT_FONT_FAMILY,
            safe_area=_DEFAULT_SAFE_AREA,
        ),
    }
)
"""Immutable registry of built-in Theme_Preset values keyed by name."""

# Convenient aliases for callers that name the registry rather than its values.
THEME_PRESET_REGISTRY: Final[Mapping[str, Theme]] = THEME_PRESETS
PRESETS: Final[Mapping[str, Theme]] = THEME_PRESETS


def get_theme_preset(name: str) -> Theme:
    """Return the registered Theme_Preset named ``name``.

    Raises:
        ThemeNotFoundError: If ``name`` is not a registered preset name.
    """

    if not isinstance(name, str):
        raise ThemeNotFoundError(str(name))
    try:
        return THEME_PRESETS[name]
    except KeyError as exc:
        raise ThemeNotFoundError(name) from exc


def preset_names() -> tuple[str, ...]:
    """Return registered preset names in deterministic registry order."""

    return tuple(THEME_PRESETS)


def default_theme() -> Theme:
    """Return the default ``vertical_1080x1920`` Theme_Preset."""

    return get_theme_preset(DEFAULT_PRESET_NAME)


def _normalise_series_identifiers(series_ids: Iterable[str]) -> tuple[str, ...]:
    """Return sorted unique series identifiers, rejecting non-string values."""

    if isinstance(series_ids, (str, bytes)):
        raise TypeError(
            "series_ids must be an iterable of series identifiers, not a single string"
        )
    try:
        supplied = tuple(series_ids)
    except TypeError as exc:
        raise TypeError("series_ids must be an iterable of strings") from exc

    for series_id in supplied:
        if not isinstance(series_id, str):
            raise TypeError(f"series identifiers must be strings; got {series_id!r}")
    return tuple(sorted(set(supplied)))


def _normalise_palette_colours(
    palette: Iterable[object] | Theme,
) -> tuple[str, ...]:
    """Return a non-empty palette normalised to stable colour values."""

    if isinstance(palette, Theme):
        return palette.palette
    if isinstance(palette, (str, bytes, Mapping)) or not isinstance(palette, Iterable):
        raise ThemeValidationError("palette must be a non-empty sequence of colours")

    colours = tuple(palette)
    if not colours:
        raise ThemeValidationError("palette must contain at least one colour")

    normalised: list[str] = []
    for colour in colours:
        try:
            normalised.append(_normalise_colour(colour))
        except ValueError as exc:
            raise ThemeValidationError(str(exc)) from exc
    return tuple(normalised)


def assign_series_colours(
    series_ids: Iterable[str],
    palette: Iterable[object] | Theme,
) -> dict[str, str]:
    """Assign stable colours to series identifiers.

    Identifiers are sorted and de-duplicated before palette indices are
    assigned, making the mapping independent of input order, data rank, and
    frame index. Palette entries are normalised to stable hex values and cycle
    deterministically when there are more series than colours.

    Args:
        series_ids: Series identifiers to colour. A single string is rejected
            because it is almost always an accidental iterable of characters.
        palette: A non-empty colour sequence, or a Theme whose palette is used.

    Returns:
        A mapping from each unique series identifier to its assigned colour,
        inserted in sorted identifier order.

    Raises:
        ThemeValidationError: If ``palette`` is empty or contains an invalid
            colour.
        TypeError: If ``series_ids`` is not an iterable of strings.
    """

    identifiers = _normalise_series_identifiers(series_ids)
    colours = _normalise_palette_colours(palette)
    return {
        series_id: colours[index % len(colours)]
        for index, series_id in enumerate(identifiers)
    }


def colour_for_series(
    series_id: str,
    series_ids: Iterable[str],
    palette: Iterable[object] | Theme,
) -> str:
    """Return the colour assigned to ``series_id`` within ``series_ids``.

    Raises:
        KeyError: If ``series_id`` is absent from ``series_ids``.
        ThemeValidationError: If ``palette`` is empty or contains an invalid
            colour.
    """

    if not isinstance(series_id, str):
        raise TypeError(f"series_id must be a string; got {series_id!r}")
    assignments = assign_series_colours(series_ids, palette)
    try:
        return assignments[series_id]
    except KeyError as exc:
        raise KeyError(
            f"series {series_id!r} is not present in the supplied identifiers"
        ) from exc


# Convenient aliases matching the module's descriptive naming style.
get_preset = get_theme_preset
load_theme_preset = get_theme_preset
resolve_theme_preset = get_theme_preset
available_presets = preset_names
registered_presets = preset_names
get_default_theme = default_theme
series_colour_map = assign_series_colours
series_colours = assign_series_colours
assign_colours = assign_series_colours


__all__ = [
    "Colour",
    "DEFAULT_PRESET_NAME",
    "PRESETS",
    "SafeArea",
    "TEST_PRESET_NAME",
    "THEME_PRESETS",
    "THEME_PRESET_REGISTRY",
    "Theme",
    "ThemeNotFoundError",
    "ThemeValidationError",
    "VERTICAL_PRESET_NAME",
    "Watermark",
    "WatermarkCorner",
    "WatermarkPosition",
    "assign_colours",
    "assign_series_colours",
    "available_presets",
    "colour_for_series",
    "default_theme",
    "get_default_theme",
    "get_preset",
    "get_theme_preset",
    "load_theme_preset",
    "preset_names",
    "registered_presets",
    "resolve_theme_preset",
    "series_colour_map",
    "series_colours",
]
