"""
Mock OpenAI client for development and testing.

Provides a drop-in replacement for openai.OpenAI() that returns
deterministic responses without requiring an API key or network access.

Used by AITestGenerationService and SegmentationService when
USE_MOCK_OPENAI=true. Follows the MockFirebaseAuth pattern from
purplex/users_app/mock_firebase.py.

Safety: Cannot activate in production — blocked by two independent guards:
  1. config.use_mock_openai property returns False for non-dev envs
  2. MockOpenAIClient.__init__ raises RuntimeError if PURPLEX_ENV=production
"""

import json
import logging
import os
import re

logger = logging.getLogger(__name__)

# Matches the variation prompt from ai_generation_service._variation_system_prompt;
# the prompt lists one "# implementation" stub per requested version.
_VARIATION_REQUEST = re.compile(r"implementations? of a function called (\w+)")
_VARIATION_STUB = re.compile(r"^\s*# implementation\b", re.MULTILINE)
# The fence of the first stub: "python", or the language of a typed prompt
# (``_typed_variation_prompt``: Java, C), whose stubs are "// implementation"
# lines.
_VARIATION_FENCE = re.compile(r"Format your response as:\n```(\w+)\n")
_TYPED_VARIATION_STUB = re.compile(r"^\s*// implementation\b", re.MULTILINE)
# The reference code block of a segmentation prompt, in any language.
_SEGMENTATION_CODE = re.compile(r"```\w+\n(.*?)\n```", re.DOTALL)


class _MockMessage:
    """Mimics openai.types.chat.ChatCompletionMessage."""

    def __init__(self, content: str):
        self.content = content
        self.role = "assistant"


class _MockChoice:
    """Mimics openai.types.chat.Choice."""

    def __init__(self, content: str):
        self.message = _MockMessage(content)
        self.index = 0
        self.finish_reason = "stop"


class _MockCompletion:
    """Mimics openai.types.chat.ChatCompletion."""

    def __init__(self, content: str):
        self.choices = [_MockChoice(content)]
        self.model = "mock-gpt"
        self.id = "mock-completion"
        self.usage = None


class _MockCompletions:
    """Mimics openai.resources.chat.Completions."""

    def create(self, *, model, messages, **kwargs):
        """Route to the appropriate mock response based on system prompt content."""
        system_content = ""
        for msg in messages:
            if msg.get("role") == "system":
                system_content = msg.get("content", "")
                break

        if _VARIATION_REQUEST.search(system_content):
            content = self._variation_response(messages, system_content)
        elif "ONE-TO-ONE MAPPING RULES" in system_content:
            content = self._segmentation_response(messages, system_content)
        else:
            content = "Mock response: unrecognized call pattern"

        logger.info(f"[MockOpenAI] Generated response for model={model}")
        return _MockCompletion(content)

    def _variation_response(self, messages, system_content) -> str:
        """Return as many code variations as the prompt asks for.

        The count is the number of ``# implementation`` stubs in the prompt
        built by ``_variation_system_prompt`` (five for EiPL and Prompt, one
        for Probeable Spec). Each variation is the reference solution.

        The reference solution is injected as a developer/mock_context message
        by _generate_eipl_variations when mock mode is active.
        """
        reference_solution = None
        for msg in messages:
            if msg.get("role") == "developer" and msg.get("name") == "mock_context":
                reference_solution = msg.get("content", "")

        match = _VARIATION_REQUEST.search(system_content)
        func_name = match.group(1) if match else "unknown"
        fence_match = _VARIATION_FENCE.search(system_content)
        if fence_match and fence_match.group(1) != "python":
            return self._typed_variation_response(
                fence_match.group(1), func_name, system_content, reference_solution
            )
        count = len(_VARIATION_STUB.findall(system_content)) or 1

        if reference_solution:
            code = reference_solution.strip()
        else:
            code = f"def {func_name}(*args, **kwargs):\n    pass"

        blocks = []
        for i in range(count):
            comment = f"# variation {i + 1}\n" if i > 0 else ""
            blocks.append(f"```python\n{comment}{code}\n```")
        return "\n\n".join(blocks)

    @staticmethod
    def _typed_variation_response(
        fence, func_name, system_content, reference_solution
    ) -> str:
        """The variation response for a typed prompt (Java, C).

        One fenced copy of the reference solution per ``// implementation``
        stub, each after the first preceded by a ``// variation N`` comment.
        """
        count = len(_TYPED_VARIATION_STUB.findall(system_content)) or 1
        if reference_solution:
            code = reference_solution.strip()
        elif fence == "c":
            code = f"void {func_name}(void) {{\n}}"
        else:
            code = f"public static void {func_name}() {{\n}}"
        blocks = []
        for i in range(count):
            comment = f"// variation {i + 1}\n" if i > 0 else ""
            blocks.append(f"```{fence}\n{comment}{code}\n```")
        return "\n\n".join(blocks)

    def _segmentation_response(self, messages, system_content) -> str:
        """Return a 2-segment JSON response (relational comprehension level).

        Parses reference code line count from the system prompt (the first
        fenced block, whatever its language) to produce valid code_lines
        mappings.
        """
        code_match = _SEGMENTATION_CODE.search(system_content)
        num_lines = len(code_match.group(1).strip().split("\n")) if code_match else 3

        user_text = ""
        for msg in messages:
            if msg.get("role") == "user":
                raw = msg.get("content", "")
                # Strip the "Please analyze this prompt: " prefix that
                # segmentation_service.py adds, so segment text matches
                # the verbatim-substring contract against the raw student input
                prefix = "Please analyze this prompt: "
                user_text = raw[len(prefix) :] if raw.startswith(prefix) else raw
                break

        mid = max(1, num_lines // 2)
        return json.dumps(
            {
                "segments": [
                    {
                        "id": 1,
                        "text": user_text[: len(user_text) // 2] or "function setup",
                        "code_lines": list(range(1, mid + 1)),
                    },
                    {
                        "id": 2,
                        "text": user_text[len(user_text) // 2 :] or "computation",
                        "code_lines": list(range(mid + 1, num_lines + 1))
                        or [num_lines],
                    },
                ]
            }
        )


class _MockChat:
    """Mimics openai.resources.Chat."""

    def __init__(self):
        self.completions = _MockCompletions()


class MockOpenAIClient:
    """Drop-in replacement for openai.OpenAI().

    Implements the interface subset used by AITestGenerationService and
    SegmentationService: client.chat.completions.create().
    """

    def __init__(self, api_key=None):
        if os.environ.get("PURPLEX_ENV") == "production":
            raise RuntimeError("MockOpenAIClient cannot be used in production")
        self.chat = _MockChat()
        self.api_key = api_key or "mock-api-key"
        logger.info("[MockOpenAI] Initialized mock OpenAI client")
