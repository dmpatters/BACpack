"""Whether a value is one a feed or manual write can put on an object of a
type: the rule the write API and the HTTP connectors share."""
from __future__ import annotations

from .choices import canonical
from .models import ANALOG_TYPES, BINARY_TYPES, MULTISTATE_TYPES
from .point_config import finite_float


def checked_feed_value(object_type: str, value, state_count: int):
    """`value` as it is queued (binary text canonical, a whole-number state
    an int), or ValueError saying why it is refused. None, a relinquish, is
    always legal. `state_count` is a multi-state object's number of states.
    Deliberately narrow: per object type, not every cast bacpypes3 makes."""
    if value is None:
        return None
    if object_type in ANALOG_TYPES:
        try:
            finite_float(value)
        # OverflowError: an integer too large for a float.
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"value {value!r} is not a valid number for {object_type}") from None
        return value
    if object_type in BINARY_TYPES:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return int(value)
        if isinstance(value, str):
            text = canonical(value, ("active", "inactive"))
            if text in ("active", "inactive"):
                return text
        raise ValueError(f"value {value!r} is not active/inactive, 0/1 or true/false for {object_type}")
    if object_type in MULTISTATE_TYPES:
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            # Not float(value): it overflows on a large int, already whole.
            and (isinstance(value, int) or value.is_integer())
            and 1 <= value <= state_count
        ):
            return int(value)
        raise ValueError(f"value {value!r} is not a state number 1-{state_count} for {object_type}")
    return value
