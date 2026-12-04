"""Coverage ledger and assembler tests; all providers are synthetic."""
from dataclasses import replace

import pytest

from app.v2.batching import BatchPlanningConstraints, plan_batches
from app.v2.coverage import (
    OUTPUT_IDENTITY_REJECTED,
    OUTPUT_TRUNCATED,
    BatchObservation,
    BatchSubmission,
    ContentSlot,
    CoverageError,
    assemble_accepted_batches,
    build_coverage_ledger,
    slots_from_content_blocks,
    validate_coverage_ledger,
)


def section_slot(index: int, unit_id: str = "unit-a") -> ContentSlot:
    section_id = f"sec-{index:03d}"
    return ContentSlot(
        slot_id=f"slot-{index:03d}",
        unit_id=unit_id,
        section_id=section_id,
        required_kind="section",
        required_count=1,
        expected_section_ids=(section_id,),
        contract_hash="contract-sections-v1",
        sequence=index,
    )


def question_slot(index: int, unit_id: str = "unit-a") -> ContentSlot:
    item_id = f"item-{index:03d}"
    return ContentSlot(
        slot_id=f"slot-{index:03d}",
        unit_id=unit_id,
        required_kind="question",
        required_count=1,
        expected_item_ids=(item_id,),
        contract_hash="contract-items-v1",
        question_type="short_answer",
        difficulty="medium",
        sequence=index,
    )


def observation_for(slot: ContentSlot, unit_id: str | None = None) -> BatchObservation:
    return BatchObservation(
        slot_id=slot.slot_id,
        unit_id=unit_id or slot.unit_id,
        item_ids=slot.expected_item_ids,
        section_ids=slot.expected_section_ids,
        payload={"slot_id": slot.slot_id, "body": f"content for {slot.slot_id}"},
        question_type=slot.question_type,
        difficulty=slot.difficulty,
    )


def submission(
    *,
    batch_id: str,
    unit_id: str,
    slots: list[ContentSlot],
    omit_slot_ids: set[str] | None = None,
    extra_observations: tuple[BatchObservation, ...] = (),
    schema_validated: bool = True,
    identity_validated: bool = True,
    finish_reason: str = "stop",
    contract_hash: str = "contract-sections-v1",
) -> BatchSubmission:
    omitted = omit_slot_ids or set()
    observations = tuple(
        observation_for(slot, unit_id=unit_id)
        for slot in slots
        if slot.slot_id not in omitted
    ) + extra_observations
    return BatchSubmission(
        batch_id=batch_id,
        unit_id=unit_id,
        slot_ids=tuple(slot.slot_id for slot in slots),
        observations=observations,
        schema_validated=schema_validated,
        identity_validated=identity_validated,
        contract_hash=contract_hash,
        finish_reason=finish_reason,
        request_signature=f"request-{batch_id}",
    )


def test_ledger_hash_order_and_validator_are_deterministic():
    slots = [section_slot(index) for index in range(3)]
    batches = [
        submission(batch_id="batch-b", unit_id="unit-a", slots=[slots[1], slots[2]]),
        submission(batch_id="batch-a", unit_id="unit-a", slots=[slots[0]]),
    ]

    first = build_coverage_ledger(slots, batches)
    second = build_coverage_ledger(list(reversed(slots)), list(reversed(batches)))

    assert first.ledger_hash == second.ledger_hash
    assert first.requested_ids == tuple(slot.slot_id for slot in slots)
    assert [item.batch_id for item in first.observed] == [item.batch_id for item in second.observed]
    assert first.accepted is True
    assert first.missing == () and first.duplicate == () and first.unknown == ()
    assert validate_coverage_ledger(first, batches=batches).valid is True

    tampered = replace(first, ledger_hash="0" * 64)
    validation = validate_coverage_ledger(tampered, batches=batches)
    assert validation.valid is False
    assert "LEDGER_HASH_MISMATCH" in {error.code for error in validation.errors}


def test_50_sections_with_middle_truncation_never_assembles_final():
    slots = [section_slot(index) for index in range(50)]
    plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=5,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
    )
    assert len(plan.batches) == 10

    failed_index = 4
    batches = []
    for index, planned in enumerate(plan.batches):
        batch_slots = [slot for slot in slots if slot.slot_id in set(planned.slot_ids)]
        batches.append(submission(
            batch_id=planned.batch_id,
            unit_id="unit-a",
            slots=batch_slots,
            omit_slot_ids={planned.slot_ids[-2], planned.slot_ids[-1]}
            if index == failed_index else None,
            finish_reason="length" if index == failed_index else "stop",
        ))

    ledger = build_coverage_ledger(slots, batches)
    assert ledger.accepted is False
    assert OUTPUT_TRUNCATED in {issue.code for issue in ledger.unknown}
    missing_slot_ids = {issue.slot_id for issue in ledger.missing if issue.code == "MISSING_SLOT"}
    assert set(plan.batches[failed_index].slot_ids) <= missing_slot_ids
    assert len(ledger.accepted_batches) == 9

    result = assemble_accepted_batches(ledger, batches)
    assert result.status == "output_truncated"
    assert result.failure_code == OUTPUT_TRUNCATED
    assert result.artifact is None
    assert result.final is False


