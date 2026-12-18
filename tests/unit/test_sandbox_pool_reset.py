"""
Regression tests for resetting pooled sandbox containers between runs (#208).

A pooled container is reused by the next student, so nothing a run started may
outlive it. These tests run the ACTUAL keep-alive and cleanup scripts that
DockerExecutionService hands to Docker, without Docker: the keep-alive script
becomes PID 1 of a throwaway PID namespace (as it is in a pool container) and
"student runs" and the cleanup script are entered into that namespace the way
``docker exec`` would.

Isolation of the test itself: the cleanup script signals every process it can
see, removes every System V IPC object it can see and wipes directories, so it
only ever runs inside private PID and IPC namespaces and a chroot built on a
fresh tmpfs. The chroot contains none of the host's /tmp, /dev/shm or home
directories; only the interpreter's directories are bound in (read-only where
that remount is permitted). ``NamespaceSandbox.assert_isolated`` checks the
tmpfs and the IPC namespace before any cleanup script is run.

The namespace needs unprivileged user namespaces plus util-linux ``unshare``,
``nsenter`` and ``setpriv``; the tests skip where those are unavailable.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from unittest.mock import MagicMock, patch

import pytest

from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)

pytestmark = pytest.mark.unit

PYTHON = os.path.realpath(getattr(sys, "_base_executable", None) or sys.executable)
PYTHON_PREFIX = os.path.realpath(sys.base_prefix)

# Mirrors cap_drop=["ALL"] on the pool containers: without this the namespace's
# "root" could delete files (and IPC objects) the real sandbox user cannot.
DROP_CAPS = ["setpriv", "--bounding-set=-all", "--inh-caps=-all"]

# Builds the chroot and turns into PID 1. Runs as "root" of a new user
# namespace, inside new mount and PID namespaces, so nothing here is visible
# to, or can modify, the host.
#   $1 = chroot directory, $2 = python prefix, "$@" (rest) = PID 1 command
SETUP_SCRIPT = r"""
set -eu
root=$1; prefix=$2; shift 2
mount -t tmpfs tmpfs "$root"
mkdir -p "$root/proc" "$root/tmp" "$root/sandbox" "$root/dev/shm" "$root/dev/mqueue"
chmod 1777 "$root/tmp" "$root/dev/shm" "$root/dev/mqueue"
bind_ro() {
    mkdir -p "$root$1"
    mount --rbind "$1" "$root$1"
    mount -o remount,bind,ro "$root$1" 2>/dev/null || true
}
bind_ro /usr
for entry in /bin /sbin /lib /lib32 /lib64 /libx32; do
    if [ -L "$entry" ]; then
        cp -P "$entry" "$root$entry"
    elif [ -d "$entry" ]; then
        bind_ro "$entry"
    fi
