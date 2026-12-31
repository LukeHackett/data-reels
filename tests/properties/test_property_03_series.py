"""Property 3: series normalisation changes only surrounding whitespace.

**Validates: Requirements 2.4**
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from datareels.preparation import normalise_series


@settings(max_examples=100, deadline=None)
@given(raw=st.text())
def test_series_normalisation_preserves_case_and_non_surrounding_characters(
    raw: str,
) -> None:
    assert normalise_series(raw) == raw.strip()
