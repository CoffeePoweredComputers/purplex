# Authoring Java and C Problems

Problems can be written in Python, Java or C. The language is a property of
the problem (`Problem.programming_language`) and is recorded on every
submission (`Submission.programming_language`).

## Where Java and C are available

| Problem type | Python | Java | C |
|---|---|---|---|
| Debug and Fix (`debug_fix`) | yes | yes | yes |
| Explain in Plain Language (`eipl`) | yes | yes | yes |
| Prompt (`prompt`) | yes | yes | yes |
| Probeable Code (`probeable_code`) | yes | yes | yes |
| Probeable Spec (`probeable_spec`) | yes | yes | yes |
| Refute (`refute`) | yes | yes | yes |
| Multiple Choice (`mcq`) | no code | no code | no code |

The editor only offers a language that the problem type supports and that the
server enables. Switching the type to one that does not support the chosen
language resets the language to Python. The server rejects anything else on save.

**Release switch:** `ENABLED_PROGRAMMING_LANGUAGES` (env var, comma-separated,
default `python`; read in `purplex/settings/base.py`). Set it to
`python,java,c` to let instructors choose Java and C. Problems that already
exist in a language keep running when it is turned off, but the language
metadata endpoint (`GET /api/programming-languages/`) stops listing it, so the
editor shows plain text for them.

## Signatures

The signature is always stored as a canonical Python `def` string in
`function_signature`, for example `def countEvens(nums: list[int]) -> int`. For
Java and C the editor shows a structured form (name, typed parameters, return
type) and displays the signature students will see.

Supported types:

| Canonical | Java | C parameter | C return |
|---|---|---|---|
| `int` | `int` (32-bit) | `int` | `int` |
| `float` | `double` | `double` | `double` |
| `bool` | `boolean` | `bool` | `bool` |
| `str` | `String` | `const char*` | `char*` (malloc'd) |
| `list[int]` | `int[]` | `const int* xs, int xs_len` | `int*` plus `int* out_len` |
| `list[float]` | `double[]` | `const double* xs, int xs_len` | `double*` plus `int* out_len` |
| `list[bool]` | `boolean[]` | `const bool* xs, int xs_len` | `bool*` plus `int* out_len` |
| `list[str]` | `String[]` | `const char** xs, int xs_len` | not supported |

Arrays are one-dimensional. There are no nested lists, tuples, sets, dicts or
`None`/`null` values. Integer test values must fit in 32 bits.

## Code conventions

**Java.** Write bare static methods. Do not add a class, `main`, `package` or
`import` (`java.util.*` is already imported). Helper methods must also be
`static`. Example:

```java
public static int countEvens(int[] nums) {
    int count = 0;
    for (int n : nums) {
        if (n % 2 == 0) {
            count++;
        }
    }
    return count;
}
```

**C (C11).** Write functions only, with no `main`. These headers are already
included: `ctype.h`, `float.h`, `limits.h`, `math.h`, `stdbool.h`, `stddef.h`,
`stdint.h`, `stdio.h`, `stdlib.h` and `string.h`. Define helpers before the
function that uses them. Each array parameter is followed by its length (`xs_len`). A returned string or
array must be allocated with `malloc`, and a returned array stores its length
in `*out_len`. Return `""` for an empty string, never `NULL`. Do not name the
function or a helper after a libc function (`abs`, `pow`, `strlen`, `isdigit`,
`toupper` and so on), because it will not compile. Example:

```c
int sumArray(const int* nums, int nums_len) {
    int total = 0;
    for (int i = 0; i < nums_len; i++) {
        total += nums[i];
    }
    return total;
}
```

Test case inputs and expected outputs are JSON values in either language, and
the feedback shows them in the problem's language (`{1, 2}`, `true`).
Use **Test All Cases** in the editor to compile the reference solution and run
it against the tests before saving.

## Probeable and Refute problems

Students call the reference solution with inputs they choose. The values are
JSON on the wire in every language, and are checked against the signature
before anything runs: the same types as above, ints in 32 bits, and no NUL
character in a C string. A Refute submission gets exactly the check its test
step gets.

- **Hidden signature** (Probeable): messages name the parameter and never its
  type. A compile error of submitted code that does not match the signature says
  that the types are hidden, not what they are, and the student page says that
  the types have to be found by probing.
- **Claim predicate** (Refute): always a **Python expression**, whatever the
  problem's language, evaluated on the server over the returned value
  (`result`) and the arguments. Write `result > 0 and x < 5`, not
  `result > 0 && x < 5`; arrays are Python lists. For Java and C problems the
  editor's save is refused when the predicate is not a Python expression, uses
  an unknown name (`true`), or when the known counterexample does not fit the
  signature.
- **A reference solution that does not compile** is logged. Students see a
  fixed message without the compiler's text, which would quote the source. A
  Refute attempt made meanwhile is not graded. Saving a Java or C Refute problem
  compiles the reference and is refused with the compiler's message; Probeable
  problems have **Test All Cases** for that.

### Oracle calls

`OracleService.call` (`purplex/problems_app/services/oracle_service.py`) is the
one entry point, called by `ProbeService` and the Refute handler. It runs in the
web request; anonymous demo visitors use a separate slot.

**Call mode (Java, C).** Graded runs write the test inputs into the generated
harness as literals. An oracle call does not: its harness is generated from the
signature alone and reads the arguments of one call at run time. Student input
therefore never becomes source code, and one compiled program serves every
input.

**Compile cache.** The compiled reference solution and harness are kept in
Redis for 7 days. The key is a hash of everything that affects the result
(sandbox image and its id, language, generated harness, compiler command,
function name, signature, the source file as compiled), so an edited problem
compiles again; entries are authenticated with an HMAC. A missing, damaged or
oversized entry only costs a compile. A compile error is remembered for a
minute in the web worker, so a broken reference is not compiled on every probe.

**The source is not there at run time.** The driver deletes both source files
and restarts itself without them before the compiled program starts, and Java
exceptions do not describe the expression that failed.

**`ORACLE_TRANSPORT`.** Where **Python** oracles run: `docker` (a pooled sandbox
container; production) or `process` (a limited child process of the web worker;
unit and integration tests, which have no sandbox image, and the rollback for
production). Java and C always run in the sandbox.

**Planned removal.** `process` is kept only as the rollback. After production
has run on `docker` for 7 days with a clean `oracle_parity_check`, a follow-up
change (tracked on issue #278) removes the parent side of
`services/oracle_sandbox.py`, the `ORACLE_TRANSPORT` setting,
`oracle_parity_check` and the differential test, and moves the child-process
runner to a test fixture.

## Execution and limits

Code runs in the sandbox image `purplex/sandbox:2` (OpenJDK 17, gcc 12), built
with `python manage.py build_sandbox_image`. The host grades the output, and
expected outputs never enter the container. Compilation has its own time
budget, `CODE_EXEC_COMPILE_TIMEOUT` (default 10 s), on top of
the run time limit (`CODE_EXEC_MAX_TIME`). A compile error is shown to the student as the
compiler's message. C runs one process per test, and a hang uses up the run's
time budget for the tests after it. Java runs every test in one JVM: when a
test hangs, the tests before it keep their results, that test is reported as
timed out and the tests after it as not run.

## Not supported

- Suggested Trace hints and the Python Tutor debugger for Java and C.
- Converting a problem's code when its language changes. The language cannot
  change once students have submitted.
- Java classes or instance methods, and C programs with `main` or stdin/stdout I/O.
