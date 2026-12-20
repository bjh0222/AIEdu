"""Coupled question/answer candidates. Rendering is a projection, never a second call."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import re
from uuid import uuid4

from .contracts import DomainError, digest
from .format_runtime import EXERCISE_LAYOUT, JUDGEMENT_CHECKBOX, QUESTION_TYPES, normalize_answer_heading_gap

ITEM_SCHEMA = {"items": [{"stem_markdown": "string", "answer": {"final": "string", "reasoning": "string"},
                          "score": "positive number for paper, absent for exercise"}]}

EXERCISE_SCHEMA = {"items": [{"question_type": "|".join(QUESTION_TYPES), "stem_markdown": "unnumbered Chinese Markdown; no headings",
    "source_sections": ["exact source section title covered by this question"],
    "answer": {"final": "answer only", "reasoning": "full internal checking reasoning",
               "display_reasoning": "1-3 concise lines for 拔高题/综合题; empty string for other types"}}]}


LA_QUESTION_META_MARKER = "LA-QUESTION-META"
LA_QUESTION_META_REQUIRED_FIELDS = (
    "blueprint_id", "space", "topic_id", "chapter", "source_chapters",
    "source_section", "difficulty_level", "difficulty_basis",
    "prerequisites", "answer_basis",
)
_LA_QUESTION_META_RE = re.compile(r"<!--\s*LA-QUESTION-META\s*(\{.*?\})\s*-->", re.S)


def _blueprint_topic_id(row):
    """Read only an explicit frozen topic binding; never infer from a suffix."""
    if not isinstance(row, dict):
        return None
    topic_id = row.get("topic_id")
    basis = row.get("difficulty_basis") if isinstance(row.get("difficulty_basis"), dict) else {}
    if topic_id is None:
        topic_id = basis.get("topic_id")
    if not isinstance(topic_id, str) or not topic_id.strip():
        return None
    return topic_id.strip().upper()


def _space_for_topic(topic_id, blueprint_id):
    if isinstance(topic_id, str):
        if topic_id.startswith("LS-"):
            return "linear_space"
        if topic_id.startswith("ES-"):
            return "euclidean_space"
    if isinstance(blueprint_id, str):
        if "-LS-" in blueprint_id:
            return "linear_space"
        if "-ES-" in blueprint_id:
            return "euclidean_space"
    return None


def item_metadata_contract(task_contract):
    """Return the deterministic per-item comment contract requested by the task."""
    if not isinstance(task_contract, dict):
        return None
    if LA_QUESTION_META_MARKER not in json.dumps(task_contract, ensure_ascii=False):
        return None
    arrangement = task_contract.get("teaching_arrangement")
    arrangement = arrangement if isinstance(arrangement, dict) else {}
    blueprints = arrangement.get("question_blueprint") or task_contract.get("question_blueprint") or []
    expected = []
    for row in blueprints if isinstance(blueprints, list) else []:
        if not isinstance(row, dict):
            continue
        blueprint_id = row.get("group") or row.get("blueprint_id")
        if not isinstance(blueprint_id, str) or not blueprint_id.strip():
            continue
        blueprint_id = blueprint_id.strip()
        topic_id = _blueprint_topic_id(row)
        if topic_id is None:
            raise DomainError(
                "ITEM_METADATA_TOPIC_BINDING_REQUIRED", 422,
                blueprint_id=blueprint_id,
                reason="explicit_frozen_topic_id_required_no_suffix_inference",
            )
        expected.append({
            "blueprint_id": blueprint_id,
            "topic_id": topic_id,
            "space": _space_for_topic(topic_id, blueprint_id),
        })
    allowed_topic_ids = list(dict.fromkeys(
        row["topic_id"] for row in expected if row.get("topic_id")
    ))
    return {
        "marker": LA_QUESTION_META_MARKER,
        "placement": "stem_prefix_exactly_once",
        "required_fields": list(LA_QUESTION_META_REQUIRED_FIELDS),
        "topic_policy": "EXACT_BLUEPRINT_TO_FROZEN_TOPIC_MAPPING",
        "allowed_topic_ids": allowed_topic_ids,
        "items": expected,
    }


def validate_item_metadata_contract(items, task_contract, unit_id):
    """Fail closed on missing, duplicate, malformed or mismatched item metadata."""
    if (isinstance(task_contract, dict)
            and task_contract.get("marker") == LA_QUESTION_META_MARKER
            and isinstance(task_contract.get("required_fields"), list)):
        contract = task_contract
    else:
        contract = item_metadata_contract(task_contract)
    if contract is None:
        return
    expected_by_id = {row["blueprint_id"]: row for row in contract["items"] if row.get("blueprint_id")}
    for index, item in enumerate(items or [], 1):
        stem = item.get("stem_markdown") if isinstance(item, dict) else None
        matches = _LA_QUESTION_META_RE.findall(stem) if isinstance(stem, str) else []
        if len(matches) == 0:
            raise DomainError("ITEM_METADATA_COMMENT_REQUIRED", 422, unit_id=unit_id, ordinal=index)
        if len(matches) > 1:
            raise DomainError("ITEM_METADATA_COMMENT_DUPLICATE", 422, unit_id=unit_id, ordinal=index, count=len(matches))
        if not re.match(r"^\s*<!--\s*LA-QUESTION-META\s*\{.*?\}\s*-->", stem, re.S):
            raise DomainError("ITEM_METADATA_COMMENT_PLACEMENT_INVALID", 422, unit_id=unit_id, ordinal=index)
        try:
            metadata = json.loads(matches[0])
        except (TypeError, ValueError):
            raise DomainError("ITEM_METADATA_JSON_INVALID", 422, unit_id=unit_id, ordinal=index) from None
        if not isinstance(metadata, dict):
            raise DomainError("ITEM_METADATA_JSON_INVALID", 422, unit_id=unit_id, ordinal=index)
        missing = [field for field in contract["required_fields"] if field not in metadata]
        if missing:
            raise DomainError("ITEM_METADATA_FIELD_MISSING", 422, unit_id=unit_id, ordinal=index, fields=missing)
        blueprint_id = item.get("blueprint_id")
        if not blueprint_id and contract["items"]:
            blueprint_id = contract["items"][index - 1].get("blueprint_id") if index <= len(contract["items"]) else None
        if metadata.get("blueprint_id") != blueprint_id:
            raise DomainError("ITEM_METADATA_BLUEPRINT_MISMATCH", 422, unit_id=unit_id, ordinal=index, expected=blueprint_id, received=metadata.get("blueprint_id"))
        expected = expected_by_id.get(blueprint_id)
        if expected:
            if not expected.get("topic_id"):
                raise DomainError(
                    "ITEM_METADATA_TOPIC_BINDING_REQUIRED", 422,
                    unit_id=unit_id, ordinal=index, blueprint_id=blueprint_id,
                )
            if metadata.get("topic_id") != expected["topic_id"]:
                raise DomainError("ITEM_METADATA_TOPIC_MISMATCH", 422, unit_id=unit_id, ordinal=index, expected=expected["topic_id"], received=metadata.get("topic_id"), allowed_topic_ids=contract.get("allowed_topic_ids") or [])
            if expected.get("space") and metadata.get("space") != expected["space"]:
                raise DomainError("ITEM_METADATA_SPACE_MISMATCH", 422, unit_id=unit_id, ordinal=index, expected=expected["space"], received=metadata.get("space"))


def normalize_items(output, role, unit_id, format_contract=None, source_sections=None, task_contract=None, *, item_ids=None, batch_mode=False):
    candidates = output.get("items")
    if not isinstance(candidates, list) or not candidates:
        raise DomainError("ITEMS_REQUIRED", 422)
    if item_ids is not None:
        if not isinstance(item_ids, list) or len(item_ids) != len(candidates):
            raise DomainError("ITEM_SLOT_SET_MISMATCH", 422,
                              slots=len(item_ids) if isinstance(item_ids, list) else None,
                              received=len(candidates))
        if any(not isinstance(value, str) or not value.strip() for value in item_ids) or len(item_ids) != len(set(item_ids)):
            raise DomainError("ITEM_SLOT_IDENTITY_INVALID", 422)
    items = []
    for ordinal, candidate in enumerate(candidates, 1):
        if not isinstance(candidate, dict):
            raise DomainError("INVALID_ITEM", 422)
        stem, answer = candidate.get("stem_markdown"), candidate.get("answer")
        if (not isinstance(stem, str) or not stem.strip() or not isinstance(answer, dict)
                or any(not isinstance(answer.get(k), str) or not answer[k].strip() for k in ("final", "reasoning"))):
            raise DomainError("ITEM_ANSWER_INCOMPLETE", 422)
        score = candidate.get("score")
        if role == "exercise" and score is not None:
            raise DomainError("EXERCISE_SCORE_FORBIDDEN", 422)
        if role == "paper":
            try:
                number = Decimal(str(score))
                if not number.is_finite() or number <= 0 or type(score) not in {int, float}:
                    raise ValueError()
            except (InvalidOperation, ValueError):
                raise DomainError("PAPER_SCORE_REQUIRED", 422) from None
        value = {"item_id": item_ids[ordinal - 1] if item_ids is not None else str(uuid4()), "section_id": unit_id, "ordinal": ordinal,
                 "stem_markdown": stem, "answer": {k: answer[k] for k in ("final", "reasoning")}}
        from .adaptive_format import LAYOUT, validate_item
        if format_contract == LAYOUT:
            value.update(validate_item(candidate, task_contract or {}, ordinal=ordinal))
            display = answer.get("display_reasoning", "")
            if not isinstance(display, str):
                raise DomainError("TASK_DISPLAY_REASONING_INVALID", 422)
            value["answer"]["display_reasoning"] = display
        if format_contract == EXERCISE_LAYOUT:
            kind = candidate.get("question_type")
            display = answer.get("display_reasoning", "")
            refs = candidate.get("source_sections", [])
            if kind not in QUESTION_TYPES or not isinstance(display, str):
                raise DomainError("EXERCISE_FORMAT_INVALID", 422)
            if kind in {"拔高题", "综合题"}:
                if not 1 <= len([l for l in display.splitlines() if l.strip()]) <= 3:
                    raise DomainError("EXERCISE_DISPLAY_REASONING_INVALID", 422)
            elif display.strip():
                raise DomainError("EXERCISE_DISPLAY_REASONING_FORBIDDEN", 422)
            if (not isinstance(refs, list) or any(not isinstance(r, str) or r not in (source_sections or []) for r in refs)
                    or re.search(r"(?m)^\s*(?:#{1,6}\s|\*\*\d+\.)", stem)):
                raise DomainError("EXERCISE_FORMAT_INVALID", 422)
            value.update(question_type=kind, source_sections=refs)
            value["answer"]["display_reasoning"] = display.strip()
        if role == "paper":
            value["score"] = score
        for field in ("formal_assertions", "transfer_assertions"):
            if field in candidate:
                assertions = candidate[field]
                if (not isinstance(assertions, list) or len(assertions) > 24
                        or any(not isinstance(a, dict) for a in assertions)
                        or len(__import__("json").dumps(assertions, ensure_ascii=False).encode()) > 32000):
                    raise DomainError("ITEM_ASSERTIONS_INVALID", 422)
                # Preserve proposed metadata for the independent verifier. The
                # source binder must still reject unrelated or translated data.
                value[field] = assertions
        value["content_hash"] = digest(value)
        items.append(value)
    if format_contract == EXERCISE_LAYOUT:
        if not batch_mode and (not any(i["question_type"] == "判断题" for i in items) or not any(i["question_type"] != "判断题" for i in items)):
            raise DomainError("EXERCISE_COLUMNS_INCOMPLETE", 422)
        if not batch_mode and set(source_sections or []) - {s for i in items for s in i["source_sections"]}:
            raise DomainError("EXERCISE_SECTION_COVERAGE_INCOMPLETE", 422)
        items.sort(key=lambda i: QUESTION_TYPES.index(i["question_type"]))
        for ordinal, item in enumerate(items, 1):
            item["ordinal"] = ordinal
            item["content_hash"] = digest({k:v for k,v in item.items() if k != "content_hash"})
    from .adaptive_format import LAYOUT, validate_quantity
    if format_contract == LAYOUT:
        validate_quantity(items, task_contract or {})
    validate_item_metadata_contract(items, task_contract or {}, unit_id)
    return items


def render_items(items, role, answers=False):
    lines = ["# 参考答案" if answers else ("# 试卷" if role == "paper" else "# 练习")]
    if role == "paper" and not answers:
        total = sum(Decimal(str(i["score"])) for i in items)
        lines.extend([f"满分：{total}；共 {len(items)} 题。", ""])
    for item in items:
        label = f"## {item['ordinal']}."
        if not answers and role == "paper":
            label += f"（{item['score']} 分）"
        lines.extend([label, "", item["answer"]["final"] if answers else item["stem_markdown"], ""])
        if answers:
            lines.extend([item["answer"]["reasoning"], ""])
    return "\n".join(lines)


def render_unit_items(items, unit, answers_only=False, *, projection_version=4):
    from .adaptive_format import LAYOUT, render
    if unit.get("format_contract") == LAYOUT:
        return render(items, unit, answers_only)
    if projection_version not in (1, 2, 3, 4):
        raise DomainError("EXERCISE_PROJECTION_VERSION_UNKNOWN", 422)
    if unit.get("format_contract") != EXERCISE_LAYOUT:
        if answers_only:
            return render_items(items, unit["artifact_role"], True)
        return normalize_answer_heading_gap(
            render_items(items, unit["artifact_role"]) + "\n\n" + render_items(items, unit["artifact_role"], True)
        )
    from ..services.format_specs import cn_numeral
    title = unit["title"]+(" · 参考答案" if answers_only else "")
    lines = [f"## {cn_numeral(unit.get('section_number', 1))}、{title}", ""]
    if not answers_only:
        for column, kinds in (("一、易错辨析", ("判断题",)), ("二、训练", QUESTION_TYPES[1:])):
            lines.extend([f"### {column}", ""])
            if column == "一、易错辨析":
                lines.extend([f"> 考察知识点：{unit['title']}。", ""])
            for kind in kinds:
                group = [i for i in items if i["question_type"] == kind]
                if not group:
                    continue
                lines.extend([f"#### {kind}", ""])
                for item in group:
                    lines.extend([f"**{item['ordinal']}.** {item['stem_markdown'].strip()}", ""])
                    if kind == "判断题":
                        # v1 保留历史空 GFM 任务项；v2 保留"待判断"文案；v3 起按规范 v27 投影右对齐复选框。
                        lines.extend(["- [ ]" if projection_version == 1 else
                                      "- [ ] 待判断" if projection_version == 2 else
                                      JUDGEMENT_CHECKBOX, ""])
                    elif projection_version >= 3:
                        gap = 2 if kind == "选择题" else 3 if kind in {"拔高题", "综合题"} else 1
                        lines.extend([""] * (gap - 1))
                    else:
                        lines.extend([""]*(2 if kind == "选择题" else 3))
    lines.extend(["### 参考答案", ""])
    for item in items:
        final = item['answer']['final'].strip()
        label = "" if projection_version >= 3 and re.match(r"^(?:答案|答)\s*[:：]", final) else "答案："
        lines.extend([f"**{item['ordinal']}.** {label}{final}"])
        if item["question_type"] in {"拔高题", "综合题"}:
            explanation = item["answer"]["display_reasoning"]
            lines.append(("" if projection_version >= 3 and re.match(r"^解析\s*[:：]", explanation) else "解析：") + explanation)
        lines.append("")
    body = "\n".join(lines)
    return normalize_answer_heading_gap(body) if projection_version >= 4 else body


def project_units(units):
    for unit in sorted(units, key=lambda u: u.get("display_order", units.index(u))):
        if unit.get("items"):
            for role in unit.get("artifact_roles", [unit["artifact_role"]]):
                from .adaptive_format import LAYOUT
                body = (render_unit_items(unit["items"], unit, role == "answer") if unit.get("format_contract") in {EXERCISE_LAYOUT, LAYOUT}
                        else render_items(unit["items"], unit["artifact_role"], role == "answer"))
                yield unit | {"artifact_role": role, "file_id": f"{unit['unit_id']}-{role}", "body": body}
        else:
            roles = unit.get("artifact_roles") or [unit["artifact_role"]]
            for role in roles:
                yield unit | {
                    "file_id": (unit["unit_id"] if role == unit["artifact_role"]
                                else f"{unit['unit_id']}-{role}"),
                    "artifact_role": role,
                }
