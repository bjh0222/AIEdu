"""Untrusted DOCUMENT parser, not a command execution sandbox. No application/DB import.

The parent supplies only its owned staging path and an operator-owned resource policy.
DOCX/PPTX/EPUB XML is defused; archive contents are never extracted to filesystem.
Converted images are written only to the request-owned assets directory and are
returned as metadata, never as stdout bytes.
"""
from __future__ import annotations

import json
import os
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath


class ExtractionError(Exception):
    pass


def checked_archive(path, policy):
    archive = zipfile.ZipFile(path)
    entries = archive.infolist()
    if len(entries) > policy["max_archive_entries"]:
        raise ExtractionError("ARCHIVE_ENTRY_LIMIT")
    total = 0
    for entry in entries:
        name = entry.orig_filename  # ZipInfo normalizes OS separators; validate original bytes-as-name.
        parts = PurePosixPath(name).parts
        if (name.startswith(("/", "\\")) or "\\" in name or ".." in parts or ":" in name
                or (entry.external_attr >> 16) & 0o170000 == 0o120000 or entry.flag_bits & 1):
            raise ExtractionError("UNSAFE_ARCHIVE_ENTRY")
        total += entry.file_size
        if total > policy["max_expanded_bytes"]:
            raise ExtractionError("ARCHIVE_EXPANSION_LIMIT")
    if len({e.filename for e in entries}) != len(entries):
        raise ExtractionError("DUPLICATE_ARCHIVE_ENTRY")
    return archive


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden += 1
        if not self.hidden and tag in {"p", "div", "br", "li", "h1", "h2", "h3", "section", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden = max(0, self.hidden-1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _epub(path, policy):
    from defusedxml import ElementTree as ET
    with checked_archive(path, policy) as archive:
        container = ET.fromstring(archive.read("META-INF/container.xml"))
        rootfiles = [e for e in container.iter() if e.tag.endswith("}rootfile")]
        if len(rootfiles) != 1:
            raise ExtractionError("EPUB_ROOT_AMBIGUOUS")
        package_name = rootfiles[0].get("full-path", "")
        package = ET.fromstring(archive.read(package_name))
        items = {e.get("id"): e for e in package.iter() if e.tag.endswith("}item")}
        segments = []
        for itemref in (e for e in package.iter() if e.tag.endswith("}itemref")):
            item = items.get(itemref.get("idref"))
            if item is None or item.get("media-type") not in {"application/xhtml+xml", "text/html"}:
                raise ExtractionError("EPUB_SPINE_UNSUPPORTED")
            relative = PurePosixPath(item.get("href", ""))
            if ".." in relative.parts or relative.is_absolute() or ":" in str(relative):
                raise ExtractionError("UNSAFE_ARCHIVE_ENTRY")
            name = str(PurePosixPath(package_name).parent / relative)
            parser = TextHTML()
            parser.feed(archive.read(name).decode("utf-8-sig", errors="strict"))
            text = "".join(parser.parts).strip()
            if not text:
                raise ExtractionError("EPUB_NON_TEXT_SPINE")
            segments.append({"locator": "epub:" + name, "text": text})
        text = "\n\n".join(s["text"] for s in segments)
        return {"markdown": text, "text": text, "segments": segments, "assets": [], "warnings": [],
                "extractor_version": "epub-spine.v1"}


def extract(path, kind, policy, assets_dir):
    if kind in {".txt", ".md", ".csv", ".markdown"}:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            raise ExtractionError("ENCODING_UNKNOWN") from None
        return {"markdown": text, "text": text,
                "segments": [{"locator": "text:full", "text": text}], "assets": [], "warnings": [],
                "extractor_version": "utf8-text.v2"}
    if kind in {".pdf", ".docx", ".pptx"}:
        from app.v2.convert import ConversionError, convert_document
        try:
            if kind in {".docx", ".pptx"}:
                with checked_archive(path, policy) as archive:
                    return convert_document(path, kind, policy, assets_dir, archive=archive)
            return convert_document(path, kind, policy, assets_dir)
        except ConversionError as exc:
            raise ExtractionError(exc.code) from None
    if kind == ".epub":
        return _epub(path, policy)
    raise ExtractionError("UNSUPPORTED_MATERIAL_TYPE")


def main():
    # Isolated interpreter with an explicit, sanitized env. No user code is evaluated.
    api = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(api))
    try:
        # PyMuPDF pulls NumPy/OpenBLAS into the isolated process. Without fixed
        # single-thread limits OpenBLAS can reserve per-core arenas and trip the
        # Windows Job memory limit even for a one-page PDF.
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        os.environ["OMP_NUM_THREADS"] = "1"
        os.environ["MKL_NUM_THREADS"] = "1"
        from app.services.proposition_symbolic_runner import _apply_process_limits
        policy = json.loads(sys.argv[3])
        limiter = _apply_process_limits(int(policy["extractor_memory_bytes"]))
        path = Path(sys.argv[1])
        assets_dir = Path(sys.argv[4]) if len(sys.argv) > 4 else path.parent / "assets"
        result = extract(path, sys.argv[2], policy, assets_dir)
        text = result.get("text") or ""
        markdown = result.get("markdown") or ""
        if len(text.encode()) > policy["max_expanded_bytes"] or len(markdown.encode()) > policy["max_expanded_bytes"]:
            raise ExtractionError("EXTRACTION_EXPANSION_LIMIT")
        if not text.strip():
            raise ExtractionError("EMPTY_MATERIAL")
        response = {"ok": True, **result, "memory_limiter": limiter}
    except ExtractionError as exc:
        response = {"ok": False, "code": str(exc)}
    except MemoryError:
        response = {"ok": False, "code": "EXTRACTOR_MEMORY_LIMIT"}
    except (zipfile.BadZipFile, KeyError):
        response = {"ok": False, "code": "DOCUMENT_CONTAINER_INVALID"}
    except Exception:
        response = {"ok": False, "code": "EXTRACTION_FAILED"}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=True).encode("ascii"))


if __name__ == "__main__":
    main()
