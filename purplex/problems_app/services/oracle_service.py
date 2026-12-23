"""Call an instructor's reference solution with student-chosen arguments.

Probes and Refute counterexamples ask an oracle: the problem's reference
solution, called once. ``OracleService.call`` is the one entry point, for every
language and every caller. Nothing is graded here, and no expected output is
involved.

- Python runs the child script of ``oracle_sandbox.py``, in a sandbox container
  or as a child of this process (``settings.ORACLE_TRANSPORT``).
- Java and C are compiled with a harness that reads the arguments at run time
  (``Language.build_oracle_job``) and run in a sandbox container. The compiled
  files are kept in Redis, so only the first call of a reference solution pays
  for the compiler.

A student's arguments travel as data (JSON, or the tokens of
``languages/oracle_wire.py``); they are never source code or a command.
"""

import hashlib
import logging
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import redis
from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

from purplex.utils.redis_client import get_rate_limit_client

from ..languages import DEFAULT_LANGUAGE, Language, SandboxJob, get_language
from ..languages.literals import LiteralError
from . import oracle_sandbox
from .docker_execution_service import (
    MAX_ARCHIVE_CHARS,
    ArgumentTooLargeError,
    CallResult,
    DockerExecutionService,
    is_archive,
)
from .docker_service_factory import get_shared_docker_service

logger = logging.getLogger(__name__)

# Oracle calls demo visitors may run at once per worker process, in their own
# pool: demo traffic never waits on, or holds, students' slots.
DEMO_MAX_CONCURRENT = 1

# Shown for a reference solution that does not compile. The compiler's message
# quotes the source, so it only goes to the log.
COMPILE_ERROR = "The reference solution could not be compiled."

# Ordinary in Java and C (0.0 / 0 is no error there), so it is said plainly.
NOT_FINITE_ERROR = "The result is not a finite number (it is NaN or infinity)."

# error_type of failures the languages name differently.
_ERROR_TYPES = {"OutOfMemoryError": "MemoryError"}


def _failure(error_type: str, error: str) -> dict[str, Any]:
    return {"ok": False, "error_type": error_type, "error": error}


def _sandbox_failure() -> dict[str, Any]:
    return _failure("SandboxError", oracle_sandbox.SANDBOX_FAILED)


def oracle_limits(*, demo: bool = False) -> dict[str, Any]:
    """Limits of one call, from ``settings.PROBE_SANDBOX``.

    The settings dict (purplex/settings/base.py) is the single source of the
    values; every key is required. With ``demo``, the call uses the separate
    "demo" pool of DEMO_MAX_CONCURRENT slots.
    """
    config = settings.PROBE_SANDBOX
    return {
        "timeout_s": config["TIMEOUT_SECONDS"],
        "cpu_s": config["CPU_SECONDS"],
        "memory_mb": config["MEMORY_MB"],
        "max_input_bytes": config["MAX_INPUT_BYTES"],
        "max_concurrent": DEMO_MAX_CONCURRENT if demo else config["MAX_CONCURRENT"],
        "queue_timeout_s": config["QUEUE_TIMEOUT_SECONDS"],
        "pool": "demo" if demo else "default",
    }


