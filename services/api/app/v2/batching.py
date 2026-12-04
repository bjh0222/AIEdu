"""Deterministic, lossless batching for sections, questions and reviews.

The planner allocates bounded requests; it never dispatches them. A length
failure is handled by replan_after_length(), which removes only the failed
batch and replaces it with smaller batches. Request signatures make a resend
of the exact failed request fail closed.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

from .coverage import ContentSlot, stable_digest

PLAN_SCHEMA = "aiedu.content-batch-plan.v1"


class BatchPlanningError(ValueError):
    """Typed, fail-closed planning failure."""

    def __init__(self, code: str, *, status: int = 422, **details: Any) -> None:
        self.code = code
        self.status = status
        self.details = details
        super().__init__(code)


def _text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BatchPlanningError("BATCH_TEXT_REQUIRED", field=field_name)
    return value


@dataclass(frozen=True)
class BatchPlanningConstraints:
    max_slots_per_batch: int = 20
    max_output_tokens: int = 16_384
    default_slot_tokens: int = 512
    capacity_hint: int | None = None

    def __post_init__(self) -> None:
        for name in ("max_slots_per_batch", "max_output_tokens", "default_slot_tokens"):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 1:
                raise BatchPlanningError("BATCH_CONSTRAINT_INVALID", field=name)
        if self.capacity_hint is not None and (
            not isinstance(self.capacity_hint, int) or self.capacity_hint < 1
        ):
            raise BatchPlanningError("BATCH_CAPACITY_HINT_INVALID")

    @property
    def effective_output_tokens(self) -> int:
        return min(self.max_output_tokens, self.capacity_hint or self.max_output_tokens)

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_slots_per_batch": self.max_slots_per_batch,
            "max_output_tokens": self.max_output_tokens,
            "default_slot_tokens": self.default_slot_tokens,
            "capacity_hint": self.capacity_hint,
            "effective_output_tokens": self.effective_output_tokens,
        }


@dataclass(frozen=True)
class LengthHistory:
    """Historical output cost for a previous logical batch."""

    slot_ids: tuple[str, ...]
    output_tokens: int
    finish_reason: str = "stop"
    limit_tokens: int | None = None
    request_signature: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.slot_ids, str):
            raise BatchPlanningError("LENGTH_HISTORY_SLOT_IDS_INVALID")
        slot_ids = tuple(self.slot_ids)
        if not slot_ids:
            raise BatchPlanningError("LENGTH_HISTORY_SLOT_IDS_EMPTY")
        for slot_id in slot_ids:
            _text(slot_id, "slot_ids")
        if not isinstance(self.output_tokens, int) or self.output_tokens < 0:
            raise BatchPlanningError("LENGTH_HISTORY_OUTPUT_INVALID")
        if not isinstance(self.finish_reason, str) or not self.finish_reason.strip():
            raise BatchPlanningError("LENGTH_HISTORY_FINISH_REASON_INVALID")
        if self.limit_tokens is not None and (
            not isinstance(self.limit_tokens, int) or self.limit_tokens < 1
        ):
            raise BatchPlanningError("LENGTH_HISTORY_LIMIT_INVALID")
        if not isinstance(self.request_signature, str):
            raise BatchPlanningError("LENGTH_HISTORY_SIGNATURE_INVALID")
        object.__setattr__(self, "slot_ids", slot_ids)

    @property
    def per_slot_tokens(self) -> int:
        return max(1, math.ceil(self.output_tokens / max(1, len(set(self.slot_ids)))))

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (self.slot_ids, self.output_tokens, self.finish_reason, self.limit_tokens or 0, self.request_signature)

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_ids": list(self.slot_ids),
            "output_tokens": self.output_tokens,
            "finish_reason": self.finish_reason,
            "limit_tokens": self.limit_tokens,
            "request_signature": self.request_signature,
        }


@dataclass(frozen=True)
class BatchLengthFailure:
    """An explicit length receipt; dispatch receipts stay caller-owned."""

    batch_id: str
    request_signature: str
    finish_reason: str = "length"
    output_tokens: int | None = None

    def __post_init__(self) -> None:
        _text(self.batch_id, "batch_id")
        _text(self.request_signature, "request_signature")
        _text(self.finish_reason, "finish_reason")
        object.__setattr__(self, "finish_reason", self.finish_reason.strip().lower())
        if self.output_tokens is not None and (
            not isinstance(self.output_tokens, int) or self.output_tokens < 0
        ):
            raise BatchPlanningError("LENGTH_FAILURE_OUTPUT_INVALID")

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (self.batch_id, self.request_signature, self.finish_reason, self.output_tokens or 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "request_signature": self.request_signature,
            "finish_reason": self.finish_reason,
            "output_tokens": self.output_tokens,
        }


@dataclass(frozen=True)
class PlannedBatch:
    batch_id: str
    slot_ids: tuple[str, ...]
    unit_id: str
    required_kinds: tuple[str, ...]
    question_types: tuple[str, ...]
    difficulties: tuple[str, ...]
    kind_counts: tuple[tuple[str, int], ...]
    estimated_output_tokens: int
    output_token_budget: int
    request_signature: str
    first_slot_sequence: int
    source_batch_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.batch_id, "batch_id")
        _text(self.unit_id, "unit_id")
        _text(self.request_signature, "request_signature")
        if not self.slot_ids:
            raise BatchPlanningError("PLANNED_BATCH_EMPTY", batch_id=self.batch_id)
        if self.estimated_output_tokens < 1 or self.output_token_budget < 1:
            raise BatchPlanningError("PLANNED_BATCH_BUDGET_INVALID", batch_id=self.batch_id)
        if self.estimated_output_tokens > self.output_token_budget:
            raise BatchPlanningError(
                "PLANNED_BATCH_OVER_BUDGET",
                batch_id=self.batch_id,
                estimated=self.estimated_output_tokens,
                budget=self.output_token_budget,
            )
        object.__setattr__(self, "slot_ids", tuple(self.slot_ids))
        object.__setattr__(self, "required_kinds", tuple(self.required_kinds))
        object.__setattr__(self, "question_types", tuple(self.question_types))
        object.__setattr__(self, "difficulties", tuple(self.difficulties))
        object.__setattr__(self, "kind_counts", tuple(self.kind_counts))
        object.__setattr__(self, "source_batch_ids", tuple(self.source_batch_ids))

    @property
    def slot_count(self) -> int:
        return len(self.slot_ids)

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (self.first_slot_sequence, self.unit_id, self.batch_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "slot_ids": list(self.slot_ids),
            "slot_count": self.slot_count,
            "unit_id": self.unit_id,
            "required_kinds": list(self.required_kinds),
            "question_types": list(self.question_types),
            "difficulties": list(self.difficulties),
            "kind_counts": {key: value for key, value in self.kind_counts},
            "estimated_output_tokens": self.estimated_output_tokens,
            "output_token_budget": self.output_token_budget,
            "request_signature": self.request_signature,
            "first_slot_sequence": self.first_slot_sequence,
            "source_batch_ids": list(self.source_batch_ids),
        }


@dataclass(frozen=True)
class BatchPlan:
    requested: tuple[ContentSlot, ...]
    constraints: BatchPlanningConstraints
    batches: tuple[PlannedBatch, ...]
    history: tuple[LengthHistory, ...]
    previous_failures: tuple[BatchLengthFailure, ...]
    plan_hash: str
    schema_version: str = PLAN_SCHEMA

    def __post_init__(self) -> None:
        requested = tuple(sorted(self.requested, key=lambda slot: slot.sort_key))
        batches = tuple(sorted(self.batches, key=lambda batch: batch.sort_key))
        history = tuple(sorted(set(self.history), key=lambda item: item.sort_key))
        failures = tuple(sorted(set(self.previous_failures), key=lambda item: item.sort_key))
        if len({slot.slot_id for slot in requested}) != len(requested):
            raise BatchPlanningError("BATCH_REQUESTED_SLOT_DUPLICATE")
        planned_slot_ids = [slot_id for batch in batches for slot_id in batch.slot_ids]
        requested_slot_ids = [slot.slot_id for slot in requested]
        if sorted(planned_slot_ids) != sorted(requested_slot_ids):
            raise BatchPlanningError(
                "BATCH_COVERAGE_INVALID",
                requested=len(requested_slot_ids),
                planned=len(planned_slot_ids),
            )
        object.__setattr__(self, "requested", requested)
        object.__setattr__(self, "batches", batches)
        object.__setattr__(self, "history", history)
        object.__setattr__(self, "previous_failures", failures)

    @property
    def requested_slot_ids(self) -> tuple[str, ...]:
        return tuple(slot.slot_id for slot in self.requested)

    @property
    def failed_request_signatures(self) -> tuple[str, ...]:
        return tuple(sorted({failure.request_signature for failure in self.previous_failures}))

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        kind_counts: dict[str, int] = {}
        question_type_counts: dict[str, int] = {}
        difficulty_counts: dict[str, int] = {}
        for slot in self.requested:
            kind_counts[slot.required_kind] = kind_counts.get(slot.required_kind, 0) + 1
            if slot.question_type:
                question_type_counts[slot.question_type] = question_type_counts.get(slot.question_type, 0) + 1
            if slot.difficulty:
                difficulty_counts[slot.difficulty] = difficulty_counts.get(slot.difficulty, 0) + 1
        result = {
            "schema_version": self.schema_version,
            "requested": [slot.to_dict() for slot in self.requested],
            "constraints": self.constraints.to_dict(),
            "batches": [batch.to_dict() for batch in self.batches],
            "history": [item.to_dict() for item in self.history],
            "previous_failures": [failure.to_dict() for failure in self.previous_failures],
            "preserved_slot_count": len(self.requested),
            "preserved_kind_counts": dict(sorted(kind_counts.items())),
            "preserved_question_type_counts": dict(sorted(question_type_counts.items())),
            "preserved_difficulty_counts": dict(sorted(difficulty_counts.items())),
            "batch_count": len(self.batches),
        }
        if include_hash:
            result["plan_hash"] = self.plan_hash
        return result


def _plan_hash(plan: BatchPlan) -> str:
    return stable_digest(plan.to_dict(include_hash=False))


def _normalize_slots(slots: Sequence[ContentSlot]) -> tuple[ContentSlot, ...]:
    values = tuple(slots)
    if not values:
        raise BatchPlanningError("BATCH_SLOTS_EMPTY")
    for slot in values:
        if not isinstance(slot, ContentSlot):
            raise BatchPlanningError("BATCH_SLOT_INPUT_INVALID")
    ids = [slot.slot_id for slot in values]
    if len(ids) != len(set(ids)):
        raise BatchPlanningError("BATCH_SLOT_ID_DUPLICATE")
    return tuple(sorted(values, key=lambda slot: slot.sort_key))


def _slot_costs(
    slots: Sequence[ContentSlot],
    constraints: BatchPlanningConstraints,
    slot_token_hints: Mapping[str, int] | None,
    history: Sequence[LengthHistory],
) -> dict[str, int]:
    costs: dict[str, int] = {}
    for slot in slots:
        cost = slot.output_tokens_hint or constraints.default_slot_tokens
        costs[slot.slot_id] = cost

    if slot_token_hints is not None:
        unknown = sorted(set(slot_token_hints) - set(costs))
        if unknown:
            raise BatchPlanningError("SLOT_TOKEN_HINT_UNKNOWN", slot_ids=unknown)
        for slot_id, value in slot_token_hints.items():
            if not isinstance(value, int) or value < 1:
                raise BatchPlanningError("SLOT_TOKEN_HINT_INVALID", slot_id=slot_id)
            costs[slot_id] = max(costs[slot_id], value)

    known = set(costs)
    for sample in history:
        relevant = tuple(slot_id for slot_id in sample.slot_ids if slot_id in known)
        if not relevant:
            continue
        per_slot = max(1, math.ceil(sample.output_tokens / max(1, len(set(relevant)))))
        if sample.finish_reason == "length":
            per_slot = max(per_slot * 2, 1)
        for slot_id in relevant:
            costs[slot_id] = max(costs[slot_id], per_slot)

    over_budget = sorted(
        slot_id for slot_id, cost in costs.items() if cost > constraints.effective_output_tokens
    )
    if over_budget:
        raise BatchPlanningError(
            "OUTPUT_CAPACITY_MINIMUM_EXHAUSTED",
            slot_ids=over_budget,
            required_tokens=max(costs[slot_id] for slot_id in over_budget),
            output_token_budget=constraints.effective_output_tokens,
        )
    return costs


def _make_batch(
    slots: Sequence[ContentSlot],
    costs: Mapping[str, int],
    *,
    output_token_budget: int,
    source_batch_ids: tuple[str, ...] = (),
) -> PlannedBatch:
    ordered = tuple(sorted(slots, key=lambda slot: slot.sort_key))
    unit_ids = {slot.unit_id for slot in ordered}
    if len(unit_ids) != 1:
        raise BatchPlanningError("BATCH_MIXES_UNITS", unit_ids=sorted(unit_ids))
    required_kinds = tuple(sorted({slot.required_kind for slot in ordered}))
    question_types = tuple(sorted({slot.question_type for slot in ordered if slot.question_type}))
    difficulties = tuple(sorted({slot.difficulty for slot in ordered if slot.difficulty}))
    kind_counts: dict[str, int] = {}
    for slot in ordered:
        kind_counts[slot.required_kind] = kind_counts.get(slot.required_kind, 0) + 1
    identity = {
        "unit_id": ordered[0].unit_id,
        "slot_ids": [slot.slot_id for slot in ordered],
        "required_kinds": list(required_kinds),
        "question_types": list(question_types),
        "difficulties": list(difficulties),
    }
    batch_id = "batch-" + stable_digest(identity)[:20]
    output_token_budget = int(output_token_budget)
    request_signature = stable_digest({
        "schema": PLAN_SCHEMA,
        "batch_id": batch_id,
        "identity": identity,
        "output_token_budget": output_token_budget,
    })
    return PlannedBatch(
        batch_id=batch_id,
        slot_ids=tuple(slot.slot_id for slot in ordered),
        unit_id=ordered[0].unit_id,
        required_kinds=required_kinds,
        question_types=question_types,
        difficulties=difficulties,
        kind_counts=tuple(sorted(kind_counts.items())),
        estimated_output_tokens=sum(costs[slot.slot_id] for slot in ordered),
        output_token_budget=output_token_budget,
        request_signature=request_signature,
        first_slot_sequence=min(slot.sequence for slot in ordered),
        source_batch_ids=source_batch_ids,
    )


def _pack_batches(
    slots: Sequence[ContentSlot],
    costs: Mapping[str, int],
    constraints: BatchPlanningConstraints,
    *,
    max_slots_override: int | None = None,
    source_batch_ids: tuple[str, ...] = (),
) -> tuple[PlannedBatch, ...]:
    ordered = tuple(sorted(slots, key=lambda slot: slot.sort_key))
    max_slots = min(constraints.max_slots_per_batch, max_slots_override or constraints.max_slots_per_batch)
    groups: dict[tuple[str, str, str, str], list[ContentSlot]] = {}
    group_order: list[tuple[str, str, str, str]] = []
    for slot in ordered:
        key = (slot.unit_id, slot.required_kind, slot.question_type or "", slot.difficulty or "")
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(slot)

    batches: list[PlannedBatch] = []
    for key in group_order:
        current: list[ContentSlot] = []
        current_cost = 0
        for slot in groups[key]:
            cost = costs[slot.slot_id]
            would_overflow = current and (
                len(current) >= max_slots or current_cost + cost > constraints.effective_output_tokens
            )
            if would_overflow:
                batches.append(_make_batch(
                    current,
                    costs,
                    output_token_budget=constraints.effective_output_tokens,
                    source_batch_ids=source_batch_ids,
                ))
                current = []
                current_cost = 0
            current.append(slot)
            current_cost += cost
        if current:
            batches.append(_make_batch(
                current,
                costs,
                output_token_budget=constraints.effective_output_tokens,
                source_batch_ids=source_batch_ids,
            ))
    return tuple(sorted(batches, key=lambda batch: batch.sort_key))


def _refine_failed_signatures(
    batches: Sequence[PlannedBatch],
    failed_signatures: set[str],
    costs: Mapping[str, int],
    constraints: BatchPlanningConstraints,
    slots_by_id: Mapping[str, ContentSlot],
) -> tuple[PlannedBatch, ...]:
    result: list[PlannedBatch] = []
    pending = list(batches)
    while pending:
        batch = pending.pop(0)
        if batch.request_signature not in failed_signatures:
            result.append(batch)
            continue
        if len(batch.slot_ids) <= 1:
            raise BatchPlanningError(
                "OUTPUT_TRUNCATED_MINIMUM_BATCH_EXHAUSTED",
                batch_id=batch.batch_id,
                request_signature=batch.request_signature,
                slot_ids=list(batch.slot_ids),
            )
        split_slots = [slots_by_id[slot_id] for slot_id in batch.slot_ids]
        source_ids = tuple((*batch.source_batch_ids, batch.batch_id))
        refined = _pack_batches(
            split_slots,
            costs,
            constraints,
            max_slots_override=max(1, len(split_slots) // 2),
            source_batch_ids=source_ids,
        )
        if len(refined) < 2:
            raise BatchPlanningError(
                "OUTPUT_TRUNCATED_REPLAN_NOT_SMALLER",
                batch_id=batch.batch_id,
            )
        pending[0:0] = list(refined)
    return tuple(sorted(result, key=lambda batch: batch.sort_key))


def plan_batches(
    slots: Sequence[ContentSlot],
    *,
    constraints: BatchPlanningConstraints | None = None,
    slot_token_hints: Mapping[str, int] | None = None,
    history: Sequence[LengthHistory] = (),
    previous_failures: Sequence[BatchLengthFailure] = (),
) -> BatchPlan:
    """Plan lossless bounded batches without dispatching any request."""

    requested = _normalize_slots(slots)
    constraints = constraints or BatchPlanningConstraints()
    normalized_history = tuple(sorted(set(history), key=lambda item: item.sort_key))
    failures = tuple(sorted(set(previous_failures), key=lambda item: item.sort_key))
    costs = _slot_costs(requested, constraints, slot_token_hints, normalized_history)
    planned = _pack_batches(requested, costs, constraints)
    failed_signatures = {failure.request_signature for failure in failures}
    slots_by_id = {slot.slot_id: slot for slot in requested}
    planned = _refine_failed_signatures(planned, failed_signatures, costs, constraints, slots_by_id)
    if any(batch.request_signature in failed_signatures for batch in planned):
        raise BatchPlanningError("OUTPUT_REQUEST_REPEATS_FAILED_SIGNATURE")
    plan = BatchPlan(
        requested=requested,
        constraints=constraints,
        batches=planned,
        history=normalized_history,
        previous_failures=failures,
        plan_hash="",
    )
    return BatchPlan(
        requested=plan.requested,
        constraints=plan.constraints,
        batches=plan.batches,
        history=plan.history,
        previous_failures=plan.previous_failures,
        plan_hash=_plan_hash(plan),
        schema_version=plan.schema_version,
    )


def replan_after_length(
    plan: BatchPlan,
    failure: BatchLengthFailure,
    *,
    slot_token_hints: Mapping[str, int] | None = None,
    history: Sequence[LengthHistory] = (),
) -> BatchPlan:
    """Replace only one truncated batch with smaller batches.

    Other planned batches remain byte-for-byte equivalent as planning objects;
    no accepted/pending batch is silently regenerated. If the failed batch has
    one slot, the minimum boundary is exhausted and the call fails explicitly.
    """

    if not isinstance(plan, BatchPlan):
        raise BatchPlanningError("BATCH_PLAN_INPUT_INVALID")
    if not isinstance(failure, BatchLengthFailure):
        raise BatchPlanningError("LENGTH_FAILURE_INPUT_INVALID")
    if failure.finish_reason != "length":
        raise BatchPlanningError(
            "OUTPUT_TRUNCATED_INVALID_FAILURE",
            finish_reason=failure.finish_reason,
        )
    failed_batch = next((batch for batch in plan.batches if batch.batch_id == failure.batch_id), None)
    if failed_batch is None:
        raise BatchPlanningError("LENGTH_FAILURE_BATCH_NOT_FOUND", batch_id=failure.batch_id)
    if failed_batch.request_signature != failure.request_signature:
        raise BatchPlanningError(
            "LENGTH_FAILURE_IDENTITY_MISMATCH",
            batch_id=failure.batch_id,
            expected=failed_batch.request_signature,
            received=failure.request_signature,
        )
    if len(failed_batch.slot_ids) <= 1:
        raise BatchPlanningError(
            "OUTPUT_TRUNCATED_MINIMUM_BATCH_EXHAUSTED",
            batch_id=failed_batch.batch_id,
            request_signature=failed_batch.request_signature,
            slot_ids=list(failed_batch.slot_ids),
        )

    combined_history = tuple(sorted(set((*plan.history, *history)), key=lambda item: item.sort_key))
    costs = _slot_costs(plan.requested, plan.constraints, slot_token_hints, combined_history)
    slots_by_id = {slot.slot_id: slot for slot in plan.requested}
    failed_slots = [slots_by_id[slot_id] for slot_id in failed_batch.slot_ids]
    split_batches = _pack_batches(
        failed_slots,
        costs,
        plan.constraints,
        max_slots_override=max(1, len(failed_slots) // 2),
        source_batch_ids=(failed_batch.batch_id,),
    )
    if len(split_batches) < 2:
        raise BatchPlanningError(
            "OUTPUT_TRUNCATED_REPLAN_NOT_SMALLER",
            batch_id=failed_batch.batch_id,
        )

    retained = [batch for batch in plan.batches if batch.batch_id != failed_batch.batch_id]
    failures = tuple(sorted(set((*plan.previous_failures, failure)), key=lambda item: item.sort_key))
    failed_signatures = {item.request_signature for item in failures}
    refined = _refine_failed_signatures(
        (*retained, *split_batches),
        failed_signatures,
        costs,
        plan.constraints,
        slots_by_id,
    )
    if any(batch.request_signature in failed_signatures for batch in refined):
        raise BatchPlanningError("OUTPUT_REQUEST_REPEATS_FAILED_SIGNATURE")
    next_plan = BatchPlan(
        requested=plan.requested,
        constraints=plan.constraints,
        batches=refined,
        history=combined_history,
        previous_failures=failures,
        plan_hash="",
    )
    return BatchPlan(
        requested=next_plan.requested,
        constraints=next_plan.constraints,
        batches=next_plan.batches,
        history=next_plan.history,
        previous_failures=next_plan.previous_failures,
        plan_hash=_plan_hash(next_plan),
        schema_version=next_plan.schema_version,
    )
