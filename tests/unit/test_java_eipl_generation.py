"""EiPL and Prompt code generation in Java: prompt, extraction, mock LLM.

The Python prompt, extraction, mock responses and call formatting must stay
exactly what they were before languages existed; the literals pinned here
were taken from master's modules.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.handlers.base import ActivityHandler
from purplex.problems_app.languages import JAVA, PYTHON
from purplex.problems_app.languages.java import PROMPT_RULES
from purplex.problems_app.services import test_grading
from purplex.problems_app.services.ai_generation_service import (
    AITestGenerationService,
    _extract_variations,
    _variation_system_prompt,
)
from purplex.problems_app.services.mock_openai import MockOpenAIClient
from purplex.problems_app.services.segmentation_service import SegmentationService
from tests.factories import EiplProblemFactory, PromptProblemFactory

pytestmark = [pytest.mark.unit]

SIGNATURE = "def countEvens(nums: list[int]) -> int"
RENDERED = "public static int countEvens(int[] nums)"

# master's _variation_system_prompt("double", 5), byte for byte.
PYTHON_PROMPT_5 = (
    "\nCreate five different implementations of a function called double based "
    "on the user's description.\nThe function should match this problem:\n\n"
    "Guidelines:\n1. Each implementation MUST be different\n2. Make the code "
    "beginner-friendly and avoid unnecessary built-in functions\n3. Each "
    "function MUST be named exactly: double. If it is not the grading mechanism "
    "will fail.\n4. Return only the function implementations, no additional "
    "text or comments\n\nFormat your response as:\n"
    + "".join(
        f"```python\ndef double(...):\n    # implementation {i}\n```\n"
        for i in range(1, 6)
    )
)

LOOP = (
    "public static int countEvens(int[] nums) {\n"
    "    int count = 0;\n"
    "    for (int n : nums) {\n"
    "        if (n % 2 == 0) {\n"
    "            count++;\n"
    "        }\n"
    "    }\n"
    "    return count;\n"
    "}"
)
STREAM = (
    "public static int countEvens(int[] nums) {\n"
    "    return (int) Arrays.stream(nums).filter(n -> n % 2 == 0).count();\n"
    "}"
)
WRAPPED = (
    "public class Solution {\n"
    "    public static int countEvens(int[] nums) {\n"
    "        int c = 0;\n"
    "        for (int i = 0; i < nums.length; i++) c += nums[i] % 2 == 0 ? 1 : 0;\n"
    "        return c;\n"
    "    }\n"
    "}"
)
NO_STATIC = (
    "public int countEvens(int[] nums) {\n"
    "    int c = 0;\n"
    "    for (int n : nums) if (n % 2 == 0) c++;\n"
    "    return c;\n"
    "}"
)
INDEXED = (
    "public static int countEvens(int[] nums) {\n"
    "    int evens = 0;\n"
    "    for (int i = 0; i < nums.length; i++) {\n"
    "        if (nums[i] % 2 == 0) evens++;\n"
    "    }\n"
    "    return evens;\n"
    "}"
)
WITH_HELPER = (
    "public static int countEvens(int[] nums) {\n"
    "    int c = 0;\n"
    "    for (int n : nums) if (isEven(n)) c++;\n"
    "    return c;\n"
    "}\n\n"
    "private static boolean isEven(int n) {\n"
    "    return n % 2 == 0;\n"
    "}"
)


class TestPythonPromptUnchanged:
    def test_five(self):
        assert _variation_system_prompt("double", 5) == PYTHON_PROMPT_5

    def test_signature_is_ignored_for_python(self):
        assert (
            _variation_system_prompt(
                "double", 5, PYTHON, signature="def double(x: int) -> int"
            )
            == PYTHON_PROMPT_5
        )


class TestPythonPromptProblemSignature:
    """Prompt problems state the signature, as the Java and C prompts do."""

    @staticmethod
    def system_prompt(problem):
        service = AITestGenerationService.__new__(AITestGenerationService)
        service.client = MagicMock()
        service.model_name = "test-model"
        with (
            override_settings(USE_MOCK_OPENAI=False),
            patch.object(service, "_call_ai", return_value="") as call,
        ):
            service.generate_eipl_variations(problem, "doubles its input")
        return call.call_args.kwargs["messages"][0]["content"]

    @pytest.mark.parametrize("colon", ["", ":"])
    def test_prompt_problem_states_the_signature(self, colon):
        problem = PromptProblemFactory.build(
            function_name="double",
            function_signature=f"def double(x: int) -> int{colon}",
        )
        prompt = self.system_prompt(problem)
        assert (
            "Signature (use it exactly; the parameter and return types matter):\n"
            "def double(x: int) -> int\n\nGuidelines:\n"
        ) in prompt
        for i in range(1, 6):
            assert (
                "```python\ndef double(x: int) -> int:\n"
                f"    # implementation {i}\n```\n"
            ) in prompt
        assert "(...)" not in prompt

    def test_eipl_problem_keeps_the_original_prompt(self):
        problem = EiplProblemFactory.build(
            function_name="double", function_signature="def double(x: int) -> int"
        )
        assert self.system_prompt(problem) == PYTHON_PROMPT_5

    def test_mock_llm_still_answers_every_stub(self):
        problem = PromptProblemFactory.build()
        with override_settings(USE_MOCK_OPENAI=True):
            result = AITestGenerationService().generate_eipl_variations(problem, "x")
        assert result["success"] is True, result["error"]
        assert len(result["variations"]) == 5


class TestJavaPrompt:
    def test_names_language_and_exact_signature(self):
        prompt = _variation_system_prompt("countEvens", 5, JAVA, signature=SIGNATURE)

        assert "five different implementations of a function called countEvens" in (
            prompt
        )
        assert "Language: Java\n" in prompt
        assert f"\n{RENDERED}\n\nGuidelines:\n" in prompt
        for rule in PROMPT_RULES:
            assert rule in prompt
        assert "no class around it and no main method" in prompt
        assert "Do not write package or import declarations" in prompt
        assert "```python" not in prompt
        assert "def " not in prompt

    def test_one_stub_per_version_with_the_signature(self):
        prompt = _variation_system_prompt("countEvens", 5, JAVA, signature=SIGNATURE)

        assert prompt.endswith(
            "Format your response as:\n"
            + "".join(
                f"```java\n{RENDERED} {{\n    // implementation {i}\n}}\n```\n"
                for i in range(1, 6)
            )
        )

    def test_single_version(self):
        prompt = _variation_system_prompt("countEvens", 1, JAVA, signature=SIGNATURE)

        assert "Create exactly one implementation of a function called countEvens" in (
            prompt
        )
        assert prompt.count("```java\n") == 1
        assert "// implementation\n" in prompt

    def test_rendered_types(self):
        prompt = _variation_system_prompt(
            "joinAll",
            5,
            JAVA,
            signature="def joinAll(words: list[str], sep: str, upper: bool) -> str",
        )
        assert (
            "public static String joinAll(String[] words, String sep, boolean upper)"
            in prompt
        )

    def test_needs_a_signature(self):
        with pytest.raises(ValueError, match="needs the function signature"):
            _variation_system_prompt("countEvens", 5, JAVA)

    def test_unsupported_signature_type(self):
        with pytest.raises(ValueError, match="do not support"):
            _variation_system_prompt(
                "f", 5, JAVA, signature="def f(d: dict[str, int]) -> int"
            )


def fenced(*blocks, tag="java"):
    return "\n\n".join(f"```{tag}\n{block}\n```" for block in blocks)


class TestJavaExtraction:
    def test_fenced_versions_with_prose_around_them(self):
        content = (
            "Here are five implementations:\n\n"
            + fenced(LOOP, STREAM)
            + "\n\nThe third one uses a helper:\n"
            + fenced(WITH_HELPER, LOOP, STREAM)
            + "\n\nAll of them count even numbers."
        )
        assert _extract_variations(content, JAVA, "countEvens") == [
            LOOP,
            STREAM,
            WITH_HELPER,
            LOOP,
            STREAM,
        ]

    def test_fence_tag_case_and_spaces(self):
        content = f"```Java\n{LOOP}\n```\n``` java \n{STREAM}\n```"
        assert _extract_variations(content, JAVA, "countEvens") == [LOOP, STREAM]

    def test_crlf_and_no_newline_before_closing_fence(self):
        content = f"```java\r\n{LOOP}```"
        assert _extract_variations(content, JAVA, "countEvens") == [LOOP]

    def test_class_wrapper_and_missing_static_are_kept(self):
        # The runner unwraps the class; a missing static fails to compile
        # with a hint, as for student code. Neither loses the version.
        content = fenced(WRAPPED, NO_STATIC)
        assert _extract_variations(content, JAVA, "countEvens") == [
            WRAPPED,
            NO_STATIC,
        ]

    def test_untagged_fences(self):
        content = f"```\n{LOOP}\n```\n```\n{STREAM}\n```"
        assert _extract_variations(content, JAVA, "countEvens") == [LOOP, STREAM]

    def test_no_fences_drops_the_prose(self):
        content = (
            "Implementation 1:\n"
            + LOOP
            + "\nThis loops over the array.\n\nImplementation 2:\n"
            + STREAM
            + "\nThis uses a stream."
        )
        assert _extract_variations(content, JAVA, "countEvens") == [LOOP, STREAM]

    def test_blocks_without_the_method_are_dropped(self):
        content = fenced(LOOP, "public static int other(int x) {\n    return x;\n}")
        assert _extract_variations(content, JAVA, "countEvens") == [LOOP]

    def test_usage_only_block_is_dropped(self):
        # An "example usage" block calls the method but cannot compile; kept,
        # it would count as a failed version and push the fifth one out.
        usage = "int r = countEvens(new int[]{1, 2, 4}); // 2"
        content = (
            "Example usage:\n"
            + fenced(usage)
            + "\n\nImplementations:\n"
            + fenced(LOOP, STREAM, WITH_HELPER, INDEXED, LOOP)
        )
        assert _extract_variations(content, JAVA, "countEvens") == [
            LOOP,
            STREAM,
            WITH_HELPER,
            INDEXED,
            LOOP,
        ]

    def test_name_must_not_be_part_of_another_name(self):
        content = fenced("static int countEvensFast(int[] a) {\n    return 0;\n}")
        assert _extract_variations(content, JAVA, "countEvens") == []

    def test_mislabelled_fence_still_yields_the_method(self):
        # No java or untagged fence: the method is cut out of the text.
        assert _extract_variations(fenced(LOOP, tag="python"), JAVA, "countEvens") == [
            LOOP
        ]


class TestPythonExtractionUnchanged:
    """The Python branch is the original code (fence, def-split, def check)."""

    def test_fenced(self):
        content = "x\n```python\ndef f(a):\n    return a\n```\n```python\nnope\n```"
        assert _extract_variations(content, PYTHON, "f") == ["def f(a):\n    return a"]

    def test_unfenced_split(self):
        content = "Sure:\ndef f(a):\n    return a\ndef f(b):\n    return b"
        assert _extract_variations(content, PYTHON, "f") == [
            "def f(a):\n    return a",
            "def f(b):\n    return b",
        ]

    def test_tag_case_is_strict(self):
        content = "```Python\ndef f(a):\n    return a\n```"
        # No exact python fence: falls back to the def split, as before.
        assert _extract_variations(content, PYTHON, "f") == [
            "def f(a):\n    return a\n```"
        ]


def run_generation(problem, content):
    """Run _generate_eipl_variations with the LLM's answer fixed."""
    service = AITestGenerationService.__new__(AITestGenerationService)
    service.client = MagicMock()
    service.model_name = "test-model"
    with (
        override_settings(USE_MOCK_OPENAI=False),
        patch.object(service, "_call_ai", return_value=content) as call,
    ):
        result = service.generate_eipl_variations(problem, "counts the evens")
    return result, call.call_args.kwargs["messages"]


