"""claim_holds is the one place a claim predicate is evaluated."""

import pytest

from purplex.problems_app.handlers.refute.handler import claim_holds

pytestmark = pytest.mark.unit


def test_an_ordinary_predicate_is_evaluated():
    assert claim_holds("result >= 0 and name.startswith('a')", {"name": "ab"}, 1)
    assert not claim_holds("result > x", {"x": 5}, 1)


@pytest.mark.parametrize(
    "predicate",
    [
        "().__class__.__base__.__subclasses__()",
        "'{0.__class__}'.format(result)",
        "(c for c in [1]).gi_frame",
    ],
)
def test_a_stored_predicate_that_leaves_its_values_is_never_evaluated(predicate):
    """Saves refuse these; one stored by another route must not run either."""
    with pytest.raises(ValueError, match="refused attribute"):
        claim_holds(predicate, {}, 1)
