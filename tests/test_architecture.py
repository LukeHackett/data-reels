"""Architecture fitness tests for DataReels module boundaries.

The data-preparation rules enforce the dependency direction documented in its
design: ``cli`` -> ``interpolate`` -> ``preparation`` -> ``errors``. ``cli`` is
the composition root and is deliberately excluded from the core-module
restrictions so it can orchestrate future chart renderers and encoders.

The rendering rules use source-level import scanning so protocol modules,
charts, the FFmpeg adapter, and shared path safety keep their intended
boundaries without importing heavy runtime dependencies.
"""

import ast
import re
import sys
from pathlib import Path

import pytest
from archunitpython import (
    CheckOptions,
    assert_passes,
    extract_graph,
    project_files,
)

_SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
_SOURCE_PATH = str(_SOURCE_ROOT)
_RULE_OPTIONS = CheckOptions(extended_dependencies=True)

_CORE_MODULES = ("errors.py", "preparation.py", "interpolate.py")
_ARCHITECTURE_SUBJECTS = (*_CORE_MODULES, "cli.py")

_FORBIDDEN_INTERNAL_DEPENDENCIES = (
    ("errors.py", "preparation.py"),
    ("errors.py", "interpolate.py"),
    ("errors.py", "cli.py"),
    ("preparation.py", "interpolate.py"),
    ("preparation.py", "cli.py"),
    ("interpolate.py", "cli.py"),
)

_RENDERING_MODULE_PATH = re.compile(
    r"(?:^|/)(?:charts?|encoders?)(?:/|[._-]|$)",
    re.IGNORECASE,
)


def test_architecture_rules_select_existing_source_files() -> None:
    """Guard against dependency rules passing with an empty subject selection."""

    selected = {
        Path(edge.source).name
        for edge in extract_graph(_SOURCE_PATH, options=_RULE_OPTIONS)
    }
    missing = set(_ARCHITECTURE_SUBJECTS).difference(selected)
    assert not missing, (
        f"architecture subjects missing from {_SOURCE_ROOT}: {sorted(missing)}"
    )


def test_datareels_modules_have_no_import_cycles() -> None:
    rule = (
        project_files(_SOURCE_PATH)
        .in_folder("**/datareels")
        .should()
        .have_no_cycles()
        .because(
            "Validation, frame preparation, reporting, and the CLI must remain "
            "independently importable; cycles would couple their lifecycles."
        )
    )
    assert_passes(rule, _RULE_OPTIONS)


@pytest.mark.parametrize(
    ("subject", "dependency"),
    _FORBIDDEN_INTERNAL_DEPENDENCIES,
)
def test_core_modules_do_not_depend_upward(
    subject: str,
    dependency: str,
) -> None:
    rule = (
        project_files(_SOURCE_PATH)
        .with_name(subject)
        .should_not()
        .depend_on_files()
        .with_name(dependency)
        .because(
            "The designed dependency direction is cli -> interpolate -> "
            f"preparation -> errors, so {subject} must not depend on {dependency}."
        )
    )
    assert_passes(rule, _RULE_OPTIONS)


@pytest.mark.parametrize("module", _CORE_MODULES)
def test_core_modules_do_not_depend_on_chart_or_encoder_modules(module: str) -> None:
    rule = (
        project_files(_SOURCE_PATH)
        .with_name(module)
        .should_not()
        .depend_on_files()
        .in_path(_RENDERING_MODULE_PATH)
        .because(
            f"{module} is a rendering-independent core module; chart and "
            "encoder modules must consume prepared data, never the reverse."
        )
    )
    assert_passes(rule, _RULE_OPTIONS)


@pytest.mark.parametrize("module", _CORE_MODULES)
def test_core_modules_do_not_depend_on_rendering_or_cloud_libraries(
    module: str,
) -> None:
    rule = (
        project_files(_SOURCE_PATH)
        .with_name(module)
        .should_not()
        .depend_on_external_modules()
        .matching("boto3*")
        .matching("chart*")
        .matching("encoder*")
        .matching("matplotlib*")
        .because(
            f"{module} must stay testable without chart rendering, video "
            "encoding, or cloud SDKs; those dependencies belong to outer adapters."
        )
    )
    assert_passes(rule, _RULE_OPTIONS)


