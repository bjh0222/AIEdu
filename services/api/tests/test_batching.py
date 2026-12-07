"""Pure batch planning tests; no provider or database calls."""
import pytest

from app.v2.batching import (
    BatchLengthFailure,
    BatchPlanningConstraints,
    BatchPlanningError,
    LengthHistory,
    plan_batches,
    replan_after_length,
)
from app.v2.coverage import (
    OUTPUT_TRUNCATED,
    BatchObservation,
    BatchSubmission,
    ContentSlot,
    assemble_accepted_batches,
    build_coverage_ledger,
)


def question_slot(
    index: int,
    *,
    unit_id: str = "unit-a",
    challenge: str = "short",
    difficulty: str = "medium",
    kind: str = "question",
) -> ContentSlot:
    item_id = f"item-{index:03d}"
    return ContentSlot(
        slot_id=f"slot-{index:03d}",
        unit_id=unit_id,
        required_kind=kind,
        required_count=1,
        expected_item_ids=(item_id,),
        contract_hash="contract-items-v1",
        question_type=challenge,
        difficulty=difficulty,
        sequence=index,
    )


def complete_submission(planned, slots, *, finish_reason: str = "stop") -> BatchSubmission:
    by_id = {slot.slot_id: slot for slot in slots}
    observations = tuple(
        BatchObservation(
            slot_id=slot_id,
            unit_id=by_id[slot_id].unit_id,
            item_ids=by_id[slot_id].expected_item_ids,
            section_ids=by_id[slot_id].expected_section_ids,
            payload={"slot_id": slot_id},
            question_type=by_id[slot_id].question_type,
            difficulty=by_id[slot_id].difficulty,
        )
        for slot_id in planned.slot_ids
    )
    unit_id = by_id[planned.slot_ids[0]].unit_id
    return BatchSubmission(
        batch_id=planned.batch_id,
        unit_id=unit_id,
        slot_ids=planned.slot_ids,
        observations=observations,
        schema_validated=True,
        identity_validated=True,
        contract_hash="contract-items-v1",
        finish_reason=finish_reason,
        request_signature=planned.request_signature,
    )


def test_10_50_90_percent_budgets_never_assemble_a_truncated_result():
    slots = [question_slot(index) for index in range(100)]
    plans = {}
    for budget in (10, 50, 90):
        plan = plan_batches(
            slots,
            constraints=BatchPlanningConstraints(
                max_slots_per_batch=100,
                max_output_tokens=budget,
                default_slot_tokens=1,
            ),
        )
        plans[budget] = plan
        assert len(plan.batches) > 1
        assert sorted(slot_id for batch in plan.batches for slot_id in batch.slot_ids) == [
            slot.slot_id for slot in slots
        ]
        assert len([slot_id for batch in plan.batches for slot_id in batch.slot_ids]) == 100

        failed = plan.batches[len(plan.batches) // 2]
        batches = [
            complete_submission(
                batch,
                slots,
                finish_reason="length" if batch.batch_id == failed.batch_id else "stop",
            )
            for batch in plan.batches
        ]
        ledger = build_coverage_ledger(slots, batches)
        assert OUTPUT_TRUNCATED in {issue.code for issue in ledger.unknown}
        result = assemble_accepted_batches(ledger, batches)
        assert result.status == "output_truncated"
        assert result.failure_code == OUTPUT_TRUNCATED
        assert result.artifact is None
        assert result.final is False

    assert len(plans[10].batches) > len(plans[50].batches)
    assert len(plans[50].batches) == len(plans[90].batches)


def test_low_output_budget_adds_batches_and_length_replan_avoids_same_request():
    slots = [question_slot(index) for index in range(100)]
    high = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=100,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
    )
    low = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=100,
            max_output_tokens=10,
            default_slot_tokens=1,
        ),
    )
    assert len(high.batches) == 1
    assert len(low.batches) == 10
    assert len(low.batches) > len(high.batches)

    failed = high.batches[0]
    failure = BatchLengthFailure(
        batch_id=failed.batch_id,
        request_signature=failed.request_signature,
        finish_reason="length",
        output_tokens=100,
    )
    replanned = replan_after_length(high, failure)
    assert len(replanned.batches) == 2
    assert failed.request_signature not in {
        batch.request_signature for batch in replanned.batches
    }
    assert sorted(slot_id for batch in replanned.batches for slot_id in batch.slot_ids) == [
        slot.slot_id for slot in slots
    ]
    assert {failed.batch_id} <= {
        source
        for batch in replanned.batches
        for source in batch.source_batch_ids
    }

    from_prior_failure = plan_batches(
        slots,
        constraints=high.constraints,
        previous_failures=(failure,),
    )
    assert len(from_prior_failure.batches) == 2
    assert failure.request_signature not in {
        batch.request_signature for batch in from_prior_failure.batches
    }


