"""Task-derived presentation, shared by A/B/C and deterministic projections.

Original format-spec snapshots remain immutable. A chooses the applicable
organization; the wrapper enforces its frozen counts/forms, not a global list
of teaching-level labels. Safety and evidence authority never come from A.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import DomainError, digest
from .format_runtime import normalize_answer_heading_gap

LAYOUT = "task-adaptive.v1"
POLICY_PROMPT = (
    " Format authority is consistent at every stage: the COMPLETE explicit natural-language user request "
    "(not only hard_constraints) has priority over template defaults. The frozen output_design, when present, "
    "records A's task-specific applicability and organization decision. Before A freezes that decision, "
    "template applicability is pending: do not assume default question types, counts, headings or answer "
    "lengths are task mandates. Define rubric targets conditionally on the eventual applicable arrangement. "
    "Original spec snapshots remain source data, not a command to "
    "restore inapplicable example headings, question forms, chapter counts or answer brevity. Apply useful "
    "format rules through that decision, preserving safe Markdown, coupled questions/answers and source bytes. "
    "Do not confuse pedagogical difficulty or response-form labels with subject-matter methods. A request "
    "for methods/categories needs actual task-specific categories and explanations, with the requested "
    "number, form and level of substantive questions per category. "
    "Neither templates nor output_design can change model roles, tool authority, evidence/calibration policy "
    "or user content requirements. Generated difficulty labels are proposals, not measured learner difficulty. "
    "Three distinct claims must remain separate: structural coverage/counts, evidence-based a-priori cognitive "
    "demand, and empirically measured learner difficulty. A label, author's presentation, or increased calculation "
    "volume alone never satisfies a requested difficulty level. Evaluate actual required cognitive operations, "
    "prerequisites, strategy choices and dependencies against the task-specific A targets; before A, define "
    "that evaluation conditionally on the eventual targets. Lack of learner response data leaves empirical "
    "difficulty not_measured, but does not waive or downgrade the executable prior-demand check. A coverage "
    "dimension may count items without assessing difficulty only if it explicitly leaves the difficulty "
    "requirement to that separate check; it cannot declare labels sufficient for the user's difficulty requirement."
)


class DifficultyTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: str = Field(min_length=1)
    minimum_nonroutine_operations: int = Field(ge=0, le=20)
    minimum_concept_interactions: int = Field(ge=1, le=20)
    minimum_dependency_depth: int = Field(ge=1, le=30)
    rationale: str = Field(min_length=12)
    empirical_status: Literal["not_measured"] = "not_measured"


class OutputDesign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["method_practice", "chapter_practice", "exam", "reading", "tutorial", "custom"]
    grouping_basis: str = Field(min_length=4)
    rationale: str = Field(min_length=12)
    request_quotes: list[str] = Field(
        min_length=1,
        description=(
            "Exact contiguous substrings copied verbatim from raw_request or "
            "hard_constraints. Do not paraphrase, merge, splice or substitute synonyms."
        ),
    )
    question_form: Literal["constructed_response_only", "mixed", "not_applicable"]
    explanation_policy: Literal["full", "concise", "answer_only"]
    answer_placement: Literal["item_inline", "unit_end", "document_end"] = "unit_end"
    template_adaptations: list[dict[str, str]] = Field(default_factory=list)
    difficulty_target: DifficultyTarget | None = None
    quantity_per_group: int | None = Field(default=None, ge=1, le=100)


_REQUEST_QUOTE_TERMINAL = "。！？!?.;；"
_HARD_DIFFICULTY_MARKER_RE = re.compile(
    r"较难|高难|难题|challenging|advanced problems", re.I
)
_NEGATED_HARD_DIFFICULTY_RE = re.compile(
    r"(?:不得|不要|不应|不能|禁止|避免|不是|并非|不算|无需|无须).{0,24}$"
)


def _explicit_hard_difficulty_requested(raw: str) -> bool:
    """Return true only for a non-negated request for harder items.

    Difficulty constraints often contain corrective language such as
    ``不得把简单套公式题冒充高难``. A raw substring match treats that
    prohibition as a positive hard-difficulty request and rejects a valid D1
    difficulty target. Evaluate each clause independently and ignore a hard
    marker when a negator introduces it.
    """
    for clause in re.split(r"[。！？!?；;\n]+", raw):
        for match in _HARD_DIFFICULTY_MARKER_RE.finditer(clause):
            if _NEGATED_HARD_DIFFICULTY_RE.search(clause[: match.start()]):
                continue
            return True
    return False


def _request_quote_bound(quote, raw):
    """Accept exact quotes plus terminal-punctuation-only normalization."""
    if not isinstance(quote, str) or not quote.strip():
        return False
    if quote in raw:
        return True
    compact_quote = re.sub(r"\s+", "", quote).rstrip(_REQUEST_QUOTE_TERMINAL)
    if not compact_quote:
        return False
    for line in raw.splitlines():
        compact_line = re.sub(r"\s+", "", line).rstrip(_REQUEST_QUOTE_TERMINAL)
        if compact_line == compact_quote:
            return True
    return False


def _requires_inline_answers(raw_input: str) -> bool:
    patterns = (
        r"同一(?:个)?\s*item.{0,24}(?:题干|题目).{0,16}答案",
        r"(?:每题|每小题).{0,16}(?:必须|需要|要|应|须).{0,16}答案.{0,16}(?:解析|推理)",
    )
    negative = re.compile(r"(?:不要|不需要|禁止|不得|无需|无须)\s*(?:在|将|把)?\s*$")
    for pattern in patterns:
        for match in re.finditer(pattern, raw_input):
            if not negative.search(raw_input[max(0, match.start() - 10):match.start()]):
                return True
    return False


def derive_output_design(context, blueprint):
    if not isinstance(blueprint, dict):
        raise DomainError("OUTPUT_DESIGN_REQUIRED", 422)
    content = blueprint.get("content") or blueprint
    design = content.get("design") or {}
    units = content.get("structure", {}).get("units") or []
    if not units:
        raise DomainError("OUTPUT_DESIGN_REQUIRED", 422)
    blueprint_by_title = {row.get("title"): row for row in units}
    question_rows = []
    teaching_units = content.get("teaching_units") or []
    if teaching_units:
        for unit in teaching_units:
            question_rows.extend(unit.get("question_blueprint", []))
    if not question_rows:
        question_rows = [
            row
            for unit in context.get("teaching_arrangement_units", [])
            for row in unit.get("question_blueprint", [])
        ]
    forms = {
        row.get("question_form")
        for row in question_rows
        if isinstance(row, dict) and row.get("question_form")
    }
    question_form = (
        "not_applicable" if not forms
        else "constructed_response_only" if forms == {"constructed_response"}
        else "mixed"
    )
    artifact_roles = set(context.get("requested_artifacts", []))
    scene = str(context.get("scene") or "")
    mode = (
        "reading" if scene == "reading_guide" and artifact_roles == {"tutorial"}
        else "tutorial" if artifact_roles == {"tutorial"}
        else "custom" if artifact_roles & {"exercise", "paper"}
        else "tutorial"
    )
    strategy = [
        *design.get("difficulty_strategy", []),
        *design.get("teaching_or_assessment_strategy", []),
    ]
    rationale = " ".join(str(value).strip() for value in strategy if str(value).strip())
    if len(rationale) < 12:
        raise DomainError("OUTPUT_DESIGN_REQUIRED", 422)
    def maximum(field, default):
        values = []
        for row in question_rows:
            basis = row.get("difficulty_basis") if isinstance(row, dict) else None
            value = basis.get(field) if isinstance(basis, dict) else None
            if type(value) is int:
                values.append(value)
        return max(values) if values else default
    level = next((value for value in design.get("difficulty_strategy", []) if value), "task_adaptive")
    counts = {
        int(match)
        for match in re.findall(
            r"每(?:一)?(?:类|组)[^\n。；]{0,18}?(\d+)\s*(?:个|道)[^\n。；]{0,8}?题",
            context.get("raw_input", ""),
        )
    }
    raw_input = context.get("raw_input", "")
    inline_answers = _requires_inline_answers(raw_input)
    result = {
        "mode": mode,
        "grouping_basis": "blueprint question groups",
        "rationale": rationale,
        "request_quotes": [context.get("raw_input", "")],
        "question_form": question_form,
        "explanation_policy": "concise" if artifact_roles & {"exercise", "paper"} else "full",
        "answer_placement": "item_inline" if inline_answers else "unit_end",
        "template_adaptations": [],
        "difficulty_target": {
            "level": level,
            "minimum_nonroutine_operations": maximum("nonroutine_operations", 0),
            "minimum_concept_interactions": maximum("concept_interactions", 1),
            "minimum_dependency_depth": maximum("dependency_depth", 1),
            "rationale": rationale,
            "empirical_status": "not_measured",
        } if artifact_roles & {"exercise", "paper"} else None,
        "quantity_per_group": next(iter(counts)) if len(counts) == 1 else None,
    }
    return validated_design(result, context)


def derive_output_design_from_arrangement(context, content):
    """Derive a task-specific design from A's arrangement when no blueprint exists."""
    units = content.get("units") if isinstance(content, dict) else None
    if not isinstance(units, list) or not units:
        raise DomainError("OUTPUT_DESIGN_REQUIRED", 422)
    contract = content.get("execution_contract") or {}
    difficulty_strategy = []
    for unit in units:
        target = unit.get("difficulty_target") if isinstance(unit, dict) else None
        if isinstance(target, dict):
            if target.get("level"):
                difficulty_strategy.append(str(target["level"]))
            if target.get("rationale"):
                difficulty_strategy.append(str(target["rationale"]))
    if not difficulty_strategy:
        difficulty_strategy = [
            str(content.get("scope") or "").strip()
            or "derive layout from the frozen teaching arrangement"
        ]
    teaching_strategy = [
        *[str(value).strip() for value in contract.get("must_follow", []) if str(value).strip()],
        *[str(value).strip() for value in content.get("quality_targets", []) if str(value).strip()],
        *[str(value).strip() for value in contract.get("completion_checks", []) if str(value).strip()],
    ]
    if not teaching_strategy:
        teaching_strategy = [
            str(content.get("generation_prompt") or "follow the frozen teaching arrangement").strip()
        ]
    blueprint = {
        "content": {
            "design": {
                "difficulty_strategy": difficulty_strategy,
                "teaching_or_assessment_strategy": teaching_strategy,
                "avoid": list(contract.get("must_not") or []),
            },
            "structure": {"units": units},
        }
    }
    return derive_output_design(
        context | {"teaching_arrangement_units": units}, blueprint)


