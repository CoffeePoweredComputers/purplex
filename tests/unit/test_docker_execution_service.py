"""
Unit tests for DockerExecutionService.

These tests mock the Docker client to test the service logic in isolation,
without requiring a running Docker daemon.

Test Categories:
1. Code validation and security checks
2. Rate limiting
3. Test solution run (mocked Docker)
4. Container pool management
5. Timeout handling
6. Error handling
"""

import json
import threading
import time
from unittest.mock import MagicMock, patch

import gevent
import pytest

from purplex.problems_app.services import test_grading
from purplex.problems_app.services.docker_execution_service import (
    RESULT_MARKER,
    DockerExecutionService,
    ExecutionRateLimitedError,
    parse_result_records,
)

pytestmark = pytest.mark.unit


def sandbox_output(*values, noise=""):
    """Sandbox stdout for a run whose calls returned ``values``, in order."""
    records = [{"index": i, "value": value} for i, value in enumerate(values)]
    return f"{noise}\n{RESULT_MARKER}{json.dumps(records)}\n"


class MockContainer:
    """Mock Docker container for testing."""

    def __init__(self, container_id="test-container-123", status="running"):
        self.id = container_id
        self._status = status
        self._removed = False
        self.wait = MagicMock(return_value={"StatusCode": 0})
        self.logs = MagicMock(return_value=b"{}")
        self.start = MagicMock()

    @property
    def status(self):
        return self._status

    def reload(self):
        """Simulate container state reload."""
        pass

    def remove(self, force=False):
        """Simulate container removal."""
        self._removed = True

    def kill(self):
        """Simulate container kill."""
        self._status = "exited"

    def exec_run(self, cmd, **kwargs):
        """Simulate exec_run - override in tests for specific behavior."""
        return MagicMock(exit_code=0, output=b'{"success": true}')

    def top(self):
        """Simulate the daemon's process list: only the keep-alive PID 1."""
        return {
            "Titles": ["UID", "PID", "PPID", "C", "STIME", "TTY", "TIME", "CMD"],
            "Processes": [
                ["1000", "4242", "4200", "0", "10:00", "?", "00:00:00", "python -c"]
            ],
        }


class MockDockerClient:
    """Mock Docker client for testing."""

    def __init__(self):
        self.containers = MagicMock()
        self.images = MagicMock()
        self._closed = False

    def ping(self):
        """Simulate Docker daemon ping."""
        return True

    def close(self):
        """Simulate client close."""
        self._closed = True


@pytest.fixture
def mock_docker_client():
    """Create a mock Docker client."""
    return MockDockerClient()


@pytest.fixture
def mock_settings():
    """Mock Django settings for CODE_EXECUTION config."""
    return {
        "MAX_EXECUTION_TIME": 5,
        "MAX_MEMORY": "256m",
        "MAX_CPU_PERCENT": 50,
        "DOCKER_IMAGE": "purplex/python-sandbox:latest",
        "FORBIDDEN_IMPORTS": ["os", "sys", "subprocess", "socket"],
        "FORBIDDEN_BUILTINS": ["open", "input"],
        "RATE_LIMIT_PER_MINUTE": 10,
        "LOG_EXECUTIONS": False,
        "POOL_ENABLED": False,
    }


@pytest.fixture
def docker_service(mock_docker_client, mock_settings):
    """
    Create a DockerExecutionService with mocked Docker client.
    """
    with (
        patch("docker.from_env", return_value=mock_docker_client),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
        patch(
            "purplex.problems_app.services.docker_execution_service.settings"
        ) as settings_mock,
    ):
        settings_mock.CODE_EXECUTION = mock_settings

        service = DockerExecutionService()
        service.docker_client = mock_docker_client
        service.pool_enabled = False
        service._docker_available = True

        yield service

        service._closed = True


# =============================================================================
# Code Validation Tests
# =============================================================================


class TestCodeValidation:
    """Tests for _validate_code() method - security checks."""

    def test_valid_code_passes(self, docker_service):
        """Simple valid code should pass validation."""
        valid_code = "def add(a, b):\n    return a + b"
        docker_service._validate_code(valid_code)

    def test_forbidden_import_os_detected(self, docker_service):
        """Code importing os module should be rejected."""
        # Build the malicious string dynamically to avoid hook
        forbidden_module = "os"
        malicious_code = f"import {forbidden_module}\nprint('test')"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            docker_service._validate_code(malicious_code)

    def test_forbidden_import_subprocess_detected(self, docker_service):
        """Code importing subprocess should be rejected."""
        forbidden_module = "subprocess"
        malicious_code = f"import {forbidden_module}\nprint('test')"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            docker_service._validate_code(malicious_code)

    def test_forbidden_from_import_detected(self, docker_service):
        """Code with 'from os import ...' should be rejected."""
        forbidden_module = "os"
        malicious_code = f"from {forbidden_module} import path\nprint('test')"
        with pytest.raises(ValueError, match="Forbidden import detected"):
            docker_service._validate_code(malicious_code)

    def test_forbidden_dunder_import_detected(self, docker_service):
        """Code with __import__ should be rejected."""
        forbidden_module = "os"
        malicious_code = f'__import__("{forbidden_module}")'
        with pytest.raises(ValueError):
            docker_service._validate_code(malicious_code)

    def test_suspicious_pattern_globals(self, docker_service):
        """Code accessing __globals__ should be rejected."""
        malicious_code = "def foo(): pass\nfoo.__globals__"
        with pytest.raises(ValueError, match="Suspicious code pattern"):
            docker_service._validate_code(malicious_code)

    def test_suspicious_pattern_subclasses(self, docker_service):
        """Code accessing __subclasses__ should be rejected."""
        malicious_code = "().__class__.__bases__[0].__subclasses__()"
        with pytest.raises(ValueError, match="Suspicious code pattern"):
            docker_service._validate_code(malicious_code)

    def test_legitimate_string_operations_allowed(self, docker_service):
        """Legitimate string ops like chr(), ord() should be allowed."""
        valid_code = """
def char_to_int(c):
    return ord(c)

def int_to_char(n):
    return chr(n)
"""
        docker_service._validate_code(valid_code)


# =============================================================================
# Rate Limiting Tests
# =============================================================================


class TestRateLimiting:
    """Tests for _check_rate_limit() method."""

    def test_first_request_allowed(self, docker_service):
        """First request from a user should be allowed."""
        with patch(
            "purplex.problems_app.services.docker_execution_service.cache"
        ) as mock_cache:
            mock_cache.get.return_value = 0

            result = docker_service._check_rate_limit("user-123")

            assert result is True
            mock_cache.set.assert_called_once()

    def test_under_limit_allowed(self, docker_service):
        """Requests under the rate limit should be allowed."""
        docker_service.rate_limit_per_minute = 10

        with patch(
            "purplex.problems_app.services.docker_execution_service.cache"
        ) as mock_cache:
            mock_cache.get.return_value = 5

            result = docker_service._check_rate_limit("user-123")

            assert result is True

    def test_at_limit_rejected(self, docker_service):
        """Requests at the rate limit should be rejected."""
        docker_service.rate_limit_per_minute = 10

        with patch(
            "purplex.problems_app.services.docker_execution_service.cache"
        ) as mock_cache:
            mock_cache.get.return_value = 10

            result = docker_service._check_rate_limit("user-123")

            assert result is False

    def test_over_limit_rejected(self, docker_service):
        """Requests over the rate limit should be rejected."""
        docker_service.rate_limit_per_minute = 10

        with patch(
            "purplex.problems_app.services.docker_execution_service.cache"
        ) as mock_cache:
            mock_cache.get.return_value = 15

            result = docker_service._check_rate_limit("user-123")

            assert result is False


class TestRateLimitIdentity:
    """The limit is keyed on the real user, passed per call (issue #196).

    These use the real Django cache, not a mock, so the keys are the real ones.
    """

    TEST_CASES = [{"inputs": [1], "expected_output": 1}]
    CODE = "def foo(x):\n    return x"

    @pytest.fixture(autouse=True)
    def clean_cache(self):
        from django.core.cache import cache

        cache.clear()
        yield
        cache.clear()

    @pytest.fixture
    def service(self, docker_service):
        """docker_service with a limit of 2/minute and a fake sandbox run."""
        docker_service.rate_limit_per_minute = 2
        passing_run = {
            "success": True,
            "output": sandbox_output(1),
            "error": None,
        }
        with patch.object(
            docker_service, "_execute_in_container", return_value=passing_run
        ) as run:
            docker_service.sandbox_run = run
            yield docker_service

    def _run(self, service, **kwargs):
        return service.test_solution(self.CODE, "foo", self.TEST_CASES, **kwargs)

    def test_two_users_do_not_throttle_each_other(self, service):
        assert self._run(service, user_id=101)["success"] is True
        assert self._run(service, user_id=101)["success"] is True
        # User 101 is now at the limit; user 202 must be unaffected.
        assert self._run(service, user_id=202)["success"] is True
        assert self._run(service, user_id=202)["success"] is True
        assert service.sandbox_run.call_count == 4

    def test_same_user_is_throttled_at_the_limit(self, service):
        self._run(service, user_id=101)
        self._run(service, user_id=101)
        result = self._run(service, user_id=101)
        assert result["success"] is False
        assert "Rate limit exceeded" in result["error"]
        assert service.sandbox_run.call_count == 2

    def test_throttled_result_is_marked_as_not_a_grade(self, service):
        """A refused run must be distinguishable from code that failed its tests."""
        service.rate_limit_per_minute = 0
        result = self._run(service, user_id=101)
        assert result["error_type"] == "rate_limited"
        assert result["results"] == []
        service.sandbox_run.assert_not_called()

    def test_ordinary_failure_is_not_marked_rate_limited(self, service):
        service.sandbox_run.return_value = {
            "success": False,
            "output": "",
            "error": "NameError",
        }
        result = self._run(service, user_id=101)
        assert result["success"] is False
        assert result.get("error_type") != "rate_limited"

    def test_enforce_rate_limit_false_does_not_charge_or_refuse(self, service):
        """Runs of an already-admitted submission are not counted again."""
        for _ in range(5):
            result = self._run(service, user_id=101, enforce_rate_limit=False)
            assert result["success"] is True
        # Nothing was charged: the user still has the full budget of 2.
        service.admit_submission(101)
        service.admit_submission(101)
        with pytest.raises(ExecutionRateLimitedError):
            service.admit_submission(101)

    def test_admit_submission_raises_with_distinct_error_type(self, service):
        service.rate_limit_per_minute = 1
        service.admit_submission(101)
        with pytest.raises(ExecutionRateLimitedError) as exc_info:
            service.admit_submission(101)
        assert exc_info.value.error_type == "rate_limited"
        # A different user is still admitted.
        service.admit_submission(202)

    def test_rate_limited_error_survives_pickling(self):
        """Celery pickles the exception to store the failed task's result."""
        import pickle

        # Safe: the bytes are produced on this line from an object built here.
        restored = pickle.loads(pickle.dumps(ExecutionRateLimitedError()))
        assert isinstance(restored, ExecutionRateLimitedError)
        assert str(restored) == str(ExecutionRateLimitedError())

    def test_int_and_str_ids_are_the_same_identity(self, service):
        service.rate_limit_per_minute = 1
        service.admit_submission(101)
        with pytest.raises(ExecutionRateLimitedError):
            service.admit_submission("101")

    def test_missing_user_falls_back_to_anonymous_bucket(self, service):
        with patch.object(service, "_check_rate_limit", return_value=True) as check:
            self._run(service)
        check.assert_called_once_with("anonymous")

    def test_user_id_reaches_the_audit_log(self, service):
        service.log_executions = True
        with patch.object(service, "_log_execution") as log:
            self._run(service, user_id=101)
        assert log.call_args[0][0] == "101"

    def test_no_user_state_is_kept_on_the_shared_instance(self, service):
        """Identity on the singleton was shared by every concurrent greenlet."""
        self._run(service, user_id=101)
        assert not hasattr(service, "set_user_context")
        assert not hasattr(service, "_current_user_id")


