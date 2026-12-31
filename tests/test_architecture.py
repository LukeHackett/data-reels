"""Architecture fitness tests for the data-preparation module boundaries.

The rules enforce the dependency direction documented in the
data-preparation design: ``cli`` -> ``interpolate`` -> ``preparation`` ->
``errors``. ``cli`` is the composition root and is deliberately excluded
from the core-module restrictions so it can orchestrate future chart
renderers and encoders.
"""

import re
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
