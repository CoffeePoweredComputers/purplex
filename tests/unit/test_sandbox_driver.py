"""The compiled-language seam of DockerExecutionService.

The in-container driver (SANDBOX_DRIVER_SCRIPT) runs here as a real
subprocess on the host, with a stand-in "compiler" and "program" written in
Python: the compiler concatenates the student file and the harness into
prog.py (or fails), the program is that file. That exercises everything the
driver does (writing sources, compile and run timeouts, both run modes, the
record pipe on fd 3, output scanning, killing what it started) without Docker
or a JDK. The host side (argv, timeout, routing, parsing, grading) is tested
with the container mocked, and once end to end through the driver.
"""

import dataclasses
import json
import os
import subprocess
import sys
import time
from unittest.mock import MagicMock, patch

import pytest

from purplex.problems_app.languages import PYTHON, RunMode, SandboxJob, base
from purplex.problems_app.services.docker_execution_service import (
    COMPILE_ERROR_MARKER,
    COMPILED_JOB_MARGIN_SECONDS,
    MAX_COMPILED_SOURCE_BYTES,
    MAX_ERROR_CHARS,
    MAX_RESULT_BYTES,
    RECORD_MARKER,
    RESULT_MARKER,
    SANDBOX_DRIVER_SCRIPT,
    SANDBOX_ERROR_MESSAGE,
    SANDBOX_ERROR_TYPE,
    SANDBOX_FAULT_MARKER,
    DockerExecutionService,
    parse_compile_error,
    parse_result_records,
)

pytestmark = pytest.mark.unit

STUDENT_FILE = "Student.src"
HARNESS_FILE = "Harness.src"

# Stand-in compiler. "COMPILE_ERROR" in the student file fails like a real
# compiler (absolute path in the message), "COMPILE_FOREVER" never finishes,
# "COMPILE_FLOOD" fails with 100 lines of errors.
COMPILER = f"""
import os, sys, time
student = open({STUDENT_FILE!r}).read()
if "COMPILE_FOREVER" in student:
    while True:
        time.sleep(0.05)
if "COMPILE_FLOOD" in student:
    for n in range(100):
        sys.stderr.write(os.getcwd() + "/{STUDENT_FILE}:" + str(n) + ": error\\n")
    sys.exit(1)
if "COMPILE_ERROR" in student:
    sys.stderr.write(
        os.path.join(os.getcwd(), {STUDENT_FILE!r})
        + ":1: error: ';' expected\\n"
    )
    sys.exit(1)
with open("prog.py", "w") as out:
    out.write(student + "\\n" + open({HARNESS_FILE!r}).read())
"""
COMPILE_ARGV = [sys.executable, "-c", COMPILER]
RUN_ARGV = [sys.executable, "prog.py"]


def single_harness(inputs):
    """Calls f once per test and prints the framed line, like the Java harness."""
    return f"""
import json as _json
_records = []
for _i, _args in enumerate({inputs!r}):
    try:
        _records.append({{"index": _i, "value": f(*_args)}})
    except Exception as _exc:
        _records.append({{"index": _i, "error": str(_exc)}})
print("\\n" + {RESULT_MARKER!r} + _json.dumps(_records), flush=True)
"""


def streaming_harness(inputs):
    """single_harness that also prints each test's record when it finishes."""
    return f"""
import json as _json
_records = []
for _i, _args in enumerate({inputs!r}):
    try:
        _record = {{"index": _i, "value": f(*_args)}}
    except Exception as _exc:
        _record = {{"index": _i, "error": str(_exc)}}
    _records.append(_record)
    print("\\n" + {RECORD_MARKER!r} + _json.dumps(_record), flush=True)
print("\\n" + {RESULT_MARKER!r} + _json.dumps(_records), flush=True)
"""


def per_test_harness(inputs):
    """Calls f for the test named by the last argument; record goes to fd 3."""
    return f"""
import json as _json, os as _os, sys as _sys
_args = {inputs!r}[int(_sys.argv[-1])]
_os.write(3, _json.dumps({{"value": f(*_args)}}).encode())
"""


def manifest(mode="single", count=3, *, compile_argv=COMPILE_ARGV, **overrides):
    data = {
        "student_file": STUDENT_FILE,
        "harness_file": HARNESS_FILE,
        "compile": compile_argv,
        "compile_timeout": 10,
        "run": RUN_ARGV,
        "run_timeout": 10,
        "mode": mode,
        "test_count": count,
    }
    data.update(overrides)
    return data


def run_driver(workdir, data, student, harness, timeout=30):
    """Run the driver like the container does; return (stdout, seconds)."""
    started = time.monotonic()
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            SANDBOX_DRIVER_SCRIPT,
            json.dumps(data),
            student,
            harness,
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    return completed.stdout, time.monotonic() - started


def framed_lines(stdout):
    return [
        line
        for line in stdout.splitlines()
        if line.startswith((RESULT_MARKER, COMPILE_ERROR_MARKER))
    ]


def records_of(stdout):
    """The driver's single result line, decoded."""
    lines = framed_lines(stdout)
    assert len(lines) == 1, stdout[:2000]
    assert lines[0].startswith(RESULT_MARKER)
    # Nothing but the framed line reaches the host.
    assert stdout.strip() == lines[0]
    return json.loads(lines[0][len(RESULT_MARKER) :])


