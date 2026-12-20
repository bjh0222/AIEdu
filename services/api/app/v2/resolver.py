"""Task intent, lossless spec inheritance and mode plans. No execution permissions here."""
from __future__ import annotations

from copy import deepcopy
import re
from uuid import uuid4

from ..learning.disciplines import SUBJECTS, canonical_domain_key
from .contracts import DomainError, digest
from .format_profiles import freeze_binding_extraction_profile
from .profiles import domain_profile

SCENES = {"default_tutorial", "knowledge_tutorial", "practical_tutorial", "reading_guide", "exam_paper", "exercise", "exam"}
SCENE_ALIASES = {"exam": "exam_paper", "tutorial": "knowledge_tutorial"}
SPEC_FIELDS = ("name", "scene", "description", "applicable_tasks", "target_reader", "output_goal", "deliverables",
               "content_structure", "format_rules", "required_rules", "forbidden_rules", "suggested_rules",
               "flexible_rules", "reference_examples", "acceptance_criteria", "custom_markdown",
               "trigger_keywords", "excluded_keywords", "allow_keyword_trigger", "allow_semantic_recommendation",
               "allow_explicit_selection", "is_default", "is_builtin", "applicable_intents", "excluded_scenarios", "excluded_intents")
CONSUMERS = {field: ["planning", "generating", "checking", "exporting"] for field in SPEC_FIELDS}
CONSUMERS.update(target_reader=["planning", "generating"], suggested_rules=["generating"], flexible_rules=["generating"])
CONSUMERS.update({field:["planning"] for field in ("trigger_keywords","excluded_keywords","allow_keyword_trigger",
    "allow_semantic_recommendation","allow_explicit_selection","is_default","is_builtin","applicable_intents","excluded_scenarios","excluded_intents")})
HINTS = {
    "math_logic": ["数学", "微积分", "线代", "线性代数", "积分", "导数", "矩阵", "概率", "逻辑证明"],
    "cs_it": ["python", "powershell", "编程", "算法", "javascript", "数据库", "计算机"],
    "history_culture": ["历史", "史料", "唐朝", "考古", "宋代"], "biology_life": ["生物", "细胞", "光合作用", "遗传"],
    "arts_creativity": ["摄影", "绘画", "艺术", "音乐", "文学"], "physics_astronomy": ["物理", "力学", "天文"],
    "chemistry_materials": ["化学", "化学反应", "配平"], "law_policy": ["法律", "法条", "法学"],
    "economics_business": ["经济", "商业", "会计"], "language_communication": ["英语", "语言学", "语法"],
    "education_learning": ["教育学", "教学设计"], "philosophy_ethics": ["哲学", "伦理"],
}


def canonical_scene(scene):
    value = str(scene or "").strip().lower()
    return SCENE_ALIASES.get(value, value)


def _requests_cheatsheet(raw: str) -> bool:
    """Return true only for an explicit reference/formula-summary request.

    A cheatsheet is a separate deliverable, not a generic synonym for any
    mention of formulas. Require a delivery verb or a placement request so an
    incidental phrase in the subject matter cannot silently add an artifact.
    """
    terms = r"(?:参考数据|参考表|公式总结|公式汇总|公式表|速查表|速查材料|速查)"
    delivery = re.compile(
        rf"(?:提供|给出|附上|补充|加入|列出|整理|输出|包含|带上|先给|先列|需要|要求){{0,16}}{terms}"
        rf"|{terms}.{{0,16}}(?:放在|置于|附在|位于|在正式题目之前|在正文之前)"
    )
    english = re.compile(r"(?:cheat\s*sheet|reference\s+(?:data|sheet|table)|formula\s+(?:summary|sheet|reference))")
    negative = re.compile(r"(?:不要|不需要|无需|无须|禁止|不得|不必|取消|do\s+not|don't|no\s+need|without|exclude).{0,20}$", re.I)
    candidate = delivery.search(raw)
    if candidate:
        window = raw[max(0, candidate.start() - 20):min(len(raw), candidate.end() + 4)]
        if not negative.search(window):
            return True
    candidate = english.search(raw)
    if candidate:
        window = raw[max(0, candidate.start() - 24):min(len(raw), candidate.end() + 4)]
        if not negative.search(window):
            return True
    return False


def _requested_scene_scope(artifacts):
    """Scenes compatible with an explicitly requested artifact list."""
    roles = set(artifacts or [])
    allowed = set()
    if "paper" in roles:
        allowed.add("exam_paper")
    if "exercise" in roles:
        allowed.add("exercise")
    if roles & {"tutorial", "chapter", "book_level", "cheatsheet"}:
        allowed.update({"default_tutorial", "knowledge_tutorial", "practical_tutorial", "reading_guide"})
    return allowed


