"""Unit tests for rule-set schema validation and atomic rejection (FR-03, FR-18, SR-06)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.rules.loader import RuleSetRegistry, load_rule_set_file
from backend.rules.schema import RuleSetValidationError

RULESETS_DIR = Path(__file__).resolve().parents[1] / "rulesets"


def test_ug_fyp1_ruleset_has_at_least_30_rules_with_clauses():
    rs = load_rule_set_file(RULESETS_DIR / "ug-fyp1-v1.2.yaml")
    assert rs.rule_set_id == "ug-fyp1-v1.2"
    assert len(rs.rules) >= 30
    for rule in rs.rules:
        assert rule.guideline_clause.strip() != ""


def test_pg_thesis_demo_ruleset_has_at_least_5_rules():
    rs = load_rule_set_file(RULESETS_DIR / "pg-thesis-demo-v1.0.yaml")
    assert rs.rule_set_id == "pg-thesis-demo-v1.0"
    assert len(rs.rules) >= 5


def test_invalid_ruleset_rejected_atomically_preserving_active(tmp_path: Path):
    valid_rs = load_rule_set_file(RULESETS_DIR / "ug-fyp1-v1.2.yaml")
    registry = RuleSetRegistry(initial=valid_rs)

    bad_file = tmp_path / "bad_rules.yaml"
    bad_file.write_text(
        """
rule_set_id: "bad-set-v1"
version: "1.0"
guideline_version: "2.0"
supported_contexts:
  - level: "undergraduate"
    doc_type: "fyp1_document"
rules:
  - rule_id: "DET-BAD-01"
    description: "Missing guideline_clause should fail."
    check_type: "deterministic"
    finding_kind: "evidence"
    severity: "major"
    applicable_contexts: ["undergraduate:fyp1_document"]
    parameters: {}
""",
        encoding="utf-8",
    )

    with pytest.raises(RuleSetValidationError) as exc_info:
        registry.load_and_activate(bad_file)

    assert any(f.rule_id == "DET-BAD-01" for f in exc_info.value.faults)
    # Previous valid rule set must remain active.
    assert registry.active is not None
    assert registry.active.rule_set_id == "ug-fyp1-v1.2"