def compile_error_of(stdout):
    lines = framed_lines(stdout)
    assert len(lines) == 1, stdout[:2000]
    assert lines[0].startswith(COMPILE_ERROR_MARKER)
    assert stdout.strip() == lines[0]
    return json.loads(lines[0][len(COMPILE_ERROR_MARKER) :])


def gone(pid, wait=3.0):
    """True once ``pid`` no longer runs (exited, or a zombie awaiting reaping)."""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat") as f:
                state = f.read().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state in ("Z", "X"):
            return True
        time.sleep(0.05)
    return False


ADD = "def f(a, b):\n    return a + b\n"
INPUTS = [[1, 2], [3, 4], [5, 6]]
NOT_RUN = "Not run: the time limit was reached"
HANGS_ON_3 = "def f(a, b):\n    while a == 3:\n        pass\n    return a + b\n"


class TestDriverSingleMode:
    def test_success(self, tmp_path):
        stdout, _ = run_driver(tmp_path, manifest(), ADD, single_harness(INPUTS))
        assert records_of(stdout) == [
            {"index": 0, "value": 3},
            {"index": 1, "value": 7},
            {"index": 2, "value": 11},
        ]

    def test_sources_are_written_to_the_working_directory(self, tmp_path):
        run_driver(tmp_path, manifest(), ADD, single_harness(INPUTS))
        assert (tmp_path / STUDENT_FILE).read_text() == ADD
        assert (tmp_path / HARNESS_FILE).read_text() == single_harness(INPUTS)

    def test_no_compile_step(self, tmp_path):
        """Without a compile command the program runs straight away."""
        (tmp_path / "prog.py").write_text(ADD + single_harness(INPUTS))
        stdout, _ = run_driver(tmp_path, manifest(compile_argv=None), "", "")
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]

    def test_forged_marker_before_the_real_one(self, tmp_path):
        """The program's last result line wins; the driver prints one line."""
        forger = (
            "import json\n"
            f"print({RESULT_MARKER!r} + json.dumps("
            "[{'index': 0, 'value': 999}, {'index': 1, 'value': 999}]))\n" + ADD
        )
        stdout, _ = run_driver(tmp_path, manifest(), forger, single_harness(INPUTS))
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]

    def test_run_timeout(self, tmp_path):
        loop = "def f(a, b):\n    while True:\n        pass\n"
        stdout, elapsed = run_driver(
            tmp_path, manifest(run_timeout=1), loop, single_harness(INPUTS)
        )
        # Without per-test records, the first test is the one that ran out of
        # time and the others never ran.
        assert records_of(stdout) == [
            {"index": 0, "error": "Timed out after 1 seconds"},
            {"index": 1, "error": NOT_RUN},
            {"index": 2, "error": NOT_RUN},
        ]
        assert elapsed < 4

    def test_output_flood(self, tmp_path):
        """Megabytes of output, partial lines included, cost nothing."""
        flood = (
            "import sys\n"
            "def f(a, b):\n"
            "    sys.stdout.write('x' * (3 * 1024 * 1024))\n"
            "    sys.stdout.write(('spam\\n' * 200000))\n"
            "    sys.stdout.write('no newline at the end')\n"
            "    return a + b\n"
        )
        stdout, _ = run_driver(tmp_path, manifest(), flood, single_harness(INPUTS))
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]
        assert len(stdout) < 1000

    def test_oversized_result_line(self, tmp_path):
        big = "def f(a, b):\n    return 'y' * (2 * 1024 * 1024)\n"
        stdout, _ = run_driver(tmp_path, manifest(), big, single_harness(INPUTS))
        assert records_of(stdout) == [
            {"index": i, "error": "Result is too large to grade"} for i in range(3)
        ]

    def test_program_without_result_line(self, tmp_path):
        """A program that dies before reporting fails every test, with a reason."""
        dies = "import sys\nprint('boom happened')\nsys.exit(7)\n" + ADD
        stdout, _ = run_driver(tmp_path, manifest(), dies, single_harness(INPUTS))
        assert records_of(stdout) == [
            {
                "index": i,
                "error": "Exited with status 7: boom happened",
                "stopped": True,
            }
            for i in range(3)
        ]

    def test_malformed_result_line(self, tmp_path):
        bad = f"print({RESULT_MARKER!r} + '{{not json')\n"
        (tmp_path / "prog.py").write_text(bad)
        stdout, _ = run_driver(tmp_path, manifest(compile_argv=None), "", "")
        assert records_of(stdout) == [
            {"index": i, "error": "Finished without reporting a result"}
            for i in range(3)
        ]

    def test_missing_program(self, tmp_path):
        data = manifest(compile_argv=None, run=["/nonexistent/program"])
        stdout, _ = run_driver(tmp_path, data, "", "")
        errors = {r["error"] for r in records_of(stdout)}
        assert len(errors) == 1
        assert errors.pop().startswith("Could not start the program")

    def test_background_process_is_killed_after_a_normal_exit(self, tmp_path):
        spawner = (
            "import subprocess\n"
            "_child = subprocess.Popen(['sleep', '60'])\n"
            "open('child.pid', 'w').write(str(_child.pid))\n" + ADD
        )
        stdout, _ = run_driver(tmp_path, manifest(), spawner, single_harness(INPUTS))
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]
        assert gone(int((tmp_path / "child.pid").read_text()))

    def test_everything_is_killed_on_timeout(self, tmp_path):
        spawner = (
            "import subprocess\n"
            "_child = subprocess.Popen(['sleep', '60'])\n"
            "open('child.pid', 'w').write(str(_child.pid))\n"
            "def f(a, b):\n    while True:\n        pass\n"
        )
        stdout, elapsed = run_driver(
            tmp_path, manifest(run_timeout=1), spawner, single_harness(INPUTS)
        )
        assert [r["error"] for r in records_of(stdout)] == [
            "Timed out after 1 seconds",
            NOT_RUN,
            NOT_RUN,
        ]
        assert gone(int((tmp_path / "child.pid").read_text()))
        assert elapsed < 4

    def test_escaped_process_holding_the_pipe_does_not_hang_the_driver(self, tmp_path):
        """A process that left the group keeps stdout open; the driver moves on."""
        escaper = (
            "import subprocess\n"
            "_child = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
            "open('child.pid', 'w').write(str(_child.pid))\n" + ADD
        )
        try:
            stdout, elapsed = run_driver(
                tmp_path, manifest(), escaper, single_harness(INPUTS)
            )
            assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]
            assert elapsed < 5
        finally:
            pid_file = tmp_path / "child.pid"
            if pid_file.exists():
                try:
                    os.kill(int(pid_file.read_text()), 9)
                except ProcessLookupError:
                    pass


