"""Docker-based secure code execution service with container pooling."""

import ast
import atexit
import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
import uuid

# Gevent imports for greenlet-aware timeouts (prevents deadlocks with gevent workers)
import gevent
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from gevent import Timeout as GeventTimeout

try:
    # requests is a dependency of the Docker SDK; its exceptions are what
    # docker-py raises when a call outlives its HTTP timeout.
    import requests
    from docker.errors import APIError, ContainerError, ImageNotFound, NotFound

    import docker
except ImportError:
    docker = None

from . import test_grading

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pool container lifecycle scripts
#
# A pooled container is handed to the next student after each run, so nothing
# a run started may outlive it. Both scripts below run INSIDE the container as
# the sandbox user, i.e. with exactly the privileges of the code they clean up
# after. They are therefore written to fail closed, and the service does not
# take the cleanup script's word for it (see _reset_pool_container).
# ---------------------------------------------------------------------------

# Appears in PID 1's command line; the cleanup script refuses to run anywhere
# PID 1 does not carry it.
POOL_KEEPALIVE_MARKER = "purplex-pool-keepalive"

POOL_KEEPALIVE_SCRIPT = (
    f"# {POOL_KEEPALIVE_MARKER}"
    + """
import sys
import time
import signal

def signal_handler(sig, frame):
    sys.exit(0)

signal.signal(signal.SIGTERM, signal_handler)
signal.signal(signal.SIGINT, signal_handler)

# As PID 1 this process inherits every orphan in the container. Ignoring
# SIGCHLD makes the kernel reap them as they die. Without it, processes killed
# by the between-run reset would stay behind as zombies that can never be
# removed and that each hold one of the container's pid slots.
signal.signal(signal.SIGCHLD, signal.SIG_IGN)

# Every run in the container has this process's uid, and the reset cannot kill
# PID 1, so code injected into it (ptrace, /proc/1/mem) would outlive every
# reset. Clearing the dumpable flag makes the kernel refuse both to anything
# without CAP_SYS_PTRACE, whatever the host's Yama ptrace_scope is. Best
# effort: without ctypes the container still works, as it did before.
#
# Not covered: a run can still change attributes of PID 1 that any process of
# the same uid may set (nice value, CPU affinity, rlimits, oom_score_adj).
# They survive a reset but are not inherited by later runs: docker exec
# processes are started by the runtime, not forked from PID 1.
try:
    import ctypes
    PR_SET_DUMPABLE = 4
    ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
except Exception:
    pass

# Keep the container alive
while True:
    time.sleep(1)
"""
)

# Exit status 0 means: PID 1 is the keep-alive, no other process is left (in
# any state, zombies included), no System V IPC object exists and the writable
# directories are empty.
# Anything else means the container must be destroyed.
POOL_CLEANUP_SCRIPT = (
    f"KEEPALIVE_MARKER = {POOL_KEEPALIVE_MARKER.encode()!r}"
    + """
import os
import shutil
import signal
import sys
import time

# Everything outside the read-only root filesystem that a run may write to.
WRITABLE_DIRS = ('/tmp', '/sandbox', '/dev/shm', '/dev/mqueue')
KILL_DEADLINE_SECONDS = 2.0
ME = os.getpid()
# System V IPC objects live in the container's IPC namespace, not in a file
# system, and outlive the processes that created them.
SYSV_IPC_KINDS = ('shm', 'sem', 'msg')
IPC_RMID = 0


def fail(code, reason):
    sys.stderr.write('pool reset failed: ' + reason + '\\n')
    sys.exit(code)


def pid1_is_keepalive():
    try:
        with open('/proc/1/cmdline', 'rb') as f:
            return KEEPALIVE_MARKER in f.read()
    except OSError:
        return False


def other_processes():
    return sorted(
        int(name) for name in os.listdir('/proc')
        if name.isdigit() and int(name) not in (1, ME)
    )


def sysv_ipc_ids(kind):
    # One header line, then one object per line: key, id, ...
    try:
        with open('/proc/sysvipc/' + kind) as f:
            lines = f.read().splitlines()[1:]
    except FileNotFoundError:
        return []  # Kernel without System V IPC: nothing can exist
    return [int(line.split()[1]) for line in lines if line.strip()]


def remove_sysv_ipc():
    found = {kind: sysv_ipc_ids(kind) for kind in SYSV_IPC_KINDS}
    if not any(found.values()):
        return  # The usual case; costs three small reads
    # Imported only when needed: it is the slowest import of this script.
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    for ipc_id in found['shm']:
        libc.shmctl(ipc_id, IPC_RMID, None)
    for ipc_id in found['sem']:
        libc.semctl(ipc_id, 0, IPC_RMID)
    for ipc_id in found['msg']:
        libc.msgctl(ipc_id, IPC_RMID, None)


def wipe(top):
    # A previous run may have removed its own permissions to make something
    # undeletable; take them back before deleting.
    for dirpath, dirnames, _ in os.walk(top):
        for name in dirnames:
            path = os.path.join(dirpath, name)
            if not os.path.islink(path):
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    pass
    for name in os.listdir(top):
        path = os.path.join(top, name)
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        except OSError:
            pass  # Caught by the emptiness check below


# Checked before anything is signalled: kill(-1) below is only safe where
# PID 1 is the keep-alive of a pool container.
if ME == 1 or not pid1_is_keepalive():
    fail(3, 'PID 1 is not the pool keep-alive process')

# kill(-1, SIGKILL) signals every process except PID 1 and the caller in one
# system call. fork() cannot complete while it runs and a process with SIGKILL
# pending cannot fork, so respawning processes cannot outrun it the way they
# can outrun killing a list of pids. It is repeated until /proc shows nothing
# else: dying processes take a moment to exit and to be reaped by PID 1.
deadline = time.monotonic() + KILL_DEADLINE_SECONDS
while True:
    try:
        os.kill(-1, signal.SIGKILL)
    except ProcessLookupError:
        pass  # Nothing left to signal
    except PermissionError:
        pass  # Not ours to kill; reported as a survivor below
    survivors = other_processes()
    if not survivors:
        break
    if time.monotonic() >= deadline:
        fail(4, str(len(survivors)) + ' processes still present: '
             + repr(survivors[:10]))
    time.sleep(0.002)

# No process is left, so no shared memory segment is attached any more and
# removal takes effect at once. Everything a run created belongs to the
# sandbox user, as this process does. Any failure here (an object that is not
# ours to remove, no ctypes, an unreadable /proc/sysvipc) ends in a non-zero
# exit: either from the check below or from the uncaught exception.
remove_sysv_ipc()
for kind in SYSV_IPC_KINDS:
    leftover = sysv_ipc_ids(kind)
    if leftover:
        fail(6, 'could not remove System V ' + kind + ' objects: '
             + repr(leftover[:5]))

# Only now, with nothing left that could write, clear the filesystem.
for top in WRITABLE_DIRS:
    if os.path.isdir(top):
        wipe(top)
        leftover = os.listdir(top)
        if leftover:
            fail(5, 'could not empty ' + top + ': ' + repr(leftover[:5]))

survivors = other_processes()
if survivors or not pid1_is_keepalive():
    fail(4, 'not clean after wipe: ' + repr(survivors[:10]))
"""
)

