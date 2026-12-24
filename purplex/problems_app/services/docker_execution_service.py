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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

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

from ..languages import (
    DEFAULT_LANGUAGE,
    Language,
    SandboxJob,
    get_language,
)
from ..languages.base import ORACLE_RESULT_TOO_LARGE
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
# any state, zombies included), no System V IPC object exists, the writable
# directories are empty and /sandbox is back to mode 755 and owned by the
# sandbox user.
# Anything else means the container must be destroyed.
POOL_CLEANUP_SCRIPT = (
    f"KEEPALIVE_MARKER = {POOL_KEEPALIVE_MARKER.encode()!r}"
    + """
import os
import shutil
import signal
import stat
import sys
import time

# Everything outside the read-only root filesystem that a run may write to.
WRITABLE_DIRS = ('/tmp', '/sandbox', '/dev/shm', '/dev/mqueue')
# Writable directories owned by the sandbox user, so a run can change their
# mode; each must be back to this mode, and still ours, after a reset. The
# others are root's (mode 1777) and out of a run's reach.
OWNED_DIR_MODES = {'/sandbox': 0o755}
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
    # undeletable; take them back before deleting. That includes the top
    # directory itself where it belongs to the sandbox user (/sandbox): a run
    # that empties it and makes it read-only would otherwise break every
    # later run that writes its sources there.
    if top in OWNED_DIR_MODES:
        try:
            os.chmod(top, OWNED_DIR_MODES[top])
        except OSError:
            pass  # Caught by the mode check below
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
        if top in OWNED_DIR_MODES:
            st = os.stat(top)
            if (stat.S_IMODE(st.st_mode) != OWNED_DIR_MODES[top]
                    or st.st_uid != os.getuid()):
                fail(7, top + ' has mode ' + oct(stat.S_IMODE(st.st_mode))
                     + ' and owner ' + str(st.st_uid))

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


# --- Compiled-language driver --------------------------------------------------
#
# Java and C jobs do not run as `python -c <runner>`. The container runs
#     python -I -c SANDBOX_DRIVER_SCRIPT <manifest-json> <student-src> <harness-src>
# The driver writes both sources into its working directory (/sandbox),
# compiles them with the compile timeout, runs the program with the run
# timeout and prints exactly one framed line: the result line described above,
# or, when compilation failed or timed out,
#     COMPILE_ERROR_MARKER + JSON string (paths stripped, truncated)
# or, when the sources could not be written (the sandbox is broken, nothing
# was compiled or run), SANDBOX_FAULT_MARKER + JSON string as the first line
# of the output. The host never grades such a run.
# The manifest carries commands, file names, timeouts, the run mode and an
# optional address-space limit. Like the Python runner, it never carries
# expected outputs.
#
# Run modes (languages.RunMode):
# - "single": one process runs every test and prints the result line itself.
#   The driver takes the last result line the program printed and prints it
#   again; anything else the program printed is dropped. Same trust model as
#   the Python runner: student code can forge a line, which claims only
#   actual values. The program also prints each test's record as soon as the
#   test finishes, on its own line: RECORD_MARKER + {"index": int, "value"
#   or "error"}. When the program ends without a result line (it timed out
#   or crashed), the driver reports the records it received, and the tests
#   without one get the reason; after a timeout, the first test without a
#   record is the one that ran out of time and the rest are reported as not
#   run. Such a line claims only an actual value too.
# - "per_test": one process per test, started with the test index as its
#   last argument. It writes that test's record ({"value": ...} or
#   {"error": str}) to file descriptor 3. A crash, a timeout or a missing
#   record becomes an error record for that test only.
#
# Every process starts in its own process group, and the driver kills that
# group when the process ends or runs out of time, so a finished run leaves
# nothing behind for the pool reset to fight with. A process that leaves its
# group (setsid) escapes that kill; the pool reset still removes it.
#
# Every process the driver starts gets a core-file size limit of 0, so a crash
# writes no core dump. When the manifest's "address_space_limit" is set (C),
# each run process also gets that address-space limit (RLIMIT_AS, soft and
# hard): a memory bomb makes its own allocations fail instead of pushing the
# container to its memory limit, where the kernel may kill the driver. Java
# sets none; the JVM reserves far more address space than it uses.
#
# Oracle calls (languages.RunMode.CALL) use the same driver for one ungraded
# call of an instructor's reference solution:
# - The arguments are in the manifest ("input") and are fed to the program's
#   standard input. They are data for the program, never source or a command.
# - The program writes its record to file descriptor 3, as in "per_test", and
#   a record may also carry "error_type".
# - After a successful compile, and before the program starts, the driver
#   prints ARCHIVE_MARKER + the compiled files (base64 of a gzipped tar) as
#   the first line of the output. Larger ones than MAX_ARCHIVE_CHARS are not
#   printed; such a program is compiled again on every call.
# - The sources (the reference solution is the answer to the problem) are gone
#   before the program starts: the driver deletes the files and replaces
#   itself, because /proc shows a process's arguments to its children.
# - With "use_archive" in the manifest, such an archive is the last argument
#   and is unpacked instead of writing sources and compiling. One that cannot
#   be used gives ARCHIVE_FAULT_MARKER as the first line, and nothing runs.
COMPILE_ERROR_MARKER = "__PURPLEX_COMPILE_ERROR__:"
RECORD_MARKER = "__PURPLEX_TEST_RECORD__:"
SANDBOX_FAULT_MARKER = "__PURPLEX_SANDBOX_FAULT__:"
ARCHIVE_MARKER = "__PURPLEX_ARCHIVE__:"
ARCHIVE_FAULT_MARKER = "__PURPLEX_ARCHIVE_FAULT__:"

# Limits on an archive of compiled files: its text (it travels as one argv
# string), its unpacked size and its number of files.
MAX_ARCHIVE_CHARS = 120 * 1024
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_ARCHIVE_FILES = 64

# Linux caps one argv string at 128 KiB, its terminating NUL included.
MAX_ARG_BYTES = 128 * 1024 - 1

# Compiler output shown to the student is cut to this many lines / characters.
MAX_COMPILE_ERROR_LINES = 40
MAX_COMPILE_ERROR_CHARS = 4096

SANDBOX_DRIVER_SCRIPT = (
    f"RESULT_MARKER = {RESULT_MARKER!r}\n"
    f"COMPILE_ERROR_MARKER = {COMPILE_ERROR_MARKER!r}\n"
    f"RECORD_MARKER = {RECORD_MARKER!r}\n"
    f"SANDBOX_FAULT_MARKER = {SANDBOX_FAULT_MARKER!r}\n"
    f"MAX_RESULT_BYTES = {MAX_RESULT_BYTES}\n"
    f"MAX_ERROR_CHARS = {MAX_ERROR_CHARS}\n"
    f"MAX_COMPILE_ERROR_LINES = {MAX_COMPILE_ERROR_LINES}\n"
    f"MAX_COMPILE_ERROR_CHARS = {MAX_COMPILE_ERROR_CHARS}\n"
    f"ARCHIVE_MARKER = {ARCHIVE_MARKER!r}\n"
    f"ARCHIVE_FAULT_MARKER = {ARCHIVE_FAULT_MARKER!r}\n"
    f"MAX_ARCHIVE_CHARS = {MAX_ARCHIVE_CHARS}\n"
    f"MAX_ARCHIVE_BYTES = {MAX_ARCHIVE_BYTES}\n"
    f"MAX_ARCHIVE_FILES = {MAX_ARCHIVE_FILES}\n"
    f"ORACLE_RESULT_TOO_LARGE = {ORACLE_RESULT_TOO_LARGE!r}\n"
    + r"""
import fcntl
import json
import os
import resource
import selectors
import signal
import subprocess
import sys
import time

RESULT_MARKER_BYTES = RESULT_MARKER.encode()
RECORD_MARKER_BYTES = RECORD_MARKER.encode()
READ_CHUNK = 65536
# A line longer than this cannot be a usable result line and is dropped.
LINE_CAP = MAX_RESULT_BYTES + 65536
# Kept for messages: the start of all output (compiler errors come first) and
# the end of the lines that are not result lines (a crash reason comes last).
HEAD_BYTES = 16384
TAIL_BYTES = 4096
# Longest record a per-test process may write to fd 3.
RECORD_CAP = MAX_RESULT_BYTES
# How long output may stay open after the process exited: a background
# process that left the process group can hold the pipe forever.
EXIT_GRACE_SECONDS = 0.2
POLL_SECONDS = 0.05
# Reads of output still in the pipe when a process runs out of time; more
# than a pipe buffer holds.
DRAIN_READS = 16
NOT_RUN_MESSAGE = 'Not run: the time limit was reached'
RECORD_FD = 3
WORKDIR = os.getcwd()


def clean_text(data):
    # Paths would only show where the sandbox keeps its files.
    return data.decode('utf-8', 'replace').replace(WORKDIR + '/', '')


class Output:
    # Scans a process's output for the last result line without holding
    # more than one line of it in memory, and keeps the per-test records
    # (RECORD_MARKER lines) for test indexes below record_count, at most
    # MAX_RESULT_BYTES of them in all.

    def __init__(self, record_count=0):
        self.head = bytearray()
        self.tail = bytearray()
        self.line = bytearray()
        self.dropping = False
        self.result = None
        self.oversized = False
        self.record_count = record_count
        self.records = {}
        self.record_bytes = 0

    def feed(self, data):
        if len(self.head) < HEAD_BYTES:
            self.head += data[:HEAD_BYTES - len(self.head)]
        start = 0
        while start < len(data):
            newline = data.find(b'\n', start)
            end = len(data) if newline < 0 else newline
            if not self.dropping:
                self.line += data[start:end]
                if len(self.line) > LINE_CAP:
                    if self.line.startswith(RESULT_MARKER_BYTES):
                        self.result = None
                        self.oversized = True
                    else:
                        self.keep(bytes(self.line[:TAIL_BYTES]))
                    self.line.clear()
                    self.dropping = True
            if newline < 0:
                return
            if not self.dropping:
                self.finish(bytes(self.line))
            self.line.clear()
            self.dropping = False
            start = newline + 1

    def close(self):
        if not self.dropping and self.line:
            self.finish(bytes(self.line))
        self.line.clear()

    def finish(self, line):
        if line.startswith(RESULT_MARKER_BYTES):
            self.result = line[len(RESULT_MARKER_BYTES):]
            self.oversized = False
        elif line.startswith(RECORD_MARKER_BYTES):
            self.keep_record(line[len(RECORD_MARKER_BYTES):])
        else:
            self.keep(line)

    def keep_record(self, data):
        decoded = decode_json(data)
        if not isinstance(decoded, dict):
            return
        index = decoded.get('index')
        if type(index) is not int or not 0 <= index < self.record_count:
            return
        record = check_record(decoded)
        if record is None:
            return
        if 'value' in record:
            if self.record_bytes + len(data) > MAX_RESULT_BYTES:
                record = {'error': 'Result is too large to grade'}
            else:
                self.record_bytes += len(data)
        self.records[index] = record

    def keep(self, line):
        self.tail += line + b'\n'
        del self.tail[:-TAIL_BYTES]


class Finished:
    def __init__(self, output, status=None, timed_out=False, record=b'',
                 record_overflow=False, spawn_error=None):
        self.output = output
        self.status = status
        self.timed_out = timed_out
        self.record = record
        self.record_overflow = record_overflow
        self.spawn_error = spawn_error


def kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def limiter(address_space):
    # Runs in the child between fork and exec (the driver has one thread).
    def apply():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if address_space:
            resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    return apply


def input_file(text):
    # A file in memory: the program can read it at any pace, or not at all.
    # Moved to fd 10 and up: run() puts the record pipe on fd 3.
    low = os.memfd_create('input')
    f = open(fcntl.fcntl(low, fcntl.F_DUPFD_CLOEXEC, 10), 'w+b')
    os.close(low)
    f.write(text.encode('ascii'))
    f.seek(0)
    return f


def run(argv, deadline, with_record_fd=False, address_space=None,
        record_count=0, stdin=subprocess.DEVNULL):
    # Run argv until it exits or the deadline passes, then kill its group.
    record_read = None
    pass_fds = ()
    if with_record_fd:
        # Both ends are moved to 10 and up first, so that fd 3 is free for
        # the write end whatever numbers the pipe got.
        read_end, write_end = os.pipe()
        record_read = fcntl.fcntl(read_end, fcntl.F_DUPFD_CLOEXEC, 10)
        moved_write = fcntl.fcntl(write_end, fcntl.F_DUPFD_CLOEXEC, 10)
        os.close(read_end)
        os.close(write_end)
        os.dup2(moved_write, RECORD_FD)
        os.close(moved_write)
        pass_fds = (RECORD_FD,)
    try:
        process = subprocess.Popen(
            argv,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=pass_fds,
            preexec_fn=limiter(address_space),
        )
    except OSError as error:
        if record_read is not None:
            os.close(record_read)
        return Finished(Output(), spawn_error=error.strerror or str(error))
    finally:
        if with_record_fd:
            os.close(RECORD_FD)

    output = Output(record_count)
    record = bytearray()
    record_overflow = False
    timed_out = False
    exited_at = None
    selector = selectors.DefaultSelector()
    stdout_fd = process.stdout.fileno()
    os.set_blocking(stdout_fd, False)
    selector.register(stdout_fd, selectors.EVENT_READ, 'output')
    if record_read is not None:
        os.set_blocking(record_read, False)
        selector.register(record_read, selectors.EVENT_READ, 'record')
    try:
        while True:
            now = time.monotonic()
            if exited_at is None and process.poll() is not None:
                exited_at = now
                kill_group(process.pid)
            if exited_at is None and now >= deadline:
                timed_out = True
                break
            if not selector.get_map():
                if exited_at is not None:
                    break
                try:
                    process.wait(timeout=max(deadline - now, 0))
                except subprocess.TimeoutExpired:
                    timed_out = True
                    break
                continue
            if exited_at is not None and (
                now - exited_at > EXIT_GRACE_SECONDS or now >= deadline
            ):
                break
            wait = min(max(deadline - now, 0), POLL_SECONDS)
            for key, _ in selector.select(wait):
                try:
                    data = os.read(key.fd, READ_CHUNK)
                except BlockingIOError:
                    continue
                if not data:
                    selector.unregister(key.fd)
                elif key.data == 'output':
                    output.feed(data)
                elif len(record) + len(data) <= RECORD_CAP:
                    record += data
                else:
                    record_overflow = True
    finally:
        kill_group(process.pid)
        if process.poll() is None:
            process.kill()
        status = process.wait()
        selector.close()
        if timed_out:
            # Records the process wrote just before the deadline.
            for _ in range(DRAIN_READS):
                try:
                    data = os.read(stdout_fd, READ_CHUNK)
                except OSError:
                    break
                if not data:
                    break
                output.feed(data)
        process.stdout.close()
        if record_read is not None:
            os.close(record_read)
    output.close()
    return Finished(output, status, timed_out, bytes(record), record_overflow)


def seconds(value):
    return '%g' % value


def last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ''


def describe(finished, run_timeout):
    # Why a test has no record, in words a student can act on.
    if finished.spawn_error is not None:
        message = 'Could not start the program: ' + finished.spawn_error
    elif finished.timed_out:
        message = 'Timed out after ' + seconds(run_timeout) + ' seconds'
    elif finished.status < 0:
        try:
            name = signal.Signals(-finished.status).name
        except ValueError:
            name = 'signal ' + str(-finished.status)
        message = 'Crashed (' + name + ')'
    else:
        if finished.status != 0:
            message = 'Exited with status ' + str(finished.status)
        else:
            message = 'Finished without reporting a result'
        detail = last_line(clean_text(bytes(finished.output.tail)))
        if detail:
            message += ': ' + detail
    return message[:MAX_ERROR_CHARS]


def errors_for_all(count, message):
    return [{'index': index, 'error': message} for index in range(count)]


def decode_json(data):
    try:
        return json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError):
        return None


