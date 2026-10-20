from functools import lru_cache
from uuid import UUID

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.tenancy import require_application_role
from sqlalchemy import text

from cr_worker.app import app


@lru_cache
def engine():
    return create_db_engine(get_settings())


@app.task(bind=True, name="cr.infrastructure.check", max_retries=1)
def infrastructure_check(self, check_id: str, mode: str = "success") -> dict:
    """Synthetic local diagnostic only. PostgreSQL records the authoritative outcome."""
    check_id = str(UUID(check_id))
    if mode not in {"success", "retry_once", "fail"}:
        raise ValueError("Unknown infrastructure diagnostic mode")
    status = (
        "retry"
        if mode == "retry_once" and self.request.retries == 0
        else ("failed" if mode == "fail" else "succeeded")
    )
    with engine().begin() as conn:
        require_application_role(conn)
        conn.execute(
            text("""
            INSERT INTO infrastructure_checks (id, status, attempts)
            VALUES (:id, :status, 1)
            ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status,
                attempts=infrastructure_checks.attempts+1, updated_at=now()
        """),
            {"id": UUID(check_id), "status": status},
        )
    if status == "retry":
        raise self.retry(exc=RuntimeError("Synthetic transient diagnostic failure"), countdown=1)
    if status == "failed":
        raise ValueError("Synthetic terminal diagnostic failure")
    return {"check_id": check_id, "status": status}