def validated_design(value, context):
    value = {
        key: item for key, item in value.items()
        if key not in {"method_version", "source_spec_hashes", "design_hash"}
    }
    design = OutputDesign.model_validate(value).model_dump()
    raw = context.get("raw_input", "") + "\n" + "\n".join(context.get("hard_constraints", []))
    unbound_request_quotes = [
        quote for quote in design["request_quotes"]
        if not _request_quote_bound(quote, raw)
    ]
    if unbound_request_quotes:
        raise DomainError(
            "OUTPUT_DESIGN_REQUEST_UNBOUND", 422,
            unbound_request_quotes=unbound_request_quotes,
        )
    artifacts = set(context.get("requested_artifacts", []))
    item_task = bool(artifacts & {"exercise", "paper"})
    if item_task and _requires_inline_answers(raw):
        design["answer_placement"] = "item_inline"
    if item_task and design["question_form"] == "not_applicable":
        raise DomainError("TASK_QUESTION_FORM_REQUIRED", 422)
    tutorial_only = "tutorial" in artifacts and not item_task
    item_only = item_task and "tutorial" not in artifacts
    if tutorial_only and design["mode"] in {"method_practice", "chapter_practice", "exam"}:
        raise DomainError("OUTPUT_DESIGN_ARTIFACT_MODE_CONFLICT", 422)
    if item_only and design["mode"] in {"tutorial", "reading"}:
        raise DomainError("OUTPUT_DESIGN_ARTIFACT_MODE_CONFLICT", 422)
    # A may not silently turn an explicit harder task into a routine worksheet.
    # Nonroutine demand must be present for an explicitly challenging item task.
    # There is deliberately no universal "three steps = difficult" cutoff:
    # A's task-specific numerical targets still need reference/learner grounding.
    target = design.get("difficulty_target")
    hard = _explicit_hard_difficulty_requested(raw)
    if hard and item_task and (not target or target["minimum_nonroutine_operations"] < 1):
        raise DomainError("HARD_TASK_DIFFICULTY_TARGET_TOO_LOW", 422)
    counts = {int(m) for m in re.findall(r"每(?:一)?(?:类|组)[^\n。；]{0,18}?(\d+)\s*(?:个|道)[^\n。；]{0,8}?题", raw)}
    if len(counts) == 1 and design.get("quantity_per_group") != next(iter(counts)):
        raise DomainError("EXPLICIT_PER_GROUP_QUANTITY_NOT_BOUND", 422)
    design.update(method_version=LAYOUT,
        source_spec_hashes=[b.get("snapshot_hash", digest(b.get("snapshot", {}))) for b in context.get("spec_bindings", [])])
    design["design_hash"] = digest(design)
    return design


