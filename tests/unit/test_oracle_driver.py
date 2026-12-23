"""The sandbox side of oracle calls, run on the host without Docker.

The driver's call mode and its archives of compiled files use the stand-in
compiler of test_sandbox_driver.py; the launcher of Python children runs as it
does in the container. Real containers: tests/sandbox/test_oracle_*.py.
"""

import base64
import dataclasses
import gzip
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import time
from unittest.mock import MagicMock, patch

import pytest

from purplex.problems_app.languages import RunMode, SandboxJob
from purplex.problems_app.services.docker_execution_service import (
    ARCHIVE_FAULT_MARKER,
    ARCHIVE_MARKER,
    CHILD_EXIT_MARKER,
    CHILD_LAUNCHER_SCRIPT,
    HOST_TIMEOUT_ERROR,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_CHARS,
    MAX_ARCHIVE_FILES,
    MAX_ARG_BYTES,
    MAX_RESULT_BYTES,
    RESULT_MARKER,
    SANDBOX_DRIVER_SCRIPT,
    SANDBOX_FAULT_MARKER,
    ArgumentTooLargeError,
    CallResult,
    ChildExit,
    DockerExecutionService,
    parse_archive,
)
from tests.unit.test_sandbox_driver import (
    COMPILE_ARGV,
    HARNESS_FILE,
    RUN_ARGV,
    STUDENT_FILE,
    compile_error_of,
    gone,
    manifest,
)

pytestmark = pytest.mark.unit

# Reads one int from standard input, reports f(int) on fd 3.
HARNESS = """
import json as _json, os as _os, sys as _sys
_n = int(_sys.stdin.readline())
try:
    _record = {"value": f(_n)}
except Exception as _exc:
    _record = {"error": str(_exc), "error_type": type(_exc).__name__}
_os.write(3, _json.dumps(_record).encode())
"""
DOUBLE = "def f(n):\n    return n * 2\n"