_PROTOCOL_SOURCE_PATHS: tuple[Path, ...] = (
    _SOURCE_ROOT / "datareels" / "encoder.py",
    _SOURCE_ROOT / "datareels" / "charts" / "renderer.py",
)
_CHART_SOURCE_PATHS: tuple[Path, ...] = tuple(
    sorted((_SOURCE_ROOT / "datareels" / "charts").rglob("*.py"))
)
_FFMPEG_ADAPTER_SOURCE_PATH = _SOURCE_ROOT / "datareels" / "ffmpeg_encoder.py"
_PATH_SAFETY_SOURCE_PATH = _SOURCE_ROOT / "datareels" / "path_safety.py"
_PATH_IDENTITY_CONSUMER_PATHS: tuple[Path, ...] = (
    _SOURCE_ROOT / "datareels" / "errors.py",
    _SOURCE_ROOT / "datareels" / "render.py",
)
_RENDER_SOURCE_PATH = _SOURCE_ROOT / "datareels" / "render.py"
_CLI_SOURCE_PATH = _SOURCE_ROOT / "datareels" / "cli.py"

_CHART_ALLOWED_DATAREELS_MODULES: tuple[str, ...] = (
    "datareels.charts",
    "datareels.interpolate",
    "datareels.theme",
)
_FFMPEG_ADAPTER_FORBIDDEN_MODULES: tuple[str, ...] = (
    "datareels.charts",
    "datareels.cli",
    "datareels.preparation",
)
_BOUNDARY_SOURCE_PATHS: tuple[Path, ...] = (
    *_PROTOCOL_SOURCE_PATHS,
    _FFMPEG_ADAPTER_SOURCE_PATH,
    _PATH_SAFETY_SOURCE_PATH,
    *_PATH_IDENTITY_CONSUMER_PATHS,
    _RENDER_SOURCE_PATH,
    _CLI_SOURCE_PATH,
)


def _source_path_id(path: Path) -> str:
    return path.relative_to(_SOURCE_ROOT).as_posix()


def _parse_source(source_path: Path) -> ast.AST:
    return ast.parse(
        source_path.read_text(encoding="utf-8"),
        filename=str(source_path),
    )


def _absolute_import_from_module(
    source_path: Path,
    node: ast.ImportFrom,
) -> str:
    """Resolve an ImportFrom node to an absolute module name."""

    if node.level == 0:
        return node.module or ""

    package_parts = list(
        source_path.relative_to(_SOURCE_ROOT).with_suffix("").parts[:-1]
    )
    levels_up = node.level - 1
    if levels_up:
        package_parts = package_parts[:-levels_up]
    if node.module:
        package_parts.extend(node.module.split("."))
    return ".".join(package_parts)


def _imports_in(source_path: Path) -> frozenset[str]:
    """Return imported modules and imported symbols without importing code."""

    imports: set[str] = set()
    for node in ast.walk(_parse_source(source_path)):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_import_from_module(source_path, node)
            if module:
                imports.add(module)
            imports.update(
                f"{module}.{alias.name}" if module else alias.name
                for alias in node.names
                if alias.name != "*"
            )
    return frozenset(imports)


def _is_same_or_descendant_module(imported: str, module: str) -> bool:
    return imported == module or imported.startswith(f"{module}.")


def _imports_module(source_path: Path, module: str) -> bool:
    return any(
        _is_same_or_descendant_module(imported, module)
        for imported in _imports_in(source_path)
    )


def _non_standard_library_imports(source_path: Path) -> frozenset[str]:
    return frozenset(
        imported
        for imported in _imports_in(source_path)
        if imported.partition(".")[0] not in sys.stdlib_module_names
    )


def _ffmpeg_imports(source_path: Path) -> frozenset[str]:
    return frozenset(
        imported
        for imported in _imports_in(source_path)
        if "ffmpeg" in imported.casefold()
    )


def _called_function_names(source_path: Path) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(_parse_source(source_path)):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            names.add(node.func.id)
        elif isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
    return frozenset(names)


def test_rendering_boundary_sources_exist() -> None:
    """Guard against import rules passing with missing source subjects."""

    missing = [
        _source_path_id(source_path)
        for source_path in _BOUNDARY_SOURCE_PATHS
        if not source_path.is_file()
    ]
    assert not missing, f"rendering architecture subjects are missing: {missing}"
    assert _CHART_SOURCE_PATHS, "no chart modules were found for architecture rules"


@pytest.mark.parametrize(
    "source_path",
    _PROTOCOL_SOURCE_PATHS,
    ids=_source_path_id,
)
def test_protocol_modules_use_only_standard_library_imports(
    source_path: Path,
) -> None:
    non_standard = sorted(_non_standard_library_imports(source_path))
    assert not non_standard, (
        f"{_source_path_id(source_path)} must remain standard-library only; "
        f"found imports outside the standard library: {non_standard}"
    )