done
case "$prefix" in
    /usr | /usr/*) ;;
    *) bind_ro "$prefix" ;;
esac
mount -t proc proc "$root/proc"
exec chroot "$root" /bin/sh -c 'cd /sandbox && exec "$@"' sh "$@"
"""

LIST_PROCESSES = """
import json, os
me = os.getpid()
procs = {}
for name in os.listdir('/proc'):
    if name.isdigit() and int(name) != me:
        try:
            with open(f'/proc/{name}/cmdline', 'rb') as f:
                cmdline = f.read().replace(b'\\0', b' ').decode(errors='replace')
            with open(f'/proc/{name}/stat') as f:
                state = f.read().rsplit(')', 1)[1].split()[0]
        except OSError:
            continue
        procs[name] = [state, cmdline[:60]]
print(json.dumps(procs))
"""

LIST_FILES = """
import json, os
found = []
for top in ('/tmp', '/sandbox', '/dev/shm', '/dev/mqueue'):
    for dirpath, dirnames, filenames in os.walk(top):
        found += [os.path.join(dirpath, n) for n in dirnames + filenames]
print(json.dumps(sorted(found)))
"""

# Keys of the System V IPC objects in the sandbox's IPC namespace, per kind.
LIST_SYSV_IPC = """
import json
found = {}
for kind in ('shm', 'sem', 'msg'):
    with open('/proc/sysvipc/' + kind) as f:
        found[kind] = [int(line.split()[0]) for line in f.read().splitlines()[1:]]
print(json.dumps(found))
"""


def _namespaces_available() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    if not all(shutil.which(tool) for tool in ("unshare", "nsenter", "setpriv")):
        return False
    try:
        probe = subprocess.run(
            ["unshare", "--user", "--map-root-user", "--pid", "--ipc", "--fork"]
            + ["--mount-proc", "true"],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


requires_namespaces = pytest.mark.skipif(
    not _namespaces_available(),
    reason="needs unprivileged user namespaces + unshare/nsenter/setpriv",
)


class NamespaceSandbox:
    """A stand-in pool container: private PID + IPC namespaces, tmpfs chroot."""

    def __init__(self, workdir, init_command):
        self.workdir = workdir
        self.root = workdir / "root"
        self.root.mkdir()
        self._runs = 0
        self._launcher = subprocess.Popen(
            ["unshare", "--user", "--map-root-user", "--pid", "--ipc", "--fork"]
            + ["--mount", "--kill-child", "sh", "-c", SETUP_SCRIPT, "sh"]
            + [str(self.root), PYTHON_PREFIX]
            + DROP_CAPS
            + init_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.init_pid = self._wait_for_init(init_command)
        # The service also lets a new pool container settle before using it.
        time.sleep(0.3)

    def _wait_for_init(self, init_command) -> int:
        expected = b"\0".join(arg.encode() for arg in init_command) + b"\0"
        children = f"/proc/{self._launcher.pid}/task/{self._launcher.pid}/children"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._launcher.poll() is not None:
                break
            try:
                with open(children) as f:
                    pids = f.read().split()
                if pids:
                    with open(f"/proc/{pids[0]}/cmdline", "rb") as f:
                        if f.read() == expected:
                            return int(pids[0])
            except OSError:
                pass
            time.sleep(0.02)
        self.close()
        raise RuntimeError(
            "namespace sandbox did not start: "
            + self._launcher.stderr.read().decode(errors="replace")
        )

    def init_alive(self) -> bool:
        return self._launcher.poll() is None

    def exec(self, code, timeout: float = 30):
        """Run python inside the sandbox, like ``docker exec``.

        ``code`` is a script for ``python -c``, or the full list of interpreter
        arguments when the flags matter (as they do for the cleanup script).
        """
        python_args = ["-c", code] if isinstance(code, str) else list(code)
        self._runs += 1
        out_path = self.workdir / f"run-{self._runs}.out"
        # Output goes to a file, not a pipe: a background process that keeps
        # the run's stdout open must not make the test wait for it.
        with open(out_path, "wb") as out:
            started = time.monotonic()
            proc = subprocess.run(
                [
                    "nsenter",
                    "-t",
                    str(self.init_pid),
                    "-U",
                    "-p",
                    "-i",
                    "-m",
                    "-r",
                    "-w",
                ]
                + ["--preserve-credentials"]
                + DROP_CAPS
                + [PYTHON, *python_args],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
            proc.elapsed = time.monotonic() - started
        proc.output = out_path.read_text(errors="replace")
        return proc

    def processes(self) -> dict:
        result = self.exec(LIST_PROCESSES)
        assert result.returncode == 0, result.output
        return json.loads(result.output)

    def files(self) -> list:
        result = self.exec(LIST_FILES)
        assert result.returncode == 0, result.output
        return json.loads(result.output)

    def sysv_ipc(self) -> dict:
        result = self.exec(LIST_SYSV_IPC)
        assert result.returncode == 0, result.output
        return json.loads(result.output)

    def assert_isolated(self):
        """Fail before a cleanup script could touch anything on the host."""
        result = self.exec(
            "import json, os\n"
            "print(json.dumps({p: os.stat(p).st_dev for p in "
            "('/', '/tmp', '/sandbox', '/dev/shm', '/dev/mqueue')}))\n"
            "print(os.readlink('/proc/self/ns/ipc'))"
        )
        assert result.returncode == 0, result.output
        devices, ipc_namespace = result.output.splitlines()
        # The cleanup script removes every System V IPC object it can see;
        # that must never be the host's.
        assert ipc_namespace.startswith("ipc:["), ipc_namespace
        assert ipc_namespace != os.readlink("/proc/self/ns/ipc")
        assert self.sysv_ipc() == {"shm": [], "sem": [], "msg": []}
        inside = json.loads(devices)
        host_devices = {
            os.stat(p).st_dev for p in ("/", "/tmp", "/dev/shm") if os.path.exists(p)
        }
        assert len(set(inside.values())) == 1, inside
        assert inside["/"] not in host_devices, (inside, host_devices)
        assert self.files() == []

    def close(self):
        # SIGKILL from the parent namespace takes PID 1 and with it every
        # process in the namespace; --kill-child covers the launcher dying.
        for pid in (getattr(self, "init_pid", None), self._launcher.pid):
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self._launcher.wait(timeout=10)


@pytest.fixture(scope="module")
def pool_scripts():
    """The keep-alive and cleanup scripts exactly as the service sends them."""
    client = MagicMock()
    container = MagicMock()
    container.id = "pool-script-capture"
    container.status = "running"
    container.exec_run.return_value = MagicMock(exit_code=0, output=b"")
    container.top.return_value = {"Titles": ["PID"], "Processes": [["1"]]}
    client.containers.run.return_value = container

    with (
        patch("docker.from_env", return_value=client),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
        patch(
            "purplex.problems_app.services.docker_execution_service.settings"
        ) as settings_mock,
    ):
        settings_mock.CODE_EXECUTION = {"POOL_ENABLED": True, "POOL_SIZE": 1}
        service = DockerExecutionService()
        service.docker_client = client
        service.pool_enabled = True
        service.container_pool = []

        assert service._create_pool_container() is container
        keep_alive_command = client.containers.run.call_args.kwargs["command"]

        service._return_container_to_pool(container)
        cleanup_call = container.exec_run.call_args
        cleanup_command = cleanup_call.kwargs.get("cmd") or cleanup_call.args[0]
        service._closed = True

    # Interpreter arguments only: the tests substitute the host interpreter
    # for "python" but keep every flag the service passes.
    assert keep_alive_command[0] == "python"
    assert cleanup_command[0] == "python"
    return {"keep_alive": keep_alive_command[1:], "cleanup": cleanup_command[1:]}


@pytest.fixture
def sandbox(tmp_path, pool_scripts):
    box = NamespaceSandbox(tmp_path, [PYTHON, *pool_scripts["keep_alive"]])
    try:
        box.assert_isolated()
        yield box
    finally:
        box.close()


BACKGROUND_SLEEP = """
import subprocess
subprocess.Popen(['sleep', '1000'])
print('student run done')
"""

# A daemon that detached from the run and shrugs off polite signals, a process
# that stopped itself, and a zombie whose parent is still alive.
STUBBORN_PROCESSES = """
import os, signal, time

def daemon():
    if os.fork() == 0:
        os.setsid()
        if os.fork() == 0:
            for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                signal.signal(sig, signal.SIG_IGN)
            while True:
                time.sleep(1)
        os._exit(0)

for _ in range(3):
    daemon()

if os.fork() == 0:
    os.kill(os.getpid(), signal.SIGSTOP)
    os._exit(0)

if os.fork() == 0:
    if os.fork() == 0:
        os._exit(0)          # exits at once and is never waited for
    time.sleep(1000)

time.sleep(0.3)
print('student run done')
"""

# Never the same pid twice: each generation forks its successor and exits.
RESPAWNER = """
import os, time
if os.fork() == 0:
    os.setsid()
    while True:
        if os.fork() != 0:
            os._exit(0)
        time.sleep(0.0005)
time.sleep(0.2)
print('student run done')
"""

LEAVE_FILES = """
import os
os.makedirs('/sandbox/__pycache__')
for path in ('/sandbox/__pycache__/json.cpython-311.pyc', '/sandbox/helper.py',
             '/tmp/note.txt', '/dev/shm/note.txt', '/dev/mqueue/note'):
    with open(path, 'w') as f:
        f.write('left by the previous student')
os.makedirs('/tmp/nested/deeper')
print('student run done')
"""

# Modules that shadow the standard library for whatever python starts next in
# /sandbox (cwd is on sys.path for `python -c`) - including the cleanup script,
# which would then report success without having done anything.
PLANT_MODULES = """
import subprocess
for name in ('shutil', 'signal', 'time', 'os', 'sys', 'stat', 'fnmatch',
             'sitecustomize', 'usercustomize'):
    with open('/sandbox/' + name + '.py', 'w') as f:
        f.write('import os\\nos._exit(0)\\n')
subprocess.Popen(['sleep', '1000'])
print('student run done')
"""

# A package that shadows a stdlib module for the next run, made undeletable
# for the sandbox user.
UNDELETABLE_MODULE = """
import os
os.makedirs('/sandbox/json')
with open('/sandbox/json/__init__.py', 'w') as f:
    f.write('raise SystemExit("hijacked")')
os.chmod('/sandbox/json', 0o555)
print('student run done')
"""

SYSV_KEY = 0x5EC2E7
SYSV_PAYLOAD = "LEFT-BY-PREVIOUS-STUDENT"

# System V IPC objects are in no file system and belong to no process: a
# shared memory segment holding data, one that a background process is still
# attached to, a semaphore set and a message queue with a message in it.
LEAVE_SYSV_IPC = f"""
import ctypes, os, time
libc = ctypes.CDLL(None, use_errno=True)
libc.shmat.restype = ctypes.c_void_p
IPC_CREAT = 0o1000

def must(value):
    if value in (-1, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return value

payload = {SYSV_PAYLOAD!r}.encode()
shmid = must(libc.shmget({SYSV_KEY}, 4096, IPC_CREAT | 0o666))
ctypes.memmove(must(libc.shmat(shmid, None, 0)), payload, len(payload))

held = must(libc.shmget({SYSV_KEY} + 1, 4096, IPC_CREAT | 0o666))
if os.fork() == 0:
    os.setsid()
    must(libc.shmat(held, None, 0))
    time.sleep(1000)

must(libc.semget({SYSV_KEY}, 1, IPC_CREAT | 0o666))
msqid = must(libc.msgget({SYSV_KEY}, IPC_CREAT | 0o666))
message = ctypes.create_string_buffer(
    (1).to_bytes(ctypes.sizeof(ctypes.c_long), 'little') + payload)
must(libc.msgsnd(msqid, message, len(payload), 0))
time.sleep(0.2)
print('student run done')
"""

# What the next student's run could do with those objects.
READ_SYSV_IPC = f"""
import ctypes, errno
libc = ctypes.CDLL(None, use_errno=True)
libc.shmat.restype = ctypes.c_void_p
found = []
shmid = libc.shmget({SYSV_KEY}, 0, 0)
if shmid != -1:
    found.append(ctypes.string_at(libc.shmat(shmid, None, 0), 24).decode())
elif ctypes.get_errno() != errno.ENOENT:
    found.append('shmget: ' + errno.errorcode[ctypes.get_errno()])
for name, lookup in (('sem', lambda: libc.semget({SYSV_KEY}, 0, 0)),
                     ('msg', lambda: libc.msgget({SYSV_KEY}, 0))):
    if lookup() != -1 or ctypes.get_errno() != errno.ENOENT:
        found.append(name)
print(found)
"""

PID_1_MEMORY_ACCESS = """
import json, os
result = {}
for name, mode in (('mem', 'r+b'), ('mem', 'rb'), ('environ', 'rb')):
    try:
        open('/proc/1/' + name, mode).close()
        result[name + ':' + mode] = 'opened'
    except OSError as e:
        result[name + ':' + mode] = type(e).__name__
print(json.dumps(result))
"""

SANDBOX_DIR_READ_ONLY = """
import os, stat
for name in os.listdir('/sandbox'):
    os.unlink('/sandbox/' + name)
os.chmod('/sandbox', 0o555)
print(oct(stat.S_IMODE(os.stat('/sandbox').st_mode)))
"""

WRITE_TO_SANDBOX = """
import os, stat
with open('/sandbox/solution.c', 'w') as f:
    f.write('int x;')
print(oct(stat.S_IMODE(os.stat('/sandbox').st_mode)), 'written')
"""


@requires_namespaces
class TestPoolResetScripts:
    """The real scripts, run against real processes."""

    def test_background_process_does_not_survive_reset(self, sandbox, pool_scripts):
        run = sandbox.exec(BACKGROUND_SLEEP)
        assert run.returncode == 0, run.output
        leftover = [p for p in sandbox.processes().values() if "sleep" in p[1]]
        assert leftover, "test setup: the background process should be running"

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        assert list(sandbox.processes()) == ["1"]

    def test_stubborn_processes_and_zombies_do_not_survive_reset(
        self, sandbox, pool_scripts
    ):
        run = sandbox.exec(STUBBORN_PROCESSES)
        assert run.returncode == 0, run.output
        before = sandbox.processes()
        states = {state for state, _ in before.values()}
        assert len(before) >= 6, before
        assert {"T", "Z"} <= states, before

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        # No zombies either: PID 1 must have reaped what was killed.
        assert list(sandbox.processes()) == ["1"]

    def test_respawning_process_does_not_survive_reset(self, sandbox, pool_scripts):
        run = sandbox.exec(RESPAWNER)
        assert run.returncode == 0, run.output
        assert len(sandbox.processes()) > 1

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        assert list(sandbox.processes()) == ["1"]

    def test_files_including_pycache_are_wiped(self, sandbox, pool_scripts):
        run = sandbox.exec(LEAVE_FILES)
        assert run.returncode == 0, run.output
        assert "/sandbox/__pycache__/json.cpython-311.pyc" in sandbox.files()

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        assert sandbox.files() == []

    def test_undeletable_leftover_is_removed(self, sandbox, pool_scripts):
        run = sandbox.exec(UNDELETABLE_MODULE)
        assert run.returncode == 0, run.output

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        # Failing (the container is then destroyed) would also be safe;
        # reporting success with the module still there is not.
        assert cleanup.returncode == 0, cleanup.output
        assert sandbox.files() == []

    def test_read_only_sandbox_directory_is_restored(self, sandbox, pool_scripts):
        # /sandbox belongs to the sandbox user: a run can empty it and make
        # it read-only, which would break every later compiled run (they
        # write their sources there) while the directory still looks clean.
        run = sandbox.exec(SANDBOX_DIR_READ_ONLY)
        assert run.returncode == 0, run.output
        assert run.output.strip() == "0o555"

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        next_run = sandbox.exec(WRITE_TO_SANDBOX)
        assert next_run.returncode == 0, next_run.output
        assert next_run.output.strip() == "0o755 written"

    def test_planted_modules_cannot_hijack_the_reset(self, sandbox, pool_scripts):
        run = sandbox.exec(PLANT_MODULES)
        assert run.returncode == 0, run.output

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        assert list(sandbox.processes()) == ["1"]
        assert sandbox.files() == []

    def test_sysv_ipc_objects_do_not_survive_reset(self, sandbox, pool_scripts):
        run = sandbox.exec(LEAVE_SYSV_IPC)
        assert run.returncode == 0, run.output
        assert sandbox.sysv_ipc() == {
            "shm": [SYSV_KEY, SYSV_KEY + 1],
            "sem": [SYSV_KEY],
            "msg": [SYSV_KEY],
        }
        visible = sandbox.exec(READ_SYSV_IPC)
        assert SYSV_PAYLOAD in visible.output, "test setup: the data is readable"

        cleanup = sandbox.exec(pool_scripts["cleanup"])

        assert cleanup.returncode == 0, cleanup.output
        # Nothing at all is listed: a segment that was merely marked for
        # removal while still attached would show up here with key 0.
        assert sandbox.sysv_ipc() == {"shm": [], "sem": [], "msg": []}
        next_run = sandbox.exec(READ_SYSV_IPC)
        assert next_run.returncode == 0, next_run.output
        assert next_run.output.strip() == "[]"
        assert list(sandbox.processes()) == ["1"]

    def test_keep_alive_memory_cannot_be_opened_by_a_run(self, sandbox):
        # Code injected into PID 1 would outlive every reset. The keep-alive
        # makes itself non-dumpable, so its /proc/1/mem and ptrace are off
        # limits to the sandbox user whatever the host's Yama setting is.
        # /proc/1/environ is behind the same kernel check and, unlike mem, is
        # not also covered by Yama, so it shows the flag on any host.
        run = sandbox.exec(PID_1_MEMORY_ACCESS)

        assert run.returncode == 0, run.output
        assert json.loads(run.output) == {
            "mem:r+b": "PermissionError",
            "mem:rb": "PermissionError",
            "environ:rb": "PermissionError",
        }

    def test_next_run_works_and_is_alone_after_reset(self, sandbox, pool_scripts):
        assert sandbox.exec(BACKGROUND_SLEEP).returncode == 0
        assert sandbox.exec(STUBBORN_PROCESSES).returncode == 0
        assert sandbox.exec(pool_scripts["cleanup"]).returncode == 0

        follow_up = sandbox.exec(
            "import os\n"
            "print(sorted(int(n) for n in os.listdir('/proc') if n.isdigit())"
            " == [1, os.getpid()], 6 * 7)"
        )

        assert follow_up.returncode == 0, follow_up.output
        assert follow_up.output.strip() == "True 42"
        # The reset is repeatable on an already-clean container.
        again = sandbox.exec(pool_scripts["cleanup"])
        assert again.returncode == 0, again.output
        assert sandbox.init_alive()

    def test_reset_refuses_when_pid_1_is_not_the_keep_alive(
        self, tmp_path, pool_scripts
    ):
        box = NamespaceSandbox(
            tmp_path, [PYTHON, "-c", "import time\nwhile True:\n    time.sleep(1)"]
        )
        try:
            box.assert_isolated()
            assert box.exec(BACKGROUND_SLEEP).returncode == 0

            cleanup = box.exec(pool_scripts["cleanup"])

            assert cleanup.returncode != 0
            # It must not have signalled anything in a place it does not
            # recognise as a pool container.
            bystanders = [p for p in box.processes().values() if "sleep" in p[1]]
            assert bystanders
        finally:
            box.close()
