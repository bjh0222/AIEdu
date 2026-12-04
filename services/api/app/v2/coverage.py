"""Deterministic content coverage ledgers and accepted-batch assembly.

This module is deliberately storage-free. Callers persist batch receipts and
ledger JSON themselves; the ledger only decides whether a set of already
validated observations covers the frozen request.

A schema-validated/identity-validated batch is an input attestation. This
module independently rechecks slot ownership, expected identities, cross-batch
duplication, coverage and truncation, but it does not replay a JSON Schema.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence

COVERAGE_SCHEMA = "aiedu.coverage-ledger.v1"
ASSEMBLY_SCHEMA = "aiedu.accepted-batch-assembly.v1"
COVERAGE_LEDGER_FLAG = "AIEDU_COVERAGE_LEDGER_V1"

OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"
OUTPUT_COVERAGE_INCOMPLETE = "OUTPUT_COVERAGE_INCOMPLETE"
OUTPUT_SCHEMA_REJECTED = "OUTPUT_SCHEMA_REJECTED"
OUTPUT_IDENTITY_REJECTED = "OUTPUT_IDENTITY_REJECTED"
OUTPUT_LEDGER_INVALID = "OUTPUT_LEDGER_INVALID"


def coverage_ledger_enabled(environ=None) -> bool:
    import os
    values = os.environ if environ is None else environ
    return str(values.get(COVERAGE_LEDGER_FLAG, "0")).strip().lower() in {"1", "true", "yes", "on"}


class CoverageError(ValueError):
    """A typed fail-closed error for malformed coverage inputs."""

    def __init__(self, code: str, *, status: int = 422, **details: Any) -> None:
        self.code = code
        self.status = status
        self.details = details
        super().__init__(code)


def canonical_json(value: Any) -> bytes:
    """Canonical JSON used by every coverage and assembly hash."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def stable_digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CoverageError("COVERAGE_TEXT_REQUIRED", field=field_name)
    return value


def _text_tuple(value: Iterable[str], field_name: str) -> tuple[str, ...]:
    if isinstance(value, str):
        raise CoverageError("COVERAGE_SEQUENCE_REQUIRED", field=field_name)
    try:
        items = tuple(value)
    except TypeError as exc:
        raise CoverageError("COVERAGE_SEQUENCE_REQUIRED", field=field_name) from exc
    for item in items:
        _require_text(item, field_name)
    return items


def _sorted_unique(issues: Iterable["CoverageIssue"]) -> tuple["CoverageIssue", ...]:
    return tuple(sorted(set(issues), key=lambda issue: issue.sort_key))


def _sorted_observations(observations: Iterable["ObservedCoverage"]) -> tuple["ObservedCoverage", ...]:
    return tuple(sorted(set(observations), key=lambda observation: observation.sort_key))


@dataclass(frozen=True)
class ContentSlot:
    """One frozen unit/section/question requirement.

    required_count must equal the total number of explicit expected IDs when
    either ID collection is supplied. If no IDs are supplied, a batch must
    provide that many distinct item/section identities instead.
    """

    slot_id: str
    unit_id: str
    section_id: str = ""
    required_kind: str = "section"
    required_count: int = 1
    expected_item_ids: tuple[str, ...] = ()
    expected_section_ids: tuple[str, ...] = ()
    contract_hash: str = ""
    question_type: str | None = None
    difficulty: str | None = None
    output_tokens_hint: int | None = None
    sequence: int = 0

    def __post_init__(self) -> None:
        _require_text(self.slot_id, "slot_id")
        _require_text(self.unit_id, "unit_id")
        _require_text(self.required_kind, "required_kind")
        if not isinstance(self.sequence, int) or self.sequence < 0:
            raise CoverageError("COVERAGE_SEQUENCE_INVALID", slot_id=self.slot_id)
        if not isinstance(self.required_count, int) or self.required_count < 1:
            raise CoverageError("COVERAGE_REQUIRED_COUNT_INVALID", slot_id=self.slot_id)
        if self.section_id:
            _require_text(self.section_id, "section_id")
        if self.output_tokens_hint is not None and (
            not isinstance(self.output_tokens_hint, int) or self.output_tokens_hint < 1
        ):
            raise CoverageError("COVERAGE_OUTPUT_HINT_INVALID", slot_id=self.slot_id)

        item_ids = _text_tuple(self.expected_item_ids, "expected_item_ids")
        section_ids = _text_tuple(self.expected_section_ids, "expected_section_ids")
        if self.section_id and self.section_id not in section_ids:
            section_ids = (self.section_id, *section_ids)
        if len(item_ids) != len(set(item_ids)):
            raise CoverageError("REQUESTED_ITEM_IDS_DUPLICATE", slot_id=self.slot_id)
        if len(section_ids) != len(set(section_ids)):
            raise CoverageError("REQUESTED_SECTION_IDS_DUPLICATE", slot_id=self.slot_id)
        if set(item_ids) & set(section_ids):
            raise CoverageError("REQUESTED_ID_KINDS_OVERLAP", slot_id=self.slot_id)
        explicit_count = len(set(item_ids) | set(section_ids))
        if explicit_count and explicit_count != self.required_count:
            raise CoverageError(
                "REQUESTED_REQUIRED_COUNT_MISMATCH",
                slot_id=self.slot_id,
                required_count=self.required_count,
                explicit_count=explicit_count,
            )

        question_type = self.question_type
        difficulty = self.difficulty
        if question_type is not None:
            _require_text(question_type, "question_type")
        if difficulty is not None:
            _require_text(difficulty, "difficulty")
        object.__setattr__(self, "expected_item_ids", tuple(sorted(item_ids)))
        object.__setattr__(self, "expected_section_ids", tuple(sorted(section_ids)))
        object.__setattr__(self, "question_type", question_type)
        object.__setattr__(self, "difficulty", difficulty)

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (self.sequence, self.unit_id, self.required_kind, self.slot_id)

    @property
    def expected_ids(self) -> tuple[tuple[str, str], ...]:
        values = [("item", value) for value in self.expected_item_ids]
        values.extend(("section", value) for value in self.expected_section_ids)
        return tuple(sorted(values))

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "unit_id": self.unit_id,
            "section_id": self.section_id,
            "required_kind": self.required_kind,
            "required_count": self.required_count,
            "expected_item_ids": list(self.expected_item_ids),
            "expected_section_ids": list(self.expected_section_ids),
            "contract_hash": self.contract_hash,
            "question_type": self.question_type,
            "difficulty": self.difficulty,
            "output_tokens_hint": self.output_tokens_hint,
            "sequence": self.sequence,
        }