ARTIFACT_ROLE_ALIASES = {
    "exam": "paper", "exam_paper": "paper", "test_paper": "paper",
    "practice": "exercise", "questions": "exercise",
    "knowledge_tutorial": "tutorial", "default_tutorial": "tutorial",
    "practical_tutorial": "tutorial", "reading_guide": "tutorial",
}
TUTORIAL_ROLES = {"tutorial", "chapter", "book_level", "cheatsheet"}
SUPPORTED_ARTIFACT_ROLES = {"tutorial", "chapter", "book_level", "paper", "exercise", "answer", "cheatsheet"}


def canonical_artifact_role(role):
    value = str(role or "").strip().lower()
    return ARTIFACT_ROLE_ALIASES.get(value, value)


def _role_for_scene(scene):
    scene = canonical_scene(scene)
    return "paper" if scene == "exam_paper" else "exercise" if scene == "exercise" else "tutorial"


def _scene_for_role(role):
    role = canonical_artifact_role(role)
    return "exam_paper" if role == "paper" else "exercise" if role == "exercise" else "knowledge_tutorial"


def _primary_artifact_role(roles):
    canonical = [canonical_artifact_role(role) for role in roles or [] if role]
    for role in ("paper", "exercise", "tutorial", "chapter", "book_level", "cheatsheet", "answer"):
        if role in canonical:
            return role
    return canonical[0] if canonical else "tutorial"


def _proposal_resolution(proposal, field):
    value = proposal.get("intent_resolution")
    row = value.get(field) if isinstance(value, dict) else None
    return row if isinstance(row, dict) else {}


def _proposal_value(proposal, field):
    if field in proposal and proposal.get(field) not in (None, ""):
        return proposal[field]
    return _proposal_resolution(proposal, field).get("value")


def _proposal_artifact_role(proposal):
    role = canonical_artifact_role(_proposal_value(proposal, "artifact_role"))
    if role in SUPPORTED_ARTIFACT_ROLES:
        return role
    teaching = proposal.get("teaching_arrangement")
    units = teaching.get("units") if isinstance(teaching, dict) else None
    if isinstance(units, list):
        for unit in units:
            candidate = canonical_artifact_role(unit.get("artifact_role")) if isinstance(unit, dict) else ""
            if candidate in SUPPORTED_ARTIFACT_ROLES and candidate != "book_level":
                return candidate
    return None


def _resolution_entry(proposal, field, value, source, *, explicit_value=None, fallback_evidence=None):
    metadata = _proposal_resolution(proposal, field)
    candidate = _proposal_value(proposal, field)
    evidence = metadata.get("evidence")
    ambiguities = metadata.get("ambiguities")
    if not isinstance(evidence, list):
        evidence = list(fallback_evidence or [])
    if not isinstance(ambiguities, list):
        ambiguities = [ambiguities] if isinstance(ambiguities, str) and ambiguities else []
    confidence = metadata.get("confidence")
    if confidence not in {"high", "medium", "low", "unspecified"}:
        confidence = "high" if source == "explicit" else "unspecified"
    row = {
        "value": value,
        "source": source,
        "confidence": confidence,
        "evidence": evidence,
        "ambiguities": ambiguities,
    }
    if source == "explicit" and candidate not in (None, "") and candidate != (explicit_value if explicit_value is not None else value):
        row["model_candidate"] = candidate
    return row




def _intent_conflict_description(conflict):
    if isinstance(conflict, dict):
        return str(
            conflict.get("description")
            or conflict.get("message")
            or conflict.get("code")
            or conflict
        ).strip()
    return str(conflict).strip()


def ensure_no_intent_conflicts(conflicts, *, stage):
    """Fail a conflict as a structured system error, never a human wait state."""
    rows = [
        {"code": "INTENT_CONFLICT", "description": description}
        for conflict in (conflicts or [])
        if (description := _intent_conflict_description(conflict))
    ]
    if rows:
        raise DomainError(
            "INTENT_CONFLICT_UNRESOLVED",
            422,
            stage=stage,
            conflicts=rows,
            correction_scope={
                "scope": "current_task",
                "automatic": True,
                "human_decision_required": False,
            },
            human_decision_required=False,
        )


