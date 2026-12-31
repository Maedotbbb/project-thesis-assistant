"""Deterministic compliance rule engine (FR-04 to FR-08, SDS Listing 3.1)."""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from backend.parser.models import ParsedDocument
from backend.rules.schema import RuleDefinition, RuleSet

SEVERITY_RANK = {"critical": 1, "major": 2, "minor": 3, "advisory": 4}
ROMAN_MAP = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}


class RuleError(RuntimeError):
    """Raised when a single deterministic rule cannot be evaluated cleanly."""


@dataclass(frozen=True)
class Finding:
    """Immutable finding value object (SDS Figure 3.1)."""

    finding_id: str
    rule_id: str
    guideline_clause: str
    check_type: str  # "deterministic" | "semantic"
    finding_kind: str  # "evidence" | "absence"
    severity: str  # "critical" | "major" | "minor" | "advisory"
    category: str
    location: str
    evidence_quote: str
    confidence: float
    suggested_fix: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _make_finding(
    rule: RuleDefinition,
    *,
    location: str,
    evidence_quote: str,
    suggested_fix: str,
    finding_kind: str | None = None,
) -> Finding:
    return Finding(
        finding_id=str(uuid.uuid4()),
        rule_id=rule.rule_id,
        guideline_clause=rule.guideline_clause,
        check_type="deterministic",
        finding_kind=finding_kind or rule.finding_kind,
        severity=rule.severity,
        category=rule.category,
        location=location,
        evidence_quote=evidence_quote,
        confidence=1.0,
        suggested_fix=suggested_fix,
    )


def _parse_chapter_num(raw: str | None) -> int | None:
    if not raw:
        return None
    raw_u = raw.strip().upper()
    if raw_u.isdigit():
        return int(raw_u)
    return ROMAN_MAP.get(raw_u)


