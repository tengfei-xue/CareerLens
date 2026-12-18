"""Start job discovery from saved profile context without an extra user step."""

from __future__ import annotations

from sqlalchemy.engine import Engine

from cr_core.job_intent import derive_job_intent
from cr_core.sources.jobs.storage import ensure_discovery_run
from cr_core.tenancy import WorkspaceContext

AUTO_DISCOVERY_LIMIT = 30


def ensure_profile_discovery(
    engine: Engine,
    identity: WorkspaceContext,
    profile: dict,
) -> dict | None:
    """Use an explicit target, or the strongest profile-backed provisional target."""
    intent = derive_job_intent(profile)
    if intent["status"] == "confirmed":
        target = intent.get("target")
    elif intent["status"] == "suggested" and intent["candidates"]:
        target = intent["candidates"][0]["target"]
    else:
        return None
    if not isinstance(target, str) or not target.strip():
        return None
    content = profile.get("content") if isinstance(profile, dict) else None
    basics = content.get("basics") if isinstance(content, dict) else None
    raw_city = basics.get("job_city") if isinstance(basics, dict) else None
    city = raw_city.strip() if isinstance(raw_city, str) and raw_city.strip() else None
    return ensure_discovery_run(
        engine,
        identity,
        query=target.strip(),
        city=city,
        limit=AUTO_DISCOVERY_LIMIT,
    )
