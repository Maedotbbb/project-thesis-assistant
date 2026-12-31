"""Typed data structures for the two-tier .docx parser (FR-02)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SourceLocation:
    """Human-readable document location for evidence provenance (NFR-08)."""

    section_title: str
    paragraph_index: int
    element_type: str = "paragraph"

    def format(self) -> str:
        return f"{self.section_title} ({self.element_type} {self.paragraph_index + 1})"


@dataclass(frozen=True)
class TextSpan:
    """Verified verbatim span returned by ParsedDocument.locate(quote)."""

    text: str
    location: str
    paragraph_index: int


@dataclass(frozen=True)
class Heading:
    """Parsed heading element with optional numeric prefix (e.g. '1.2.3')."""

    text: str
    level: int
    number: str | None
    paragraph_index: int
    is_chapter: bool = False


@dataclass(frozen=True)
class Section:
    """Document section bounded by its heading and subsequent headings."""

    title: str
    level: int
    number: str | None
    start_paragraph: int
    end_paragraph: int
    paragraphs: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        return "\n".join(self.paragraphs)

    @property
    def word_count(self) -> int:
        return len(self.full_text.split())


@dataclass(frozen=True)
class FrontMatter:
    """Extracted front-matter flags and abstract metadata (FR-05)."""

    has_title_page: bool = False
    has_declaration: bool = False
    has_approval_sheet: bool = False
    has_acknowledgements: bool = False
    has_abstract: bool = False
    abstract_text: str = ""
    abstract_word_count: int = 0
    has_keywords: bool = False
    keywords: list[str] = field(default_factory=list)
    has_toc: bool = False
    has_toc_field: bool = False
    has_list_of_tables: bool = False
    has_list_of_figures: bool = False
    has_list_of_abbreviations: bool = False
    front_matter_order: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Caption:
    """Extracted figure or table caption with number and placement."""

    kind: str  # "figure" | "table"
    label: str  # e.g. "Figure 3.1" or "Table 2.1"
    number: str | None
    text: str
    paragraph_index: int
    placement: str  # "above" | "below" | "standalone"
    is_bold_label: bool = False


@dataclass(frozen=True)
class TableItem:
    """Extracted Word table with optional linked caption."""

    index: int
    paragraph_anchor: int
    row_count: int
    col_count: int
    caption: Caption | None = None


@dataclass(frozen=True)
class FigureItem:
    """Extracted drawing/figure with optional linked caption."""

    index: int
    paragraph_anchor: int
    caption: Caption | None = None


@dataclass(frozen=True)
class Citation:
    """IEEE numeric in-text citation (e.g. [1], [2, 3], [4]-[6])."""

    number: int
    raw: str
    paragraph_index: int
    section_title: str


@dataclass(frozen=True)
class ReferenceEntry:
    """Parsed entry from the References section."""

    number: int | None
    raw: str
    paragraph_index: int


@dataclass
class ParsedDocument:
    """Structured document representation emitted by Stage 1 (FR-02)."""

    document_id: str
    context: str  # e.g. "undergraduate:fyp1_document"
    filename: str
    paragraphs: list[str] = field(default_factory=list)
    headings: list[Heading] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    front_matter: FrontMatter = field(default_factory=FrontMatter)
    tables: list[TableItem] = field(default_factory=list)
    figures: list[FigureItem] = field(default_factory=list)
    captions: list[Caption] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    references: list[ReferenceEntry] = field(default_factory=list)
    footnotes: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    page_margins_inches: dict[str, float] = field(default_factory=dict)
    xml_fields: list[str] = field(default_factory=list)
    specific_objectives: list[tuple[str, str, int]] = field(default_factory=list)
    has_general_objective: bool = False
    general_objective_text: str = ""
    has_appendices: bool = False
    appendix_labels: list[str] = field(default_factory=list)
    word_count: int = 0
    parser_warnings: list[str] = field(default_factory=list)

    def locate(self, quote: str) -> TextSpan | None:
        """Locate a verbatim quote inside the parsed document (BR-08)."""
        normalized_quote = re.sub(r"\s+", " ", quote).strip().lower()
        if not normalized_quote:
            return None
        for idx, para in enumerate(self.paragraphs):
            normalized_para = re.sub(r"\s+", " ", para).strip()
            if normalized_quote in normalized_para.lower():
                sec_title = self._section_title_for_index(idx)
                return TextSpan(
                    text=normalized_para,
                    location=f"{sec_title} (paragraph {idx + 1})",
                    paragraph_index=idx,
                )
        return None

    def find_section(self, *keywords: str) -> Section | None:
        """Return first section whose title matches any keyword (case-insensitive)."""
        lowered = [k.lower() for k in keywords]
        for section in self.sections:
            title_l = section.title.lower()
            if any(k in title_l for k in lowered):
                return section
        return None

    def section_for_index(self, paragraph_index: int) -> str:
        return self._section_title_for_index(paragraph_index)

    def _section_title_for_index(self, paragraph_index: int) -> str:
        for section in self.sections:
            if section.start_paragraph <= paragraph_index <= section.end_paragraph:
                return section.title
        return "Document Body"
