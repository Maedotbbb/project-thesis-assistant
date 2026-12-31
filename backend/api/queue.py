"""In-process FIFO job queue executing compliance jobs sequentially."""

from __future__ import annotations

import logging
import queue
import threading
import uuid
from typing import Callable

from backend.api.db import Database, utc_now_iso

logger = logging.getLogger(__name__)

JobHandler = Callable[[str, threading.Event], None]


class LocalJobQueue:
    """Sequential FIFO background queue preventing host oversubscription (NFR-12)."""

    def __init__(self, db: Database, handler: JobHandler) -> None:
        self._db = db
        self._handler = handler
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._started = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._worker = threading.Thread(
                target=self._run_loop,
                name="pta-fifo-worker",
                daemon=True,
            )
            self._worker.start()
            self._started = True

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._queue.put(None)
            worker = self._worker
            self._started = False
        if worker is not None:
            worker.join(timeout=5.0)

    def enqueue(self, job_id: str) -> None:
        cancel_event = threading.Event()
        with self._lock:
            self._cancel_events[job_id] = cancel_event
        self._queue.put(job_id)

    def cancel(self, job_id: str) -> bool:
        """Signal cancellation for a queued or running job."""
        with self._lock:
            event = self._cancel_events.get(job_id)
            if event is not None:
                event.set()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT status FROM jobs WHERE job_id = ?;", (job_id,)
            ).fetchone()
            if row is None:
                return False
            if row["status"] in ("Completed", "Failed", "Rejected"):
                return False
            conn.execute(
                "UPDATE jobs SET status = 'Cancelled', updated_at = ? WHERE job_id = ?;",
                (utc_now_iso(), job_id),
            )
        return True

    def _run_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                self._queue.task_done()
                break
            with self._lock:
                cancel_event = self._cancel_events.get(job_id, threading.Event())
            try:
                if cancel_event.is_set():
                    continue
                self._handler(job_id, cancel_event)
            except Exception:
                error_ref = f"ERR-{uuid.uuid4().hex[:8].upper()}"
                logger.exception("Job %s failed with error_ref=%s", job_id, error_ref)
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'Failed', error_ref = ?, updated_at = ?
                        WHERE job_id = ? AND status != 'Cancelled';
                        """,
                        (error_ref, utc_now_iso(), job_id),
                    )
            finally:
                with self._lock:
                    self._cancel_events.pop(job_id, None)
                self._queue.task_done()