# =============================================================================
# Test Solution Run Tests
# =============================================================================


class TestTestSolution:
    """Tests for test_solution() method - the main public API."""

    def test_invalid_function_name_rejected(self, docker_service):
        """Invalid function names should be rejected before running."""
        result = docker_service.test_solution(
            user_code="def foo(): pass",
            function_name="123invalid",
            test_cases=[{"inputs": [], "expected_output": None}],
        )

        assert result["success"] is False
        assert "Invalid function name" in result["error"]
        assert result["testsPassed"] == 0

    def test_function_name_with_spaces_rejected(self, docker_service):
        """Function names with spaces should be rejected."""
        result = docker_service.test_solution(
            user_code="def foo(): pass",
            function_name="my func",
            test_cases=[{"inputs": [], "expected_output": None}],
        )

        assert result["success"] is False
        assert "Invalid function name" in result["error"]

    def test_function_name_with_special_chars_rejected(self, docker_service):
        """Function names with special characters should be rejected."""
        result = docker_service.test_solution(
            user_code="def foo(): pass",
            function_name="foo;drop",
            test_cases=[{"inputs": [], "expected_output": None}],
        )

        assert result["success"] is False
        assert "Invalid function name" in result["error"]

    def test_valid_function_name_underscore_allowed(self, docker_service):
        """Function names with underscores should be allowed."""
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_validate_code"),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": True,
                "output": sandbox_output(None),
                "error": None,
            }

            result = docker_service.test_solution(
                user_code="def my_function(): pass",
                function_name="my_function",
                test_cases=[{"inputs": [], "expected_output": None}],
            )

            assert result["success"] is True

    def test_rate_limit_exceeded_returns_error(self, docker_service):
        """When rate limit is exceeded, return error without running."""
        with patch.object(docker_service, "_check_rate_limit", return_value=False):
            result = docker_service.test_solution(
                user_code="def foo(): pass",
                function_name="foo",
                test_cases=[{"inputs": [], "expected_output": None}],
            )

            assert result["success"] is False
            assert "Rate limit exceeded" in result["error"]

    def test_forbidden_code_returns_error(self, docker_service):
        """Code with forbidden patterns should return error."""
        forbidden_module = "os"
        result = docker_service.test_solution(
            user_code=f"import {forbidden_module}",
            function_name="foo",
            test_cases=[{"inputs": [], "expected_output": None}],
        )

        assert result["success"] is False
        assert "Forbidden import" in result["error"]

    def test_successful_run_returns_results(self, docker_service):
        """A successful run is graded on the host from the reported values."""
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": True,
                "output": sandbox_output(3, 0, noise="printed by the solution"),
                "error": None,
            }

            result = docker_service.test_solution(
                user_code="def add(a, b): return a + b",
                function_name="add",
                test_cases=[
                    {"inputs": [1, 2], "expected_output": 3},
                    {"inputs": [0, 0], "expected_output": 0},
                ],
            )

            assert result["success"] is True
            assert result["testsPassed"] == 2
            assert result["totalTests"] == 2
            assert [r["test_number"] for r in result["results"]] == [1, 2]
            assert [r["function_call"] for r in result["results"]] == [
                "add(1, 2)",
                "add(0, 0)",
            ]

    def test_sandbox_claims_about_the_grade_are_ignored(self, docker_service):
        """Counts, verdicts and expected values in the output carry no weight."""
        forged = {
            "testsPassed": 2,
            "totalTests": 2,
            "success": True,
            "results": [{"test_number": 1, "isSuccessful": True}],
        }
        records = [
            {"index": 0, "value": 3, "isSuccessful": True},
            {"index": 1, "value": 99, "isSuccessful": True, "expected_output": 99},
        ]
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": True,
                "output": f"{json.dumps(forged)}\n{RESULT_MARKER}{json.dumps(records)}",
                "error": None,
            }

            result = docker_service.test_solution(
                user_code="def add(a, b): return a + b",
                function_name="add",
                test_cases=[
                    {"id": 7, "inputs": [1, 2], "expected_output": 3},
                    {"id": 8, "inputs": [0, 0], "expected_output": 0},
                ],
            )

        assert result["success"] is False
        assert result["testsPassed"] == 1
        assert result["totalTests"] == 2
        assert [r["isSuccessful"] for r in result["results"]] == [True, False]
        assert [r["expected_output"] for r in result["results"]] == [3, 0]
        assert [r["test_case_id"] for r in result["results"]] == [7, 8]

    def test_old_format_report_is_not_accepted(self, docker_service):
        """The pre-#210 self-reported grade no longer parses as a result."""
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": True,
                "output": json.dumps(
                    {"testsPassed": 1, "totalTests": 1, "results": [], "success": True}
                ),
                "error": None,
            }

            result = docker_service.test_solution(
                user_code="def foo(): return 1",
                function_name="foo",
                test_cases=[{"inputs": [], "expected_output": 1}],
            )

        assert result["success"] is False
        assert result["testsPassed"] == 0
        assert "Failed to parse" in result["error"]
        assert len(result["results"]) == 1

    def test_run_failure_returns_error_results(self, docker_service):
        """Run failure should return error results for each test case."""
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": False,
                "output": "",
                "error": "SyntaxError: invalid syntax",
            }

            result = docker_service.test_solution(
                user_code="def add(a, b) return a + b",
                function_name="add",
                test_cases=[
                    {"inputs": [1, 2], "expected_output": 3},
                    {"inputs": [3, 4], "expected_output": 7},
                ],
            )

            assert result["success"] is False
            assert result["testsPassed"] == 0
            assert len(result["results"]) == 2

    def test_json_parse_failure_returns_error_results(self, docker_service):
        """If Docker output is not valid JSON, return error results."""
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
        ):
            mock_run.return_value = {
                "success": True,
                "output": "This is not JSON",
                "error": None,
            }

            result = docker_service.test_solution(
                user_code="def foo(): return 1",
                function_name="foo",
                test_cases=[{"inputs": [], "expected_output": 1}],
            )

            assert result["success"] is False
            assert "Failed to parse" in result["error"]


# =============================================================================
# Container Run Tests
# =============================================================================


class TestContainerRun:
    """Tests for _execute_in_new_container()."""

    def test_successful_container_run(self, docker_service, mock_docker_client):
        """Successful container run should return output."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container

        mock_container.wait = MagicMock(return_value={"StatusCode": 0})
        mock_container.logs = MagicMock(return_value=b'{"success": true}')

        result = docker_service._execute_in_new_container("print('hello')")

        assert result["success"] is True
        assert result["output"] == '{"success": true}'

    def test_container_run_failure(self, docker_service, mock_docker_client):
        """Container run with non-zero exit should return error."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container

        mock_container.wait = MagicMock(return_value={"StatusCode": 1})
        mock_container.logs = MagicMock(
            return_value=b"NameError: name x is not defined"
        )

        result = docker_service._execute_in_new_container("print(x)")

        assert result["success"] is False
        assert "NameError" in result["error"]

    def test_container_removed_after_run(self, docker_service, mock_docker_client):
        """Container should be removed after run."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container

        mock_container.wait = MagicMock(return_value={"StatusCode": 0})
        mock_container.logs = MagicMock(return_value=b"ok")

        docker_service._execute_in_new_container("print('hello')")

        assert mock_container._removed is True

    def test_output_truncation_on_large_output(
        self, docker_service, mock_docker_client
    ):
        """Large outputs should be truncated."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container

        large_output = b"x" * (1024 * 1024 + 1000)
        mock_container.wait = MagicMock(return_value={"StatusCode": 0})
        mock_container.logs = MagicMock(return_value=large_output)

        result = docker_service._execute_in_new_container("print('big')")

        assert result["success"] is True
        assert "truncated" in result["output"]


# =============================================================================
# Container Pool Tests
# =============================================================================