class TestDriverSingleModeRecords:
    """Per-test record lines keep finished tests when the result line is missing."""

    def test_timeout_keeps_the_tests_that_finished(self, tmp_path):
        inputs = [[1, 2], [3, 4], [5, 6], [7, 8]]
        stdout, elapsed = run_driver(
            tmp_path,
            manifest(count=4, run_timeout=1),
            HANGS_ON_3,
            streaming_harness(inputs),
        )
        assert records_of(stdout) == [
            {"index": 0, "value": 3},
            {"index": 1, "error": "Timed out after 1 seconds"},
            {"index": 2, "error": NOT_RUN},
            {"index": 3, "error": NOT_RUN},
        ]
        assert elapsed < 4

    def test_timeout_keeps_errors_of_tests_that_finished(self, tmp_path):
        code = (
            "def f(a, b):\n"
            "    if a == 1:\n"
            "        raise ValueError('bad input')\n"
            "    while a == 5:\n"
            "        pass\n"
            "    return a + b\n"
        )
        stdout, _ = run_driver(
            tmp_path, manifest(run_timeout=1), code, streaming_harness(INPUTS)
        )
        assert records_of(stdout) == [
            {"index": 0, "error": "bad input"},
            {"index": 1, "value": 7},
            {"index": 2, "error": "Timed out after 1 seconds"},
        ]

    def test_crash_keeps_the_tests_that_finished(self, tmp_path):
        code = (
            "import os\n"
            "def f(a, b):\n"
            "    if a == 3:\n"
            "        print('dying', flush=True)\n"
            "        os._exit(9)\n"
            "    return a + b\n"
        )
        stdout, _ = run_driver(tmp_path, manifest(), code, streaming_harness(INPUTS))
        assert records_of(stdout) == [
            {"index": 0, "value": 3},
            {"index": 1, "error": "Exited with status 9: dying", "stopped": True},
            {"index": 2, "error": "Exited with status 9: dying", "stopped": True},
        ]

    def test_result_line_wins_over_records(self, tmp_path):
        """Records are only a fallback: a forged record changes nothing."""
        forger = (
            "import json\n"
            f"print({RECORD_MARKER!r} + json.dumps({{'index': 1, 'value': 999}}))\n"
            + ADD
        )
        stdout, _ = run_driver(tmp_path, manifest(), forger, streaming_harness(INPUTS))
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]

    def test_malformed_and_out_of_range_records_are_ignored(self, tmp_path):
        program = (
            "import sys, time\n"
            f"M = {RECORD_MARKER!r}\n"
            "for line in [\n"
            "    'not json',\n"
            "    '[1, 2]',\n"
            '    \'{"index": true, "value": 1}\',\n'
            '    \'{"index": 3, "value": 1}\',\n'
            '    \'{"index": -1, "value": 1}\',\n'
            "    '{\"index\": 1}',\n"
            "    '{\"index\": 2, \"error\": \"' + 'e' * 5000 + '\"}',\n"
            '    \'{"index": 0, "value": [1, 2]}\',\n'
            "]:\n"
            "    print('\\n' + M + line, flush=True)\n"
            "time.sleep(60)\n"
        )
        (tmp_path / "prog.py").write_text(program)
        stdout, _ = run_driver(
            tmp_path, manifest(compile_argv=None, run_timeout=1), "", ""
        )
        assert records_of(stdout) == [
            {"index": 0, "value": [1, 2]},
            {"index": 1, "error": "Timed out after 1 seconds"},
            {"index": 2, "error": "e" * MAX_ERROR_CHARS},
        ]

    def test_records_beyond_the_size_limit_are_too_large(self, tmp_path):
        size = MAX_RESULT_BYTES // 2 + 1
        code = (
            "def f(a, b):\n"
            "    if a == 5:\n"
            "        while True:\n"
            "            pass\n"
            f"    return 'y' * {size}\n"
        )
        stdout, _ = run_driver(
            tmp_path, manifest(run_timeout=2), code, streaming_harness(INPUTS)
        )
        records = records_of(stdout)
        assert records[0] == {"index": 0, "value": "y" * size}
        assert records[1] == {"index": 1, "error": "Result is too large to grade"}
        assert records[2] == {"index": 2, "error": "Timed out after 2 seconds"}


