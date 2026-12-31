"""SQLite metadata store for Sprint 1 (PRAGMA foreign_keys = ON, WAL mode)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    uploader_id TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    context_level TEXT NOT NULL,
    context_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    retention_expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_sets (
    rule_set_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    guideline_version TEXT NOT NULL,
    supported_contexts TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rules (
    rule_id TEXT NOT NULL,
    rule_set_id TEXT NOT NULL,
    description TEXT NOT NULL,
    guideline_clause TEXT NOT NULL,
    check_type TEXT NOT NULL CHECK (check_type IN ('deterministic', 'semantic')),
    finding_kind TEXT NOT NULL CHECK (finding_kind IN ('evidence', 'absence')),
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'major', 'minor', 'advisory')),
    applicable_contexts TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    PRIMARY KEY (rule_set_id, rule_id),
    FOREIGN KEY (rule_set_id) REFERENCES rule_sets(rule_set_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    rule_set_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'Uploaded', 'Validating', 'Rejected', 'Queued',
            'Parsing', 'Deterministic checking', 'Semantic checking',
            'Degraded', 'Completed', 'Cancelled', 'Failed'
        )
    ),
    semantic_progress INTEGER NOT NULL DEFAULT 0,
    deterministic_findings_json TEXT NOT NULL DEFAULT '[]',
    report_id TEXT,
    error_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE,
    FOREIGN KEY (rule_set_id) REFERENCES rule_sets(rule_set_id)
);

CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE,
    document_id TEXT NOT NULL,
    rule_set_id TEXT NOT NULL,
    rule_set_version TEXT NOT NULL,
    guideline_version TEXT NOT NULL,
    model_name_version TEXT NOT NULL,
    rules_checked_json TEXT NOT NULL DEFAULT '[]',
    rules_not_checked_json TEXT NOT NULL DEFAULT '[]',
    summary_counts_json TEXT NOT NULL DEFAULT '{}',
    generated_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE,
    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE,
    FOREIGN KEY (rule_set_id) REFERENCES rule_sets(rule_set_id)
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    guideline_clause TEXT NOT NULL,
    check_type TEXT NOT NULL CHECK (check_type IN ('deterministic', 'semantic')),
    finding_kind TEXT NOT NULL CHECK (finding_kind IN ('evidence', 'absence')),
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'major', 'minor', 'advisory')),
    category TEXT NOT NULL,
    location TEXT NOT NULL,
    evidence_quote TEXT NOT NULL,
    confidence REAL NOT NULL,
    suggested_fix TEXT NOT NULL,
    FOREIGN KEY (report_id) REFERENCES reports(report_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_docs_owner
    ON documents(uploader_id, retention_expires_at);
CREATE INDEX IF NOT EXISTS idx_jobs_status
    ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_findings_report
    ON findings(report_id, severity);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thin SQLite wrapper enforcing foreign keys and WAL mode."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)

    def upsert_rule_set(
        self,
        *,
        rule_set_id: str,
        version: str,
        guideline_version: str,
        supported_contexts: list[dict[str, str]],
        rules: list[dict[str, Any]],
        is_active: bool = False,
    ) -> None:
        now = utc_now_iso()
        with self.transaction() as conn:
            if is_active:
                conn.execute("UPDATE rule_sets SET is_active = 0;")
            conn.execute(
                """
                INSERT INTO rule_sets (
                    rule_set_id, version, guideline_version, supported_contexts, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(rule_set_id) DO UPDATE SET
                    version = excluded.version,
                    guideline_version = excluded.guideline_version,
                    supported_contexts = excluded.supported_contexts,
                    is_active = excluded.is_active
                """,
                (
                    rule_set_id,
                    version,
                    guideline_version,
                    json.dumps(supported_contexts),
                    1 if is_active else 0,
                    now,
                ),
            )
            conn.execute("DELETE FROM rules WHERE rule_set_id = ?;", (rule_set_id,))
            conn.executemany(
                """
                INSERT INTO rules (
                    rule_id, rule_set_id, description, guideline_clause,
                    check_type, finding_kind, severity, applicable_contexts, parameters_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["rule_id"],
                        rule_set_id,
                        r["description"],
                        r["guideline_clause"],
                        r["check_type"],
                        r["finding_kind"],
                        r["severity"],
                        json.dumps(r["applicable_contexts"]),
                        json.dumps(r.get("parameters", {})),
                    )
                    for r in rules
                ],
            )