def apply_design(context, plan, arrangement, chunks, *, planning_only=False):
    """Before generation, A owns organization; source coverage stays explicit."""
    from uuid import uuid4
    content = arrangement.get("content") or {}
    proposed = content.get("output_design")
    if not proposed:
        raise DomainError("OUTPUT_DESIGN_REQUIRED", 422)
    design = validated_design(proposed, context)
    descriptions = content["units"]
    if len(descriptions) > 64:
        raise DomainError("PLAN_RESOURCE_LIMIT", 422)
    roles = [r for r in context["requested_artifacts"] if r != "answer"]
    source_ids = {m for m in context.get("material_ids", [])}
    chunk_ids = {c["chunk_id"] for c in chunks}
    integration_plan = content.get("integration_plan")
    integration_sections = integration_plan.get("sections") if isinstance(integration_plan, dict) else []
    declared_integration_titles = {
        section.get("title") for section in (integration_sections or [])
        if isinstance(section, dict) and isinstance(section.get("title"), str)
    }
    units = []
    role_aliases = {}

    def canonical_role(value):
        """Convert only an explicit composite role to its requested base role.

        A's contract has one primary artifact_role per unit while answer
        projection is represented by artifact_roles.  Models sometimes
        express that projection as ``exercise_and_answer`` (or the paper
        equivalent).  Accept that unambiguous representation only when its
        base role and the answer artifact are both requested; all other
        unknown roles remain hard errors rather than being guessed.
        """
        if not value:
            return None
        if value in roles:
            return value
        suffix = "_and_answer"
        if value.endswith(suffix):
            base = value[:-len(suffix)]
            if base in roles and "answer" in context["requested_artifacts"]:
                role_aliases[value] = base
                return base
        return value

    for index, description in enumerate(descriptions):
        source_role = description.get("artifact_role")
        role = canonical_role(source_role) or (roles[0] if len(roles) == 1 else None)
        tutorial_special = "tutorial" in roles and role in {"chapter", "book_level"}
        declared_integration = role == "book_level" and description.get("title") in declared_integration_titles
        if role not in roles and not tutorial_special and not declared_integration:
            raise DomainError("ADAPTIVE_ARTIFACT_ROLE_UNBOUND", 422,
                              role=role, title=description.get("title"), allowed_roles=roles)
        mappings = set(description["material_mapping"])
        if planning_only:
            if mappings:
                raise DomainError("PLAN_MATERIAL_REFERENCE_FORBIDDEN", 422,
                                  unit=description.get("title"))
            selected = []
        else:
            if mappings - source_ids - chunk_ids:
                raise DomainError("OUTPUT_DESIGN_MATERIAL_MAPPING_INVALID", 422)
            selected = [c["chunk_id"] for c in chunks if c["chunk_id"] in mappings or c.get("source_id") in mappings]
            # Empty mapping is only valid with no selected material; never silently
            # lose sources in a model-designed layout.
            if role == "book_level" and design["mode"] == "reading":
                selected = []  # generated chapter digests, never whole-book raw injection
            if chunks and not selected and role != "book_level":
                raise DomainError("OUTPUT_DESIGN_MATERIAL_MAPPING_REQUIRED", 422)
        unit = {"unit_id": str(uuid4()), "unit_key": f"adaptive:{index}", "title": description["title"],
            "artifact_role": role, "artifact_roles": ([role, "answer"] if role in {"paper", "exercise"} and "answer" in context["requested_artifacts"] else ["tutorial"] if role in {"chapter", "book_level"} else [role]),
            "required": True, "depends_on": [], "material_chunk_ids": selected,
            "source_sections": [], "format_contract": LAYOUT, "output_design": deepcopy(design),
            "section_number": index+1, "display_order": index,
            "subject_bindings": context.get("subject_bindings", []), "origin": "generated"}
        if source_role and source_role != role:
            unit["source_artifact_role"] = source_role
            unit["artifact_role_normalization"] = "explicit_composite_to_primary_with_answer_projection"
        unit["required_sections"] = description.get("required_sections", [])
        unit["summary_heading"] = description.get("summary_heading")
        if design.get("quantity_per_group") is not None and role in {"exercise", "paper"}:
            if description.get("quantity") != design["quantity_per_group"]:
                raise DomainError("OUTPUT_DESIGN_QUANTITY_UNBOUND", 422)
        units.append(unit)
    by_title = {u["title"]: u for u in units}
    for description, unit in zip(descriptions, units):
        dependency_titles = description.get("depends_on_titles", [])
        if unit["title"] in dependency_titles or not set(dependency_titles) <= set(by_title):
            raise DomainError("OUTPUT_DESIGN_DEPENDENCY_INVALID", 422)
        unit["depends_on"] = [by_title[title]["unit_id"] for title in dependency_titles]
    pending, complete = list(units), set()
    while pending:
        ready = [u for u in pending if set(u["depends_on"]) <= complete]
        if not ready:
            raise DomainError("OUTPUT_DESIGN_DEPENDENCY_CYCLE", 422)
        for unit in ready:
            complete.add(unit["unit_id"])
            pending.remove(unit)
    integration = _validated_integration_plan(content, design, descriptions, roles, by_title)
    if integration:
        for section in integration["sections"]:
            by_title[section["title"]]["integration_section"] = deepcopy(section)
    if design["mode"] == "reading":
        chapters = {u["title"] for u in units if u["artifact_role"] == "chapter"}
        for index, (unit, description) in enumerate(zip(units, descriptions)):
            standalone_orientation = _is_standalone_reading_orientation(descriptions, index)
            standalone_navigation = _is_standalone_reading_navigation(
                descriptions, index, declared_integration_titles
            )
            legacy_whole_book = (
                unit["artifact_role"] == "book_level"
                and not unit.get("integration_section")
                and not standalone_orientation
                and not standalone_navigation
                and (not chapters or not chapters <= set(description.get("depends_on_titles", [])))
            )
            if legacy_whole_book:
                raise DomainError("READING_DIGEST_DEPENDENCIES_REQUIRED", 422)
            if unit["artifact_role"] == "chapter" and not unit["summary_heading"]:
                raise DomainError("READING_SUMMARY_HEADING_REQUIRED", 422)
    if set(roles) - {r for u in units for r in u["artifact_roles"]}:
        raise DomainError("OUTPUT_DESIGN_ARTIFACT_COVERAGE_INCOMPLETE", 422)
    mapped_chunk_ids = {c for u in units for c in u["material_chunk_ids"]}
    result = deepcopy(plan)
    result["units"] = units
    result["output_design"] = design
    result["material_scope"] = (
        {"policy": "full_text_planning_only.v1", "mapped_chunk_ids": [],
         "out_of_scope_chunk_ids": [], "b_source_injection": False}
        if planning_only else
        {"mapped_chunk_ids": sorted(mapped_chunk_ids),
         "out_of_scope_chunk_ids": sorted(chunk_ids - mapped_chunk_ids)}
    )
    if integration:
        result["integration_plan"] = deepcopy(integration)
    return result


