"""Reading-guide chapters must receive bounded verifiable source excerpts."""
import pytest

from app.v2.contracts import sha


SOURCE = """# 第二卷七篇正文

## 反对自由主义

XHTML 定位：`OEBPS/Text/Section0303.xhtml`

我们主张积极的思想斗争，因为它是达到党内和革命团体内的团结使之利于战斗的武器。

## 下一篇

不属于当前单元的正文。
"""


def test_source_section_excerpt_is_exact_and_fail_closed():
    from app.v2.contracts import DomainError
    from app.v2.materials import source_section_excerpt

    excerpt = source_section_excerpt(SOURCE, "反对自由主义")
    assert excerpt["text"].startswith("## 反对自由主义")
    assert "Section0303.xhtml" in excerpt["text"]
    assert "我们主张积极的思想斗争" in excerpt["text"]
    assert "不属于当前单元的正文" not in excerpt["text"]
    assert excerpt["sha256"] == sha(excerpt["text"].encode("utf-8"))

    with pytest.raises(DomainError, match="READING_SOURCE_UNIT_UNBOUND"):
        source_section_excerpt(SOURCE, "不存在的篇目")


def test_reading_source_material_chunks_ground_chapter_in_planning_only_mode(monkeypatch):
    from app.v2 import worker
    from app.v2.materials import MATERIAL_INJECTION_POLICY

    class Store:
        def get(self, digest):
            assert digest == sha(SOURCE.encode("utf-8"))
            return SOURCE.encode("utf-8")

    monkeypatch.setattr(worker, "BlobStore", lambda: Store())
    planned = {
        "unit_id": "u1",
        "title": "反对自由主义",
        "artifact_role": "chapter",
        "output_design": {"mode": "reading"},
        "material_chunk_ids": [],
    }
    materials = [{
        "source_id": "m1",
        "extracted_hash": sha(SOURCE.encode("utf-8")),
        "chunks": [],
    }]
    chunks = worker.reading_source_material_chunks(planned, materials)
    assert len(chunks) == 1
    assert chunks[0]["source_id"] == "m1"
    assert "Section0303.xhtml" in chunks[0]["text"]
    assert chunks[0]["source_locator"].startswith("text:")

    monkeypatch.setattr(worker, "context_for_unit", lambda context, planned: {})
    payload = worker.generation_user_payload(
        {"context": {"context_hash": "ctx"}, "plan": {"blueprint": None, "teaching_arrangement": None}},
        planned,
        [],
        chunks,
        material_policy=MATERIAL_INJECTION_POLICY,
    )
    assert payload["material_access_policy"] == "reading_source_excerpt.v1"
    assert payload["material_chunks"][0]["sha256"] == chunks[0]["sha256"]
    assert payload["plan_is_authoritative"] is True


def test_reading_source_material_chunks_require_a_bound_material(monkeypatch):
    from app.v2 import worker
    from app.v2.contracts import DomainError

    planned = {
        "unit_id": "u1",
        "title": "反对自由主义",
        "artifact_role": "chapter",
        "output_design": {"mode": "reading"},
    }
    with pytest.raises(DomainError, match="READING_SOURCE_REQUIRED"):
        worker.reading_source_material_chunks(planned, [])