@dataclass(frozen=True)
class BatchObservation:
    """Validated content for one slot, with explicit output identities."""

    slot_id: str
    unit_id: str
    item_ids: tuple[str, ...] = ()
    section_ids: tuple[str, ...] = ()
    payload: Any = None
    content_hash: str | None = None
    question_type: str | None = None
    difficulty: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.slot_id, "slot_id")
        _require_text(self.unit_id, "unit_id")
        item_ids = _text_tuple(self.item_ids, "item_ids")
        section_ids = _text_tuple(self.section_ids, "section_ids")
        question_type = self.question_type
        difficulty = self.difficulty
        if question_type is not None:
            _require_text(question_type, "question_type")
        if difficulty is not None:
            _require_text(difficulty, "difficulty")
        if self.content_hash is not None:
            _require_text(self.content_hash, "content_hash")
            content_hash = self.content_hash
        else:
            try:
                content_hash = stable_digest(self.payload)
            except (TypeError, ValueError) as exc:
                raise CoverageError(
                    "OBSERVATION_CONTENT_NOT_CANONICAL",
                    slot_id=self.slot_id,
                ) from exc
        object.__setattr__(self, "item_ids", item_ids)
        object.__setattr__(self, "section_ids", section_ids)
        object.__setattr__(self, "question_type", question_type)
        object.__setattr__(self, "difficulty", difficulty)
        object.__setattr__(self, "content_hash", content_hash)

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (
            self.slot_id,
            self.unit_id,
            tuple(sorted(self.section_ids)),
            tuple(sorted(self.item_ids)),
            self.content_hash or "",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "unit_id": self.unit_id,
            "item_ids": list(self.item_ids),
            "section_ids": list(self.section_ids),
            "content_hash": self.content_hash,
            "question_type": self.question_type,
            "difficulty": self.difficulty,
        }


@dataclass(frozen=True)
class BatchSubmission:
    """A provider batch after schema/identity gates.

    slot_ids is the planned batch boundary. observations must bind back to
    those slots by ID; position is never used as identity.
    """

    batch_id: str
    unit_id: str
    slot_ids: tuple[str, ...]
    observations: tuple[BatchObservation, ...]
    schema_validated: bool
    identity_validated: bool
    contract_hash: str = ""
    finish_reason: str = "stop"
    request_signature: str = ""
    output_tokens: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.batch_id, "batch_id")
        _require_text(self.unit_id, "unit_id")
        if not isinstance(self.schema_validated, bool):
            raise CoverageError("COVERAGE_SCHEMA_FLAG_INVALID", batch_id=self.batch_id)
        if not isinstance(self.identity_validated, bool):
            raise CoverageError("COVERAGE_IDENTITY_FLAG_INVALID", batch_id=self.batch_id)
        if not isinstance(self.contract_hash, str):
            raise CoverageError("COVERAGE_CONTRACT_HASH_INVALID", batch_id=self.batch_id)
        if not isinstance(self.finish_reason, str) or not self.finish_reason.strip():
            raise CoverageError("COVERAGE_FINISH_REASON_INVALID", batch_id=self.batch_id)
        finish_reason = self.finish_reason.strip().lower()
        if not isinstance(self.request_signature, str):
            raise CoverageError("COVERAGE_REQUEST_SIGNATURE_INVALID", batch_id=self.batch_id)
        request_signature = self.request_signature
        if self.output_tokens is not None and (
            not isinstance(self.output_tokens, int) or self.output_tokens < 0
        ):
            raise CoverageError("COVERAGE_OUTPUT_TOKENS_INVALID", batch_id=self.batch_id)

        slot_ids = _text_tuple(self.slot_ids, "slot_ids")
        observations = tuple(self.observations)
        for observation in observations:
            if not isinstance(observation, BatchObservation):
                raise CoverageError("COVERAGE_OBSERVATION_INVALID", batch_id=self.batch_id)
        object.__setattr__(self, "slot_ids", slot_ids)
        object.__setattr__(self, "observations", observations)
        object.__setattr__(self, "finish_reason", finish_reason)
        object.__setattr__(self, "request_signature", request_signature)

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (self.batch_id, self.request_signature, self.unit_id, self.slot_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "unit_id": self.unit_id,
            "slot_ids": list(self.slot_ids),
            "observations": [
                observation.to_dict()
                for observation in sorted(self.observations, key=lambda item: item.sort_key)
            ],
            "schema_validated": self.schema_validated,
            "identity_validated": self.identity_validated,
            "contract_hash": self.contract_hash,
            "finish_reason": self.finish_reason,
            "request_signature": self.request_signature,
            "output_tokens": self.output_tokens,
        }


