"""Unit tests for the two-tier .docx parser (FR-02, SDS Table 4.5)."""

from __future__ import annotations

import pytest

from backend.parser.docx_parser import DocxValidationError, parse_docx_bytes
from tests.conftest import build_compliant_fyp1_docx


def test_parse_compliant_fyp1_extracts_structure_and_citations():
    raw = build_compliant_fyp1_docx(ref_count=15)
    parsed = parse_docx_bytes(raw, filename="sample.docx", context="undergraduate:fyp1_document")

    assert parsed.front_matter.has_title_page is True
    assert parsed.front_matter.has_declaration is True
    assert parsed.front_matter.has_approval_sheet is True
    assert parsed.front_matter.has_abstract is True
    assert parsed.front_matter.abstract_word_count == 240
    assert parsed.front_matter.has_keywords is True
    assert parsed.front_matter.has_toc is True
    assert parsed.front_matter.has_list_of_tables is True
    assert parsed.front_matter.has_list_of_figures is True
    assert parsed.front_matter.has_list_of_abbreviations is True

    assert len(parsed.tables) == 1
    assert parsed.tables[0].caption is not None
    assert parsed.tables[0].caption.placement == "above"
    assert len(parsed.references) == 15
    assert len(parsed.citations) == 15
    assert len(parsed.specific_objectives) == 4
    assert parsed.has_appendices is True


def test_parse_margins_via_direct_lxml():
    raw = build_compliant_fyp1_docx(margins_inches=(1.0, 1.0, 1.25, 1.0))
    parsed = parse_docx_bytes(raw)
    assert parsed.page_margins_inches["top"] == pytest.approx(1.0, abs=0.05)
    assert parsed.page_margins_inches["left"] == pytest.approx(1.25, abs=0.05)


def test_locate_verbatim_quote_succeeds_and_misses_cleanly():
    raw = build_compliant_fyp1_docx()
    parsed = parse_docx_bytes(raw)
    span = parsed.locate("Manual compliance review causes late feedback")
    assert span is not None
    assert "Problem Statement" in span.location
    assert parsed.locate("nonexistent sentence xyz 123") is None


def test_invalid_zip_archive_rejected():
    with pytest.raises(DocxValidationError, match="not a valid .docx"):
        parse_docx_bytes(b"not-a-zip-file")