def _check_required_sections(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    expected = rule.parameters.get("sections", [])
    findings: list[Finding] = []
    all_titles = " | ".join(s.title.lower() for s in doc.sections)
    for sec_name in expected:
        needle = sec_name.lower()
        if needle not in all_titles:
            findings.append(
                _make_finding(
                    rule,
                    location="Document structure",
                    evidence_quote=f"Required section '{sec_name}' was not found.",
                    suggested_fix=f"Add a clearly titled '{sec_name.title()}' section matching {rule.guideline_clause}.",
                    finding_kind="absence",
                )
            )
    return findings


def _check_required_chapters(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    expected_chapters: list[int] = rule.parameters.get("chapters", [])
    expected_kw: dict[int | str, str] = rule.parameters.get("expected_keywords", {})
    present_nums: dict[int, str] = {}
    for h in doc.headings:
        if h.is_chapter:
            cnum = _parse_chapter_num(h.number)
            if cnum is not None:
                present_nums[cnum] = h.text

    findings: list[Finding] = []
    for ch in expected_chapters:
        if ch not in present_nums:
            kw_hint = expected_kw.get(ch) or expected_kw.get(str(ch)) or ""
            label = f"Chapter {ch}" + (f" ({kw_hint.title()})" if kw_hint else "")
            findings.append(
                _make_finding(
                    rule,
                    location="Document chapter structure",
                    evidence_quote=f"Missing required {label}.",
                    suggested_fix=f"Add {label} as specified in {rule.guideline_clause}.",
                    finding_kind="absence",
                )
            )
    return findings


def _check_chapter_order(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    chapters = [
        (cnum, h.text, h.paragraph_index)
        for h in doc.headings
        if h.is_chapter and (cnum := _parse_chapter_num(h.number)) is not None
    ]
    findings: list[Finding] = []
    prev_num: int | None = None
    for num, title, idx in chapters:
        if prev_num is not None and num != prev_num + 1:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{title} (paragraph {idx + 1})",
                    evidence_quote=f"Chapter {num} appears immediately after Chapter {prev_num}.",
                    suggested_fix=f"Reorder or renumber chapters so they proceed sequentially (expected Chapter {prev_num + 1}).",
                    finding_kind="evidence",
                )
            )
        prev_num = num
    return findings


def _check_require_appendices(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    has_sec = doc.find_section("appendix", "appendices") is not None
    if not (doc.has_appendices or has_sec):
        return [
            _make_finding(
                rule,
                location="End of document",
                evidence_quote="No Appendices section or Appendix heading detected.",
                suggested_fix="Add an Appendices section including Appendix D (Generative-AI Use Disclosure).",
                finding_kind="absence",
            )
        ]
    return []


def _check_front_matter_flag(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    flag = rule.parameters.get("flag", "")
    label = rule.parameters.get("label", flag)
    if not hasattr(doc.front_matter, flag):
        raise RuleError(f"Unknown front-matter flag '{flag}'.")
    if not bool(getattr(doc.front_matter, flag)):
        return [
            _make_finding(
                rule,
                location="Front matter",
                evidence_quote=f"Required front-matter element '{label}' was not detected before Chapter 1.",
                suggested_fix=f"Add the '{label}' page/section in the required front-matter order.",
                finding_kind="absence",
            )
        ]
    return []


def _check_abstract_length(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    min_w = int(rule.parameters.get("min_words", 200))
    max_w = int(rule.parameters.get("max_words", 300))
    fm = doc.front_matter
    if not fm.has_abstract:
        return [
            _make_finding(
                rule,
                location="Front matter",
                evidence_quote="Abstract section was not found.",
                suggested_fix=f"Add an Abstract between {min_w} and {max_w} words with Keywords.",
                finding_kind="absence",
            )
        ]
    wc = fm.abstract_word_count
    snippet = fm.abstract_text[:140] + ("..." if len(fm.abstract_text) > 140 else "")
    if wc < min_w:
        return [
            _make_finding(
                rule,
                location="Front matter, Abstract",
                evidence_quote=f"\"{snippet}\" ({wc} words; minimum is {min_w})",
                suggested_fix=f"Expand the Abstract by at least {min_w - wc} words to reach the {min_w}-{max_w} word requirement.",
                finding_kind="evidence",
            )
        ]
    if wc > max_w:
        return [
            _make_finding(
                rule,
                location="Front matter, Abstract",
                evidence_quote=f"\"{snippet}\" ({wc} words; maximum is {max_w})",
                suggested_fix=f"Trim the Abstract by at least {wc - max_w} words to fit within {min_w}-{max_w} words.",
                finding_kind="evidence",
            )
        ]
    return []


def _check_abstract_keywords(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    if not doc.front_matter.has_abstract:
        return []
    if not doc.front_matter.has_keywords:
        return [
            _make_finding(
                rule,
                location="Front matter, Abstract",
                evidence_quote="No 'Keywords:' line found inside the Abstract section.",
                suggested_fix="Add a 'Keywords:' line listing 3-6 key terms at the end of the Abstract.",
                finding_kind="absence",
            )
        ]
    return []


def _check_max_heading_depth(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    max_depth = int(rule.parameters.get("max_depth", 3))
    findings: list[Finding] = []
    for h in doc.headings:
        depth = (h.number.count(".") + 1) if (h.number and "." in h.number) else h.level
        if h.number and h.number.count(".") + 1 > max_depth:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{h.text} (paragraph {h.paragraph_index + 1})",
                    evidence_quote=f"Heading '{h.text}' has depth {depth} (maximum allowed: {max_depth}).",
                    suggested_fix=f"Restructure content so headings do not go deeper than level {max_depth}.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_heading_numbering_sequence(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    findings: list[Finding] = []
    # Track last seen sequence number per parent prefix (e.g. "1" -> 2 means last was 1.2).
    last_by_parent: dict[str, int] = {}
    for h in doc.headings:
        if h.is_chapter or not h.number or "." not in h.number:
            continue
        parts = h.number.split(".")
        if not all(p.isdigit() for p in parts):
            continue
        parent = ".".join(parts[:-1])
        seq = int(parts[-1])
        prev = last_by_parent.get(parent)
        if prev is None:
            if seq != 1:
                findings.append(
                    _make_finding(
                        rule,
                        location=f"{h.text} (paragraph {h.paragraph_index + 1})",
                        evidence_quote=f"Heading '{h.number}' starts at {seq} instead of 1 under section {parent}.",
                        suggested_fix=f"Renumber '{h.text}' to start at {parent}.1.",
                        finding_kind="evidence",
                    )
                )
        elif seq != prev + 1:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{h.text} (paragraph {h.paragraph_index + 1})",
                    evidence_quote=f"Heading numbering jumped from {parent}.{prev} to {h.number}.",
                    suggested_fix=f"Fix heading numbering gap; expected {parent}.{prev + 1}.",
                    finding_kind="evidence",
                )
            )
        last_by_parent[parent] = seq
        # Reset deeper children when a parent advances.
        stale = [k for k in last_by_parent if k.startswith(f"{h.number}.")]
        for k in stale:
            del last_by_parent[k]
    return findings


def _check_table_captions(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    findings: list[Finding] = []
    for tbl in doc.tables:
        if tbl.caption is None:
            findings.append(
                _make_finding(
                    rule,
                    location=f"Table {tbl.index} (near paragraph {tbl.paragraph_anchor + 1})",
                    evidence_quote=f"Table {tbl.index} ({tbl.row_count}x{tbl.col_count}) has no adjacent caption.",
                    suggested_fix="Add a numbered caption (e.g. 'Table X.Y: Description') directly above the table.",
                    finding_kind="absence",
                )
            )
        elif tbl.caption.placement != "above":
            findings.append(
                _make_finding(
                    rule,
                    location=f"{tbl.caption.label} (paragraph {tbl.caption.paragraph_index + 1})",
                    evidence_quote=f"Caption '{tbl.caption.text}' is placed {tbl.caption.placement} the table.",
                    suggested_fix="Move the table caption directly above the table.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_figure_captions(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    findings: list[Finding] = []
    for fig in doc.figures:
        if fig.caption is None:
            findings.append(
                _make_finding(
                    rule,
                    location=f"Figure {fig.index} (near paragraph {fig.paragraph_anchor + 1})",
                    evidence_quote=f"Figure {fig.index} has no adjacent caption.",
                    suggested_fix="Add a numbered caption (e.g. 'Figure X.Y: Description') directly below the figure.",
                    finding_kind="absence",
                )
            )
        elif fig.caption.placement != "below":
            findings.append(
                _make_finding(
                    rule,
                    location=f"{fig.caption.label} (paragraph {fig.caption.paragraph_index + 1})",
                    evidence_quote=f"Caption '{fig.caption.text}' is placed {fig.caption.placement} the figure.",
                    suggested_fix="Move the figure caption directly below the figure.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_caption_cross_references(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    findings: list[Finding] = []
    caption_indices = {c.paragraph_index for c in doc.captions}
    first_chapter_idx = next((h.paragraph_index for h in doc.headings if h.is_chapter), 0)
    body_text = "\n".join(
        p
        for idx, p in enumerate(doc.paragraphs)
        if idx >= first_chapter_idx and idx not in caption_indices
    )
    body_lower = body_text.lower()
    for cap in doc.captions:
        label_l = cap.label.lower()
        short_variants = [label_l]
        if cap.kind == "figure" and cap.number:
            short_variants.append(f"fig. {cap.number}")
            short_variants.append(f"fig {cap.number}")
        if not any(re.search(rf"\b{re.escape(v)}\b", body_lower) for v in short_variants):
            findings.append(
                _make_finding(
                    rule,
                    location=f"{cap.label} (paragraph {cap.paragraph_index + 1})",
                    evidence_quote=f"'{cap.text}' is never referenced in the body text.",
                    suggested_fix=f"Refer to {cap.label} in the surrounding narrative text.",
                    finding_kind="absence",
                )
            )
    return findings


def _check_page_margins(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    if not doc.page_margins_inches:
        return []
    expected: dict[str, float] = rule.parameters.get("expected", {})
    tol = float(rule.parameters.get("tolerance", 0.1))
    mismatches: list[str] = []
    for side, exp_val in expected.items():
        actual = doc.page_margins_inches.get(side)
        if actual is not None and abs(actual - float(exp_val)) > tol:
            mismatches.append(f"{side}={actual} in (expected {exp_val} in)")
    if mismatches:
        return [
            _make_finding(
                rule,
                location="Page layout (sectPr/pgMar)",
                evidence_quote="Margin mismatch: " + ", ".join(mismatches),
                suggested_fix="Set A4 margins to Top/Bottom/Right 1.00 in and Left 1.25 in.",
                finding_kind="evidence",
            )
        ]
    return []


def _check_citations_match_references(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    ref_nums = {r.number for r in doc.references if r.number is not None}
    findings: list[Finding] = []
    reported: set[int] = set()
    for cit in doc.citations:
        if cit.number not in ref_nums and cit.number not in reported:
            reported.add(cit.number)
            findings.append(
                _make_finding(
                    rule,
                    location=f"{cit.section_title} (paragraph {cit.paragraph_index + 1})",
                    evidence_quote=f"In-text citation {cit.raw} references [{cit.number}], which is missing from References.",
                    suggested_fix=f"Add reference entry [{cit.number}] to the References list or correct the citation number.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_references_are_cited(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    cited_nums = {c.number for c in doc.citations}
    findings: list[Finding] = []
    for ref in doc.references:
        if ref.number is not None and ref.number not in cited_nums:
            snippet = ref.raw[:120] + ("..." if len(ref.raw) > 120 else "")
            findings.append(
                _make_finding(
                    rule,
                    location=f"References (paragraph {ref.paragraph_index + 1})",
                    evidence_quote=f"Reference [{ref.number}] is never cited in the body text: \"{snippet}\"",
                    suggested_fix=f"Cite [{ref.number}] in the text where used, or remove it from References.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_citation_first_order(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    seen_order: list[int] = []
    seen_set: set[int] = set()
    findings: list[Finding] = []
    expected_next = 1
    for cit in doc.citations:
        if cit.number in seen_set:
            continue
        seen_set.add(cit.number)
        seen_order.append(cit.number)
        if cit.number != expected_next:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{cit.section_title} (paragraph {cit.paragraph_index + 1})",
                    evidence_quote=f"First citation out of order: {cit.raw} introduces [{cit.number}] before [{expected_next}].",
                    suggested_fix=f"Renumber IEEE citations and References in strict order of first appearance (expected [{expected_next}]).",
                    finding_kind="evidence",
                )
            )
        if cit.number >= expected_next:
            expected_next = cit.number + 1
    return findings


def _check_min_references(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    min_count = int(rule.parameters.get("min_count", 15))
    count = len(doc.references)
    if count < min_count:
        return [
            _make_finding(
                rule,
                location="References",
                evidence_quote=f"Found {count} reference entries; recommended minimum is {min_count}.",
                suggested_fix=f"Add at least {min_count - count} additional credible sources cited in the text.",
                finding_kind="evidence",
            )
        ]
    return []


def _check_so_count(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    min_c = int(rule.parameters.get("min_count", 4))
    max_c = int(rule.parameters.get("max_count", 7))
    count = len(doc.specific_objectives)
    if count == 0:
        return [
            _make_finding(
                rule,
                location="Chapter 1, Specific Objectives",
                evidence_quote="No numbered Specific Objectives (SO1, SO2, ...) were detected.",
                suggested_fix=f"Add {min_c} to {max_c} Specific Objectives labeled SO1, SO2, ...",
                finding_kind="absence",
            )
        ]
    if count < min_c or count > max_c:
        labels = ", ".join(lbl for lbl, _, _ in doc.specific_objectives)
        return [
            _make_finding(
                rule,
                location="Chapter 1, Specific Objectives",
                evidence_quote=f"Found {count} Specific Objectives ({labels}); allowed range is {min_c} to {max_c}.",
                suggested_fix=f"Adjust the list of Specific Objectives to contain between {min_c} and {max_c} items.",
                finding_kind="evidence",
            )
        ]
    return []


def _check_so_numbering(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    if not doc.specific_objectives:
        return []
    findings: list[Finding] = []
    for expected_idx, (label, text, p_idx) in enumerate(doc.specific_objectives, start=1):
        actual_num = int(re.sub(r"\D", "", label) or "0")
        if actual_num != expected_idx:
            findings.append(
                _make_finding(
                    rule,
                    location=f"Specific Objectives (paragraph {p_idx + 1})",
                    evidence_quote=f"Objective labeled '{label}' appears at position {expected_idx} (expected 'SO{expected_idx}').",
                    suggested_fix=f"Renumber '{label}: {text[:50]}...' to 'SO{expected_idx}'.",
                    finding_kind="evidence",
                )
            )
    return findings


def _check_so_action_verbs(doc: ParsedDocument, rule: RuleDefinition) -> list[Finding]:
    approved = {v.lower() for v in rule.parameters.get("approved_verbs", [])}
    disallowed = {v.lower() for v in rule.parameters.get("disallowed_verbs", [])}
    findings: list[Finding] = []
    for label, text, p_idx in doc.specific_objectives:
        words = re.findall(r"[A-Za-z]+", text)
        if not words:
            continue
        first_word = words[0].lower()
        if first_word == "to" and len(words) > 1:
            first_word = words[1].lower()
        if first_word in disallowed:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{label} (paragraph {p_idx + 1})",
                    evidence_quote=f"{label}: \"{text[:120]}\" (starts with disallowed verb '{first_word}')",
                    suggested_fix=f"Replace '{first_word}' with a measurable action verb (e.g. design, implement, evaluate, compare, validate).",
                    finding_kind="evidence",
                )
            )
        elif approved and first_word not in approved:
            findings.append(
                _make_finding(
                    rule,
                    location=f"{label} (paragraph {p_idx + 1})",
                    evidence_quote=f"{label}: \"{text[:120]}\" (leading verb '{first_word}' is not in approved list)",
                    suggested_fix=f"Start {label} with a measurable action verb such as analyze, design, implement, evaluate, or validate.",
                    finding_kind="evidence",
                )
            )
    return findings


EVALUATORS = {
    "required_sections": _check_required_sections,
    "required_chapters": _check_required_chapters,
    "chapter_order": _check_chapter_order,
    "require_appendices": _check_require_appendices,
    "front_matter_flag": _check_front_matter_flag,
    "abstract_length": _check_abstract_length,
    "abstract_keywords": _check_abstract_keywords,
    "max_heading_depth": _check_max_heading_depth,
    "heading_numbering_sequence": _check_heading_numbering_sequence,
    "table_captions": _check_table_captions,
    "figure_captions": _check_figure_captions,
    "caption_cross_references": _check_caption_cross_references,
    "page_margins": _check_page_margins,
    "citations_match_references": _check_citations_match_references,
    "references_are_cited": _check_references_are_cited,
    "citation_first_order": _check_citation_first_order,
    "min_references": _check_min_references,
    "so_count": _check_so_count,
    "so_numbering": _check_so_numbering,
    "so_action_verbs": _check_so_action_verbs,
}


def rank_and_deduplicate(findings: list[Finding]) -> list[Finding]:
    """Deduplicate identical findings and rank by severity, then rule_id."""
    seen: set[tuple[str, str, str]] = set()
    unique: list[Finding] = []
    for f in findings:
        key = (f.rule_id, f.location, f.evidence_quote)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return sorted(unique, key=lambda f: (SEVERITY_RANK.get(f.severity, 99), f.rule_id))


def run_deterministic(
    parsed_doc: ParsedDocument,
    rule_set: RuleSet,
) -> tuple[list[Finding], list[str], list[dict[str, str]]]:
    """Evaluate all applicable deterministic rules with per-rule fault isolation.

    Returns:
        (findings, checked_rule_ids, unchecked_rules)
    """
    findings: list[Finding] = []
    checked: list[str] = []
    unchecked: list[dict[str, str]] = []

    for rule in rule_set.rules:
        if not rule.applies_to(parsed_doc.context):
            continue
        if rule.check_type != "deterministic":
            unchecked.append(
                {
                    "rule_id": rule.rule_id,
                    "reason": "Semantic check deferred to Sprint 2 (local LLM + FAISS RAG)",
                    "guideline_clause": rule.guideline_clause,
                }
            )
            continue

        check_name = str(rule.parameters.get("check", ""))
        evaluator = EVALUATORS.get(check_name)
        if evaluator is None:
            unchecked.append(
                {
                    "rule_id": rule.rule_id,
                    "reason": f"Unknown deterministic evaluator '{check_name}'",
                    "guideline_clause": rule.guideline_clause,
                }
            )
            continue

        try:
            rule_findings = evaluator(parsed_doc, rule)
            findings.extend(rule_findings)
            checked.append(rule.rule_id)
        except Exception as exc:  # Fault isolation per SDS Listing 3.1
            unchecked.append(
                {
                    "rule_id": rule.rule_id,
                    "reason": f"Rule error: {exc}",
                    "guideline_clause": rule.guideline_clause,
                }
            )

    return rank_and_deduplicate(findings), checked, unchecked
