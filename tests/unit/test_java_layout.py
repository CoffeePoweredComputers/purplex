"""Unit tests for how submitted Java code becomes Solution.java.

Covers the policy in languages/java.py: comments and Javadoc are kept,
leading imports move to line 1, one class wrapping all the code is
unwrapped, and a missing ``static`` gets a specific compiler hint. Line n of
the submitted code must stay line n of Solution.java.
"""

import pytest

from purplex.problems_app.languages import JAVA
from purplex.problems_app.languages.java import SOLUTION_PREFIX

pytestmark = pytest.mark.unit

SIG = "def add(a: int, b: int) -> int"
METHOD = "public static int add(int a, int b) {\n    return a + b;\n}\n"


def source(code: str) -> str:
    return JAVA.build_sandbox_job(code, "add", SIG, [[1, 2]]).student_source


def assert_lines_kept(code: str, src: str, *lines: int) -> None:
    """The listed 1-based lines hold the same text in both (line 1 aside)."""
    code_lines = code.splitlines()
    src_lines = src.splitlines()
    for line in lines:
        assert src_lines[line - 1] == code_lines[line - 1], line


class TestBareMethods:
    def test_unchanged(self):
        assert source(METHOD) == f"{SOLUTION_PREFIX}{METHOD}\n}}\n"

    def test_leading_javadoc_and_comments_are_kept(self):
        code = "/**\n * Adds.\n */\n// note\n" + METHOD
        src = source(code)
        assert src.startswith(SOLUTION_PREFIX + "/**\n")
        assert_lines_kept(code, src, 2, 3, 4, 5, 6, 7)


class TestImports:
    def test_imports_move_to_line_one(self):
        code = "import java.util.List;\nimport static java.lang.Math.max;\n" + METHOD
        src = source(code)
        first = src.splitlines()[0]
        assert first.startswith(
            "import java.util.*; import java.util.List; "
            "import static java.lang.Math.max; class Solution {"
        )
        # The import lines are blank now; the method keeps its line numbers.
        assert src.splitlines()[1].strip() == ""
        assert_lines_kept(code, src, 3, 4, 5)

    def test_import_after_a_comment(self):
        code = "// helpers\nimport java.util.Arrays;\n" + METHOD
        first = source(code).splitlines()[0]
        assert "import java.util.Arrays; class Solution {" in first

    def test_import_written_over_lines_is_joined(self):
        code = "import java.util\n    .List;\n" + METHOD
        assert "import java.util .List; class" in source(code).splitlines()[0]

    def test_import_after_a_method_is_left_alone(self):
        code = METHOD + "import java.util.List;\n"
        # Not moved: javac reports it, at the student's own line.
        assert source(code) == f"{SOLUTION_PREFIX}{code}\n}}\n"

    def test_import_inside_a_comment_is_not_moved(self):
        code = "/* import java.util.List; */\n" + METHOD
        assert source(code) == f"{SOLUTION_PREFIX}{code}\n}}\n"


class TestClassWrapper:
    @pytest.mark.parametrize(
        "header",
        ["public class Solution {", "class Solution{", "final class Main {"],
    )
    def test_wrapper_is_unwrapped(self, header):
        code = f"{header}\n{METHOD}}}\n"
        src = source(code)
        lines = src.splitlines()
        assert lines[0] == SOLUTION_PREFIX + " " * len(header)
        assert_lines_kept(code, src, 2, 3, 4)
        # The wrapper's closing brace is gone; only the runner's remains.
        assert src.count("}") == METHOD.count("}") + 1

    def test_wrapper_with_imports_and_javadoc(self):
        code = (
            "import java.util.*;\n"
            "/** The solution. */\n"
            "public class Solution {\n"
            "    /** Adds two ints. */\n"
            "    public static int add(int a, int b) {\n"
            '        String s = "} {";\n'
            "        char c = '}';\n"
            "        return a + b; // }\n"
            "    }\n"
            "}\n"
        )
        src = source(code)
        # The runner's closing brace follows, on a line of its own.
        assert src.endswith(" \n\n}\n")
        assert_lines_kept(code, src, 2, 4, 5, 6, 7, 8, 9)
        assert src.splitlines()[2].strip() == ""
        assert src.splitlines()[9].strip() == ""

    def test_class_followed_by_more_code_is_not_unwrapped(self):
        code = "static class Pair {\n    int a;\n}\n" + METHOD
        assert source(code) == f"{SOLUTION_PREFIX}{code}\n}}\n"

    def test_unbalanced_class_is_not_unwrapped(self):
        code = "public class Solution {\n" + METHOD
        assert source(code) == f"{SOLUTION_PREFIX}{code}\n}}\n"


class TestFunctionName:
    @pytest.mark.parametrize(
        "code",
        [
            "/** Javadoc */\n" + METHOD,
            "import java.util.List;\n" + METHOD,
            "public class Solution {\n" + METHOD + "}\n",
            "// a comment that says static int other(\n" + METHOD,
        ],
    )
    def test_extracted_after_preamble(self, code):
        assert JAVA.extract_function_name(code) == "add"

    def test_comment_does_not_count_as_a_definition(self):
        code = "// public static int add(int a, int b)\nint add(int a) { return a; }"
        assert not JAVA.defines_function(code, "add")
        assert JAVA.defines_function("/** x */\n" + METHOD, "add")


class TestNonStaticHint:
    def test_harness_non_static_error_says_to_add_static(self):
        message = (
            "Main.java:5: error: non-static method add(int,int) cannot be "
            "referenced from a static context\n"
            "            int result = Solution.add(1, 2);\n"
            "                                 ^\n"
            "1 error"
        )
        explained = JAVA.explain_compile_error(message, SIG)
        lines = explained.splitlines()
        assert lines[0] == (
            "Your function must have the signature public static int add(int a, int b)"
        )
        assert lines[1] == "The method must be static: add the static keyword to it"
        assert "Solution.add(1, 2)" not in explained

    def test_other_harness_errors_get_no_static_hint(self):
        message = (
            "Main.java:5: error: cannot find symbol\n"
            "  symbol:   method add(int,int)\n"
            "1 error"
        )
        assert "must be static" not in JAVA.explain_compile_error(message, SIG)
