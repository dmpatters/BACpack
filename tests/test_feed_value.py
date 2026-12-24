"""The value rule the write API and the HTTP connectors share."""
from __future__ import annotations

import pytest

from bacpack.feed_value import checked_feed_value


@pytest.mark.parametrize(
    "object_type, value, queued",
    [("analog-input", 5.5, 5.5), ("binary-input", 1.0, 1), ("binary-value", "Active", "active"),
     ("multi-state-value", 3.0, 3), ("binary-output", None, None)],
)
def test_legal_values(object_type, value, queued):
    assert checked_feed_value(object_type, value, 3) == queued


@pytest.mark.parametrize(
    "object_type, value, says",
    [("analog-value", "abc", "not a valid number"), ("binary-input", 5.0, "not active/inactive"),
     ("multi-state-input", 0.0, "not a state number 1-3"), ("multi-state-output", 5.0, "not a state number 1-3"),
     ("multi-state-value", 2.5, "not a state number 1-3")],
)
def test_refused_values(object_type, value, says):
    with pytest.raises(ValueError, match=says):
        checked_feed_value(object_type, value, 3)
