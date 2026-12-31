"""FastAPI application — Sprint 1 Core Pipeline REST API."""

from __future__ import annotations

import json
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.config import Settings, get_settings
from backend.api.db import Database, utc_now_iso
from backend.api.queue import LocalJobQueue
from backend.api.security import get_or_create_session_id, raise_not_found, require_session_id

SUPPORTED_CONTEXTS: set[tuple[str, str]] = {
    ("undergraduate", "proposal"),
    ("undergraduate", "fyp1_document"),
    ("undergraduate", "final_report"),
    ("postgraduate", "thesis"),
}

ADVISORY_NOTICE = "ADVISORY REPORT - NOT A GRADE."
SPRINT1_MODEL_LABEL = "deterministic-only (Sprint 1; local LLM deferred to Sprint 2)"


def _default_pipeline_handler(db: Database, job_id: str, cancel_event: threading.Event) -> None:
    """Placeholder handler replaced in Commit 4 with the parser + deterministic rule engine."""
    now = utc_now_iso()
    if cancel_event.is_set():
        return
    with db.transaction() as conn:
        job = conn.execute(
            "SELECT job_id, document_id, rule_set_id FROM jobs WHERE job_id = ?;",
            (job_id,),
        ).fetchone()
        if job is None:
            return
        report_id = str(uuid.uuid4())
        conn.execute(
            """
            UPDATE jobs
            SET status = 'Completed', report_id = ?, updated_at = ?
            WHERE job_id = ? AND status != 'Cancelled';
            """,
            (report_id, now, job_id),
        )
        conn.execute(
            """
            INSERT INTO reports (
                report_id, job_id, document_id, rule_set_id, rule_set_version,
                guideline_version, model_name_version, rules_checked_json,
                rules_not_checked_json, summary_counts_json, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', '[]', '{}', ?);
            """,
            (
                report_id,
                job_id,
                job["document_id"],
                job["rule_set_id"],
                "pending",
                "2.0 (Oct. 2026)",
                SPRINT1_MODEL_LABEL,
                now,
            ),
        )