def parse_record(data):
    return check_record(decode_json(data))


def check_record(record):
    if not isinstance(record, dict):
        return None
    error = record.get('error')
    if isinstance(error, str):
        return {'error': error[:MAX_ERROR_CHARS]}
    if error is None and 'value' in record:
        return {'value': record['value']}
    return None


def run_single(manifest, count, deadline, run_timeout):
    finished = run(
        manifest['run'], deadline,
        address_space=manifest.get('address_space_limit'),
        record_count=count,
    )
    if finished.output.oversized:
        return errors_for_all(count, 'Result is too large to grade')
    payload = None
    if finished.output.result is not None:
        payload = decode_json(finished.output.result)
    if isinstance(payload, list):
        return [record for record in payload if isinstance(record, dict)]
    # No result line: keep the records of the tests that finished.
    records = []
    message = describe(finished, run_timeout)
    for index in range(count):
        record = finished.output.records.get(index)
        if record is None:
            record = {'error': message}
            if finished.timed_out:
                message = NOT_RUN_MESSAGE
        records.append(dict(record, index=index))
    return records


def run_per_test(manifest, count, deadline, run_timeout):
    records = []
    for index in range(count):
        if time.monotonic() >= deadline:
            records.append({'index': index, 'error': NOT_RUN_MESSAGE})
            continue
        argv = list(manifest['run']) + [str(index)]
        finished = run(
            argv, deadline, with_record_fd=True,
            address_space=manifest.get('address_space_limit'),
        )
        if finished.record_overflow:
            record = {'error': 'Result is too large to grade'}
        else:
            record = parse_record(finished.record)
        if record is None:
            record = {'error': describe(finished, run_timeout)}
        record['index'] = index
        records.append(record)
    return records