@dataclass(frozen=True)
class CoverageIssue:
    code: str
    scope: str
    batch_id: str = ""
    slot_id: str = ""
    unit_id: str = ""
    identity_id: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        _require_text(self.code, "code")
        _require_text(self.scope, "scope")

    @property
    def sort_key(self) -> tuple[str, ...]:
        return (
            self.scope,
            self.batch_id,
            self.slot_id,
            self.identity_id,
            self.code,
            self.unit_id,
            self.detail,
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "scope": self.scope,
            "batch_id": self.batch_id,
            "slot_id": self.slot_id,
            "unit_id": self.unit_id,
            "identity_id": self.identity_id,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ObservedCoverage:
    batch_id: str
    slot_id: str
    unit_id: str
    item_ids: tuple[str, ...]
    section_ids: tuple[str, ...]
    contract_hash: str
    content_hash: str

    @property
    def sort_key(self) -> tuple[Any, ...]:
        return (
            self.slot_id,
            self.batch_id,
            tuple(sorted(self.section_ids)),
            tuple(sorted(self.item_ids)),
            self.content_hash,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "slot_id": self.slot_id,
            "unit_id": self.unit_id,
            "item_ids": list(self.item_ids),
            "section_ids": list(self.section_ids),
            "contract_hash": self.contract_hash,
            "content_hash": self.content_hash,
        }


@dataclass(frozen=True)
class CoverageLedger:
    requested: tuple[ContentSlot, ...]
    observed: tuple[ObservedCoverage, ...]
    missing: tuple[CoverageIssue, ...]
    duplicate: tuple[CoverageIssue, ...]
    unknown: tuple[CoverageIssue, ...]
    batches: tuple[str, ...]
    accepted_batches: tuple[str, ...]
    ledger_hash: str
    schema_version: str = COVERAGE_SCHEMA

    def __post_init__(self) -> None:
        object.__setattr__(self, "requested", tuple(sorted(self.requested, key=lambda slot: slot.sort_key)))
        object.__setattr__(self, "observed", _sorted_observations(self.observed))
        object.__setattr__(self, "missing", _sorted_unique(self.missing))
        object.__setattr__(self, "duplicate", _sorted_unique(self.duplicate))
        object.__setattr__(self, "unknown", _sorted_unique(self.unknown))
        object.__setattr__(self, "batches", tuple(sorted(set(self.batches))))
        object.__setattr__(self, "accepted_batches", tuple(sorted(set(self.accepted_batches))))

    @property
    def accepted(self) -> bool:
        return not self.missing and not self.unknown

    @property
    def requested_ids(self) -> tuple[str, ...]:
        return tuple(slot.slot_id for slot in self.requested)

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        result = {
            "schema_version": self.schema_version,
            "requested": [slot.to_dict() for slot in self.requested],
            "observed": [observation.to_dict() for observation in self.observed],
            "missing": [issue.to_dict() for issue in self.missing],
            "duplicate": [issue.to_dict() for issue in self.duplicate],
            "unknown": [issue.to_dict() for issue in self.unknown],
            "batches": list(self.batches),
            "accepted_batches": list(self.accepted_batches),
            "accepted": self.accepted,
        }
        if include_hash:
            result["ledger_hash"] = self.ledger_hash
        return result


@dataclass(frozen=True)
class CoverageValidation:
    valid: bool
    errors: tuple[CoverageIssue, ...]
    ledger_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": [error.to_dict() for error in self.errors],
            "ledger_hash": self.ledger_hash,
        }


def _normalize_requested(requested: Sequence[ContentSlot]) -> tuple[ContentSlot, ...]:
    slots = tuple(requested)
    if not slots:
        raise CoverageError("CONTENT_SLOTS_EMPTY")
    for slot in slots:
        if not isinstance(slot, ContentSlot):
            raise CoverageError("CONTENT_SLOTS_INPUT_INVALID")
    ids = [slot.slot_id for slot in slots]
    if len(ids) != len(set(ids)):
        raise CoverageError("REQUESTED_SLOT_IDS_DUPLICATE")
    item_owners: dict[str, str] = {}
    section_owners: dict[str, str] = {}
    for slot in slots:
        for item_id in slot.expected_item_ids:
            owner = item_owners.setdefault(item_id, slot.slot_id)
            if owner != slot.slot_id:
                raise CoverageError(
                    "REQUESTED_ITEM_ID_REUSED",
                    item_id=item_id,
                    first_slot_id=owner,
                    second_slot_id=slot.slot_id,
                )
        for section_id in slot.expected_section_ids:
            owner = section_owners.setdefault(section_id, slot.slot_id)
            if owner != slot.slot_id:
                raise CoverageError(
                    "REQUESTED_SECTION_ID_REUSED",
                    section_id=section_id,
                    first_slot_id=owner,
                    second_slot_id=slot.slot_id,
                )
    return tuple(sorted(slots, key=lambda slot: slot.sort_key))


def _coverage_missing_for_slot(
    slot: ContentSlot,
    observations: Sequence[BatchObservation],
) -> set[CoverageIssue]:
    issues: set[CoverageIssue] = set()
    item_ids = {value for observation in observations for value in observation.item_ids}
    section_ids = {value for observation in observations for value in observation.section_ids}

    if not observations:
        issues.add(CoverageIssue(
            "MISSING_SLOT",
            "coverage",
            slot_id=slot.slot_id,
            unit_id=slot.unit_id,
            detail=f"expected_count={slot.required_count}",
        ))

    if slot.expected_item_ids:
        for item_id in slot.expected_item_ids:
            if item_id not in item_ids:
                issues.add(CoverageIssue(
                    "UNCOVERED_REQUIRED_ITEM",
                    "coverage",
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    identity_id=item_id,
                ))
    if slot.expected_section_ids:
        for section_id in slot.expected_section_ids:
            if section_id not in section_ids:
                issues.add(CoverageIssue(
                    "UNCOVERED_REQUIRED_SECTION",
                    "coverage",
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    identity_id=section_id,
                ))
    if not slot.expected_item_ids and not slot.expected_section_ids:
        observed_count = len(item_ids | section_ids)
        if observed_count < slot.required_count:
            issues.add(CoverageIssue(
                "MISSING_REQUIRED_CONTENT",
                "coverage",
                slot_id=slot.slot_id,
                unit_id=slot.unit_id,
                detail=f"expected_count={slot.required_count};observed_count={observed_count}",
            ))
    return issues