class OracleService:
    """Runs oracles (reference solutions called with student arguments)."""

    @staticmethod
    def call(
        code: str,
        function_name: str,
        args: dict[str, Any],
        *,
        language: str = DEFAULT_LANGUAGE,
        signature: str | None = None,
        demo: bool = False,
    ) -> dict[str, Any]:
        """Call ``function_name`` from ``code`` once.

        Args:
            code: The reference solution.
            function_name: Name of the function to call.
            args: ``{parameter name: JSON value}``.
            language: Registry key of the reference solution's language.
            signature: The problem's canonical ``def`` signature. Java and C
                need it; Python ignores it.
            demo: An anonymous demo visitor's call. It uses its own slot,
                never the ones students use.

        Returns:
            ``{"ok": True, "result": value}`` or ``{"ok": False,
            "error_type": str, "error": str}``. For Python the result keeps
            tuple, set, frozenset and dict types; for Java and C it is an int,
            float, bool, str or a list of those. ``error_type`` is the
            oracle's exception class name (for a C crash, the signal's name)
            or one of FunctionNotFound, Timeout, InputTooLarge,
            SerializationError, SandboxError, Busy, MemoryError; for Java and
            C also InvalidInput (the arguments do not fit the signature;
            ``error`` may be shown to a student) and CompileError (``error``
            is generic).

        Raises:
            ValueError: ``language`` is not registered.
        """
        limits = oracle_limits(demo=demo)
        lang = get_language(language)
        if lang.key != DEFAULT_LANGUAGE:
            return _call_compiled(lang, code, function_name, args, signature, limits)
        return run_python_oracle(
            settings.ORACLE_TRANSPORT, code, function_name, args, limits
        )

    @staticmethod
    def compile_error(
        code: str, function_name: str, *, language: str, signature: str
    ) -> str | None:
        """Why a reference solution does not compile, for its author.

        The message is the compiler's and quotes the source: show it to
        whoever writes the problem, never to a student. Compiling also fills
        the cache, so the first student's call does not wait for it.

        Args:
            code: The reference solution.
            function_name: Name of the function the oracle will call.
            language: Registry key of a compiled language.
            signature: The problem's canonical ``def`` signature.

        Returns:
            The message, or None when it compiles. Also None when that cannot
            be told now (no sandbox, or no free slot).
        """
        lang = get_language(language)
        try:
            job = _build_job(lang, code, function_name, signature)
        except ValueError as e:
            return str(e)
        # The program is started too, without the arguments: unless the
        # function takes none, the harness ends before calling it.
        result = _run_job(lang, job, function_name, signature, "", oracle_limits())
        if isinstance(result, dict) or result.compile_error is None:
            return None
        if lang.explain_compile_error is None:
            return result.compile_error
        return lang.explain_compile_error(result.compile_error, signature)


# --- Python ---------------------------------------------------------------------


