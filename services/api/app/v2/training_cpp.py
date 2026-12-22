"""One B extraction and one blind C solution set per C++ paper."""
import math
import re
from .contracts import DomainError, digest
from .runtime import write, job, fence, dump
from .training_runner import CONTAINER_LIMIT_MS, VERSION as STDIO_VERSION, is_container, prepare

VERSION = "cpp17.v1"


def check(condition, code="TRAINING_PACKAGE_INVALID"):
    if not condition:
        raise DomainError(code, 422)


def same(expected, actual, checker):
    a, b = expected.split(), actual.split()
    if not a or len(a) != len(b):
        return False
    if checker == "tokens":
        return a == b
    if checker != "float":
        return False
    try:
        return all(math.isfinite(x) and math.isfinite(y) and math.isclose(x,y,rel_tol=1e-6,abs_tol=1e-6)
                   for x,y in zip(map(float,a),map(float,b)))
    except (ValueError, OverflowError):
        return False


def variants(data):
    for match in re.finditer(r"\S+",data):
        token = match.group()
        if re.fullmatch(r"-?\d{1,10}", token):
            n = int(token)
            values = [0,1,-1,2,n-1,n+1]
        elif token.isascii() and token.isalnum():
            values = [token.swapcase(),token[::-1],token[:1],token+"1","a","z","1","99","999"]
        else:
            continue
        for v in values:
            yield data[:match.start()]+str(v)+data[match.end():]


def assess(problem, language="C++17", *, legacy=True):
    check(isinstance(problem,dict) and isinstance(problem.get("notes",""),str))
    for key in ("title","statement","starter","reference","validator"):
        check(isinstance(problem.get(key),str) and problem[key].strip())
    checker = problem.get("checker")
    check(checker in ("tokens","float"))
    seeds = problem.get("inputs")
    target = None if legacy else problem.get("test_count")
    check(target is None or type(target) is int and 2 <= target <= 48, "TRAINING_TEST_COUNT")
    check(isinstance(seeds,list) and (2 if target == 2 else 3) <= len(seeds) <= (32 if legacy else 48))
    check(all(isinstance(s,str) and 0<len(s.strip())<=8192 for s in seeds))
    samples = problem.get("sample_outputs",[])
    check(isinstance(samples,list) and len(samples)<=len(seeds))
    validator = prepare(language, problem["validator"])
    reference = prepare(language, problem["reference"])

    def valid(data):
        r = validator(data)
        return r["status"]=="ok" and r["output"]=="1"

    for invalid in (seeds[0]+"\n0", ""):
        result = validator(invalid)
        check((legacy or result["status"] == "ok") and
              (result["status"] != "ok" or result["output"] != "1"))
    cases = {}
    peak = 0
    for i, source in enumerate(seeds):
        data = source.strip()
        check(valid(data))
        result = reference(data)
        check(result["status"]=="ok" and same(result["output"],result["output"],checker))
        if i < len(samples):
            check(same(str(samples[i]),result["output"],checker))
        cases[data] = dict(input=data,output=result["output"],steps=result["steps"])
        peak = max(peak,result["steps"])
    check(len(cases)==len(seeds))
    public = max(2 if target != 2 else 1,len(samples))
    check(target is None or public < target and len(cases) <= target, "TRAINING_TEST_COUNT")
    limit = target or (max(12, len(cases)) if is_container(language) else 48)
    for data in list(cases):
        if len(cases) >= limit:
            break
        added = 0
        for attempt,variant in enumerate(variants(data)):
            if attempt >= (6 if is_container(language) else 22) or added >= 3 or len(cases)>=limit:
                break
            if variant in cases or not valid(variant):
                continue
            r = reference(variant)
            check(r["status"]=="ok" and same(r["output"],r["output"],checker))
            cases[variant] = dict(input=variant,output=r["output"],steps=r["steps"])
            peak = max(peak,r["steps"])
            added += 1
    check(target is None or len(cases) == target, "TRAINING_TEST_COUNT")
    check(public<len(cases))
    return {k:problem[k] for k in ("title","statement","starter","checker")} | dict(
        notes=problem.get("notes") or "", checks=list(cases.values()),public=public,
        budget=CONTAINER_LIMIT_MS if is_container(language) else peak*2)