# Upper bound for the whole reset (a healthy one takes about 0.15s). A leftover
# process can stop the cleanup process before it gets to kill anything; that
# must cost one container, not a worker.
POOL_CLEANUP_TIMEOUT_SECONDS = 5

# Every pool container carries POOL_LABEL. Several processes (each gunicorn
# worker, the Celery worker) keep their own pool on the same Docker host, so
# each container also names the one process that owns it. A process only ever
# removes containers that carry its own owner value, or whose owner it can
# prove dead (see DockerExecutionService._owner_is_dead).
POOL_LABEL = "purplex-pool"
POOL_OWNER_LABEL = "purplex-pool-owner"  # "<hostname>:<pid>:<nonce>"
POOL_OWNER_PIDNS_LABEL = "purplex-pool-owner-pidns"  # the owner's PID namespace

# Shown when a pooled run broke after the code may have started. The code is
# not run a second time (it could repeat side effects and double the load).
SANDBOX_ERROR_MESSAGE = (
    "Code execution failed because of a sandbox error. Please submit again."
)

# error_type carried by a result (or exception) for a run that the sandbox
# itself broke. Like a rate-limit refusal it says nothing about the code and
# must never be graded.
SANDBOX_ERROR_TYPE = "sandbox_error"


def _pid_namespace() -> str:
    """Identify this process's PID namespace ("" where it cannot be read).

    A PID only means something inside its own PID namespace: the web and
    Celery containers each have one, and PID 12 in one says nothing about
    PID 12 in the other.
    """
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return ""


def _is_read_timeout(error: Exception) -> bool:
    """True if a requests error means the HTTP read timed out.

    Usually a ReadTimeout; urllib3's read timeout can also surface wrapped in
    a ConnectionError ("... Read timed out."). A connect that timed out or
    was refused (ConnectTimeout, "Connection to ... timed out", "Connection
    refused") is not one: the daemon was unreachable, the code was not slow.
    """
    if isinstance(error, requests.exceptions.ReadTimeout):
        return True
    return (
        isinstance(error, requests.exceptions.ConnectionError)
        and not isinstance(error, requests.exceptions.ConnectTimeout)
        and "read timed out" in str(error).lower()
    )


# error_type carried by a result (or exception) that was refused by the
# execution rate limit. Nothing ran, so such a result says nothing about the
# code and must never be graded.
RATE_LIMITED_ERROR_TYPE = "rate_limited"


# --- Sandbox result protocol ---------------------------------------------------
#
# The test runner ends its output with exactly one line:
#     RESULT_MARKER + JSON list of {"index": int, "value": ...} or
#                                  {"index": int, "error": str}
# Only the LAST line of the output is read, so anything the user's code prints
# before it is ignored.
#
# Why a forged line is harmless: the user's code runs in the same process as
# the runner, so it can print a line of its own, exit early, or leave one to an
# atexit hook, and the host cannot tell that line from the real one. But a
# record can only claim an ACTUAL value for a test index. Expected outputs are
# not in the container, and the host (test_grading.grade) takes the number of
# rows, their order, inputs, expected values, test case IDs and the verdicts
# from its own test cases. Forging a line is therefore no stronger than
# returning those values from the function: to pass a test, the claimed value
# must equal an expected value the container never saw.
RESULT_MARKER = "__PURPLEX_TEST_RESULTS__:"

# Largest result line the runner will emit (same cap as oracle_sandbox).
MAX_RESULT_BYTES = 1024 * 1024

# Longest error message kept per test.
MAX_ERROR_CHARS = 1000

# json/sys/traceback stay imported at module level because the runner always
# did so, and submitted code may use them without importing.
_RUNNER_HEADER = """
import json
import sys
import traceback
"""

# Runs after the user's code. Everything lives in function locals with private
# imports, so module-level names in the user's code neither break the runner
# nor are overwritten by it. The finally block reports the tests that did run
# even if the user's code exits the interpreter mid-run.
_RUNNER_FOOTER = """
def _purplex_run_tests(_purplex_all_inputs):
    import json as _json
    import sys as _sys

    _records = []
    try:
        for _index, _args in enumerate(_purplex_all_inputs):
            try:
                _actual = __FUNCTION_NAME__(*_args)
            except Exception as _exc:
                _records.append(
                    {"index": _index, "error": str(_exc)[:__MAX_ERROR_CHARS__]}
                )
                continue
            # Normalize via JSON (tuples become lists, dict keys become str).
            # NaN and Infinity pass through, as they always have.
            try:
                _value = _json.loads(_json.dumps(_actual))
            # Any exception here belongs to this test only: the return value
            # is student-controlled and may raise anything while serializing.
            except Exception:
                _records.append(
                    {
                        "index": _index,
                        "error": f"returned a {type(_actual).__name__}, "
                        "which can't be compared",
                    }
                )
                continue
            _records.append({"index": _index, "value": _value})
    finally:
        _line = _json.dumps(_records)
        if len(_line) > __MAX_RESULT_BYTES__:
            _line = _json.dumps(
                [
                    _record
                    if "error" in _record
                    else {
                        "index": _record["index"],
                        "error": "Result is too large to grade",
                    }
                    for _record in _records
                ]
            )
        # Leading newline: the user's last print may not have ended its line.
        _sys.__stdout__.write("\\n" + __RESULT_MARKER__ + _line + "\\n")
        _sys.__stdout__.flush()


_purplex_run_tests(__ALL_INPUTS__)
"""


def parse_result_records(output: str, test_count: int) -> dict[int, dict] | None:
    """Read the runner's result line from sandbox output.

    Everything in ``output`` is untrusted. Only the last line that starts with
    the marker is considered (stderr is merged into the output, so warnings or
    atexit output may follow it), and it must be a framed JSON list. Taking
    the last marker line instead of the last line gives a forger nothing: a
    forged line can only claim actual values, which are graded against
    expected outputs the container never sees. Each usable record names a test index in
    range and carries either a ``value`` or a string ``error``; other keys are
    ignored, malformed records are skipped, and the last record for an index
    wins.

    Returns:
        ``{index: {"value": ...} | {"error": str}}``, or None when the output
        does not end with a well-formed result line.
    """
    result_lines = [
        line for line in output.splitlines() if line.startswith(RESULT_MARKER)
    ]
    if not result_lines:
        return None
    try:
        payload = json.loads(result_lines[-1][len(RESULT_MARKER) :])
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, list):
        return None

    records: dict[int, dict] = {}
    for record in payload:
        if not isinstance(record, dict):
            continue
        index = record.get("index")
        # type() check: bool is an int subclass and must not pass as an index.
        if type(index) is not int or not 0 <= index < test_count:
            continue
        error = record.get("error")
        if isinstance(error, str):
            records[index] = {"error": error[:MAX_ERROR_CHARS]}
        elif error is None and "value" in record:
            records[index] = {"value": record["value"]}
    return records


def _strip_result_lines(text: str) -> str:
    """Drop result lines from output shown as an error message."""
    kept = [line for line in text.splitlines() if not line.startswith(RESULT_MARKER)]
    return "\n".join(kept).strip() or "Code execution failed"


class ExecutionRateLimitedError(Exception):
    """The user started too many code executions in the current minute.

    This is an infrastructure refusal, not a verdict on the submitted code.
    """

    error_type = RATE_LIMITED_ERROR_TYPE

    # The message is a positional argument (not built inside __init__) so the
    # exception round-trips through pickle, which Celery needs to store it.
    def __init__(
        self,
        message: str = (
            "Too many submissions in the last minute. "
            "Please wait a moment and submit again."
        ),
    ):
        super().__init__(message)


