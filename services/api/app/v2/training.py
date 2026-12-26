"""Programming simulation v1. Only verified packages reach the training routes."""
import keyword
import re
import unicodedata
from itertools import product
from pathlib import Path

from ..db import SessionLocal
from ..models import GoalMaterial
from .contracts import DomainError, digest, sha
from .runtime import dump, fence, job, load, write
from .storage import BlobStore
from .training_vm import parse, require, run

VERSION = "integer-vm.v1"
SUPPORTED_PACKAGES = (VERSION, "cpp17.v1", "stdio.v1")
REQUIREMENTS_SOURCE = "requirements.v1"


def requested_counts(text):
    """Bind unambiguous numeric requests, allowing B to handle per-item wording."""
    text = unicodedata.normalize("NFKC", text)
    result = {}
    for name, prefix in (("total", ""), ("hidden", "隐藏\\s*")):
        pattern = rf"(?<![\d.])([0-9]{{1,3}})\s*(?:个|道|组)?\s*{prefix}测试点"
        matches = [match[1] for match in re.finditer(pattern, text)
                   if not re.search(r"(?:至少|最多|至多|不少于|不超过|约|超过|小于|大于|[~到至–-])\s*$",
                                    text[:match.start()])
                   and not re.match(r"\s*(?:以上|以下|以内|左右)", text[match.end():])]
        if len(set(matches)) == 1 and not re.search(r"第\s*\d+\s*题", text):
            result[name] = int(matches[0])
    return result


def verify_counts(case_sets, counts):
    for case_set in case_sets:
        total = len(case_set["checks"])
        if not (total == counts.get("total", total)
                and total - case_set["public"] == counts.get("hidden", total - case_set["public"])):
            raise DomainError("TRAINING_TEST_COUNT", 422)


def selected(context):
    return ("编程仿真训练" in context.get("raw_input", "")
            or context.get("execution_policy", {}).get("training") is True
            or any(spec.get("scene") in ("training", "编程仿真训练") for spec in context.get("spec_bindings", [])))


def training_requirement(text):
    return text.replace("编程仿真训练", "").strip().strip("：:，,。.!！?？-—").strip()


def plan_training(run_id, worker, epoch, state, invoke, context, language, counts, factory):
    plan = state["plan"]
    if "training_blueprint" in plan:
        if digest({k: v for k, v in plan.items() if k != "plan_hash"}) != plan["plan_hash"]:
            raise DomainError("TRAINING_PLAN_INVALID", 422)
        return plan["training_blueprint"]
    skill = Path(__file__).with_name("training_planning.md").read_text(encoding="utf8")
    blueprint, audit = invoke(run_id, worker, epoch, state, stage="training_a", unit_id="training_a",
        role="planning", data={"request": context["raw_input"],
            "hard_constraints": context.get("hard_constraints", []),
            "difficulty_note": context.get("difficulty_note", ""),
            "language": language or "Python 整数子集", "requested_test_counts": counts},
        system=skill, provider_factory=factory,
        entries=[{"source_id": "training-planning", "version": "1", "sha256": sha(skill), "consumer": "A"}],
        _json_repair=False)
    problems = blueprint.get("problems") if isinstance(blueprint, dict) else None
    fields = ("topic", "difficulty", "requirements")
    if (not isinstance(problems, list) or len(problems) < 1 or (not language and len(problems) != 1)
            or set(blueprint) != {"problems"}
            or any(not isinstance(p, dict) or set(p) != set(fields)
                   or any(not isinstance(p[k], str) or not p[k].strip() for k in fields) for p in problems)):
        raise DomainError("TRAINING_PLAN_INVALID", 422)
    with write() as db:
        obj = job(db, run_id)
        fence(obj, worker, epoch)
        plan["training_blueprint"] = blueprint
        plan["plan_hash"] = digest({k: v for k, v in plan.items() if k != "plan_hash"})
        state["training_a_audit"] = audit
        state["stages"].update(training_a="done", training_b="running")
        obj.state_json = dump(state)
        obj.state_revision += 1
    return blueprint


