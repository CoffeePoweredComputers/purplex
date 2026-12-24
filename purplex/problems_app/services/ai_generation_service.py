"""AI-powered code generation service."""

import logging
import re
from typing import Any

from django.conf import settings

from ..languages import DEFAULT_LANGUAGE, Language, get_language, language_for

logger = logging.getLogger(__name__)

_NUMBER_WORDS = {
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
}


def _variation_system_prompt(
    function_name: str,
    count: int,
    language: Language | None = None,
    signature: str | None = None,
    show_signature: bool = False,
) -> str:
    """Build the system prompt asking the LLM for ``count`` implementations.

    The mock LLM (``mock_openai.py``) recognises this prompt by its
    ``implementation(s) of a function called`` wording and returns one version
    per ``implementation`` stub, so keep the two in step. For Python and
    ``count=5`` the text is the original EiPL prompt, unchanged.

    Languages with a ``signature_stub`` (Java) get ``_typed_variation_prompt``
    instead, which needs the problem's canonical ``signature``. For Python the
    signature is left out unless ``show_signature`` is set (Prompt problems):
    then it is stated as in the typed prompt, and each stub shows it.

    Raises:
        ValueError: ``count`` is below 1, or a typed language's prompt has no
            usable ``signature``.
    """
    if count < 1:
        raise ValueError(f"count must be at least 1, got {count}")
    language = language or get_language(DEFAULT_LANGUAGE)
    if language.signature_stub is not None:
        return _typed_variation_prompt(function_name, count, language, signature)
    shown_signature = (signature or "").strip().rstrip(":") if show_signature else ""
    number = _NUMBER_WORDS.get(count, str(count))
    if count == 1:
        request = (
            f"Create exactly one implementation of a function called {function_name}"
        )
        guidelines = [
            "Make the code beginner-friendly and avoid unnecessary built-in functions",
            f"The function MUST be named exactly: {function_name}. If it is not the grading mechanism will fail.",
            "Return only the function implementation, no additional text or comments",
        ]
    else:
        request = f"Create {number} different implementations of a function called {function_name}"
        guidelines = [
            "Each implementation MUST be different",
            "Make the code beginner-friendly and avoid unnecessary built-in functions",
            f"Each function MUST be named exactly: {function_name}. If it is not the grading mechanism will fail.",
            "Return only the function implementations, no additional text or comments",
        ]
    numbered = "\n".join(f"{i}. {g}" for i, g in enumerate(guidelines, start=1))
    labels = (
        ["implementation"]
        if count == 1
        else [f"implementation {i}" for i in range(1, count + 1)]
    )
    stubs = "".join(
        f"```{language.fence}\n"
        + (
            f"{shown_signature}:\n    {language.comment_prefix} {label}"
            if shown_signature
            else language.function_stub(function_name, label)
        )
        + "\n```\n"
        for label in labels
    )
    signature_section = (
        "Signature (use it exactly; the parameter and return types matter):\n"
        f"{shown_signature}\n\n"
        if shown_signature
        else ""
    )
    return (
        f"\n{request} based on the user's description.\n"
        "The function should match this problem:\n\n"
        f"{signature_section}"
        f"Guidelines:\n{numbered}\n\n"
        f"Format your response as:\n{stubs}"
    )