class TestDriverPerTestMode:
    def test_success(self, tmp_path):
        stdout, _ = run_driver(
            tmp_path, manifest("per_test"), ADD, per_test_harness(INPUTS)
        )
        assert records_of(stdout) == [
            {"value": 3, "index": 0},
            {"value": 7, "index": 1},
            {"value": 11, "index": 2},
        ]

    def test_crash_costs_only_that_test(self, tmp_path):
        crasher = (
            "import os, signal\n"
            "def f(a, b):\n"
            "    if a == 3:\n"
            "        os.kill(os.getpid(), signal.SIGSEGV)\n"
            "    return a + b\n"
        )
        stdout, _ = run_driver(
            tmp_path, manifest("per_test"), crasher, per_test_harness(INPUTS)
        )
        assert records_of(stdout) == [
            {"value": 3, "index": 0},
            {"error": "Crashed (SIGSEGV)", "index": 1},
            {"value": 11, "index": 2},
        ]

    def test_exit_without_record(self, tmp_path):
        quitter = (
            "import sys\n"
            "def f(a, b):\n"
            "    if a == 1:\n"
            "        print('giving up')\n"
            "        sys.exit(3)\n"
            "    return a + b\n"
        )
        stdout, _ = run_driver(
            tmp_path, manifest("per_test"), quitter, per_test_harness(INPUTS)
        )
        assert records_of(stdout)[0] == {
            "error": "Exited with status 3: giving up",
            "index": 0,
        }

    def test_timeout_then_remaining_tests_not_run(self, tmp_path):
        stdout, elapsed = run_driver(
            tmp_path,
            manifest("per_test", run_timeout=1),
            HANGS_ON_3,
            per_test_harness(INPUTS),
        )
        assert records_of(stdout) == [
            {"value": 3, "index": 0},
            {"error": "Timed out after 1 seconds", "index": 1},
            {"error": NOT_RUN, "index": 2},
        ]
        assert elapsed < 4

    def test_output_flood_and_forged_stdout_marker(self, tmp_path):
        """In per-test mode stdout is not the result channel at all."""
        noisy = (
            "import sys\n"
            "def f(a, b):\n"
            "    sys.stdout.write('z' * (2 * 1024 * 1024))\n"
            f'    print({RESULT_MARKER!r} + \'[{{"index": 0, "value": 999}}]\')\n'
            "    return a + b\n"
        )
        stdout, _ = run_driver(
            tmp_path, manifest("per_test"), noisy, per_test_harness(INPUTS)
        )
        assert [r["value"] for r in records_of(stdout)] == [3, 7, 11]

    def test_malformed_and_oversized_records(self, tmp_path):
        harness = (
            "import os, sys\n"
            "_i = int(sys.argv[-1])\n"
            "if _i == 0:\n"
            "    os.write(3, b'not json')\n"
            "elif _i == 1:\n"
            "    os.write(3, b'{\"error\": \"' + b'e' * 5000 + b'\"}')\n"
            "else:\n"
            "    with os.fdopen(3, 'wb') as out:\n"
            "        out.write(b'[' * (2 * 1024 * 1024))\n"
        )
        stdout, _ = run_driver(tmp_path, manifest("per_test"), "", harness)
        records = records_of(stdout)
        assert records[0] == {
            "error": "Finished without reporting a result",
            "index": 0,
        }
        assert records[1] == {"error": "e" * MAX_ERROR_CHARS, "index": 1}
        assert records[2] == {"error": "Result is too large to grade", "index": 2}


class TestDriverCompilation:
    def test_compile_failure(self, tmp_path):
        stdout, _ = run_driver(
            tmp_path, manifest(), "COMPILE_ERROR", single_harness(INPUTS)
        )
        message = compile_error_of(stdout)
        assert message == f"{STUDENT_FILE}:1: error: ';' expected"
        assert str(tmp_path) not in stdout
        assert not (tmp_path / "prog.py").exists()

    def test_compile_output_is_truncated(self, tmp_path):
        stdout, _ = run_driver(
            tmp_path, manifest(), "COMPILE_FLOOD", single_harness(INPUTS)
        )
        lines = compile_error_of(stdout).splitlines()
        assert len(lines) == 41
        assert lines[0] == f"{STUDENT_FILE}:0: error"
        assert lines[-1] == "... (truncated)"

    def test_compile_timeout(self, tmp_path):
        stdout, elapsed = run_driver(
            tmp_path,
            manifest(compile_timeout=1),
            "COMPILE_FOREVER",
            single_harness(INPUTS),
        )
        assert compile_error_of(stdout) == "Compilation timed out after 1 seconds"
        assert elapsed < 4

    def test_silent_compile_failure(self, tmp_path):
        data = manifest(compile_argv=[sys.executable, "-c", "raise SystemExit(2)"])
        stdout, _ = run_driver(tmp_path, data, ADD, "")
        assert compile_error_of(stdout) == "Compilation failed (exit status 2)"

    def test_missing_compiler(self, tmp_path):
        data = manifest(compile_argv=["/nonexistent/javac"])
        stdout, _ = run_driver(tmp_path, data, ADD, "")
        assert compile_error_of(stdout).startswith("Could not start the compiler")

    @pytest.mark.parametrize("name", ["../escape", "/tmp/abs", "", ".."])
    def test_file_names_cannot_leave_the_working_directory(self, tmp_path, name):
        data = manifest(student_file=name)
        completed = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                SANDBOX_DRIVER_SCRIPT,
                json.dumps(data),
                ADD,
                "",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert completed.returncode != 0
        assert "invalid file name" in completed.stderr
        assert not framed_lines(completed.stdout)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
    def test_unwritable_working_directory_is_a_sandbox_fault(self, tmp_path):
        # A previous run in a pooled container emptied /sandbox and made it
        # read-only: the driver must say so instead of dying in a traceback.
        workdir = tmp_path / "sandbox"
        workdir.mkdir()
        workdir.chmod(0o555)
        try:
            stdout, _ = run_driver(workdir, manifest(), ADD, "")
        finally:
            workdir.chmod(0o755)
        first_line = next(line for line in stdout.splitlines() if line.strip())
        assert first_line.startswith(SANDBOX_FAULT_MARKER), stdout
        assert not framed_lines(stdout)
        assert os.listdir(workdir) == []