class TestJavaGeneration:
    def test_realistic_answer_gives_five_versions(self):
        problem = EiplProblemFactory.build(
            java=True,
            function_name="countEvens",
            function_signature=SIGNATURE,
            reference_solution=LOOP,
        )
        content = (
            "Sure! Here are five different implementations.\n\n"
            "### 1. Simple loop\n"
            + fenced(LOOP)
            + "\n\n### 2. Streams\n"
            + fenced(STREAM)
            + "\n\n### 3. Inside a class\n"
            + fenced(WRAPPED)
            + "\n\n### 4. Helper method\n"
            + fenced(WITH_HELPER)
            + "\n\n### 5. Index loop\n"
            + fenced(INDEXED)
            + "\n\nEach of these returns the number of even values."
        )

        result, messages = run_generation(problem, content)

        assert result["success"] is True, result["error"]
        assert result["variations"] == [
            LOOP,
            STREAM,
            WRAPPED,
            WITH_HELPER,
            INDEXED,
        ]
        system = messages[0]["content"]
        assert RENDERED in system
        assert "```java\n" in system

    def test_too_few_versions_fails(self):
        problem = EiplProblemFactory.build(
            java=True, function_name="countEvens", function_signature=SIGNATURE
        )
        result, _ = run_generation(problem, fenced(LOOP, STREAM))
        assert result["success"] is False
        assert "(2/5 generated)" in result["error"]

    def test_signature_java_cannot_express_is_an_error(self):
        problem = EiplProblemFactory.build(
            java=True,
            function_name="f",
            function_signature="def f(d: dict) -> int",
        )
        service = AITestGenerationService.__new__(AITestGenerationService)
        service.client = MagicMock()
        service.model_name = "test-model"
        result = service.generate_eipl_variations(problem, "something")
        assert result["success"] is False
        assert "do not support" in result["error"]
        service.client.chat.completions.create.assert_not_called()


