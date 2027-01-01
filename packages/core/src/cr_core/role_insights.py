"""Account-scoped outcomes and practice priorities for the active job board."""

from sqlalchemy import Engine, text

from cr_core.research.catalog import latest_role_reports
from cr_core.role_progress import review_practice_id
from cr_core.tenancy import WorkspaceContext, workspace_session

# Resolve the latest version before excluding archived jobs. Reading only grouped
# fields keeps private notes out of the board and avoids counting rounds as jobs.
_ACTIVE_REVIEWS = """
    WITH latest AS (
        SELECT DISTINCT ON (role_id) role_id,archived FROM role_versions
        WHERE workspace_id=:workspace AND owner_id=:actor
        ORDER BY role_id,revision DESC
    ), active AS (
        SELECT l.role_id,p.stage FROM latest l LEFT JOIN role_progress p
            ON p.workspace_id=:workspace AND p.owner_id=:actor AND p.role_id=l.role_id
        WHERE NOT l.archived
    ), reviews AS (
        SELECT r.id,r.role_id,r.revision,r.interview_date,r.next_practice,r.outcome,r.rejection_reason
        FROM interview_reviews r JOIN active a ON a.role_id=r.role_id
        WHERE r.workspace_id=:workspace AND r.owner_id=:actor
    )
"""


def role_insights(engine: Engine, identity: WorkspaceContext) -> dict:
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id}
    with workspace_session(engine, identity, read_only=True) as session:
        summary = (
            session.execute(
                text(
                    _ACTIVE_REVIEWS
                    + """
            SELECT (SELECT count(*) FROM active WHERE stage='applied') AS applied,
                count(DISTINCT a.role_id) FILTER (WHERE a.stage='applied') AS interviewed,
                count(*) FILTER (WHERE outcome='pending') AS pending,
                count(*) FILTER (WHERE outcome IN ('passed','offer')) AS passed,
                count(*) FILTER (WHERE outcome='rejected') AS rejected,
                count(DISTINCT a.role_id) FILTER (WHERE outcome='offer') AS offers,
                (SELECT jsonb_object_agg(reason,amount) FROM (
                    SELECT rejection_reason AS reason, count(*) AS amount FROM reviews
                    WHERE rejection_reason IS NOT NULL GROUP BY rejection_reason
                ) reasons) AS reasons
            FROM reviews r JOIN active a ON a.role_id=r.role_id
        """
                ),
                params,
            )
            .mappings()
            .one()
        )
        suggestions = []
        if summary["pending"] + summary["passed"] + summary["rejected"]:
            suggestions = _review_priorities(session, params)
        return {
            **summary,
            "reasons": summary["reasons"] or {},
            "priorities": suggestions,
            "reports": latest_role_reports(session, identity),
        }


def _review_priorities(session, params: dict) -> list[dict]:
    # At most 500 schedule rows can hide a suggestion. Keep only the most
    # recent occurrence of a repeated exercise within a role.
    rows = session.execute(
        text(
            _ACTIVE_REVIEWS
            + """
        SELECT id,role_id,revision,next_practice,occurrences FROM (
            SELECT *, count(*) OVER topic AS occurrences,
                   row_number() OVER (topic ORDER BY interview_date DESC,id DESC) AS rank
            FROM reviews WHERE next_practice<>''
            WINDOW topic AS (PARTITION BY role_id,lower(btrim(next_practice)))
        ) ranked WHERE rank=1
        ORDER BY occurrences DESC,interview_date DESC,id DESC LIMIT 503
    """
        ),
        params,
    ).all()
    if not rows:
        return []
    scheduled = set(
        session.scalars(
            text("""
        SELECT item->>'id' FROM preparation_schedules s
        CROSS JOIN LATERAL jsonb_array_elements(s.items_json) item
        WHERE s.workspace_id=:workspace AND s.owner_id=:actor
    """),
            params,
        )
    )
    return [
        dict(row._mapping)
        for row in rows
        if str(review_practice_id(row.id, row.role_id, row.next_practice)) not in scheduled
    ][:3]