def _is_standalone_reading_orientation(descriptions, index):
    """A pre-chapter whole-volume orientation is not a synthesis unit."""
    if index < 0 or index >= len(descriptions):
        return False
    description = descriptions[index]
    if description.get("artifact_role") != "book_level" or description.get("depends_on_titles"):
        return False
    chapter_positions = [
        position for position, row in enumerate(descriptions)
        if row.get("artifact_role") == "chapter"
    ]
    return bool(chapter_positions and index < min(chapter_positions))


def _is_standalone_reading_navigation(descriptions, index, declared):
    """Accept a reading path/route that is downstream of planned synthesis.

    A reading guide may contain a navigation-only whole-book unit after the
    declared synthesis (for example, a suggested reading order). It is not a
    hidden synthesis section: it has no chapter/material coverage of its own
    and depends only on earlier integration units. The title/section marker is
    required so an arbitrary undeclared ``book_level`` summary still fails
    closed.
    """
    if index < 0 or index >= len(descriptions):
        return False
    description = descriptions[index]
    if description.get("artifact_role") != "book_level":
        return False
    title = str(description.get("title") or "").casefold()
    sections = " ".join(str(value) for value in description.get("required_sections") or []).casefold()
    text = f"{title} {sections}"
    markers = (
        "阅读路径", "阅读路线", "阅读导览", "阅读顺序", "建议阅读",
        "reading path", "reading route", "reading order", "study path",
    )
    if not any(marker in text for marker in markers):
        return False
    dependencies = description.get("depends_on_titles") or []
    if not dependencies:
        return False
    positions = {
        str(row.get("title")): position
        for position, row in enumerate(descriptions)
        if isinstance(row, dict) and row.get("title") is not None
    }
    return all(
        dependency in declared
        and positions.get(dependency, len(descriptions)) < index
        for dependency in dependencies
    )