class TestMockJava:
    def test_mock_returns_the_java_reference_once_per_stub(self):
        problem = EiplProblemFactory.build(java=True)
        with override_settings(USE_MOCK_OPENAI=True):
            service = AITestGenerationService()
            result = service.generate_eipl_variations(problem, "doubles its input")

        assert result["success"] is True, result["error"]
        reference = problem.reference_solution.strip()
        assert result["variations"] == [reference] + [
            f"// variation {i}\n{reference}" for i in range(2, 6)
        ]

    def test_mock_without_reference(self):
        client = MockOpenAIClient()
        system = _variation_system_prompt("countEvens", 5, JAVA, signature=SIGNATURE)
        response = client.chat.completions.create(
            model="mock", messages=[{"role": "system", "content": system}]
        )
        content = response.choices[0].message.content
        assert content.count("```java\n") == 5
        assert "public static void countEvens() {\n}" in content

    def test_mock_segmentation_counts_java_lines(self):
        service = SegmentationService.__new__(SegmentationService)
        prompt = service._create_segmentation_prompt(LOOP, programming_language="java")
        response = MockOpenAIClient().chat.completions.create(
            model="mock",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": "Please analyze this prompt: counts"},
            ],
        )
        segments = json.loads(response.choices[0].message.content)["segments"]
        lines = [line for segment in segments for line in segment["code_lines"]]
        assert sorted(lines) == list(range(1, LOOP.count("\n") + 2))