def _typed_variation_prompt(
    function_name: str, count: int, language: Language, signature: str | None
) -> str:
    """The variation prompt for a language whose types matter (Java).

    Unlike the Python prompt it names the language, gives the exact signature
    rendered in that language, and adds the language's ``prompt_rules`` (the
    code shape its sandbox runner accepts). Each stub shows that signature.

    Raises:
        ValueError: ``signature`` is missing or not usable in the language.
    """
    if not signature:
        raise ValueError(f"A {language.label} prompt needs the function signature")
    rendered = language.render_signature(signature)
    number = _NUMBER_WORDS.get(count, str(count))
    if count == 1:
        request = (
            f"Create exactly one implementation of a function called "
            f"{function_name} in {language.label}"
        )
        guidelines = [
            "Make the code beginner-friendly and avoid unnecessary library calls",
            f"The function MUST be named exactly: {function_name} and MUST have "
            "exactly the signature above. If it is not the grading mechanism "
            "will fail.",
            *language.prompt_rules,
            "Return only the function implementation, no additional text",
        ]
    else:
        request = (
            f"Create {number} different implementations of a function called "
            f"{function_name} in {language.label}"
        )
        guidelines = [
            "Each implementation MUST be different",
            "Make the code beginner-friendly and avoid unnecessary library calls",
            f"Each function MUST be named exactly: {function_name} and MUST have "
            "exactly the signature above. If it is not the grading mechanism "
            "will fail.",
            *language.prompt_rules,
            "Put each implementation in its own code block",
            "Return only the function implementations, no additional text",
        ]
    numbered = "\n".join(f"{i}. {g}" for i, g in enumerate(guidelines, start=1))
    labels = (
        ["implementation"]
        if count == 1
        else [f"implementation {i}" for i in range(1, count + 1)]
    )
    stubs = "".join(
        f"```{language.fence}\n{language.signature_stub(signature, label)}\n```\n"
        for label in labels
    )
    return (
        f"\n{request} based on the user's description.\n"
        "The function should match this problem.\n\n"
        f"Language: {language.label}\n"
        "Signature (use it exactly; the parameter and return types matter):\n"
        f"{rendered}\n\n"
        f"Guidelines:\n{numbered}\n\n"
        f"Format your response as:\n{stubs}"
    )


def _extract_variations(
    content: str, language: Language, function_name: str
) -> list[str]:
    """The code versions in an LLM response that define ``function_name``.

    Python keeps its original extraction exactly. Other languages tolerate the
    usual deviations: a fence tag in other case or with spaces, untagged
    fences, or no fences at all (the language's ``split_functions``, which
    drops prose between methods). A version is kept when it defines
    ``function_name``: the language's own check, or a header of the shape
    ``<type> function_name(<parameters>) {``. A block that only calls the
    function (an "example usage") is dropped: it cannot compile, and kept it
    would count as a failed version and push a real one out. A class wrapper
    or a missing ``static`` is left to the sandbox runner's policy
    (unwrapped, or a compile error that counts as a failed version).
    """
    if language.signature_stub is None:
        code_blocks = re.findall(
            rf"```{re.escape(language.fence)}\n(.*?)\n```", content, re.DOTALL
        )

        # If no code blocks found, try splitting by function definitions
        if not code_blocks:
            code_blocks = language.split_functions(content)

        # Validate that we have the expected function name
        return [
            code.strip()
            for code in code_blocks
            if language.defines_function(code, function_name)
        ]

    flags = re.DOTALL | re.IGNORECASE
    code_blocks = re.findall(
        rf"```[ \t]*{re.escape(language.fence)}[ \t]*\r?\n(.*?)```", content, flags
    )
    if not code_blocks:
        code_blocks = re.findall(r"```[ \t]*\r?\n(.*?)```", content, re.DOTALL)
    if not code_blocks:
        code_blocks = language.split_functions(content)
    # A header: a type (or a "*" of a C pointer type) right before the name,
    # a parameter list (never nested parentheses: no supported parameter
    # type has any), optionally Java's "throws ...", then the body's brace.
    # A call has none of that: "int r = f(new int[]{1});", "g(f(a));".
    header = re.compile(
        rf"(?:[\w$\]>]\s+|\*\s*){re.escape(function_name)}\s*\([^()]*\)"
        rf"\s*(?:throws\s+[\w$.,\s]+)?\{{"
    )
    return [
        code.strip()
        for code in code_blocks
        if language.defines_function(code, function_name) or header.search(code)
    ]