def normalize_intent_conflicts(
    conflicts,
    *,
    raw_request="",
    hard_constraints=None,
    task_common=None,
    source_binding=None,
):
    """Resolve repair-only task-intent label and operation-scope tensions.

    A repair task's frozen source artifact is authoritative for existing item
    content. Two deterministic merges are supported: D1 may coexist with a
    high-difficulty quality descriptor, and a full output contract may coexist
    with a metadata/binding-only repair operation. Neither merge permits item
    rewrites, human decisions, or a waiting state. Unrecognized or unbound
    conflicts are returned unchanged for the caller to fail structurally.
    """
    if hasattr(task_common, "model_dump"):
        task_common = task_common.model_dump()
    task_common = task_common if isinstance(task_common, dict) else {}
    source_binding = source_binding if isinstance(source_binding, dict) else {}
    constraints = [str(item) for item in (hard_constraints or []) if item]
    constraints.extend(
        str(item) for item in (task_common.get("hard_constraints") or []) if item
    )
    common_context = [
        task_common.get("user_goal"),
        task_common.get("learner_start"),
        *(task_common.get("in_scope") or []),
        *(task_common.get("desired_outcomes") or []),
    ]
    scope_source_text = " ".join(
        [str(raw_request or ""), *constraints, *(str(item) for item in common_context if item)]
    )
    repair_text = scope_source_text.casefold()
    repair_context = any(token in repair_text for token in (
        "repair only", "repair", "修复", "source artifact", "source run",
        "源 artifact", "源 run", "不得增加/删除", "不得增加/删除题目",
        "不得改动数学内容", "保留既有题目", "只允许替换",
    ))
    source_tokens = (
        "source artifact", "artifact sha-256", "source run", "源 artifact", "源 run",
    )
    source_artifact_bound = any(token in repair_text for token in source_tokens)
    if not source_artifact_bound:
        source_artifact_bound = any(
            source_binding.get(key) not in (None, "", [], {})
            for key in (
                "source_run_id", "source_artifact_sha256", "source_artifact",
                "source_run", "source_context",
            )
        )
    full_output_contract = (
        bool(re.search(r"(?:完整|全部|full|complete)\s*20\s*(?:题|道|questions?)", repair_text))
        or bool(re.search(r"20\s*(?:道|题|top-level|questions?)", repair_text))
    ) and any(token in repair_text for token in ("10+10", "10 道", "10题", "ls-", "es-"))
    es_range = re.search(
        r"(?P<prefix>[a-zA-Z][a-zA-Z0-9_.-]*)-ES-0*1\s*(?:\.\.|至|到|~|～|through|to)\s*"
        r"(?:(?P=prefix)-ES-)?0*(?P<end>\d{1,3})",
        scope_source_text,
        re.IGNORECASE,
    )
    es_blueprint_ids = []
    if es_range:
        end = int(es_range.group("end"))
        prefix = es_range.group("prefix")
        es_blueprint_ids = [f"{prefix}-ES-{index:02d}" for index in range(1, end + 1)]
    normalized, kept = [], []
    for conflict in conflicts or []:
        description = _intent_conflict_description(conflict)
        lowered = description.casefold()
        d1_high = bool(re.search(r"(?<![a-z0-9])d1(?![0-9])", lowered)) and any(
            token in lowered for token in (
                "高难", "高难度", "high difficulty", "high-difficulty",
            )
        )
        full_generation_scope = any(token in lowered for token in (
            "完整20题", "完整 20 题", "完整20道", "完整 20 道",
            "full 20", "complete 20", "20题命制", "20 题命制",
        ))
        es_metadata_repair_scope = any(token in lowered for token in (
            "欧氏空间元数据", "欧氏空间绑定", "es metadata", "es binding",
            "metadata", "元数据", "binding", "绑定字段",
        )) and any(token in lowered for token in ("仅修复", "只修复", "修复口径", "repair scope"))
        metadata_scope_merge = (
            repair_context and source_artifact_bound and full_output_contract
            and full_generation_scope and es_metadata_repair_scope
        )
        if repair_context and source_artifact_bound and d1_high:
            normalized.append({
                "method_version": "intent-conflict-normalization.v1",
                "code": "D1_HIGH_DIFFICULTY_REPAIR_LABEL_NORMALIZED",
                "priority_source": "frozen_source_artifact",
                "rule": (
                    "For artifact-repair tasks, preserve the frozen source artifact's mathematical "
                    "content and declared item metadata. D1 is a declared level; high-difficulty "
                    "is a quality descriptor, not a measured grade. Do not claim equivalence, "
                    "re-grade, or rewrite existing items; derive difficulty_basis from the actual "
                    "source item and keep empirical difficulty unknown."
                ),
                "conflict": description,
            })
        elif metadata_scope_merge:
            normalized.append({
                "method_version": "intent-conflict-normalization.v1",
                "code": "REPAIR_FULL_OUTPUT_WITH_ES_METADATA_ONLY_SCOPE_MERGED",
                "priority_source": "frozen_source_artifact",
                "output_contract": {
                    "scope": "full_output",
                    "question_count": 20,
                    "distribution": {"linear_space": 10, "euclidean_space": 10},
                    "must_preserve_existing_items": True,
                },
                "mutation_scope": {
                    "kind": "metadata_binding_only",
                    "blueprint_ids": es_blueprint_ids,
                    "allowed_changes": [
                        "add_or_repair_LA-QUESTION-META",
                        "add_or_repair_required_ES_binding_fields",
                    ],
                    "forbidden_changes": [
                        "rewrite_existing_stems", "rewrite_existing_answers",
                        "change_item_count", "change_item_numbering",
                        "modify_existing_linear_space_items",
                    ],
                },
                "rule": (
                    "Treat full output as the delivery contract and metadata/binding repair as the "
                    "operation scope. Preserve all 20 items exactly; modify only missing ES metadata "
                    "and binding fields. Do not rewrite the paper or expand the repair into a new task."
                ),
                "conflict": description,
            })
        else:
            kept.append(conflict)
    return kept, normalized

