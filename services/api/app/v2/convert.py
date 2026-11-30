"""Deterministic OOXML/PDF to Markdown conversion for the isolated extractor.

This module is imported inside ``extractor_runner.py``.  It deliberately has no
application, database, network, or model imports.  Images are written only to
the request-owned ``assets_dir``; the subprocess stdout receives metadata only.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from defusedxml import ElementTree as ET

CONVERTER_VERSION = "aiedu-format-converter.v1"
ASSET_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
OFFICE_DOCUMENT_REL = "/officeDocument"
HEADER_REL = "/header"
FOOTER_REL = "/footer"
FOOTNOTES_REL = "/footnotes"
ENDNOTES_REL = "/endnotes"
IMAGE_RE = re.compile(r"!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
ATX_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


class ConversionError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _local(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _elements(parent, name: str):
    return [element for element in parent.iter() if _local(element.tag) == name]


def _children(parent, name: str):
    return [element for element in list(parent) if _local(element.tag) == name]


def _children_through(parent, name: str, wrappers: set[str]):
    result = []
    for child in list(parent):
        local = _local(child.tag)
        if local == name:
            result.append(child)
        elif local in wrappers:
            result.extend(_children_through(child, name, wrappers))
    return result


def _first(parent, name: str):
    return next((element for element in parent.iter() if _local(element.tag) == name), None)


def _attr(element, name: str, namespace: str | None = None):
    if element is None:
        return None
    if namespace is not None:
        value = element.get(f"{{{namespace}}}{name}")
        if value is not None:
            return value
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return None


def _xml(archive: zipfile.ZipFile, name: str):
    try:
        return ET.fromstring(archive.read(name))
    except KeyError:
        raise ConversionError("DOCUMENT_CONTAINER_INVALID") from None


def _archive_path(base: str, target: str) -> str:
    """Resolve an OOXML relationship target without allowing archive escape."""
    target = unquote(urlsplit(target).path).replace("\\", "/")
    if not target or target.startswith("/") or ":" in target or "\\" in target:
        raise ConversionError("UNSAFE_ARCHIVE_ENTRY")
    parts = [part for part in PurePosixPath(base).parts if part not in {"", "."}]
    for part in PurePosixPath(target).parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                raise ConversionError("UNSAFE_ARCHIVE_ENTRY")
            parts.pop()
        else:
            parts.append(part)
    if not parts:
        raise ConversionError("UNSAFE_ARCHIVE_ENTRY")
    return "/".join(parts)


def _relationships(archive: zipfile.ZipFile, rel_name: str, base: str) -> dict[str, dict]:
    if rel_name not in archive.namelist():
        return {}
    root = _xml(archive, rel_name)
    result: dict[str, dict] = {}
    for element in _elements(root, "Relationship"):
        rel_id = _attr(element, "Id")
        target = _attr(element, "Target")
        if not rel_id or not target:
            continue
        mode = _attr(element, "TargetMode") or "Internal"
        if mode.lower() == "external":
            continue
        result[rel_id] = {
            "target": _archive_path(base, target),
            "type": _attr(element, "Type") or "",
        }
    return result


def _clean_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"[\t ]+\n", "\n", value)
    value = re.sub(r"[ \t]{2,}", " ", value)
    return value.strip()


def _heading_line(level: int, text: str) -> str:
    text = _clean_text(text).replace("\n", " ")
    return "#" * max(2, min(4, level)) + " " + text


def _markdown_alt(value: str) -> str:
    return re.sub(r"[\[\]\n]", " ", value or "图片").strip() or "图片"


class AssetStore:
    def __init__(self, root: Path, policy: dict):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.policy = policy
        self.max_assets = max(1, int(policy.get("max_assets", 200) or 200))
        self.max_asset_bytes = max(1, int(policy.get("max_asset_bytes", 8 * 1024 * 1024) or 8 * 1024 * 1024))
        self.max_total_bytes = max(1, int(policy.get("max_total_asset_bytes", 64 * 1024 * 1024) or 64 * 1024 * 1024))
        self.assets: list[dict] = []
        self.by_hash: dict[str, dict] = {}
        self.total_bytes = 0

    def add(self, data: bytes, suffix: str, hint: str = "") -> dict | None:
        suffix = suffix.lower()
        if suffix == ".jpe":
            suffix = ".jpeg"
        media_type = ASSET_MEDIA_TYPES.get(suffix)
        if not media_type:
            return None
        if len(data) > self.max_asset_bytes:
            raise ConversionError("ASSET_SIZE_LIMIT")
        if len(self.assets) >= self.max_assets:
            raise ConversionError("ASSET_COUNT_LIMIT")
        digest = hashlib.sha256(data).hexdigest()
        existing = self.by_hash.get(digest)
        if existing is not None:
            return existing
        if self.total_bytes + len(data) > self.max_total_bytes:
            raise ConversionError("ASSET_TOTAL_LIMIT")
        filename = f"image-{digest[:16]}{suffix}"
        (self.root / filename).write_bytes(data)
        item = {
            "original_ref": filename,
            "relative_path": filename,
            "filename": filename,
            "sha256": digest,
            "media_type": media_type,
            "bytes": len(data),
            "source_hint": hint[:200],
        }
        self.assets.append(item)
        self.by_hash[digest] = item
        self.total_bytes += len(data)
        return item

    def add_archive(self, archive: zipfile.ZipFile, target: str, hint: str = "") -> dict | None:
        if target not in archive.namelist():
            return None
        suffix = PurePosixPath(target).suffix.lower()
        data = archive.read(target)
        item = self.add(data, suffix, hint)
        if item is None:
            # A visible warning is added by the caller when it sees None.
            return None
        return item

    def scan_existing(self) -> dict[str, dict]:
        """Register files produced by PyMuPDF and return old-name -> metadata."""
        mapping: dict[str, dict] = {}
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            try:
                relative = path.relative_to(self.root).as_posix()
            except ValueError:
                continue
            item = self.add(path.read_bytes(), path.suffix, relative)
            if item is not None:
                mapping[relative] = item
                mapping[path.name] = item
        return mapping


def _docx_styles(archive: zipfile.ZipFile, name: str = "word/styles.xml") -> dict[str, str]:
    if name not in archive.namelist():
        return {}
    root = _xml(archive, name)
    styles: dict[str, str] = {}
    for style in _elements(root, "style"):
        style_id = _attr(style, "styleId")
        name = _first(style, "name")
        if style_id:
            styles[style_id] = _attr(name, "val") or style_id
    return styles


def _docx_heading_level(paragraph, styles: dict[str, str]) -> int | None:
    style = _first(paragraph, "pStyle")
    if style is not None:
        style_id = _attr(style, "val") or ""
        label = styles.get(style_id, style_id)
        normalized = re.sub(r"\s+", " ", label.lower()).strip()
        match = re.search(r"(?:heading|标题)\s*([1-6])", normalized, re.I)
        if match:
            return min(4, int(match.group(1)) + 1)
        if normalized in {"title", "标题"}:
            return 2
    outline = _first(paragraph, "outlineLvl")
    if outline is not None:
        try:
            return min(4, int(_attr(outline, "val") or "0") + 2)
        except ValueError:
            pass
    return None


def _docx_images_in(element, archive: zipfile.ZipFile, rels: dict[str, dict], assets: AssetStore, warnings: list[str]) -> list[dict]:
    images: list[dict] = []
    seen: set[str] = set()
    for ref in element.iter():
        if _local(ref.tag) not in {"blip", "imagedata"}:
            continue
        rel_id = _attr(ref, "embed", REL_NS) or _attr(ref, "id", REL_NS)
        relation = rels.get(rel_id or "")
        if not relation:
            warnings.append("DOCX_IMAGE_RELATION_MISSING")
            continue
        target = relation["target"]
        if target in seen:
            continue
        seen.add(target)
        if PurePosixPath(target).suffix.lower() not in ASSET_MEDIA_TYPES:
            warnings.append("UNSUPPORTED_IMAGE_FORMAT")
            continue
        item = assets.add_archive(archive, target, target)
        if item is None:
            warnings.append("DOCX_IMAGE_ASSET_MISSING" if target not in archive.namelist() else "UNSUPPORTED_IMAGE_FORMAT")
        else:
            images.append(item)
    return images


def _docx_paragraph_text(paragraph, archive: zipfile.ZipFile, rels: dict[str, dict], assets: AssetStore, warnings: list[str]):
    parts: list[str] = []
    formula_seen = False
    for element in paragraph.iter():
        name = _local(element.tag)
        if name == "t":
            if not str(element.tag).startswith("{" + MATH_NS + "}"):
                parts.append(element.text or "")
        elif name == "tab":
            parts.append("\t")
        elif name in {"br", "cr"}:
            parts.append("\n")
        elif name == "oMath" and not formula_seen:
            parts.append("\n> 公式未转换（原文件 OMML）")
            warnings.append("FORMULA_CONVERSION_UNSUPPORTED")
            formula_seen = True
        elif name in {"footnoteReference", "endnoteReference"}:
            note_id = _attr(element, "id")
            parts.append(f"[注释 {note_id}]" if note_id else "[注释]")
        elif name == "altChunk":
            warnings.append("DOCX_NON_TEXT_CONTENT_REQUIRES_ADAPTER")
        elif name == "object":
            warnings.append("DOCX_NON_TEXT_CONTENT_REQUIRES_ADAPTER")
    return _clean_text("".join(parts)), _docx_images_in(paragraph, archive, rels, assets, warnings)


def _table_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(1, max(len(row) for row in rows))
    normalized = [[_clean_text(cell).replace("|", "\\|").replace("\n", "<br>") for cell in row] + [""] * (width - len(row)) for row in rows]
    header = normalized[0]
    separator = ["---"] * width
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(separator) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in normalized[1:])
    return "\n".join(lines)


DOCX_WRAPPERS = {"sdt", "sdtContent", "customXml"}


def _docx_cell_content(cell, archive: zipfile.ZipFile, rels: dict[str, dict],
                       assets: AssetStore, warnings: list[str]):
    parts: list[str] = []
    images: list[dict] = []
    for child in list(cell):
        name = _local(child.tag)
        if name == "p":
            text, paragraph_images = _docx_paragraph_text(child, archive, rels, assets, warnings)
            if text:
                parts.append(text)
            images.extend(paragraph_images)
        elif name == "tbl":
            warnings.append("DOCX_NESTED_TABLE_FLATTENED")
            nested_rows, nested_images = _docx_table(child, archive, rels, assets, warnings)
            if nested_rows:
                parts.append("\n".join(" | ".join(row) for row in nested_rows))
            images.extend(nested_images)
        elif name in DOCX_WRAPPERS:
            nested_parts, nested_images = _docx_cell_content(child, archive, rels, assets, warnings)
            parts.extend(nested_parts)
            images.extend(nested_images)
    return parts, images


def _docx_table(table, archive: zipfile.ZipFile, rels: dict[str, dict], assets: AssetStore, warnings: list[str]):
    rows: list[list[str]] = []
    images: list[dict] = []
    for row in _children_through(table, "tr", DOCX_WRAPPERS):
        values: list[str] = []
        for cell in _children_through(row, "tc", DOCX_WRAPPERS):
            cell_parts, cell_images = _docx_cell_content(cell, archive, rels, assets, warnings)
            values.append("\n".join(cell_parts))
            images.extend(cell_images)
        rows.append(values)
    return rows, images


def _docx_main_document(archive: zipfile.ZipFile) -> tuple[str, str]:
    # Minimal OOXML fixtures and older exports may omit package relationships.
    # Keep the conventional main-part fallback, while using OPC relationships
    # whenever the package provides them.
    if "_rels/.rels" not in archive.namelist():
        if "word/document.xml" in archive.namelist():
            return "word/document.xml", "word"
        raise ConversionError("DOCUMENT_CONTAINER_INVALID")
    root = _xml(archive, "_rels/.rels")
    for rel in _elements(root, "Relationship"):
        rel_type = _attr(rel, "Type") or ""
        target = _attr(rel, "Target")
        mode = (_attr(rel, "TargetMode") or "Internal").lower()
        if rel_type.endswith(OFFICE_DOCUMENT_REL) and target and mode != "external":
            path = _archive_path("", target)
            if path not in archive.namelist():
                raise ConversionError("DOCUMENT_CONTAINER_INVALID")
            return path, str(PurePosixPath(path).parent)
    raise ConversionError("DOCUMENT_CONTAINER_INVALID")


def _docx_referenced_parts(archive: zipfile.ZipFile, document_name: str) -> list[tuple[str, str]]:
    """Return only ancillary parts referenced by the main document or its relationships."""
    document_dir = str(PurePosixPath(document_name).parent)
    rel_name = str(PurePosixPath(document_dir) / "_rels" / (PurePosixPath(document_name).name + ".rels"))
    document_rels = _relationships(archive, rel_name, document_dir)
    referenced: list[tuple[str, str]] = []
    seen: set[str] = set()
    for relation in document_rels.values():
        rel_type = relation.get("type", "")
        target = relation.get("target", "")
        if not target or target in seen:
            continue
        if rel_type.endswith(HEADER_REL):
            label = "页眉"
        elif rel_type.endswith(FOOTER_REL):
            label = "页脚"
        elif rel_type.endswith(FOOTNOTES_REL):
            label = "脚注"
        elif rel_type.endswith(ENDNOTES_REL):
            label = "尾注"
        else:
            continue
        if target not in archive.namelist():
            raise ConversionError("DOCUMENT_CONTAINER_INVALID")
        referenced.append((target, label))
        seen.add(target)
    return referenced


def _docx_ancillary_parts(archive: zipfile.ZipFile, assets: AssetStore, document_name: str):
    markdown_parts: list[str] = []
    segments: list[dict] = []
    warnings: list[str] = []
    for name, label in _docx_referenced_parts(archive, document_name):
        root = _xml(archive, name)
        path = PurePosixPath(name)
        rels = _relationships(
            archive,
            str(path.parent / "_rels" / (path.name + ".rels")),
            str(path.parent),
        )
        entries: list[str] = []
        paragraphs = _elements(root, "p")
        for number, paragraph in enumerate(paragraphs, 1):
            text, images = _docx_paragraph_text(paragraph, archive, rels, assets, warnings)
            if not text and not images:
                continue
            rendered = []
            if text:
                rendered.append(text)
            rendered.extend(f"![图片]({item['original_ref']})" for item in images)
            entries.append("\n\n".join(rendered))
            plain = text or ("图片：" + "、".join(item["filename"] for item in images))
            segments.append({
                "locator": f"docx:{path.name}:paragraph:{number}",
                "text": plain,
            })
        if any(_local(element.tag) == "tbl" for element in root.iter()):
            warnings.append("DOCX_ANCILLARY_TABLE_FLATTENED")
        if not entries:
            continue
        markdown_parts.append(f"**{label}（{path.name}）**\n\n" + "\n\n".join(entries))
    return "\n\n".join(markdown_parts), segments, warnings


def _docx_blocks(archive: zipfile.ZipFile, policy: dict, assets: AssetStore):
    document_name, document_dir = _docx_main_document(archive)
    rel_name = str(PurePosixPath(document_dir) / "_rels" / (PurePosixPath(document_name).name + ".rels"))
    rels = _relationships(archive, rel_name, document_dir)
    styles_name = str(PurePosixPath(document_dir) / "styles.xml")
    styles = _docx_styles(archive, styles_name)
    root = _xml(archive, document_name)
    body = _first(root, "body")
    blocks = []
    segments = []
    warnings: list[str] = []
    paragraph_number = 0
    table_number = 0

    def visit(parent):
        nonlocal paragraph_number, table_number
        for child in list(parent):
            name = _local(child.tag)
            if name == "p":
                paragraph_number += 1
                text, images = _docx_paragraph_text(child, archive, rels, assets, warnings)
                if text or images:
                    locator = f"docx:paragraph:{paragraph_number}"
                    plain = text or ("图片：" + "、".join(item["filename"] for item in images))
                    segments.append({"locator": locator, "text": plain})
                    blocks.append({"kind": "heading" if _docx_heading_level(child, styles) else "paragraph",
                                   "level": _docx_heading_level(child, styles), "text": text, "images": images})
            elif name == "tbl":
                table_number += 1
                rows, images = _docx_table(child, archive, rels, assets, warnings)
                locator = f"docx:table:{table_number}"
                plain = "\n".join(" | ".join(row) for row in rows) or ("图片：" + "、".join(item["filename"] for item in images))
                if plain:
                    segments.append({"locator": locator, "text": plain})
                    blocks.append({"kind": "table", "rows": rows, "images": images})
            elif name in {"sdt", "sdtContent", "customXml", "body"}:
                visit(child)
            elif name == "altChunk":
                warnings.append("DOCX_NON_TEXT_CONTENT_REQUIRES_ADAPTER")

    if body is not None:
        visit(body)
    ancillary_markdown, ancillary_segments, ancillary_warnings = _docx_ancillary_parts(archive, assets, document_name)
    warnings.extend(ancillary_warnings)
    segments.extend(ancillary_segments)
    rendered_blocks = []
    for block in blocks:
        rendered = _block_markdown(block)
        if rendered:
            rendered_blocks.append(rendered)
    if ancillary_markdown:
        rendered_blocks.append(ancillary_markdown)
    return "\n\n".join(rendered_blocks), segments, warnings


def _block_markdown(block: dict) -> str:
    parts: list[str] = []
    if block["kind"] == "heading":
        parts.append(_heading_line(block.get("level") or 2, block.get("text", "")))
    elif block["kind"] == "table":
        table = _table_markdown(block.get("rows", []))
        if table:
            parts.append(table)
    elif block.get("text"):
        parts.append(block["text"])
    parts.extend(f"![图片]({item['original_ref']})" for item in block.get("images", []))
    return "\n\n".join(part for part in parts if part).strip()


def _pptx_text(paragraphs) -> list[str]:
    result: list[str] = []
    for paragraph in _elements(paragraphs, "p"):
        values: list[str] = []
        for element in paragraph.iter():
            name = _local(element.tag)
            if name == "t":
                values.append(element.text or "")
            elif name == "tab":
                values.append("\t")
            elif name in {"br", "cr"}:
                values.append("\n")
        text = _clean_text("".join(values))
        if text:
            result.append(text)
    return result


def _pptx_title(shape) -> str:
    for ph in _elements(shape, "ph"):
        if (_attr(ph, "type") or "").lower() in {"title", "ctrtitle"}:
            texts = _pptx_text(shape)
            return texts[0] if texts else ""
    return ""


def _pptx_images(element, archive: zipfile.ZipFile, rels: dict[str, dict], assets: AssetStore, warnings: list[str]):
    images: list[dict] = []
    seen: set[str] = set()
    for ref in element.iter():
        if _local(ref.tag) not in {"blip"}:
            continue
        rel_id = _attr(ref, "embed", REL_NS) or _attr(ref, "link", REL_NS)
        if not rel_id:
            continue
        relation = rels.get(rel_id)
        if relation is None:
            warnings.append("PPTX_IMAGE_RELATION_MISSING")
            continue
        target = relation["target"]
        if target in seen:
            continue
        seen.add(target)
        if PurePosixPath(target).suffix.lower() not in ASSET_MEDIA_TYPES:
            warnings.append("UNSUPPORTED_IMAGE_FORMAT")
            continue
        item = assets.add_archive(archive, target, target)
        if item is None:
            warnings.append("PPTX_IMAGE_ASSET_MISSING")
        else:
            images.append(item)
    return images


def _pptx_table(table, warnings: list[str]):
    rows: list[list[str]] = []
    for row in _children(table, "tr"):
        values = []
        for cell in _children(row, "tc"):
            if any(_local(item.tag) == "tbl" for item in cell.iter()):
                warnings.append("PPTX_NESTED_TABLE_FLATTENED")
            values.append(" ".join(_pptx_text(cell)))
        rows.append(values)
    return rows


def _pptx_shape(shape, archive: zipfile.ZipFile, rels: dict[str, dict], assets: AssetStore, warnings: list[str]):
    kind = _local(shape.tag)
    if kind == "sp":
        title = _pptx_title(shape)
        paragraphs = _pptx_text(shape)
        if title:
            paragraphs = [item for item in paragraphs if item != title]
        return {"title": title, "paragraphs": paragraphs, "tables": [], "images": _pptx_images(shape, archive, rels, assets, warnings)}
    if kind == "pic":
        return {"title": "", "paragraphs": [], "tables": [], "images": _pptx_images(shape, archive, rels, assets, warnings)}
    if kind == "graphicFrame":
        if _first(shape, "tbl") is not None:
            return {"title": "", "paragraphs": [], "tables": [_pptx_table(_first(shape, "tbl"), warnings)], "images": []}
        if _first(shape, "chart") is not None:
            warnings.append("CHART_SEMANTICS_UNSUPPORTED")
        if any(_local(item.tag) in {"relIds", "dgm"} for item in shape.iter()):
            warnings.append("SMARTART_UNSUPPORTED")
        return {"title": "", "paragraphs": [], "tables": [], "images": []}
    if kind == "grpSp":
        pieces = [_pptx_shape(child, archive, rels, assets, warnings) for child in list(shape)]
        return {"title": "", "paragraphs": [], "tables": [], "images": []} if not pieces else {
            "title": "", "paragraphs": [p for piece in pieces for p in piece["paragraphs"]],
            "tables": [table for piece in pieces for table in piece["tables"]],
            "images": [image for piece in pieces for image in piece["images"]],
        }
    return None


def _pptx_slide_blocks(archive: zipfile.ZipFile, slide_path: str, assets: AssetStore):
    rel_name = str(PurePosixPath(slide_path).parent / "_rels" / (PurePosixPath(slide_path).name + ".rels"))
    rels = _relationships(archive, rel_name, str(PurePosixPath(slide_path).parent))
    root = _xml(archive, slide_path)
    warnings: list[str] = []
    tree = _first(root, "spTree")
    title = ""
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    images: list[dict] = []
    if tree is not None:
        for child in list(tree):
            piece = _pptx_shape(child, archive, rels, assets, warnings)
            if piece is None:
                continue
            if piece.get("title") and not title:
                title = piece["title"]
            paragraphs.extend(piece.get("paragraphs", []))
            tables.extend(piece.get("tables", []))
            images.extend(piece.get("images", []))
    return title, paragraphs, tables, images, warnings


def _pptx_blocks(archive: zipfile.ZipFile, policy: dict, assets: AssetStore):
    presentation = _xml(archive, "ppt/presentation.xml")
    presentation_rels = _relationships(archive, "ppt/_rels/presentation.xml.rels", "ppt")
    slide_entries = []
    slide_list = _first(presentation, "sldIdLst")
    if slide_list is not None:
        for index, element in enumerate([item for item in list(slide_list) if _local(item.tag) == "sldId"], 1):
            slide_id = _attr(element, "id")
            rel_id = _attr(element, "id", REL_NS)
            relation = presentation_rels.get(rel_id or "")
            if not relation:
                raise ConversionError("PPTX_SLIDE_RELATION_MISSING")
            slide_entries.append({"number": index, "id": slide_id, "path": relation["target"]})
    max_slides = max(1, int(policy.get("max_slides", policy.get("max_archive_entries", 1000)) or 1000))
    if len(slide_entries) > max_slides:
        raise ConversionError("PPTX_SLIDE_LIMIT")
    if not slide_entries:
        raise ConversionError("PPTX_EMPTY")
    sections: list[tuple[str, set[str]]] = []
    for section in _elements(presentation, "section"):
        name = _attr(section, "name") or "未命名章节"
        ids = {_attr(item, "id") or "" for item in _elements(section, "sldId")}
        sections.append((name, ids))
    warnings: list[str] = []
    if not sections:
        warnings.append("NO_SECTION_STRUCTURE")
    if any(name.startswith("ppt/notesSlides/notesSlide") for name in archive.namelist()):
        warnings.append("PPTX_NOTES_DROPPED")
    slides = []
    for entry in slide_entries:
        title, paragraphs, tables, images, slide_warnings = _pptx_slide_blocks(archive, entry["path"], assets)
        warnings.extend(slide_warnings)
        text_parts = [title] if title else []
        text_parts.extend(paragraphs)
        for table in tables:
            text_parts.extend(" | ".join(row) for row in table)
        if not text_parts and images:
            text_parts.append("图片：" + "、".join(image["filename"] for image in images))
        slides.append({**entry, "title": title, "paragraphs": paragraphs, "tables": tables,
                       "images": images, "text": "\n".join(text_parts).strip()})
    missing_titles = [slide["number"] for slide in slides if not slide["title"]]
    if missing_titles:
        warnings.append("PPTX_SLIDE_TITLES_MISSING")
    if sections:
        groups: list[tuple[str, list[dict]]] = []
        used: set[str] = set()
        for name, ids in sections:
            grouped = [slide for slide in slides if slide["id"] in ids]
            if grouped:
                groups.append((name, grouped))
                used.update(slide["id"] for slide in grouped)
        leftovers = [slide for slide in slides if slide["id"] not in used]
        if leftovers:
            groups.append(("未分节", leftovers))
            warnings.append("PPTX_UNSECTIONED_SLIDES")
    else:
        groups = [(None, slides)]
    markdown_parts: list[str] = []
    segments: list[dict] = []
    for section_name, grouped in groups:
        if section_name:
            markdown_parts.append(_heading_line(2, section_name))
        for slide in grouped:
            page_label = f"第 {slide['number']} 页"
            slide_title = f"{page_label} · {slide['title']}" if slide["title"] else page_label
            # Slide titles are content, not chapters. In by-section mode only
            # presentation sections become H2 units for external import.
            markdown_parts.append(slide_title)
            if slide["paragraphs"]:
                markdown_parts.extend(slide["paragraphs"])
            for table in slide["tables"]:
                table_text = _table_markdown(table)
                if table_text:
                    markdown_parts.append(table_text)
            markdown_parts.extend(f"![图片]({image['original_ref']})" for image in slide["images"])
            segments.append({"locator": f"pptx:slide:{slide['number']}", "text": slide["text"] or slide_title})
    return "\n\n".join(part for part in markdown_parts if part), segments, warnings


def _pdf_preflight(path: Path, policy: dict) -> list[str]:
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path))
    except Exception:
        raise ConversionError("PDF_INVALID") from None
    if reader.is_encrypted:
        raise ConversionError("PDF_ENCRYPTED")
    max_pages = max(1, int(policy.get("max_pdf_pages", policy.get("max_archive_entries", 1000)) or 1000))
    if len(reader.pages) > max_pages:
        raise ConversionError("PDF_PAGE_LIMIT")
    pages = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if not text.strip():
            raise ConversionError("PDF_OCR_REQUIRED")
        pages.append(text)
    if not pages:
        raise ConversionError("PDF_EMPTY")
    return pages


def _shift_pdf_headings(markdown: str) -> str:
    lines = markdown.splitlines()
    shifted = []
    for line in lines:
        match = ATX_RE.match(line)
        if match:
            level = min(6, len(match.group(1)) + 1)
            shifted.append("#" * level + " " + match.group(2))
        else:
            shifted.append(line)
    return "\n".join(shifted)


def _rewrite_pdf_assets(markdown: str, mapping: dict[str, dict], warnings: list[str]) -> str:
    def replacement(match):
        alt, ref = match.group(1), match.group(2)
        url = urlsplit(ref)
        key = url.path.replace("\\", "/")
        item = mapping.get(key) or mapping.get(PurePosixPath(key).name)
        if item is None:
            warnings.append("PDF_IMAGE_ASSET_MISSING")
            return match.group(0)
        return f"![{alt}]({item['original_ref']})"

    return IMAGE_RE.sub(replacement, markdown)


def _pdf_blocks(path: Path, policy: dict, assets: AssetStore):
    pages = _pdf_preflight(path, policy)
    warnings: list[str] = []
    try:
        import pymupdf4llm
        result = pymupdf4llm.to_markdown(
            str(path), page_chunks=True, write_images=True, embed_images=False,
            use_ocr=False, image_path=str(assets.root),
        )
        chunks = result if isinstance(result, list) else [result]
        markdown_parts = []
        for chunk in chunks:
            if isinstance(chunk, dict):
                value = chunk.get("text") or ""
            else:
                value = str(chunk)
            if value.strip():
                markdown_parts.append(value.strip())
        markdown = "\n\n".join(markdown_parts)
        if not markdown.strip():
            raise RuntimeError("empty conversion")
        markdown = _shift_pdf_headings(markdown)
        mapping = assets.scan_existing()
        markdown = _rewrite_pdf_assets(markdown, mapping, warnings)
    except Exception as exc:
        if isinstance(exc, ConversionError):
            raise
        warnings.append("PDF_MARKDOWN_FALLBACK")
        markdown = "\n\n".join(pages)
    segments = [{"locator": f"pdf:page:{index}", "text": text} for index, text in enumerate(pages, 1)]
    return markdown, segments, warnings


def _demote_headings(markdown: str, keep_level: int | None = None) -> str:
    lines = markdown.splitlines()
    output = []
    in_fence = False
    fence = ""
    for line in lines:
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            if not in_fence:
                in_fence, fence = True, marker.group(1)
            elif marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                in_fence = False
            output.append(line)
            continue
        match = None if in_fence else ATX_RE.match(line)
        if not match:
            output.append(line)
            continue
        level = len(match.group(1))
        if keep_level is not None and level == keep_level:
            output.append(line)
        elif level >= 2:
            output.append(match.group(2))
        else:
            output.append(line)
    return "\n".join(output)


def _normalise_structure(markdown: str, warnings: list[str]) -> str:
    lines = markdown.splitlines()
    in_fence = False
    fence = ""
    h1 = h2 = 0
    for line in lines:
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            if not in_fence:
                in_fence, fence = True, marker.group(1)
            elif marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                in_fence = False
            continue
        if in_fence:
            continue
        match = ATX_RE.match(line)
        if match:
            h1 += len(match.group(1)) == 1
            h2 += len(match.group(1)) == 2
    if h2 == 0 and h1:
        converted: list[str] = []
        in_fence = False
        fence = ""
        for line in lines:
            marker = re.match(r"^\s*(`{3,}|~{3,})", line)
            if marker:
                if not in_fence:
                    in_fence, fence = True, marker.group(1)
                elif marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                    in_fence = False
                converted.append(line)
                continue
            match = None if in_fence else ATX_RE.match(line)
            if match and len(match.group(1)) == 1:
                converted.append("## " + match.group(2))
            else:
                converted.append(line)
        markdown = "\n".join(converted)
        h2 = h1
    if h2 >= 2:
        return markdown.strip()
    if h2 == 1:
        warnings.append("SINGLE_TOP_LEVEL_STRUCTURE")
        return markdown.strip()
    warnings.append("NO_HEADING_STRUCTURE")
    return _demote_headings(markdown).strip()


def convert_document(path: Path, suffix: str, policy: dict, assets_dir: Path,
                     archive: zipfile.ZipFile | None = None):
    suffix = suffix.lower()
    assets = AssetStore(Path(assets_dir), policy)
    warnings: list[str] = []
    if suffix == ".docx":
        markdown, segments, format_warnings = _docx_blocks(archive, policy, assets)
    elif suffix == ".pptx":
        markdown, segments, format_warnings = _pptx_blocks(archive, policy, assets)
    elif suffix == ".pdf":
        markdown, segments, format_warnings = _pdf_blocks(Path(path), policy, assets)
    else:
        raise ConversionError("UNSUPPORTED_CONVERSION_FORMAT")
    warnings.extend(format_warnings)
    if not markdown.strip() and not segments:
        raise ConversionError("EMPTY_DOCUMENT")
    markdown = _normalise_structure(markdown, warnings)
    text = "\n\n".join(segment["text"] for segment in segments if segment.get("text", "").strip()).strip()
    if not text and markdown.strip():
        text = markdown
    if not text.strip():
        raise ConversionError("EMPTY_DOCUMENT")
    unique_warnings = list(dict.fromkeys(warnings))
    return {
        "markdown": markdown,
        "text": text,
        "segments": segments,
        "assets": assets.assets,
        "warnings": unique_warnings,
        "converter_version": CONVERTER_VERSION,
        "extractor_version": CONVERTER_VERSION,
    }