class AITestGenerationService:
    """
    Service for generating test cases using AI.

    Uses the OpenAI Python SDK, which works with any OpenAI-compatible API:
    OpenAI, Meta Llama (via /compat/v1/), Virginia Tech ARC, etc.
    Set OPENAI_BASE_URL to point to your preferred provider.

    Uses synchronous clients for compatibility with gevent workers in production.
    Gevent handles I/O concurrency naturally without requiring async/await.
    """

    def __init__(self):
        self.client = None
        self.model_name = None

        # Mock mode takes priority
        if getattr(settings, "USE_MOCK_OPENAI", False):
            from purplex.problems_app.services.mock_openai import MockOpenAIClient

            self.client = MockOpenAIClient()
            self.model_name = "mock-gpt"
            logger.info("🧪 Using Mock OpenAI provider (USE_MOCK_OPENAI=true)")
            return

        # Initialize OpenAI SDK (works with any OpenAI-compatible API)
        api_key = getattr(settings, "OPENAI_API_KEY", None)
        base_url = getattr(settings, "OPENAI_BASE_URL", None)
        self.model_name = getattr(settings, "GPT_MODEL", "gpt-4o-mini")

        if api_key:
            import openai

            client_kwargs = {"api_key": api_key}
            if base_url:
                client_kwargs["base_url"] = base_url
            self.client = openai.OpenAI(**client_kwargs)
            base_label = f" @ {base_url}" if base_url else ""
            logger.info(f"✅ AI provider ready (model: {self.model_name}{base_label})")
        else:
            logger.warning("⚠️  OPENAI_API_KEY not configured — AI features disabled")

    def _call_ai(self, messages, max_tokens=2000, temperature=0):
        """
        Synchronous AI call via OpenAI SDK.
        Uses sync client for compatibility with gevent workers.
        """
        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            content = response.choices[0].message.content
            logger.info(f"🤖 AI call successful (model: {self.model_name})")
            return content

        except Exception as e:
            logger.error(f"❌ AI call failed: {str(e)}")
            raise

    def _generate_eipl_variations(
        self, problem, user_prompt: str, count: int = 5
    ) -> dict[str, Any]:
        """
        Generate ``count`` code versions of the user's description.
        Uses synchronous client - gevent handles I/O concurrency automatically.
        """
        if not self.client:
            return {
                "success": False,
                "error": "No AI provider configured (set OPENAI_API_KEY)",
                "variations": [],
                "model": None,
            }

        try:
            language = language_for(problem)
            system_prompt = _variation_system_prompt(
                problem.function_name,
                count,
                language,
                signature=problem.function_signature,
                # Prompt problems show students the signature. EiPL keeps its
                # original prompt: there the description alone is graded.
                show_signature=problem.polymorphic_type == "prompt",
            )

            # Build messages for AI API call
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]

            # In mock mode, inject the reference solution so the mock can
            # return code that actually passes Docker test execution
            if getattr(settings, "USE_MOCK_OPENAI", False):
                messages.append(
                    {
                        "role": "developer",
                        "name": "mock_context",
                        "content": problem.reference_solution,
                    }
                )

            # Make synchronous API call - gevent yields during I/O automatically
            # Use 4000 tokens to allow complex algorithms (~40 lines per variation)
            content = self._call_ai(messages=messages, max_tokens=4000, temperature=0)

            # Extract the code versions that define the expected function
            valid_variations = _extract_variations(
                content, language, problem.function_name
            )

            # Require exactly ``count`` variations for a successful generation
            if len(valid_variations) < count:
                logger.warning(
                    f"Insufficient variations generated: {len(valid_variations)}/{count}. "
                    f"User prompt length: {len(user_prompt)} chars"
                )
                return {
                    "success": False,
                    "error": (
                        f"Could not generate enough code variations from your description "
                        f"({len(valid_variations)}/{count} generated). Please try again with a more "
                        "detailed explanation of the code's behavior."
                    ),
                    "variations": valid_variations,
                    "model": self.model_name,
                }

            return {
                "success": True,
                "variations": valid_variations[:count],
                "error": None,
                "model": self.model_name,
            }

        except Exception as e:
            logger.error(f"Failed to generate EIPL variations: {str(e)}")
            return {
                "success": False,
                "error": str(e),
                "variations": [],
                "model": self.model_name,
            }

    def generate_eipl_variations(
        self, problem, user_prompt: str, count: int = 5
    ) -> dict[str, Any]:
        """
        Public entry point for EiPL variation generation.

        Directly calls the synchronous implementation - no event loop complexity needed.
        Works seamlessly with both gevent (production) and prefork (development) workers.
        Gevent automatically handles I/O concurrency via monkey patching.
        """
        return self._generate_eipl_variations(problem, user_prompt, count)
