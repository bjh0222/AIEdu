"""Generate tiny, desensitized document fixtures for converter tests."""
from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGMAAQAABQABDQottAAAAABJRU5ErkJggg=="
)


def _zip(name: str, entries: dict[str, bytes | str]) -> None:
    with zipfile.ZipFile(ROOT / name, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry_name, payload in entries.items():
            archive.writestr(entry_name, payload)


def _docx(name: str, body: str, media: bool = False, *,
          relationships: str = "", extra_entries: dict[str, bytes | str] | None = None) -> None:
    content_overrides = ""
    entries: dict[str, bytes | str] = dict(extra_entries or {})
    if media:
        relationships = (
            '<Relationship Id="rIdImg" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            'Target="media/pixel.png"/>'
        )
        content_overrides = '<Override PartName="/word/media/pixel.png" ContentType="image/png"/>'
        entries["word/media/pixel.png"] = PNG
    entries.update({
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            f'{content_overrides}</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>'
        ),
        "word/_rels/document.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{relationships}</Relationships>'
        ),
        "word/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:style w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
            '<w:style w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
            '</w:styles>'
        ),
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<w:body>{body}<w:sectPr/></w:body></w:document>'
        ),
    })
    _zip(name, entries)


def _p(text: str, style: str | None = None, extra: str = "") -> str:
    style_xml = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{style_xml}<w:r><w:t>{text}</w:t></w:r>{extra}</w:p>'


def _table(rows: list[list[str]]) -> str:
    result = ["<w:tbl>"]
    for row in rows:
        result.append("<w:tr>")
        for cell in row:
            result.append(f'<w:tc>{_p(cell)}</w:tc>')
        result.append("</w:tr>")
    result.append("</w:tbl>")
    return "".join(result)


def _nested_table() -> str:
    inner = _table([["内层", "值"]])
    return f'<w:tbl><w:tr><w:tc>{_p("外层")}{inner}</w:tc></w:tr></w:tbl>'


def _image_paragraph() -> str:
    drawing = (
        '<w:r><w:drawing><a:graphic><a:graphicData><a:blip r:embed="rIdImg"/>'
        '</a:graphicData></a:graphic></w:drawing></w:r>'
    )
    return f'<w:p>{drawing}</w:p>'


def _slide(title: str | None, body: list[str] | None = None, table: list[list[str]] | None = None, image: bool = False) -> str:
    shapes = []
    shape_id = 2
    if title is not None:
        shapes.append(
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
            '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>'
            f'{title}</a:t></a:r></a:p></p:txBody></p:sp>'
        )
        shape_id = 3
    if body:
        runs = "".join(f'<a:p><a:r><a:t>{item}</a:t></a:r></a:p>' for item in body)
        shapes.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Body"/><p:cNvSpPr/><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
            f'<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{runs}</p:txBody></p:sp>'
        )
    if table:
        rows = "".join(
            "<a:tr>" + "".join(f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{cell}</a:t></a:r></a:p></a:txBody></a:tc>' for cell in row) + "</a:tr>"
            for row in table
        )
        shapes.append(
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="20" name="Table"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            f'<p:xfrm/><a:graphic><a:graphicData><a:tbl>{rows}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
        )
    if image:
        shapes.append(
            '<p:pic><p:nvPicPr><p:cNvPr id="21" name="Image"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
            '<p:blipFill><a:blip r:embed="rIdImg"/></p:blipFill><p:spPr/></p:pic>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f'<p:grpSpPr/>{"".join(shapes)}</p:spTree></p:cSld></p:sld>'
    )


def _pptx(name: str, titles: list[str | None], sections: list[tuple[str, list[int]]] | None = None,
          table_image: bool = False, notes: bool = False) -> None:
    entries: dict[str, bytes | str] = {}
    slide_ids: list[int] = []
    relationships = []
    overrides = []
    for index, title in enumerate(titles, 1):
        slide_id = 255 + index
        slide_ids.append(slide_id)
        relationships.append(
            f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{index}.xml"/>'
        )
        overrides.append(
            f'<Override PartName="/ppt/slides/slide{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
        body = ["要点一", "要点二"]
        table = [["名称", "值"], ["样本", "1"]] if table_image and index == len(titles) else None
        image = bool(table_image and index == len(titles))
        entries[f"ppt/slides/slide{index}.xml"] = _slide(title, body, table, image)
        rels = []
        if image:
            rels.append(
                '<Relationship Id="rIdImg" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/pixel.png"/>'
            )
        entries[f"ppt/slides/_rels/slide{index}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels) + '</Relationships>'
        )
    section_xml = ""
    if sections:
        section_xml = (
            '<p:extLst><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><p14:sectionLst '
            'xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
            + "".join(
                f'<p14:section name="{section_name}" id="{{{index:08X}-1111-2222-3333-444455556666}}"><p14:sldIdLst>'
                + "".join(f'<p14:sldId id="{256 + position}"/>' for position in positions)
                + '</p14:sldIdLst></p14:section>'
                for index, (section_name, positions) in enumerate(sections, 1)
            )
            + '</p14:sectionLst></p:ext></p:extLst>'
        )
    entries["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        + "".join(overrides) + '</Types>'
    )
    entries["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    entries["ppt/_rels/presentation.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(relationships) + '</Relationships>'
    )
    entries["ppt/presentation.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldIdLst>' + "".join(
            f'<p:sldId id="{slide_id}" r:id="rId{index}"/>' for index, slide_id in enumerate(slide_ids, 1)
        ) + '</p:sldIdLst>' + section_xml + '</p:presentation>'
    )
    if table_image:
        entries["ppt/media/pixel.png"] = PNG
    if notes:
        entries["ppt/notesSlides/notesSlide1.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?><p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
        )
    _zip(name, entries)


def _pdfs() -> None:
    import pymupdf
    from pypdf import PdfWriter

    doc = pymupdf.open()
    for heading, body in [("Part One Foundation", "Body alpha."), ("Part Two Method", "Body beta.")]:
        page = doc.new_page()
        page.insert_text((72, 72), heading, fontsize=22)
        page.insert_text((72, 120), body, fontsize=11)
    doc.save(ROOT / "pdf_text.pdf")
    doc.close()

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Plain paragraph without a heading.", fontsize=11)
    page.insert_text((72, 96), "The second paragraph is still body text.", fontsize=11)
    doc.save(ROOT / "pdf_no_heading.pdf")
    doc.close()

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Illustrated Page", fontsize=20)
    page.insert_image(pymupdf.Rect(72, 100, 92, 120), stream=PNG)
    doc.save(ROOT / "pdf_image.pdf")
    doc.close()

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(72, 72, 92, 92), stream=PNG)
    doc.save(ROOT / "pdf_scanned.pdf")
    doc.close()

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("fixture-password")
    with (ROOT / "pdf_encrypted.pdf").open("wb") as stream:
        writer.write(stream)
    (ROOT / "pdf_broken.pdf").write_bytes(b"%PDF-1.7\nfixture-corrupt\n%%EOF\n")