def derive_intent_normalizations(*, raw_request="", hard_constraints=None, task_common=None, source_binding=None):
    """Emit required normalization audit when a model reports no conflict."""
    if hasattr(task_common, "model_dump"):
        task_common = task_common.model_dump()
    task_common = task_common if isinstance(task_common, dict) else {}
    source_binding = source_binding if isinstance(source_binding, dict) else {}
    constraints = [str(item) for item in (hard_constraints or []) if item]
    constraints.extend(str(item) for item in (task_common.get("hard_constraints") or []) if item)
    structured_fields = []
    for key in ("in_scope", "out_of_scope", "desired_outcomes", "assumptions", "unresolved", "hard_constraints"):
        values = task_common.get(key) or []
        structured_fields.extend(str(item) for item in values if item)
    text = " ".join([str(raw_request or ""), *constraints, str(task_common.get("user_goal") or "")]).casefold()
    structured = " ".join(structured_fields).casefold()
    repair_marker = any(token in structured for token in (
        "artifact repair", "repair", "修复", "preserve existing", "不得改动", "must not change", "out of scope",
    ))
    source_bound = any(
        source_binding.get(key) not in (None, "", [], {})
        for key in ("source_run_id", "source_artifact_sha256", "source_artifact", "source_run", "source_context")
    )
    source_run_match = re.search(r"(?:source run|源 run)[^0-9a-f]{0,32}([0-9a-f]{8}-[0-9a-f-]{27,})", text, re.I)
    source_artifact_match = re.search(r"(?:artifact sha-256|源 artifact)[^0-9a-f]{0,64}([0-9a-f]{64})", text, re.I)
    source_bound = source_bound or bool(source_run_match and source_artifact_match)
    if not (repair_marker and source_bound):
        return []
    probes = []
    if bool(re.search(r"(?<![a-z0-9])d1(?![0-9])", text)) and any(token in text for token in ("高难", "高难度", "high difficulty", "high-difficulty")):
        probes.append("D1 基础常考与高难综合大题同时出现。")
    full_output = any(token in structured for token in (
        "10 linear-space plus 10 euclidean-space", "10 linear space plus 10 euclidean space",
        "20 top-level", "10+10",
    )) or bool(re.search(r"(?:完整|全部|full|complete)\s*20\s*(?:题|道|questions?)", text)) or bool(re.search(r"20\s*(?:道|题|top-level|questions?)", text))
    es_space = any(token in structured for token in ("euclidean", "欧氏空间", "es-"))
    metadata_scope = any(token in structured for token in ("la-question-meta", "metadata", "元数据"))
    binding_scope = any(token in structured for token in ("binding fields", "necessary binding", "绑定字段", "binding"))
    preservation_scope = any(token in structured for token in (
        "preserve existing item structure", "must not change", "不得增加/删除题目", "不得改动",
        "creating new questions", "deleting questions",
    ))
    metadata_repair = es_space and metadata_scope and binding_scope and preservation_scope
    if full_output and metadata_repair:
        probes.append("输入同时包含完整20题命制口径与仅修复10道欧氏空间元数据/绑定字段的修复口径。")
    _, normalizations = normalize_intent_conflicts(probes, raw_request=raw_request, hard_constraints=hard_constraints, task_common=task_common, source_binding=source_binding)
    return normalizations