def test_100_slots_classify_missing_duplicate_cross_unit_and_cross_batch():
    slots = [question_slot(index) for index in range(100)]
    plan = plan_batches(
        slots,
        constraints=BatchPlanningConstraints(
            max_slots_per_batch=10,
            max_output_tokens=100,
            default_slot_tokens=1,
        ),
    )
    assert len(plan.batches) == 10

    batches = []
    for index, planned in enumerate(plan.batches):
        batch_slots = [slot for slot in slots if slot.slot_id in set(planned.slot_ids)]
        extra_observations: tuple[BatchObservation, ...] = ()
        if index == 1:
            slot = batch_slots[1]
            duplicate = observation_for(slot)
            extra_observations = (duplicate, duplicate)
        batches.append(submission(
            batch_id=planned.batch_id,
            unit_id="unit-wrong" if index == 2 else "unit-a",
            slots=batch_slots,
            omit_slot_ids={plan.batches[0].slot_ids[0]} if index == 0 else None,
            extra_observations=extra_observations,
        ))

    cross_slot = slots[95]
    batches.append(submission(
        batch_id="batch-cross-extra",
        unit_id="unit-a",
        slots=[cross_slot],
    ))

    ledger = build_coverage_ledger(slots, batches)
    duplicate_codes = {issue.code for issue in ledger.duplicate}
    unknown_codes = {issue.code for issue in ledger.unknown}
    missing_codes = {issue.code for issue in ledger.missing}

    assert "DUPLICATE_ITEM_ID" in duplicate_codes
    assert "CROSS_BATCH_SLOT" in duplicate_codes
    assert "CROSS_UNIT" in unknown_codes
    assert "CROSS_BATCH_IDENTITY" in unknown_codes
    assert "MISSING_SLOT" in missing_codes
    assert ledger.accepted is False
    assert len({issue.slot_id for issue in ledger.missing if issue.slot_id}) > 0

    result = assemble_accepted_batches(ledger, batches)
    assert result.status == "identity_rejected"
    assert result.failure_code == OUTPUT_IDENTITY_REJECTED
    assert result.artifact is None
    assert result.final is False


def test_extra_and_unknown_ids_are_explicit_and_block_assembly():
    slot = section_slot(0)
    known = observation_for(slot)
    extra = BatchObservation(
        slot_id=slot.slot_id,
        unit_id=slot.unit_id,
        section_ids=("sec-extra",),
        payload={"body": "extra"},
    )
    unknown = BatchObservation(
        slot_id="unknown-slot",
        unit_id=slot.unit_id,
        section_ids=("sec-unknown",),
        payload={"body": "unknown"},
    )
    batch = BatchSubmission(
        batch_id="batch-extra",
        unit_id=slot.unit_id,
        slot_ids=(slot.slot_id, "unknown-slot"),
        observations=(known, extra, unknown),
        schema_validated=True,
        identity_validated=True,
        contract_hash=slot.contract_hash,
        finish_reason="stop",
    )

    ledger = build_coverage_ledger([slot], [batch])
    unknown_codes = {issue.code for issue in ledger.unknown}
    assert "EXTRA_SECTION_ID" in unknown_codes
    assert "UNKNOWN_SLOT_ID" in unknown_codes
    assert "UNCOVERED_REQUIRED_SECTION" in {issue.code for issue in ledger.missing}
    assert assemble_accepted_batches(ledger, [batch]).artifact is None


def test_unvalidated_schema_is_not_observed_and_legacy_plan_is_read_only():
    slot = section_slot(0)
    batch = submission(
        batch_id="batch-invalid",
        unit_id=slot.unit_id,
        slots=[slot],
        schema_validated=False,
    )

    ledger = build_coverage_ledger([slot], [batch])
    assert ledger.observed == ()
    assert ledger.accepted_batches == ()
    assert "UNKNOWN_SCHEMA_NOT_VALIDATED" in {issue.code for issue in ledger.unknown}
    result = assemble_accepted_batches(ledger, [batch])
    assert result.status == "schema_rejected"
    assert result.artifact is None

    with pytest.raises(CoverageError) as exc:
        slots_from_content_blocks(None)
    assert exc.value.code == "LEGACY_CONTENT_BLOCKS_UNSUPPORTED"


