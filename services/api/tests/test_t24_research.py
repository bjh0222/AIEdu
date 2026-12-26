"""Source occurrences, decisions and literal evidence are separate identities."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.v2.contracts import DomainError, sha
from test_research_observations import sample


def test_screening_decides_once_per_id_and_preserves_each_occurrence():
    from app.v2.rubric_research import unique_research_candidates, validate_research_screening
    rows = [{"candidate_id": str(i), "title": "Shared title", "version": i} for i in range(36)]
    rows.append(rows[0] | {"query": "another index"})
    decisions = [{"candidate_id": str(i), "decision": "include", "reason": "relevant"} for i in range(36)]
    for inputs in (rows, rows[::-1]):
        before = deepcopy(inputs)
        candidates = unique_research_candidates(inputs)
        assert inputs == before and len(inputs) == 37 and len(candidates) == 36
        assert validate_research_screening(candidates, decisions[::-1]) == decisions[::-1]
        for invalid in (decisions[1:], decisions + [decisions[0] | {"decision": "exclude"}],
                        decisions[1:] + [decisions[0] | {"candidate_id": "extra"}],
                        decisions[1:] + [decisions[0] | {"candidate_id": []}]):
            with pytest.raises(DomainError, match="RESEARCH_SCREENING_INCOMPLETE"):
                validate_research_screening(candidates, invalid)


@pytest.mark.parametrize("wrapped", [True, False])
def test_single_dimension_requires_exact_identity(sample, wrapped):
    from app.v2.research_observations import bind_batch
    unit, dims, output = sample
    row = output["dimensions"][0]
    for identity in ("conditions", None, "other"):
        value = row | {"dimension_id": identity}
        envelope = {"dimensions": value} if wrapped else value
        before = deepcopy(envelope)
        result = bind_batch(envelope, dims, unit)
        assert envelope == before
        assert (result["status"] == "completed") == (identity == "conditions")
        assert bind_batch(envelope, dims + [{"dimension_id": "second"}], unit)["status"] == "incomplete"


def test_literal_quote_retains_unicode_and_cross_page_locator():
    from app.v2.research_reports import hit_from_raw, suffices
    need = SimpleNamespace(field_path="rule", scope="fixture", required_evidence_level="full_text",
                           sufficiency_rule="best_available")
    quote = "Ａ\\path\f第二页"
    raw = {"source_id": "doc", "quote": quote, "locator": "pages:1-2", "statement": "fixture",
           "evidence_level": "full_text", "scope": "fixture"}
    ref = hit_from_raw(raw, need)["evidence"]
    assert (ref.quote, ref.quote_hash, ref.locator) == (quote, sha(quote), "pages:1-2")
    for nested in ({"quote": "A\\path\f第二页"}, {"quote": quote, "source_id": "other"},
                   {"quote": quote, "quote_hash": "0" * 64}):
        hit = hit_from_raw(raw | {"evidence": nested}, need)
        assert hit["conflicted"] and not suffices([hit], need)
    assert not suffices([], need)
