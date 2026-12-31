"""Integration tests for Sprint 1 REST API, FIFO queue, and HTTP 404 session isolation."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.config import Settings
from backend.api.main import create_app
from tests.conftest import build_compliant_fyp1_docx


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        database_path=tmp_path / "test.sqlite3",
        upload_dir=tmp_path / "uploads",
        export_dir=tmp_path / "exports",
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_upload_poll_report_and_cross_session_404(tmp_path: Path):
    raw = build_compliant_fyp1_docx(abstract_words=150)

    with _make_client(tmp_path) as client:
        # 1. Upload valid .docx
        resp = client.post(
            "/api/v1/documents/check",
            files={"file": ("draft.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"context_level": "undergraduate", "context_type": "fyp1_document"},
        )
        assert resp.status_code == 202
        body = resp.json()
        job_id = body["job_id"]
        assert body["status"] == "Queued"

        # 2. Poll until completed
        job_data = {}
        for _ in range(40):
            poll = client.get(f"/api/v1/jobs/{job_id}")
            assert poll.status_code == 200
            job_data = poll.json()
            if job_data["status"] in ("Completed", "Failed", "Rejected"):
                break
            time.sleep(0.05)

        assert job_data["status"] == "Completed"
        report_id = job_data["report_id"]
        assert report_id

        # 3. Retrieve advisory report
        rep = client.get(f"/api/v1/reports/{report_id}")
        assert rep.status_code == 200
        rep_json = rep.json()
        assert "ADVISORY REPORT" in rep_json["header_metadata"]["advisory_notice"]
        assert len(rep_json["unchecked_rules"]) >= 1
        assert any(f["rule_id"] == "DET-FM-04" for f in rep_json["findings"])

        # 4. Different session must receive uniform HTTP 404 (anti-enumeration)
        other_client = TestClient(client.app)
        assert other_client.get(f"/api/v1/jobs/{job_id}").status_code == 404
        assert other_client.get(f"/api/v1/reports/{report_id}").status_code == 404


def test_reject_non_docx_upload(tmp_path: Path):
    with _make_client(tmp_path) as client:
        resp = client.post(
            "/api/v1/documents/check",
            files={"file": ("draft.pdf", b"%PDF-1.4", "application/pdf")},
            data={"context_level": "undergraduate", "context_type": "fyp1_document"},
        )
        assert resp.status_code == 400


def test_cancel_endpoint_returns_404_for_unknown_job(tmp_path: Path):
    with _make_client(tmp_path) as client:
        assert client.post("/api/v1/jobs/nonexistent-id/cancel").status_code == 404