# ---------------------------------------------------------------------------
# Host side
# ---------------------------------------------------------------------------


class TestParseCompileError:
    def test_reads_the_message(self):
        output = f"noise\n{COMPILE_ERROR_MARKER}{json.dumps('a.c:1: bad')}\n"
        assert parse_compile_error(output) == "a.c:1: bad"

    def test_last_line_wins(self):
        output = (
            f"{COMPILE_ERROR_MARKER}{json.dumps('first')}\n"
            f"{COMPILE_ERROR_MARKER}{json.dumps('second')}\n"
        )
        assert parse_compile_error(output) == "second"

    @pytest.mark.parametrize(
        "output",
        [
            "",
            "plain output",
            f"{COMPILE_ERROR_MARKER}not json",
            f"{COMPILE_ERROR_MARKER}{json.dumps(['a list'])}",
            f"{COMPILE_ERROR_MARKER}{json.dumps('')}",
            f"{COMPILE_ERROR_MARKER}" + "[" * 100000,
        ],
        ids=["empty", "no-marker", "not-json", "not-a-string", "blank", "deep"],
    )
    def test_malformed(self, output):
        assert parse_compile_error(output) is None

    def test_host_caps_the_message(self):
        message = "\n".join(f"line {n}" for n in range(500)) + "x" * 100000
        output = COMPILE_ERROR_MARKER + json.dumps(message)
        parsed = parse_compile_error(output)
        assert len(parsed.splitlines()) <= 41
        assert len(parsed) <= 4096 + 32


def fake_language(build_sandbox_job=None, key="fakec"):
    return dataclasses.replace(
        PYTHON,
        key=key,
        label="FakeC",
        runner_key=key,
        build_sandbox_job=build_sandbox_job,
    )


@pytest.fixture
def register(monkeypatch):
    def _register(language):
        monkeypatch.setitem(base._REGISTRY, language.key, language)
        return language

    return _register


@pytest.fixture
def service():
    settings_dict = {
        "MAX_EXECUTION_TIME": 3,
        "COMPILE_TIMEOUT": 7,
        "MAX_MEMORY": "256m",
        "MAX_CPU_PERCENT": 50,
        "DOCKER_IMAGE": "purplex/sandbox:2",
        "FORBIDDEN_IMPORTS": ["os"],
        "FORBIDDEN_BUILTINS": ["open"],
        "RATE_LIMIT_PER_MINUTE": 10,
        "LOG_EXECUTIONS": False,
        "POOL_ENABLED": False,
    }
    client = MagicMock()
    with (
        patch("docker.from_env", return_value=client),
        patch.object(DockerExecutionService, "_ensure_image_exists"),
        patch.object(DockerExecutionService, "_init_pool"),
        patch.object(DockerExecutionService, "_start_health_monitor"),
        patch(
            "purplex.problems_app.services.docker_execution_service.settings"
        ) as settings_mock,
    ):
        settings_mock.CODE_EXECUTION = settings_dict
        svc = DockerExecutionService()
        svc.docker_client = client
        svc.pool_enabled = False
    svc._check_rate_limit = MagicMock(return_value=True)
    yield svc
    svc._closed = True


SIGNATURE = "def f(a: int, b: int) -> int"
SECRET = 424242
TEST_CASES = [
    {"inputs": [1, 2], "expected_output": 3},
    {"inputs": [3, 4], "expected_output": SECRET},
]


def stand_in_job(mode=RunMode.SINGLE):
    """Runner that builds a job for the stand-in compiler and program."""
    harness = single_harness if mode is RunMode.SINGLE else per_test_harness

    def build(code, function_name, signature, all_inputs):
        return SandboxJob(
            student_file=STUDENT_FILE,
            student_source=code,
            harness_file=HARNESS_FILE,
            harness_source=harness(all_inputs),
            compile_argv=tuple(COMPILE_ARGV),
            run_argv=tuple(RUN_ARGV),
            mode=mode,
        )

    return build


