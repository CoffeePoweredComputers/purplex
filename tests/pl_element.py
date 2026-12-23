"""Load the pl-purplex PrairieLearn element's server code for tests.

PrairieLearn runs the controller with the element's directory first on
``sys.path``; here the element's protocol copy is loaded under the name the
controller imports (``purplex_pl_protocol``) before the controller itself.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

ELEMENT_DIR = (
    Path(__file__).resolve().parent.parent
    / "integrations"
    / "prairielearn"
    / "example-course"
    / "elements"
    / "pl-purplex"
)
PROTOCOL_COPY = ELEMENT_DIR / "purplex_pl_protocol.py"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_element() -> ModuleType:
    """The element controller (pl-purplex.py), freshly loaded."""
    _load("purplex_pl_protocol", PROTOCOL_COPY)
    return _load("pl_purplex_element", ELEMENT_DIR / "pl-purplex.py")


def element_data(
    server_files: Path,
    *,
    uid: str | None = "ada@example.edu",
    variant_seed: int = 675463183,
    panel: str = "question",
    editable: bool = True,
) -> dict:
    """A ``data`` dict shaped like the one PrairieLearn passes an element
    (keys as observed in the prairielearn/prairielearn image of 2026-12-19)."""
    return {
        "params": {},
        "correct_answers": {},
        "submitted_answers": {},
        "raw_submitted_answers": {},
        "format_errors": {},
        "partial_scores": {},
        "score": 0,
        "feedback": {},
        "variant_seed": variant_seed,
        "options": {
            "server_files_course_path": str(server_files),
            "user": (None if uid is None else {"uid": uid, "uin": None, "name": "Ada"}),
            "group": None,
        },
        "panel": panel,
        "editable": editable,
    }