@pytest.mark.parametrize(
    "source_path",
    _PROTOCOL_SOURCE_PATHS,
    ids=_source_path_id,
)
def test_protocol_modules_do_not_import_ffmpeg_or_subprocess(
    source_path: Path,
) -> None:
    imports = _imports_in(source_path)
    forbidden = sorted(
        imported
        for imported in imports
        if "ffmpeg" in imported.casefold()
        or _is_same_or_descendant_module(imported, "subprocess")
    )
    assert not forbidden, (
        f"{_source_path_id(source_path)} is a protocol module and must not "
        f"spawn processes or depend on FFmpeg: {forbidden}"
    )


@pytest.mark.parametrize(
    "source_path",
    _CHART_SOURCE_PATHS,
    ids=_source_path_id,
)
def test_chart_modules_do_not_import_ffmpeg(source_path: Path) -> None:
    ffmpeg_imports = sorted(_ffmpeg_imports(source_path))
    assert not ffmpeg_imports, (
        f"{_source_path_id(source_path)} must render prepared frame data "
        f"without FFmpeg dependencies: {ffmpeg_imports}"
    )


@pytest.mark.parametrize(
    "source_path",
    _CHART_SOURCE_PATHS,
    ids=_source_path_id,
)
def test_chart_modules_only_depend_on_chart_data_and_theme_modules(
    source_path: Path,
) -> None:
    unexpected = sorted(
        imported
        for imported in _imports_in(source_path)
        if _is_same_or_descendant_module(imported, "datareels")
        and not any(
            _is_same_or_descendant_module(imported, allowed)
            for allowed in _CHART_ALLOWED_DATAREELS_MODULES
        )
    )
    assert not unexpected, (
        f"{_source_path_id(source_path)} must not reach into validation, "
        "render orchestration, encoder, or CLI modules; chart dependencies "
        f"are limited to prepared data, themes, and chart protocols: {unexpected}"
    )


@pytest.mark.parametrize("forbidden_module", _FFMPEG_ADAPTER_FORBIDDEN_MODULES)
def test_ffmpeg_adapter_does_not_import_outer_layers(
    forbidden_module: str,
) -> None:
    assert not _imports_module(_FFMPEG_ADAPTER_SOURCE_PATH, forbidden_module), (
        f"{_source_path_id(_FFMPEG_ADAPTER_SOURCE_PATH)} must stay behind the "
        f"encoder protocol and not import {forbidden_module}"
    )


def test_ffmpeg_adapter_depends_on_the_encoder_protocol() -> None:
    assert _imports_module(_FFMPEG_ADAPTER_SOURCE_PATH, "datareels.encoder")


def test_path_safety_uses_only_standard_library_imports() -> None:
    non_standard = sorted(_non_standard_library_imports(_PATH_SAFETY_SOURCE_PATH))
    assert not non_standard, (
        "path_safety.py must stay reusable by error reporting and rendering "
        "without importing rendering, encoder, CLI, or other application "
        f"modules: {non_standard}"
    )


@pytest.mark.parametrize(
    "source_path",
    _PATH_IDENTITY_CONSUMER_PATHS,
    ids=_source_path_id,
)
def test_output_destinations_use_shared_path_identity_contract(
    source_path: Path,
) -> None:
    assert _imports_module(source_path, "datareels.path_safety"), (
        f"{_source_path_id(source_path)} must use the shared path-safety module"
    )
    assert "paths_identify_same_file" in _called_function_names(source_path), (
        f"{_source_path_id(source_path)} must compare destination identity "
        "with paths_identify_same_file"
    )


def test_render_uses_encoder_contract_without_importing_ffmpeg_adapter() -> None:
    assert _imports_module(_RENDER_SOURCE_PATH, "datareels.encoder")
    assert _imports_module(_RENDER_SOURCE_PATH, "datareels.encoder_factory")

    ffmpeg_imports = sorted(_ffmpeg_imports(_RENDER_SOURCE_PATH))
    assert not ffmpeg_imports, (
        "render.py must obtain encoders through the protocol and factory; "
        f"direct FFmpeg imports are forbidden: {ffmpeg_imports}"
    )


def test_cli_does_not_import_ffmpeg_adapter_or_ffmpeg_libraries() -> None:
    ffmpeg_imports = sorted(_ffmpeg_imports(_CLI_SOURCE_PATH))
    assert not ffmpeg_imports, (
        "the CLI must use the render service rather than FFmpeg-specific "
        f"types: {ffmpeg_imports}"
    )