def resolve_task(value, explicit_fields=None, proposal=None):
    """Resolve explicit choices first, then A candidates, then auditable local fallbacks."""
    result = deepcopy(value)
    explicit = set(explicit_fields if explicit_fields is not None else value.get("explicit_fields", value.keys()))
    proposal = proposal if isinstance(proposal, dict) else {}
    raw = result["raw_input"].lower()
    reasons, conflicts = [], []
    resolution = {}

    explicit_scope = "generation_scope" in explicit and value.get("generation_scope") in {"focused", "system"}
    proposed_scope = _proposal_value(proposal, "generation_scope")
    if explicit_scope:
        scope, scope_source = value["generation_scope"], "explicit"
    elif proposed_scope in {"focused", "system"}:
        scope, scope_source = proposed_scope, "model_candidate"
    else:
        broad = bool(re.search(r"系统(?:学习|掌握|教程)|完整(?:体系|课程)|从零|全书|多章|分章|逐章|[二三四五六七八九十\d]+章", raw))
        scope, scope_source = ("system" if broad else "focused"), "local_candidate"
    result["generation_scope"] = scope
    result["scope_resolution"] = {"value": scope, "source": scope_source,
        "reason": "user_override" if explicit_scope else "requested_breadth", "levels": ["focused", "system"]}
    resolution["generation_scope"] = _resolution_entry(
        proposal, "generation_scope", scope, scope_source,
        explicit_value=value.get("generation_scope"),
        fallback_evidence=["raw_request_breadth"] if scope_source == "local_candidate" else [],
    )

    task_common = proposal.get("task_common") if isinstance(proposal.get("task_common"), dict) else {}
    proposal_assumptions = [
        str(item).strip() for item in
        list(proposal.get("assumptions") or []) + list(task_common.get("assumptions") or [])
        if isinstance(item, str) and item.strip()
    ]
    proposal_unresolved = [
        str(item).strip() for item in
        list(proposal.get("unresolved") or []) + list(task_common.get("unresolved") or [])
        if isinstance(item, str) and item.strip()
    ]
    non_conflicts = set(proposal_assumptions) | set(proposal_unresolved)
    for conflict in proposal.get("conflicts", []) if isinstance(proposal.get("conflicts"), list) else []:
        description = conflict.strip() if isinstance(conflict, str) else (
            str(conflict.get("description", "")).strip() if isinstance(conflict, dict) else ""
        )
        if description and description not in non_conflicts:
            conflicts.append({"code": "INTENT_CONFLICT", "description": description})
    conflicts, normalizations = normalize_intent_conflicts(
        conflicts,
        raw_request=raw,
        hard_constraints=value.get("hard_constraints"),
        task_common=task_common,
        source_binding=value,
    )
    existing_codes = {item.get("code") for item in normalizations}
    for item in derive_intent_normalizations(
        raw_request=raw,
        hard_constraints=value.get("hard_constraints"),
        task_common=task_common,
        source_binding=value,
    ):
        if item.get("code") not in existing_codes:
            normalizations.append(item)
            existing_codes.add(item.get("code"))

    known = {key for key, _, _ in SUBJECTS} | {"general"}
    detected = [key for key, words in HINTS.items() if any(word in raw for word in words)]
    proposed_domain_raw = _proposal_value(proposal, "domain_key")
    proposed_domain = (
        canonical_domain_key(proposed_domain_raw)
        if isinstance(proposed_domain_raw, str) and proposed_domain_raw.strip()
        else ""
    )
    if "domain_key" in explicit:
        domain, domain_source = value["domain_key"], "explicit"
    elif proposed_domain in known:
        domain, domain_source = proposed_domain, "model_candidate"
    else:
        local_domain = detected[0] if len(detected) == 1 else "general"
        domain, domain_source = canonical_domain_key(local_domain), "local_candidate"
    result["domain_key"] = domain if domain in known else "general"
    result["canonical_domain_key"] = canonical_domain_key(result["domain_key"])
    resolution["domain_key"] = _resolution_entry(
        proposal, "domain_key", result["domain_key"], domain_source,
        explicit_value=value.get("domain_key"),
        fallback_evidence=[f"literal_subject_hint:{detected[0]}"] if domain_source == "local_candidate" and len(detected) == 1 else
                          ["no_explicit_domain; A must resolve from the complete request"] if domain_source == "local_candidate" else [],
    )
    reasons.append({"field": "domain_key", "reason": domain_source, "value": result["domain_key"]})

    if "branch" not in explicit and isinstance(_proposal_value(proposal, "branch"), str):
        result["branch"] = _proposal_value(proposal, "branch")  # Preserve arbitrary historical branch strings.
    if "title" not in explicit:
        result["title"] = result["raw_input"].strip()[:80] or "新学习任务"
    if "runtime_target" not in explicit:
        if "powershell" in raw and ("5.1" in raw or "5．1" in raw):
            result["runtime_target"] = "powershell-5.1-desktop"
        elif "python" in raw:
            result["runtime_target"] = "python"

    local_scene = "knowledge_tutorial"
    for token, mode in (("试卷", "exam_paper"), ("练习", "exercise"), ("习题", "exercise"),
                        ("阅读", "reading_guide"), ("导读", "reading_guide"), ("实践", "practical_tutorial"),
                        ("操作", "practical_tutorial")):
        if token in raw:
            local_scene = mode
            break
    proposed_scene = canonical_scene(_proposal_value(proposal, "scene"))
    proposed_role = _proposal_artifact_role(proposal)
    explicit_binding = (
        "spec_bindings" in explicit and isinstance(value.get("spec_bindings"), list) and bool(value["spec_bindings"])
    )
    if explicit_binding:
        first = value["spec_bindings"][0]
        scene = canonical_scene(first.get("scene") or "knowledge_tutorial")
        artifact_role = canonical_artifact_role(first.get("artifact_role") or _role_for_scene(scene))
        scene_source = artifact_source = "explicit"
    elif "requested_artifacts" in explicit and value.get("requested_artifacts"):
        artifact_role = _primary_artifact_role(value["requested_artifacts"])
        allowed = _requested_scene_scope(value["requested_artifacts"])
        if proposed_scene in allowed:
            scene = proposed_scene
        elif local_scene in allowed:
            scene = local_scene
        else:
            scene = (_role_for_scene(artifact_role) if artifact_role in {"paper", "exercise"}
                     else "knowledge_tutorial")
        if scene not in allowed and allowed:
            scene = sorted(allowed)[0]
        scene_source = artifact_source = "explicit"
    elif proposed_scene in SCENES or proposed_role:
        artifact_role = proposed_role or _role_for_scene(proposed_scene)
        scene = proposed_scene if proposed_scene in SCENES else _scene_for_role(artifact_role)
        if artifact_role in {"paper", "exercise"}:
            scene = _scene_for_role(artifact_role)
        elif artifact_role in TUTORIAL_ROLES and scene in {"exam_paper", "exercise"}:
            scene = "knowledge_tutorial"
        scene_source = artifact_source = "model_candidate"
    else:
        scene, artifact_role, scene_source, artifact_source = local_scene, _role_for_scene(local_scene), "local_candidate", "local_candidate"
    resolution["scene"] = _resolution_entry(
        proposal, "scene", scene, scene_source, explicit_value=value.get("spec_bindings", [{}])[0].get("scene") if explicit_binding else None,
        fallback_evidence=["literal_mode_hint"] if scene_source == "local_candidate" else [],
    )
    resolution["artifact_role"] = _resolution_entry(
        proposal, "artifact_role", artifact_role, artifact_source,
        explicit_value=value.get("spec_bindings", [{}])[0].get("artifact_role") if explicit_binding else None,
        fallback_evidence=["derived_from_resolved_scene"] if artifact_source == "local_candidate" else [],
    )
    # A's proposal is consumed by downstream freezing via the resolved top-level
    # fields, while the per-field audit trail remains in task_intent.
    result["scene"] = scene
    result["artifact_role"] = artifact_role

    if "spec_bindings" not in explicit:
        result["spec_bindings"] = [{"scene": scene, "artifact_role": artifact_role,
                                    "spec_id": None, "snapshot": {}}]
    for binding in result["spec_bindings"]:
        binding_scene = canonical_scene(binding.get("scene", scene))
        binding_role = canonical_artifact_role(binding.get("artifact_role", "tutorial"))
        if binding_role in TUTORIAL_ROLES and binding_scene in {"exam_paper", "exercise"}:
            binding["requested_artifact_role"] = binding["artifact_role"]
            binding_role = _role_for_scene(binding_scene)
            binding["artifact_role"] = binding_role
    if "requested_artifacts" not in explicit:
        result["requested_artifacts"] = list(dict.fromkeys(
            canonical_artifact_role(b.get("artifact_role", "tutorial")) for b in result["spec_bindings"]
        ))
        if any(canonical_scene(b.get("scene")) in {"exam", "exam_paper", "exercise"} for b in result["spec_bindings"]):
            if "answer" not in result["requested_artifacts"]:
                result["requested_artifacts"].append("answer")
        if _requests_cheatsheet(raw) and "cheatsheet" not in result["requested_artifacts"]:
            result["requested_artifacts"].append("cheatsheet")
    if "subject_bindings" not in explicit or not result.get("subject_bindings"):
        result["subject_bindings"] = [{"domain_key": result["domain_key"],
                                       "branch": result.get("branch", ""), "unit_keys": []}]
    result["quality_profiles"] = [domain_profile(s["domain_key"], canonical_scene(b["scene"]), s.get("branch", ""))
        for s in result["subject_bindings"] for b in result["spec_bindings"]]
    result["explicit_fields"] = sorted(explicit)
    result["task_intent"] = {
        "schema_version": "aiedu.task-intent.v1",
        "resolution_reasons": reasons,
        "assumptions": proposal_assumptions,
        "unresolved": proposal_unresolved,
        "conflicts": conflicts,
        "normalizations": normalizations,
        "mode_source": "explicit" if "spec_bindings" in explicit or "requested_artifacts" in explicit else "resolved",
        "intent_resolution": resolution,
        "artifact_contracts": deepcopy(proposal.get("artifact_contracts") or []),
        "knowledge_need_map": deepcopy(proposal.get("knowledge_need_map") or []),
    }
    return result