def _ledger_hash(ledger: CoverageLedger) -> str:
    return stable_digest(ledger.to_dict(include_hash=False))


def build_coverage_ledger(
    requested: Sequence[ContentSlot],
    batches: Sequence[BatchSubmission],
) -> CoverageLedger:
    """Build a deterministic fail-closed ledger from validated batches."""

    slots = _normalize_requested(requested)
    slot_by_id = {slot.slot_id: slot for slot in slots}
    submissions = tuple(sorted(tuple(batches), key=lambda item: item.sort_key))
    for submission in submissions:
        if not isinstance(submission, BatchSubmission):
            raise CoverageError("COVERAGE_BATCH_INPUT_INVALID")

    duplicate: set[CoverageIssue] = set()
    unknown: set[CoverageIssue] = set()
    batch_missing: dict[int, set[CoverageIssue]] = {index: set() for index in range(len(submissions))}
    batch_duplicate: dict[int, set[CoverageIssue]] = {index: set() for index in range(len(submissions))}
    batch_unknown: dict[int, set[CoverageIssue]] = {index: set() for index in range(len(submissions))}

    by_batch_id: dict[str, list[int]] = {}
    for index, submission in enumerate(submissions):
        by_batch_id.setdefault(submission.batch_id, []).append(index)
    for batch_id, indexes in by_batch_id.items():
        if len(indexes) > 1:
            for index in indexes:
                issue = CoverageIssue(
                    "DUPLICATE_BATCH_ID",
                    "batch",
                    batch_id=batch_id,
                    unit_id=submissions[index].unit_id,
                )
                batch_duplicate[index].add(issue)
                batch_unknown[index].add(issue)

    slot_batches: dict[str, set[int]] = {}
    for index, submission in enumerate(submissions):
        counts: dict[str, int] = {}
        for slot_id in submission.slot_ids:
            counts[slot_id] = counts.get(slot_id, 0) + 1
            slot_batches.setdefault(slot_id, set()).add(index)
        for slot_id, count in counts.items():
            if count > 1:
                issue = CoverageIssue(
                    "DUPLICATE_SLOT_IN_BATCH",
                    "batch",
                    batch_id=submission.batch_id,
                    slot_id=slot_id,
                    unit_id=submission.unit_id,
                    detail=f"occurrences={count}",
                )
                batch_duplicate[index].add(issue)
                batch_unknown[index].add(issue)

    for slot_id, indexes in slot_batches.items():
        if len(indexes) > 1:
            for index in indexes:
                submission = submissions[index]
                issue = CoverageIssue(
                    "CROSS_BATCH_SLOT",
                    "batch",
                    batch_id=submission.batch_id,
                    slot_id=slot_id,
                    unit_id=submission.unit_id,
                )
                batch_duplicate[index].add(issue)
                batch_unknown[index].add(issue)

    item_occurrences: dict[str, list[tuple[int, BatchObservation]]] = {}
    section_occurrences: dict[tuple[str, str], list[tuple[int, BatchObservation]]] = {}
    for index, submission in enumerate(submissions):
        for observation in submission.observations:
            for item_id in observation.item_ids:
                item_occurrences.setdefault(item_id, []).append((index, observation))
            for section_id in observation.section_ids:
                section_occurrences.setdefault((observation.slot_id, section_id), []).append((index, observation))

    for item_id, occurrences in item_occurrences.items():
        if len(occurrences) <= 1:
            continue
        indexes = sorted({index for index, _ in occurrences})
        batch_ids = {submissions[index].batch_id for index in indexes}
        for index in indexes:
            submission = submissions[index]
            code = "CROSS_BATCH_ITEM" if len(batch_ids) > 1 else "DUPLICATE_ITEM_ID"
            slot_id = min(observation.slot_id for occurrence_index, observation in occurrences if occurrence_index == index)
            issue = CoverageIssue(
                code,
                "identity",
                batch_id=submission.batch_id,
                slot_id=slot_id,
                unit_id=submission.unit_id,
                identity_id=item_id,
                detail=f"occurrences={len(occurrences)}",
            )
            batch_duplicate[index].add(issue)
            batch_unknown[index].add(CoverageIssue(
                "CROSS_BATCH_IDENTITY" if len(batch_ids) > 1 else "DUPLICATE_IDENTITY",
                "identity",
                batch_id=submission.batch_id,
                slot_id=slot_id,
                unit_id=submission.unit_id,
                identity_id=item_id,
            ))

    for (slot_id, section_id), occurrences in section_occurrences.items():
        if len(occurrences) <= 1:
            continue
        indexes = sorted({index for index, _ in occurrences})
        for index in indexes:
            submission = submissions[index]
            issue = CoverageIssue(
                "DUPLICATE_SECTION_ID",
                "identity",
                batch_id=submission.batch_id,
                slot_id=slot_id,
                unit_id=submission.unit_id,
                identity_id=section_id,
                detail=f"occurrences={len(occurrences)}",
            )
            batch_duplicate[index].add(issue)
            batch_unknown[index].add(CoverageIssue(
                "DUPLICATE_IDENTITY",
                "identity",
                batch_id=submission.batch_id,
                slot_id=slot_id,
                unit_id=submission.unit_id,
                identity_id=section_id,
            ))

    for index, submission in enumerate(submissions):
        if not submission.slot_ids:
            batch_unknown[index].add(CoverageIssue(
                "EMPTY_BATCH",
                "batch",
                batch_id=submission.batch_id,
                unit_id=submission.unit_id,
            ))
        if not submission.schema_validated:
            batch_unknown[index].add(CoverageIssue(
                "UNKNOWN_SCHEMA_NOT_VALIDATED",
                "schema",
                batch_id=submission.batch_id,
                unit_id=submission.unit_id,
            ))
        if not submission.identity_validated:
            batch_unknown[index].add(CoverageIssue(
                "UNKNOWN_IDENTITY_NOT_VALIDATED",
                "identity",
                batch_id=submission.batch_id,
                unit_id=submission.unit_id,
            ))
        if submission.finish_reason == "length":
            batch_unknown[index].add(CoverageIssue(
                OUTPUT_TRUNCATED,
                "length",
                batch_id=submission.batch_id,
                unit_id=submission.unit_id,
            ))
        elif submission.finish_reason != "stop":
            batch_unknown[index].add(CoverageIssue(
                "OUTPUT_NOT_COMPLETE",
                "length",
                batch_id=submission.batch_id,
                unit_id=submission.unit_id,
                detail=f"finish_reason={submission.finish_reason}",
            ))

        observed_by_slot: dict[str, list[BatchObservation]] = {}
        for observation in submission.observations:
            observed_by_slot.setdefault(observation.slot_id, []).append(observation)
            if observation.slot_id not in submission.slot_ids:
                batch_unknown[index].add(CoverageIssue(
                    "OBSERVATION_OUTSIDE_BATCH",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=observation.slot_id,
                    unit_id=observation.unit_id,
                ))
            slot = slot_by_id.get(observation.slot_id)
            if slot is None:
                batch_unknown[index].add(CoverageIssue(
                    "UNKNOWN_SLOT_ID",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=observation.slot_id,
                    unit_id=observation.unit_id,
                ))
            elif observation.unit_id != slot.unit_id or observation.unit_id != submission.unit_id:
                batch_unknown[index].add(CoverageIssue(
                    "CROSS_UNIT",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=observation.slot_id,
                    unit_id=observation.unit_id,
                    detail=f"expected_unit={slot.unit_id};batch_unit={submission.unit_id}",
                ))
            if not observation.item_ids and not observation.section_ids:
                batch_unknown[index].add(CoverageIssue(
                    "MISSING_OBSERVATION_IDENTITY",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=observation.slot_id,
                    unit_id=observation.unit_id,
                ))
            if slot is None:
                continue
            if slot.question_type and not observation.question_type:
                batch_unknown[index].add(CoverageIssue(
                    "QUESTION_TYPE_MISSING",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    detail=f"expected={slot.question_type}",
                ))
            if slot.question_type and observation.question_type and slot.question_type != observation.question_type:
                batch_unknown[index].add(CoverageIssue(
                    "QUESTION_TYPE_DRIFT",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    detail=f"expected={slot.question_type};observed={observation.question_type}",
                ))
            if slot.difficulty and not observation.difficulty:
                batch_unknown[index].add(CoverageIssue(
                    "DIFFICULTY_MISSING",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    detail=f"expected={slot.difficulty}",
                ))
            if slot.difficulty and observation.difficulty and slot.difficulty != observation.difficulty:
                batch_unknown[index].add(CoverageIssue(
                    "DIFFICULTY_DRIFT",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=slot.slot_id,
                    unit_id=slot.unit_id,
                    detail=f"expected={slot.difficulty};observed={observation.difficulty}",
                ))

            observed_items = set(observation.item_ids)
            observed_sections = set(observation.section_ids)
            if slot.expected_item_ids or slot.expected_section_ids:
                for item_id in sorted(observed_items - set(slot.expected_item_ids)):
                    batch_unknown[index].add(CoverageIssue(
                        "EXTRA_ITEM_ID",
                        "identity",
                        batch_id=submission.batch_id,
                        slot_id=slot.slot_id,
                        unit_id=slot.unit_id,
                        identity_id=item_id,
                    ))
                for section_id in sorted(observed_sections - set(slot.expected_section_ids)):
                    batch_unknown[index].add(CoverageIssue(
                        "EXTRA_SECTION_ID",
                        "identity",
                        batch_id=submission.batch_id,
                        slot_id=slot.slot_id,
                        unit_id=slot.unit_id,
                        identity_id=section_id,
                    ))

        for slot_id in submission.slot_ids:
            slot = slot_by_id.get(slot_id)
            if slot is None:
                batch_unknown[index].add(CoverageIssue(
                    "UNKNOWN_SLOT_ID",
                    "identity",
                    batch_id=submission.batch_id,
                    slot_id=slot_id,
                    unit_id=submission.unit_id,
                ))
            elif slot.unit_id != submission.unit_id:
                batch_unknown[index].add(CoverageIssue(
                    "CROSS_UNIT",
                    "batch",
                    batch_id=submission.batch_id,
                    slot_id=slot_id,
                    unit_id=submission.unit_id,
                    detail=f"expected_unit={slot.unit_id}",
                ))
            if slot is None:
                continue
            if slot.contract_hash:
                if not submission.contract_hash:
                    batch_unknown[index].add(CoverageIssue(
                        "CONTRACT_HASH_MISSING",
                        "contract",
                        batch_id=submission.batch_id,
                        slot_id=slot_id,
                        unit_id=slot.unit_id,
                    ))
                elif submission.contract_hash != slot.contract_hash:
                    batch_unknown[index].add(CoverageIssue(
                        "CONTRACT_HASH_MISMATCH",
                        "contract",
                        batch_id=submission.batch_id,
                        slot_id=slot_id,
                        unit_id=slot.unit_id,
                    ))
            slot_observations = observed_by_slot.get(slot_id, [])
            for issue in _coverage_missing_for_slot(slot, slot_observations):
                localized = CoverageIssue(
                    issue.code,
                    issue.scope,
                    batch_id=submission.batch_id,
                    slot_id=issue.slot_id,
                    unit_id=issue.unit_id,
                    identity_id=issue.identity_id,
                    detail=issue.detail,
                )
                batch_missing[index].add(localized)


    accepted_indexes: set[int] = set()
    for index in range(len(submissions)):
        if batch_missing[index] or batch_duplicate[index] or batch_unknown[index]:
            continue
        accepted_indexes.add(index)

    observed: list[ObservedCoverage] = []
    accepted_observations_by_slot: dict[str, list[BatchObservation]] = {}
    for index in sorted(accepted_indexes, key=lambda value: submissions[value].sort_key):
        submission = submissions[index]
        for observation in sorted(submission.observations, key=lambda item: item.sort_key):
            accepted_observations_by_slot.setdefault(observation.slot_id, []).append(observation)
            observed.append(ObservedCoverage(
                batch_id=submission.batch_id,
                slot_id=observation.slot_id,
                unit_id=observation.unit_id,
                item_ids=tuple(sorted(observation.item_ids)),
                section_ids=tuple(sorted(observation.section_ids)),
                contract_hash=submission.contract_hash,
                content_hash=observation.content_hash or "",
            ))

    missing: set[CoverageIssue] = set()
    for slot in slots:
        for issue in _coverage_missing_for_slot(slot, accepted_observations_by_slot.get(slot.slot_id, [])):
            missing.add(issue)

    for issues in batch_missing.values():
        missing.update(issues)
    for issues in batch_duplicate.values():
        duplicate.update(issues)
    for issues in batch_unknown.values():
        unknown.update(issues)

    accepted_batches = tuple(sorted({
        submissions[index].batch_id
        for index in accepted_indexes
    }))
    all_batches = tuple(sorted({submission.batch_id for submission in submissions}))
    ledger = CoverageLedger(
        requested=slots,
        observed=tuple(observed),
        missing=_sorted_unique(missing),
        duplicate=_sorted_unique(duplicate),
        unknown=_sorted_unique(unknown),
        batches=all_batches,
        accepted_batches=accepted_batches,
        ledger_hash="",
    )
    return CoverageLedger(
        requested=ledger.requested,
        observed=ledger.observed,
        missing=ledger.missing,
        duplicate=ledger.duplicate,
        unknown=ledger.unknown,
        batches=ledger.batches,
        accepted_batches=ledger.accepted_batches,
        ledger_hash=_ledger_hash(ledger),
        schema_version=ledger.schema_version,
    )