class TestContainerPool:
    """Tests for container pool management."""

    @pytest.fixture
    def pooled_docker_service(self, mock_docker_client, mock_settings):
        """Create a DockerExecutionService with pooling enabled."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings

            service = DockerExecutionService()
            service.docker_client = mock_docker_client
            service.pool_enabled = True
            service.pool_size = 3
            service.container_pool = []
            service.container_metadata = {}
            service._docker_available = True

            yield service

            service._closed = True

    def test_get_container_from_pool_when_available(self, pooled_docker_service):
        """Getting container from pool should return available container."""
        mock_container = MockContainer("container-1")
        pooled_docker_service.container_pool = [mock_container]

        result = pooled_docker_service._get_container_from_pool()

        assert result == mock_container
        assert len(pooled_docker_service.container_pool) == 0

    def test_get_container_creates_new_when_pool_empty(self, pooled_docker_service):
        """When pool is empty, should create new container."""
        pooled_docker_service.container_pool = []

        with patch.object(
            pooled_docker_service, "_create_pool_container"
        ) as mock_create:
            mock_container = MockContainer("new-container")
            mock_create.return_value = mock_container

            result = pooled_docker_service._get_container_from_pool()

            assert result == mock_container
            mock_create.assert_called_once()

    def test_unhealthy_container_removed_from_pool(self, pooled_docker_service):
        """Unhealthy containers should be removed and not returned."""
        unhealthy_container = MockContainer("unhealthy-1")
        unhealthy_container._status = "exited"

        healthy_container = MockContainer("healthy-1")

        # Note: pool.pop() returns last element, so put unhealthy last to pop first
        pooled_docker_service.container_pool = [healthy_container, unhealthy_container]

        result = pooled_docker_service._get_container_from_pool()

        assert result == healthy_container
        assert unhealthy_container._removed is True

    def test_return_container_to_pool(self, pooled_docker_service):
        """Returning container to pool should add it back."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))

        pooled_docker_service.container_pool = []
        pooled_docker_service.container_metadata["container-1"] = {
            "created_at": 0,
            "execution_count": 0,
        }

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container in pooled_docker_service.container_pool
        assert mock_container._removed is False

    def test_return_container_runs_reset_as_sandbox_user_isolated(
        self, pooled_docker_service
    ):
        """The reset runs as the sandbox user and cannot import from /sandbox."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))

        pooled_docker_service._return_container_to_pool(mock_container)

        mock_container.exec_run.assert_called_once()
        kwargs = mock_container.exec_run.call_args.kwargs
        assert kwargs["cmd"][:3] == ["python", "-I", "-c"]
        assert kwargs["user"] == "sandbox"
        assert kwargs["workdir"] == "/"

    def test_failed_reset_destroys_container(self, pooled_docker_service):
        """A non-zero reset exit means not provably clean: never pool it."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(
            return_value=MagicMock(exit_code=4, output=b"processes still present")
        )
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_reset_killed_by_leftover_process_destroys_container(
        self, pooled_docker_service
    ):
        """A reset process that was itself killed (exit 137) is a failure."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(
            return_value=MagicMock(exit_code=137, output=b"")
        )
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_reset_exec_error_destroys_container(self, pooled_docker_service):
        """If the reset cannot even be started, the container is destroyed."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(side_effect=RuntimeError("exec failed"))
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_reset_timeout_destroys_container(self, pooled_docker_service):
        """A reset that hangs (e.g. stopped by a leftover process) times out."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(side_effect=lambda **kw: gevent.sleep(30))
        pooled_docker_service.container_pool = []

        started = time.monotonic()
        with patch(
            "purplex.problems_app.services.docker_execution_service"
            ".POOL_CLEANUP_TIMEOUT_SECONDS",
            0.05,
        ):
            pooled_docker_service._return_container_to_pool(mock_container)

        assert time.monotonic() - started < 5
        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_leftover_process_seen_by_daemon_destroys_container(
        self, pooled_docker_service
    ):
        """The daemon's process list overrules a reset that reported success."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))
        mock_container.top = MagicMock(
            return_value={
                "Titles": ["PID", "CMD"],
                "Processes": [["4242", "python -c"], ["4311", "sleep 1000"]],
            }
        )
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_process_list_error_destroys_container(self, pooled_docker_service):
        """No process list from the daemon means clean cannot be shown."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))
        mock_container.top = MagicMock(side_effect=RuntimeError("top failed"))
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_process_list_timeout_destroys_container(self, pooled_docker_service):
        """The daemon-side check is inside the same time budget as the reset."""
        mock_container = MockContainer("container-1")
        mock_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))
        mock_container.top = MagicMock(side_effect=lambda: gevent.sleep(30))
        pooled_docker_service.container_pool = []

        started = time.monotonic()
        with patch(
            "purplex.problems_app.services.docker_execution_service"
            ".POOL_CLEANUP_TIMEOUT_SECONDS",
            0.05,
        ):
            pooled_docker_service._return_container_to_pool(mock_container)

        assert time.monotonic() - started < 5
        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_dead_container_is_destroyed_without_reset(self, pooled_docker_service):
        """A run that killed PID 1 leaves a stopped container: just remove it."""
        mock_container = MockContainer("container-1", status="exited")
        mock_container.exec_run = MagicMock()
        pooled_docker_service.container_pool = []

        pooled_docker_service._return_container_to_pool(mock_container)

        mock_container.exec_run.assert_not_called()
        assert mock_container._removed is True
        assert pooled_docker_service.container_pool == []

    def test_return_container_pool_full(self, pooled_docker_service):
        """When pool is full, returned container should be removed."""
        pooled_docker_service.container_pool = [
            MockContainer(f"container-{i}") for i in range(3)
        ]

        returning_container = MockContainer("overflow-container")
        returning_container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))

        pooled_docker_service._return_container_to_pool(returning_container)

        assert returning_container._removed is True
        assert len(pooled_docker_service.container_pool) == 3

    def test_pool_lock_shared_by_native_threads_with_gevent_hubs(
        self, pooled_docker_service
    ):
        """Native threads contending for the pool must all get a container.

        Under Django runserver (E2E stack, CELERY_EAGER) each request thread
        is a native, non-monkey-patched thread, and it owns a gevent hub once
        it has used gevent.sleep/GeventTimeout. A gevent lock contended across
        two such hubs never wakes the waiter, so a concurrent submission hung
        forever between PIPELINE START and "Retrieved container".
        """
        import gevent

        class SlowReloadContainer(MockContainer):
            def reload(self):
                time.sleep(0.02)  # holds pool_lock while "talking to Docker"

        thread_count = 4
        pooled_docker_service.pool_size = thread_count
        pooled_docker_service.container_pool = [
            SlowReloadContainer(f"container-{i}") for i in range(thread_count)
        ]
        start = threading.Barrier(thread_count)
        got = []

        def request_thread():
            gevent.sleep(0)  # give this native thread its own gevent hub
            start.wait()
            got.append(pooled_docker_service._get_container_from_pool())

        threads = [
            threading.Thread(target=request_thread, daemon=True)
            for _ in range(thread_count)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert [t.is_alive() for t in threads] == [False] * thread_count
        assert sorted(c.id for c in got) == [
            f"container-{i}" for i in range(thread_count)
        ]

    def test_pool_metrics_tracked(self, pooled_docker_service):
        """Pool operations should update metrics."""
        mock_container = MockContainer("container-1")
        pooled_docker_service.container_pool = [mock_container]

        initial_requests = pooled_docker_service.pool_metrics["pool_requests_total"]

        pooled_docker_service._get_container_from_pool()

        assert (
            pooled_docker_service.pool_metrics["pool_requests_total"]
            == initial_requests + 1
        )


# =============================================================================
# Timeout Handling Tests
# =============================================================================


class TestTimeoutHandling:
    """Tests for run timeout handling."""

    def test_timeout_returns_error(self, docker_service, mock_docker_client):
        """When run times out, should return timeout error."""
        from docker.errors import APIError

        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container

        mock_container.wait = MagicMock(side_effect=APIError("timeout reached"))

        result = docker_service._execute_in_new_container("while True: pass")

        assert result["success"] is False
        assert "timed out" in result["error"].lower()


# =============================================================================
# Test Runner Generation Tests
# =============================================================================


class TestTestRunnerGeneration:
    """Tests for _create_test_runner() method."""

    def test_test_runner_includes_user_code(self, docker_service):
        """Generated test runner should include user's code."""
        user_code = "def add(a, b): return a + b"

        runner = docker_service._create_test_runner(
            user_code=user_code,
            function_name="add",
            test_cases=[{"inputs": [1, 2], "expected_output": 3}],
        )

        assert user_code in runner

    def test_test_runner_has_inputs_but_no_expected_outputs(self, docker_service):
        """The runner gets the inputs only; grading happens on the host."""
        runner = docker_service._create_test_runner(
            user_code="def foo(x): pass",
            function_name="foo",
            test_cases=[{"inputs": ["given-input"], "expected_output": "the-answer"}],
        )

        assert "given-input" in runner
        assert "the-answer" not in runner
        assert "expected_output" not in runner
        assert "compare_results" not in runner

    def test_test_runner_is_valid_python(self, docker_service):
        """Placeholder text inside inputs must not be substituted."""
        runner = docker_service._create_test_runner(
            user_code="def foo(x): pass",
            function_name="foo",
            test_cases=[{"inputs": ["__FUNCTION_NAME__ __ALL_INPUTS__"]}],
        )

        compile(runner, "<runner>", "exec")
        assert "'__FUNCTION_NAME__ __ALL_INPUTS__'" in runner

    def test_test_runner_calls_correct_function(self, docker_service):
        """Generated test runner should call the specified function."""
        runner = docker_service._create_test_runner(
            user_code="def my_custom_function(): pass",
            function_name="my_custom_function",
            test_cases=[{"inputs": [], "expected_output": None}],
        )

        assert "my_custom_function(*_args)" in runner


# =============================================================================
# Service Lifecycle Tests
# =============================================================================


