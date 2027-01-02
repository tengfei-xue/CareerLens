"""Role-scoped discovery, reviewed snapshots and publication of saved GitHub links."""

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from cr_core import learning_publication
from cr_core.config import Settings
from cr_core.learning_catalog import reviewed_learning_document
from cr_core.learning_discovery import (
    LearningDiscoveryError,
    discovery_topic_reasons,
    discovery_topics,
    read_learning_preview,
    search_learning_repositories,
)
from cr_core.learning_pagination import paginate_learning_items
from cr_core.learning_refresh import (
    dismissed_learning_urls,
    read_refresh,
    refresh_context_status,
    refresh_learning_now,
    set_learning_dismissal,
    visible_learning_items,
)
from cr_core.learning_results import (
    latest_learning_results,
    learning_bookmarks,
    save_learning_result,
)
from cr_core.preparation import get_role_preparation_context
from cr_core.saved_resources import (
    SavedResourceError,
    bind_saved_source,
    get_saved_resource,
    saved_resource_for_url,
)
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from cr_api.http_errors import error
from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key

logger = logging.getLogger("cr.api")


class LearningDismissal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    url: str = Field(max_length=220)
    dismissed: bool


class DiscoverLearningResources(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    role_id: UUID = Field(strict=False)
    topic: StrictStr | None = Field(default=None, min_length=1, max_length=32)
    page: StrictInt = Field(default=1, ge=1, le=10000)
    page_size: StrictInt = Field(default=8, ge=1, le=8)


class LearningPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    role_id: UUID = Field(strict=False)
    topic: StrictStr = Field(min_length=1, max_length=32)
    repository: StrictStr = Field(pattern=r"^[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def saved_github_repository(url: str | None) -> str | None:
    """Extract an owner/repository pair from a saved GitHub link, or None."""
    if not url:
        return None
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100})/?", url)
    if match is None or match[1].split("/")[1] in {".", ".."}:
        return None
    return match[1]


class LearningPublisher:
    """Limit reviewed snapshot imports across both preparation and discovery routes."""

    def __init__(self, engine: Engine, settings: Settings):
        self.engine = engine
        self.settings = settings
        self.slots = asyncio.Semaphore(1)

    def _publish(self, identity: WorkspaceContext, name: str, *, reviewed: bool):
        publish = (
            learning_publication.publish_learning_document
            if reviewed
            else learning_publication.publish_candidate_document
        )
        client = storage_client(self.settings)
        try:
            return publish(
                self.engine, identity, SnapshotObjects(client, self.settings.minio_bucket), name
            )
        except SourceError as exc:
            if exc.code.startswith("learning_"):
                raise LearningDiscoveryError(exc.code) from None
            logger.warning("Learning source publication failed: %s", exc.code)
            raise LearningDiscoveryError("learning_search_unavailable") from None
        finally:
            client.close()

    async def reviewed(self, identity: WorkspaceContext, topic: str):
        if self.slots.locked():
            raise LearningDiscoveryError("learning_search_rate_limited")
        async with self.slots:
            await run_in_threadpool(self._publish, identity, topic, reviewed=True)

    def bookmark(self, identity: WorkspaceContext, row: dict, repository: str) -> tuple[dict, bool]:
        result = self._publish(identity, repository, reviewed=False)
        bound = bind_saved_source(
            self.engine,
            identity,
            row["url"],
            result.source_id,
            result.source_version_id,
            resource_id=row["id"],
            expected_revision=row["revision"],
        )
        return bound, result.reused