def validate_coverage_ledger(
    ledger: CoverageLedger,
    *,
    batches: Sequence[BatchSubmission] | None = None,
) -> CoverageValidation:
    """Validate hash, ordering, acceptance gates and optional source batches."""

    errors: set[CoverageIssue] = set()

    def add(code: str, detail: str = "", *, slot_id: str = "", batch_id: str = "") -> None:
        errors.add(CoverageIssue(code, "validation", batch_id=batch_id, slot_id=slot_id, detail=detail))

    if not isinstance(ledger, CoverageLedger):
        add("LEDGER_TYPE_INVALID")
        return CoverageValidation(False, _sorted_unique(errors), "")
    if ledger.schema_version != COVERAGE_SCHEMA:
        add("LEDGER_SCHEMA_UNSUPPORTED", ledger.schema_version)
    if tuple(sorted(ledger.requested, key=lambda slot: slot.sort_key)) != ledger.requested:
        add("REQUESTED_ORDER_UNSTABLE")
    if tuple(sorted(ledger.observed, key=lambda item: item.sort_key)) != ledger.observed:
        add("OBSERVED_ORDER_UNSTABLE")
    if tuple(sorted(ledger.missing, key=lambda item: item.sort_key)) != ledger.missing:
        add("MISSING_ORDER_UNSTABLE")
    if tuple(sorted(ledger.duplicate, key=lambda item: item.sort_key)) != ledger.duplicate:
        add("DUPLICATE_ORDER_UNSTABLE")
    if tuple(sorted(ledger.unknown, key=lambda item: item.sort_key)) != ledger.unknown:
        add("UNKNOWN_ORDER_UNSTABLE")
    if tuple(sorted(set(ledger.batches))) != ledger.batches:
        add("BATCH_ORDER_UNSTABLE")
    if tuple(sorted(set(ledger.accepted_batches))) != ledger.accepted_batches:
        add("ACCEPTED_BATCH_ORDER_UNSTABLE")
    if not set(ledger.accepted_batches) <= set(ledger.batches):
        add("ACCEPTED_BATCH_UNKNOWN")
    if any(item.batch_id not in set(ledger.accepted_batches) for item in ledger.observed):
        add("OBSERVED_FROM_UNACCEPTED_BATCH")
    if ledger.duplicate and not ledger.unknown:
        add("DUPLICATES_NOT_REFLECTED_IN_UNKNOWN")
    slot_by_id = {slot.slot_id: slot for slot in ledger.requested}
    observed_slot_batches: dict[str, set[str]] = {}
    seen_item_ids: set[str] = set()
    seen_slot_sections: set[tuple[str, str]] = set()
    by_slot: dict[str, list[BatchObservation]] = {}
    for observation in ledger.observed:
        slot = slot_by_id.get(observation.slot_id)
        if slot is None:
            add("OBSERVED_UNKNOWN_SLOT", slot_id=observation.slot_id, batch_id=observation.batch_id)
            continue
        if observation.unit_id != slot.unit_id:
            add("OBSERVED_CROSS_UNIT", slot_id=slot.slot_id, batch_id=observation.batch_id)
        if slot.contract_hash and observation.contract_hash != slot.contract_hash:
            add("OBSERVED_CONTRACT_MISMATCH", slot_id=slot.slot_id, batch_id=observation.batch_id)
        if slot.expected_item_ids or slot.expected_section_ids:
            if set(observation.item_ids) - set(slot.expected_item_ids):
                add("OBSERVED_EXTRA_ITEM_ID", slot_id=slot.slot_id, batch_id=observation.batch_id)
            if set(observation.section_ids) - set(slot.expected_section_ids):
                add("OBSERVED_EXTRA_SECTION_ID", slot_id=slot.slot_id, batch_id=observation.batch_id)
        for item_id in observation.item_ids:
            if item_id in seen_item_ids:
                add("OBSERVED_DUPLICATE_ITEM_ID", slot_id=slot.slot_id, batch_id=observation.batch_id)
            seen_item_ids.add(item_id)
        for section_id in observation.section_ids:
            key = (slot.slot_id, section_id)
            if key in seen_slot_sections:
                add("OBSERVED_DUPLICATE_SECTION_ID", slot_id=slot.slot_id, batch_id=observation.batch_id)
            seen_slot_sections.add(key)
        observed_slot_batches.setdefault(slot.slot_id, set()).add(observation.batch_id)
        by_slot.setdefault(slot.slot_id, []).append(BatchObservation(
            slot_id=observation.slot_id,
            unit_id=observation.unit_id,
            item_ids=observation.item_ids,
            section_ids=observation.section_ids,
            content_hash=observation.content_hash,
        ))
    for slot_id, batch_ids in observed_slot_batches.items():
        if len(batch_ids) > 1:
            add("OBSERVED_SLOT_CROSS_BATCH", slot_id=slot_id)
    if ledger.accepted:
        if set(ledger.accepted_batches) != set(ledger.batches):
            add("ACCEPTED_LEDGER_WITH_REJECTED_BATCH")
        observed_batches = {observation.batch_id for observation in ledger.observed}
        if observed_batches != set(ledger.accepted_batches):
            add("ACCEPTED_BATCH_WITHOUT_OBSERVATIONS")
        for slot in ledger.requested:
            for issue in _coverage_missing_for_slot(slot, by_slot.get(slot.slot_id, [])):
                add("ACCEPTED_LEDGER_COVERAGE_GAP", issue.code, slot_id=issue.slot_id)
    expected_hash = _ledger_hash(ledger)
    if ledger.ledger_hash != expected_hash:
        add("LEDGER_HASH_MISMATCH", f"expected={expected_hash};received={ledger.ledger_hash}")

    if batches is not None:
        rebuilt = build_coverage_ledger(ledger.requested, batches)
        if rebuilt.ledger_hash != ledger.ledger_hash:
            add(
                "LEDGER_SOURCE_MISMATCH",
                f"rebuilt={rebuilt.ledger_hash};received={ledger.ledger_hash}",
            )
    return CoverageValidation(not errors, _sorted_unique(errors), expected_hash)