def tokens(text):
    require(isinstance(text, str) and len(text) <= 8192)
    words = text.split()
    require(words and all(re.fullmatch(r"-?[0-9]{1,19}", x) for x in words))
    return list(map(int, words))


def inputs(fields, values):
    args = {}
    i = 0
    for f in fields:
        size = args[f["length"]] if f.get("length") else 1
        part = values[i:i+size]
        require(len(part) == size and all(f["min"] <= n <= f["max"] for n in part))
        args[f["name"]] = tuple(part) if f.get("length") else part[0]
        i += size
    require(i == len(values))
    return args


def points(fields):
    require(isinstance(fields, list) and 1 <= len(fields) <= 8)
    known, domains = {}, []
    for f in fields:
        name, lo, hi = f["name"], f["min"], f["max"]
        require(set(f) <= {"name", "min", "max", "length"})
        require(re.fullmatch("[a-z][a-z0-9_]{0,23}", name) and not keyword.iskeyword(name)
                and name not in known and name not in ("print", "range", "abs", "sum", "min", "max", "len"))
        require(type(lo) is type(hi) is int and -10**9 <= lo <= hi <= 10**9)
        if "length" in f:
            ref = known[f["length"]]
            require("length" not in ref and 1 <= ref["min"] <= ref["max"] <= 1000)
        known[name] = f
        domains.append(sorted(n for n in {lo, lo+1, hi-1, hi, (lo+hi)//2, -1, 0, 1} if lo <= n <= hi))
    low, high = [d[0] for d in domains], [d[-1] for d in domains]
    rows = [low, high]
    for i, d in enumerate(domains):
        for v in d:
            rows.append(low[:i]+[v]+low[i+1:])
    if len(fields) == 2:
        rows.extend(product(*domains))
    for row in rows:
        yield [v for f, x in zip(fields, row)
               for v in [x] * (row[list(known).index(f["length"])] if "length" in f else 1)]
    for pattern in ("up", "down", "alternate"):
        row = []
        for f, d in zip(fields, domains):
            if "length" not in f:
                row.append(d[-1])
                continue
            size = known[f["length"]]["max"]
            vals = [d[i % len(d)] for i in range(size)]
            row.extend(sorted(vals, reverse=pattern == "down") if pattern != "alternate"
                       else [d[0] if i%2 else d[-1] for i in range(size)])
        yield row


def build(b, review=None):
    for key in ("title", "statement"):
        require(isinstance(b[key], str) and b[key].strip())
    require(b["output"] == "integer_tokens" and b["complete"] is True)
    fields = b["fields"]
    cases = {}
    require(isinstance(b["samples"], list) and 1 <= len(b["samples"]) <= 12)
    for s in b["samples"]:
        case, expected = tuple(tokens(s["input"])), tokens(s["output"])
        require(case not in cases)
        cases[case] = expected
    count = len(cases)
    target = b.get("test_count")
    require(target is None or type(target) is int and count < target <= 96)
    for case in points(fields):
        cases.setdefault(tuple(case), None)
        if len(cases) == target:
            break
    require(target is None or len(cases) == target)
    require(len(cases) > count)
    program = parse(b["reference"])
    if review is not None:
        require(review["correct"] is True)
        independent = parse(review["solution"])
    checks, peak = [], 0
    for case, expected in cases.items():
        args = inputs(fields, case)
        result = run(program, args, 50000)
        require(result["status"] == "ok" and (expected is None or result["output"] == expected))
        if review is not None:
            other = run(independent, args, 50000)
            require(other["status"] == "ok" and other["output"] == result["output"])
        peak = max(peak, result["steps"])
        checks.append(dict(values=list(case), output=result["output"], steps=result["steps"]))
    return dict(version=VERSION, checker="integer_tokens", budget=peak*2, checks=checks, public=count)


def execute(run_id, worker, epoch, state, factory):
    from .inference import invoke
    from .tasks import live_context
    from .training_runner import VERSION as STDIO_VERSION, verify_runtime
    from .training_exchange import FORMAT as IMPORT_FORMAT, unpack
    skill = Path(__file__).with_name("training_skill.md").read_text(encoding="utf8")
    sources, photos = [], []
    imported = None
    from_requirements = state.get("training_source") == REQUIREMENTS_SOURCE
    with SessionLocal() as db:
        ctx = live_context(db, state["context"])
        for mid in ctx["material_ids"]:
            m = db.get(GoalMaterial, mid)
            require(m.goal_id == job(db, run_id).goal_id and m.extract_status == "ok")
            text = BlobStore().get(m.extracted_hash).decode()
            require(sha(text) == m.extracted_hash)
            if m.extractor_version == "training-photo.v1":
                photos.append(m.extracted_hash)
            elif m.extractor_version == IMPORT_FORMAT:
                require(len(ctx["material_ids"]) == 1)
                imported = unpack(text)["package"]
            else:
                sources.append(text)
    if from_requirements:
        if ctx["material_ids"] or not training_requirement(ctx["raw_input"]):
            raise DomainError("TRAINING_REQUIREMENT_REQUIRED", 422)
    else:
        require(sources or photos or imported)
    language = imported.get("language") if imported else state.get("training_language")
    legacy_cpp = "training_language" not in state and bool(
        re.search(r"(?i)c\s*\+\s*\+|cpp|Ｃ＋＋", ctx["raw_input"]))
    if imported:
        legacy_cpp = imported["version"] == "cpp17.v1"
    if language:
        verify_runtime(language)
    if language or legacy_cpp:
        skill = Path(__file__).with_name("training_cpp.md").read_text(encoding="utf8")
        skill += f"\n本次固定语言为 {language or 'C++17'}。"
    skill_name = "training_cpp" if language or legacy_cpp else "training_skill"
    skill_version = STDIO_VERSION if language else "cpp17.v1" if legacy_cpp else VERSION

    def call(stage, role, data, instruction):
        if stage == "training_c" and from_requirements:
            data = {**data, "blueprint": state["plan"]["training_blueprint"]}
            instruction += "\n按计划顺序核对每道公开题面是否满足命题要求，再独立求解。"
        return invoke(run_id, worker, epoch, state, stage=stage, unit_id=stage, role=role,
                      data=data, system=skill+"\n"+instruction, provider_factory=factory,
                      entries=[dict(name=skill_name, sha256=sha(skill), version=skill_version)],
                      _json_repair=False)

    counts = {} if imported else requested_counts(ctx["raw_input"])
    if imported:
        b, audit = imported["problem"], {"origin": IMPORT_FORMAT, "imported_package_hash": digest(imported)}
    elif from_requirements:
        blueprint = plan_training(run_id, worker, epoch, state, invoke, ctx, language, counts, factory)
        b, audit = call("training_b", "generation", dict(blueprint=blueprint, language=language,
                        requested_test_counts=counts),
                        "执行 B。按已冻结的蓝图逐题原创命题，使用指定语言和本技能规定的 B 题包结构。"
                        "本次由你设计公开样例及预期输出，把约束和样例写入公开题面。"
                        "公开题面、备注和代码骨架禁止包含解法。无法满足蓝图时返回 error。")
        if language and (not isinstance(b, dict) or not isinstance(b.get("problems"), list)
                         or len(b["problems"]) != len(blueprint["problems"])):
            raise DomainError("TRAINING_PLAN_MISMATCH", 422)
    else:
        b, audit = call("training_b", "generation", dict(request=ctx["raw_input"], language=language,
                        requested_test_counts=counts, sources=sources, photos=photos),
                        "执行 B，识别全部题面并输出 B 对象。")
    if language or legacy_cpp:
        from .training_cpp import deliver
        return deliver(run_id, worker, epoch, state, call, b, audit,
                       language=language or "C++17", legacy=legacy_cpp, counts=counts, imported=imported)
    complete_integer(run_id, worker, epoch, state, call, b, audit, counts, imported)


def complete_integer(run_id, worker, epoch, state, call, b, audit, counts, imported):
    try:
        candidate = build(b)
    except (ValueError, LookupError, TypeError, SyntaxError, RecursionError):
        raise DomainError("TRAINING_PACKAGE_INVALID", 422) from None
    verify_counts([candidate], counts)
    if imported and any(imported.get(key) != value for key, value in candidate.items()):
        raise DomainError("TRAINING_IMPORT_REPLAY_FAILED", 422)
    with write() as db:
        obj = job(db, run_id)
        fence(obj, worker, epoch)
        state["stages"].update(training_b="done", training_c="running")
        state.update(training_candidate_hash=digest(candidate), training_b_audit=audit)
        obj.state_json = dump(state)
        obj.state_revision += 1
    review, receipt = call("training_c", "review",
                           {k: b[k] for k in ("statement","fields","samples","output","title")},
                           "执行 C。独立核查规格是否完整忠实于题面并独立求解，只输出 C 对象。")
    try:
        require(build(b, review) == candidate)
    except (ValueError, LookupError, TypeError, SyntaxError, RecursionError):
        raise DomainError("TRAINING_CHECK_FAILED", 422) from None
    publish_training(run_id,worker,epoch,state,audit,receipt,dict(problem=b, review=review, **candidate))


def publish_training(run_id,worker,epoch,state,audit,receipt,package):
    from .tasks import live_context
    with write() as db:
        obj = job(db, run_id)
        fence(obj, worker, epoch)
        live_context(db, state["context"])
        from .model_roles import qualified_family
        gen, rev = (qualified_family(a.get("model_family")) for a in (audit, receipt))
        independent = bool(gen and rev and gen != rev)
        state["training_quality"] = dict(scope_description="题面规格、样例与双解测试点复算", verdict="pass", quality_status="checked",
            calibration_status="not_calibrated", professional_certification=False,
            model_family_independent=independent, family_relationship=(
                "different" if independent else "same" if gen and rev else "unknown"))
        state["training_quality"]["package_hash"] = digest(package)
        state["stages"].update(training_b="done", training_c="done")
        state.update(training_package=package, training_hash=digest(package), training_c_audit=receipt,
                     stop_reason="training_ready")
        obj.status, obj.state_json = "completed", dump(state)
        obj.state_revision += 1


def ready_package(task_id, run_id):
    from .tasks import require_live_task
    with SessionLocal() as db:
        require_live_task(db, task_id)
        obj = job(db, run_id)
        state = load(obj.state_json)
        p = state.get("training_package")
        if (state.get("training_quality", {}).get("verdict") != "pass"
                or obj.goal_id != task_id or obj.status != "completed" or not p or p.get("version") not in SUPPORTED_PACKAGES
                or state.get("training_hash") != digest(p) or state.get("stop_reason") != "training_ready"):
            raise DomainError("TRAINING_NOT_READY", 409)
        return p


def access(task_id, run_id, body=None):
    p = ready_package(task_id, run_id)
    if p["version"] != VERSION:
        from .training_cpp import access as evaluate
        return evaluate(p, body)
    b = p["problem"]
    if body is None:
        return {k:b[k] for k in ("title","statement","fields","samples")} | dict(budget=p["budget"])
    try:
        program = parse(body["code"])
        require(body["action"] in ("run","submit"))
    except (ValueError, SyntaxError, TypeError, LookupError, RecursionError):
        raise DomainError("TRAINING_SYNTAX", 422) from None
    results = []
    for i, case in enumerate(p["checks"]):
        if i >= p["public"] and body["action"] == "run":
            break
        row = run(program, inputs(b["fields"], case["values"]), p["budget"])
        if row["status"] == "ok" and row["output"] != case["output"]:
            row["status"] = "wrong"
        if i >= p["public"]:
            row.pop("output")
        else:
            row["output"] = [str(v) for v in row["output"]]
        results.append(row)
    return results