def _validated_integration_plan(content, design, descriptions, roles, by_title):
    """A decides whether/how B integrates; every synthesis section is a planned unit."""
    from copy import deepcopy

    plan = content.get("integration_plan")
    substantive = [d for d in descriptions if d.get("artifact_role") != "book_level"]
    tutorial_like = "tutorial" in roles and design.get("mode") in {"tutorial", "reading", "custom"}
    if plan is None:
        if tutorial_like and len(substantive) >= 2:
            raise DomainError("INTEGRATION_PLAN_REQUIRED", 422,
                              substantive_unit_count=len(substantive))
        return None
    titles = [d["title"] for d in descriptions]
    description_by_title = {d["title"]: d for d in descriptions}
    if plan["required"] != bool(plan["sections"]):
        raise DomainError("INTEGRATION_PLAN_REQUIRED_FLAG_MISMATCH", 422)
    declared, covered = set(), set()
    for section in plan["sections"]:
        title = section["title"]
        unit = by_title.get(title)
        description = description_by_title.get(title)
        if unit is None:
            raise DomainError("INTEGRATION_UNIT_MISSING", 422, title=title)
        if title in declared:
            raise DomainError("INTEGRATION_SECTION_DUPLICATE", 422, title=title)
        if unit.get("artifact_role") != "book_level" or description.get("artifact_role") != "book_level":
            raise DomainError("INTEGRATION_UNIT_ROLE_INVALID", 422, title=title)
        covers = section["covers_titles"]
        if len(covers) != len(set(covers)):
            raise DomainError("INTEGRATION_COVERAGE_DUPLICATE", 422, title=title)
        if title in covers or any(value not in by_title for value in covers):
            raise DomainError("INTEGRATION_COVERAGE_UNBOUND", 422, title=title,
                              covers_titles=covers)
        if set(description.get("depends_on_titles", [])) != set(covers):
            raise DomainError("INTEGRATION_DEPENDENCY_MISMATCH", 422, title=title,
                              depends_on_titles=description.get("depends_on_titles", []),
                              covers_titles=covers)
        if titles.index(title) <= max(titles.index(value) for value in covers):
            raise DomainError("INTEGRATION_PLACEMENT_INVALID", 422, title=title,
                              covers_titles=covers)
        if section["kind"] == "cross_chapter_synthesis" and len(covers) < 2:
            raise DomainError("INTEGRATION_CROSS_CHAPTER_TOO_SMALL", 422, title=title)
        declared.add(title)
        covered.update(covers)
    undeclared = [
        description["title"]
        for index, description in enumerate(descriptions)
        if description.get("artifact_role") == "book_level"
        and description["title"] not in declared
        and not _is_standalone_reading_orientation(descriptions, index)
        and not _is_standalone_reading_navigation(descriptions, index, declared)
    ]
    if undeclared:
        raise DomainError("INTEGRATION_UNIT_UNDECLARED", 422, titles=undeclared)
    summaries = [s for s in plan["sections"] if s["kind"] == "whole_tutorial_summary"]
    summary_titles = {s["title"] for s in summaries}
    # A whole-tutorial summary may (and normally should) consume earlier
    # cross-chapter/part-summary units too, not only raw chapters. It must not
    # consume itself.
    summary_targets = [d["title"] for d in descriptions if d["title"] not in summary_titles]
    if plan["whole_tutorial_summary"]:
        if len(summaries) != 1:
            raise DomainError("INTEGRATION_WHOLE_SUMMARY_REQUIRED", 422)
        if set(summaries[0]["covers_titles"]) != set(summary_targets):
            raise DomainError("INTEGRATION_WHOLE_SUMMARY_COVERAGE", 422,
                              covers_titles=summaries[0]["covers_titles"],
                              substantive_titles=summary_targets)
    elif summaries:
        raise DomainError("INTEGRATION_WHOLE_SUMMARY_UNDECLARED", 422,
                          titles=[s["title"] for s in summaries])
    return deepcopy(plan)


_BLUEPRINT_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*-\d{2,}$")
_BLUEPRINT_STEM_PREFIX_RE = re.compile(
    r"^\s*\[[A-Za-z][A-Za-z0-9_.-]*-\d{2,}\]\s*"
)


def blueprint_id_for_row(row):
    """Return a stable per-question blueprint id, or None for prose groups."""
    if not isinstance(row, dict):
        return None
    value = row.get("blueprint_id") or row.get("group")
    value = value.strip() if isinstance(value, str) else ""
    return value if _BLUEPRINT_ID_RE.fullmatch(value) else None


def explicit_blueprint_ids(unit):
    """Expand stable blueprint ids in frozen order; prose-only groups stay optional."""
    rows = ((unit.get("teaching_arrangement") or {}).get("question_blueprint") or [])
    if not isinstance(rows, list) or not rows:
        return []
    expanded = []
    for row in rows:
        if not isinstance(row, dict):
            return []
        quantity = row.get("quantity")
        blueprint_id = blueprint_id_for_row(row)
        if type(quantity) is not int or quantity < 1 or blueprint_id is None:
            return []
        expanded.extend([blueprint_id] * quantity)
    return expanded


def item_schema(unit):
    value = {"items": [{"question_form": "constructed_response",
            "stem_markdown": "complete unnumbered Chinese question, no outer headings",
            "difficulty_basis": {"prerequisites": ["specific concept"], "cognitive_operations": ["actual cognitive operation"],
                "nonroutine_operations": ["non-routine decision or transfer"], "concept_interactions": ["interaction of distinct concepts"],
                "dependency_depth": 2, "rationale": "why the actual question meets the frozen target"},
            "answer": {"final": "complete final answer", "reasoning": "complete checking derivation",
                "display_reasoning": "learner explanation according to output_design.explanation_policy"}}]}
    expected = explicit_blueprint_ids(unit)
    if expected:
        value["items"][0]["blueprint_id"] = "copy the exact frozen blueprint id supplied for this slot"
    if unit.get("artifact_role") == "paper":
        value["items"][0]["score"] = "positive numeric points"
    return value