def slots_from_content_blocks(
    content_blocks: Any,
    *,
    default_contract_hash: str = "",
) -> tuple[ContentSlot, ...]:
    """Adapt new A-plan blocks without inventing legacy block identities.

    An old plan without content_blocks stays read-only: callers receive a typed
    incompatibility instead of a synthesized, position-based ledger.
    """

    if content_blocks is None:
        raise CoverageError("LEGACY_CONTENT_BLOCKS_UNSUPPORTED", status=409)
    if isinstance(content_blocks, Mapping):
        raise CoverageError("CONTENT_BLOCKS_CONTAINER_INVALID")
    try:
        blocks = tuple(content_blocks)
    except TypeError as exc:
        raise CoverageError("CONTENT_BLOCKS_CONTAINER_INVALID") from exc
    if not blocks:
        raise CoverageError("CONTENT_BLOCKS_EMPTY")

    slots: list[ContentSlot] = []
    for sequence, block in enumerate(blocks):
        if not isinstance(block, Mapping):
            raise CoverageError("CONTENT_BLOCK_INVALID", sequence=sequence)
        slot_id = block.get("slot_id") or block.get("block_id")
        unit_id = block.get("unit_id")
        expected_section_ids = tuple(block.get("expected_section_ids") or block.get("required_section_ids") or ())
        expected_item_ids = tuple(block.get("expected_item_ids") or block.get("item_ids") or ())
        required_count = block.get("required_count")
        if required_count is None:
            required_count = max(1, len(set(expected_section_ids) | set(expected_item_ids)))
        slots.append(ContentSlot(
            slot_id=slot_id,
            unit_id=unit_id,
            section_id=str(block.get("section_id") or ""),
            required_kind=str(block.get("required_kind") or ("section" if expected_section_ids else "item")),
            required_count=int(required_count),
            expected_item_ids=expected_item_ids,
            expected_section_ids=expected_section_ids,
            contract_hash=str(block.get("contract_hash") or default_contract_hash),
            question_type=block.get("question_type"),
            difficulty=block.get("difficulty"),
            output_tokens_hint=block.get("output_tokens_hint"),
            sequence=int(block.get("sequence", sequence)),
        ))
    return _normalize_requested(slots)