def create_app(
    settings: Settings | None = None,
    pipeline_handler_factory: Any | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_directories()
    db = Database(cfg.database_path)

    def _run_job(job_id: str, cancel_event: threading.Event) -> None:
        if pipeline_handler_factory is not None:
            pipeline_handler_factory(db, cfg)(job_id, cancel_event)
        else:
            _default_pipeline_handler(db, job_id, cancel_event)

    job_queue = LocalJobQueue(db, _run_job)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        job_queue.start()
        yield
        job_queue.stop()

    app = FastAPI(
        title="Project / Thesis Assistant API",
        version="0.1.0-sprint1",
        description="Locally hosted compliance-checking pipeline (Sprint 1).",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.job_queue = job_queue

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "sprint": "1"}

    @app.post("/api/v1/documents/check", status_code=status.HTTP_202_ACCEPTED)
    async def check_document(
        request: Request,
        response: Response,
        file: UploadFile = File(...),
        context_level: str = Form(...),
        context_type: str = Form(...),
    ) -> dict[str, Any]:
        session_id = get_or_create_session_id(request, response, cfg)
        level = context_level.strip().lower()
        doc_type = context_type.strip().lower()

        if (level, doc_type) not in SUPPORTED_CONTEXTS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported context: {level}:{doc_type}.",
            )

        filename = Path(file.filename or "").name
        if not filename.lower().endswith(".docx"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only .docx files are accepted.",
            )

        payload = await file.read()
        if not payload:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )
        if len(payload) > cfg.max_upload_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File exceeds {cfg.max_upload_size_bytes // (1024 * 1024)} MB limit.",
            )

        document_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())
        saved_path = cfg.upload_dir / f"{document_id}.docx"
        saved_path.write_bytes(payload)

        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        expires_at = (now_dt + timedelta(days=cfg.retention_days)).isoformat()

        with db.transaction() as conn:
            active_rs = conn.execute(
                "SELECT rule_set_id, version FROM rule_sets WHERE is_active = 1 LIMIT 1;"
            ).fetchone()
            if active_rs is None:
                rule_set_id = "ug-fyp1-v1.2"
                rule_set_version = "1.2"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO rule_sets (
                        rule_set_id, version, guideline_version, supported_contexts, is_active, created_at
                    ) VALUES (?, ?, ?, ?, 1, ?);
                    """,
                    (
                        rule_set_id,
                        rule_set_version,
                        "2.0 (Oct. 2026)",
                        json.dumps([]),
                        now,
                    ),
                )
            else:
                rule_set_id = active_rs["rule_set_id"]
                rule_set_version = active_rs["version"]

            conn.execute(
                """
                INSERT INTO documents (
                    document_id, uploader_id, original_filename, context_level,
                    context_type, file_path, uploaded_at, retention_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    document_id,
                    session_id,
                    filename,
                    level,
                    doc_type,
                    str(saved_path),
                    now,
                    expires_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, document_id, rule_set_id, status, semantic_progress,
                    deterministic_findings_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'Queued', 0, '[]', ?, ?);
                """,
                (job_id, document_id, rule_set_id, now, now),
            )

        job_queue.enqueue(job_id)
        return {
            "job_id": job_id,
            "document_id": document_id,
            "status": "Queued",
            "rule_set_version": f"{rule_set_id} ({rule_set_version})",
        }

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: str, request: Request) -> dict[str, Any]:
        session_id = require_session_id(request, cfg)
        with db.transaction() as conn:
            row = conn.execute(
                """
                SELECT j.job_id, j.document_id, j.rule_set_id, j.status,
                       j.semantic_progress, j.deterministic_findings_json,
                       j.report_id, j.error_ref, j.created_at, j.updated_at
                FROM jobs j
                JOIN documents d ON d.document_id = j.document_id
                WHERE j.job_id = ? AND d.uploader_id = ?;
                """,
                (job_id, session_id),
            ).fetchone()
        if row is None:
            raise_not_found()
        return {
            "job_id": row["job_id"],
            "document_id": row["document_id"],
            "status": row["status"],
            "semantic_progress": row["semantic_progress"],
            "deterministic_findings": json.loads(row["deterministic_findings_json"] or "[]"),
            "report_id": row["report_id"],
            "error_ref": row["error_ref"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request) -> dict[str, str]:
        session_id = require_session_id(request, cfg)
        with db.transaction() as conn:
            row = conn.execute(
                """
                SELECT j.job_id, j.status
                FROM jobs j
                JOIN documents d ON d.document_id = j.document_id
                WHERE j.job_id = ? AND d.uploader_id = ?;
                """,
                (job_id, session_id),
            ).fetchone()
        if row is None:
            raise_not_found()
        job_queue.cancel(job_id)
        return {"job_id": job_id, "status": "Cancelled"}

    @app.get("/api/v1/reports/{report_id}")
    def get_report(report_id: str, request: Request) -> dict[str, Any]:
        session_id = require_session_id(request, cfg)
        with db.transaction() as conn:
            report = conn.execute(
                """
                SELECT r.report_id, r.job_id, r.document_id, r.rule_set_id,
                       r.rule_set_version, r.guideline_version, r.model_name_version,
                       r.rules_checked_json, r.rules_not_checked_json,
                       r.summary_counts_json, r.generated_at,
                       d.original_filename, d.context_level, d.context_type
                FROM reports r
                JOIN documents d ON d.document_id = r.document_id
                WHERE r.report_id = ? AND d.uploader_id = ?;
                """,
                (report_id, session_id),
            ).fetchone()
            if report is None:
                raise_not_found()
            finding_rows = conn.execute(
                """
                SELECT finding_id, rule_id, guideline_clause, check_type, finding_kind,
                       severity, category, location, evidence_quote, confidence, suggested_fix
                FROM findings
                WHERE report_id = ?
                ORDER BY CASE severity
                    WHEN 'critical' THEN 1
                    WHEN 'major' THEN 2
                    WHEN 'minor' THEN 3
                    ELSE 4
                END, rule_id;
                """,
                (report_id,),
            ).fetchall()

        rules_checked = json.loads(report["rules_checked_json"] or "[]")
        rules_not_checked = json.loads(report["rules_not_checked_json"] or "[]")
        summary_counts = json.loads(report["summary_counts_json"] or "{}")

        return {
            "report_id": report["report_id"],
            "job_id": report["job_id"],
            "document_id": report["document_id"],
            "document_name": report["original_filename"],
            "context": f"{report['context_level']}:{report['context_type']}",
            "generated_at": report["generated_at"],
            "header_metadata": {
                "advisory_notice": ADVISORY_NOTICE,
                "rule_set_id": report["rule_set_id"],
                "rule_set_version": report["rule_set_version"],
                "guideline_version": report["guideline_version"],
                "model_name_version": report["model_name_version"],
                "rules_checked_count": len(rules_checked),
                "rules_checked": rules_checked,
                "rules_not_checked": rules_not_checked,
            },
            "summary_counts": summary_counts,
            "findings": [dict(f) for f in finding_rows],
            "unchecked_rules": rules_not_checked,
        }

    # Serve thin browser SPA if present.
    if cfg.frontend_dir.exists():
        app.mount("/static", StaticFiles(directory=str(cfg.frontend_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index():
            index_file = cfg.frontend_dir / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file))
            return {"message": "Frontend not yet added."}

    return app


app = create_app()