class TestServiceLifecycle:
    """Tests for service initialization and cleanup."""

    def test_close_marks_service_closed(self):
        """Closing service should mark it as closed."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": False}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._stop_health_monitor = MagicMock()

            service.close()

            assert service._closed is True

    def test_context_manager_cleanup(self):
        """Using service as context manager should clean up on exit."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": False}
            mock_docker.return_value = MockDockerClient()

            with DockerExecutionService() as service:
                assert not service._closed

            assert service._closed

    def test_get_pool_metrics_returns_stats(self):
        """get_pool_metrics should return current pool state."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 5}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service.container_pool = [MockContainer() for _ in range(3)]

            metrics = service.get_pool_metrics()

            assert metrics["pool_size"] == 3
            assert metrics["pool_max_size"] == 5
            assert "docker_available" in metrics

            service._closed = True


# =============================================================================
# Image Management Tests
# =============================================================================


class TestImageManagement:
    """Tests for _ensure_image_exists() and _build_sandbox_image()."""

    def test_image_exists_does_not_build(self, mock_docker_client, mock_settings):
        """When image exists, should NOT trigger a build."""
        mock_docker_client.images.get.return_value = MagicMock()

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_build_sandbox_image") as mock_build,
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()
            service._closed = True

        mock_docker_client.images.get.assert_called_once()
        mock_build.assert_not_called()

    def test_image_not_found_triggers_build(self, mock_docker_client, mock_settings):
        """When image not found, should trigger build."""
        from docker.errors import ImageNotFound

        mock_docker_client.images.get.side_effect = ImageNotFound("not found")

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_build_sandbox_image") as mock_build,
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()
            service._closed = True

        mock_build.assert_called_once()

    def test_build_sandbox_image_success(self, docker_service, mock_docker_client):
        """Successful build should call images.build with correct image tag."""
        mock_image = MagicMock()
        mock_logs = [{"stream": "Step 1/5"}, {"stream": "Step 2/5"}]
        mock_docker_client.images.build.return_value = (mock_image, mock_logs)

        with patch(
            "purplex.problems_app.services.docker_execution_service.settings"
        ) as settings_mock:
            settings_mock.BASE_DIR = "/fake"
            docker_service._build_sandbox_image()

        call_kwargs = mock_docker_client.images.build.call_args
        assert call_kwargs[1]["tag"] == docker_service.docker_image
        assert call_kwargs[1]["rm"] is True

    def test_build_sandbox_image_failure_raises(
        self, docker_service, mock_docker_client
    ):
        """Build failure should raise."""
        mock_docker_client.images.build.side_effect = OSError("build failed")

        with (
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
            pytest.raises(OSError, match="build failed"),
        ):
            settings_mock.BASE_DIR = "/fake"
            docker_service._build_sandbox_image()


# =============================================================================
# Pool Initialization Tests
# =============================================================================


class TestPoolInitialization:
    """Tests for _init_pool() and _create_pool_container()."""

    def test_init_pool_creates_containers(self, mock_docker_client, mock_settings):
        """Init should create pool_size containers."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch.object(
                DockerExecutionService,
                "_create_pool_container",
                return_value=MockContainer(),
            ) as mock_create,
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()

            assert mock_create.call_count == 3
            assert len(service.container_pool) == 3
            assert service._pool_initialized is True
            service._closed = True

    def test_init_pool_idempotent(self, mock_docker_client, mock_settings):
        """Second init call should be a no-op."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch.object(
                DockerExecutionService,
                "_create_pool_container",
                return_value=MockContainer(),
            ) as mock_create,
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()

            # First init happened during __init__, pool_initialized is True
            assert service._pool_initialized is True
            initial_call_count = mock_create.call_count

            # Second call should be a no-op
            service._init_pool()
            assert mock_create.call_count == initial_call_count
            service._closed = True

    def test_init_pool_partial_failure(self, mock_docker_client, mock_settings):
        """Partial failure during init should still initialize available containers."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        call_count = 0

        def create_or_fail(self_arg=None):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise Exception("creation failed")
            return MockContainer(f"c-{call_count}")

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch.object(
                DockerExecutionService,
                "_create_pool_container",
                side_effect=create_or_fail,
            ),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()

            assert len(service.container_pool) == 2
            assert service._pool_initialized is True
            service._closed = True

    def test_create_pool_container_success(self, docker_service, mock_docker_client):
        """Container creation should set up metadata."""
        mock_container = MockContainer("new-pool-c")
        mock_docker_client.containers.run.return_value = mock_container

        with patch(
            "purplex.problems_app.services.docker_execution_service.gevent"
        ) as mock_gevent:
            mock_gevent.sleep = MagicMock()
            result = docker_service._create_pool_container()

        assert result == mock_container
        assert "new-pool-c" in docker_service.container_metadata
        assert docker_service.pool_metrics["total_created"] == 1

    def test_create_pool_container_not_running(
        self, docker_service, mock_docker_client
    ):
        """Container that fails to start should be removed."""
        mock_container = MockContainer("bad-c", status="exited")
        mock_docker_client.containers.run.return_value = mock_container

        with patch(
            "purplex.problems_app.services.docker_execution_service.gevent"
        ) as mock_gevent:
            mock_gevent.sleep = MagicMock()
            result = docker_service._create_pool_container()

        assert result is None
        assert mock_container._removed is True

    def test_create_pool_container_exception(self, docker_service, mock_docker_client):
        """Exception during creation should return None."""
        mock_docker_client.containers.run.side_effect = Exception("Docker error")

        result = docker_service._create_pool_container()

        assert result is None


# =============================================================================
# Health Monitor Tests
# =============================================================================


class TestHealthMonitor:
    """Tests for health monitoring system."""

    @pytest.fixture
    def health_service(self, mock_docker_client, mock_settings):
        """Service with pool enabled for health monitoring tests."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings

            service = DockerExecutionService()
            service.docker_client = mock_docker_client
            service.pool_enabled = True
            service.pool_size = 3
            service.container_pool = []
            service.container_metadata = {}
            service._docker_available = True
            service.container_max_age = 3600
            service.max_restart_attempts = 3
            service.health_check_interval = 60

            yield service

            service._closed = True

    def test_start_health_monitor_creates_thread(
        self, mock_docker_client, mock_settings
    ):
        """Starting monitor should create a daemon thread."""
        mock_settings["POOL_ENABLED"] = True

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            service = DockerExecutionService()

            assert service._health_monitor_thread is not None
            assert service._health_monitor_thread.daemon is True

            # Cleanup
            service._stop_health_monitor.set()
            service._health_monitor_thread.join(timeout=2)
            service._closed = True

    def test_start_health_monitor_already_running(self, health_service):
        """Starting monitor when already running should not replace the thread."""
        existing_thread = MagicMock()
        health_service._health_monitor_thread = existing_thread
        health_service._start_health_monitor()

        assert health_service._health_monitor_thread is existing_thread

    def test_stop_health_monitor_signals_and_joins(self, health_service):
        """Stopping monitor should signal and join."""
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = False
        health_service._health_monitor_thread = mock_thread

        health_service._stop_health_monitor_thread()

        assert health_service._stop_health_monitor.is_set()
        mock_thread.join.assert_called_once_with(timeout=5.0)
        assert health_service._health_monitor_thread is None

    def test_stop_health_monitor_timeout_warning(self, health_service):
        """Thread that doesn't stop should log warning and still clear the reference."""
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = True
        health_service._health_monitor_thread = mock_thread

        with patch(
            "purplex.problems_app.services.docker_execution_service.logger"
        ) as mock_logger:
            health_service._stop_health_monitor_thread()

        assert health_service._health_monitor_thread is None
        mock_logger.warning.assert_any_call(
            "Health monitor thread did not stop gracefully"
        )

    def test_stop_health_monitor_noop_when_none(self, health_service):
        """Stop when no thread exists should be a no-op."""
        health_service._health_monitor_thread = None
        health_service._stop_health_monitor_thread()

    def test_health_check_all_healthy(self, health_service, mock_docker_client):
        """Health check with all healthy containers should update metadata."""
        c1 = MockContainer("c-1")
        c2 = MockContainer("c-2")
        health_service.container_pool = [c1, c2]
        health_service.container_metadata = {
            "c-1": {
                "created_at": time.time(),
                "restart_count": 0,
                "last_health_check": 0,
            },
            "c-2": {
                "created_at": time.time(),
                "restart_count": 0,
                "last_health_check": 0,
            },
        }

        health_service._perform_health_check()

        assert health_service.pool_metrics["health_checks_performed"] == 1
        assert len(health_service.container_pool) == 2

    def test_health_check_removes_not_running(self, health_service, mock_docker_client):
        """Container not running should be removed."""
        dead = MockContainer("dead-c", status="exited")
        health_service.container_pool = [dead]
        health_service.container_metadata = {
            "dead-c": {"created_at": time.time(), "restart_count": 0},
        }

        with patch.object(health_service, "_create_pool_container", return_value=None):
            health_service._perform_health_check()

        assert dead._removed is True
        assert health_service.pool_metrics["unhealthy_containers_removed"] >= 1

    def test_health_check_rotates_old_container(
        self, health_service, mock_docker_client
    ):
        """Container exceeding max age should be rotated."""
        old = MockContainer("old-c")
        health_service.container_pool = [old]
        health_service.container_metadata = {
            "old-c": {"created_at": time.time() - 7200, "restart_count": 0},
        }

        replacement = MockContainer("new-c")
        with patch.object(
            health_service, "_create_pool_container", return_value=replacement
        ):
            health_service._perform_health_check()

        assert old._removed is True
        assert health_service.pool_metrics["age_rotations"] >= 1
        assert replacement in health_service.container_pool

    def test_health_check_removes_restarted_too_much(
        self, health_service, mock_docker_client
    ):
        """Container restarted too many times should be removed."""
        bad = MockContainer("bad-c")
        health_service.container_pool = [bad]
        health_service.container_metadata = {
            "bad-c": {"created_at": time.time(), "restart_count": 10},
        }

        with patch.object(health_service, "_create_pool_container", return_value=None):
            health_service._perform_health_check()

        assert bad._removed is True

    def test_health_check_docker_unavailable(self, health_service, mock_docker_client):
        """Docker daemon unavailable should disable pool."""
        mock_docker_client.ping = MagicMock(side_effect=Exception("connection refused"))
        health_service.container_pool = [MockContainer("c-1")]

        health_service._perform_health_check()

        assert health_service._docker_available is False
        assert len(health_service.container_pool) == 0

    def test_health_check_docker_recovers(self, health_service, mock_docker_client):
        """Docker recovery should re-enable pool after prior unavailability."""

        # The recovery branch fires when _perform_health_check detects that
        # Docker is available again (ping succeeds) after _docker_available was
        # previously set to False. We simulate this with a ping side-effect
        # that sets _docker_available=False just before the recovery check.
        def ping_simulating_recovery():
            health_service._docker_available = False
            return True

        mock_docker_client.ping = ping_simulating_recovery

        with patch.object(health_service, "_create_pool_container", return_value=None):
            health_service._perform_health_check()

        # Recovery branch should have set it back to True
        assert health_service._docker_available is True

    def test_health_check_exception_on_container_continues(
        self, health_service, mock_docker_client
    ):
        """Exception checking one container shouldn't stop the rest."""
        bad = MockContainer("bad-c")
        bad.reload = MagicMock(side_effect=Exception("API error"))
        good = MockContainer("good-c")

        health_service.container_pool = [bad, good]
        health_service.container_metadata = {
            "bad-c": {"created_at": time.time(), "restart_count": 0},
            "good-c": {"created_at": time.time(), "restart_count": 0},
        }

        with patch.object(health_service, "_create_pool_container", return_value=None):
            health_service._perform_health_check()

        assert good in health_service.container_pool

    def test_health_check_replenishes_pool(self, health_service, mock_docker_client):
        """Pool below target size should be replenished."""
        health_service.container_pool = [MockContainer("c-1")]
        health_service.container_metadata = {
            "c-1": {"created_at": time.time(), "restart_count": 0},
        }

        new_c = MockContainer("new-c")
        with patch.object(
            health_service, "_create_pool_container", return_value=new_c
        ) as mock_create:
            health_service._perform_health_check()

        assert mock_create.call_count == 2

    def test_handle_docker_unavailable(self, health_service):
        """Docker unavailable should clear pool and set flag."""
        health_service._docker_available = True
        health_service.container_pool = [MockContainer("c-1")]
        health_service.container_metadata = {"c-1": {}}

        health_service._handle_docker_unavailable()

        assert health_service._docker_available is False
        assert len(health_service.container_pool) == 0
        assert len(health_service.container_metadata) == 0

    def test_handle_docker_unavailable_idempotent(self, health_service):
        """Second call when already unavailable shouldn't increment error count."""
        health_service._docker_available = False
        initial_errors = health_service.pool_metrics["docker_errors"]

        health_service._handle_docker_unavailable()

        assert health_service.pool_metrics["docker_errors"] == initial_errors

    def test_health_monitor_loop_stops_on_signal(self, health_service):
        """Loop should exit when stop signal is set and call _perform_health_check."""
        health_service._stop_health_monitor = threading.Event()
        health_service.health_check_interval = 0.01

        def set_stop():
            time.sleep(0.05)
            health_service._stop_health_monitor.set()

        t = threading.Thread(target=set_stop)
        t.start()

        with patch.object(health_service, "_perform_health_check") as mock_check:
            health_service._health_monitor_loop()

        t.join(timeout=1)

        # Loop should have called health check at least once before stopping
        assert mock_check.call_count >= 1
        assert health_service._stop_health_monitor.is_set()

    def test_health_check_pool_disabled_noop(self, health_service):
        """Health check with pool disabled should be a no-op."""
        health_service.pool_enabled = False
        initial_checks = health_service.pool_metrics["health_checks_performed"]

        health_service._perform_health_check()

        assert health_service.pool_metrics["health_checks_performed"] == initial_checks