def failure_type(finished):
    # The error_type of a call that ended without a record.
    if finished.spawn_error is not None:
        return 'SandboxError'
    if finished.timed_out:
        return 'Timeout'
    if finished.status < 0:
        try:
            return signal.Signals(-finished.status).name
        except ValueError:
            return 'signal ' + str(-finished.status)
    return 'SystemExit'


def run_call(manifest, deadline, run_timeout):
    with input_file(manifest['input']) as stdin:
        finished = run(
            manifest['run'], deadline, with_record_fd=True,
            address_space=manifest.get('address_space_limit'), stdin=stdin,
        )
    decoded = decode_json(finished.record)
    record = check_record(decoded)
    if finished.record_overflow:
        record = None
    elif record is None:
        record = {'error': describe(finished, run_timeout),
                  'error_type': failure_type(finished)}
    elif 'error' in record and isinstance(decoded.get('error_type'), str):
        record['error_type'] = decoded['error_type'][:MAX_ERROR_CHARS]
    line = json.dumps([dict(record or {}, index=0)], separators=(',', ':'))
    if record is None or len(line) > MAX_RESULT_BYTES:
        line = json.dumps([{'index': 0, 'error': ORACLE_RESULT_TOO_LARGE,
                            'error_type': 'SerializationError'}])
    emit(RESULT_MARKER + line)


def valid_name(name):
    # One path component, made of characters compilers put in file names.
    return (0 < len(name) <= 255 and name not in ('.', '..')
            and all(c.isascii() and (c.isalnum() or c in '._$-') for c in name))


def pack_archive(sources):
    # The files the compiler wrote, or None when they do not fit the limits.
    import base64
    import io
    import stat
    import tarfile
    names = sorted(set(os.listdir('.')) - set(sources))
    sizes = []
    for name in names:
        info = os.lstat(name)
        if not valid_name(name) or not stat.S_ISREG(info.st_mode):
            return None
        sizes.append(info.st_size)
    if not names or len(names) > MAX_ARCHIVE_FILES or sum(sizes) > MAX_ARCHIVE_BYTES // 2:
        return None
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w:gz', format=tarfile.USTAR_FORMAT) as tar:
        for name, size in zip(names, sizes):
            member = tarfile.TarInfo(name)
            member.size = size
            member.mode = 0o700 if os.access(name, os.X_OK) else 0o600
            with open(name, 'rb') as f:
                tar.addfile(member, f)
    text = base64.b64encode(data.getvalue()).decode('ascii')
    return text if len(text) <= MAX_ARCHIVE_CHARS else None