@dataclass(frozen=True)
class AssemblyResult:
    status: str
    failure_code: str | None
    artifact: dict[str, Any] | None
    ledger: CoverageLedger
    accepted_batch_ids: tuple[str, ...]
    issues: tuple[CoverageIssue, ...]
    assembly_hash: str
    final: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "failure_code": self.failure_code,
            "artifact": self.artifact,
            "ledger": self.ledger.to_dict(),
            "accepted_batch_ids": list(self.accepted_batch_ids),
            "issues": [issue.to_dict() for issue in self.issues],
            "assembly_hash": self.assembly_hash,
            "final": False,
        }


def _assembly_failure_code(ledger: CoverageLedger) -> str:
    codes = {issue.code for issue in ledger.unknown}
    if OUTPUT_TRUNCATED in codes:
        return OUTPUT_TRUNCATED
    if any(code.startswith("UNKNOWN_SCHEMA") for code in codes):
        return OUTPUT_SCHEMA_REJECTED
    identity_codes = {
        "UNKNOWN_SLOT_ID",
        "UNKNOWN_IDENTITY_NOT_VALIDATED",
        "OBSERVATION_OUTSIDE_BATCH",
        "CROSS_UNIT",
        "CROSS_BATCH_IDENTITY",
        "EXTRA_ITEM_ID",
        "EXTRA_SECTION_ID",
        "MISSING_OBSERVATION_IDENTITY",
        "DUPLICATE_IDENTITY",
        "QUESTION_TYPE_DRIFT",
        "DIFFICULTY_DRIFT",
    }
    if codes & identity_codes or ledger.duplicate:
        return OUTPUT_IDENTITY_REJECTED
    return OUTPUT_COVERAGE_INCOMPLETE