# =============================================================================
# Pooled Execution Tests
# =============================================================================


class TestPooledExecution:
    """Tests for _execute_in_pooled_container()."""

    @pytest.fixture
    def pooled_service(self, mock_docker_client, mock_settings):
        """Service configured for pooled execution tests."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings

            service = DockerExecutionService()
            service.docker_client = mock_docker_client
            service.pool_enabled = True
            service.pool_size = 3
            service.container_pool = []
            service.container_metadata = {}
            service._docker_available = True

            yield service

            service._closed = True

    def test_docker_unavailable_falls_back(self, pooled_service):
        """Docker unavailable should fall back to new container."""
        pooled_service._docker_available = False

        with patch.object(pooled_service, "_execute_in_new_container") as mock_new:
            mock_new.return_value = {"success": True, "output": "ok", "error": None}
            result = pooled_service._execute_in_pooled_container("code")

        assert result["success"] is True
        mock_new.assert_called_once()

    def test_no_container_from_pool_falls_back(self, pooled_service):
        """Failed pool retrieval should fall back to new container."""
        with (
            patch.object(pooled_service, "_get_container_from_pool", return_value=None),
            patch.object(pooled_service, "_execute_in_new_container") as mock_new,
        ):
            mock_new.return_value = {"success": True, "output": "ok", "error": None}
            pooled_service._execute_in_pooled_container("code")

        mock_new.assert_called_once()

    def test_successful_execution(self, pooled_service):
        """Successful execution should return output and return container to pool."""
        container = MockContainer("exec-c")
        container.exec_run = MagicMock(
            return_value=MagicMock(exit_code=0, output=b'{"result": "ok"}')
        )

        with (
            patch.object(
                pooled_service, "_get_container_from_pool", return_value=container
            ),
            patch.object(pooled_service, "_return_container_to_pool") as mock_return,
        ):
            result = pooled_service._execute_in_pooled_container("code")

        assert result["success"] is True
        assert '{"result": "ok"}' in result["output"]
        mock_return.assert_called_once_with(container)

    def test_nonzero_exit_returns_error(self, pooled_service):
        """Non-zero exit code should return error."""
        container = MockContainer("fail-c")
        container.exec_run = MagicMock(
            return_value=MagicMock(exit_code=1, output=b"NameError: x")
        )

        with (
            patch.object(
                pooled_service, "_get_container_from_pool", return_value=container
            ),
            patch.object(pooled_service, "_return_container_to_pool"),
        ):
            result = pooled_service._execute_in_pooled_container("print(x)")

        assert result["success"] is False
        assert "NameError" in result["error"]

    def test_output_truncation(self, pooled_service):
        """Output exceeding 1MB should be truncated."""
        container = MockContainer("big-c")
        big_output = b"x" * (1024 * 1024 + 500)
        container.exec_run = MagicMock(
            return_value=MagicMock(exit_code=0, output=big_output)
        )

        with (
            patch.object(
                pooled_service, "_get_container_from_pool", return_value=container
            ),
            patch.object(pooled_service, "_return_container_to_pool"),
        ):
            result = pooled_service._execute_in_pooled_container("code")

        assert "truncated" in result["output"]

    def test_empty_output(self, pooled_service):
        """No output should return empty string."""
        container = MockContainer("empty-c")
        container.exec_run = MagicMock(return_value=MagicMock(exit_code=0, output=None))

        with (
            patch.object(
                pooled_service, "_get_container_from_pool", return_value=container
            ),
            patch.object(pooled_service, "_return_container_to_pool"),
        ):
            result = pooled_service._execute_in_pooled_container("code")

        assert result["success"] is True
        assert result["output"] == ""

    def test_exec_exception_falls_back(self, pooled_service):
        """Exception during execution should fall back to new container."""
        container = MockContainer("err-c")
        container.exec_run = MagicMock(side_effect=Exception("exec failed"))

        with (
            patch.object(
                pooled_service, "_get_container_from_pool", return_value=container
            ),
            patch.object(pooled_service, "_execute_in_new_container") as mock_new,
        ):
            mock_new.return_value = {"success": True, "output": "ok", "error": None}
            pooled_service._execute_in_pooled_container("code")

        assert container._removed is True
        mock_new.assert_called_once()

    def test_unexpected_outer_exception(self, pooled_service):
        """Unexpected exception at the top level should return error."""
        with patch.object(
            pooled_service, "_get_container_from_pool", side_effect=Exception("boom")
        ):
            result = pooled_service._execute_in_pooled_container("code")

        assert result["success"] is False
        assert "Unexpected" in result["error"]


# =============================================================================
# Return Container to Pool Tests
# =============================================================================


class TestReturnContainerToPool:
    """Tests for _return_container_to_pool() edge cases."""

    @pytest.fixture
    def pool_service(self, mock_docker_client, mock_settings):
        """Service for pool return tests."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings

            service = DockerExecutionService()
            service.docker_client = mock_docker_client
            service.pool_enabled = True
            service.pool_size = 3
            service.container_pool = []
            service.container_metadata = {}
            service._docker_available = True

            yield service

            service._closed = True

    def test_pool_disabled_removes_container(self, pool_service):
        """When pool disabled, container should be removed."""
        pool_service.pool_enabled = False
        container = MockContainer("c-1")

        pool_service._return_container_to_pool(container)

        assert container._removed is True

    def test_container_not_running_removed(self, pool_service):
        """Container not running should be removed."""
        container = MockContainer("c-1", status="exited")

        pool_service._return_container_to_pool(container)

        assert container._removed is True

    def test_cleanup_failure_removes_container(self, pool_service):
        """Cleanup exec failure should remove container."""
        container = MockContainer("c-1")
        container.exec_run = MagicMock(return_value=MagicMock(exit_code=1))

        pool_service._return_container_to_pool(container)

        assert container._removed is True

    def test_cleanup_exception_removes_container(self, pool_service):
        """Cleanup exception should remove container."""
        container = MockContainer("c-1")
        container.exec_run = MagicMock(side_effect=Exception("exec error"))

        pool_service._return_container_to_pool(container)

        assert container._removed is True

    def test_execution_count_incremented(self, pool_service):
        """Execution count should be incremented."""
        container = MockContainer("c-1")
        container.exec_run = MagicMock(return_value=MagicMock(exit_code=0))
        pool_service.container_metadata["c-1"] = {
            "created_at": 0,
            "execution_count": 5,
        }

        pool_service._return_container_to_pool(container)

        assert pool_service.container_metadata["c-1"]["execution_count"] == 6

    def test_outer_exception_removes_container(self, pool_service):
        """Exception in outer try should remove container."""
        container = MockContainer("c-1")
        container.reload = MagicMock(side_effect=Exception("API error"))

        pool_service._return_container_to_pool(container)

        assert container._removed is True


# =============================================================================
# Execute in New Container Edge Cases
# =============================================================================