class TestJavaSegmentationPrompt:
    def test_fence_and_heading(self):
        service = SegmentationService.__new__(SegmentationService)
        prompt = service._create_segmentation_prompt(LOOP, programming_language="java")
        assert (
            f"REFERENCE CODE (Java, lines numbered from 1):\n```java\n{LOOP}\n```"
            in (prompt)
        )
        assert "```python" not in prompt

    def test_python_heading_unchanged(self):
        service = SegmentationService.__new__(SegmentationService)
        code = "def f():\n    return 1"
        prompt = service._create_segmentation_prompt(code)
        assert f"REFERENCE CODE:\n```python\n{code}\n```" in prompt
        assert prompt == service._create_segmentation_prompt(
            code, programming_language="python"
        )

    def test_segment_prompt_passes_the_language(self):
        service = SegmentationService.__new__(SegmentationService)
        service.client = MagicMock()
        service.model_name = "m"
        with (
            patch.object(service, "_call_ai", return_value='{"segments": []}') as call,
            patch.object(service, "_log_segmentation_debug"),
        ):
            service.segment_prompt("counts", LOOP, programming_language="java")
        system = call.call_args.kwargs["messages"][0]["content"]
        assert "```java\n" in system


class TestDisplayedCalls:
    def test_java_values(self):
        assert JAVA.format_value(True) == "true"
        assert JAVA.format_value(False) == "false"
        assert JAVA.format_value(None) == "null"
        assert JAVA.format_value(7) == "7"
        assert JAVA.format_value(2.5) == "2.5"
        assert JAVA.format_value(float("nan")) == "Double.NaN"
        assert JAVA.format_value(float("-inf")) == "Double.NEGATIVE_INFINITY"
        assert JAVA.format_value('say "hi"\n') == '"say \\"hi\\"\\n"'
        assert JAVA.format_value([1, 2]) == "{1, 2}"
        assert JAVA.format_value([True, False]) == "{true, false}"
        assert JAVA.format_value(["a", "b"]) == '{"a", "b"}'
        assert JAVA.format_value([]) == "{}"

    @pytest.mark.parametrize(
        "value", [1, "a", True, None, 2.5, [1, "x", False], {"k": [1]}]
    )
    def test_python_values_unchanged(self, value):
        expected = json.dumps(value) if isinstance(value, str) else repr(value)
        assert PYTHON.format_value(value) == expected

    def test_grading_rows_use_the_language(self):
        test_cases = [{"inputs": [[1, 2], True, "a"], "expected_output": 1}]
        python = test_grading.grade(test_cases, {0: {"value": 1}}, "f")
        java = test_grading.grade(test_cases, {0: {"value": 1}}, "f", JAVA.format_value)
        assert python["results"][0]["function_call"] == 'f([1, 2], True, "a")'
        assert java["results"][0]["function_call"] == 'f({1, 2}, true, "a")'

    def test_handler_call_format(self):
        call = ActivityHandler._format_function_call
        assert call("f", [[1, 2], True], JAVA) == "f({1, 2}, true)"
        assert call("f", "s", JAVA) == 'f("s")'
        assert call("f", [[1, 2], True]) == "f([1, 2], True)"

    def test_display_language(self):
        assert ActivityHandler._display_language(EiplProblemFactory.build()) is None
        assert (
            ActivityHandler._display_language(EiplProblemFactory.build(java=True))
            is JAVA
        )


class TestHandlersSupportJava:
    @pytest.mark.parametrize(
        "problem_type",
        [
            "eipl",
            "prompt",
            "debug_fix",
            "probeable_code",
            "probeable_spec",
            "refute",
        ],
    )
    def test_supported(self, problem_type):
        assert get_handler(problem_type).SUPPORTED_LANGUAGES == (
            "python",
            "java",
            "c",
        )

    @pytest.mark.parametrize("problem_type", ["mcq"])
    def test_python_only(self, problem_type):
        assert get_handler(problem_type).SUPPORTED_LANGUAGES == ("python",)

    def test_prompt_factory_trait(self):
        problem = PromptProblemFactory.build(java=True)
        assert problem.programming_language == "java"
        assert JAVA.defines_function(problem.reference_solution, "analyze")