def unpack_archive(text):
    # Writes the archive's files into the working directory. Raises on
    # anything but a few plain files of bounded size with plain names.
    import base64
    import io
    import tarfile
    import zlib
    inflater = zlib.decompressobj(31)  # 31: gzip
    data = inflater.decompress(base64.b64decode(text, validate=True),
                               MAX_ARCHIVE_BYTES)
    if not inflater.eof:
        raise ValueError('incomplete, or too large')
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tar:
        for member in tar:
            count += 1
            if (count > MAX_ARCHIVE_FILES or member.type != tarfile.REGTYPE
                    or member.issparse() or not valid_name(member.name)
                    or not 0 <= member.size <= len(data)):
                raise ValueError('not allowed: ' + repr(member.name))
            # O_EXCL: never through a link and never over another file.
            fd = os.open(member.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                         0o700 if member.mode & 0o100 else 0o600)
            with open(fd, 'wb') as f:
                f.write(tar.extractfile(member).read())
    if count == 0:
        raise ValueError('empty')


def emit(line):
    # Leading newline: the last output may not have ended its line.
    sys.stdout.write('\n' + line + '\n')
    sys.stdout.flush()


def emit_results(records):
    line = json.dumps(records)
    if len(line) > MAX_RESULT_BYTES:
        line = json.dumps([
            record if 'error' in record
            else {'index': record.get('index'),
                  'error': 'Result is too large to grade'}
            for record in records
        ])
    emit(RESULT_MARKER + line)


def emit_compile_error(text):
    lines = text.strip().splitlines()
    truncated = len(lines) > MAX_COMPILE_ERROR_LINES
    text = '\n'.join(lines[:MAX_COMPILE_ERROR_LINES])
    if len(text) > MAX_COMPILE_ERROR_CHARS:
        text = text[:MAX_COMPILE_ERROR_CHARS]
        truncated = True
    if truncated:
        text += '\n... (truncated)'
    emit(COMPILE_ERROR_MARKER + json.dumps(text))