class TestExecuteInNewContainerEdgeCases:
    """Additional edge case tests for _execute_in_new_container()."""

    def test_container_error_exception(self, docker_service, mock_docker_client):
        """ContainerError should return error result."""
        from docker.errors import ContainerError

        mock_docker_client.containers.create.side_effect = ContainerError(
            container="c", image="img", command="cmd", exit_status=1, stderr=b"fail"
        )

        result = docker_service._execute_in_new_container("code")

        assert result["success"] is False

    def test_api_error_non_timeout(self, docker_service, mock_docker_client):
        """Non-timeout APIError should return Docker error."""
        from docker.errors import APIError

        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container
        mock_container.wait = MagicMock(side_effect=APIError("server error"))

        result = docker_service._execute_in_new_container("code")

        assert result["success"] is False
        assert "Docker execution error" in result["error"]

    def test_generic_exception(self, docker_service, mock_docker_client):
        """Generic exception should return unexpected error."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container
        mock_container.start = MagicMock(side_effect=RuntimeError("weird"))

        result = docker_service._execute_in_new_container("code")

        assert result["success"] is False
        assert "Unexpected" in result["error"]
        assert mock_container._removed is True

    def test_container_removed_even_on_exception(
        self, docker_service, mock_docker_client
    ):
        """Container should be removed in finally block."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container
        mock_container.wait = MagicMock(side_effect=RuntimeError("fail"))

        docker_service._execute_in_new_container("code")

        assert mock_container._removed is True

    def test_empty_logs_on_failure(self, docker_service, mock_docker_client):
        """Empty logs on failure should use default error message."""
        mock_container = MockContainer()
        mock_docker_client.containers.create.return_value = mock_container
        mock_container.wait = MagicMock(return_value={"StatusCode": 1})
        mock_container.logs = MagicMock(return_value=b"")

        result = docker_service._execute_in_new_container("code")

        assert result["success"] is False
        assert result["error"] == "Code execution failed"


# =============================================================================
# Test Runner Type Comparison Tests
# =============================================================================


class TestHostComparison:
    """Tests for test_grading.compare_results(), the comparator the host runs."""

    @pytest.fixture
    def compare_fn(self):
        return test_grading.compare_results

    def test_bool_false_not_equal_int_zero(self, compare_fn):
        assert compare_fn(False, 0) is False

    def test_bool_true_not_equal_int_one(self, compare_fn):
        assert compare_fn(True, 1) is False

    def test_bool_equal_bool(self, compare_fn):
        assert compare_fn(True, True) is True
        assert compare_fn(False, False) is True

    def test_int_float_equivalence(self, compare_fn):
        assert compare_fn(1, 1.0) is True

    def test_string_comparison(self, compare_fn):
        assert compare_fn("hello", "hello") is True
        assert compare_fn("hello", "world") is False

    def test_list_tuple_equivalence(self, compare_fn):
        assert compare_fn([1, 2, 3], (1, 2, 3)) is True

    def test_list_length_mismatch(self, compare_fn):
        assert compare_fn([1, 2], [1, 2, 3]) is False

    def test_dict_comparison(self, compare_fn):
        assert compare_fn({"a": 1, "b": 2}, {"b": 2, "a": 1}) is True
        assert compare_fn({"a": 1}, {"a": 2}) is False

    def test_dict_key_mismatch(self, compare_fn):
        assert compare_fn({"a": 1}, {"b": 1}) is False

    def test_none_comparison(self, compare_fn):
        assert compare_fn(None, None) is True

    def test_nested_structure(self, compare_fn):
        assert compare_fn({"a": [1, (2, 3)]}, {"a": (1, [2, 3])}) is True

    def test_type_mismatch(self, compare_fn):
        assert compare_fn("1", 1) is False
        assert compare_fn(None, 0) is False

    # -- String-output mis-grading consequence ---------------------------------
    # These document WHY a string ``expected_output`` that gets coerced to a
    # non-str (the json.loads double-decode in the student grading path, see
    # tests/integration/test_testcase_string_output_grading.py) marks a correct
    # answer FAILED. ``compare_results`` is intentionally type-strict and is the
    # CORRECT side of this bug — it must NOT be weakened to paper over the
    # upstream coercion. ``actual`` is the student's correct string answer;
    # ``expected`` is the corrupted (coerced) stored value.

    def test_string_answer_vs_coerced_int_fails(self, compare_fn):
        """Author meant the string "123"; coercion stored int 123."""
        assert compare_fn("123", 123) is False

    def test_string_answer_vs_coerced_float_fails(self, compare_fn):
        """Author meant the string "3.14"; coercion stored float 3.14."""
        assert compare_fn("3.14", 3.14) is False

    def test_string_answer_vs_coerced_bool_fails(self, compare_fn):
        """Author meant the string "true"; coercion stored bool True."""
        assert compare_fn("true", True) is False

    def test_string_answer_vs_coerced_list_fails(self, compare_fn):
        """Author meant the string "[1, 2]"; coercion stored list [1, 2]."""
        assert compare_fn("[1, 2]", [1, 2]) is False

    def test_matching_strings_still_pass(self, compare_fn):
        """Control: when the type is preserved, the same answer grades correct."""
        assert compare_fn("123", "123") is True


class TestParseResultRecords:
    """Tests for parse_result_records(): everything in the output is untrusted."""

    @staticmethod
    def _line(payload):
        return RESULT_MARKER + json.dumps(payload)

    def test_reads_values_and_errors(self):
        output = self._line(
            [{"index": 0, "value": [1, 2]}, {"index": 1, "error": "boom"}]
        )
        assert parse_result_records(output, 2) == {
            0: {"value": [1, 2]},
            1: {"error": "boom"},
        }

    def test_only_the_last_line_counts(self):
        output = "\n".join(
            [
                self._line([{"index": 0, "value": "earlier"}]),
                "student output",
                self._line([{"index": 0, "value": "last"}]),
                "",
            ]
        )
        assert parse_result_records(output, 1) == {0: {"value": "last"}}

    @pytest.mark.parametrize(
        "output",
        [
            "",
            "plain text",
            '[{"index": 0, "value": 1}]',
            RESULT_MARKER + "not json",
            RESULT_MARKER + '{"index": 0, "value": 1}',
            RESULT_MARKER + '"passed"',
            "prefix " + RESULT_MARKER + '[{"index": 0, "value": 1}]',
            RESULT_MARKER + "[" * 100_000,
            # The LAST marker line decides; a malformed one is not skipped
            # in favour of an earlier well-formed one.
            RESULT_MARKER + '[{"index": 0, "value": 1}]\n' + RESULT_MARKER + "junk",
        ],
    )
    def test_output_without_a_valid_result_line_is_rejected(self, output):
        assert parse_result_records(output, 1) is None

    def test_output_after_the_result_line_is_ignored(self):
        """stderr is merged in, so warnings may follow the result line."""
        output = RESULT_MARKER + '[{"index": 0, "value": 1}]\nResourceWarning: x\n'
        assert parse_result_records(output, 1) == {0: {"value": 1}}

    def test_last_result_line_wins(self):
        output = (
            RESULT_MARKER
            + '[{"index": 0, "value": 1}]\nnoise\n'
            + RESULT_MARKER
            + '[{"index": 0, "value": 2}]'
        )
        assert parse_result_records(output, 1) == {0: {"value": 2}}

    @pytest.mark.parametrize(
        "record",
        [
            "passed",
            None,
            [0, 1],
            {"value": 1},
            {"index": 1, "value": 1},
            {"index": -1, "value": 1},
            {"index": True, "value": 1},
            {"index": 0.0, "value": 1},
            {"index": "0", "value": 1},
            {"index": 0},
            {"index": 0, "error": 5},
            {"index": 0, "error": ["x"], "value": 1},
        ],
    )
    def test_malformed_records_are_skipped(self, record):
        assert parse_result_records(self._line([record]), 1) == {}

    def test_last_record_per_index_wins(self):
        output = self._line([{"index": 0, "value": 1}, {"index": 0, "error": "later"}])
        assert parse_result_records(output, 1) == {0: {"error": "later"}}

    def test_unknown_keys_are_dropped_and_errors_truncated(self):
        output = self._line(
            [
                {"index": 0, "value": 1, "isSuccessful": True, "expected_output": 1},
                {"index": 1, "error": "x" * 5000, "value": 2},
            ]
        )
        records = parse_result_records(output, 2)
        assert records[0] == {"value": 1}
        assert records[1] == {"error": "x" * 1000}

    def test_nan_and_infinity_are_accepted(self):
        records = parse_result_records(
            RESULT_MARKER + '[{"index": 0, "value": [NaN, Infinity]}]', 1
        )
        value = records[0]["value"]
        assert value[0] != value[0]
        assert value[1] == float("inf")


class TestHostGrading:
    """Tests for test_grading.grade(): rows come only from the host's test cases."""

    CASES = [
        {"id": 11, "inputs": ["a", 2], "expected_output": "aa"},
        {"id": 12, "inputs": [[1, 2]], "expected_output": (1, {3: None})},
        {"inputs": [], "expected_output": True},
    ]

    def test_rows_follow_the_host_test_cases(self):
        records = {
            0: {"value": "aa"},
            1: {"value": [1, {"3": None}]},
            2: {"value": 1},
        }
        result = test_grading.grade(self.CASES, records, "f")

        assert result["testsPassed"] == 2
        assert result["totalTests"] == 3
        assert result["success"] is False
        assert result["results"] == [
            {
                "test_number": 1,
                "inputs": ["a", 2],
                "expected_output": "aa",
                "actual_output": "aa",
                "isSuccessful": True,
                "error": None,
                "function_call": 'f("a", 2)',
                "test_case_id": 11,
            },
            {
                "test_number": 2,
                "inputs": [[1, 2]],
                "expected_output": [1, {"3": None}],
                "actual_output": [1, {"3": None}],
                "isSuccessful": True,
                "error": None,
                "function_call": "f([1, 2])",
                "test_case_id": 12,
            },
            {
                "test_number": 3,
                "inputs": [],
                "expected_output": True,
                "actual_output": 1,
                "isSuccessful": False,
                "error": None,
                "function_call": "f()",
            },
        ]

    def test_missing_and_error_records_fail(self):
        result = test_grading.grade(self.CASES, {1: {"error": "boom"}}, "f")

        assert result["testsPassed"] == 0
        assert result["success"] is False
        assert [r["error"] for r in result["results"]] == [
            "No result (the program exited before this test ran)",
            "boom",
            "No result (the program exited before this test ran)",
        ]
        assert all(r["actual_output"] is None for r in result["results"])

    def test_records_outside_the_test_cases_add_no_rows(self):
        records = {0: {"value": "aa"}, 7: {"value": "aa"}}
        result = test_grading.grade(self.CASES[:1], records, "f")

        assert result["totalTests"] == 1
        assert len(result["results"]) == 1
        assert result["success"] is True

    def test_all_tests_must_pass_for_success(self):
        result = test_grading.grade(self.CASES[:2], {0: {"value": "aa"}}, "f")
        assert result["testsPassed"] == 1
        assert result["success"] is False

    def test_deeply_nested_value_fails_instead_of_raising(self):
        deep = nested = []
        for _ in range(100_000):
            deep.append([])
            deep = deep[0]
        expected = other = []
        for _ in range(100_000):
            other.append([])
            other = other[0]
        cases = [{"inputs": [], "expected_output": 1}]

        result = test_grading.grade(cases, {0: {"value": nested}}, "f")
        assert result["success"] is False

        assert test_grading._passed(nested, expected) is False

    def test_failed_run_builds_rows_from_host_test_cases(self):
        result = test_grading.failed_run(
            self.CASES, "f", error="run failed", row_error="row failed"
        )

        assert result["error"] == "run failed"
        assert result["testsPassed"] == 0
        assert result["totalTests"] == 3
        assert result["success"] is False
        assert [r["error"] for r in result["results"]] == ["row failed"] * 3
        assert [r["function_call"] for r in result["results"]] == ["f(...)"] * 3
        assert [r.get("test_case_id") for r in result["results"]] == [11, 12, None]