def main() -> None:
    _docx(
        "docx_normal.docx",
        _p("第一部分 基础", "Heading1")
        + _p("这是脱敏正文。")
        + _p("小节 数据", "Heading2")
        + _table([["名称", "值"], ["样本", "1"]])
        + _image_paragraph(),
        media=True,
    )
    _docx("docx_no_heading.docx", _p("只有正文，没有标题。") + _p("第二段正文。"))
    _docx(
        "docx_formula.docx",
        _p("公式示例", "Heading1")
        + _p("公式前")
        + '<w:p><m:oMath><m:r><m:t>x+1</m:t></m:r></m:oMath></w:p>',
    )
    ancillary_rels = (
        '<Relationship Id="rIdH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
        '<Relationship Id="rIdF" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
        '<Relationship Id="rIdN" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>'
        '<Relationship Id="rIdE" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes" Target="endnotes.xml"/>'
    )
    ancillary = {
        "word/header1.xml": '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>页眉内容</w:t></w:r></w:p></w:hdr>',
        "word/footer1.xml": '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>页脚内容</w:t></w:r></w:p></w:ftr>',
        "word/footnotes.xml": '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote w:id="1"><w:p><w:r><w:t>脚注内容</w:t></w:r></w:p></w:footnote></w:footnotes>',
        "word/endnotes.xml": '<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:endnote w:id="2"><w:p><w:r><w:t>尾注内容</w:t></w:r></w:p></w:endnote></w:endnotes>',
    }
    _docx(
        "docx_ancillary.docx",
        _p("注释正文", "Heading1")
        + _p("正文脚注锚点", extra='<w:r><w:footnoteReference w:id="1"/></w:r>')
        + _p("正文尾注锚点", extra='<w:r><w:endnoteReference w:id="2"/></w:r>')
        + _nested_table(),
        relationships=ancillary_rels,
        extra_entries=ancillary,
    )
    _docx(
        "docx_missing_image_rel.docx",
        _p("缺关系标题", "Heading1")
        + '<w:p><w:r><w:drawing><a:graphic><a:graphicData><a:blip r:embed="rIdMissing"/></a:graphicData></a:graphic></w:drawing></w:r></w:p>',
    )
    (ROOT / "docx_broken.docx").write_bytes(b"not-a-zip-fixture")
    (ROOT / "pptx_broken.pptx").write_bytes(b"not-a-zip-fixture")
    _pptx(
        "pptx_sectioned_40.pptx",
        [f"第 {index} 页" for index in range(1, 41)],
        [("第一节", list(range(0, 20))), ("第二节", list(range(20, 40)))],
        table_image=True,
        notes=True,
    )
    _pptx("pptx_no_section.pptx", ["起始", "展开", "收束"])
    _pptx("pptx_table_image.pptx", [None, None], table_image=True)
    _pdfs()


if __name__ == "__main__":
    main()
