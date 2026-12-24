"""How many questions (probes) a student may ask in a probeable problem.

One place for the rules both probeable types share: the modes, the bounds on
their settings, and the snapshot stored with every probe and submission.

Every limit is on probes, and every limit refills. Nothing here (or anywhere
else) refuses a submission or changes a score because of probes.
"""

from collections.abc import Callable
from typing import Any

PROBEABLE_TYPES = ("probeable_code", "probeable_spec")

EXPLORE = "explore"
TIMED = "timed"
COOLDOWN = "cooldown"

PROBE_MODE_CHOICES = [
    (EXPLORE, "Unlimited"),
    (TIMED, "Timed refill"),
    (COOLDOWN, "Submit to refill"),
]

# Accepted on input only, for clients and imports written before it was
# removed: its probes never came back.
RETIRED_BLOCK_MODE = "block"

REFILL_SECONDS_MIN = 10
REFILL_SECONDS_MAX = 1800
REFILL_SECONDS_DEFAULT = 60

# The settings each mode reads, with the smallest and largest allowed value.
_MODE_SETTINGS: dict[str, dict[str, tuple[int, int | None]]] = {
    EXPLORE: {},
    TIMED: {
        "max_probes": (1, None),
        "refill_seconds": (REFILL_SECONDS_MIN, REFILL_SECONDS_MAX),
    },
    COOLDOWN: {
        "max_probes": (1, None),
        "cooldown_attempts": (1, None),
        "cooldown_refill": (1, None),
    },
}


def normalize_probe_mode(mode: Any) -> Any:
    """``explore`` for the retired ``block`` mode, anything else unchanged."""
    return EXPLORE if mode == RETIRED_BLOCK_MODE else mode


def probe_mode_of(problem: Any) -> str:
    """The mode in force for ``problem``: a stored mode we do not know is unlimited."""
    mode = getattr(problem, "probe_mode", EXPLORE)
    return mode if mode in _MODE_SETTINGS else EXPLORE


def probe_settings_errors(current: Callable[[str], Any]) -> dict[str, str]:
    """Check the settings that the chosen mode uses.

    Args:
        current: Returns a field's value as the problem will be saved.

    Returns:
        Field name to error message; empty when the settings are valid.
    """
    errors: dict[str, str] = {}
    for field, (low, high) in _MODE_SETTINGS.get(current("probe_mode"), {}).items():
        value = current(field)
        if value is None:
            continue  # left out: the model default applies, which is in range
        if value < low or (high is not None and value > high):
            errors[field] = (
                f"Must be at least {low}"
                if high is None
                else f"Must be between {low} and {high} seconds"
            )
    return errors


def probe_rules_snapshot(problem: Any) -> dict[str, Any]:
    """The probe rules in force for ``problem`` now, for a stored record.

    Only the settings its mode uses. This is the author's configuration, not
    anything about the student.
    """
    mode = probe_mode_of(problem)
    return {
        "probe_mode": mode,
        **{field: getattr(problem, field) for field in _MODE_SETTINGS[mode]},
        "probe_first_reminder": problem.probe_first_reminder,
    }
