"""Explicit recovery dispatch; the caller retains the key across response loss."""

from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session


def resume_model_publish(
    engine: Engine, identity: WorkspaceContext, task_id: UUID, run_id: UUID, resume_key: str
) -> dict:
    if not isinstance(resume_key, str) or not resume_key.strip() or len(resume_key) > 128:
        raise ResearchTaskError("invalid_resume_key")
    try:
        with workspace_session(engine, identity) as session:
            return session.scalar(
                text("SELECT public.cr_model_resume_publish_run(:task,:run,:key)"),
                {"task": task_id, "run": run_id, "key": resume_key},
            )
    except DBAPIError as exc:
        codes = {
            "P0404": "task_not_found",
            "P0409": "resume_key_conflict",
            "P0422": "model_publish_not_eligible",
            "P0423": "task_cancelled",
            "P0424": "task_paused",
            "P0425": "invalid_resume_key",
        }
        code = codes.get(getattr(exc.orig, "sqlstate", None))
        if code is not None:
            raise ResearchTaskError(code) from None
        raise