def write_source(name, source):
    if (not isinstance(name, str) or name in ('', '.', '..') or '/' in name
            or '\0' in name):
        raise SystemExit('invalid file name in manifest: ' + repr(name))
    with open(name, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(source)


def prepare(manifest):
    # Writes the sources and compiles them. False: reported, nothing to run.
    try:
        write_source(manifest['student_file'], sys.argv[2])
        write_source(manifest['harness_file'], sys.argv[3])
    except OSError as error:
        # Nothing of this run has started yet, so this is the first line of
        # the output: the working directory is unusable, not the code wrong.
        emit(SANDBOX_FAULT_MARKER + json.dumps(
            'could not write sources: ' + type(error).__name__
        ))
        return False

    compile_argv = manifest.get('compile')
    if compile_argv:
        compile_timeout = manifest['compile_timeout']
        finished = run(compile_argv, time.monotonic() + compile_timeout)
        if finished.spawn_error is not None:
            emit_compile_error(
                'Could not start the compiler: ' + finished.spawn_error
            )
            return False
        if finished.timed_out:
            emit_compile_error(
                'Compilation timed out after ' + seconds(compile_timeout)
                + ' seconds'
            )
            return False
        if finished.status != 0:
            text = clean_text(bytes(finished.output.head))
            emit_compile_error(
                text if text.strip()
                else 'Compilation failed (exit status '
                + str(finished.status) + ')'
            )
            return False
    return True


def forget_sources(manifest):
    # Start this script again, without the sources it was given.
    for name in (manifest['student_file'], manifest['harness_file']):
        os.unlink(name)
    sys.stdout.flush()
    before = len(sys.orig_argv) - len(sys.argv) + 1
    os.execv(sys.executable, [
        *sys.orig_argv[:before],
        json.dumps(dict(manifest, is_compiled=True)), '', '',
    ])


def main():
    manifest = json.loads(sys.argv[1])
    count = int(manifest['test_count'])
    if manifest.get('is_compiled'):
        pass
    elif manifest.get('use_archive'):
        try:
            unpack_archive(sys.argv[4])
        except Exception as error:
            emit(ARCHIVE_FAULT_MARKER + json.dumps(type(error).__name__))
            return
    elif not prepare(manifest):
        return
    elif manifest['mode'] == 'call':
        # Before the program starts, so nothing it does can change them.
        archive = pack_archive((manifest['student_file'], manifest['harness_file']))
        if archive is not None:
            emit(ARCHIVE_MARKER + archive)
        forget_sources(manifest)

    run_timeout = manifest['run_timeout']
    deadline = time.monotonic() + run_timeout
    if manifest['mode'] == 'single':
        records = run_single(manifest, count, deadline, run_timeout)
    elif manifest['mode'] == 'per_test':
        records = run_per_test(manifest, count, deadline, run_timeout)
    elif manifest['mode'] == 'call':
        run_call(manifest, deadline, run_timeout)
        return
    else:
        raise SystemExit('unknown run mode: ' + repr(manifest['mode']))
    emit_results(records)


main()
"""
)

# Time the host allows a compiled job on top of its compile and run timeouts:
# the driver's own start-up, writing the sources and killing what ran.
COMPILED_JOB_MARGIN_SECONDS = 2

# Runs a Python script (the oracle's child script) as a child process with its
# request on standard input, as oracle_sandbox._execute_child does on the host:
# a fresh interpreter, an empty environment, its own process group, a
# wall-clock limit that kills the group. Its first line of output is
#     CHILD_EXIT_MARKER + "<exit code> <timed out: 0 or 1> <stderr, in hex>"
# and the child's standard output follows, so the host reads the outcome with
# the same code for both transports. The child is not PID 1 even in a one-off
# container: PID 1 would ignore the signal of the CPU limit.
#     python -I -S -c CHILD_LAUNCHER_SCRIPT <timeout> <request> <script> <args...>
# It starts for every probe under the container's CPU quota, where importing
# subprocess, signal and json costs about 0.1 s; hence only built-in modules.
CHILD_EXIT_MARKER = "__PURPLEX_CHILD_EXIT__:"
CHILD_LAUNCHER_SCRIPT = (
    f"CHILD_EXIT_MARKER = {CHILD_EXIT_MARKER!r}"
    + """
import os
import sys
import time

SIGKILL = 9
POLL_SECONDS = 0.002

timeout = float(sys.argv[1])
# In memory, so neither side can block on a full pipe.
streams = [open(os.memfd_create(name), 'w+b') for name in ('in', 'out', 'err')]
streams[0].write(sys.argv[2].encode('ascii'))
streams[0].seek(0)

deadline = time.monotonic() + timeout
pid = os.fork()
if pid == 0:
    os.setsid()
    for target, stream in enumerate(streams):
        os.dup2(stream.fileno(), target)
    os.execve(sys.executable,
              [sys.executable, '-I', '-S', '-c', *sys.argv[3:]], {})

timed_out = False
while True:
    ended, status = os.waitpid(pid, os.WNOHANG)
    if ended:
        break
    if time.monotonic() >= deadline:
        timed_out = True
        try:
            os.killpg(pid, SIGKILL)
        except OSError:
            os.kill(pid, SIGKILL)
        ended, status = os.waitpid(pid, 0)
        break
    time.sleep(POLL_SECONDS)

out, err = streams[1:]
out.seek(0)
err.seek(0, os.SEEK_END)
err.seek(max(0, err.tell() - 500))
head = '%s%d %d %s\\n' % (CHILD_EXIT_MARKER, os.waitstatus_to_exitcode(status),
                          timed_out, err.read().hex())
sys.stdout.buffer.write(head.encode('ascii') + out.read())
"""
)

# Time the host allows a Python child on top of its own wall-clock limit.
CHILD_MARGIN_SECONDS = 2

# Largest output kept from a graded run, and from an oracle call, whose first
# line (an archive, or the child's exit) comes on top of a full-size result.
MAX_OUTPUT_SIZE = 1024 * 1024
MAX_CALL_OUTPUT_SIZE = MAX_RESULT_BYTES + MAX_ARCHIVE_CHARS + 16 * 1024

# How an execution result words running into the host's time limit.
HOST_TIMEOUT_ERROR = "Code execution timed out after"

# Largest Java/C source accepted for a run.
MAX_COMPILED_SOURCE_BYTES = 64 * 1024

# runner_key of the language this service runs itself (python -c <runner>).
PYTHON_RUNNER_KEY = "python"


def parse_result_records(
    output: str, test_count: int, *, with_error_type: bool = False
) -> dict[int, dict] | None:
    """Read the runner's result line from sandbox output.

    Everything in ``output`` is untrusted. Only the last line that starts with
    the marker is considered (stderr is merged into the output, so warnings or
    atexit output may follow it), and it must be a framed JSON list. Taking
    the last marker line instead of the last line gives a forger nothing: a
    forged line can only claim actual values, which are graded against
    expected outputs the container never sees. Each usable record names a test index in
    range and carries either a ``value`` or a string ``error``; other keys are
    ignored, malformed records are skipped, and the last record for an index
    wins. ``with_error_type`` (oracle calls) also keeps the string
    ``error_type`` of an error record.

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
            error_type = record.get("error_type")
            if with_error_type and isinstance(error_type, str):
                records[index]["error_type"] = error_type
        elif error is None and "value" in record:
            records[index] = {"value": record["value"]}
    return records


def parse_compile_error(output: str) -> str | None:
    """Read the driver's compile-error line from sandbox output.

    Only consulted when the output has no result line. Like the result line
    it is untrusted: the last line that starts with the marker must carry a
    JSON string, and the message is cut to the same limits the driver
    applies.

    Returns:
        The compiler's message, or None when there is no well-formed
        compile-error line.
    """
    lines = [
        line for line in output.splitlines() if line.startswith(COMPILE_ERROR_MARKER)
    ]
    if not lines:
        return None
    try:
        message = json.loads(lines[-1][len(COMPILE_ERROR_MARKER) :])
    except (ValueError, RecursionError):
        return None
    if not isinstance(message, str):
        return None
    # One more line and a few more characters than the driver keeps, for
    # its "... (truncated)" note.
    kept = message.splitlines()[: MAX_COMPILE_ERROR_LINES + 1]
    return "\n".join(kept)[: MAX_COMPILE_ERROR_CHARS + 32].strip() or None


def _first_line(output: str) -> str:
    """The first non-blank line of sandbox output.

    What the driver prints there, it prints before any code of the run was
    started, so nothing the run prints can stand in for it.
    """
    for line in output.splitlines():
        if line.strip():
            return line
    return ""


def has_sandbox_fault(output: str) -> bool:
    """True if the driver reported that it could not write the sources.

    Only the first non-blank line counts (see ``_first_line``).
    """
    return _first_line(output).startswith(SANDBOX_FAULT_MARKER)


_ARCHIVE_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")


def is_archive(text: str) -> bool:
    """True if ``text`` has the form and size of an archive of compiled files."""
    return len(text) <= MAX_ARCHIVE_CHARS and _ARCHIVE_RE.fullmatch(text) is not None


def parse_archive(output: str) -> str | None:
    """The compiled files the driver printed, or None.

    Only the first non-blank line counts (see ``_first_line``).
    """
    line = _first_line(output)
    if not line.startswith(ARCHIVE_MARKER):
        return None
    archive = line[len(ARCHIVE_MARKER) :]
    return archive if is_archive(archive) else None


class ArgumentTooLargeError(ValueError):
    """A run's code or input does not fit in one argument of its command."""


@dataclass(frozen=True)
class CallResult:
    """What came of one oracle call in the sandbox (``run_call``).

    Exactly one of the first four fields says how it ended.

    Attributes:
        record: ``{"value": ...}`` or ``{"error": str, "error_type": str}``
            (``error_type`` may be missing), as the harness reported it.
        compile_error: The compiler's message. It may quote the source.
        archive_rejected: The given archive could not be used; nothing ran.
        sandbox_error: The sandbox broke; what happened, for the log.
        archive: The compiled files, when this call compiled them.
    """

    record: dict[str, Any] | None = None
    compile_error: str | None = None
    archive_rejected: bool = False
    sandbox_error: str | None = None
    archive: str | None = None


_CHILD_EXIT_RE = re.compile(
    re.escape(CHILD_EXIT_MARKER)
    + r"(?P<code>-?\d+) (?P<timed_out>[01]) (?P<stderr>[0-9a-f]*)"
)


@dataclass(frozen=True)
class ChildExit:
    """How a Python child process ended (``run_python_child``)."""

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def _strip_result_lines(text: str) -> str:
    """Drop result lines from output shown as an error message."""
    kept = [line for line in text.splitlines() if not line.startswith(RESULT_MARKER)]
    return "\n".join(kept).strip() or "Code execution failed"


_HOST_TIMEOUT_RE = re.compile(rf"{re.escape(HOST_TIMEOUT_ERROR)} [\d.]+ seconds")
# A traceback (or a syntax error's first line) that opens the output, so the
# code printed nothing before it.
_TRACEBACK_START_RE = re.compile(
    r'Traceback \(most recent call last\):|File "<string>", line \d+'
)
_TEST_LOOP_RE = re.compile(r"in _purplex_run_tests\b|^\s*_purplex_run_tests\(", re.M)


def _stopped_before_tests(error: str) -> bool:
    """True if a failed run's error text cannot hold a test's input.

    That is the host's own timeout message, or a traceback from loading the
    code (a syntax error, an undefined name at module level). Any other output
    of a failed run may carry what the code printed while it was called with
    the tests' inputs, hidden ones included.
    """
    if _HOST_TIMEOUT_RE.fullmatch(error):
        return True
    return (
        _TRACEBACK_START_RE.match(error) is not None
        and _TEST_LOOP_RE.search(error) is None
    )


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
        # Compiled languages only: the compile step gets its own budget, on
        # top of MAX_EXECUTION_TIME for running the tests.
        self.compile_timeout = security_config.get("COMPILE_TIMEOUT", 10)
        self.max_memory = security_config.get("MAX_MEMORY", "256m")
        self.max_cpu_percent = security_config.get("MAX_CPU_PERCENT", 50)
        self.docker_image = security_config.get("DOCKER_IMAGE", "purplex/sandbox:2")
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
            # The id changes when an image is rebuilt under the same tag.
            self.image_id = self.docker_client.images.get(self.docker_image).id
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
            self.image_id = image.id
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

    def _container_kwargs(self) -> dict:
        """Security and resource options shared by every sandbox container.

        Pool and one-off containers are started from these, so the two kinds
        cannot drift apart. /sandbox is the working directory: the sandbox
        user owns it and may execute files in it (a compiled C program runs
        from there). /tmp stays noexec.
        """
        return {
            "network_mode": "none",  # No network access
            "mem_limit": self.max_memory,
            "memswap_limit": self.max_memory,  # Prevent swap usage
            "cpu_quota": self.max_cpu_percent * 1000,  # Percent to microseconds
            "cpu_period": 100000,  # 100ms period
            # Low priority (default 1024) - deprioritize under contention
            "cpu_shares": 128,
            "pids_limit": 50,  # Limit number of processes
            "read_only": True,  # Read-only root filesystem
            "privileged": False,  # Explicit non-privileged mode
            "cap_drop": ["ALL"],  # Drop all Linux capabilities
            "security_opt": ["no-new-privileges"],  # Prevent privilege escalation
            "user": "1000:1000",  # Run as non-root user
            "working_dir": "/sandbox",
            # nosec B108: tmpfs paths are intentional for Docker sandbox isolation
            "tmpfs": {  # nosec B108
                # Docker mounts tmpfs noexec unless "exec" is given.
                "/tmp": "size=10M,mode=1777",
                "/sandbox": "size=16M,mode=755,exec,uid=1000,gid=1000",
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

    def _create_pool_container(self):
        """Create a warm container for the pool."""
        container = None
        try:
            container = self.docker_client.containers.run(
                self.docker_image,
                command=["python", "-c", POOL_KEEPALIVE_SCRIPT],
                detach=True,
                labels={
                    POOL_LABEL: "true",
                    POOL_OWNER_LABEL: self._pool_owner,
                    POOL_OWNER_PIDNS_LABEL: self._owner_pidns,
                },
                auto_remove=False,  # Don't auto-remove, we'll manage lifecycle
                **self._container_kwargs(),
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
        language: str = DEFAULT_LANGUAGE,
        signature: str | None = None,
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
            language: Registry key of the code's programming language. Python
                runs as before; any other language goes to the sandbox runner
                registered on its ``Language`` entry.
            signature: The problem's canonical (``def``) function signature.
                Required for languages other than Python, whose runner needs
                the parameter and return types.

        Returns:
            Dict with test results matching the original service format. A call
            refused by the rate limit carries ``error_type == "rate_limited"``,
            a run the sandbox broke ``error_type == "sandbox_error"``. Neither
            is a verdict on the code: callers must not record them as grades.
            When a compiled language's runner rejects the signature or a
            test input (an authoring error), nothing runs and every test
            fails with that message. The same holds when the pre-flight
            check refuses the code (a forbidden import, or compiled code
            that never names the function).

        Raises:
            ValueError: ``language`` is not registered, has no sandbox runner
                yet, or needs a ``signature`` that was not given. Nothing ran.
        """
        user_id = self._rate_limit_identity(user_id)
        lang = get_language(language)
        build_job = self._sandbox_runner(lang, signature)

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
            if build_job is None:
                self._validate_code(user_code)
            else:
                self._validate_compiled_source(user_code, function_name)
        except ValueError as e:
            # Refused before it ran: every test fails with the reason, so the
            # feedback (which shows the rows) tells the student why.
            return test_grading.failed_run(
                test_cases, function_name, error=str(e), row_error=str(e)
            )

        if build_job is None:
            # Create test runner code
            test_runner = self._create_test_runner(user_code, function_name, test_cases)

            # Execute in Docker container
            result = self._execute_in_container(test_runner)
        else:
            # Inputs only: the runner never sees an expected output.
            all_inputs = [test_case.get("inputs", []) for test_case in test_cases]
            try:
                job = build_job(user_code, function_name, signature, all_inputs)
            except ValueError as e:
                # The problem's signature or test inputs do not fit the
                # language (an authoring error); nothing can run.
                message = f"These tests cannot be run in {lang.label}: {e}"
                # The message can quote the input that does not fit.
                return test_grading.failed_run(
                    test_cases,
                    function_name,
                    error=message,
                    row_error=message,
                    row_error_type=test_grading.RUN_STOPPED_ERROR_TYPE,
                )
            result = self._execute_argv(
                self._driver_argv(job, len(test_cases)),
                timeout=self.compile_timeout
                + self.max_execution_time
                + COMPILED_JOB_MARGIN_SECONDS,
            )

        # Log execution if enabled
        if self.log_executions:
            self._log_execution(user_id, user_code, result)

        explain = None
        if build_job is not None and lang.explain_compile_error is not None:

            def explain(message: str) -> str:
                return lang.explain_compile_error(message, signature)

        return self._grade_run(
            result,
            test_cases,
            function_name,
            compiled=build_job is not None,
            explain_compile_error=explain,
            format_value=lang.format_value if build_job is not None else None,
        )

    @staticmethod
    def _sandbox_runner(language: Language, signature: str | None):
        """The compiled-language runner for ``language``; None for Python.

        Raises:
            ValueError: the language has no runner registered yet, or a
                runner is registered but no signature was given.
        """
        if language.runner_key == PYTHON_RUNNER_KEY:
            return None
        if language.build_sandbox_job is None:
            raise ValueError(
                f"No sandbox runner is registered for {language.label} "
                f"({language.key!r}); its code cannot be run yet"
            )
        if not signature:
            raise ValueError(
                f"Running {language.label} code needs the problem's function signature"
            )
        return language.build_sandbox_job

    @staticmethod
    def _validate_compiled_source(source: str, function_name: str):
        """Minimal pre-flight for compiled languages.

        Only catches what cannot work or would be wasted effort. There is no
        denylist: for compiled code it adds nothing, the container is the
        boundary.

        Raises:
            ValueError: the code is empty, contains a NUL character, is
                larger than MAX_COMPILED_SOURCE_BYTES, or never mentions the
                function name.
        """
        if not source.strip():
            raise ValueError("No code was submitted")
        if "\0" in source:
            raise ValueError("Code must not contain NUL characters")
        size = len(source.encode("utf-8", errors="surrogatepass"))
        if size > MAX_COMPILED_SOURCE_BYTES:
            raise ValueError(
                f"Code is too large ({size} bytes; the limit is "
                f"{MAX_COMPILED_SOURCE_BYTES} bytes)"
            )
        if not re.search(rf"\b{re.escape(function_name)}\b", source):
            raise ValueError(f"Code does not define the function {function_name}")

    def run_call(
        self,
        job: SandboxJob,
        input_text: str,
        *,
        run_timeout: float,
        archive: str | None = None,
    ) -> CallResult:
        """Make one ungraded call in a sandbox container.

        For oracles: the job calls an instructor's reference solution and no
        expected output is involved. Nothing is charged against the
        submission rate limit; the callers' features have their own limits.

        Args:
            job: A ``RunMode.CALL`` job (``Language.build_oracle_job``).
            input_text: The call's arguments, as the job's harness reads them
                (``Language.encode_oracle_args``).
            run_timeout: Seconds the call may take, compiling not included.
            archive: The job's compiled files from an earlier call's
                ``CallResult.archive``, used instead of compiling. The
                sources then stay out of the container.

        Raises:
            ArgumentTooLargeError: The sources or the arguments are too large
                to pass to the container. Nothing ran.
        """
        argv = self._driver_argv(
            job,
            1,
            call_options={
                "run_timeout": run_timeout,
                "input": input_text,
                "use_archive": archive is not None,
            },
        )
        timeout = run_timeout + COMPILED_JOB_MARGIN_SECONDS
        if archive is None:
            timeout += self.compile_timeout
        else:
            argv[-2:] = ["", "", archive]
        self._check_argv_size(argv)
        result = self._execute_argv(argv, timeout, max_output=MAX_CALL_OUTPUT_SIZE)
        if not result["success"]:
            error = result.get("error") or "no output"
            if error.startswith(HOST_TIMEOUT_ERROR):
                return CallResult(record={"error": error, "error_type": "Timeout"})
            # The end of it: the start may be a long archive line.
            return CallResult(sandbox_error=error[-300:])

        output = result["output"]
        if has_sandbox_fault(output):
            return CallResult(sandbox_error=_first_line(output))
        if archive is not None and _first_line(output).startswith(ARCHIVE_FAULT_MARKER):
            return CallResult(archive_rejected=True)
        records = parse_result_records(output, 1, with_error_type=True)
        if records:
            return CallResult(
                record=records[0],
                archive=parse_archive(output) if archive is None else None,
            )
        compile_error = parse_compile_error(output)
        if compile_error is not None:
            return CallResult(compile_error=compile_error)
        return CallResult(sandbox_error="no result line in the output")

    def run_python_child(
        self, script: str, args: list[str], request: str, *, timeout: float
    ) -> ChildExit | None:
        """Run a Python script in a sandbox container, ``request`` on its stdin.

        Args:
            script: Source of the script. It gets an empty environment.
            args: Its command-line arguments.
            request: Text for its standard input.
            timeout: Wall-clock limit for the script's process.

        Returns:
            How it ended, or None when the sandbox itself failed (logged).

        Raises:
            ArgumentTooLargeError: ``request`` or ``script`` is too large to
                pass to the container. Nothing ran.
        """
        argv = ["python", "-I", "-S", "-c", CHILD_LAUNCHER_SCRIPT]
        argv += [str(timeout), request, script, *args]
        self._check_argv_size(argv)
        result = self._execute_argv(
            argv, timeout + CHILD_MARGIN_SECONDS, max_output=MAX_CALL_OUTPUT_SIZE
        )
        if not result["success"]:
            error = result.get("error") or "no output"
            if error.startswith(HOST_TIMEOUT_ERROR):
                return ChildExit(returncode=-1, stdout="", stderr="", timed_out=True)
            logger.error("Sandbox could not run a Python child: %s", error[:300])
            return None
        head, _, stdout = result["output"].partition("\n")
        match = _CHILD_EXIT_RE.fullmatch(head)
        if match is None:
            logger.error("Sandbox output of a Python child is unusable: %s", head[:300])
            return None
        return ChildExit(
            returncode=int(match["code"]),
            stdout=stdout,
            stderr=bytes.fromhex(match["stderr"]).decode("utf-8", "replace"),
            timed_out=match["timed_out"] == "1",
        )

    @staticmethod
    def _check_argv_size(argv: list[str]) -> None:
        for argument in argv:
            size = len(argument.encode("utf-8", errors="surrogatepass"))
            if size > MAX_ARG_BYTES:
                raise ArgumentTooLargeError(
                    f"{size} bytes; the limit is {MAX_ARG_BYTES} bytes"
                )

    def _driver_argv(
        self,
        job: SandboxJob,
        test_count: int,
        call_options: dict[str, Any] | None = None,
    ) -> list[str]:
        """Container command that runs ``job`` through the driver.

        The manifest holds commands, file names, timeouts and the run mode;
        the job was built from test inputs only, so no expected output is
        anywhere in this command. ``call_options`` (oracle calls) are added
        to the manifest.
        """
        manifest = {
            "student_file": job.student_file,
            "harness_file": job.harness_file,
            "compile": list(job.compile_argv) if job.compile_argv else None,
            "compile_timeout": self.compile_timeout,
            "run": list(job.run_argv),
            "run_timeout": self.max_execution_time,
            "mode": job.mode.value,
            "test_count": test_count,
            "address_space_limit": job.address_space_limit,
            **(call_options or {}),
        }
        return [
            "python",
            "-I",
            "-c",
            SANDBOX_DRIVER_SCRIPT,
            json.dumps(manifest),
            job.student_source,
            job.harness_source,
        ]

    def _grade_run(
        self,
        result: dict,
        test_cases: list[dict],
        function_name: str,
        *,
        compiled: bool,
        explain_compile_error: Callable[[str], str] | None = None,
        format_value: Callable[[Any], str] | None = None,
    ) -> dict:
        """Grade a sandbox run on the host.

        The container only reports what each call returned; expected outputs
        never left this process. A compiled job without a result line may
        instead carry the driver's compile-error line, which
        ``explain_compile_error`` (the language's rewrite) may reword.
        ``format_value`` writes the arguments of each row's displayed call
        (the compiled language's ``Language.format_value``).
        """
        if compiled and has_sandbox_fault(result.get("output") or ""):
            logger.error(
                "Sandbox could not write the sources of a compiled run: %s",
                (result.get("output") or "").strip()[:300],
            )
            failed = test_grading.failed_run(
                test_cases,
                function_name,
                error=SANDBOX_ERROR_MESSAGE,
                row_error=SANDBOX_ERROR_MESSAGE,
            )
            failed["error_type"] = SANDBOX_ERROR_TYPE
            return failed
        if result["success"]:
            records = parse_result_records(result["output"], len(test_cases))
            if records is not None:
                return test_grading.grade(
                    test_cases, records, function_name, format_value
                )
            compile_error = parse_compile_error(result["output"]) if compiled else None
            if compile_error is not None:
                if explain_compile_error is not None:
                    compile_error = explain_compile_error(compile_error)
                message = f"Compilation failed:\n{compile_error}"
                return test_grading.failed_run(
                    test_cases, function_name, error=message, row_error=message
                )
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

        # Syntax error, non-zero exit or timeout: every test fails.
        error_message = _strip_result_lines(
            result.get("error") or "Code execution failed"
        )
        logger.warning(f"Docker execution failed: {error_message}")
        failed = test_grading.failed_run(
            test_cases,
            function_name,
            error=error_message,
            row_error=error_message,
            row_error_type=(
                None
                if _stopped_before_tests(error_message)
                else test_grading.RUN_STOPPED_ERROR_TYPE
            ),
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

    def _execute_argv(self, argv: list[str], timeout: float, **options: Any) -> dict:
        """Run ``argv`` in a sandbox container, pooled or one-off.

        The seam for jobs that are not ``python -c <runner>`` (the compiled-
        language driver, oracle calls). Same containers, same limits and the
        same result shape as ``_execute_in_container``; only the command, the
        host timeout and, in ``options``, ``max_output`` differ.
        """
        if self.pool_enabled:
            return self._execute_in_pooled_container(
                argv=argv, timeout=timeout, **options
            )
        return self._execute_in_new_container(argv=argv, timeout=timeout, **options)

    @staticmethod
    def _command(code: str | None, argv: list[str] | None) -> list[str]:
        """The container command: ``argv`` if given, else ``python -c code``."""
        if argv is not None:
            return list(argv)
        return ["python", "-c", code]

    def _execute_in_pooled_container(
        self,
        code: str | None = None,
        *,
        argv: list[str] | None = None,
        timeout: float | None = None,
        max_output: int = MAX_OUTPUT_SIZE,
    ) -> dict:
        """Execute code (or ``argv``) in a pooled container."""
        command = self._command(code, argv)
        if timeout is None:
            timeout = self.max_execution_time

        # Check if Docker is available
        if not self._docker_available:
            logger.warning("Docker unavailable, attempting fallback to new container")
            return self._execute_in_new_container(
                code, argv=argv, timeout=timeout, max_output=max_output
            )

        container = None

        try:
            # Get container from pool
            container = self._get_container_from_pool()
            if not container:
                # Nothing has run yet, so a fresh container is a safe fallback
                logger.warning(
                    "Failed to get pooled container, falling back to new container"
                )
                return self._execute_in_new_container(
                    code, argv=argv, timeout=timeout, max_output=max_output
                )

            # Execute code in the container with enforced timeout
            try:
                # CRITICAL FIX: Use GeventTimeout instead of ThreadPoolExecutor
                # Previously: ThreadPoolExecutor caused deadlocks with gevent workers
                # Now: Gevent-native timeout is cooperative and deadlock-free
                try:
                    with GeventTimeout(timeout):
                        exec_result = container.exec_run(
                            cmd=command,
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
                    logger.warning(f"Execution exceeded {timeout}s timeout")
                    try:
                        container.kill()
                    except Exception:
                        pass
                    self._discard_container(container)
                    return {
                        "success": False,
                        "output": "",
                        "error": f"{HOST_TIMEOUT_ERROR} {timeout} seconds",
                    }

                # Parse result with output size limit
                exit_code = exec_result.exit_code

                if exec_result.output:
                    output_bytes = exec_result.output
                    if len(output_bytes) > max_output:
                        # Truncate output
                        output = output_bytes[:max_output].decode(
                            "utf-8", errors="ignore"
                        )
                        output += f"\n\n... (output truncated at {max_output} bytes)"
                        logger.warning(
                            f"Output truncated: {len(output_bytes)} bytes > {max_output} bytes"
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

    def _execute_in_new_container(
        self,
        code: str | None = None,
        *,
        argv: list[str] | None = None,
        timeout: float | None = None,
        max_output: int = MAX_OUTPUT_SIZE,
    ) -> dict:
        """Execute code (or ``argv``) in a new, one-off Docker container."""
        command = self._command(code, argv)
        if timeout is None:
            timeout = self.max_execution_time

        container = None
        try:
            # Create and start container
            container = self.docker_client.containers.create(
                self.docker_image,
                command=command,
                detach=True,
                **self._container_kwargs(),
            )
            container.start()

            # Wait for completion with timeout. docker-py enforces it as the
            # HTTP read timeout of the wait call, so running out of time
            # surfaces as a requests exception, not as a Docker APIError. The
            # finally block below removes (and thereby kills) the container.
            try:
                exit_code = container.wait(timeout=timeout)
            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
            ) as wait_error:
                if not _is_read_timeout(wait_error):
                    raise
                logger.warning(f"Execution exceeded {timeout}s timeout")
                return {
                    "success": False,
                    "output": "",
                    "error": f"{HOST_TIMEOUT_ERROR} {timeout} seconds",
                }

            # Get output with size limit
            logs_bytes = container.logs(stdout=True, stderr=True)

            if len(logs_bytes) > max_output:
                # Truncate output
                logs = logs_bytes[:max_output].decode("utf-8", errors="ignore")
                logs += f"\n\n... (output truncated at {max_output} bytes)"
                logger.warning(
                    f"Output truncated: {len(logs_bytes)} bytes > {max_output} bytes"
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