def _canonical_item_form(form, unit_contract):
    if isinstance(form, str) and form.startswith("constructed_response "):
        form = "constructed_response"
    # Provider prompts commonly use the paper-facing labels below. They are
    # unambiguous aliases of the adaptive union, not new question forms.
    aliases = {
        "true_false": "judgement",
        "truefalse": "judgement",
        "judge": "judgement",
        "judgment": "judgement",
        "single_choice": "choice",
        "single_select": "choice",
    }
    form = aliases.get(form, form)
    # Paper fill-in rows are rendered as short constructed responses by the
    # adaptive renderer; preserve that semantic alias for blueprint counts.
    if form in {"fill_blank", "fill_in"} and unit_contract.get("artifact_role") == "paper":
        form = "constructed_response"
    return form


def validate_item(candidate, unit_contract, *, ordinal=None):
    form = _canonical_item_form(candidate.get("question_form"), unit_contract)
    design = unit_contract.get("output_design", {})
    if form not in {"constructed_response", "judgement", "choice"}:
        raise DomainError("TASK_QUESTION_FORM_REQUIRED", 422)
    if design.get("question_form") == "constructed_response_only" and form != "constructed_response":
        raise DomainError("TASK_QUESTION_FORM_MISMATCH", 422)
    expected_blueprints = explicit_blueprint_ids(unit_contract)
    blueprint_id = candidate.get("blueprint_id")
    blueprint_id = blueprint_id.strip() if isinstance(blueprint_id, str) else ""
    if expected_blueprints:
        if not blueprint_id:
            raise DomainError("ITEM_BLUEPRINT_ID_REQUIRED", 422)
        if ordinal is None:
            if blueprint_id not in expected_blueprints:
                raise DomainError("ITEM_BLUEPRINT_ID_MISMATCH", 422, blueprint_id=blueprint_id)
        else:
            if ordinal < 1 or ordinal > len(expected_blueprints):
                raise DomainError("ITEM_BLUEPRINT_COVERAGE_MISMATCH", 422, ordinal=ordinal)
            expected_id = expected_blueprints[ordinal - 1]
            if blueprint_id != expected_id:
                raise DomainError(
                    "ITEM_BLUEPRINT_ID_MISMATCH", 422,
                    ordinal=ordinal, expected=expected_id, received=blueprint_id,
                )
    basis = candidate.get("difficulty_basis")
    rules = unit_contract.get("slot_requirements")
    if rules:
        if type(ordinal) is not int or not 1 <= ordinal <= len(rules):
            raise DomainError("ITEM_SLOT_UNBOUND", 422, ordinal=ordinal)
        frozen_slot = rules[ordinal - 1]
    if design.get("difficulty_target") or expected_blueprints or rules:
        if not isinstance(basis, dict) or any(not isinstance(basis.get(k), list) or
                any(not isinstance(v, str) or not v.strip() for v in basis[k]) for k in
                ("prerequisites", "cognitive_operations", "nonroutine_operations", "concept_interactions")):
            raise DomainError("ITEM_DIFFICULTY_BASIS_REQUIRED", 422)
        if type(basis.get("dependency_depth")) is not int or basis["dependency_depth"] < 1 or not isinstance(basis.get("rationale"), str):
            raise DomainError("ITEM_DIFFICULTY_BASIS_INVALID", 422)
        # A paper's difficulty target describes the whole instrument. Applying
        # the same minimum operation/concept counts to every 1-point objective
        # item makes valid papers impossible and can trap the bounded repair
        # loop. Per-item structural evidence remains mandatory; quantitative
        # difficulty is reviewed at paper/blueprint level instead.
        if rules:
            values = {"nonroutine_operations": len(basis["nonroutine_operations"]),
                      "concept_interactions": len(basis["concept_interactions"]),
                      "dependency_depth": basis["dependency_depth"]}
            below = {field: {"actual": values[field], "minimum": limit}
                     for field, limit in frozen_slot["minima"].items() if values[field] < limit}
            if below:
                raise DomainError("ITEM_DIFFICULTY_DECLARATION_BELOW_TARGET", 422,
                                  ordinal=frozen_slot["ordinal"], slot_id=frozen_slot["slot_id"],
                                  blueprint_id=blueprint_id or None, below=below)
        elif design.get("difficulty_target"):
            is_paper = unit_contract.get("artifact_role") == "paper"
            target = design["difficulty_target"]
            if not is_paper:
                comparisons = {
                    "nonroutine_operations": (len(basis["nonroutine_operations"]), target["minimum_nonroutine_operations"]),
                    "concept_interactions": (len(basis["concept_interactions"]), target["minimum_concept_interactions"]),
                    "dependency_depth": (basis["dependency_depth"], target["minimum_dependency_depth"]),
                }
                below = {key: {"actual": actual, "minimum": minimum}
                         for key, (actual, minimum) in comparisons.items() if actual < minimum}
                if below:
                    raise DomainError(
                        "ITEM_DIFFICULTY_DECLARATION_BELOW_TARGET", 422,
                        ordinal=ordinal,
                        blueprint_id=blueprint_id or None,
                        below=below,
                    )
        # These are declared counts only; C must recompute them from the actual
        # question. This structural gate is not a difficulty certificate.
    value = {"question_form": form, "difficulty_basis": deepcopy(basis),
        "difficulty_authority": "generation_proposal_requires_blind_review"}
    if expected_blueprints:
        value["blueprint_id"] = blueprint_id
    return value


