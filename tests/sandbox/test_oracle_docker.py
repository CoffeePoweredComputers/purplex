"""The existing oracle suites again, with Python oracles in real containers.

The classes are the ones the unit and integration jobs run on the process
transport; every test and assertion is inherited unchanged. Left out are the
tests about how the process transport starts and kills its child
(test_oracle_python_parity.py has their counterparts).
"""

from unittest.mock import patch

import pytest

from purplex.problems_app.services import (
    oracle_sandbox,
    oracle_service,
    probe_service,
)
from tests.integration import test_embed_demo_e2e as embed
from tests.integration import test_probe_refute_api as api
from tests.unit import (
    test_handler_submit_contracts,
    test_handlers_refute,
    test_oracle_messages,
    test_oracle_sandbox,
    test_probe_input_validation,
    test_probe_service_sandbox,
    test_submission_view,
)

pytestmark = pytest.mark.docker_sandbox

# Fixtures of the inherited tests.
probeable_problem = api.probeable_problem
hidden_signature_problem = api.hidden_signature_problem
refute_problem_fixture = api.refute_problem_fixture
without_free_slots = test_oracle_messages.without_free_slots
eager_demo = embed.eager_demo
oracle_pools = embed.oracle_pools
enrolled_user = test_submission_view.enrolled_user
auth_client = test_submission_view.auth_client


@pytest.fixture(autouse=True)
def on_docker(docker_oracle, settings, monkeypatch):
    """Send every oracle call of the test to the container.

    ORACLE_TRANSPORT does that for callers of OracleService. The patches do it
    for the inherited tests that call run_oracle_sandboxed themselves.
    """
    settings.ORACLE_TRANSPORT = "docker"
    in_container = oracle_service.run_oracle_in_container
    for module in (oracle_sandbox, test_oracle_sandbox):
        monkeypatch.setattr(module, "run_oracle_sandboxed", in_container)
    with (
        patch.object(oracle_sandbox, "_execute_child") as on_the_host,
        patch.object(
            docker_oracle, "run_python_child", wraps=docker_oracle.run_python_child
        ) as run,
    ):
        yield run
    on_the_host.assert_not_called()


class TestResults(test_oracle_sandbox.TestResults):
    pass


class TestErrors(test_oracle_sandbox.TestErrors):
    pass


class TestLimits(test_oracle_sandbox.TestLimits):
    # About subprocess.Popen and os.killpg on the host.
    test_child_gets_empty_environment = None
    test_timeout_kills_the_whole_process_group = None
    test_limits_are_applied_by_the_child_not_preexec_fn = None


class TestConcurrencyAndCore(test_oracle_sandbox.TestConcurrencyAndCore):
    pass


class TestProbeErrorHiding(test_probe_input_validation.TestOracleErrors):
    pass


class TestFailureMessages(test_oracle_messages.TestFailureMessages):
    pass


class TestRefuteProcessSubmission(test_handlers_refute.TestRefuteProcessSubmission):
    pass


class TestRefuteTestCounterexample(test_handlers_refute.TestRefuteTestCounterexample):
    pass


class TestRefuteSafeExecute(test_probe_service_sandbox.TestRefuteSafeExecute):
    # These two answer for the process transport.
    test_memory_error_has_message = None
    test_fixed_messages = None


@pytest.mark.django_db
class TestRefuteSubmitContract(test_handler_submit_contracts.TestRefuteSubmitContract):
    pass


@pytest.mark.django_db
class TestRefuteSubmissionView(test_submission_view.TestRefuteSubmissionView):
    pass


@pytest.mark.django_db
class TestProbeOracle(api.TestProbeOracle):
    pass


@pytest.mark.django_db
class TestRefuteTest(api.TestRefuteTest):
    pass


@pytest.mark.django_db
@pytest.mark.usefixtures("demo_counters")
class TestDemoEmbed:
    """An anonymous visitor's probes and counterexample, start to result."""

    test_probeable_code = staticmethod(embed.test_probeable_code)
    test_probeable_spec = staticmethod(embed.test_probeable_spec)
    test_refute = staticmethod(embed.test_refute)


def test_the_container_is_really_used(on_docker):
    result = probe_service.ProbeService._execute_oracle(
        "def f(x):\n    return x", "f", {"x": 1}
    )
    assert result["result"] == 1
    on_docker.assert_called_once()