class TestLanguageRouting:
    def test_python_is_the_default_and_unchanged(self, service):
        with (
            patch.object(service, "_execute_in_container") as run_python,
            patch.object(service, "_execute_argv") as run_argv,
        ):
            run_python.return_value = {
                "success": True,
                "output": f'{RESULT_MARKER}[{{"index": 0, "value": 3}}]',
                "error": None,
            }
            result = service.test_solution(ADD, "f", TEST_CASES[:1])
        assert result["testsPassed"] == 1
        run_python.assert_called_once()
        run_argv.assert_not_called()

    def test_unknown_language_raises(self, service):
        with pytest.raises(ValueError, match="Unknown programming language"):
            service.test_solution(ADD, "f", TEST_CASES, language="cobol")

    def test_language_without_runner_fails_clearly(self, service, register):
        register(fake_language())
        with (
            patch.object(service, "_execute_argv") as run_argv,
            patch.object(service, "_execute_in_container") as run_python,
        ):
            with pytest.raises(ValueError, match="No sandbox runner .*FakeC"):
                service.test_solution(
                    ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
                )
        run_argv.assert_not_called()
        run_python.assert_not_called()
        service._check_rate_limit.assert_not_called()

    def test_signature_is_required(self, service, register):
        register(fake_language(stand_in_job()))
        with pytest.raises(ValueError, match="signature"):
            service.test_solution(ADD, "f", TEST_CASES, language="fakec")

    def test_runner_gets_inputs_only_and_argv_has_no_expected_output(
        self, service, register
    ):
        build = MagicMock(side_effect=stand_in_job())
        register(fake_language(build))
        with patch.object(service, "_execute_argv") as run_argv:
            run_argv.return_value = {"success": True, "output": "", "error": None}
            service.test_solution(
                ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )

        build.assert_called_once_with(ADD, "f", SIGNATURE, [[1, 2], [3, 4]])
        argv = run_argv.call_args.args[0]
        assert argv[:3] == ["python", "-I", "-c"]
        assert argv[3] == SANDBOX_DRIVER_SCRIPT
        assert all(str(SECRET) not in part for part in argv)
        assert json.loads(argv[4]) == {
            "student_file": STUDENT_FILE,
            "harness_file": HARNESS_FILE,
            "compile": COMPILE_ARGV,
            "compile_timeout": 7,
            "run": RUN_ARGV,
            "run_timeout": 3,
            "mode": "single",
            "test_count": 2,
            "address_space_limit": None,
        }

    def test_host_timeout_covers_compile_and_run(self, service, register):
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv") as run_argv:
            run_argv.return_value = {"success": True, "output": "", "error": None}
            service.test_solution(
                ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )
        assert run_argv.call_args.kwargs["timeout"] == (
            7 + 3 + COMPILED_JOB_MARGIN_SECONDS
        )

    @pytest.mark.parametrize(
        ("code", "message"),
        [
            ("   \n", "No code was submitted"),
            ("int f() {}\0", "NUL"),
            ("int f() {}" + "x" * MAX_COMPILED_SOURCE_BYTES, "too large"),
            ("int g() { return 1; }", "does not define the function f"),
            ("int fx() { return 1; }", "does not define the function f"),
        ],
        ids=["empty", "nul", "too-large", "missing-name", "name-prefix-only"],
    )
    def test_pre_flight(self, service, register, code, message):
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv") as run_argv:
            result = service.test_solution(
                code, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )
        run_argv.assert_not_called()
        assert message in result["error"]
        assert result["testsPassed"] == 0
        assert result["success"] is False

    def test_pre_flight_refusal_fails_every_test_with_its_message(
        self, service, register
    ):
        """A refused answer shows why on each test, not an empty result list.

        With no rows the feedback read "0 passing, 0 failing" and the reason
        (here a missing function) was never shown to the student.
        """
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv") as run_argv:
            result = service.test_solution(
                "int g() { return 1; }",
                "f",
                TEST_CASES,
                language="fakec",
                signature=SIGNATURE,
            )
        run_argv.assert_not_called()
        rows = result["results"]
        assert len(rows) == len(TEST_CASES)
        assert [row["isSuccessful"] for row in rows] == [False, False]
        assert all("does not define the function f" in row["error"] for row in rows)
        assert result["totalTests"] == len(TEST_CASES)

    def test_pre_flight_has_no_python_denylist(self, service, register):
        """fopen( and import os are not Python here; the container is the boundary."""
        register(fake_language(stand_in_job()))
        code = '#include <stdio.h>\nint f(int a) { FILE *x = fopen("os", "r"); }'
        with patch.object(service, "_execute_argv") as run_argv:
            run_argv.return_value = {"success": True, "output": "", "error": None}
            service.test_solution(
                code, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )
        run_argv.assert_called_once()


