"""Property 4: finite numeric values retain their value.

For every raw value that is finite numeric in ASCII decimal or scientific
notation after surrounding whitespace is trimmed, including a negative value,
validation must accept the observation and produce a float64 value equal to the
parsed numeric value, without applying chart-specific restrictions.

**Validates: Requirements 2.6, 2.8, 8.1**
"""

import math

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn

from datareels.preparation import (
    RawSourceRecord,
    normalise_value,
    validate_records,
)

_SOURCE_NAME = "observations.csv"
_GENERATED_VALUE_TIMESTAMP = "2025-01-01T00:00:00Z"
_OTHER_TIMESTAMP = "2025-01-02T00:00:00Z"
_SERIES = "Alpha"
_DIGITS = "0123456789"
_WHITESPACE = st.text(alphabet=" \t\n\r\v\f", max_size=2)


@st.composite
def _ascii_numeric_raw_values(draw: DrawFn) -> str:
    """Generate finite ASCII decimal or scientific values with whitespace."""

    integer_digits = draw(st.text(alphabet=_DIGITS, max_size=6))
    fraction_digits = draw(st.text(alphabet=_DIGITS, max_size=6))
    if draw(st.booleans()):
        mantissa = f"{integer_digits}.{fraction_digits}"
        if not integer_digits and not fraction_digits:
            mantissa = "0."
    else:
        mantissa = integer_digits or "0"

    sign = draw(st.sampled_from(("", "+", "-")))
    exponent_value = draw(st.integers(min_value=-300, max_value=300))
    exponent = draw(
        st.sampled_from(
            (
                "",
                f"e{exponent_value}",
                f"e{exponent_value:+d}",
                f"E{exponent_value}",
                f"E{exponent_value:+d}",
            )
        )
    )
    leading = draw(_WHITESPACE)
    trailing = draw(_WHITESPACE)
    return f"{leading}{sign}{mantissa}{exponent}{trailing}"


_RAW_NUMERIC_VALUES = st.one_of(
    _ascii_numeric_raw_values(),
    st.builds(
        lambda value, leading, trailing: f"{leading}{value!r}{trailing}",
        st.floats(allow_nan=False, allow_infinity=False, width=64),
        _WHITESPACE,
        _WHITESPACE,
    ),
)


@settings(max_examples=100, deadline=None)
@given(raw_value=_RAW_NUMERIC_VALUES)
def test_finite_ascii_numeric_values_are_accepted_and_preserved(
    raw_value: str,
) -> None:
    parsed = float(raw_value.strip())
    assert math.isfinite(parsed)

    normalised = normalise_value(raw_value)
    assert normalised is not None
    assert normalised == parsed

    dataset = validate_records(
        (
            RawSourceRecord(
                source_name=_SOURCE_NAME,
                source_line=2,
                timestamp_raw=_GENERATED_VALUE_TIMESTAMP,
                series_raw=_SERIES,
                value_raw=raw_value,
            ),
            RawSourceRecord(
                source_name=_SOURCE_NAME,
                source_line=3,
                timestamp_raw=_OTHER_TIMESTAMP,
                series_raw=_SERIES,
                value_raw="1",
            ),
        )
    )

    assert len(dataset) == 2
    assert dataset["value"].dtype == "float64"
    assert dataset.loc[0, "value"] == parsed