class SandboxExecutionError(Exception):
    """The sandbox broke during a run; the code was not (fully) evaluated.

    This is an infrastructure failure, not a verdict on the submitted code.
    Callers that record grades raise it instead of grading the result.
    """

    error_type = SANDBOX_ERROR_TYPE

    # Positional message, so the exception round-trips through pickle (Celery).
    def __init__(self, message: str = SANDBOX_ERROR_MESSAGE):
        super().__init__(message)


class DockerExecutionService:
    """Service for running Python code securely in Docker containers."""

    def __init__(self):
        """Initialize the Docker execution service with container pooling."""
        if docker is None:
            raise ImportError("Docker SDK is not installed. Run: pip install docker")

        # Load security settings. No getattr fallback: a missing setting must
        # fail loudly instead of silently running on the in-code defaults.
        security_config = settings.CODE_EXECUTION
        self.max_execution_time = security_config.get("MAX_EXECUTION_TIME", 5)
        self.max_memory = security_config.get("MAX_MEMORY", "256m")
        self.max_cpu_percent = security_config.get("MAX_CPU_PERCENT", 50)
        self.docker_image = security_config.get(
            "DOCKER_IMAGE", "purplex/python-sandbox:latest"
        )
        self.forbidden_imports = security_config.get("FORBIDDEN_IMPORTS", [])
        self.forbidden_builtins = security_config.get("FORBIDDEN_BUILTINS", [])
        self.rate_limit_per_minute = security_config.get("RATE_LIMIT_PER_MINUTE", 10)
        self.log_executions = security_config.get("LOG_EXECUTIONS", True)

        # Container pool settings
        self.pool_enabled = security_config.get("POOL_ENABLED", True)
        self.pool_size = security_config.get("POOL_SIZE", 5)
        self.container_pool = []
        # threading.RLock, not gevent.lock.RLock: under gevent monkey-patching
        # (gunicorn/Celery gevent workers) this is the cooperative lock, and in
        # native threads (Django runserver with CELERY_EAGER) it is a real
        # thread lock. A gevent lock contended by native threads that each own
        # a hub never wakes the waiter, which hung concurrent submissions.
        self.pool_lock = threading.RLock()
        self._pool_initialized = False
        self._pool_fill_thread = None
        self._shutting_down = False
        self._closed = False

        # Who owns the containers this instance creates. The nonce keeps two
        # instances in one process (and a recycled PID) apart.
        self._owner_pid = os.getpid()
        self._owner_hostname = socket.gethostname()
        self._owner_pidns = _pid_namespace()
        self._pool_owner = (
            f"{self._owner_hostname}:{self._owner_pid}:{uuid.uuid4().hex[:12]}"
        )

        # Health monitoring settings
        self.health_check_interval = security_config.get(
            "POOL_HEALTH_CHECK_INTERVAL", 60
        )  # Check every 60s
        self.container_max_age = security_config.get(
            "POOL_CONTAINER_MAX_AGE", 3600
        )  # Rotate after 1 hour

        # Every pool container this instance created and has not removed yet,
        # checked out or not: {container_id: {'created_at': timestamp,
        # 'last_health_check': timestamp}}. Guarded by pool_lock.
        self.container_metadata = {}
        self.pool_metrics = {
            "total_created": 0,
            "health_checks_performed": 0,
            "unhealthy_containers_removed": 0,
            "age_rotations": 0,
            "docker_errors": 0,
            "last_health_check": None,
            # Enhanced monitoring metrics
            "pool_requests_total": 0,  # Total _get_container_from_pool calls
            "pool_hits": 0,  # Got container from pool
            "pool_misses": 0,  # Had to create new container
            "pool_wait_time_total": 0.0,  # Cumulative time spent acquiring containers
            "cleanup_failures": 0,  # Failed container cleanup attempts
            "last_metrics_log": time.time(),  # Last time metrics were logged
        }

        # Health monitor thread
        self._health_monitor_thread = None
        self._stop_health_monitor = threading.Event()
        self._docker_available = True  # Track Docker daemon availability

        # Initialize Docker client
        try:
            self.docker_client = docker.from_env()
            self._ensure_image_exists()

            # Initialize container pool if enabled
            if self.pool_enabled:
                self._init_pool()
                # Start health monitoring
                self._start_health_monitor()
                # Register cleanup on exit
                atexit.register(self._cleanup_and_close)
        except Exception as e:
            logger.error(f"Failed to initialize Docker client: {e}")
            raise

    def _ensure_image_exists(self):
        """Ensure the sandbox Docker image exists."""
        try:
            self.docker_client.images.get(self.docker_image)
            logger.info(f"Docker image {self.docker_image} found")
        except ImageNotFound:
            logger.warning(
                f"Docker image {self.docker_image} not found, attempting to build..."
            )
            self._build_sandbox_image()

    def _build_sandbox_image(self):
        """Build the sandbox Docker image."""
        dockerfile_path = os.path.join(settings.BASE_DIR, "docker", "sandbox")

        try:
            image, logs = self.docker_client.images.build(
                path=dockerfile_path, tag=self.docker_image, rm=True, forcerm=True
            )
            logger.info(f"Successfully built Docker image {self.docker_image}")
            for log in logs:
                if "stream" in log:
                    logger.debug(log["stream"].strip())
        except Exception as e:
            logger.error(f"Failed to build Docker image: {e}")
            raise

    def _init_pool(self):
        """Start the pool: one warm container now, the rest in the background.

        The caller holds the factory lock, so every greenlet that needs the
        service waits for this method. Creating the whole pool here made the
        first request block all the others for pool_size container starts.
        """
        if self._pool_initialized:
            return
        self._pool_initialized = True

        logger.info(f"Initializing container pool with {self.pool_size} containers")

        try:
            container = self._create_pool_container()
            if container:
                self._add_to_pool(container)
        except Exception as e:
            logger.warning(f"Failed to create first pool container: {e}")

        self._pool_fill_thread = threading.Thread(
            target=self._fill_pool_in_background,
            daemon=True,
            name="DockerPoolFill",
        )
        self._pool_fill_thread.start()

    def _fill_pool_in_background(self):
        """Bring the pool to full size and clear out dead owners' containers."""
        try:
            self._replenish_pool()
            self._remove_dead_owner_containers()
            with self.pool_lock:
                size = len(self.container_pool)
            logger.info(f"Container pool initialized with {size} containers")
        except Exception as e:
            logger.error(f"Error filling container pool: {e}", exc_info=True)

    def _replenish_pool(self):
        """Create containers until the pool is full.

        Stops at the first failure: the health monitor tries again on its
        next round, and a struggling daemon is not hammered meanwhile.
        """
        with self.pool_lock:
            needed = self.pool_size - len(self.container_pool)
        if needed <= 0:
            return

        logger.info(f"Replenishing pool: creating {needed} containers")
        for i in range(needed):
            if self._shutting_down or not self._docker_available:
                break
            try:
                container = self._create_pool_container()
            except Exception as e:
                logger.error(f"Failed to replenish container {i + 1}/{needed}: {e}")
                break
            if container is None:
                break
            self._add_to_pool(container)

    def _add_to_pool(self, container) -> bool:
        """Put a clean container into the pool; remove it if there is no room.

        Returns True if the container is now in the pool.
        """
        with self.pool_lock:
            # While Docker is marked unavailable nothing takes containers from
            # the pool and the health check does not look at it, so a
            # container added now would sit there until shutdown.
            if (
                not self._shutting_down
                and self._docker_available
                and len(self.container_pool) < self.pool_size
            ):
                self.container_pool.append(container)
                return True
        self._discard_container(container)
        return False

    def _discard_container(self, container) -> bool:
        """Remove a container from Docker and forget everything about it.

        Every path that gives up on a pool container ends here, so its
        metadata never outlives it. Returns False if Docker could not remove
        it; such a container still carries this process's owner label and is
        removed by close().
        """
        with self.pool_lock:
            self.container_metadata.pop(container.id, None)
        try:
            container.remove(force=True)
            return True
        except NotFound:
            return True  # Already gone
        except Exception as e:
            logger.warning(f"Failed to remove container {container.id[:12]}: {e}")
            with self.pool_lock:
                self.pool_metrics["cleanup_failures"] += 1
            return False

    def _is_expired(self, container, now: float) -> bool:
        """True if the container is older than POOL_CONTAINER_MAX_AGE."""
        with self.pool_lock:
            metadata = self.container_metadata.get(container.id)
        if not metadata:
            return False
        return now - metadata.get("created_at", now) > self.container_max_age

    def _create_pool_container(self):
        """Create a warm container for the pool."""
        container = None
        try:
            container = self.docker_client.containers.run(
                self.docker_image,
                command=["python", "-c", POOL_KEEPALIVE_SCRIPT],
                detach=True,
                network_mode="none",  # No network access
                mem_limit=self.max_memory,
                memswap_limit=self.max_memory,
                cpu_quota=self.max_cpu_percent * 1000,
                cpu_period=100000,
                cpu_shares=128,  # Low priority (default 1024) - deprioritize under contention
                pids_limit=50,
                read_only=True,
                privileged=False,  # Explicit non-privileged mode
                cap_drop=["ALL"],  # Drop all Linux capabilities
                security_opt=["no-new-privileges"],
                user="1000:1000",
                working_dir="/sandbox",
                # nosec B108: tmpfs paths are intentional for Docker sandbox isolation
                tmpfs={
                    "/tmp": "size=10M,mode=1777",
                    "/sandbox": "size=1M,mode=755",
                },  # nosec B108
                environment={
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONUNBUFFERED": "1",
                    "PYTHONNOUSERSITE": "1",
                },
                ulimits=(
                    [docker.types.Ulimit(name="nofile", soft=64, hard=64)]
                    if docker
                    else []
                ),
                labels={
                    POOL_LABEL: "true",
                    POOL_OWNER_LABEL: self._pool_owner,
                    POOL_OWNER_PIDNS_LABEL: self._owner_pidns,
                },
                auto_remove=False,  # Don't auto-remove, we'll manage lifecycle
            )

            # Wait a moment for container to stabilize
            # CRITICAL FIX: Use gevent.sleep instead of time.sleep
            # time.sleep() blocks the entire OS thread, freezing all greenlets
            # gevent.sleep() cooperatively yields to other greenlets
            gevent.sleep(0.1)

            # Verify container is running
            container.reload()
            if container.status == "running":
                now = time.time()
                with self.pool_lock:
                    self.container_metadata[container.id] = {
                        "created_at": now,
                        "last_health_check": now,
                    }
                    self.pool_metrics["total_created"] += 1
                return container
            else:
                logger.warning(
                    f"Container {container.id[:12]} not running, status: {container.status}"
                )
                self._discard_container(container)
                return None

        except Exception as e:
            logger.error(f"Failed to create pool container: {e}")
            if container is not None:
                # Started but could not be verified: do not leave it behind.
                self._discard_container(container)
            return None

    def _start_health_monitor(self):
        """Start the background health monitoring thread."""
        if self._health_monitor_thread is not None:
            logger.warning("Health monitor already running")
            return

        self._stop_health_monitor.clear()
        self._health_monitor_thread = threading.Thread(
            target=self._health_monitor_loop,
            daemon=True,
            name="DockerPoolHealthMonitor",
        )
        self._health_monitor_thread.start()
        logger.info(
            f"Started container pool health monitor (interval: {self.health_check_interval}s)"
        )

    def _stop_health_monitor_thread(self):
        """Stop the background health monitoring thread."""
        if self._health_monitor_thread is None:
            return

        logger.info("Stopping health monitor thread")
        self._stop_health_monitor.set()

        # Wait for thread to finish (with timeout)
        self._health_monitor_thread.join(timeout=5.0)
        if self._health_monitor_thread.is_alive():
            logger.warning("Health monitor thread did not stop gracefully")
        else:
            logger.info("Health monitor thread stopped")

        self._health_monitor_thread = None

    def _health_monitor_loop(self):
        """Main loop for health monitoring - runs in background thread."""
        logger.info("Health monitor thread started")

        while not self._stop_health_monitor.is_set():
            try:
                # Wait for interval or stop signal
                if self._stop_health_monitor.wait(timeout=self.health_check_interval):
                    break  # Stop signal received

                # Perform health check
                self._perform_health_check()

            except Exception as e:
                logger.error(f"Error in health monitor loop: {e}", exc_info=True)
                # Continue monitoring despite errors

        logger.info("Health monitor thread exiting")

    def _count(self, metric: str):
        """Increment a pool metric."""
        with self.pool_lock:
            self.pool_metrics[metric] += 1

    def _perform_health_check(self):
        """Perform health check on all pool containers."""
        if not self.pool_enabled or not self._docker_available:
            return

        start_time = time.time()
        checked_count = 0
        removed_count = 0
        rotated_count = 0

        try:
            # Check Docker daemon availability first
            try:
                self.docker_client.ping()
            except Exception as e:
                logger.error(f"Docker daemon unavailable: {e}")
                self._handle_docker_unavailable()
                return

            # If we reach here, Docker is available again
            if not self._docker_available:
                logger.info("Docker daemon available again, re-enabling pool")
                self._docker_available = True

            current_time = time.time()
            with self.pool_lock:
                to_check = len(self.container_pool)

            for _ in range(to_check):
                # pool_lock guards only the list. The container is taken OUT
                # of the pool while Docker is asked about it, so no run can be
                # handed a container that this check is about to remove, and
                # no greenlet waits on the lock for the duration of Docker I/O.
                # Runs take containers from the other end of the list.
                with self.pool_lock:
                    if not self.container_pool:
                        break
                    container = self.container_pool.pop(0)

                checked_count += 1
                container_id = container.id

                try:
                    container.reload()
                    status = container.status
                except Exception as e:
                    logger.warning(f"Error checking container {container_id[:12]}: {e}")
                    self._discard_container(container)
                    removed_count += 1
                    continue

                if status != "running":
                    logger.warning(
                        f"Container {container_id[:12]} unhealthy (status: {status}), removing"
                    )
                    self._discard_container(container)
                    removed_count += 1
                    self._count("unhealthy_containers_removed")
                elif self._is_expired(container, current_time):
                    logger.info(
                        f"Container {container_id[:12]} exceeded max age "
                        f"({self.container_max_age}s), rotating"
                    )
                    self._discard_container(container)
                    rotated_count += 1
                    self._count("age_rotations")
                else:
                    with self.pool_lock:
                        metadata = self.container_metadata.get(container_id)
                        if metadata is not None:
                            metadata["last_health_check"] = current_time
                    self._add_to_pool(container)

            # Replaces what was removed above and anything lost since
            self._replenish_pool()

            with self.pool_lock:
                self.pool_metrics["health_checks_performed"] += 1
                self.pool_metrics["last_health_check"] = current_time
                pool_size = len(self.container_pool)

            duration = time.time() - start_time

            if removed_count > 0 or rotated_count > 0:
                logger.info(
                    f"Health check complete: checked={checked_count}, removed={removed_count}, "
                    f"rotated={rotated_count}, pool_size={pool_size}, duration={duration:.2f}s"
                )
            else:
                logger.debug(
                    f"Health check complete: pool_size={pool_size}, duration={duration:.2f}s"
                )

        except Exception as e:
            logger.error(f"Critical error in health check: {e}", exc_info=True)
            self.pool_metrics["docker_errors"] += 1

    def _handle_docker_unavailable(self):
        """Handle Docker daemon being unavailable."""
        if self._docker_available:
            logger.critical("Docker daemon unavailable - disabling container pool")
            self._docker_available = False
            self.pool_metrics["docker_errors"] += 1

        # Drop the pool: its containers are likely invalid.
        with self.pool_lock:
            dropped = list(self.container_pool)
            self.container_pool.clear()

        # Dropping the references alone would leave the containers running
        # with nobody tracking them. Removal is best effort (the daemon just
        # failed a ping); whatever survives still carries this process's owner
        # label and is removed by close().
        for container in dropped:
            self._discard_container(container)

    def get_pool_metrics(self):
        """Get current pool metrics for monitoring/debugging."""
        with self.pool_lock:
            total_requests = self.pool_metrics["pool_requests_total"]
            hit_rate = (
                (self.pool_metrics["pool_hits"] / total_requests * 100)
                if total_requests > 0
                else 0.0
            )
            avg_wait_time = (
                (self.pool_metrics["pool_wait_time_total"] / total_requests)
                if total_requests > 0
                else 0.0
            )

            return {
                "pool_size": len(self.container_pool),
                "pool_max_size": self.pool_size,
                "pool_hit_rate": round(hit_rate, 2),
                "pool_avg_wait_time": round(avg_wait_time, 3),
                "docker_available": self._docker_available,
                "containers_tracked": len(self.container_metadata),
                "pool_owner": self._pool_owner,
                **self.pool_metrics,
            }

    def log_metrics_if_needed(self):
        """Log metrics periodically (every hour)"""
        current_time = time.time()
        last_log = self.pool_metrics.get("last_metrics_log", 0)

        # Log every hour (3600 seconds)
        if current_time - last_log > 3600:
            metrics = self.get_pool_metrics()
            logger.info(f"HOURLY_POOL_METRICS: {json.dumps(metrics)}")
            with self.pool_lock:
                self.pool_metrics["last_metrics_log"] = current_time

    def _get_container_from_pool(self):
        """Get a container from the pool or create a new one."""
        start_time = time.time()

        with self.pool_lock:
            self.pool_metrics["pool_requests_total"] += 1

        while True:
            # pool_lock guards only the pop. The pop is what makes a container
            # belong to exactly one caller; asking Docker about it afterwards
            # needs no lock and must not make other greenlets queue behind it.
            with self.pool_lock:
                if not self.container_pool:
                    break
                container = self.container_pool.pop()

            try:
                container.reload()
                healthy = container.status == "running"
            except Exception as e:
                logger.warning(f"Error checking container health: {e}")
                healthy = False

            if not healthy:
                logger.warning(
                    f"Removing unhealthy container {container.id[:12]} from pool"
                )
                self._discard_container(container)
                continue

            wait_time = time.time() - start_time
            with self.pool_lock:
                self.pool_metrics["pool_hits"] += 1
                self.pool_metrics["pool_wait_time_total"] += wait_time

            logger.debug(
                f"Retrieved container {container.id[:12]} from pool (wait: {wait_time:.3f}s)"
            )

            # Log metrics periodically
            self.log_metrics_if_needed()

            return container

        # Pool is empty - track miss
        with self.pool_lock:
            self.pool_metrics["pool_misses"] += 1
            total_requests = self.pool_metrics["pool_requests_total"]
            hit_rate = (
                (self.pool_metrics["pool_hits"] / total_requests * 100)
                if total_requests > 0
                else 0
            )

            logger.info(
                f"Pool miss: creating new container "
                f"(requests={total_requests}, hit_rate={hit_rate:.1f}%, "
                f"pool_size={len(self.container_pool)}/{self.pool_size})"
            )

        container = self._create_pool_container()

        # Track wait time
        wait_time = time.time() - start_time
        with self.pool_lock:
            self.pool_metrics["pool_wait_time_total"] += wait_time

        # Log metrics periodically
        self.log_metrics_if_needed()

        return container

    def _reset_pool_container(self, container) -> bool:
        """Reset a used pool container; return True only if it is provably clean.

        Runs POOL_CLEANUP_SCRIPT in the container, then confirms from the host
        that only the keep-alive process is left. The cleanup script runs as
        the same user as the code it cleans up after, so a leftover process
        could in principle interfere with it and with its exit status; the
        Docker daemon's process list cannot be influenced from inside the
        container. The caller destroys the container on False.
        """
        short_id = container.id[:12]
        try:
            with GeventTimeout(POOL_CLEANUP_TIMEOUT_SECONDS):
                # -I and workdir="/": this script must not import anything
                # from the cwd or PYTHONPATH (/sandbox in the image), where a
                # previous run could have planted a module named like one of
                # its imports.
                cleanup_result = container.exec_run(
                    cmd=["python", "-I", "-c", POOL_CLEANUP_SCRIPT],
                    user="sandbox",
                    workdir="/",
                )
                if cleanup_result.exit_code != 0:
                    detail = (cleanup_result.output or b"")[:300]
                    logger.warning(
                        f"Container {short_id} reset failed (exit "
                        f"{cleanup_result.exit_code}), removing from pool: "
                        f"{detail.decode('utf-8', 'replace')}"
                    )
                    return False

                processes = container.top().get("Processes") or []
                if len(processes) != 1:
                    logger.warning(
                        f"Container {short_id} has {len(processes)} processes "
                        f"after reset (expected 1), removing from pool"
                    )
                    return False
                return True
        except GeventTimeout:
            logger.warning(
                f"Container {short_id} reset timed out after "
                f"{POOL_CLEANUP_TIMEOUT_SECONDS}s, removing from pool"
            )
            return False
        except Exception as reset_error:
            logger.warning(
                f"Container {short_id} reset error: {reset_error}, removing from pool"
            )
            return False

    def _return_container_to_pool(self, container):
        """Return a container to the pool after cleaning it."""
        if not self.pool_enabled:
            # If pooling is disabled, just remove the container
            self._discard_container(container)
            return

        try:
            # Check if container is still healthy
            container.reload()
            if container.status != "running":
                logger.warning(f"Container {container.id[:12]} not running, removing")
                self._discard_container(container)
                return

            # A busy container may never be in the pool when the health check
            # looks, so its age is also checked here. Together the two checks
            # mean a live pool holds no container much older than
            # POOL_CONTAINER_MAX_AGE, which is what lets the prune task treat
            # very old pool containers as abandoned.
            if self._is_expired(container, time.time()):
                logger.info(f"Container {container.id[:12]} exceeded max age, removing")
                self._discard_container(container)
                self._count("age_rotations")
                return

            # Reset the container before anyone else uses it: kill everything
            # the run left behind and empty the writable directories. A
            # container that cannot be shown to be clean is destroyed.
            if not self._reset_pool_container(container):
                self._discard_container(container)
                return

            # Return directly to pool after cleanup
            if self._add_to_pool(container):
                logger.debug(
                    f"Returned container {container.id[:12]} to pool (cleaned)"
                )
            else:
                logger.debug(f"Pool full, removed container {container.id[:12]}")

        except Exception as e:
            logger.error(f"Error returning container to pool: {e}")
            self._discard_container(container)

    def _owner_is_dead(self, container) -> bool:
        """True only if the process that owns a pool container provably is gone.

        Provable means: the owner ran in this process's PID namespace on this
        hostname, and no process has its PID any more. Anything else (another
        container's worker, a container from before owner labels, a PID that
        has been reused) counts as alive; such leftovers are removed by the
        prune task once they are old enough.
        """
        labels = getattr(container, "labels", None) or {}
        owner = labels.get(POOL_OWNER_LABEL, "")
        pidns = labels.get(POOL_OWNER_PIDNS_LABEL, "")
        if not owner or not pidns or pidns != self._owner_pidns:
            return False
        try:
            hostname, pid_text, _nonce = owner.rsplit(":", 2)
            pid = int(pid_text)
        except ValueError:
            return False
        if hostname != self._owner_hostname or pid <= 0 or pid == os.getpid():
            return False
        try:
            os.kill(pid, 0)  # Signal 0: existence check only
        except ProcessLookupError:
            return True
        except OSError:
            return False  # Exists, but is not ours to signal
        return False

    def _remove_labelled_containers(self, label: str, only_if=None) -> int:
        """Remove the containers carrying ``label``; return how many went."""
        # ignore_removed: list() inspects each container, and one that another
        # process removes in between must not abort the whole sweep.
        containers = self.docker_client.containers.list(
            all=True, filters={"label": label}, ignore_removed=True
        )
        removed = 0
        for container in containers:
            if only_if is not None and not only_if(container):
                continue
            if self._discard_container(container):
                removed += 1
        return removed

    def _remove_dead_owner_containers(self):
        """Remove pool containers left behind by workers that died uncleanly."""
        removed = self._remove_labelled_containers(
            f"{POOL_LABEL}=true", only_if=self._owner_is_dead
        )
        if removed:
            logger.info(f"Removed {removed} pool containers of dead workers")

    def _cleanup_pool(self):
        """Remove this process's pool containers on shutdown.

        Other processes keep their own pools on the same Docker host (every
        gunicorn worker, the Celery worker), and workers are recycled while
        the others are mid-run. So this removes only what this instance owns,
        plus containers whose owner is provably dead; never "every pool
        container on the host".
        """
        logger.info("Cleaning up container pool")

        with self.pool_lock:
            containers = list(self.container_pool)
            self.container_pool.clear()

        if os.getpid() != self._owner_pid:
            # A forked copy of the owner's instance: the containers belong to
            # the parent process, which is still using them.
            with self.pool_lock:
                self.container_metadata.clear()
            return

        for container in containers:
            if self._discard_container(container):
                logger.debug(f"Removed pool container {container.id[:12]}")

        if not getattr(self, "docker_client", None):
            return

        try:
            # Containers checked out by runs that will never return them, and
            # any that an earlier removal failed on.
            removed = self._remove_labelled_containers(
                f"{POOL_OWNER_LABEL}={self._pool_owner}"
            )
            if removed:
                logger.info(f"Removed {removed} more containers owned by this pool")
        except Exception as e:
            logger.warning(f"Error removing this pool's containers: {e}")

        try:
            self._remove_dead_owner_containers()
        except Exception as e:
            logger.warning(f"Error cleaning orphaned containers: {e}")

        with self.pool_lock:
            self.container_metadata.clear()

    def close(self):
        """Close Docker client connection and clean up resources."""
        if self._closed:
            return

        logger.info("Closing Docker execution service")

        # From here on nothing is added to the pool any more
        self._shutting_down = True

        # Stop the background threads first
        if self._health_monitor_thread:
            self._stop_health_monitor_thread()
        fill_thread = self._pool_fill_thread
        if fill_thread is not None and fill_thread is not threading.current_thread():
            fill_thread.join(timeout=5.0)

        # Remove this process's containers (and only those)
        self._cleanup_pool()

        # Log final metrics
        if self.pool_metrics["health_checks_performed"] > 0:
            logger.info(f"Final pool metrics: {self.get_pool_metrics()}")

        # Close Docker client connection
        if hasattr(self, "docker_client") and self.docker_client:
            try:
                self.docker_client.close()
                logger.debug("Docker client connection closed")
            except Exception as e:
                logger.warning(f"Error closing Docker client: {e}")
            finally:
                self.docker_client = None

        self._closed = True

    def _cleanup_and_close(self):
        """Cleanup method called by atexit."""
        self.close()

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensure cleanup."""
        self.close()

    def __del__(self):
        """Destructor - ensure cleanup if not already done."""
        try:
            self.close()
        except Exception:
            # Ignore errors during destruction
            pass

    def test_solution(
        self,
        user_code: str,
        function_name: str,
        test_cases: list[dict],
        *,
        user_id: int | str | None = None,
        enforce_rate_limit: bool = True,
    ) -> dict:
        """
        Test a solution against provided test cases in a secure Docker container.

        Args:
            user_code: The user's code to test
            function_name: Name of the function to test
            test_cases: List of test cases with inputs and expected outputs
            user_id: The real user the code runs for. Keys the rate limit and
                the audit log. Passed per call, never stored on this shared
                instance, so concurrent greenlets cannot see each other's user.
            enforce_rate_limit: Charge this call against the user's per-minute
                limit. Pass False only when the caller already charged the
                whole submission with ``admit_submission`` (one submission may
                need several sandbox runs).

        Returns:
            Dict with test results matching the original service format. A call
            refused by the rate limit carries ``error_type == "rate_limited"``,
            a run the sandbox broke ``error_type == "sandbox_error"``. Neither
            is a verdict on the code: callers must not record them as grades.
        """
        user_id = self._rate_limit_identity(user_id)

        # Validate function name first (prevent code injection)
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", function_name):
            return {
                "error": f"Invalid function name: {function_name}",
                "testsPassed": 0,
                "totalTests": len(test_cases),
                "results": [],
                "success": False,
            }

        # Check rate limiting
        if enforce_rate_limit and not self._check_rate_limit(user_id):
            return {
                "error": "Rate limit exceeded. Please wait before submitting again.",
                "error_type": RATE_LIMITED_ERROR_TYPE,
                "testsPassed": 0,
                "totalTests": len(test_cases),
                "results": [],
                "success": False,
            }

        # Validate and sanitize code
        try:
            self._validate_code(user_code)
        except ValueError as e:
            return {
                "error": str(e),
                "testsPassed": 0,
                "totalTests": len(test_cases),
                "results": [],
                "success": False,
            }

        # Create test runner code
        test_runner = self._create_test_runner(user_code, function_name, test_cases)

        # Execute in Docker container
        result = self._execute_in_container(test_runner)

        # Log execution if enabled
        if self.log_executions:
            self._log_execution(user_id, user_code, result)

        # Grade on the host. The container only reports what each call
        # returned; expected outputs never left this process.
        if result["success"]:
            records = parse_result_records(result["output"], len(test_cases))
            if records is None:
                logger.warning("Sandbox output did not end with a result line")
                logger.debug(f"Raw output (first 500 chars): {result['output'][:500]}")
                return test_grading.failed_run(
                    test_cases,
                    function_name,
                    error="Failed to parse test results: no result line in the output",
                    row_error=(
                        "Failed to parse test results - output may have been "
                        "truncated or corrupted"
                    ),
                )
            return test_grading.grade(test_cases, records, function_name)

        # Syntax error, non-zero exit or timeout: every test fails.
        error_message = _strip_result_lines(
            result.get("error") or "Code execution failed"
        )
        logger.warning(f"Docker execution failed: {error_message}")
        failed = test_grading.failed_run(
            test_cases, function_name, error=error_message, row_error=error_message
        )
        if result.get("error_type") == SANDBOX_ERROR_TYPE:
            failed["error_type"] = SANDBOX_ERROR_TYPE
        return failed

    @staticmethod
    def _rate_limit_identity(user_id: int | str | None) -> str:
        """Normalise a user id into the rate-limit / audit-log identity."""
        return "anonymous" if user_id is None else str(user_id)

    def admit_submission(self, user_id: int | str | None) -> None:
        """Charge one submission against the user's per-minute execution limit.

        Call once per submission, before any sandbox run, then run the code
        with ``test_solution(..., enforce_rate_limit=False)``. That keeps the
        unit of the limit "submissions per student per minute" regardless of
        how many sandbox runs one submission needs.

        Raises:
            ExecutionRateLimitedError: the user is over the limit. Nothing was
                executed, so the caller must fail the submission as an
                infrastructure error rather than grade it.
        """
        if not self._check_rate_limit(self._rate_limit_identity(user_id)):
            raise ExecutionRateLimitedError()

    def _check_rate_limit(self, user_id: str) -> bool:
        """Check if user has exceeded rate limit."""
        current_minute = timezone.now().strftime("%Y%m%d%H%M")
        rate_key = f"exec_rate:{user_id}:{current_minute}"

        count = cache.get(rate_key, 0)
        if count >= self.rate_limit_per_minute:
            logger.warning(f"Rate limit exceeded for user {user_id}")
            return False

        cache.set(rate_key, count + 1, 60)
        return True

    def _validate_code(self, user_code: str):
        """Validate code for forbidden patterns.

        This is a pre-flight denylist that gives a clear error message. It is
        not the security boundary: the container is.
        """
        try:
            tree = ast.parse(user_code)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            # Not valid Python on its own. It could still become valid once
            # embedded in the test runner, so it does not get to skip the
            # checks: fall back to the stricter textual scan.
            self._check_blocklist_as_text(user_code)
        else:
            self._check_blocklist_in_ast(tree)

        self._check_suspicious_patterns(user_code)

    def _check_blocklist_in_ast(self, tree: ast.AST):
        """Reject real imports of blocked modules and real calls to blocked builtins.

        Working on the syntax tree means prose ("read from input"), strings and
        longer identifiers (``def sanitize_input(``) are not mistaken for them.
        """
        forbidden_imports = set(self.forbidden_imports)
        forbidden_builtins = set(self.forbidden_builtins)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                modules = []
            for module in modules:
                top_level = module.split(".")[0]
                if top_level in forbidden_imports:
                    raise ValueError(f"Forbidden import detected: {top_level}")

            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in forbidden_builtins
            ):
                raise ValueError(f"Forbidden function detected: {node.func.id}")

    def _check_blocklist_as_text(self, user_code: str):
        """Substring scan, used only for code that does not parse."""
        code_lower = user_code.lower()

        # Check for forbidden imports
        for forbidden in self.forbidden_imports:
            patterns = [
                f"import {forbidden}",
                f"from {forbidden}",
                f'__import__("{forbidden}")',
                f"__import__('{forbidden}')",
            ]
            for pattern in patterns:
                if pattern in code_lower:
                    raise ValueError(f"Forbidden import detected: {forbidden}")

        # Check for forbidden builtins
        for forbidden in self.forbidden_builtins:
            if forbidden + "(" in user_code:
                raise ValueError(f"Forbidden function detected: {forbidden}")

    def _check_suspicious_patterns(self, user_code: str):
        """Reject introspection and dynamic-execution patterns anywhere in the text."""
        # Check for suspicious patterns
        suspicious_patterns = [
            "exec(",
            "eval(",
            "compile(",
            "globals(",
            "locals(",
            "vars(",
            "__dict__",
            "__class__",
            "__bases__",
            "__subclasses__",
            "__code__",
            "__builtins__",
            "__globals__",  # Prevent __globals__ attribute access
            "__import__",  # Catch __import__ calls
            # Removed: chr(), ord(), .encode(), .decode() - these are legitimate for string/encoding problems
            "base64",  # Base64 encoding bypass attempts (keep this - not common in intro problems)
        ]

        for pattern in suspicious_patterns:
            if pattern in user_code:
                logger.warning(f"Suspicious pattern detected: {pattern}")
                raise ValueError(f"Suspicious code pattern detected: {pattern}")

    def _create_test_runner(
        self, user_code: str, function_name: str, test_cases: list[dict]
    ) -> str:
        """Create the script that calls the function once per test case.

        The script gets the user's code and the test INPUTS only. Expected
        outputs and the comparison stay on the host (``test_grading``), so
        nothing in the container knows what the right answers are.
        """
        all_inputs = [test_case.get("inputs", []) for test_case in test_cases]
        values = {
            "FUNCTION_NAME": function_name,
            "ALL_INPUTS": repr(all_inputs),
            "RESULT_MARKER": repr(RESULT_MARKER),
            "MAX_RESULT_BYTES": str(MAX_RESULT_BYTES),
            "MAX_ERROR_CHARS": str(MAX_ERROR_CHARS),
        }
        # One pass, so text inside the inputs is never taken for a placeholder.
        footer = re.sub(
            r"__(" + "|".join(values) + r")__",
            lambda match: values[match.group(1)],
            _RUNNER_FOOTER,
        )
        return f"{_RUNNER_HEADER}\n# User's code\n{user_code}\n{footer}"

    def _execute_in_container(self, code: str) -> dict:
        """Execute code in a Docker container with pooling support."""

        # Use pooled container if enabled
        if self.pool_enabled:
            return self._execute_in_pooled_container(code)
        else:
            return self._execute_in_new_container(code)

    def _execute_in_pooled_container(self, code: str) -> dict:
        """Execute code in a pooled container."""
        # Check if Docker is available
        if not self._docker_available:
            logger.warning("Docker unavailable, attempting fallback to new container")
            return self._execute_in_new_container(code)

        container = None

        try:
            # Get container from pool
            container = self._get_container_from_pool()
            if not container:
                # Nothing has run yet, so a fresh container is a safe fallback
                logger.warning(
                    "Failed to get pooled container, falling back to new container"
                )
                return self._execute_in_new_container(code)

            # Execute code in the container with enforced timeout
            try:
                # CRITICAL FIX: Use GeventTimeout instead of ThreadPoolExecutor
                # Previously: ThreadPoolExecutor caused deadlocks with gevent workers
                # Now: Gevent-native timeout is cooperative and deadlock-free
                try:
                    with GeventTimeout(self.max_execution_time):
                        exec_result = container.exec_run(
                            cmd=["python", "-c", code],
                            stdout=True,
                            stderr=True,
                            user="sandbox",
                            workdir="/sandbox",
                            environment={
                                "PYTHONDONTWRITEBYTECODE": "1",
                                "PYTHONUNBUFFERED": "1",
                                "PYTHONNOUSERSITE": "1",
                            },
                            demux=False,
                        )
                except GeventTimeout:
                    # Timeout exceeded - kill the container
                    logger.warning(
                        f"Execution exceeded {self.max_execution_time}s timeout"
                    )
                    try:
                        container.kill()
                    except Exception:
                        pass
                    self._discard_container(container)
                    return {
                        "success": False,
                        "output": "",
                        "error": f"Code execution timed out after {self.max_execution_time} seconds",
                    }

                # Parse result with output size limit
                MAX_OUTPUT_SIZE = 1024 * 1024  # 1MB
                exit_code = exec_result.exit_code

                if exec_result.output:
                    output_bytes = exec_result.output
                    if len(output_bytes) > MAX_OUTPUT_SIZE:
                        # Truncate output
                        output = output_bytes[:MAX_OUTPUT_SIZE].decode(
                            "utf-8", errors="ignore"
                        )
                        output += (
                            f"\n\n... (output truncated at {MAX_OUTPUT_SIZE} bytes)"
                        )
                        logger.warning(
                            f"Output truncated: {len(output_bytes)} bytes > {MAX_OUTPUT_SIZE} bytes"
                        )
                    else:
                        output = output_bytes.decode("utf-8", errors="ignore")
                else:
                    output = ""

                if exit_code == 0:
                    result = {"success": True, "output": output, "error": None}
                else:
                    result = {
                        "success": False,
                        "output": "",
                        "error": output if output else "Code execution failed",
                    }

                # Return container to pool
                self._return_container_to_pool(container)
                return result

            except Exception as e:
                logger.error(f"Error executing in pooled container: {e}")
                # Container might be compromised, remove it
                self._discard_container(container)

                # No fallback to a new container here. exec_run can fail after
                # the code has started (a dropped connection, the container
                # dying mid-run), and running it again would execute the
                # student's code twice.
                return {
                    "success": False,
                    "output": "",
                    "error": SANDBOX_ERROR_MESSAGE,
                    "error_type": SANDBOX_ERROR_TYPE,
                }

        except Exception as e:
            logger.error(f"Unexpected error in pooled execution: {e}")
            if container:
                self._discard_container(container)
            return {
                "success": False,
                "output": "",
                "error": "Unexpected execution error",
            }

    def _execute_in_new_container(self, code: str) -> dict:
        """Execute code in a new Docker container (original implementation)."""

        # Container configuration with security restrictions
        container_config = {
            "image": self.docker_image,
            "command": ["python", "-c", code],
            "detach": True,
            "network_mode": "none",  # No network access
            "mem_limit": self.max_memory,
            "memswap_limit": self.max_memory,  # Prevent swap usage
            "cpu_quota": self.max_cpu_percent
            * 1000,  # Convert percentage to microseconds
            "cpu_period": 100000,  # 100ms period
            "cpu_shares": 128,  # Low priority (default 1024) - deprioritize under contention
            "pids_limit": 50,  # Limit number of processes
            "read_only": True,  # Read-only root filesystem
            "privileged": False,  # Explicit non-privileged mode
            "cap_drop": ["ALL"],  # Drop all Linux capabilities
            "security_opt": ["no-new-privileges"],  # Prevent privilege escalation
            "user": "1000:1000",  # Run as non-root user
            "working_dir": "/sandbox",
            # nosec B108: tmpfs paths are intentional for Docker sandbox isolation
            "tmpfs": {  # nosec B108
                "/tmp": "size=10M,mode=1777",  # Limited temp space
                "/sandbox": "size=1M,mode=755",  # Tiny working directory
            },
            "environment": {
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTHONNOUSERSITE": "1",
            },
            "ulimits": (
                [docker.types.Ulimit(name="nofile", soft=64, hard=64)] if docker else []
            ),
        }

        container = None
        try:
            # Create and start container
            container = self.docker_client.containers.create(**container_config)
            container.start()

            # Wait for completion with timeout. docker-py enforces it as the
            # HTTP read timeout of the wait call, so running out of time
            # surfaces as a requests exception, not as a Docker APIError. The
            # finally block below removes (and thereby kills) the container.
            try:
                exit_code = container.wait(timeout=self.max_execution_time)
            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
            ) as wait_error:
                if not _is_read_timeout(wait_error):
                    raise
                logger.warning(f"Execution exceeded {self.max_execution_time}s timeout")
                return {
                    "success": False,
                    "output": "",
                    "error": f"Code execution timed out after {self.max_execution_time} seconds",
                }

            # Get output with size limit
            MAX_OUTPUT_SIZE = 1024 * 1024  # 1MB
            logs_bytes = container.logs(stdout=True, stderr=True)

            if len(logs_bytes) > MAX_OUTPUT_SIZE:
                # Truncate output
                logs = logs_bytes[:MAX_OUTPUT_SIZE].decode("utf-8", errors="ignore")
                logs += f"\n\n... (output truncated at {MAX_OUTPUT_SIZE} bytes)"
                logger.warning(
                    f"Output truncated: {len(logs_bytes)} bytes > {MAX_OUTPUT_SIZE} bytes"
                )
            else:
                logs = logs_bytes.decode("utf-8", errors="ignore")

            # Check exit code
            if exit_code["StatusCode"] == 0:
                return {"success": True, "output": logs, "error": None}
            else:
                # Execution failed
                return {
                    "success": False,
                    "output": "",
                    "error": logs if logs else "Code execution failed",
                }

        except ContainerError as e:
            logger.error(f"Container execution error: {e}")
            return {"success": False, "output": "", "error": str(e)}
        except APIError as e:
            logger.error(f"Docker API error: {e}")
            return {"success": False, "output": "", "error": "Docker execution error"}
        except Exception as e:
            logger.error(f"Unexpected error during Docker execution: {e}")
            return {
                "success": False,
                "output": "",
                "error": "Unexpected execution error",
            }
        finally:
            # Clean up container
            if container:
                try:
                    container.remove(force=True)
                except Exception as e:
                    logger.warning(f"Failed to remove container: {e}")

    def _log_execution(self, user_id: str, code: str, result: dict):
        """Log code execution for security audit."""
        code_hash = hashlib.sha256(code.encode()).hexdigest()

        log_entry = {
            "timestamp": timezone.now().isoformat(),
            "user_id": user_id,
            "code_hash": code_hash,
            "success": result.get("success", False),
            "error": result.get("error"),
        }

        logger.info(f"Code execution: {json.dumps(log_entry)}")

        # Check for suspicious patterns and alert if needed
        suspicious_keywords = ["system", "popen", "socket", "eval", "exec"]
        if any(keyword in code.lower() for keyword in suspicious_keywords):
            logger.warning(
                f"Suspicious code pattern detected for user {user_id}, hash: {code_hash}"
            )
