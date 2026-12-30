"""What a problem type declares about its authoring panel.

Each handler sets ``AUTHORING``: which pane stays pinned, which tabs follow and
which admin-serializer fields each part holds. ``GET /api/activity-types/``
serves it and the editor draws the panel from it. It is not a form builder: a
name below stands for one hand-written frontend component, so a new name needs
a new component.

A mistake inside a declaration raises ``ValueError`` when the handler is
imported. ``tests/unit/test_authoring_declarations.py`` checks declarations
against the serializers. See ``docs/development/AUTHORING_DECLARATIONS.md``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

# ─── Vocabulary ─────────────────────────────────────────────────

#: Tabs a type can pick from.
SECTIONS: tuple[str, ...] = (
    "basics",
    "tests",
    "hints",
    "levels",
    "stimulus",
    "bug",
    "probes",
    "claim",
    "question",
)

#: Pane slot to the parts an author fills in there, in order.
PANE_SLOTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"function": ("signature", "reference"), "student_preview": ()}
)

#: What can sit under the pane.
PANE_FEET: tuple[str, ...] = ("claim_check", "try_question")

#: Advice shown to the author. A check never blocks saving.
CHECKS: tuple[str, ...] = ("claim_can_fail", "tests_catch_bug")


def _require_known(what: str, name: str, known: tuple[str, ...]) -> None:
    if name not in known:
        raise ValueError(f"Unknown {what} {name!r}; known: {', '.join(known)}")


def _require_own_fields(
    where: str, fields: tuple[str, ...], required: tuple[str, ...]
) -> None:
    extra = [name for name in required if name not in fields]
    if extra:
        raise ValueError(f"{where}: required but not in fields: {', '.join(extra)}")


# ─── Declaration ────────────────────────────────────────────────


@dataclass(frozen=True)
class PanePart:
    """A part of the pinned pane that the author fills in.

    Attributes:
        part: Name, one of the slot's parts in ``PANE_SLOTS``.
        needs: Parts this one builds on, listed before it.
        fields: Admin-serializer fields it holds.
        required: The ``fields`` that must be filled in before saving.
    """

    part: str
    needs: tuple[str, ...] = ()
    fields: tuple[str, ...] = ()
    required: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a required field the part does not hold."""
        _require_own_fields(f"Pane part {self.part!r}", self.fields, self.required)


@dataclass(frozen=True)
class Pane:
    """The pane that stays visible beside the tabs.

    Attributes:
        slot: What fills it, a key of ``PANE_SLOTS``.
        width: Starting width in CSS pixels.
        foot: What sits under it, one of ``PANE_FEET``, or None.
        parts: What the author fills in there: exactly the slot's parts.
        hidden: Whether the editor opens with the pane hidden, for a type
            whose other tabs do not refer to it. The author can show it.
    """

    slot: str
    width: int
    foot: str | None = None
    parts: tuple[PanePart, ...] = ()
    hidden: bool = False

    def __post_init__(self) -> None:
        """Refuse names outside the vocabulary."""
        _require_known("pane slot", self.slot, tuple(PANE_SLOTS))
        if self.foot is not None:
            _require_known("pane foot", self.foot, PANE_FEET)
        names = tuple(part.part for part in self.parts)
        if names != PANE_SLOTS[self.slot]:
            raise ValueError(
                f"Pane slot {self.slot!r} has the parts {PANE_SLOTS[self.slot]}, "
                f"got {names}"
            )