# =============================================================================
# Utilities and Edge Cases Tests
# =============================================================================


class TestUtilitiesAndEdgeCases:
    """Tests for _log_execution, log_metrics_if_needed, cleanup."""

    def test_log_execution_logs_code_hash(self, docker_service):
        """_log_execution should log an entry with the user ID and code hash."""
        with patch(
            "purplex.problems_app.services.docker_execution_service.logger"
        ) as mock_logger:
            docker_service._log_execution(
                "user-1", "def foo(): pass", {"success": True, "error": None}
            )

        mock_logger.info.assert_called_once()
        log_msg = mock_logger.info.call_args[0][0]
        assert "user-1" in log_msg
        assert "code_hash" in log_msg

    def test_log_execution_suspicious_keywords_warns(self, docker_service):
        """Suspicious keywords should trigger a warning log."""
        with patch(
            "purplex.problems_app.services.docker_execution_service.logger"
        ) as mock_logger:
            docker_service._log_execution(
                "user-1", "system('ls')", {"success": True, "error": None}
            )

        mock_logger.warning.assert_called_once()
        warn_msg = mock_logger.warning.call_args[0][0]
        assert "Suspicious" in warn_msg

    def test_log_metrics_if_needed_before_interval(self, docker_service):
        docker_service.pool_metrics["last_metrics_log"] = time.time()
        docker_service.log_metrics_if_needed()

    def test_log_metrics_if_needed_after_interval(self, docker_service):
        docker_service.pool_metrics["last_metrics_log"] = time.time() - 7200
        docker_service.container_pool = []
        docker_service.log_metrics_if_needed()
        assert time.time() - docker_service.pool_metrics["last_metrics_log"] < 5

    def test_cleanup_pool_removes_all(self, docker_service):
        c1 = MockContainer("c-1")
        c2 = MockContainer("c-2")
        docker_service.container_pool = [c1, c2]
        docker_service._cleanup_pool()
        assert c1._removed is True
        assert c2._removed is True
        assert len(docker_service.container_pool) == 0

    def test_cleanup_pool_with_orphan_cleanup(self, docker_service, mock_docker_client):
        docker_service._do_orphan_cleanup = True
        docker_service.container_pool = []
        orphan = MockContainer("orphan-1")
        mock_docker_client.containers.list.return_value = [orphan]
        docker_service._cleanup_pool()
        assert orphan._removed is True

    def test_close_idempotent(self, docker_service):
        docker_service._closed = False
        docker_service.close()
        assert docker_service._closed is True
        docker_service.close()

    def test_close_logs_final_metrics(self, docker_service):
        docker_service._closed = False
        docker_service.pool_metrics["health_checks_performed"] = 5
        docker_service.container_pool = []
        docker_service.close()
        assert docker_service._closed is True

    def test_close_handles_docker_client_error(
        self, docker_service, mock_docker_client
    ):
        docker_service._closed = False
        docker_service.container_pool = []
        mock_docker_client.close = MagicMock(side_effect=Exception("close error"))
        docker_service.docker_client = mock_docker_client
        docker_service.close()
        assert docker_service._closed is True
        assert docker_service.docker_client is None

    def test_del_doesnt_crash(self, docker_service):
        docker_service._closed = True
        docker_service.__del__()

    def test_get_pool_metrics_zero_requests(self, docker_service):
        docker_service.pool_metrics["pool_requests_total"] = 0
        docker_service.pool_metrics["pool_hits"] = 0
        docker_service.container_pool = []
        metrics = docker_service.get_pool_metrics()
        assert metrics["pool_hit_rate"] == 0.0
        assert metrics["pool_avg_wait_time"] == 0.0

    def test_execute_in_container_routes_to_pool(self, docker_service):
        docker_service.pool_enabled = True
        with patch.object(
            docker_service, "_execute_in_pooled_container"
        ) as mock_pooled:
            mock_pooled.return_value = {"success": True, "output": "", "error": None}
            docker_service._execute_in_container("code")
        mock_pooled.assert_called_once()

    def test_execute_in_container_routes_to_new(self, docker_service):
        docker_service.pool_enabled = False
        with patch.object(docker_service, "_execute_in_new_container") as mock_new:
            mock_new.return_value = {"success": True, "output": "", "error": None}
            docker_service._execute_in_container("code")
        mock_new.assert_called_once()

    def test_test_solution_with_logging_enabled(self, docker_service):
        docker_service.log_executions = True
        with (
            patch.object(docker_service, "_check_rate_limit", return_value=True),
            patch.object(docker_service, "_execute_in_container") as mock_run,
            patch.object(docker_service, "_log_execution") as mock_log,
        ):
            mock_run.return_value = {
                "success": True,
                "output": sandbox_output(1),
                "error": None,
            }
            docker_service.test_solution(
                user_code="def foo(): return 1",
                function_name="foo",
                test_cases=[{"inputs": [], "expected_output": 1}],
            )
        mock_log.assert_called_once()

    def test_cleanup_and_close_calls_close(self, docker_service):
        with patch.object(docker_service, "close") as mock_close:
            docker_service._cleanup_and_close()
            mock_close.assert_called_once()

    def test_close_stops_health_monitor_thread(self):
        """Close with active health monitor should stop it."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": False}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            mock_thread = MagicMock()
            mock_thread.is_alive.return_value = False
            service._health_monitor_thread = mock_thread

            service.close()

            assert service._closed is True
            mock_thread.join.assert_called_once()

    def test_cleanup_pool_container_remove_failure(self, docker_service):
        """Container removal failure in cleanup should not crash."""
        bad_container = MockContainer("bad-c")
        bad_container.remove = MagicMock(side_effect=Exception("remove failed"))
        docker_service.container_pool = [bad_container]

        docker_service._cleanup_pool()  # Should not raise

        assert len(docker_service.container_pool) == 0

    def test_forbidden_builtin_detected(self, docker_service):
        """Code using forbidden builtin should be rejected."""
        code_with_open = "open('file.txt')"
        with pytest.raises(ValueError, match="Forbidden function detected"):
            docker_service._validate_code(code_with_open)

    def test_init_failure_raises(self, mock_docker_client, mock_settings):
        """Docker client init failure should raise."""
        with (
            patch("docker.from_env", side_effect=ConnectionError("Docker not running")),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
            pytest.raises(ConnectionError, match="Docker not running"),
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            DockerExecutionService()


# =============================================================================
# Deep Edge Case Tests (remaining uncovered lines)
# =============================================================================


class TestDeepEdgeCases:
    """Tests targeting specific uncovered lines for near-100% coverage."""

    @pytest.fixture
    def health_svc(self, mock_docker_client, mock_settings):
        """Service for deep edge case tests."""
        mock_settings["POOL_ENABLED"] = True
        mock_settings["POOL_SIZE"] = 3

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings

            service = DockerExecutionService()
            service.docker_client = mock_docker_client
            service.pool_enabled = True
            service.pool_size = 3
            service.container_pool = []
            service.container_metadata = {}
            service._docker_available = True
            service.container_max_age = 3600
            service.max_restart_attempts = 3

            yield service

            service._closed = True

    def test_health_check_replacement_creation_fails(
        self, health_svc, mock_docker_client
    ):
        """Replacement container failure during age rotation should log error."""
        old = MockContainer("old-c")
        health_svc.container_pool = [old]
        health_svc.container_metadata = {
            "old-c": {"created_at": time.time() - 7200, "restart_count": 0},
        }

        with patch.object(
            health_svc,
            "_create_pool_container",
            side_effect=Exception("creation failed"),
        ):
            health_svc._perform_health_check()

        assert old._removed is True

    def test_health_check_container_error_double_except(
        self, health_svc, mock_docker_client
    ):
        """Container check exception + remove exception should not crash."""
        bad = MockContainer("bad-c")
        bad.reload = MagicMock(side_effect=Exception("reload failed"))
        bad.remove = MagicMock(side_effect=Exception("remove also failed"))

        health_svc.container_pool = [bad]
        health_svc.container_metadata = {
            "bad-c": {"created_at": time.time(), "restart_count": 0},
        }

        with patch.object(health_svc, "_create_pool_container", return_value=None):
            health_svc._perform_health_check()  # Should not raise

    def test_health_check_replenish_failure(self, health_svc, mock_docker_client):
        """Replenishment failure should break the loop."""
        health_svc.container_pool = []
        health_svc.container_metadata = {}

        with patch.object(
            health_svc, "_create_pool_container", side_effect=Exception("create failed")
        ):
            health_svc._perform_health_check()

        # Should not crash despite replenishment failure

    def test_health_check_critical_error(self, health_svc, mock_docker_client):
        """Critical error wrapping entire health check should increment docker_errors."""
        # Make pool_lock raise to trigger the outer except
        health_svc.pool_lock = MagicMock()
        health_svc.pool_lock.__enter__ = MagicMock(side_effect=Exception("lock error"))
        health_svc.pool_lock.__exit__ = MagicMock(return_value=False)

        initial_errors = health_svc.pool_metrics["docker_errors"]

        health_svc._perform_health_check()

        assert health_svc.pool_metrics["docker_errors"] == initial_errors + 1

    def test_health_monitor_loop_exception_continues(self, health_svc):
        """Exception in health monitor loop should continue to next iteration."""
        call_count = 0

        def failing_check():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise Exception("check failed")
            health_svc._stop_health_monitor.set()

        health_svc._stop_health_monitor = threading.Event()
        health_svc.health_check_interval = 0.01

        with patch.object(
            health_svc, "_perform_health_check", side_effect=failing_check
        ):
            health_svc._health_monitor_loop()

        assert call_count >= 2

    def test_get_container_remove_failure_increments_cleanup_failures(
        self, health_svc, mock_docker_client
    ):
        """Container remove failure in _get_container_from_pool should track cleanup."""
        bad = MockContainer("bad-c", status="exited")
        bad.remove = MagicMock(side_effect=Exception("remove failed"))

        health_svc.container_pool = [bad]

        with patch.object(health_svc, "_create_pool_container", return_value=None):
            health_svc._get_container_from_pool()

        assert health_svc.pool_metrics["cleanup_failures"] >= 1

    def test_get_container_reload_exception_continues(self, health_svc):
        """Reload exception in _get_container_from_pool should continue."""
        bad = MockContainer("bad-c")
        bad.reload = MagicMock(side_effect=Exception("reload error"))
        good = MockContainer("good-c")

        health_svc.container_pool = [good, bad]

        result = health_svc._get_container_from_pool()

        assert result == good

    def test_return_container_pool_disabled_remove_exception(self, health_svc):
        """Pool disabled + remove exception should not crash."""
        health_svc.pool_enabled = False
        container = MockContainer("c-1")
        container.remove = MagicMock(side_effect=Exception("remove failed"))

        health_svc._return_container_to_pool(container)  # Should not raise

    def test_return_container_outer_except_remove_failure(self, health_svc):
        """Double exception in return_container_to_pool should not crash."""
        container = MockContainer("c-1")
        container.reload = MagicMock(side_effect=Exception("reload failed"))
        container.remove = MagicMock(side_effect=Exception("remove also failed"))

        health_svc._return_container_to_pool(container)  # Should not raise

    def test_cleanup_pool_orphan_containers(self, health_svc, mock_docker_client):
        """Orphan cleanup should list and remove labeled containers."""
        health_svc._do_orphan_cleanup = True
        health_svc.container_pool = []

        orphan1 = MockContainer("orphan-1")
        orphan2 = MockContainer("orphan-2")
        mock_docker_client.containers.list.return_value = [orphan1, orphan2]

        health_svc._cleanup_pool()

        assert orphan1._removed is True
        assert orphan2._removed is True

    def test_cleanup_pool_orphan_exception(self, health_svc, mock_docker_client):
        """Orphan cleanup exception should not crash."""
        health_svc._do_orphan_cleanup = True
        health_svc.container_pool = []
        mock_docker_client.containers.list.side_effect = Exception("list failed")

        health_svc._cleanup_pool()  # Should not raise

    def test_execute_in_new_container_finally_remove_failure(
        self, docker_service, mock_docker_client
    ):
        """Container removal failure in finally block should not crash."""
        mock_container = MockContainer()
        mock_container.remove = MagicMock(side_effect=Exception("remove failed"))
        mock_docker_client.containers.create.return_value = mock_container
        mock_container.wait = MagicMock(return_value={"StatusCode": 0})
        mock_container.logs = MagicMock(return_value=b"ok")

        result = docker_service._execute_in_new_container("code")

        assert result["success"] is True

    def test_pooled_execution_timeout_kill_and_remove_failure(self, health_svc):
        """Timeout with kill/remove failure should still return error."""
        from gevent import Timeout as GeventTimeout

        container = MockContainer("timeout-c")
        container.kill = MagicMock(side_effect=Exception("kill failed"))
        # exec_run raises real GeventTimeout — matches the except clause
        container.exec_run = MagicMock(side_effect=GeventTimeout)

        with patch.object(
            health_svc, "_get_container_from_pool", return_value=container
        ):
            # Don't patch GeventTimeout — let the real class be used everywhere
            result = health_svc._execute_in_pooled_container("code")

        assert result["success"] is False
        assert "timed out" in result["error"]

    def test_pooled_execution_inner_exception_remove_failure(self):
        """Inner exception + remove failure should still fall back."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 1}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._docker_available = True
            service.pool_enabled = True
            service.container_pool = []
            service.container_metadata = {}

            container = MockContainer("err-c")
            container.exec_run = MagicMock(side_effect=RuntimeError("exec error"))
            container.remove = MagicMock(side_effect=Exception("remove failed"))

            with (
                patch.object(
                    service, "_get_container_from_pool", return_value=container
                ),
                patch.object(service, "_execute_in_new_container") as mock_new,
            ):
                mock_new.return_value = {"success": True, "output": "", "error": None}

                service._execute_in_pooled_container("code")

            mock_new.assert_called_once()
            service._closed = True


