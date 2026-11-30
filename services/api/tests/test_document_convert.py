"""Isolated converter tests for DOCX, PPTX, and text PDF fixtures."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "conversion"
POLICY = {
    "disk_reserve_bytes": 0,
    "temp_quota_bytes": 32 * 1024 * 1024,
    "extractor_memory_bytes": 512 * 1024 * 1024,
    "extractor_timeout_seconds": 30,
    "max_extract_workers": 1,
    "max_expanded_bytes": 16 * 1024 * 1024,
    "max_archive_entries": 1000,
    "ingress_body_policy": "stream",
    "cancel_grace_seconds": 2,
    "policy_version": "test-convert.v1",
    "chunk_bytes": 4096,
    "max_slides": 200,
    "max_pdf_pages": 200,
    "max_assets": 50,
    "max_asset_bytes": 2 * 1024 * 1024,
    "max_total_asset_bytes": 8 * 1024 * 1024,
}


def convert(tmp_path: Path, name: str, **overrides):
    from app.v2.materials import extract_document

    policy = dict(POLICY, **overrides)
    return extract_document((FIXTURES / name).read_bytes(), Path(name).suffix, policy, tmp_path)


def test_docx_normal_keeps_heading_table_and_image(tmp_path):
    from app.v2.storage import BlobStore

    result = convert(tmp_path, "docx_normal.docx")
    assert "## 第一部分 基础" in result["markdown"]
    assert "### 小节 数据" in result["markdown"]
    assert "| 名称 | 值 |" in result["markdown"]
    assert "![图片](" in result["markdown"]
    assert len(result["segments"]) == 5
    assert "SINGLE_TOP_LEVEL_STRUCTURE" in result["warnings"]
    assert len(result["assets"]) == 1
    asset = result["assets"][0]
    assert asset["status"] == "stored" and asset["media_type"] == "image/png"
    assert BlobStore(tmp_path).get(asset["blob_hash"]).startswith(b"\x89PNG\r\n\x1a\n")


def test_docx_without_headings_is_explicitly_warned(tmp_path):
    result = convert(tmp_path, "docx_no_heading.docx")
    assert "只有正文，没有标题。" in result["markdown"]
    assert not re.search(r"^## ", result["markdown"], re.MULTILINE)
    assert "NO_HEADING_STRUCTURE" in result["warnings"]


def test_docx_formula_is_not_fabricated(tmp_path):
    result = convert(tmp_path, "docx_formula.docx")
    assert "公式未转换（原文件 OMML）" in result["markdown"]
    assert "FORMULA_CONVERSION_UNSUPPORTED" in result["warnings"]


def test_docx_ancillary_parts_and_notes_are_preserved(tmp_path):
    result = convert(tmp_path, "docx_ancillary.docx")
    assert "正文脚注锚点[注释 1]" in result["markdown"]
    assert "正文尾注锚点[注释 2]" in result["markdown"]
    assert "**页眉" in result["markdown"] and "页眉内容" in result["markdown"]
    assert "**页脚" in result["markdown"] and "页脚内容" in result["markdown"]
    assert "**脚注" in result["markdown"] and "脚注内容" in result["markdown"]
    assert "**尾注" in result["markdown"] and "尾注内容" in result["markdown"]
    assert any("docx:footnotes.xml:paragraph:" in segment["locator"] for segment in result["segments"])
    assert "DOCX_NESTED_TABLE_FLATTENED" in result["warnings"]


def test_docx_missing_image_relationship_warns_instead_of_silently_dropping(tmp_path):
    result = convert(tmp_path, "docx_missing_image_rel.docx")
    assert "DOCX_IMAGE_RELATION_MISSING" in result["warnings"]


def test_pptx_by_section_does_not_turn_40_slides_into_40_units(tmp_path):
    result = convert(tmp_path, "pptx_sectioned_40.pptx")
    h2 = [line for line in result["markdown"].splitlines() if line.startswith("## ")]
    assert h2 == ["## 第一节", "## 第二节"]
    assert "第 40 页" in result["markdown"]
    assert len(result["segments"]) == 40
    assert len(result["assets"]) == 1
    assert "PPTX_NOTES_DROPPED" in result["warnings"]
    assert "NO_HEADING_STRUCTURE" not in result["warnings"]


def test_pptx_without_sections_keeps_document_and_warns(tmp_path):
    result = convert(tmp_path, "pptx_no_section.pptx")
    assert "第 1 页 · 起始" in result["markdown"]
    assert "NO_SECTION_STRUCTURE" in result["warnings"]
    assert "NO_HEADING_STRUCTURE" in result["warnings"]


def test_pptx_table_and_image_are_preserved(tmp_path):
    result = convert(tmp_path, "pptx_table_image.pptx")
    assert "| 名称 | 值 |" in result["markdown"]
    assert "![图片](" in result["markdown"]
    assert len(result["assets"]) == 1
    assert "PPTX_SLIDE_TITLES_MISSING" in result["warnings"]


def test_pdf_text_uses_pymupdf4llm_and_produces_h2(tmp_path):
    result = convert(tmp_path, "pdf_text.pdf")
    assert "## Part One Foundation" in result["markdown"]
    assert "## Part Two Method" in result["markdown"]
    assert len(result["segments"]) == 2
    assert result["warnings"] == []


def test_pdf_without_headings_is_explicitly_warned(tmp_path):
    result = convert(tmp_path, "pdf_no_heading.pdf")
    assert "Plain paragraph without a heading." in result["markdown"]
    assert "NO_HEADING_STRUCTURE" in result["warnings"]


def test_pdf_image_is_written_to_assets_not_stdout(tmp_path):
    result = convert(tmp_path, "pdf_image.pdf")
    assert result["assets"] and result["assets"][0]["status"] == "stored"
    assert "![](" in result["markdown"]
    assert not any("\\x89PNG" in str(value) for value in result.values())


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("docx_broken.docx", "DOCUMENT_CONTAINER_INVALID"),
        ("pptx_broken.pptx", "DOCUMENT_CONTAINER_INVALID"),
        ("pdf_broken.pdf", "PDF_INVALID"),
        ("pdf_encrypted.pdf", "PDF_ENCRYPTED"),
        ("pdf_scanned.pdf", "PDF_OCR_REQUIRED"),
    ],
)
def test_corrupt_encrypted_and_scanned_documents_fail_explicitly(tmp_path, name, code):
    from app.v2.contracts import DomainError

    with pytest.raises(DomainError) as raised:
        convert(tmp_path, name)
    assert raised.value.code == code


@pytest.mark.parametrize(
    ("name", "overrides", "code"),
    [
        ("pptx_sectioned_40.pptx", {"max_slides": 1}, "PPTX_SLIDE_LIMIT"),
        ("pdf_text.pdf", {"max_pdf_pages": 1}, "PDF_PAGE_LIMIT"),
        ("docx_normal.docx", {"max_asset_bytes": 1}, "ASSET_SIZE_LIMIT"),
    ],
)
def test_conversion_limits_fail_closed(tmp_path, name, overrides, code):
    from app.v2.contracts import DomainError

    with pytest.raises(DomainError) as raised:
        convert(tmp_path, name, **overrides)
    assert raised.value.code == code