def bind_specs(db, value):
    """Resolve IDs using the actual spec service; snapshots remain byte-preserving values."""
    from ..models import FormatSpec
    from ..services.format_specs import spec_dict
    from .management_lifecycle import overlay_ids, visible
    hidden = set(db.scalars(overlay_ids("specs")))
    result = deepcopy(value)
    for position, binding in enumerate(result.get("spec_bindings", [])):
        spec_id = binding.get("spec_id")
        snapshot = binding.get("snapshot") or {}
        if spec_id:
            if spec_id in hidden:
                raise DomainError("RESOURCE_TRASHED", 409)
            obj = db.get(FormatSpec, spec_id)
            if obj is None:
                raise DomainError("SPEC_NOT_FOUND", 422, spec_id=spec_id)
            actual = spec_dict(obj)
            expected = binding.get("spec_version")
            if expected is not None and expected != actual["version"]:
                raise DomainError("SPEC_VERSION_STALE", 409, spec_id=spec_id)
            if snapshot and digest(snapshot) != digest(actual):
                raise DomainError("SPEC_SNAPSHOT_CONFLICT", 409, spec_id=spec_id)
            snapshot = actual
        elif not snapshot:
            mode = canonical_scene(binding["scene"])
            # This only selects existing defaults; no user record is re-created.
            lookup = "default_tutorial" if mode == "knowledge_tutorial" else mode
            available = visible(db.query(FormatSpec), "specs", FormatSpec.id).filter_by(scene=lookup)
            candidates = available.filter_by(is_default=True).all()
            if not candidates:
                candidates = available.filter_by(is_builtin=True).all()
            if not candidates:
                candidates = available.filter_by(allow_explicit_selection=True).all()
                if len(candidates) > 1:
                    raise DomainError("SPEC_SELECTION_REQUIRED",422,scene=lookup,
                                      spec_ids=sorted(s.id for s in candidates))
            if len(candidates) == 1:
                snapshot = spec_dict(candidates[0])
                binding["spec_id"] = candidates[0].id
        actual_scene = canonical_scene(snapshot.get("scene", binding["scene"]))
        compatible = actual_scene == canonical_scene(binding["scene"]) or {actual_scene, binding["scene"]} <= {"default_tutorial", "knowledge_tutorial"}
        if snapshot and not compatible:
            raise DomainError("SPEC_SCENE_CONFLICT", 422)
        binding["snapshot"] = snapshot
        binding["snapshot_hash"] = digest(snapshot)
        binding["spec_version"] = snapshot.get("version", binding.get("spec_version"))
        frozen_binding = freeze_binding_extraction_profile(binding, position=position)
        binding.clear()
        binding.update(frozen_binding)
    from .math_framework import freeze_framework
    return freeze_framework(db, result)


