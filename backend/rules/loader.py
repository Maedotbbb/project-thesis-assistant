"""Atomic YAML/JSON rule-set loader with rollback-safe activation (FR-03, FR-18, SR-06)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from backend.rules.schema import (
    DEFAULT_SCHEMA_PATH,
    RuleDefinition,
    RuleSet,
    RuleSetValidationError,
    RuleValidationFault,
    validate_rule_set_dict,
)


def parse_rule_set_text(raw_text: str, *, suffix: str = ".yaml") -> Any:
    """Parse YAML or JSON rule-set text safely."""
    try:
        if suffix.lower() == ".json":
            return json.loads(raw_text)
        return yaml.safe_load(raw_text)
    except (yaml.YAMLError, json.JSONDecodeError) as exc:
        raise RuleSetValidationError(
            [RuleValidationFault(rule_id=None, field="$", error=f"Syntax error: {exc}")]
        ) from exc


def build_rule_set(
    payload: Any,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> RuleSet:
    """Validate and construct an immutable RuleSet object."""
    faults = validate_rule_set_dict(payload, schema_path=schema_path)
    if faults:
        raise RuleSetValidationError(faults)

    rules: list[RuleDefinition] = []
    for item in payload["rules"]:
        rules.append(
            RuleDefinition(
                rule_id=item["rule_id"],
                description=item["description"],
                guideline_clause=item["guideline_clause"],
                category=item.get("category", "semantic" if item["check_type"] == "semantic" else "structure"),
                check_type=item["check_type"],
                finding_kind=item["finding_kind"],
                severity=item["severity"],
                applicable_contexts=tuple(item["applicable_contexts"]),
                parameters=dict(item.get("parameters", {})),
            )
        )

    return RuleSet(
        rule_set_id=payload["rule_set_id"],
        version=str(payload["version"]),
        guideline_version=str(payload["guideline_version"]),
        supported_contexts=tuple(dict(c) for c in payload["supported_contexts"]),
        rules=tuple(rules),
    )


def load_rule_set_file(
    file_path: Path | str,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> RuleSet:
    """Load and atomically validate a YAML/JSON rule set from disk."""
    path = Path(file_path)
    if not path.exists():
        raise RuleSetValidationError(
            [RuleValidationFault(rule_id=None, field="file", error=f"Rule file not found: {path}")]
        )
    raw = parse_rule_set_text(path.read_text(encoding="utf-8"), suffix=path.suffix)
    return build_rule_set(raw, schema_path=schema_path)


class RuleSetRegistry:
    """Holds the currently active RuleSet; invalid reloads leave it untouched (SR-06)."""

    def __init__(self, initial: RuleSet | None = None) -> None:
        self._active: RuleSet | None = initial
        self._history: dict[str, RuleSet] = {}
        if initial is not None:
            self._history[initial.rule_set_id] = initial

    @property
    def active(self) -> RuleSet | None:
        return self._active

    def load_and_activate(self, file_path: Path | str) -> RuleSet:
        """Validate new rule set atomically; on error, keep previous active set."""
        candidate = load_rule_set_file(file_path)
        self._active = candidate
        self._history[candidate.rule_set_id] = candidate
        return candidate

    def rollback(self, rule_set_id: str) -> RuleSet:
        if rule_set_id not in self._history:
            raise KeyError(f"Unknown rule_set_id: {rule_set_id}")
        self._active = self._history[rule_set_id]
        return self._active
