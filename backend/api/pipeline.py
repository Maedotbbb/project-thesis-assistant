"""Sprint 1 pipeline runner wiring Stage 1 (parser), Stage 2 (rules), Stage 3 (deterministic)."""

from __future__ import annotations

import json
import threading
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from backend.api.config import Settings
from backend.api.db import Database, utc_now_iso
from backend.parser.docx_parser import DocxValidationError, parse_docx_file
from backend.rules.deterministic import run_deterministic
from backend.rules.loader import load_rule_set_file

SPRINT1_MODEL_LABEL = "deterministic-only (Sprint 1; local LLM deferred to Sprint 2)"


def _select_rule_set_path(cfg: Settings, context_level: str) -> Path:
    if context_level == "postgraduate":
        pg_path = cfg.rulesets_dir / "pg-thesis-demo-v1.0.yaml"
        if pg_path.exists():
            return pg_path
    return cfg.default_ruleset_path


def _summarize_findings(findings_dicts: list[dict[str, Any]]) -> dict[str, Any]:
    by_severity = {"critical": 0, "major": 0, "minor": 0, "advisory": 0}
    by_category: Counter[str] = Counter()
    for f in findings_dicts:
        sev = f.get("severity", "advisory")
        if sev in by_severity:
            by_severity[sev] += 1
        by_category[f.get("category", "structure")] += 1
    return {
        "total": len(findings_dicts),
        "by_severity": by_severity,
        "by_category": dict(sorted(by_category.items())),
    }


def make_sprint1_handler(db: Database, cfg: Settings):
    """Return a JobHandler closure executing Stages 1-3 and building an advisory report."""

    def handle_job(job_id: str, cancel_event: threading.Event) -> None:
        with db.transaction() as conn:
            row = conn.execute(
                """
                SELECT j.job_id, j.document_id, d.file_path, d.context_level,
                       d.context_type, d.original_filename
                FROM jobs j
                JOIN documents d ON d.document_id = j.document_id
                WHERE j.job_id = ? AND j.status != 'Cancelled';
                """,
                (job_id,),
            ).fetchone()
            if row is None:
                return
            conn.execute(
                "UPDATE jobs SET status = 'Parsing', updated_at = ? WHERE job_id = ?;",
                (utc_now_iso(), job_id),
            )

        if cancel_event.is_set():
            return

        context = f"{row['context_level']}:{row['context_type']}"
        rule_set_path = _select_rule_set_path(cfg, row["context_level"])
        rule_set = load_rule_set_file(rule_set_path)

        # Persist rule set snapshot idempotently.
        db.upsert_rule_set(
            rule_set_id=rule_set.rule_set_id,
            version=rule_set.version,
            guideline_version=rule_set.guideline_version,
            supported_contexts=list(rule_set.supported_contexts),
            rules=rule_set.as_db_rules(),
            is_active=(rule_set.rule_set_id == "ug-fyp1-v1.2"),
        )

        try:
            parsed_doc = parse_docx_file(
                row["file_path"],
                document_id=row["document_id"],
                context=context,
                max_upload_bytes=cfg.max_upload_size_bytes,
                max_decompressed_bytes=cfg.max_decompressed_size_bytes,
            )
        except DocxValidationError as exc:
            with db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'Rejected', error_ref = ?, updated_at = ?
                    WHERE job_id = ? AND status != 'Cancelled';
                    """,
                    (str(exc), utc_now_iso(), job_id),
                )
            return

        if cancel_event.is_set():
            return

        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'Deterministic checking', rule_set_id = ?, updated_at = ?
                WHERE job_id = ? AND status != 'Cancelled';
                """,
                (rule_set.rule_set_id, utc_now_iso(), job_id),
            )

        findings, checked_ids, unchecked_rules = run_deterministic(parsed_doc, rule_set)
        findings_dicts = [f.to_dict() for f in findings]
        summary_counts = _summarize_findings(findings_dicts)

        if cancel_event.is_set():
            return

        report_id = str(uuid.uuid4())
        now = utc_now_iso()
        with db.transaction() as conn:
            still_active = conn.execute(
                "SELECT status FROM jobs WHERE job_id = ?;", (job_id,)
            ).fetchone()
            if still_active is None or still_active["status"] == "Cancelled":
                return

            conn.execute(
                """
                INSERT INTO reports (
                    report_id, job_id, document_id, rule_set_id, rule_set_version,
                    guideline_version, model_name_version, rules_checked_json,
                    rules_not_checked_json, summary_counts_json, generated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    report_id,
                    job_id,
                    row["document_id"],
                    rule_set.rule_set_id,
                    rule_set.version,
                    rule_set.guideline_version,
                    SPRINT1_MODEL_LABEL,
                    json.dumps(checked_ids),
                    json.dumps(unchecked_rules),
                    json.dumps(summary_counts),
                    now,
                ),
            )
            conn.executemany(
                """
                INSERT INTO findings (
                    finding_id, report_id, rule_id, guideline_clause, check_type,
                    finding_kind, severity, category, location, evidence_quote,
                    confidence, suggested_fix
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        f.finding_id,
                        report_id,
                        f.rule_id,
                        f.guideline_clause,
                        f.check_type,
                        f.finding_kind,
                        f.severity,
                        f.category,
                        f.location,
                        f.evidence_quote,
                        f.confidence,
                        f.suggested_fix,
                    )
                    for f in findings
                ],
            )
            conn.execute(
                """
                UPDATE jobs
                SET status = 'Completed',
                    semantic_progress = 100,
                    deterministic_findings_json = ?,
                    report_id = ?,
                    updated_at = ?
                WHERE job_id = ? AND status != 'Cancelled';
                """,
                (json.dumps(findings_dicts), report_id, now, job_id),
            )

    return handle_job
