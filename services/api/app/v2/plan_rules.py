"""Compile structured A constraints before B. Never infer thresholds from prose."""
from .contracts import DomainError, digest

VERSION = "aiedu.plan-rules.v1"
METRICS = ("nonroutine_operations", "concept_interactions", "dependency_depth")


def compile_rules(plan):
    result = {}
    for unit in plan["units"]:
        uid = unit["unit_id"]
        if uid in result:
            raise DomainError("PLAN_UNIT_DUPLICATE", 422, unit_id=uid)
        missing = set(unit.get("depends_on", [])) - result.keys()
        if missing:
            raise DomainError("PLAN_PREREQUISITE_UNBOUND", 422, unit_id=uid, missing=sorted(missing))
        result[uid] = _unit_rules(unit)
    body = {"version": VERSION, "units": result}
    return body | {"hash": digest(body)}


def _unit_rules(unit):
    uid = unit["unit_id"]
    design = unit.get("output_design") or {}
    teaching = unit.get("teaching_arrangement") or {}
    role = unit.get("artifact_role")
    rules, slots = [], []

    def add(path, quantifier, threshold, measure, *, target=uid, hard=True, stage="B"):
        rules.append({"source_ref": [uid, path], "target": target, "quantifier": quantifier,
                      "threshold": threshold, "unit": measure, "hard": hard, "stage": stage})

    for dep in unit.get("depends_on", []):
        add("depends_on", "requires", dep, "unit_id", stage="A")
    for key in ("answer_placement", "explanation_policy"):
        if key in design and role in ("paper", "exercise"):
            add("output_design."+key, "display", design[key], key, stage="render")
    for index, text in enumerate(teaching.get("acceptance_criteria", [])):
        add(f"teaching_arrangement.acceptance_criteria[{index}]", "qualitative", digest(text),
            "criterion_hash", hard=False, stage="C")
    if role not in ("paper", "exercise"):
        return {"rules": rules, "slots": slots}

    quantity = teaching.get("quantity")
    groups = teaching.get("question_blueprint") or []
    if quantity is None and not groups:
        return {"rules": rules, "slots": slots}
    counts = [row.get("quantity") for row in groups]
    if (type(quantity) is not int or quantity < 1
            or any(type(n) is not int or n < 1 for n in counts)
            or (groups and sum(counts) != quantity)
            or design.get("quantity_per_group") not in (None, quantity)):
        raise DomainError("PLAN_QUANTITY_CONFLICT", 422, unit_id=uid,
                          sources=["teaching_arrangement.quantity", "question_blueprint", "quantity_per_group"])
    add("teaching_arrangement.quantity", "exact", quantity, "items")
    # An instrument-level target is never silently assigned to each paper item.
    target = design.get("difficulty_target") or {}
    each = (teaching.get("difficulty_basis") or {}).get("each_item", {})
    if not isinstance(each, dict):
        raise DomainError("PLAN_RULE_INVALID", 422, unit_id=uid)
    if not groups:
        groups = [{"quantity": quantity}]
    minima = []
    for group_index, group in enumerate(groups):
        basis = group.get("difficulty_basis") or {}
        thresholds = {}
        for metric in METRICS:
            key = "minimum_" + metric
            universal = each.get(key, 0)
            if type(universal) is not int or universal < 0:
                raise DomainError("PLAN_RULE_INVALID", 422, unit_id=uid, metric=metric)
            if universal and group_index == 0:
                add("teaching_arrangement.difficulty_basis.each_item."+key, "each", universal, metric)
            if role == "paper":
                if key in target and group_index == 0:
                    add("output_design.difficulty_target."+key, "aggregate", target[key], metric, stage="C")
                if universal:
                    thresholds[metric] = universal
                continue
            value = basis.get(key, basis.get(metric))
            if key in basis and (type(value) is not int or value < 0):
                raise DomainError("PLAN_RULE_INVALID", 422, unit_id=uid, metric=metric)
            if type(value) is int and value >= 0:
                add(f"question_blueprint[{group_index}].difficulty_basis", "group", value, metric,
                    target=[uid, group_index])
            else:
                value = target.get(key, 0)
                if key in target:
                    add("output_design.difficulty_target."+key, "group", value, metric, target=[uid, group_index])
            if value or universal:
                thresholds[metric] = max(value, universal)
        minima.append(thresholds)
    for group_index, group in enumerate(groups):
        for _ in range(group["quantity"]):
            ordinal = len(slots) + 1
            slots.append({"slot_id": f"{uid}:item:{ordinal:04d}", "ordinal": ordinal,
                          "minima": minima[group_index]})
    return {"rules": rules, "slots": slots}
