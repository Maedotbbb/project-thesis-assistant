"""Two-tier .docx parser combining python-docx with direct lxml OpenXML traversal (FR-02).

Security controls (SDS Table 4.5):
- Enforces max upload size (25 MB default) and decompressed archive cap (100 MB default).
- Parses OpenXML with resolve_entities=False and no_network=True to mitigate XXE.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from backend.parser.models import (
    Caption,
    Citation,
    FigureItem,
    FrontMatter,
    Heading,
    ParsedDocument,
    ReferenceEntry,
    Section,
    TableItem,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}

DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
DEFAULT_MAX_DECOMPRESSED_BYTES = 100 * 1024 * 1024

CHAPTER_RE = re.compile(r"^\s*CHAPTER\s+(\d+|[IVX]+)\s*[:\-–.]?\s*(.*)$", re.IGNORECASE)
NUMBERED_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\s+(.+?)\s*$")
CAPTION_RE = re.compile(
    r"^\s*(Figure|Fig\.?|Table)\s+(\d+(?:\.\d+)*)(?:\s*[:\-–]\s*(.+)|\.(?!\d)\s+(.+)|\s*)$",
    re.IGNORECASE,
)
CITATION_BRACKET_RE = re.compile(r"\[(\s*\d+(?:\s*[,–\-]\s*\d+)*\s*)\]")
REFERENCE_ENTRY_RE = re.compile(r"^\s*\[(\d+)\]\s*(.+)$")
SO_ITEM_RE = re.compile(r"^\s*(?:[•\-\*]\s*)?(SO\s*(\d+))\s*[:.\-–]?\s*(.+)$", re.IGNORECASE)
APPENDIX_RE = re.compile(r"^\s*APPENDIX\s+([A-Z])\b", re.IGNORECASE)

FRONT_MATTER_MARKERS: list[tuple[str, str]] = [
    ("declaration", "declaration"),
    ("approval sheet", "approval_sheet"),
    ("approval block", "approval_sheet"),
    ("acknowledgement", "acknowledgements"),
    ("acknowledgment", "acknowledgements"),
    ("abstract", "abstract"),
    ("table of contents", "toc"),
    ("list of tables", "list_of_tables"),
    ("list of figures", "list_of_figures"),
    ("list of abbreviations", "list_of_abbreviations"),
]


class DocxValidationError(ValueError):
    """Raised when an uploaded file fails .docx integrity or security checks."""


def _safe_xml_parse(raw: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    return etree.fromstring(raw, parser=parser)


def _validate_zip_archive(
    data: bytes,
    max_upload_bytes: int,
    max_decompressed_bytes: int,
) -> zipfile.ZipFile:
    if len(data) > max_upload_bytes:
        raise DocxValidationError(
            f"File exceeds {max_upload_bytes // (1024 * 1024)} MB upload cap."
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile as exc:
        raise DocxValidationError("Uploaded file is not a valid .docx archive.") from exc

    total_uncompressed = 0
    for info in zf.infolist():
        if info.file_size < 0:
            raise DocxValidationError("Corrupt archive entry size detected.")
        total_uncompressed += info.file_size
        if total_uncompressed > max_decompressed_bytes:
            zf.close()
            raise DocxValidationError("Archive exceeds decompressed size limit (zip-bomb guard).")

    if "word/document.xml" not in zf.namelist():
        zf.close()
        raise DocxValidationError("Archive is missing required word/document.xml part.")
    return zf


def _expand_citation_group(group: str) -> list[int]:
    """Expand '1, 3-5' into [1, 3, 4, 5]."""
    nums: list[int] = []
    parts = [p.strip() for p in group.split(",") if p.strip()]
    for part in parts:
        range_match = re.match(r"^(\d+)\s*[–\-]\s*(\d+)$", part)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start <= end and (end - start) <= 200:
                nums.extend(range(start, end + 1))
        elif part.isdigit():
            nums.append(int(part))
    return nums


def _detect_heading_level(paragraph: Paragraph, text: str) -> int | None:
    style_name = (paragraph.style.name or "").strip().lower() if paragraph.style else ""
    if style_name.startswith("heading"):
        m = re.search(r"(\d+)", style_name)
        if m:
            return int(m.group(1))
        return 1
    if style_name in ("title",):
        return 0
    # Ignore TOC / list-of-tables / list-of-figures lines (dot leaders or trailing page refs).
    if re.search(r"(\.{2,}\s*\d+\s*$|\t\s*\d+\s*$)", text):
        return None
    if CHAPTER_RE.match(text):
        return 1
    lowered = text.lower().strip()
    if lowered in {
        "references",
        "bibliography",
        "appendices",
        "declaration",
        "approval sheet",
        "acknowledgements",
        "acknowledgments",
        "abstract",
        "table of contents",
        "list of tables",
        "list of figures",
        "list of abbreviations",
    }:
        return 1
    if APPENDIX_RE.match(text):
        return 2
    num_match = NUMBERED_HEADING_RE.match(text)
    if num_match and len(text) <= 120 and not text.endswith("."):
        prefix = num_match.group(1)
        # Only treat dotted headings (e.g. 1.2, 2.3.1) as implicit headings if bold or short.
        if "." in prefix:
            runs_bold = any(bool(r.bold) for r in paragraph.runs if r.text.strip())
            if runs_bold or len(text) <= 80:
                return min(prefix.count(".") + 1, 5)
    return None


def _paragraph_has_drawing(p_elem: etree._Element) -> bool:
    return bool(
        p_elem.xpath(".//*[local-name()='drawing' or local-name()='pict' or local-name()='imagedata']")
    )


def _is_bold_caption_label(paragraph: Paragraph) -> bool:
    for run in paragraph.runs:
        txt = run.text.strip()
        if not txt:
            continue
        return bool(run.bold)
    return False


def _extract_xml_extras(
    zf: zipfile.ZipFile,
) -> tuple[list[str], list[str], list[str], dict[str, float]]:
    """Tier-2 direct lxml traversal for footnotes, headers, field codes, and margins."""
    footnotes: list[str] = []
    headers: list[str] = []
    xml_fields: list[str] = []
    margins: dict[str, float] = {}

    if "word/document.xml" in zf.namelist():
        doc_root = _safe_xml_parse(zf.read("word/document.xml"))
        # Field codes (TOC, SEQ, REF, etc.)
        for instr in doc_root.findall(".//w:instrText", namespaces=NS):
            if instr.text and instr.text.strip():
                xml_fields.append(instr.text.strip())
        for fld in doc_root.findall(".//w:fldSimple", namespaces=NS):
            val = fld.get(f"{{{W_NS}}}instr")
            if val and val.strip():
                xml_fields.append(val.strip())
        # Page margins (twips -> inches, 1440 twips = 1 inch)
        pg_mar = doc_root.find(".//w:sectPr/w:pgMar", namespaces=NS)
        if pg_mar is not None:
            for side in ("top", "bottom", "left", "right"):
                raw_val = pg_mar.get(f"{{{W_NS}}}{side}")
                if raw_val and raw_val.isdigit():
                    margins[side] = round(int(raw_val) / 1440.0, 2)

    if "word/footnotes.xml" in zf.namelist():
        fn_root = _safe_xml_parse(zf.read("word/footnotes.xml"))
        for fn in fn_root.findall(".//w:footnote", namespaces=NS):
            fn_id = fn.get(f"{{{W_NS}}}id")
            if fn_id in ("-1", "0"):
                continue
            txt = "".join(fn.itertext()).strip()
            if txt:
                footnotes.append(txt)

    for name in sorted(zf.namelist()):
        if re.match(r"^word/header\d*\.xml$", name):
            hdr_root = _safe_xml_parse(zf.read(name))
            txt = "".join(hdr_root.itertext()).strip()
            if txt:
                headers.append(txt)

    return footnotes, headers, xml_fields, margins


def parse_docx_file(
    file_path: Path | str,
    *,
    document_id: str = "doc",
    context: str = "undergraduate:fyp1_document",
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> ParsedDocument:
    """Parse a .docx file on disk into a ParsedDocument."""
    path = Path(file_path)
    if not path.exists():
        raise DocxValidationError(f"File not found: {path}")
    return parse_docx_bytes(
        path.read_bytes(),
        filename=path.name,
        document_id=document_id,
        context=context,
        max_upload_bytes=max_upload_bytes,
        max_decompressed_bytes=max_decompressed_bytes,
    )


def parse_docx_bytes(
    data: bytes,
    *,
    filename: str = "document.docx",
    document_id: str = "doc",
    context: str = "undergraduate:fyp1_document",
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> ParsedDocument:
    """Parse raw .docx bytes into a typed ParsedDocument (two-tier extraction)."""
    zf = _validate_zip_archive(data, max_upload_bytes, max_decompressed_bytes)
    try:
        footnotes, headers, xml_fields, margins = _extract_xml_extras(zf)
    finally:
        zf.close()

    doc = Document(io.BytesIO(data))
    parsed = ParsedDocument(
        document_id=document_id,
        context=context,
        filename=filename,
        footnotes=footnotes,
        headers=headers,
        xml_fields=xml_fields,
        page_margins_inches=margins,
    )

    # Walk body blocks in exact document order (paragraphs + tables).
    body_events: list[tuple[str, object, int]] = []  # ("p", Paragraph, p_idx) | ("t", Table, p_idx)
    p_idx = 0
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, doc)
            text = para.text.strip()
            parsed.paragraphs.append(text)
            body_events.append(("p", para, p_idx))
            p_idx += 1
        elif child.tag == qn("w:tbl"):
            tbl = Table(child, doc)
            body_events.append(("t", tbl, max(p_idx - 1, 0)))

    parsed.word_count = sum(len(p.split()) for p in parsed.paragraphs if p)

    # Pass 1: Headings, captions, tables, figures.
    caption_by_idx: dict[int, Caption] = {}
    table_anchors: list[tuple[int, int, int]] = []  # (p_anchor, rows, cols)
    figure_anchors: list[int] = []

    for kind, obj, idx in body_events:
        if kind == "t":
            tbl = obj  # type: ignore[assignment]
            rows = len(tbl.rows)
            cols = len(tbl.columns) if rows > 0 else 0
            table_anchors.append((idx, rows, cols))
            continue

        para = obj  # type: ignore[assignment]
        text = para.text.strip()

        if _paragraph_has_drawing(para._p):
            figure_anchors.append(idx)

        if not text:
            continue

        is_toc_like = bool(re.search(r"(\.{2,}\s*\d+\s*$|\t\s*\d+\s*$)", text))
        cap_m = CAPTION_RE.match(text) if not is_toc_like else None
        if cap_m and len(text) <= 220:
            raw_kind = cap_m.group(1).lower()
            cap_kind = "table" if raw_kind.startswith("table") else "figure"
            number = cap_m.group(2)
            label = f"{'Table' if cap_kind == 'table' else 'Figure'} {number}"
            cap = Caption(
                kind=cap_kind,
                label=label,
                number=number,
                text=text,
                paragraph_index=idx,
                placement="standalone",
                is_bold_label=_is_bold_caption_label(para),
            )
            caption_by_idx[idx] = cap
            parsed.captions.append(cap)
            continue

        level = _detect_heading_level(para, text)
        if level is not None:
            chap_m = CHAPTER_RE.match(text)
            if chap_m:
                parsed.headings.append(
                    Heading(
                        text=text,
                        level=1,
                        number=chap_m.group(1),
                        paragraph_index=idx,
                        is_chapter=True,
                    )
                )
            else:
                num_m = NUMBERED_HEADING_RE.match(text)
                number = num_m.group(1) if num_m else None
                parsed.headings.append(
                    Heading(
                        text=text,
                        level=level,
                        number=number,
                        paragraph_index=idx,
                        is_chapter=False,
                    )
                )

    # Link tables and figures to nearby captions and detect placement.
    updated_captions: dict[int, Caption] = dict(caption_by_idx)
    for t_idx, (anchor, rows, cols) in enumerate(table_anchors):
        linked: Caption | None = None
        for offset in (0, -1, -2):
            cand = updated_captions.get(anchor + offset)
            if cand and cand.kind == "table":
                linked = Caption(**{**cand.__dict__, "placement": "above"})
                updated_captions[cand.paragraph_index] = linked
                break
        if linked is None:
            for offset in (1, 2):
                cand = updated_captions.get(anchor + offset)
                if cand and cand.kind == "table":
                    linked = Caption(**{**cand.__dict__, "placement": "below"})
                    updated_captions[cand.paragraph_index] = linked
                    break
        parsed.tables.append(
            TableItem(
                index=t_idx + 1,
                paragraph_anchor=anchor,
                row_count=rows,
                col_count=cols,
                caption=linked,
            )
        )

    for f_idx, anchor in enumerate(figure_anchors):
        linked = None
        for offset in (1, 2, 0):
            cand = updated_captions.get(anchor + offset)
            if cand and cand.kind == "figure":
                linked = Caption(**{**cand.__dict__, "placement": "below"})
                updated_captions[cand.paragraph_index] = linked
                break
        if linked is None:
            for offset in (-1, -2):
                cand = updated_captions.get(anchor + offset)
                if cand and cand.kind == "figure":
                    linked = Caption(**{**cand.__dict__, "placement": "above"})
                    updated_captions[cand.paragraph_index] = linked
                    break
        parsed.figures.append(
            FigureItem(index=f_idx + 1, paragraph_anchor=anchor, caption=linked)
        )

    parsed.captions = [updated_captions[c.paragraph_index] for c in parsed.captions]

    # Pass 2: Build sections from headings.
    if parsed.headings:
        for i, h in enumerate(parsed.headings):
            start = h.paragraph_index
            end = (
                parsed.headings[i + 1].paragraph_index - 1
                if i + 1 < len(parsed.headings)
                else len(parsed.paragraphs) - 1
            )
            body = [p for p in parsed.paragraphs[start + 1 : end + 1] if p]
            parsed.sections.append(
                Section(
                    title=h.text,
                    level=h.level,
                    number=h.number,
                    start_paragraph=start,
                    end_paragraph=end,
                    paragraphs=body,
                )
            )
    elif parsed.paragraphs:
        parsed.sections.append(
            Section(
                title="Document Body",
                level=1,
                number=None,
                start_paragraph=0,
                end_paragraph=len(parsed.paragraphs) - 1,
                paragraphs=[p for p in parsed.paragraphs if p],
            )
        )

    # Pass 3: Front matter extraction.
    first_chapter_idx = next(
        (h.paragraph_index for h in parsed.headings if h.is_chapter),
        len(parsed.paragraphs),
    )
    front_paras = [p for p in parsed.paragraphs[:first_chapter_idx] if p]
    has_title_page = bool(
        front_paras
        and any(
            kw in " ".join(front_paras[:12]).lower()
            for kw in ("university", "department", "addis ababa", "project", "thesis", "advisor")
        )
    )
    fm_flags: dict[str, bool] = {}
    fm_order: list[str] = []
    for idx in range(min(first_chapter_idx, len(parsed.paragraphs))):
        txt_l = parsed.paragraphs[idx].strip().lower()
        for needle, key in FRONT_MATTER_MARKERS:
            if txt_l == needle or txt_l.startswith(needle):
                if key not in fm_flags:
                    fm_flags[key] = True
                    fm_order.append(key)
                break

    abstract_sec = parsed.find_section("abstract")
    abstract_text = ""
    abstract_wc = 0
    has_keywords = False
    keywords_list: list[str] = []
    if abstract_sec is not None:
        fm_flags["abstract"] = True
        body_lines: list[str] = []
        for p in abstract_sec.paragraphs:
            if re.match(r"^\s*keywords?\s*[:\-]", p, re.IGNORECASE):
                has_keywords = True
                kw_part = re.sub(r"^\s*keywords?\s*[:\-]\s*", "", p, flags=re.IGNORECASE)
                keywords_list = [k.strip() for k in re.split(r"[,;]", kw_part) if k.strip()]
            else:
                body_lines.append(p)
        abstract_text = " ".join(body_lines).strip()
        abstract_wc = len(abstract_text.split())

    has_toc_field = any("TOC" in f.upper() for f in xml_fields)
    parsed.front_matter = FrontMatter(
        has_title_page=has_title_page,
        has_declaration=fm_flags.get("declaration", False),
        has_approval_sheet=fm_flags.get("approval_sheet", False),
        has_acknowledgements=fm_flags.get("acknowledgements", False),
        has_abstract=fm_flags.get("abstract", False),
        abstract_text=abstract_text,
        abstract_word_count=abstract_wc,
        has_keywords=has_keywords,
        keywords=keywords_list,
        has_toc=fm_flags.get("toc", False) or has_toc_field,
        has_toc_field=has_toc_field,
        has_list_of_tables=fm_flags.get("list_of_tables", False),
        has_list_of_figures=fm_flags.get("list_of_figures", False),
        has_list_of_abbreviations=fm_flags.get("list_of_abbreviations", False),
        front_matter_order=fm_order,
    )

    # Pass 4: References & IEEE numeric citations.
    ref_sec = parsed.find_section("references", "bibliography")
    ref_start = ref_sec.start_paragraph if ref_sec else len(parsed.paragraphs)
    if ref_sec:
        for offset, p in enumerate(parsed.paragraphs[ref_sec.start_paragraph + 1 : ref_sec.end_paragraph + 1]):
            text = p.strip()
            if not text:
                continue
            m = REFERENCE_ENTRY_RE.match(text)
            abs_idx = ref_sec.start_paragraph + 1 + offset
            if m:
                parsed.references.append(
                    ReferenceEntry(number=int(m.group(1)), raw=text, paragraph_index=abs_idx)
                )
            else:
                parsed.references.append(
                    ReferenceEntry(number=None, raw=text, paragraph_index=abs_idx)
                )

    for idx in range(ref_start):
        text = parsed.paragraphs[idx]
        if not text:
            continue
        sec_title = parsed.section_for_index(idx)
        for m in CITATION_BRACKET_RE.finditer(text):
            raw = m.group(0)
            for num in _expand_citation_group(m.group(1)):
                parsed.citations.append(
                    Citation(
                        number=num,
                        raw=raw,
                        paragraph_index=idx,
                        section_title=sec_title,
                    )
                )

    # Pass 5: Specific & General Objectives extraction (FR-08).
    for idx, text in enumerate(parsed.paragraphs):
        if not text:
            continue
        if re.match(r"^\s*general\s+objective\s*[:\-]?\s*$", text, re.IGNORECASE):
            parsed.has_general_objective = True
            if idx + 1 < len(parsed.paragraphs):
                parsed.general_objective_text = parsed.paragraphs[idx + 1].strip()
        so_m = SO_ITEM_RE.match(text)
        if so_m:
            so_label = f"SO{so_m.group(2)}"
            parsed.specific_objectives.append((so_label, so_m.group(3).strip(), idx))

    # Pass 6: Appendices detection.
    for text in parsed.paragraphs:
        app_m = APPENDIX_RE.match(text)
        if app_m:
            parsed.has_appendices = True
            label = f"Appendix {app_m.group(1).upper()}"
            if label not in parsed.appendix_labels:
                parsed.appendix_labels.append(label)

    return parsed
