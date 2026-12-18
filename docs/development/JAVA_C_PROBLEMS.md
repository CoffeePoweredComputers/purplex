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
| Probeable Code / Probeable Spec / Refute | yes | no | no |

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
included: `limits.h`, `math.h`, `stdbool.h`, `stddef.h`, `stdio.h`,
`stdlib.h` and `string.h`. Define helpers before the function that uses them.
Each array parameter is followed by its length (`xs_len`). A returned string or
array must be allocated with `malloc`, and a returned array stores its length
in `*out_len`. Do not name the function after a libc function (`abs`, `pow`,
`strlen` and so on), because it will not compile. Example:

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

- Probeable, Probeable Spec and Refute in Java or C.
- Suggested Trace hints and the Python Tutor debugger for Java and C.
- Converting a problem's code when its language changes. The language cannot
  change once students have submitted.
- Java classes or instance methods, and C programs with `main` or stdin/stdout I/O.