def assemble_accepted_batches(
    ledger: CoverageLedger,
    batches: Sequence[BatchSubmission],
) -> AssemblyResult:
    """Assemble coverage-complete observations in frozen slot order.

    The result is never a final product artifact. Even accepted means only
    that coverage is complete and still requires normal quality/delivery gates.
    """

    validation = validate_coverage_ledger(ledger, batches=batches)
    all_issues = _sorted_unique((*ledger.missing, *ledger.duplicate, *ledger.unknown))
    if not validation.valid:
        errors = _sorted_unique((*all_issues, *validation.errors))
        hash_value = stable_digest({
            "ledger_hash": ledger.ledger_hash,
            "status": "coverage_incomplete",
            "failure_code": OUTPUT_LEDGER_INVALID,
            "errors": [error.to_dict() for error in errors],
        })
        return AssemblyResult(
            status="coverage_incomplete",
            failure_code=OUTPUT_LEDGER_INVALID,
            artifact=None,
            ledger=ledger,
            accepted_batch_ids=ledger.accepted_batches,
            issues=errors,
            assembly_hash=hash_value,
        )

    if not ledger.accepted:
        failure_code = _assembly_failure_code(ledger)
        status = "output_truncated" if failure_code == OUTPUT_TRUNCATED else (
            "identity_rejected" if failure_code == OUTPUT_IDENTITY_REJECTED else (
                "schema_rejected" if failure_code == OUTPUT_SCHEMA_REJECTED else "coverage_incomplete"
            )
        )
        hash_value = stable_digest({
            "ledger_hash": ledger.ledger_hash,
            "status": status,
            "failure_code": failure_code,
            "issues": [issue.to_dict() for issue in all_issues],
        })
        return AssemblyResult(
            status=status,
            failure_code=failure_code,
            artifact=None,
            ledger=ledger,
            accepted_batch_ids=ledger.accepted_batches,
            issues=all_issues,
            assembly_hash=hash_value,
        )

    submissions = tuple(sorted(batches, key=lambda item: item.sort_key))
    by_batch = {submission.batch_id: submission for submission in submissions}
    slot_order = {slot.slot_id: index for index, slot in enumerate(ledger.requested)}
    entries: list[dict[str, Any]] = []
    for slot in ledger.requested:
        slot_observations: list[tuple[BatchSubmission, BatchObservation]] = []
        for batch_id in ledger.accepted_batches:
            submission = by_batch[batch_id]
            for observation in submission.observations:
                if observation.slot_id == slot.slot_id:
                    slot_observations.append((submission, observation))
        slot_observations.sort(key=lambda pair: (
            pair[1].section_ids,
            pair[1].item_ids,
            pair[1].content_hash or "",
            pair[0].batch_id,
        ))
        for submission, observation in slot_observations:
            entries.append({
                "slot_id": slot.slot_id,
                "unit_id": slot.unit_id,
                "section_id": slot.section_id,
                "required_kind": slot.required_kind,
                "question_type": slot.question_type,
                "difficulty": slot.difficulty,
                "batch_id": submission.batch_id,
                "item_ids": list(observation.item_ids),
                "section_ids": list(observation.section_ids),
                "content_hash": observation.content_hash,
                "content": deepcopy(observation.payload),
            })
    entries.sort(key=lambda entry: (
        slot_order[entry["slot_id"]],
        tuple(entry["section_ids"]),
        tuple(entry["item_ids"]),
        entry["batch_id"],
        entry["content_hash"] or "",
    ))
    artifact = {
        "schema": ASSEMBLY_SCHEMA,
        "ledger_hash": ledger.ledger_hash,
        "artifact_state": "coverage_complete_draft",
        "requires_quality_gate": True,
        "entries": entries,
    }
    assembly_hash = stable_digest(artifact)
    return AssemblyResult(
        status="accepted",
        failure_code=None,
        artifact=artifact,
        ledger=ledger,
        accepted_batch_ids=ledger.accepted_batches,
        issues=(),
        assembly_hash=assembly_hash,
    )