def drive(workdir, student=DOUBLE, text="21\n", *, archive=None, **overrides):
    """Run one call through the driver, as the container does."""
    data = manifest("call", 1, input=text, use_archive=archive is not None)
    data.update(overrides)
    sources = [student, HARNESS] if archive is None else ["", "", archive]
    completed = subprocess.run(
        [sys.executable, "-I", "-c", SANDBOX_DRIVER_SCRIPT, json.dumps(data), *sources],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    return completed.stdout


def record_of(stdout):
    lines = [line for line in stdout.splitlines() if line.startswith(RESULT_MARKER)]
    assert len(lines) == 1, stdout[:2000]
    (record,) = json.loads(lines[0][len(RESULT_MARKER) :])
    assert record.pop("index") == 0
    return record


def make_archive(*members, compress=gzip.compress):
    """An archive of (TarInfo or name, bytes) pairs."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for member, content in members:
            info = member if isinstance(member, tarfile.TarInfo) else None
            if info is None:
                info = tarfile.TarInfo(member)
            info.size = len(content) if info.isreg() else 0
            tar.addfile(info, io.BytesIO(content))
    return base64.b64encode(compress(data.getvalue())).decode()


class TestCallMode:
    def test_input_reaches_the_program(self, tmp_path):
        assert record_of(drive(tmp_path)) == {"value": 42}

    def test_exception_keeps_its_type(self, tmp_path):
        student = "def f(n):\n    raise KeyError('boom')\n"
        assert record_of(drive(tmp_path, student)) == {
            "error": "'boom'",
            "error_type": "KeyError",
        }

    def test_input_larger_than_a_pipe(self, tmp_path):
        """A program that never reads its input must not block the driver."""
        text = "7\n" + "x" * 100_000
        assert record_of(drive(tmp_path, text=text)) == {"value": 14}

    def test_timeout_kills_everything(self, tmp_path):
        student = (
            "import subprocess\n"
            "_child = subprocess.Popen(['sleep', '60'])\n"
            "open('child.pid', 'w').write(str(_child.pid))\n"
            "def f(n):\n    while True:\n        pass\n"
        )
        started = time.monotonic()
        record = record_of(drive(tmp_path, student, run_timeout=1))
        assert record == {
            "error": "Timed out after 1 seconds",
            "error_type": "Timeout",
        }
        assert time.monotonic() - started < 5
        assert gone(int((tmp_path / "child.pid").read_text()))

    def test_crash_is_named_after_its_signal(self, tmp_path):
        student = (
            "import os, signal\n"
            "def f(n):\n    os.kill(os.getpid(), signal.SIGSEGV)\n    return 1\n"
        )
        assert record_of(drive(tmp_path, student))["error_type"] == "SIGSEGV"

    def test_exit_without_a_record(self, tmp_path):
        student = "import os\ndef f(n):\n    os._exit(3)\n"
        record = record_of(drive(tmp_path, student))
        assert record["error_type"] == "SystemExit"
        assert "3" in record["error"]

    def test_program_that_does_not_start(self, tmp_path):
        record = record_of(drive(tmp_path, run=["/nonexistent/program"]))
        assert record["error_type"] == "SandboxError"

    @pytest.mark.parametrize("size", [MAX_RESULT_BYTES, 3 * MAX_RESULT_BYTES])
    def test_oversized_result(self, tmp_path, size):
        student = f"def f(n):\n    return 'y' * {size}\n"
        assert record_of(drive(tmp_path, student)) == {
            "error": "Result is too large.",
            "error_type": "SerializationError",
        }

    def test_printed_result_lines_are_not_the_record(self, tmp_path):
        student = (
            "import json\n"
            f'print({RESULT_MARKER!r} + \'[{{"index": 0, "value": 999}}]\')\n' + DOUBLE
        )
        assert record_of(drive(tmp_path, student)) == {"value": 42}

    def test_sources_are_gone_when_the_program_starts(self, tmp_path):
        """The reference solution is the answer: input must not get it out."""
        student = (
            "import os\n"
            "def f(n):\n"
            "    seen = os.listdir('.')\n"
            "    for pid in (os.getpid(), os.getppid()):\n"
            "        with open(f'/proc/{pid}/cmdline') as f:\n"
            "            seen.append(f.read())\n"
            "    return seen\n"
            "SECRET_ANSWER = 1\n"
        )
        seen = record_of(drive(tmp_path, student))["value"]
        assert STUDENT_FILE not in seen
        assert HARNESS_FILE not in seen
        assert len(seen) >= 3
        assert "SECRET_ANSWER" not in str(seen)

    def test_compile_error(self, tmp_path):
        stdout = drive(tmp_path, "COMPILE_ERROR")
        assert "';' expected" in compile_error_of(stdout)


class TestArchive:
    def test_round_trip_runs_without_compiling(self, tmp_path):
        first, second = tmp_path / "a", tmp_path / "b"
        first.mkdir()
        second.mkdir()
        archive = parse_archive(drive(first))
        assert archive is not None

        stdout = drive(
            second, text="5\n", archive=archive, compile=["/nonexistent/compiler"]
        )
        assert record_of(stdout) == {"value": 10}
        assert ARCHIVE_MARKER not in stdout
        # The sources are not in the archive.
        assert os.listdir(second) == ["prog.py"]

    def test_archive_line_comes_before_any_program_output(self, tmp_path):
        """So a program cannot print an archive that would be cached."""
        student = f"print({ARCHIVE_MARKER!r} + 'QUJD', flush=True)\n" + DOUBLE
        stdout = drive(tmp_path, student)
        assert stdout.strip().startswith(ARCHIVE_MARKER)
        assert parse_archive(stdout) not in (None, "QUJD")

    def test_no_archive_after_a_compile_error(self, tmp_path):
        assert ARCHIVE_MARKER not in drive(tmp_path, "COMPILE_ERROR")

    @pytest.mark.parametrize(
        "extra",
        [
            "open('big', 'wb').write(os.urandom(3 * 1024 * 1024))",
            "[open(f'f{i}', 'w').close() for i in range(100)]",
            "os.symlink('/etc/passwd', 'link')",
            "os.mkdir('directory')",
            "open('a b', 'w').close()",
        ],
        ids=["too-large", "too-many", "symlink", "directory", "name"],
    )
    def test_unusual_compiler_output_is_run_but_not_archived(self, tmp_path, extra):
        compiler = [*COMPILE_ARGV[:-1], COMPILE_ARGV[-1] + f"\nimport os\n{extra}\n"]
        stdout = drive(tmp_path, compile=compiler)
        assert ARCHIVE_MARKER not in stdout
        assert record_of(stdout) == {"value": 42}

    def test_executable_bit_survives(self, tmp_path):
        compiler = COMPILE_ARGV[-1] + "\nos.chmod('prog.py', 0o755)\n"
        first, second = tmp_path / "a", tmp_path / "b"
        first.mkdir()
        second.mkdir()
        archive = parse_archive(drive(first, compile=[*COMPILE_ARGV[:-1], compiler]))
        drive(second, archive=archive)
        assert os.access(second / "prog.py", os.X_OK)


def link(name, target, kind=tarfile.SYMTYPE):
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = target
    return info


def fifo(name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.FIFOTYPE
    return info


HOSTILE = {
    "not-base64": "%%%",
    "not-gzip": base64.b64encode(b"hello").decode(),
    "truncated": make_archive(("prog.py", b"x" * 1000))[:40],
    "empty": make_archive(),
    "parent-directory": make_archive(("../escaped", b"x")),
    "absolute": make_archive(("/tmp/purplex-escaped", b"x")),
    "subdirectory": make_archive(("a/b", b"x")),
    "dot-dot": make_archive(("..", b"x")),
    "symlink": make_archive((link("prog.py", "/etc/passwd"), b"")),
    "write-through-symlink": make_archive(
        (link("prog.py", "../escaped"), b""), ("prog.py", b"x")
    ),
    "hard-link": make_archive((link("prog.py", "/etc/passwd", tarfile.LNKTYPE), b"")),
    "fifo": make_archive((fifo("prog.py"), b"")),
    "same-name-twice": make_archive(("prog.py", b"x"), ("prog.py", b"y")),
    "too-many-files": make_archive(
        *((f"f{i}", b"") for i in range(MAX_ARCHIVE_FILES + 1))
    ),
    "gzip-bomb": make_archive(("prog.py", bytes(MAX_ARCHIVE_BYTES))),
}


@pytest.mark.parametrize("case", HOSTILE)
def test_hostile_archive_is_refused(tmp_path, case):
    work = tmp_path / "work"
    work.mkdir()
    stdout = drive(work, archive=HOSTILE[case])
    assert stdout.strip().startswith(ARCHIVE_FAULT_MARKER)
    assert RESULT_MARKER not in stdout  # nothing ran
    assert os.listdir(tmp_path) == ["work"]
    assert not os.path.exists("/tmp/purplex-escaped")


class TestParseArchive:
    @pytest.mark.parametrize(
        "output",
        [
            "",
            "hello",
            f"program output\n{ARCHIVE_MARKER}QUJD",
            f"{ARCHIVE_MARKER}",
            f"{ARCHIVE_MARKER}QU JD",
            f"{ARCHIVE_MARKER}QUJD;rm",
            f"{ARCHIVE_MARKER}{'A' * (MAX_ARCHIVE_CHARS + 1)}",
        ],
    )
    def test_rejected(self, output):
        assert parse_archive(output) is None

    def test_accepted(self):
        assert parse_archive(f"\n{ARCHIVE_MARKER}QUJD\nmore") == "QUJD"


@pytest.fixture
def service():
    with (
        patch("docker.from_env", return_value=MagicMock()),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
    ):
        svc = DockerExecutionService()
    yield svc
    svc._closed = True


JOB = SandboxJob(
    student_file=STUDENT_FILE,
    student_source=DOUBLE,
    harness_file=HARNESS_FILE,
    harness_source=HARNESS,
    compile_argv=tuple(COMPILE_ARGV),
    run_argv=tuple(RUN_ARGV),
    mode=RunMode.CALL,
)


class TestRunCall:
    def call(self, service, output="", success=True, archive=None, **result):
        executed = {"success": success, "output": output, **result}
        with patch.object(service, "_execute_argv", return_value=executed) as run:
            outcome = service.run_call(JOB, "21\n", run_timeout=3, archive=archive)
        return outcome, run

    def test_through_the_real_driver(self, service, tmp_path):
        def execute(argv, timeout, **options):
            done = subprocess.run(
                [sys.executable, *argv[1:]],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            for name in os.listdir(tmp_path):
                os.unlink(tmp_path / name)
            return {"success": True, "output": done.stdout}

        with patch.object(service, "_execute_argv", side_effect=execute):
            first = service.run_call(JOB, "21\n", run_timeout=3)
            assert first.record == {"value": 42}
            again = service.run_call(JOB, "4\n", run_timeout=3, archive=first.archive)
            assert again == CallResult(record={"value": 8})
            refused = service.run_call(JOB, "4\n", run_timeout=3, archive="QUJD")
            assert refused == CallResult(archive_rejected=True)

    def test_no_submission_rate_limit_is_charged(self, service):
        with patch.object(service, "_check_rate_limit") as limit:
            self.call(service, f'{RESULT_MARKER}[{{"index": 0, "value": 1}}]')
        limit.assert_not_called()

    def test_time_allowed_covers_compiling_only_when_it_happens(self, service):
        output = f'{RESULT_MARKER}[{{"index": 0, "value": 1}}]'
        _, compiling = self.call(service, output)
        _, cached = self.call(service, output, archive="QUJD")
        difference = compiling.call_args.args[1] - cached.call_args.args[1]
        assert difference == service.compile_timeout

    def test_cached_call_sends_no_source(self, service):
        output = f'{RESULT_MARKER}[{{"index": 0, "value": 1}}]'
        _, run = self.call(service, output, archive="QUJD")
        argv = run.call_args.args[0]
        assert argv[-3:] == ["", "", "QUJD"]
        assert not any(DOUBLE in part or HARNESS in part for part in argv)

    def test_host_timeout(self, service):
        outcome, _ = self.call(
            service, success=False, error=f"{HOST_TIMEOUT_ERROR} 15 seconds"
        )
        assert outcome.record["error_type"] == "Timeout"

    @pytest.mark.parametrize(
        "result",
        [
            {"success": False, "error": "x" * 5000},
            {"output": f'{SANDBOX_FAULT_MARKER}"disk full"'},
            {"output": "Killed"},
            {"output": f"{RESULT_MARKER}not json"},
        ],
    )
    def test_sandbox_failures(self, service, result):
        outcome, _ = self.call(service, **result)
        assert outcome.record is None
        assert outcome.sandbox_error
        assert len(outcome.sandbox_error) <= 300

    @pytest.mark.parametrize("too_large", ["source", "input", "archive"])
    def test_argument_over_the_kernel_limit(self, service, too_large):
        big = "a" * (MAX_ARG_BYTES + 1)
        with patch.object(service, "_execute_argv") as run:
            with pytest.raises(ArgumentTooLargeError) as error:
                if too_large == "source":
                    job = dataclasses.replace(JOB, student_source=big)
                    service.run_call(job, "1\n", run_timeout=3)
                elif too_large == "input":
                    service.run_call(JOB, big, run_timeout=3)
                else:
                    service.run_call(JOB, "1\n", run_timeout=3, archive=big)
        run.assert_not_called()
        assert "aaa" not in str(error.value)


def launch(script, request="", *args, timeout="5"):
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", CHILD_LAUNCHER_SCRIPT]
        + [timeout, request, script, *args],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


class TestChildLauncher:
    def run(self, service, *args, **kwargs):
        output = launch(*args, **kwargs)
        with patch.object(
            service, "_execute_argv", return_value={"success": True, "output": output}
        ):
            return service.run_python_child("", [], "", timeout=5)

    def test_streams_and_arguments(self, service):
        script = (
            "import sys\n"
            "print(sys.argv[1:], sys.stdin.read())\n"
            "print('oh no\\u00e9', file=sys.stderr)\n"
            "sys.exit(4)"
        )
        assert self.run(service, script, "in\nput", "a", "b c") == ChildExit(
            returncode=4, stdout="['a', 'b c'] in\nput\n", stderr="oh no\u00e9\n"
        )

    def test_signal(self, service):
        script = "import os; os.kill(os.getpid(), 24)"  # SIGXCPU
        assert self.run(service, script).returncode == -signal.SIGXCPU

    def test_timeout_kills_the_group(self, service, tmp_path):
        pid_file = tmp_path / "pid"
        script = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen(['/bin/sleep', '60'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n"
            "time.sleep(60)"
        )
        started = time.monotonic()
        ended = self.run(service, script, "", str(pid_file), timeout="1.5")
        assert ended.timed_out
        assert ended.returncode == -signal.SIGKILL
        assert time.monotonic() - started < 10
        assert gone(int(pid_file.read_text()))

    def test_child_output_cannot_pose_as_its_exit(self, service):
        script = f"print({CHILD_EXIT_MARKER!r} + '0 0 '); raise SystemExit(3)"
        ended = self.run(service, script)
        assert ended.returncode == 3
        assert ended.stdout.startswith(CHILD_EXIT_MARKER)

    def test_long_stderr_keeps_its_end(self, service):
        ended = self.run(service, "import sys; sys.stderr.write('a' * 9999 + 'end')")
        assert len(ended.stderr) == 500
        assert ended.stderr.endswith("aend")

    @pytest.mark.parametrize(
        "output",
        [
            "",
            "Killed",
            f"{CHILD_EXIT_MARKER}",
            f"{CHILD_EXIT_MARKER}0 2 ",
            f"{CHILD_EXIT_MARKER}x 0 ",
            f"noise\n{CHILD_EXIT_MARKER}0 0 \n",
        ],
    )
    def test_unusable_output_is_a_sandbox_failure(self, service, output):
        with patch.object(
            service, "_execute_argv", return_value={"success": True, "output": output}
        ):
            assert service.run_python_child("", [], "", timeout=5) is None

    def test_host_timeout(self, service):
        failed = {"success": False, "error": f"{HOST_TIMEOUT_ERROR} 5 seconds"}
        with patch.object(service, "_execute_argv", return_value=failed):
            assert service.run_python_child("", [], "", timeout=5).timed_out