@dataclass(frozen=True)
class Tab:
    """One tab, drawn by the frontend component of its section.

    Attributes:
        section: One of ``SECTIONS``.
        needs: Pane parts and tabs it builds on: the edges of the type's
            dependency graph. Every type also builds on its problem type and
            language, which are not listed.
        fields: Admin-serializer fields it holds. Empty for ``hints``, which
            are saved by their own request.
        required: The ``fields`` that must be filled in before saving,
            whatever the others hold.
    """

    section: str
    needs: tuple[str, ...] = ()
    fields: tuple[str, ...] = ()
    required: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse an unknown section or a required field the tab does not hold."""
        _require_known("section", self.section, SECTIONS)
        _require_own_fields(f"Tab {self.section!r}", self.fields, self.required)


@dataclass(frozen=True)
class Authoring:
    """The authoring panel of one problem type.

    Attributes:
        pane: The pinned pane.
        tabs: The tabs, in the order an author fills them in.
        checks: Advice to run, from ``CHECKS``.
        not_authored: Writable serializer fields the panel leaves alone, each
            with the reason.
    """

    pane: Pane
    tabs: tuple[Tab, ...]
    checks: tuple[str, ...] = ()
    not_authored: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse unknown names, forward or circular needs and repeated fields."""
        object.__setattr__(
            self, "not_authored", MappingProxyType(dict(self.not_authored))
        )
        for check in self.checks:
            _require_known("check", check, CHECKS)
        for name, reason in self.not_authored.items():
            if not reason.strip():
                raise ValueError(f"not_authored field {name!r} needs a reason")

        # Needs may only point backwards, so they cannot form a cycle.
        filled: list[str] = []
        holder = dict.fromkeys(self.not_authored, "not_authored")
        steps = [(part.part, part) for part in self.pane.parts]
        steps += [(tab.section, tab) for tab in self.tabs]
        for name, step in steps:
            if name in filled:
                raise ValueError(f"{name!r} is declared twice")
            for need in step.needs:
                if need not in filled:
                    raise ValueError(
                        f"{name!r} needs {need!r}, which is not declared before it"
                    )
            filled.append(name)
            for field_name in step.fields:
                if field_name in holder:
                    raise ValueError(
                        f"Field {field_name!r} is in both {holder[field_name]!r} "
                        f"and {name!r}"
                    )
                holder[field_name] = name

    def authored_fields(self) -> dict[str, str]:
        """Every field the panel holds, to the name of its pane part or tab."""
        held = {name: part.part for part in self.pane.parts for name in part.fields}
        held.update({name: tab.section for tab in self.tabs for name in tab.fields})
        return held

    def as_dict(self) -> dict[str, Any]:
        """The declaration as ``GET /api/activity-types/`` serves it."""
        return {
            "pane": {
                "slot": self.pane.slot,
                "foot": self.pane.foot,
                "width": self.pane.width,
                "hidden": self.pane.hidden,
                "parts": [
                    {
                        "part": part.part,
                        "needs": list(part.needs),
                        "fields": list(part.fields),
                        "required": list(part.required),
                    }
                    for part in self.pane.parts
                ],
            },
            "tabs": [
                {
                    "section": tab.section,
                    "needs": list(tab.needs),
                    "fields": list(tab.fields),
                    "required": list(tab.required),
                }
                for tab in self.tabs
            ],
            "checks": list(self.checks),
            "not_authored": dict(self.not_authored),
        }


# ─── Shared by several types ────────────────────────────────────


def function_pane(
    width: int,
    foot: str | None = None,
    signature_fields: tuple[str, ...] = ("function_name", "function_signature"),
    hidden: bool = False,
) -> Pane:
    """The pane of every type with code: its signature and reference solution.

    Args:
        width: Starting width in CSS pixels.
        foot: What sits under it, one of ``PANE_FEET``, or None.
        signature_fields: Fields of the signature part, for a type that does
            not store ``function_name``.
        hidden: Whether the editor opens with the pane hidden.
    """
    return Pane(
        slot="function",
        width=width,
        foot=foot,
        hidden=hidden,
        parts=(
            PanePart(
                "signature",
                fields=signature_fields,
                required=("function_signature",),
            ),
            PanePart(
                "reference",
                needs=("signature",),
                fields=("reference_solution",),
                required=("reference_solution",),
            ),
        ),
    )


_BASIC_FIELDS = (
    "title",
    "description",
    "tags",
    "programming_language",
    "difficulty",
    "category_ids",
)

BASICS = Tab("basics", fields=_BASIC_FIELDS, required=("title",))

#: For types whose students see nothing but the description at first.
BASICS_WITH_DESCRIPTION = Tab(
    "basics", fields=_BASIC_FIELDS, required=("title", "description")
)

TESTS = Tab(
    "tests",
    needs=("signature", "reference"),
    fields=("test_cases",),
    required=("test_cases",),
)

#: Comprehension levels, for types whose grading reads them.
LEVELS = Tab(
    "levels",
    needs=("reference",),
    fields=(
        "segmentation_config",
        "segmentation_threshold",
        "requires_highlevel_comprehension",
    ),
)

PROBES = Tab(
    "probes",
    needs=("signature", "tests"),
    fields=(
        "probe_mode",
        "max_probes",
        "refill_seconds",
        "cooldown_attempts",
        "cooldown_refill",
        "probe_first_reminder",
        "default_probe",
    ),
)

#: ``not_authored`` entries every type has.
SYSTEM_FIELDS: Mapping[str, str] = MappingProxyType(
    {
        "created_by": "set by the server when the problem is created",
        "version": "counted by the server on every save",
        "is_active": "hides a problem from students; not part of writing it",
    }
)

#: ``not_authored`` entries of the types whose serializer accepts them.
COMPLETION_FIELDS: Mapping[str, str] = MappingProxyType(
    {
        "completion_threshold": "keeps its default; practice is formative",
        "max_attempts": "attempts are not limited; practice is formative",
    }
)

MEMORY_LIMIT: Mapping[str, str] = MappingProxyType(
    {"memory_limit": "no code runner reads it"}
)
