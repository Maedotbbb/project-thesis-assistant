"""Unit tests for every deterministic rule category (FR-04 to FR-08, NFR-05)."""

from __future__ import annotations

from pathlib import Path

from backend.parser.docx_parser import parse_docx_bytes
from backend.rules.deterministic import run_deterministic
from backend.rules.loader import load_rule_set_file
from tests.conftest import build_compliant_fyp1_docx

UG_RULES = load_rule_set_file(
    Path(__file__).resolve().parents[1] / "rulesets" / "ug-fyp1-v1.2.yaml"
)


def _eval(raw: bytes, context: str = "undergraduate:fyp1_document"):
    parsed = parse_docx_bytes(raw, context=context)
    return run_deterministic(parsed, UG_RULES)


def test_compliant_fyp1_has_zero_deterministic_findings_and_lists_semantic_unchecked():
    raw = build_compliant_fyp1_docx()
    findings, checked, unchecked = _eval(raw)
    assert findings == []
    assert len(checked) >= 20
    unchecked_ids = {u["rule_id"] for u in unchecked}
    assert "SEM-OBJ-01" in unchecked_ids
    assert "SEM-PRB-01" in unchecked_ids


def test_fr04_missing_and_out_of_order_chapters():
    raw = build_compliant_fyp1_docx(
        chapters=[
            "CHAPTER 1: INTRODUCTION",
            "CHAPTER 3: REQUIREMENT SPECIFICATION",
            "CHAPTER 2: LITERATURE REVIEW",
        ]
    )
    findings, _, _ = _eval(raw)
    rule_ids = {f.rule_id for f in findings}
    assert "DET-STR-03" in rule_ids  # Missing Chapter 4
    assert "DET-STR-05" in rule_ids  # Out of order


def test_fr05_abstract_too_short_and_too_long_and_missing_keywords():
    short_raw = build_compliant_fyp1_docx(abstract_words=150, include_keywords=False)
    findings, _, _ = _eval(short_raw)
    ids = {f.rule_id for f in findings}
    assert "DET-FM-04" in ids
    assert "DET-FM-05" in ids

    long_raw = build_compliant_fyp1_docx(abstract_words=350)
    findings_long, _, _ = _eval(long_raw)
    assert any(f.rule_id == "DET-FM-04" for f in findings_long)


def test_fr05_missing_front_matter_pages():
    raw = build_compliant_fyp1_docx(include_front_matter=False)
    findings, _, _ = _eval(raw)
    ids = {f.rule_id for f in findings}
    for expected in ("DET-FM-01", "DET-FM-02", "DET-FM-03", "DET-FM-06", "DET-FM-07", "DET-FM-08", "DET-FM-09"):
        assert expected in ids


def test_fr06_heading_gap_depth_and_table_caption_rules():
    raw = build_compliant_fyp1_docx(
        table_caption_above=False,
        reference_table_in_text=False,
        extra_headings=[
            ("4.1 Architecture", 2),
            ("4.3 Skipping 4.2", 2),
            ("4.3.1.1 Too Deep", 4),
        ],
    )
    findings, _, _ = _eval(raw)
    ids = {f.rule_id for f in findings}
    assert "DET-FMT-01" in ids
    assert "DET-FMT-02" in ids
    assert "DET-FMT-03" in ids
    assert "DET-FMT-05" in ids


def test_fr07_ieee_citation_missing_uncited_and_order():
    raw = build_compliant_fyp1_docx(
        ref_count=5,
        citations_in_text=["[2]", "[1]", "[9]"],
    )
    findings, _, _ = _eval(raw)
    ids = {f.rule_id for f in findings}
    assert "DET-CIT-01" in ids  # [9] missing from references
    assert "DET-CIT-02" in ids  # [3], [4], [5] uncited
    assert "DET-CIT-03" in ids  # [2] before [1]
    assert "DET-CIT-04" in ids  # fewer than 15 refs


def test_fr08_so_count_numbering_and_disallowed_verbs():
    raw = build_compliant_fyp1_docx(
        specific_objectives=[
            "SO1: Understand the department guidelines.",
            "SO3: Design a schema.",
            "SO4: Implement the parser.",
        ]
    )
    findings, _, _ = _eval(raw)
    ids = {f.rule_id for f in findings}
    assert "DET-OBJ-01" in ids  # only 3 SOs (<4)
    assert "DET-OBJ-02" in ids  # SO3 at position 2
    assert "DET-OBJ-03" in ids  # disallowed verb 'understand'