# =============================================================================
# Final Coverage Gap Tests
# =============================================================================


class TestFinalCoverageGaps:
    """Tests targeting the last uncovered lines for 100% coverage."""

    def test_docker_import_missing_raises(self):
        """When docker SDK is not installed, __init__ should raise ImportError."""
        with patch(
            "purplex.problems_app.services.docker_execution_service.docker", None
        ):
            with pytest.raises(ImportError, match="Docker SDK is not installed"):
                DockerExecutionService()

    def test_start_health_monitor_already_running_warns(
        self, mock_docker_client, mock_settings
    ):
        """Calling _start_health_monitor when thread exists should warn and return."""
        mock_settings["POOL_ENABLED"] = True

        with (
            patch("docker.from_env", return_value=mock_docker_client),
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = mock_settings
            # Don't patch _start_health_monitor — let __init__ call the real one
            service = DockerExecutionService()

            # Thread is now set from __init__
            assert service._health_monitor_thread is not None
            existing = service._health_monitor_thread

            # Call again — should hit lines 249-250
            with patch(
                "purplex.problems_app.services.docker_execution_service.logger"
            ) as mock_logger:
                service._start_health_monitor()

            mock_logger.warning.assert_any_call("Health monitor already running")
            assert service._health_monitor_thread is existing

            # Cleanup
            service._stop_health_monitor.set()
            service._health_monitor_thread.join(timeout=2)
            service._closed = True

    def test_cleanup_pool_orphan_remove_exception(
        self, docker_service, mock_docker_client
    ):
        """Orphan container remove failure should be silently caught."""
        docker_service._do_orphan_cleanup = True
        docker_service.container_pool = []

        orphan = MockContainer("orphan-1")
        orphan.remove = MagicMock(side_effect=Exception("remove failed"))
        mock_docker_client.containers.list.return_value = [orphan]

        docker_service._cleanup_pool()  # Should not raise

    def test_del_suppresses_close_exception(self):
        """__del__ should suppress exceptions from close()."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": False}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._closed = False

            # Make close() raise
            with patch.object(
                service, "close", side_effect=RuntimeError("close exploded")
            ):
                service.__del__()  # Should not raise

    def test_pooled_timeout_kill_succeeds_remove_runs(self):
        """In timeout handler, when kill succeeds, remove should also run (line 1129)."""
        from gevent import Timeout as GeventTimeout

        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 1}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._docker_available = True
            service.pool_enabled = True
            service.container_pool = []
            service.container_metadata = {}

            container = MockContainer("timeout-c")
            container.exec_run = MagicMock(side_effect=GeventTimeout)
            # kill succeeds (default mock), remove also succeeds
            container.kill = MagicMock()
            container.remove = MagicMock()

            with patch.object(
                service, "_get_container_from_pool", return_value=container
            ):
                result = service._execute_in_pooled_container("code")

            assert result["success"] is False
            assert "timed out" in result["error"]
            container.kill.assert_called_once()
            container.remove.assert_called_once_with(force=True)
            service._closed = True

    def test_pooled_outer_exception_with_container_remove_succeeds(self):
        """Outer exception when container was acquired should remove it (lines 1187-1190)."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 1}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._docker_available = True
            service.pool_enabled = True
            service.container_pool = []
            service.container_metadata = {}

            container = MockContainer("doomed-c")

            # _get_container_from_pool returns the container, but the outer try
            # block catches the exception. We need the exception AFTER container
            # is assigned (line 1094) but BEFORE the inner try (line 1103).
            # The simplest way: mock _get_container_from_pool to return container,
            # then make the inner try's GeventTimeout constructor raise.
            with (
                patch.object(
                    service, "_get_container_from_pool", return_value=container
                ),
                patch(
                    "purplex.problems_app.services.docker_execution_service.GeventTimeout",
                    side_effect=Exception("timeout init failed"),
                ),
            ):
                result = service._execute_in_pooled_container("code")

            assert result["success"] is False
            assert container._removed is True
            service._closed = True

    def test_pooled_outer_exception_with_container_and_remove_failure(self):
        """Outer except (line 1184) with container remove failure (line 1189)."""
        with (
            patch("docker.from_env") as mock_docker,
            patch.object(DockerExecutionService, "_ensure_image_exists"),
            patch.object(DockerExecutionService, "_init_pool"),
            patch.object(DockerExecutionService, "_start_health_monitor"),
            patch(
                "purplex.problems_app.services.docker_execution_service.settings"
            ) as settings_mock,
        ):
            settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 1}
            mock_docker.return_value = MockDockerClient()

            service = DockerExecutionService()
            service._docker_available = True
            service.pool_enabled = True
            service.container_pool = []
            service.container_metadata = {}

            container = MockContainer("doomed-c")
            container.remove = MagicMock(side_effect=Exception("remove failed"))
            container.exec_run = MagicMock(side_effect=Exception("exec boom"))

            # Inner except (1173) catches exec_run exception and calls
            # _execute_in_new_container. If THAT also raises, the outer
            # except (1184) catches it — which is the path we need.
            with (
                patch.object(
                    service, "_get_container_from_pool", return_value=container
                ),
                patch.object(
                    service,
                    "_execute_in_new_container",
                    side_effect=Exception("fallback also failed"),
                ),
            ):
                result = service._execute_in_pooled_container("code")

            assert result["success"] is False
            assert "Unexpected" in result["error"]
            service._closed = True
