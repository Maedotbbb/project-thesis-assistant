"""Shared pytest helpers for building synthetic .docx fixtures in memory."""

from __future__ import annotations

import io
from pathlib import Path

from docx import Document
from docx.shared import Inches


def make_abstract_text(word_count: int) -> str:
    """Generate deterministic filler prose of exact word count."""
    base = (
        "This study designs a locally hosted compliance checking pipeline for "
        "computer science project documents using deterministic rules and grounded "
        "retrieval verification without exposing student drafts to external services"
    ).split()
    words: list[str] = []
    while len(words) < word_count:
        words.extend(base)
    return " ".join(words[:word_count])


def build_compliant_fyp1_docx(
    *,
    abstract_words: int = 240,
    include_keywords: bool = True,
    include_front_matter: bool = True,
    chapters: list[str] | None = None,
    specific_objectives: list[str] | None = None,
    ref_count: int = 15,
    citations_in_text: list[str] | None = None,
    table_caption_above: bool = True,
    reference_table_in_text: bool = True,
    include_appendices: bool = True,
    extra_headings: list[tuple[str, int]] | None = None,
    margins_inches: tuple[float, float, float, float] | None = (1.0, 1.0, 1.25, 1.0),
) -> bytes:
    """Create a realistic in-memory .docx fixture for unit & API tests."""
    doc = Document()
    if margins_inches is not None:
        top, bottom, left, right = margins_inches
        sec = doc.sections[0]
        sec.top_margin = Inches(top)
        sec.bottom_margin = Inches(bottom)
        sec.left_margin = Inches(left)
        sec.right_margin = Inches(right)

    if include_front_matter:
        doc.add_paragraph("Addis Ababa University")
        doc.add_paragraph("Department of Computer Science")
        doc.add_paragraph("Project / Thesis Assistant")
        doc.add_paragraph("Advisor: Dr. Mesfin Kifle")
        doc.add_heading("Declaration", level=1)
        doc.add_paragraph("We declare this is our original work.")
        doc.add_heading("Approval Sheet", level=1)
        doc.add_paragraph("Approved by Advisor and Committee.")
        doc.add_heading("Abstract", level=1)
        doc.add_paragraph(make_abstract_text(abstract_words))
        if include_keywords:
            doc.add_paragraph("Keywords: compliance checking, RAG, local LLM, rule engine")
        doc.add_heading("Table of Contents", level=1)
        doc.add_paragraph("Chapter 1 ... 1")
        doc.add_heading("List of Tables", level=1)
        doc.add_paragraph("Table 1.1: Sample ... 2")
        doc.add_heading("List of Figures", level=1)
        doc.add_paragraph("Figure 1.1: Pipeline ... 3")
        doc.add_heading("List of Abbreviations", level=1)
        doc.add_paragraph("AAU - Addis Ababa University")

    chapter_list = chapters if chapters is not None else [
        "CHAPTER 1: INTRODUCTION",
        "CHAPTER 2: LITERATURE REVIEW",
        "CHAPTER 3: REQUIREMENT SPECIFICATION",
        "CHAPTER 4: SOFTWARE DESIGN",
    ]
    for ch_title in chapter_list:
        doc.add_heading(ch_title, level=1)
        if "INTRODUCTION" in ch_title.upper():
            doc.add_heading("1.1 Background", level=2)
            cit_text = (
                " ".join(citations_in_text)
                if citations_in_text is not None
                else " ".join(f"[{i}]" for i in range(1, ref_count + 1))
            )
            doc.add_paragraph(f"Prior research supports hybrid compliance pipelines {cit_text}.")
            if reference_table_in_text:
                doc.add_paragraph("Table 1.1 summarizes the pipeline stages.")
            doc.add_heading("1.2 Problem Statement", level=2)
            doc.add_paragraph("Manual compliance review causes late feedback for students.")
            doc.add_heading("1.3 Objectives", level=2)
            doc.add_paragraph("General Objective")
            doc.add_paragraph("To build a local pipeline-based compliance assistant.")
            sos = specific_objectives if specific_objectives is not None else [
                "SO1: Analyze the department guideline to produce 30 checkable rules.",
                "SO2: Design a configurable YAML rule-set schema.",
                "SO3: Implement a two-tier OpenXML document parser.",
                "SO4: Evaluate deterministic checks against inserted-violation fixtures.",
            ]
            for so in sos:
                doc.add_paragraph(so)

            if table_caption_above:
                p_cap = doc.add_paragraph("Table 1.1: Pipeline stages")
                p_cap.runs[0].bold = True
            tbl = doc.add_table(rows=2, cols=2)
            tbl.cell(0, 0).text = "Stage"
            tbl.cell(0, 1).text = "Output"
            tbl.cell(1, 0).text = "1"
            tbl.cell(1, 1).text = "ParsedDocument"
            if not table_caption_above:
                doc.add_paragraph("Table 1.1: Pipeline stages")

        if extra_headings and "DESIGN" in ch_title.upper():
            for h_text, h_lvl in extra_headings:
                doc.add_heading(h_text, level=h_lvl)

    doc.add_heading("References", level=1)
    for i in range(1, ref_count + 1):
        doc.add_paragraph(f"[{i}] Author {i}, 'Paper title {i},' Venue, 2025.")

    if include_appendices:
        doc.add_heading("Appendices", level=1)
        doc.add_heading("Appendix D: Generative-AI Use Disclosure", level=2)
        doc.add_paragraph("Disclosure text.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def save_bytes(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path