def test_assembler_uses_frozen_slot_order_and_returns_only_a_draft():
    slots = [section_slot(2), section_slot(0), section_slot(1)]
    batches = [
        submission(batch_id="batch-last", unit_id="unit-a", slots=[slots[0]]),
        submission(batch_id="batch-first", unit_id="unit-a", slots=[slots[1], slots[2]]),
    ]
    ledger = build_coverage_ledger(slots, batches)
    result = assemble_accepted_batches(ledger, batches)

    assert result.status == "accepted"
    assert result.failure_code is None
    assert result.final is False
    assert result.artifact["artifact_state"] == "coverage_complete_draft"
    assert result.artifact["requires_quality_gate"] is True
    assert [entry["slot_id"] for entry in result.artifact["entries"]] == [
        "slot-000",
        "slot-001",
        "slot-002",
    ]


def test_unknown_batch_slot_is_classified_without_observation_attribute_error():
    slot = section_slot(0)
    batch = BatchSubmission(
        batch_id="batch-unknown-only",
        unit_id=slot.unit_id,
        slot_ids=("unknown-slot",),
        observations=(
            BatchObservation(
                slot_id="unknown-slot",
                unit_id=slot.unit_id,
                section_ids=("sec-unknown",),
                payload={"body": "unknown"},
            ),
        ),
        schema_validated=True,
        identity_validated=True,
        contract_hash=slot.contract_hash,
        finish_reason="STOP",
    )
    ledger = build_coverage_ledger([slot], [batch])
    assert "UNKNOWN_SLOT_ID" in {issue.code for issue in ledger.unknown}
    assert "MISSING_SLOT" in {issue.code for issue in ledger.missing}
    assert assemble_accepted_batches(ledger, [batch]).artifact is None


def test_validator_rejects_manually_forged_accepted_ledger_without_source_batches():
    first = section_slot(0)
    second = section_slot(1)
    batch = submission(batch_id="batch-partial", unit_id="unit-a", slots=[first, second])
    ledger = build_coverage_ledger([first, second], [batch])
    assert ledger.accepted is True
    from app.v2.coverage import CoverageLedger, stable_digest

    forged = CoverageLedger(
        requested=(first, second),
        observed=ledger.observed[:1],
        missing=(),
        duplicate=(),
        unknown=(),
        batches=ledger.batches,
        accepted_batches=ledger.accepted_batches,
        ledger_hash="",
    )
    forged = CoverageLedger(
        requested=forged.requested,
        observed=forged.observed,
        missing=forged.missing,
        duplicate=forged.duplicate,
        unknown=forged.unknown,
        batches=forged.batches,
        accepted_batches=forged.accepted_batches,
        ledger_hash=stable_digest(forged.to_dict(include_hash=False)),
    )
    validation = validate_coverage_ledger(forged)
    assert validation.valid is False
    assert "ACCEPTED_LEDGER_COVERAGE_GAP" in {error.code for error in validation.errors}


def test_missing_only_is_typed_coverage_incomplete_and_empty_request_fails():
    first = section_slot(0)
    second = section_slot(1)
    batch = submission(batch_id="batch-one", unit_id="unit-a", slots=[first])
    ledger = build_coverage_ledger([first, second], [batch])
    result = assemble_accepted_batches(ledger, [batch])
    assert result.status == "coverage_incomplete"
    assert result.failure_code == "OUTPUT_COVERAGE_INCOMPLETE"
    assert result.artifact is None
    assert any(issue.slot_id == second.slot_id for issue in result.issues)

    with pytest.raises(CoverageError) as exc:
        build_coverage_ledger([], [])
    assert exc.value.code == "CONTENT_SLOTS_EMPTY"


def test_observation_must_carry_required_question_type_and_difficulty():
    slot = question_slot(0)
    observation = BatchObservation(
        slot_id=slot.slot_id,
        unit_id=slot.unit_id,
        item_ids=slot.expected_item_ids,
        payload={"body": "missing target attributes"},
    )
    batch = BatchSubmission(
        batch_id="batch-target",
        unit_id=slot.unit_id,
        slot_ids=(slot.slot_id,),
        observations=(observation,),
        schema_validated=True,
        identity_validated=True,
        contract_hash=slot.contract_hash,
    )
    ledger = build_coverage_ledger([slot], [batch])
    codes = {issue.code for issue in ledger.unknown}
    assert "QUESTION_TYPE_MISSING" in codes
    assert "DIFFICULTY_MISSING" in codes
    assert ledger.accepted is False
