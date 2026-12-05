#!/usr/bin/env python3
"""Run one real-service structural-output canary without automatic retries.

The task is synthetic and non-private. This script creates one task through the
real v2 API, waits for its terminal state, then reads the isolated SQLite audit
database in read-only mode. It records only hashes, lengths, stage metadata,
usage and structural findings; it does not copy prompts, answers or credentials.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


A_ONLY_KEYS = {
    "import_understanding",
    "research_rubrics",
    "material_analysis",
    "material_mapping",
    "selected_materials",
    "material_chunks",
    "material_chunk_ids",
    "material_ids",
    "source_id",
    "source_ids",
    "chunk_id",
    "chunk_ids",
    "correction_audit",
    "contract_correction",
    "intent_call",
    "planning_normalizations",
    "planning_warnings",
    "worker_error_diagnostics",
}
TERMINAL_STATES = {"completed", "failed", "interrupted", "paused", "awaiting_input"}


def load_json(value: Any, default: Any) -> Any:
    if not isinstance(value, str) or not value.strip():
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def recursive_keys(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            found.append(child_path)
            found.extend(recursive_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(recursive_keys(child, f"{path}[{index}]"))
    return found


def recursive_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from recursive_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from recursive_dicts(child)


def redact_snapshot(snapshot: dict) -> dict:
    quality = snapshot.get("quality") or {}
    return {
        "task_id": snapshot.get("task_id"),
        "run_id": snapshot.get("run_id"),
        "state": snapshot.get("state"),
        "stop_reason": snapshot.get("stop_reason"),
        "demo": snapshot.get("demo"),
        "stages": snapshot.get("stages"),
        "delivery_state": snapshot.get("delivery_state"),
        "quality": {
            "tqi_verdict": quality.get("tqi_verdict"),
            "quality_status": quality.get("quality_status"),
            "calibration_status": quality.get("calibration_status"),
            "check_coverage": quality.get("check_coverage"),
            "blocking_reasons": quality.get("blocking_reasons"),
        },
        "calls": [
            {
                key: call.get(key)
                for key in (
                    "call_id", "stage", "role", "unit_id", "status", "outcome",
                    "model", "model_family", "profile_id", "request_hash",
                    "provider_request_id", "failure_code", "usage", "price",
                    "elapsed_seconds", "attempt", "retry_source",
                )
            }
            for call in snapshot.get("calls", [])
        ],
        "run_metrics": snapshot.get("run_metrics"),
    }


def audit_database(path: Path, run_id: str) -> dict:
    uri = f"file:{(path.resolve()).as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM generation_call_dispatches WHERE run_id = ? ORDER BY started_at, call_id",
            (run_id,),
        ).fetchall()
        version_rows = db.execute(
            "SELECT quality_report FROM tutorial_versions WHERE run_id = ? ORDER BY version",
            (run_id,),
        ).fetchall()

    calls = []
    b_only_hits: list[dict] = []
    schema_violations: list[dict] = []
    for row in rows:
        manifest = load_json(row["manifest_json"], {})
        request = load_json(row["request_json"], {})
        receipt = load_json(row["receipt_json"], {})
        usage = load_json(row["usage_json"], None)
        messages = request.get("messages") if isinstance(request.get("messages"), list) else []
        system = messages[0].get("content", "") if len(messages) > 0 and isinstance(messages[0], dict) else ""
        user = messages[1].get("content", "") if len(messages) > 1 and isinstance(messages[1], dict) else ""
        user_data = load_json(user, None)
        contract = request.get("contract") if isinstance(request.get("contract"), dict) else None
        projection = (contract or {}).get("projection") if isinstance(contract, dict) else None
        stage = manifest.get("stage")
        keys = recursive_keys(user_data) if user_data is not None else []
        terminal_keys = sorted({key.rsplit(".", 1)[-1].split("[", 1)[0] for key in keys})
        hits = sorted(set(terminal_keys) & A_ONLY_KEYS)
        if stage == "generating" and hits:
            b_only_hits.append({"call_id": row["call_id"], "keys": hits})
        if contract:
            occurrences = (projection or {}).get("system_schema_occurrences")
            user_schema_keys = (projection or {}).get("user_schema_keys") or []
            if occurrences is not None and occurrences > 1 or user_schema_keys:
                schema_violations.append({
                    "call_id": row["call_id"],
                    "stage": stage,
                    "system_schema_occurrences": occurrences,
                    "user_schema_keys": user_schema_keys,
                })
        calls.append({
            "call_id": row["call_id"],
            "stage": stage,
            "unit_id": row["unit_id"],
            "status": row["status"],
            "outcome": row["outcome"],
            "request_hash": row["request_hash"],
            "provider": row["provider"],
            "model": row["model"],
            "model_family": row["model_family"],
            "contract": contract,
            "system_chars": len(system),
            "user_chars": len(user),
            "user_schema_keys": (projection or {}).get("user_schema_keys"),
            "system_schema_occurrences": (projection or {}).get("system_schema_occurrences"),
            "user_payload_keys": terminal_keys,
            "failure_code": receipt.get("failure_code"),
            "failure_diagnostics": receipt.get("failure_diagnostics"),
            "usage": usage,
        })

    quality_reports = []
    strict_traces = []
    for version in version_rows:
        quality = load_json(version["quality_report"], {})
        quality_reports.append(quality)
        for value in recursive_dicts(quality):
            if "identity_mode" in value or "stage_result" in value:
                strict_traces.append({
                    "identity_mode": value.get("identity_mode"),
                    "stage_result": value.get("stage_result"),
                    "call_id": value.get("call_id"),
                    "item_ids": value.get("item_ids"),
                })
    return {
        "calls": calls,
        "stage_counts": dict(sorted(Counter(call["stage"] for call in calls).items())),
        "contract_call_count": sum(1 for call in calls if call["contract"]),
        "b_only_key_hits": b_only_hits,
        "schema_projection_violations": schema_violations,
        "strict_identity_traces": strict_traces,
        "quality_reports": quality_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--poll-seconds", type=int, default=5)
    parser.add_argument("--idempotency-prefix", default="structural-canary-" + uuid4().hex[:10])
    parser.add_argument("--run-id")
    parser.add_argument("--task-id")
    parser.add_argument("--direct-bc", action="store_true")
    parser.add_argument("--scenario", choices=("exercise", "tutorial"), default="exercise")
    args = parser.parse_args()

    origin = "http://127.0.0.1:3001"
    headers = {"Origin": origin}
    snapshots = []
    task_id = args.task_id
    run_id = args.run_id
    snapshot_transport_errors = []
    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30, follow_redirects=False) as client:
        response = client.post("/api/v2/session", headers=headers)
        response.raise_for_status()
        csrf = response.json()["csrf_token"]
        headers.update({"X-CSRF-Token": csrf})
        if run_id is None:
            tutorial = args.scenario == "tutorial" and not args.direct_bc
            payload = {
                "title": "结构输出教程正文块合成任务" if tutorial else "结构输出抗干扰合成任务",
                "raw_input": (
                    "生成一个短教程：只生成1个单元，包含核心概念、方法示例和章末小结。"
                    "内容应自包含、准确、便于初学者理解；不要研究，不要引用任何外部资料。"
                    if tutorial else
                    "生成一个短练习：只生成1个单元、2道一元一次方程解答题。"
                    "每题必须包含题干、最终答案和简要推理；不要研究，不要引用任何外部资料。"
                ),
                "domain_key": "math_logic" if not tutorial else "general",
                "generation_scope": "focused",
                "requested_artifacts": ["tutorial"] if tutorial else ["exercise"],
                "spec_bindings": ([{"scene": "knowledge_tutorial", "artifact_role": "tutorial"}]
                                  if tutorial else [{"scene": "exercise", "artifact_role": "exercise"}]),
                "hard_constraints": (
                    ["只生成1个教程单元", "必须覆盖核心概念、方法示例和章末小结", "不得引用或索取参考资料"]
                    if tutorial else
                    ["只生成2道题", "题干、最终答案和推理必须同题配对", "不得引用或索取参考资料"]
                ),
                "research_request": {"enabled": False, "requirements": []},
                "execution_policy": {
                    "generation_concurrency": 1,
                    "network_tool_rounds": 0,
                    "criterion_assessment": False,
                    "quality_loop": False,
                    "task_adaptive_format": False,
                    "structured_arrangement": False,
                    "quality_profile": "correctness_only.v1",
                },
                "mode": "configured",
            }
            if not args.direct_bc:
                payload["requested_artifacts"] = ["tutorial"] if tutorial else ["exercise", "answer"]
                payload["execution_policy"].update({
                    "task_adaptive_format": True,
                    "quality_layers": {
                        "correctness": True,
                        "completeness": False,
                        "quality_specific": False,
                    },
                })
                payload["execution_policy"].pop("quality_profile", None)
            else:
                # This path is admitted only when the isolated service also sets
                # AIEDU_ENABLE_CANARY_DIRECT_BC=1. It starts from deterministic
                # exercise units so B and C can be observed without an A call.
                payload["requested_artifacts"] = ["exercise", "answer"]
                payload["spec_bindings"] = [{"scene": "exercise", "artifact_role": "exercise"}]
                payload["execution_policy"]["canary_direct_bc"] = True
            response = client.post(
                "/api/v2/task-starts",
                headers={**headers, "Idempotency-Key": args.idempotency_prefix + ":start"},
                json=payload,
            )
            if response.status_code >= 300:
                report = {
                    "status": "start_failed",
                    "http_status": response.status_code,
                    "response": response.json() if response.headers.get("content-type", "").startswith("application/json") else response.text[:2000],
                    "new_provider_dispatch": False,
                }
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1
            started = response.json()
            task_id = started.get("task_id")
            run_id = started.get("run_id") or run_id
        if not run_id:
            raise SystemExit("start response did not contain run_id")

        deadline = time.monotonic() + max(10, args.timeout_seconds)
        while True:
            try:
                response = client.get(
                    f"/api/v2/tasks/{task_id}/snapshot",
                    params={"run_id": run_id},
                    headers=headers,
                )
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError) as exc:
                snapshot_transport_errors.append({
                    "at": time.time(),
                    "error": exc.__class__.__name__,
                    "provider_request_dispatched": False,
                })
                if time.monotonic() >= deadline:
                    report = {
                        "status": "snapshot_transport_failed",
                        "task_id": task_id,
                        "run_id": run_id,
                        "snapshot_transport_errors": snapshot_transport_errors,
                        "new_provider_dispatch": False,
                    }
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                    print(json.dumps(report, ensure_ascii=False, indent=2))
                    return 2
                time.sleep(max(1, args.poll_seconds))
                continue
            if response.status_code >= 300:
                report = {
                    "status": "snapshot_failed",
                    "http_status": response.status_code,
                    "response": response.json() if response.headers.get("content-type", "").startswith("application/json") else response.text[:2000],
                    "task_id": task_id,
                    "run_id": run_id,
                    "new_provider_dispatch": False,
                }
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 1
            snapshot = response.json()
            snapshots.append({"at": time.time(), "state": snapshot.get("state"), "stages": snapshot.get("stages")})
            if snapshot.get("state") in TERMINAL_STATES:
                break
            if time.monotonic() >= deadline:
                report = {
                    "status": "timeout",
                    "task_id": task_id,
                    "run_id": run_id,
                    "last_state": snapshot.get("state"),
                    "last_stages": snapshot.get("stages"),
                    "new_provider_dispatch": False,
                }
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 2
            time.sleep(max(1, args.poll_seconds))

    audit = audit_database(args.database, run_id)
    strict_accepted = [
        trace for trace in audit["strict_identity_traces"]
        if (trace.get("stage_result") or {}).get("state") == "accepted"
    ]
    contract_stages = {call["stage"] for call in audit["calls"] if call["contract"]}
    token_total = sum(
        int((call.get("usage") or {}).get("total_tokens") or 0)
        for call in audit["calls"]
    )
    violations = []
    if snapshot.get("state") != "completed":
        violations.append("RUN_NOT_COMPLETED")
    if audit["b_only_key_hits"]:
        violations.append("B_A_ONLY_LEAK")
    if audit["schema_projection_violations"]:
        violations.append("CONTRACT_SCHEMA_PROJECTION_VIOLATION")
    if "generating" not in contract_stages and "generating_content_block" not in contract_stages:
        violations.append("B_CONTRACT_NOT_OBSERVED")
    if not args.direct_bc and not {"task_intent", "teaching_arrangement"}.issubset(contract_stages):
        violations.append("A_SPLIT_NOT_OBSERVED")
    if args.scenario == "tutorial" and not args.direct_bc and "generating_content_block" not in contract_stages:
        violations.append("CONTENT_BLOCK_NOT_OBSERVED")
    if args.scenario == "exercise" and "item_correctness" not in contract_stages:
        violations.append("C_CONTRACT_NOT_OBSERVED")
    if args.scenario == "exercise" and not strict_accepted:
        violations.append("C_STRICT_IDENTITY_ACCEPTED_NOT_OBSERVED")
    report = {
        "status": "pass" if not violations else "fail",
        "violations": violations,
        "task_id": task_id,
        "run_id": run_id,
        "snapshots": snapshots,
        "final_snapshot": redact_snapshot(snapshot),
        "audit": {
            key: audit[key]
            for key in (
                "calls", "stage_counts", "contract_call_count", "b_only_key_hits",
                "schema_projection_violations", "strict_identity_traces",
            )
        },
        "contract_stages": sorted(stage for stage in contract_stages if stage),
        "strict_identity_accepted_count": len(strict_accepted),
        "call_count": len(audit["calls"]),
        "total_tokens": token_total,
        "estimated_cost": "unavailable_without_saved_price_snapshot"
        if not any((call.get("price") or {}) for call in audit["calls"])
        else "see_call_price_snapshots",
        "new_provider_dispatches": len(audit["calls"]),
        "automatic_retries": 0,
        "snapshot_transport_errors": snapshot_transport_errors,
        "scope": "synthetic_non_private_short_e2e_only",
        "direct_bc": args.direct_bc,
        "scenario": args.scenario,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