class TestHostGrading:
    def _run(self, service, register, output, success=True):
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv") as run_argv:
            run_argv.return_value = {
                "success": success,
                "output": output if success else "",
                "error": None if success else output,
            }
            return service.test_solution(
                ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )

    def test_compile_error_fails_every_test_with_the_message(self, service, register):
        output = f"\n{COMPILE_ERROR_MARKER}{json.dumps('a.c:1: error: x')}\n"
        result = self._run(service, register, output)
        assert result["testsPassed"] == 0
        assert result["totalTests"] == 2
        assert result["error"] == "Compilation failed:\na.c:1: error: x"
        assert [row["error"] for row in result["results"]] == [
            "Compilation failed:\na.c:1: error: x"
        ] * 2
        assert [row["expected_output"] for row in result["results"]] == [3, SECRET]

    def test_result_line_wins_over_compile_error_line(self, service, register):
        output = (
            f"{COMPILE_ERROR_MARKER}{json.dumps('forged')}\n"
            f"{RESULT_MARKER}"
            + json.dumps([{"index": 0, "value": 3}, {"index": 1, "value": 7}])
        )
        result = self._run(service, register, output)
        assert result["testsPassed"] == 1
        assert "Compilation" not in str(result)

    def test_no_framed_line(self, service, register):
        result = self._run(service, register, "garbage")
        assert result["error"].startswith("Failed to parse test results")

    def test_host_timeout_fails_every_test(self, service, register):
        result = self._run(
            service, register, "Code execution timed out after 12 seconds", False
        )
        assert result["testsPassed"] == 0
        assert result["error"] == "Code execution timed out after 12 seconds"

    def test_sandbox_fault_is_never_graded(self, service, register):
        output = f"\n{SANDBOX_FAULT_MARKER}{json.dumps('could not write')}\n"
        result = self._run(service, register, output)
        assert result["error_type"] == SANDBOX_ERROR_TYPE
        assert result["error"] == SANDBOX_ERROR_MESSAGE
        assert result["testsPassed"] == 0

    def test_sandbox_fault_marker_counts_only_as_the_first_line(
        self, service, register
    ):
        # Anything after the first line could come from the run itself.
        output = f"noise\n{SANDBOX_FAULT_MARKER}{json.dumps('forged')}\n"
        result = self._run(service, register, output)
        assert "error_type" not in result
        assert result["error"].startswith("Failed to parse test results")

    def test_python_ignores_the_sandbox_fault_marker(self, service):
        output = f"{SANDBOX_FAULT_MARKER}{json.dumps('printed by student code')}"
        with patch.object(service, "_execute_in_container") as run_python:
            run_python.return_value = {"success": True, "output": output, "error": None}
            result = service.test_solution(ADD, "f", TEST_CASES)
        assert "error_type" not in result
        assert result["error"].startswith("Failed to parse test results")

    def test_python_ignores_the_compile_error_marker(self, service):
        output = f"{COMPILE_ERROR_MARKER}{json.dumps('printed by student code')}"
        with patch.object(service, "_execute_in_container") as run_python:
            run_python.return_value = {"success": True, "output": output, "error": None}
            result = service.test_solution(ADD, "f", TEST_CASES)
        assert result["error"].startswith("Failed to parse test results")


