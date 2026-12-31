"""Typed models and JSON Schema validator for versioned rule sets (FR-03, FR-18, SR-06)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "rulesets" / "rule_schema.json"


@dataclass(frozen=True)
class RuleDefinition:
    """Immutable rule loaded from a validated YAML/JSON rule set."""

    rule_id: str
    description: str
    guideline_clause: str
    check_type: str  # "deterministic" | "semantic"
    finding_kind: str  # "evidence" | "absence"
    severity: str  # "critical" | "major" | "minor" | "advisory"
    applicable_contexts: tuple[str, ...]
    parameters: dict[str, Any] = field(default_factory=dict)
    category: str = "structure"

    def applies_to(self, context: str) -> bool:
        return context in self.applicable_contexts


@dataclass(frozen=True)
class RuleSet:
    """Immutable validated rule-set snapshot."""

    rule_set_id: str
    version: str
    guideline_version: str
    supported_contexts: tuple[dict[str, str], ...]
    rules: tuple[RuleDefinition, ...]

    def deterministic_rules_for(self, context: str) -> list[RuleDefinition]:
        return [r for r in self.rules if r.check_type == "deterministic" and r.applies_to(context)]

    def semantic_rules_for(self, context: str) -> list[RuleDefinition]:
        return [r for r in self.rules if r.check_type == "semantic" and r.applies_to(context)]

    def as_db_rules(self) -> list[dict[str, Any]]:
        return [
            {
                "rule_id": r.rule_id,
                "description": r.description,
                "guideline_clause": r.guideline_clause,
                "check_type": r.check_type,
                "finding_kind": r.finding_kind,
                "severity": r.severity,
                "applicable_contexts": list(r.applicable_contexts),
                "parameters": dict(r.parameters),
            }
            for r in self.rules
        ]


@dataclass(frozen=True)
class RuleValidationFault:
    """Named validation fault reported atomically on invalid rule-set load."""

    rule_id: str | None
    field: str
    error: str

    def to_dict(self) -> dict[str, str | None]:
        return {"rule_id": self.rule_id, "field": self.field, "error": self.error}


class RuleSetValidationError(ValueError):
    """Raised when a YAML/JSON rule set fails atomic schema validation."""

    def __init__(self, faults: list[RuleValidationFault]) -> None:
        self.faults = faults
        summary = "; ".join(
            f"{f.rule_id or 'ruleset'}.{f.field}: {f.error}" for f in faults[:5]
        )
        super().__init__(f"Rule-set validation failed ({len(faults)} fault(s)): {summary}")


def validate_rule_set_dict(
    payload: Any,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> list[RuleValidationFault]:
    """Validate a raw dict against rule_schema.json and semantic uniqueness checks."""
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    faults: list[RuleValidationFault] = []

    if not isinstance(payload, dict):
        return [
            RuleValidationFault(
                rule_id=None,
                field="$",
                error="Rule set root must be a YAML/JSON object.",
            )
        ]

    for err in sorted(validator.iter_errors(payload), key=lambda e: list(e.path)):
        path_parts = list(err.path)
        rule_id: str | None = None
        if len(path_parts) >= 2 and path_parts[0] == "rules" and isinstance(path_parts[1], int):
            rules_list = payload.get("rules")
            if isinstance(rules_list, list) and path_parts[1] < len(rules_list):
                entry = rules_list[path_parts[1]]
                if isinstance(entry, dict):
                    rid = entry.get("rule_id")
                    if isinstance(rid, str):
                        rule_id = rid
        field_name = ".".join(str(p) for p in path_parts) if path_parts else "$"
        faults.append(RuleValidationFault(rule_id=rule_id, field=field_name, error=err.message))

    # Additional invariant: no duplicate rule_id within a rule set.
    rules_raw = payload.get("rules")
    if isinstance(rules_raw, list):
        seen: set[str] = set()
        for idx, item in enumerate(rules_raw):
            if not isinstance(item, dict):
                continue
            rid = item.get("rule_id")
            if isinstance(rid, str):
                if rid in seen:
                    faults.append(
                        RuleValidationFault(
                            rule_id=rid,
                            field=f"rules.{idx}.rule_id",
                            error=f"Duplicate rule_id '{rid}'.",
                        )
                    )
                seen.add(rid)

    return faults