def run_python_oracle(
    transport: str,
    code: str,
    function_name: str,
    args: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    """Call a Python oracle over ``transport`` ("docker" or "process").

    ``OracleService.call`` passes the configured transport; the
    ``oracle_parity_check`` command compares the two.
    """
    if transport == "docker":
        return run_oracle_in_container(code, function_name, args, **limits)
    if transport == "process":
        return oracle_sandbox.run_oracle_sandboxed(code, function_name, args, **limits)
    raise ValueError(f"Unknown ORACLE_TRANSPORT: {transport!r}")


@lru_cache(maxsize=1)
def _child_script() -> str:
    return Path(oracle_sandbox.__file__).read_text(encoding="utf-8")


def run_oracle_in_container(
    code: str,
    function_name: str,
    args: dict[str, Any],
    *,
    timeout_s: float,
    cpu_s: int,
    memory_mb: int,
    max_input_bytes: int,
    max_concurrent: int = 2,
    queue_timeout_s: float = 5.0,
    pool: str = "default",
) -> dict[str, Any]:
    """``oracle_sandbox.run_oracle_sandboxed``, with the child in a container.

    Same arguments, same child script and same outcomes. Two differences: the
    code and arguments together must fit in one argument of the container's
    command (128 KiB), else the outcome is InputTooLarge; and ``timeout_s`` is
    stretched by the container's share of a CPU (see ``_wall_limit``).
    """
    failure = oracle_sandbox.check_input_size(args, max_input_bytes)
    if failure is not None:
        return failure
    request = oracle_sandbox.encode_request(code, function_name, args)

    with oracle_sandbox.oracle_slot(max_concurrent, pool, queue_timeout_s) as busy:
        if busy is not None:
            return busy
        service = _docker_service()
        if service is None:
            return _sandbox_failure()
        try:
            ended = service.run_python_child(
                _child_script(),
                oracle_sandbox.child_args(cpu_s, memory_mb),
                request,
                timeout=_wall_limit(timeout_s, service.max_cpu_percent),
            )
        except ArgumentTooLargeError as e:
            return _failure("InputTooLarge", f"The oracle's request is too large: {e}.")
    if ended is None:
        return _sandbox_failure()
    if ended.timed_out:
        return oracle_sandbox.timeout_failure(timeout_s)
    return oracle_sandbox.read_outcome(ended.returncode, ended.stdout, ended.stderr)


def _wall_limit(timeout_s: float, max_cpu_percent: int) -> float:
    """Wall-clock limit that leaves an oracle the CPU time it is allowed.

    A container with half a CPU needs twice as long for the same work. Without
    this, a 3 s limit would end an oracle after 1.5 s of CPU time, before the
    CPU_SECONDS it may use.
    """
    return timeout_s / min(1.0, max_cpu_percent / 100)


def _docker_service() -> DockerExecutionService | None:
    try:
        return get_shared_docker_service()
    except Exception:
        # Docker is unreachable, or the sandbox image is missing.
        logger.exception("No Docker sandbox for an oracle call")
        return None


# --- Java and C -----------------------------------------------------------------


def _call_compiled(
    lang: Language,
    code: str,
    function_name: str,
    args: dict[str, Any],
    signature: str | None,
    limits: dict[str, Any],
) -> dict[str, Any]:
    failure = oracle_sandbox.check_input_size(args, limits["max_input_bytes"])
    if failure is not None:
        return failure
    try:
        job = _build_job(lang, code, function_name, signature)
    except ValueError as e:
        # Authoring errors, which the editor's checks normally catch.
        logger.error("Oracle %s cannot be built: %s", function_name, e)
        return _failure("CompileError", COMPILE_ERROR)
    try:
        input_text = lang.encode_oracle_args(signature, args)
    except LiteralError as e:
        return _failure("InvalidInput", str(e))
    result = _run_job(lang, job, function_name, signature, input_text, limits)
    if isinstance(result, dict):
        return result
    return _read_call(result, function_name)


def _build_job(
    lang: Language, code: str, function_name: str, signature: str | None
) -> SandboxJob:
    """The job that calls ``function_name``.

    Raises:
        ValueError: The language, signature, name or code is not usable.
    """
    if lang.build_oracle_job is None or lang.encode_oracle_args is None:
        raise ValueError(f"{lang.label} has no oracle harness")
    if not signature:
        raise ValueError("the problem has no function signature")
    if "\0" in code:
        raise ValueError("the code contains a NUL character")
    return lang.build_oracle_job(code, function_name, signature)


def _run_job(
    lang: Language,
    job: SandboxJob,
    function_name: str,
    signature: str,
    input_text: str,
    limits: dict[str, Any],
) -> CallResult | dict[str, Any]:
    """Run ``job`` in a slot; a dict is the outcome of a call that never ran."""
    with oracle_sandbox.oracle_slot(
        limits["max_concurrent"], limits["pool"], limits["queue_timeout_s"]
    ) as busy:
        if busy is not None:
            return busy
        service = _docker_service()
        if service is None:
            return _sandbox_failure()
        image = f"{service.docker_image}@{service.image_id}"
        key = _cache_key(image, lang, function_name, signature, job)

        def run(archive: str | None) -> CallResult:
            return service.run_call(
                job, input_text, run_timeout=limits["timeout_s"], archive=archive
            )

        try:
            result = _run_cached(key, run)
        except ArgumentTooLargeError as e:
            return _failure("InputTooLarge", f"The oracle's request is too large: {e}.")
    return result


def _run_cached(key: str, run: Callable[[str | None], CallResult]) -> CallResult:
    """Run with the compiled files kept under ``key``, or compile and keep them.

    A source that did not compile is not compiled again for a while: every
    probe of a broken problem would otherwise hold a slot for a compiler run.
    """
    compile_error = _recent_compile_error(key)
    if compile_error is not None:
        return CallResult(compile_error=compile_error)
    archive = _load_archive(key)
    if archive is not None:
        result = run(archive)
        if not result.archive_rejected:
            return result
        logger.warning("Compiled oracle %s could not be unpacked; compiling", key)
        _forget_archive(key)
    result = run(None)
    if result.archive is not None:
        _store_archive(key, result.archive)
    if result.compile_error is not None:
        _remember_compile_error(key, result.compile_error)
    return result


# Sources that did not compile: cache key to (time to forget it, compiler's
# message). Kept in this process, not in Redis: the message quotes the source.
COMPILE_ERROR_TTL_SECONDS = 60
_compile_errors: dict[str, tuple[float, str]] = {}


def _recent_compile_error(key: str) -> str | None:
    expires, message = _compile_errors.get(key, (0.0, ""))
    return message if time.monotonic() < expires else None


def _remember_compile_error(key: str, message: str) -> None:
    now = time.monotonic()
    for old in [k for k, (expires, _) in _compile_errors.items() if expires <= now]:
        del _compile_errors[old]
    _compile_errors[key] = (now + COMPILE_ERROR_TTL_SECONDS, message)


def _read_call(result: CallResult, function_name: str) -> dict[str, Any]:
    """Translate what the sandbox reported into the outcome of the call."""
    if result.compile_error is not None:
        logger.error(
            "Oracle %s does not compile: %s", function_name, result.compile_error
        )
        return _failure("CompileError", COMPILE_ERROR)
    if result.record is None:
        logger.error(
            "Oracle %s: sandbox failure: %s", function_name, result.sandbox_error
        )
        return _sandbox_failure()
    if "error" in result.record:
        error = result.record["error"]
        # An error without a type is a return value the harness cannot report.
        error_type = result.record.get("error_type", "SerializationError")
        if error_type == "SandboxError":
            logger.error("Oracle %s: sandbox failure: %s", function_name, error)
            return _sandbox_failure()
        return _failure(_ERROR_TYPES.get(error_type, error_type), error)
    value = result.record["value"]
    if not _is_finite(value):
        # JSON has no NaN or infinity.
        return _failure("SerializationError", NOT_FINITE_ERROR)
    return {"ok": True, "result": value}


def _is_finite(value: Any) -> bool:
    items = value if isinstance(value, list) else [value]
    return not any(
        isinstance(item, float) and item - item != 0  # NaN and infinities
        for item in items
    )


# --- Compiled files in Redis ------------------------------------------------------
#
# A value is "<HMAC>:<archive>". The archive is executable content, so it is
# only used when the HMAC, keyed with SECRET_KEY and taken over the key and the
# archive, matches: whoever can write to Redis cannot put a program there, nor
# move one to another problem. It still only ever runs in a sandbox container.

CACHE_PREFIX = "oracle:compiled:"
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
_HMAC_SALT = "purplex.oracle_service.compiled"
_HMAC_CHARS = 64


def _cache_key(
    image: str,
    lang: Language,
    function_name: str,
    signature: str,
    job: SandboxJob,
) -> str:
    """Key of everything the compiled files depend on.

    The sources as the compiler gets them (the reference solution as the
    language wraps it, and the harness) and the compiler command are part of
    it, so changing any of them in a release needs no version number to be
    raised.
    """
    digest = hashlib.sha256()
    parts = (
        image,
        lang.key,
        job.harness_source,
        *(job.compile_argv or ()),
        function_name,
        signature,
        job.student_source,
    )
    for part in parts:
        data = part.encode("utf-8", errors="surrogatepass")
        digest.update(f"{len(data)}:".encode() + data)
    return CACHE_PREFIX + digest.hexdigest()


def _signature_of(key: str, archive: str) -> str:
    return salted_hmac(_HMAC_SALT, f"{key}:{archive}", algorithm="sha256").hexdigest()


def _load_archive(key: str) -> str | None:
    """The archive under ``key``; None when missing or not one we stored.

    The cache is an optimisation: Redis being down means compiling again.
    """
    try:
        client = get_rate_limit_client()
        # One character more than allowed is enough to see it is too large.
        stored = client.getrange(key, 0, _HMAC_CHARS + 1 + MAX_ARCHIVE_CHARS)
    except (redis.RedisError, UnicodeDecodeError) as e:
        logger.warning("Compiled oracle cache is unreadable: %s", e)
        return None
    if not stored:
        return None
    mac, _, archive = stored.partition(":")
    if is_archive(archive) and constant_time_compare(mac, _signature_of(key, archive)):
        return archive
    logger.warning("Dropped a corrupt compiled oracle: %s", key)
    _forget_archive(key)
    return None


def _store_archive(key: str, archive: str) -> None:
    try:
        get_rate_limit_client().set(
            key, f"{_signature_of(key, archive)}:{archive}", ex=CACHE_TTL_SECONDS
        )
    except redis.RedisError as e:
        logger.warning("Compiled oracle could not be cached: %s", e)


def _forget_archive(key: str) -> None:
    try:
        get_rate_limit_client().delete(key)
    except redis.RedisError as e:
        logger.warning("Compiled oracle could not be dropped: %s", e)