def spec_entries(context, stage, role=None):
    entries = []
    for binding in context.get("spec_bindings", []):
        if role and binding["artifact_role"] not in {role, "tutorial"}:
            continue
        profile = binding.get("extraction_profile")
        if isinstance(profile, dict) and profile.get("profile_hash"):
            entries.append({
                "source_id": profile.get("profile_id") or "spec-extraction-profile",
                "version": profile.get("profile_version"),
                "field": "extraction_profile",
                "sha256": profile["profile_hash"],
                "selected": stage == "planning",
                "reason": "frozen_spec_extraction_profile" if stage == "planning" else "out_of_scope",
                "consumer": stage,
                "message_position": f"context.spec_bindings.{binding['artifact_role']}.extraction_profile",
            })
        for field, content in binding.get("snapshot", {}).items():
            if field not in SPEC_FIELDS:
                continue
            selected = stage in CONSUMERS[field]
            entries.append({"source_id": binding.get("spec_id") or "inline", "version": binding.get("spec_version"),
                "field": field, "sha256": digest(content), "selected": selected,
                "reason": "field_consumer" if selected else "out_of_scope", "consumer": stage,
                "message_position": f"context.spec_bindings.{binding['artifact_role']}.snapshot.{field}"})
    return entries


def build_units(context, chunks=None, outline=None, demo=False):
    from .format_runtime import format_layout, chapter_groups, EXERCISE_LAYOUT, READING_LAYOUT
    roles = context["requested_artifacts"]
    unknown = set(roles) - {"tutorial", "chapter", "book_level", "paper", "exercise", "answer", "cheatsheet"}
    if unknown:
        raise DomainError("UNSUPPORTED_ARTIFACT_ROLE", 422, roles=sorted(unknown))
    coupled = "answer" in roles and bool(set(roles) & {"paper", "exercise"})
    reading = any(canonical_scene(b["scene"]) == "reading_guide" for b in context["spec_bindings"])
    groups, current, size = [], [], 0
    for chunk in chunks or []:
        amount = chunk["end_byte"] - chunk["start_byte"]
        if current and size + amount > 32 * 1024:
            groups.append(current)
            current, size = [], 0
        current.append(chunk["chunk_id"])
        size += amount
    if current:
        groups.append(current)
    units = []
    chapters = chapter_groups(chunks or [])
    for role in roles:
        if coupled and role == "answer":
            continue
        bindings = [b for b in context["spec_bindings"] if b["artifact_role"] == role]
        snapshot = bindings[0].get("snapshot", {}) if bindings else {}
        layout = format_layout(snapshot)
        if layout in {EXERCISE_LAYOUT, READING_LAYOUT} and not snapshot.get("deliverables"):
            sections = chapters or [{"title": context["title"], "chunk_ids": [c["chunk_id"] for c in chunks or []], "source_sections": []}]
            if len(sections) > 64:
                raise DomainError("PLAN_RESOURCE_LIMIT", 422)
            own_units = []
            for number, section in enumerate(sections):
                own_units.append({"unit_id": str(uuid4()), "unit_key": f"{role}:{number}:0", "title": section["title"],
                    "artifact_role": role, "artifact_roles": [role, "answer"] if coupled and role == "exercise" else [role],
                    "required": True, "depends_on": [], "material_chunk_ids": section["chunk_ids"],
                    "source_sections": section["source_sections"], "format_contract": layout,
                    "section_number": number+1+(2 if layout == READING_LAYOUT and chapters else 0),
                    "display_order": len(units)+number+(2 if layout == READING_LAYOUT and chapters else 0),
                    "subject_bindings": context.get("subject_bindings", []), "origin": "demo" if demo else "generated"})
            if layout == READING_LAYOUT and chapters:
                for number, title in enumerate(("全书认知地图", "阅读路线")):
                    units.append({"unit_id": str(uuid4()), "unit_key": f"book_level:{number}", "title": title,
                        "artifact_role": "book_level", "artifact_roles": [role], "required": True,
                        "depends_on": [u["unit_id"] for u in own_units], "material_chunk_ids": [],
                        "format_contract": layout, "section_number": number+1, "display_order": len(units),
                        "subject_bindings": context.get("subject_bindings", []), "origin": "demo" if demo else "generated"})
            units.extend(own_units)
            continue
        deliverables = snapshot.get("deliverables") or []
        titles = [d.get("title") or d.get("name") if isinstance(d, dict) else d for d in deliverables]
        titles = [t for t in titles if isinstance(t, str) and t.strip()]
        if role in {"paper", "exercise"}:
            titles = [context["title"]]  # Questions and answers stay in one candidate.
        elif (not titles and isinstance(outline, list) and role == "tutorial" and not groups
              and (context.get("generation_scope") == "system" or
                   context.get("generation_scope") is None and re.search(r"多章|分章|多节|逐章|全书|[二三四五六七八九十\d]+章", context["raw_input"]))):
            titles = [o["title"] for o in outline if isinstance(o, dict) and isinstance(o.get("title"), str) and o["title"].strip()]
        titles = titles or [context["title"]]
        if len(titles) > 64:
            raise DomainError("PLAN_RESOURCE_LIMIT", 422)
        for index, title in enumerate(titles):
            partitions = groups if role not in {"cheatsheet", "book_level"} and groups else [[]]
            for number, group in enumerate(partitions):
                unit_key = f"{role}:{index}:{number}"
                scopes = [s for s in context.get("subject_bindings", []) if not s.get("unit_keys") or unit_key in s["unit_keys"]]
                described = next((o for o in outline or [] if isinstance(o, dict) and o.get("title") == title), {})
                scoped_domains = described.get("domain_keys") or ([described["domain_key"]] if described.get("domain_key") else [])
                if scoped_domains and "subject_bindings" not in context.get("explicit_fields", []):
                    proposed = {canonical_domain_key(d) for d in scoped_domains if isinstance(d, str)}
                    by_domain = {
                        canonical_domain_key(s["domain_key"]): s
                        for s in context.get("subject_bindings", [])
                    }
                    scopes = [
                        {**by_domain.get(domain, {
                            "branch": context.get("branch", ""),
                            "unit_keys": [],
                        }), "domain_key": domain, "unit_keys": [unit_key]}
                        for domain in sorted(proposed)
                    ]
                if not scoped_domains and len(context.get("subject_bindings", [])) > 1 and not all(s.get("unit_keys") for s in context["subject_bindings"]):
                    # Explicitly mixed units retain all relevant scopes; never silently choose the first.
                    scopes = context["subject_bindings"]
                units.append({"unit_id": str(uuid4()), "unit_key": unit_key, "title": title + (f" · {number+1}" if len(partitions)>1 else ""),
                    "artifact_role": role, "artifact_roles": [role, "answer"] if coupled and role in {"paper", "exercise"} else [role],
                    "required": True, "depends_on": [], "material_chunk_ids": group,
                    "subject_bindings": scopes, "origin": "demo" if demo else "generated"})
    if reading and groups and "book_level" not in roles and not any(u.get("format_contract") == READING_LAYOUT for u in units):
        units.append({"unit_id": str(uuid4()), "title": "全书认知地图与阅读路线", "artifact_role": "book_level",
                      "artifact_roles": ["tutorial"], "depends_on": [], "required": True,
                      "material_chunk_ids": [], "origin": "demo" if demo else "generated"})
    upstream = [u["unit_id"] for u in units if u["artifact_role"] not in {"cheatsheet", "book_level"}]
    for unit in units:
        if unit["artifact_role"] in {"cheatsheet", "book_level"} and not unit["depends_on"]:
            unit["depends_on"] = upstream
    return sorted(units, key=lambda u: bool(u["depends_on"]))