def visible(p):
    return {k:p[k] for k in ("title","statement","notes","starter","checker","budget")} | dict(
        samples=[dict(input=c["input"],output=c["output"]) for c in p["checks"][:p["public"]]])


def _case_projection(problem):
    return (problem["checker"], problem["public"],
            [(case["input"], case["output"]) for case in problem["checks"]])


def deliver(run_id,worker,epoch,state,call,b,audit, *, language="C++17", legacy=True, counts=None, imported=None):
    from .training import publish_training, verify_counts
    check(isinstance(b,dict) and b.get("language")==language and isinstance(b.get("problems"),list) and 1<=len(b["problems"])<=15)
    problems = [assess(p, language, legacy=legacy) for p in b["problems"]]
    verify_counts(problems, counts or {})
    if imported:
        try:
            original = [_case_projection(problem) for problem in imported["problems"]]
        except (KeyError, TypeError):
            raise DomainError("TRAINING_IMPORT_INVALID", 422) from None
        check(original == [_case_projection(problem) for problem in problems], "TRAINING_IMPORT_REPLAY_FAILED")
    with write() as db:
        obj = job(db,run_id)
        fence(obj,worker,epoch)
        state.update(stages={"training_b":"done","training_c":"running"},
                     training_candidate_hash=digest(problems),training_b_audit=audit)
        obj.state_json = dump(state)
        obj.state_revision += 1
    review,receipt = call("training_c","review",{"language":language,"problems":[{k:v for k,v in visible(p).items()
        if k not in ("starter","budget")} for p in problems]},"执行 C，独立检查每题，逐题返回 reviews。")
    rows = review.get("reviews") if isinstance(review,dict) else None
    check(isinstance(rows,list) and len(rows)==len(problems),"TRAINING_CHECK_FAILED")
    for p,spec,row in zip(problems,b["problems"],rows):
        check(isinstance(row,dict) and row.get("correct") is True and isinstance(row.get("solution"),str),
              "TRAINING_CHECK_FAILED")
        blind = prepare(language, row["solution"])
        original = prepare(language, spec["reference"])
        for case in p["checks"]:
            replay = original(case["input"],p["budget"])
            result = blind(case["input"])
            check(replay["status"]==result["status"]=="ok" and replay["steps"]==case["steps"]
                  and replay["output"]==case["output"] and same(case["output"],result["output"],p["checker"]),
                  "TRAINING_CHECK_FAILED")
    package = dict(version=VERSION if legacy else STDIO_VERSION,language=language,problems=problems,problem=b,review=review)
    publish_training(run_id,worker,epoch,state,audit,receipt,package)


def access(package,body):
    language = package.get("language", "C++17")
    if body is None:
        return dict(language=language,problems=[visible(p) for p in package["problems"]],
                    limit_unit="ms" if is_container(language) else "fuel")
    idx = body.get("index",0)
    check(type(idx) is int and 0<=idx<len(package["problems"]) and body.get("action") in ("run","submit"))
    p = package["problems"][idx]
    check(isinstance(body.get("code"),str),"TRAINING_SYNTAX")
    execute = prepare(language, body["code"])
    cases = p["checks"]
    if body["action"]=="run":
        cases = cases[:p["public"]]
        if body.get("custom"):
            data = body["custom"]
            check(isinstance(data,str) and len(data)<=8192)
            spec = package["problem"]["problems"][idx]
            validation = prepare(language, spec["validator"])(data)
            check(validation["status"]=="ok" and validation["output"]=="1","TRAINING_INVALID_INPUT")
            expected = prepare(language, spec["reference"])(data,p["budget"])
            check(expected["status"]=="ok" and expected["output"],"TRAINING_INVALID_INPUT")
            cases = [dict(input=data,output=expected["output"])]
    rows = []
    for i,c in enumerate(cases):
        result = execute(c["input"],p["budget"])
        if result["status"]=="ok" and not same(c["output"],result["output"],p["checker"]):
            result["status"]="wrong"
        if i>=p["public"]:
            result.pop("output")
            result.pop("diagnostic", None)
        else:
            result.update(input=c["input"],expected=c["output"])
        rows.append(result)
    return rows