def validate_quantity(items, unit_contract):
    quantity = unit_contract.get("teaching_arrangement", {}).get("quantity")
    if type(quantity) is int and len(items) != quantity:
        raise DomainError("TASK_ITEM_QUANTITY_MISMATCH", 422, required=quantity, received=len(items))
    expected_blueprints = explicit_blueprint_ids(unit_contract)
    if expected_blueprints:
        actual_blueprints = [item.get("blueprint_id") for item in items]
        if actual_blueprints != expected_blueprints:
            raise DomainError(
                "ITEM_BLUEPRINT_COVERAGE_MISMATCH", 422,
                expected=expected_blueprints, actual=actual_blueprints,
            )
    groups = (unit_contract.get("teaching_arrangement") or {}).get("question_blueprint", [])
    expected = {}
    for row in groups:
        form = _canonical_item_form(row.get("question_form"), unit_contract)
        if form:
            expected[form] = expected.get(form, 0) + int(row.get("quantity", 0))
    actual = {}
    for item in items:
        form = _canonical_item_form(item.get("question_form"), unit_contract)
        if form:
            actual[form] = actual.get(form, 0) + 1
    if expected and actual != expected:
        raise DomainError(
            "TASK_BLUEPRINT_FORM_MISMATCH", 422,
            required_forms=expected,
            received_forms=actual,
        )


_PAPER_FORM_LABELS = {
    "judgement": "判断题",
    "choice": "选择题",
    "fill_blank": "填空题",
    "fill_in": "填空题",
    "constructed_response": "解答题",
}
_PAPER_ORDINAL_RE = re.compile(r"^[一二三四五六七八九十百零\d]+[、.．]\s*")


