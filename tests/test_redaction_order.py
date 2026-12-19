"""Exact diagnostic masking must not depend on environment enumeration order."""

from itertools import permutations

import pytest

from eslams._redaction import marker_order, mask_values
from eslams.provider_credentials import credential_redaction, redact_credentials
from eslams.providers import cohere, xai


@pytest.mark.parametrize("values", list(permutations(("orange-blue", "blue-violet", "blue"))))
def test_overlapping_labels_are_masked_once_in_any_order(values):
    text = "selected orange-blue-violet and blue"
    expected = "selected [REDACTED] and [REDACTED]"
    assert sorted(values, key=marker_order) == ["blue-violet", "orange-blue", "blue"]
    assert mask_values(text, values) == expected
    with credential_redaction(*values):
        assert redact_credentials(text) == expected
    assert cohere._redact_text(text, values) == expected
    with xai.credential_scope(*values):
        assert xai.scrub_text(text) == expected


def test_overlaps_within_one_marker_and_adjacent_ranges():
    assert mask_values("aaaaaa", ["aaa"]) == "[REDACTED]"
    assert mask_values("bluegreen", ["blue", "green"]) == "[REDACTED][REDACTED]"
    assert mask_values("unchanged text", ["", "blue"]) == "unchanged text"
    assert mask_values("replace green", ["green"], "") == "replace "