def test_replan_replaces_only_failed_batch_and_keeps_other_batch_identity():
    slots = [question_slot(index) for index in range(20)]
    plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=10,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
    )
    first, retained = plan.batches
    failure = BatchLengthFailure(first.batch_id, first.request_signature, output_tokens=100)
    replanned = replan_after_length(plan, failure)

    assert len(replanned.batches) == 3
    retained_after = next(batch for batch in replanned.batches if batch.batch_id == retained.batch_id)
    assert retained_after == retained
    assert first.request_signature not in {
        batch.request_signature for batch in replanned.batches
    }
    split_batches = [
        batch for batch in replanned.batches if first.batch_id in batch.source_batch_ids
    ]
    assert len(split_batches) == 2
    assert all(batch.slot_count == 5 for batch in split_batches)


def test_single_slot_length_failure_is_explicit_minimum_boundary_failure():
    slots = [question_slot(0)]
    plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=1,
            max_output_tokens=10,
            default_slot_tokens=1,
        ),
    )
    batch = plan.batches[0]
    failure = BatchLengthFailure(batch.batch_id, batch.request_signature, finish_reason="length")
    with pytest.raises(BatchPlanningError) as exc:
        replan_after_length(plan, failure)
    assert exc.value.code == "OUTPUT_TRUNCATED_MINIMUM_BATCH_EXHAUSTED"


def test_history_and_capacity_hint_reduce_batch_size_without_dropping_slots():
    slots = [question_slot(index) for index in range(20)]
    history = [LengthHistory(
        slot_ids=tuple(slot.slot_id for slot in slots),
        output_tokens=100,
        finish_reason="length",
        limit_tokens=100,
    )]
    history_plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=20,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
        history=history,
    )
    assert len(history_plan.batches) == 2
    assert all(batch.slot_count == 10 for batch in history_plan.batches)

    capacity_plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=20,
            max_output_tokens=100,
            default_slot_tokens=1,
            capacity_hint=5,
        ),
    )
    assert len(capacity_plan.batches) == 4
    assert sorted(slot_id for batch in capacity_plan.batches for slot_id in batch.slot_ids) == [
        slot.slot_id for slot in slots
    ]


def test_mixed_kind_type_and_difficulty_targets_are_not_collapsed():
    slots = [
        question_slot(0, challenge="short", difficulty="easy"),
        question_slot(1, challenge="short", difficulty="easy"),
        question_slot(2, challenge="proof", difficulty="hard"),
        question_slot(3, challenge="short", difficulty="medium", kind="review"),
    ]
    plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=20,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
    )
    assert len(plan.batches) == 3
    by_type = {
        (batch.required_kinds, batch.question_types, batch.difficulties): batch.slot_ids
        for batch in plan.batches
    }
    assert by_type[(("question",), ("short",), ("easy",))] == ("slot-000", "slot-001")
    assert by_type[(("question",), ("proof",), ("hard",))] == ("slot-002",)
    assert by_type[(("review",), ("short",), ("medium",))] == ("slot-003",)
    assert plan.to_dict()["preserved_slot_count"] == 4
    assert plan.to_dict()["preserved_kind_counts"] == {"question": 3, "review": 1}


def test_partial_observations_at_10_50_90_percent_remain_truncated():
    slots = [question_slot(index) for index in range(10)]
    batch = BatchSubmission(
        batch_id="batch-pressure",
        unit_id="unit-a",
        slot_ids=tuple(slot.slot_id for slot in slots),
        observations=(),
        schema_validated=True,
        identity_validated=True,
        contract_hash="contract-items-v1",
        finish_reason="length",
        request_signature="request-pressure",
    )
    for percent in (10, 50, 90):
        keep = max(1, int(len(slots) * percent / 100))
        observations = tuple(
            BatchObservation(
                slot_id=slot.slot_id,
                unit_id=slot.unit_id,
                item_ids=slot.expected_item_ids,
                payload={"slot_id": slot.slot_id, "prefix_percent": percent},
                question_type=slot.question_type,
                difficulty=slot.difficulty,
            )
            for slot in slots[:keep]
        )
        truncated = BatchSubmission(
            batch_id=batch.batch_id,
            unit_id=batch.unit_id,
            slot_ids=batch.slot_ids,
            observations=observations,
            schema_validated=True,
            identity_validated=True,
            contract_hash=batch.contract_hash,
            finish_reason="length",
            request_signature=batch.request_signature,
        )
        ledger = build_coverage_ledger(slots, [truncated])
        assert OUTPUT_TRUNCATED in {issue.code for issue in ledger.unknown}
        result = assemble_accepted_batches(ledger, [truncated])
        assert result.status == "output_truncated"
        assert result.artifact is None
        assert result.final is False
        assert len({issue.slot_id for issue in ledger.missing if issue.slot_id}) == len(slots)