def _paper_score_text(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    if not number.is_finite():
        return str(value)
    text = format(number.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _paper_heading_label(value):
    text = re.sub(r"^#{1,6}\s+", "", str(value or "").strip())
    return _PAPER_ORDINAL_RE.sub("", text).strip()


def _paper_form_label(item):
    return _PAPER_FORM_LABELS.get(item.get("question_form"), "试题")


def _paper_groups(items, unit):
    """Project paper items into the frozen blueprint without trusting model prose.

    The adaptive generator emits coupled items only; cover text, type headings and
    the score table therefore have to be deterministic projections. When A omits
    required_sections, item forms still provide a safe fallback so a paper cannot
    silently collapse into one undifferentiated question stream.
    """
    blueprint = [
        row for row in ((unit.get("teaching_arrangement") or {}).get("question_blueprint") or [])
        if isinstance(row, dict) and type(row.get("quantity")) is int and row["quantity"] > 0
    ]
    required = [str(value).strip() for value in (unit.get("required_sections") or []) if str(value).strip()]
    h3_headings = [value for value in required if value.startswith("### ") and "参考答案" not in value]
    h4_headings = [value for value in required if value.startswith("#### ")]
    groups = []
    if blueprint and sum(row["quantity"] for row in blueprint) == len(items):
        cursor = 0
        for index, row in enumerate(blueprint):
            amount = int(row["quantity"])
            group_items = items[cursor:cursor + amount]
            cursor += amount
            raw_label = str(row.get("group") or row.get("label") or row.get("question_type") or "").strip()
            raw_label = _PAPER_ORDINAL_RE.sub("", raw_label)
            prefix = raw_label.split("：", 1)[0].strip()
            heading = next((value for value in h3_headings if prefix and prefix in value), None)
            if heading is None and len(h3_headings) == len(blueprint) and index < len(h3_headings):
                heading = h3_headings[index]
            label = _paper_heading_label(heading) if heading else (prefix or raw_label or _paper_form_label(group_items[0]))
            groups.append({
                "label": label,
                "heading": heading or f"### {label}",
                "subheading": h4_headings[index] if index < len(h4_headings) else None,
                "items": group_items,
            })
        return groups

    # No usable blueprint: preserve item order and group contiguous equivalent
    # forms. This is intentionally conservative; it never reorders questions.
    for item in items:
        label = _paper_form_label(item)
        if not groups or groups[-1]["label"] != label:
            groups.append({"label": label, "heading": f"### {label}", "subheading": None, "items": []})
        groups[-1]["items"].append(item)
    return groups


def _paper_cover_lines(groups, item_count):
    all_items = [item for group in groups for item in group["items"]]
    scores = [Decimal(str(item["score"])) for item in all_items]
    total_score = sum(scores, Decimal("0"))
    lines = [f"> 本卷满分 {_paper_score_text(total_score)} 分，考试时间 120 分钟，共 {item_count} 题。", "",
             "| 题型 | 题号 | 题量 | 每题分值 | 小计 |", "|---|---|---|---|---|"]
    rows = []
    for group in groups:
        if rows and rows[-1]["label"] == group["label"]:
            rows[-1]["items"].extend(group["items"])
        else:
            rows.append({"label": group["label"], "items": list(group["items"])})
    for row in rows:
        row_scores = [Decimal(str(item["score"])) for item in row["items"]]
        score_values = [_paper_score_text(value) for value in row_scores]
        per_item = score_values[0] if len(set(row_scores)) == 1 else "、".join(score_values)
        numbers = [int(item["ordinal"]) for item in row["items"]]
        question_range = str(numbers[0]) if len(numbers) == 1 else f"{numbers[0]}–{numbers[-1]}"
        lines.append(
            f"| {row['label']} | {question_range} | {len(row['items'])} | {per_item} | "
            f"{_paper_score_text(sum(row_scores, Decimal('0')))} |"
        )
    lines.append(
        f"| 合计 | 1–{item_count} | {item_count} | — | {_paper_score_text(total_score)} |"
    )
    lines.append("")
    return lines


def render(items, unit, answers_only=False, *, answer_gap=True):
    from ..services.format_specs import cn_numeral
    lines = [f"## {cn_numeral(unit.get('section_number', 1))}、{unit['title']}", ""]
    is_paper = unit.get("artifact_role") == "paper"
    paper_groups = _paper_groups(items, unit) if is_paper and not answers_only else []

    if paper_groups:
        lines.extend(_paper_cover_lines(paper_groups, len(items)))

    def render_item(item):
        score = f"（{_paper_score_text(item.get('score'))} 分）" if is_paper else ""
        separator = "" if score else " "
        stem = item["stem_markdown"].strip()
        if item.get("blueprint_id"):
            # Blueprint IDs are machine metadata only. Never project them into
            # learner-visible stems, titles, or answer text.
            stem = _BLUEPRINT_STEM_PREFIX_RE.sub("", stem)
        if item.get("question_form") == "judgement":
            # 判断题作答位由 wrapper 投影，右对齐复选框与练习规范 v27 一致。
            from .format_runtime import JUDGEMENT_CHECKBOX
            lines.extend([f"**{item['ordinal']}.**{score}{separator}{stem}",
                          JUDGEMENT_CHECKBOX, ""])
            return
        gap = ["", "", ""] if item.get("question_form") == "constructed_response" else [""]
        lines.extend([f"**{item['ordinal']}.**{score}{separator}{stem}", *gap])

    if not answers_only:
        # A's output_design/required_sections own the unit's layout. When the
        # blueprint supplies ordered groups, project items into those exact
        # frozen section headings instead of flattening all items under the H2.
        groups = (unit.get("teaching_arrangement") or {}).get("question_blueprint") or []
        required = [str(value).strip() for value in (unit.get("required_sections") or []) if str(value).strip()]
        h3_headings = [value for value in required if value.startswith("### ") and "参考答案" not in value]
        h4_headings = [value for value in required if value.startswith("#### ")]
        grouped = [row for row in groups if isinstance(row, dict) and type(row.get("quantity")) is int and row["quantity"] > 0]
        can_group = bool(grouped and h3_headings and sum(row["quantity"] for row in grouped) == len(items))
        if paper_groups:
            current_heading = None
            for group in paper_groups:
                if group["heading"] != current_heading:
                    lines.extend([group["heading"], ""])
                    current_heading = group["heading"]
                if group["subheading"]:
                    lines.extend([group["subheading"], ""])
                for item in group["items"]:
                    render_item(item)
        elif can_group:
            cursor = 0
            current_h3 = None
            for index, group in enumerate(grouped):
                amount = int(group["quantity"])
                group_items = items[cursor:cursor + amount]
                cursor += amount
                prefix = str(group.get("group") or "").split("：", 1)[0].strip()
                heading = next((value for value in h3_headings if prefix and prefix in value), None)
                if heading is None and index < len(h3_headings):
                    heading = h3_headings[min(index, len(h3_headings) - 1)]
                if heading and heading != current_h3:
                    lines.extend([heading, ""])
                    current_h3 = heading
                if index < len(h4_headings):
                    lines.extend([h4_headings[index], ""])
                for item in group_items:
                    render_item(item)
        else:
            for item in items:
                render_item(item)
        if unit["output_design"].get("answer_placement") == "item_inline":
            policy = unit["output_design"]["explanation_policy"]
            for item in items:
                final = item["answer"]["final"].strip()
                answer_label = "" if re.match(r"^(?:答案|答)\s*[:：]", final) else "答案："
                lines.extend([f"**{item['ordinal']}.** {answer_label}{final}"])
                if policy != "answer_only":
                    explanation = (item["answer"].get("display_reasoning")
                                   if policy == "concise" else item["answer"]["reasoning"])
                    explanation = (explanation or item["answer"]["reasoning"]).strip()
                    explanation_label = "" if re.match(r"^解析\s*[:：]", explanation) else "解析："
                    lines.extend([f"{explanation_label}{explanation}"])
                lines.append("")
    if not answers_only and unit["output_design"].get("answer_placement") in {"item_inline", "document_end"}:
        return "\n".join(lines)
    lines.extend(["### 参考答案", ""])
    policy = unit["output_design"]["explanation_policy"]
    for item in items:
        final = item['answer']['final'].strip()
        lines.extend([f"**{item['ordinal']}.** {final}", ""])
        if policy != "answer_only":
            explanation = item["answer"].get("display_reasoning") if policy == "concise" else item["answer"]["reasoning"]
            explanation = (explanation or item["answer"]["reasoning"] or "").strip()
            # Objective items legitimately carry answer == reasoning. Do not
            # print the same answer twice merely because the policy asks for
            # explanations; an explanation must add information.
            if explanation and explanation != final:
                lines.extend([explanation, ""])
    body = "\n".join(lines)
    return normalize_answer_heading_gap(body) if answer_gap else body


def document_end_answers(units):
    """Coupled items mechanically projected once at the document's end."""
    selected = [u for u in sorted(units, key=lambda u: u.get("display_order", 0)) if u.get("items")
                and u.get("format_contract") == LAYOUT and u.get("output_design", {}).get("answer_placement") == "document_end"]
    return "\n\n".join(render(u["items"], u, True) for u in selected)
