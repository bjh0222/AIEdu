#!/usr/bin/env python3
"""Stable AST inventory and gate for every invoke() call in app/v2.

Classification is evidence-based:
* explicit_output_schema: the call passes an output_schema argument;
* reviewed_json_consumer: a reviewed mapping names the actual JSON field/shape
  access or a forwarding wrapper's schema-bearing contract;
* reviewed_text_consumer: a reviewed mapping proves a plain-text consumer;
* unknown: no above evidence, or inconsistent/contractless mappings.

A provider instruction that merely says "return JSON" is recorded as supporting
evidence but never enough to classify a site as structured.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "services" / "api"
V2_ROOT = BACKEND_ROOT / "app" / "v2"
sys.path.insert(0, str(BACKEND_ROOT))

from app.v2.model_contracts import (  # noqa: E402
    EXPECTED_INVOKE_SITE_COUNT,
    FREE_TEXT_INVOKE_SITES,
    INVOKE_SITE_CONTRACTS,
    INVOKE_SITE_EVIDENCE,
    REGISTRY,
)


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _qualname(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    chain: list[str] = []
    current: ast.AST = node
    while current in parents:
        current = parents[current]
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            chain.append(current.name)
    return ".".join(reversed(chain))


def _keyword_source(text: str, node: ast.Call, name: str) -> str | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return ast.get_source_segment(text, keyword.value) or ""
    return None


def _has_output_schema(node: ast.Call) -> bool:
    for keyword in node.keywords:
        if keyword.arg != "output_schema":
            continue
        return not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
    return False


def _static_evidence(text: str, node: ast.Call) -> dict[str, Any]:
    system = _keyword_source(text, node, "system") or ""
    lowered = system.lower()
    json_instruction = any(token in lowered for token in (
        "return json", "return concise json", "json only", "return schema",
        "return exactly", "json format",
    ))
    return {
        "explicit_output_schema": _has_output_schema(node),
        "json_instruction_evidence": json_instruction,
    }


def _classify(site_key: str, node: ast.Call, text: str) -> tuple[str, str | None, dict[str, Any]]:
    evidence = _static_evidence(text, node)
    contract_id = INVOKE_SITE_CONTRACTS.get(site_key)
    reviewed = INVOKE_SITE_EVIDENCE.get(site_key)
    if reviewed:
        evidence["reviewed_consumer_evidence"] = reviewed
    if site_key in FREE_TEXT_INVOKE_SITES:
        if contract_id is not None:
            evidence["classification_conflict"] = "free_text site also has a contract mapping"
            return "unknown", None, evidence | {"classification_basis": "conflicting_mappings"}
        evidence["classification_basis"] = "reviewed_text_consumer"
        return "free_text", None, evidence
    if evidence["explicit_output_schema"]:
        if contract_id is None:
            evidence["classification_basis"] = "missing_contract_for_explicit_schema"
            return "unknown", None, evidence
        if contract_id not in REGISTRY:
            evidence["classification_basis"] = "unregistered_contract"
            return "unknown", None, evidence
        evidence["classification_basis"] = "explicit_output_schema"
        return "structured", contract_id, evidence
    if reviewed:
        if contract_id is None:
            evidence["classification_basis"] = "missing_contract_for_reviewed_json_consumer"
            return "unknown", None, evidence
        if contract_id not in REGISTRY:
            evidence["classification_basis"] = "unregistered_contract"
            return "unknown", None, evidence
        evidence["classification_basis"] = "reviewed_json_consumer"
        return "structured", contract_id, evidence
    evidence["classification_basis"] = "insufficient_static_evidence"
    return "unknown", contract_id, evidence


def inventory() -> dict[str, Any]:
    sites: list[dict[str, Any]] = []
    for path in sorted(V2_ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        counts: dict[str, int] = defaultdict(int)
        for node in sorted(
            (item for item in ast.walk(tree) if isinstance(item, ast.Call)),
            key=lambda item: (item.lineno, item.col_offset),
        ):
            if _call_name(node) != "invoke":
                continue
            qualname = _qualname(node, parents)
            ordinal_key = f"{path.relative_to(V2_ROOT).as_posix()}::{qualname}"
            counts[ordinal_key] += 1
            site_key = f"{ordinal_key}::invoke#{counts[ordinal_key]}"
            classification, contract_id, evidence = _classify(site_key, node, text)
            sites.append({
                "site_key": site_key,
                "file": path.relative_to(BACKEND_ROOT).as_posix(),
                "line": node.lineno,
                "qualname": qualname,
                "stage_expression": _keyword_source(text, node, "stage"),
                "classification": classification,
                "contract_id": contract_id,
                **evidence,
            })

    contract_sites = set(INVOKE_SITE_CONTRACTS)
    evidence_sites = set(INVOKE_SITE_EVIDENCE)
    free_text_sites = set(FREE_TEXT_INVOKE_SITES)
    mapped = contract_sites | evidence_sites | free_text_sites
    discovered = {row["site_key"] for row in sites}
    unknown = [row["site_key"] for row in sites if row["classification"] == "unknown"]
    stale = sorted(mapped - discovered)
    conflicting = sorted(
        (contract_sites & free_text_sites)
        | (contract_sites & evidence_sites & free_text_sites)
    )
    missing_contracts = sorted(
        site for site in contract_sites if INVOKE_SITE_CONTRACTS[site] not in REGISTRY
    )
    basis_counts = {
        basis: sum(row["classification_basis"] == basis for row in sites)
        for basis in (
            "explicit_output_schema",
            "reviewed_json_consumer",
            "reviewed_text_consumer",
            "insufficient_static_evidence",
            "missing_contract_for_explicit_schema",
            "missing_contract_for_reviewed_json_consumer",
            "unregistered_contract",
            "conflicting_mappings",
        )
    }
    summary = {
        "expected": EXPECTED_INVOKE_SITE_COUNT,
        "discovered": len(sites),
        "structured": sum(row["classification"] == "structured" for row in sites),
        "free_text": sum(row["classification"] == "free_text" for row in sites),
        "unknown": len(unknown),
        "classification_bases": basis_counts,
        "stale_mappings": stale,
        "conflicting_mappings": conflicting,
        "missing_contracts": missing_contracts,
        "unknown_sites": unknown,
    }
    document = {"schema_version": "aiedu.model-contract-inventory.v1", "summary": summary, "sites": sites}
    document["inventory_hash"] = "sha256:" + hashlib.sha256(
        json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return document


def validation_failures(document: dict[str, Any]) -> list[str]:
    summary = document["summary"]
    failures: list[str] = []
    if summary["discovered"] != summary["expected"]:
        failures.append(f"discovered {summary['discovered']} != expected {summary['expected']}")
    if summary["unknown"]:
        failures.append(f"{summary['unknown']} unknown call site(s)")
    if summary["stale_mappings"]:
        failures.append(f"{len(summary['stale_mappings'])} stale mapping(s)")
    if summary["conflicting_mappings"]:
        failures.append(f"{len(summary['conflicting_mappings'])} conflicting mapping(s)")
    if summary["missing_contracts"]:
        failures.append(f"{len(summary['missing_contracts'])} unregistered contract mapping(s)")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail when any call site is unknown or mapping validation fails")
    parser.add_argument("--json", action="store_true", help="emit the complete stable inventory")
    parser.add_argument("--output", type=Path, help="write the inventory to a file")
    args = parser.parse_args()

    document = inventory()
    rendered = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    if args.json:
        print(rendered)
    else:
        print(json.dumps(document["summary"], ensure_ascii=False, sort_keys=True))

    failures = validation_failures(document)
    # Both the default and explicit --check act as a gate. --json without
    # --check remains inspectable but still returns nonzero for invalid data.
    for failure in failures:
        print(f"check_model_contracts: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