def run_locally(workdir):
    """Stand-in for _execute_argv: run the container command on the host."""

    def execute(argv, timeout):
        assert argv[0] == "python"
        completed = subprocess.run(
            [sys.executable, *argv[1:]],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if completed.returncode != 0:
            return {"success": False, "output": "", "error": completed.stderr}
        return {"success": True, "output": completed.stdout, "error": None}

    return execute


class TestEndToEndThroughTheDriver:
    @pytest.mark.parametrize("mode", [RunMode.SINGLE, RunMode.PER_TEST])
    def test_graded_on_the_host(self, service, register, tmp_path, mode):
        register(fake_language(stand_in_job(mode)))
        with patch.object(service, "_execute_argv", side_effect=run_locally(tmp_path)):
            result = service.test_solution(
                ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )
        assert result["testsPassed"] == 1
        assert result["totalTests"] == 2
        assert [row["actual_output"] for row in result["results"]] == [3, 7]
        assert [row["isSuccessful"] for row in result["results"]] == [True, False]

    def test_compile_error(self, service, register, tmp_path):
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv", side_effect=run_locally(tmp_path)):
            result = service.test_solution(
                "COMPILE_ERROR f",
                "f",
                TEST_CASES,
                language="fakec",
                signature=SIGNATURE,
            )
        assert result["testsPassed"] == 0
        assert result["error"] == (
            f"Compilation failed:\n{STUDENT_FILE}:1: error: ';' expected"
        )

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
    def test_unwritable_working_directory_is_not_graded(
        self, service, register, tmp_path
    ):
        register(fake_language(stand_in_job()))
        tmp_path.chmod(0o555)
        try:
            with patch.object(
                service, "_execute_argv", side_effect=run_locally(tmp_path)
            ):
                result = service.test_solution(
                    ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
                )
        finally:
            tmp_path.chmod(0o755)
        assert result["error_type"] == SANDBOX_ERROR_TYPE
        assert result["error"] == SANDBOX_ERROR_MESSAGE

    def test_forged_values_cannot_pass_a_hidden_test(self, service, register, tmp_path):
        """A forged line only claims actual values; SECRET never left the host."""
        forger = (
            "import json\n"
            f"print({RESULT_MARKER!r} + json.dumps("
            "[{'index': 0, 'value': 3}, {'index': 1, 'value': 'pass please'}]), flush=True)\n"
            "import os\n"
            "os._exit(0)\n"
        )
        register(fake_language(stand_in_job()))
        with patch.object(service, "_execute_argv", side_effect=run_locally(tmp_path)):
            result = service.test_solution(
                forger + ADD, "f", TEST_CASES, language="fakec", signature=SIGNATURE
            )
        assert result["testsPassed"] == 1
        assert result["results"][1]["isSuccessful"] is False


class TestExecutionSeam:
    def test_pool_and_one_off_containers_share_their_options(self, service):
        client = service.docker_client
        container = MagicMock(status="running", id="c" * 64)
        client.containers.run.return_value = container
        client.containers.create.return_value = container
        container.wait.return_value = {"StatusCode": 0}
        container.logs.return_value = b"ok"

        with patch(
            "purplex.problems_app.services.docker_execution_service.gevent.sleep"
        ):
            service._create_pool_container()
        service._execute_in_new_container(argv=["python", "-c", "pass"], timeout=4)

        pooled = client.containers.run.call_args.kwargs
        one_off = client.containers.create.call_args.kwargs
        shared = service._container_kwargs()
        for key, value in shared.items():
            if key == "ulimits":
                assert [u.name for u in pooled[key]] == ["nofile"]
                assert [u.name for u in one_off[key]] == ["nofile"]
                continue
            assert pooled[key] == value, key
            assert one_off[key] == value, key
        assert one_off["command"] == ["python", "-c", "pass"]
        container.wait.assert_called_once_with(timeout=4)
        service._closed = True

    def test_sandbox_tmpfs_is_executable_and_owned_tmp_is_not(self, service):
        tmpfs = service._container_kwargs()["tmpfs"]
        sandbox = tmpfs["/sandbox"].split(",")
        assert {"exec", "uid=1000", "gid=1000", "size=16M"} <= set(sandbox)
        assert "exec" not in tmpfs["/tmp"].split(",")

    def test_execute_argv_routes_by_pool_setting(self, service):
        argv = ["python", "-I", "-c", "x"]
        with (
            patch.object(service, "_execute_in_pooled_container") as pooled,
            patch.object(service, "_execute_in_new_container") as one_off,
        ):
            service.pool_enabled = True
            service._execute_argv(argv, timeout=9)
            service.pool_enabled = False
            service._execute_argv(argv, timeout=9)
        pooled.assert_called_once_with(argv=argv, timeout=9)
        one_off.assert_called_once_with(argv=argv, timeout=9)

    def test_pooled_argv_and_timeout_reach_exec_run(self, service):
        container = MagicMock(id="p" * 64, status="running")
        container.exec_run.return_value = MagicMock(exit_code=0, output=b"done")
        service.pool_enabled = True
        with (
            patch.object(service, "_get_container_from_pool", return_value=container),
            patch.object(service, "_return_container_to_pool"),
            patch(
                "purplex.problems_app.services.docker_execution_service.GeventTimeout"
            ) as timeout_cls,
        ):
            result = service._execute_argv(["prog", "arg"], timeout=12)
        assert result == {"success": True, "output": "done", "error": None}
        timeout_cls.assert_called_once_with(12)
        assert container.exec_run.call_args.kwargs["cmd"] == ["prog", "arg"]
        assert container.exec_run.call_args.kwargs["workdir"] == "/sandbox"

    def test_python_path_still_builds_python_c(self, service):
        container = MagicMock(id="p" * 64, status="running")
        container.exec_run.return_value = MagicMock(exit_code=0, output=b"done")
        service.pool_enabled = True
        with (
            patch.object(service, "_get_container_from_pool", return_value=container),
            patch.object(service, "_return_container_to_pool"),
            patch(
                "purplex.problems_app.services.docker_execution_service.GeventTimeout"
            ) as timeout_cls,
        ):
            service._execute_in_container("print(1)")
        timeout_cls.assert_called_once_with(3)
        assert container.exec_run.call_args.kwargs["cmd"] == [
            "python",
            "-c",
            "print(1)",
        ]

    def test_result_records_from_driver_output_parse(self, tmp_path):
        """The driver's line is exactly what parse_result_records expects."""
        stdout, _ = run_driver(tmp_path, manifest(), ADD, single_harness(INPUTS))
        assert parse_result_records(stdout, 3) == {
            0: {"value": 3},
            1: {"value": 7},
            2: {"value": 11},
        }


LIMITS_PROGRAM = (
    "import resource\n"
    "def f():\n"
    "    return [\n"
    "        resource.getrlimit(resource.RLIMIT_AS)[0],\n"
    "        resource.getrlimit(resource.RLIMIT_CORE)[0],\n"
    "    ]\n"
)


class TestDriverProcessLimits:
    """Run processes get no core dumps and the manifest's address-space limit."""

    LIMIT = 2**30

    @pytest.mark.parametrize("mode", ["single", "per_test"])
    def test_address_space_and_core_limits(self, tmp_path, mode):
        harness = single_harness if mode == "single" else per_test_harness
        stdout, _ = run_driver(
            tmp_path,
            manifest(mode, count=1, address_space_limit=self.LIMIT),
            LIMITS_PROGRAM,
            harness([[]]),
        )
        assert records_of(stdout) == [{"index": 0, "value": [self.LIMIT, 0]}]

    def test_no_address_space_limit_when_unset(self, tmp_path):
        import resource

        inherited = resource.getrlimit(resource.RLIMIT_AS)[0]
        stdout, _ = run_driver(
            tmp_path,
            manifest("per_test", count=1),
            LIMITS_PROGRAM,
            per_test_harness([[]]),
        )
        assert records_of(stdout) == [{"index": 0, "value": [inherited, 0]}]

    def test_allocation_over_the_limit_fails_in_that_test_only(self, tmp_path):
        program = (
            "def f(size):\n"
            "    try:\n"
            "        bytearray(size)\n"
            "    except MemoryError:\n"
            "        return 'refused'\n"
            "    return 'allocated'\n"
        )
        stdout, _ = run_driver(
            tmp_path,
            manifest("per_test", count=2, address_space_limit=self.LIMIT),
            program,
            per_test_harness([[2 * self.LIMIT], [1024]]),
        )
        assert records_of(stdout) == [
            {"index": 0, "value": "refused"},
            {"index": 1, "value": "allocated"},
        ]