def create_learning_router(
    *,
    engine: Engine,
    redis: Redis,
    publisher: LearningPublisher,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter()
    slots = asyncio.Semaphore(2)

    async def reserve(
        request: Request,
        identity: WorkspaceContext,
        operation: Literal["search", "preview", "publish"],
    ) -> Response | None:
        if slots.locked():
            response = error(request, 429, "LEARNING_SEARCH_BUSY", "Retry search later")
            response.headers["Retry-After"] = "2"
            return response
        key = hashed_key(
            f"cr:rate-limit:learning:{operation}", f"{identity.workspace_id}:{identity.actor_id}"
        )
        try:
            await enforce_sliding_window(redis, key, 1, 10 if operation == "search" else 2)
        except RateLimitExceeded as exc:
            response = error(request, 429, "LEARNING_SEARCH_RATE_LIMITED", "Retry search later")
            response.headers["Retry-After"] = str(exc.retry_after)
            return response
        except RedisError:
            raise LearningDiscoveryError("learning_search_unavailable") from None
        return None

    async def require_candidate(identity: WorkspaceContext, payload: LearningPreviewInput) -> None:
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        if payload.topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        role_revision = context["role"]["revision"]
        profile_revision = context["profile"]["revision"]
        recent = await run_in_threadpool(
            latest_learning_results, engine, identity, payload.role_id, context
        )
        items = recent.get(payload.topic, {}).get("items", [])
        if not any(item["title"] == payload.repository for item in items):
            automatic = (await run_in_threadpool(read_refresh, engine, identity))["result"]
            if (
                not automatic
                or str(automatic["role_id"]) != str(payload.role_id)
                or automatic["role_revision"] != role_revision
                or automatic["profile_revision"] != profile_revision
                or automatic["topic"] != payload.topic
                or not any(item["title"] == payload.repository for item in automatic["items"])
            ):
                raise LearningDiscoveryError("learning_candidate_missing")

    async def publish_bookmark(
        request: Request, identity: WorkspaceContext, row: dict | None
    ) -> tuple[dict, bool] | Response:
        if row is None:
            raise SavedResourceError("saved_resource_not_found")
        repository = saved_github_repository(row["url"])
        if repository is None:
            raise LearningDiscoveryError("learning_repository_invalid")
        if row["source_version_id"] is not None:
            return row, True
        denied = await reserve(request, identity, "publish")
        if denied is not None:
            return denied
        async with slots:
            return await run_in_threadpool(publisher.bookmark, identity, row, repository)

    @router.get("/v1/learning-resources/context/{role_id}")
    async def learning_resource_context(role_id: UUID, request: Request):
        identity = identity_for(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        reasons = discovery_topic_reasons(context)
        recent = await run_in_threadpool(
            latest_learning_results, engine, identity, role_id, context
        )
        return {
            "provider": "github-public-repositories",
            "role_id": role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
            "topics": list(reasons),
            "topic_reasons": reasons,
            "recent_results": [recent[topic] for topic in reasons if topic in recent],
        }

    @router.get("/v1/learning-resources/context/{role_id}/snapshot")
    async def read_learning_snapshot(
        role_id: UUID, request: Request, topic: Annotated[str, Query(min_length=1, max_length=32)]
    ):
        identity = identity_for(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        return await run_in_threadpool(
            learning_publication.reviewed_snapshot_status, engine, identity, topic
        )

    @router.post("/v1/learning-resources/context/{role_id}/snapshot")
    async def import_learning_snapshot(
        role_id: UUID,
        request: Request,
        topic: Annotated[str, Query(min_length=1, max_length=32)],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context) or reviewed_learning_document(topic) is None:
            raise LearningDiscoveryError("learning_topic_invalid")
        current = await run_in_threadpool(
            learning_publication.reviewed_snapshot_status, engine, identity, topic
        )
        if current and current["source_version_id"]:
            return current
        await publisher.reviewed(identity, topic)
        return await run_in_threadpool(
            learning_publication.reviewed_snapshot_status, engine, identity, topic
        )

    @router.get("/v1/learning-resources/automatic")
    async def read_automatic_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
    ):
        return await run_in_threadpool(
            read_refresh,
            engine,
            identity_for(request),
            page=page,
            page_size=page_size,
        )

    @router.post("/v1/learning-resources/dismissals", status_code=204)
    async def update_learning_dismissal(
        payload: LearningDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        await run_in_threadpool(
            set_learning_dismissal,
            engine,
            identity_for(request),
            payload.url,
            payload.dismissed,
        )
        return Response(status_code=204)

    @router.post("/v1/learning-resources/discover")
    async def discover_learning_resources(
        payload: DiscoverLearningResources,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        topics = discovery_topics(context)
        topic = payload.topic or next(iter(topics), None)
        if topic is None or topic not in topics:
            raise LearningDiscoveryError("learning_topic_invalid")
        denied = await reserve(request, identity, "search")
        if denied is not None:
            return denied
        async with slots:
            result = await run_in_threadpool(search_learning_repositories, topic)
        result = {
            **result,
            "role_id": payload.role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
        }
        await run_in_threadpool(save_learning_result, engine, identity, result)
        result.pop("_search_page", None)
        result.pop("_search_pages", None)
        items = result["items"]
        if items:
            dismissed = await run_in_threadpool(dismissed_learning_urls, engine, identity)
            items = visible_learning_items(items, dismissed)
        page_items, pagination = paginate_learning_items(
            items, page=payload.page, page_size=payload.page_size
        )
        return {
            **result,
            "items": await run_in_threadpool(learning_bookmarks, engine, identity, page_items),
            **pagination,
        }

    @router.post("/v1/learning-resources/refresh")
    async def refresh_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
        role_id: UUID | None = None,
        topic: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        """Re-run discovery for the owner's current role instead of replaying the last result."""
        require_write(request, origin)
        identity = identity_for(request)
        selection = (
            {"role_id": role_id, "topic": topic} if role_id is not None or topic is not None else {}
        )
        context_status = await run_in_threadpool(
            refresh_context_status, engine, identity, **selection
        )
        if context_status != "available":
            failures = {
                "profile_missing": (
                    "LEARNING_PROFILE_MISSING",
                    "Complete and save your background before refreshing learning resources",
                ),
                "role_missing": (
                    "LEARNING_ROLE_MISSING",
                    "Add a target role before refreshing learning resources",
                ),
                "topic_missing": (
                    "LEARNING_TOPIC_MISSING",
                    "The target role has no recognized technical topic for learning discovery",
                ),
            }
            code, detail = failures[context_status]
            return error(request, 409, code, detail)
        denied = await reserve(request, identity, "search")
        if denied is not None:
            return denied
        async with slots:
            return await run_in_threadpool(
                refresh_learning_now,
                engine,
                identity,
                **selection,
                page=page,
                page_size=page_size,
            )

    @router.post("/v1/learning-resources/preview")
    async def preview_learning_resource(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        await require_candidate(identity, payload)
        denied = await reserve(request, identity, "preview")
        if denied is not None:
            return denied
        async with slots:
            return await run_in_threadpool(read_learning_preview, payload.repository)

    @router.post("/v1/learning-resources/publish")
    async def publish_learning_candidate(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        await require_candidate(identity, payload)
        row = await run_in_threadpool(
            saved_resource_for_url, engine, identity, f"https://github.com/{payload.repository}"
        )
        result = await publish_bookmark(request, identity, row)
        if isinstance(result, Response):
            return result
        saved, reused = result
        return {
            "repository": payload.repository,
            "source_id": saved["source_id"],
            "source_version_id": saved["source_version_id"],
            "reused": reused,
        }

    @router.post("/v1/saved-resources/{resource_id}/publish")
    async def publish_saved_resource(
        resource_id: UUID, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        identity = identity_for(request)
        row = await run_in_threadpool(get_saved_resource, engine, identity, resource_id)
        result = await publish_bookmark(request, identity, row)
        if isinstance(result, Response):
            return result
        return result[0]

    return router
