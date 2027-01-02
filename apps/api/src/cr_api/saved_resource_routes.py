"""Source-library and saved-resource CRUD, preview and file endpoints."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from cr_core.resume_import import ResumeImportError, parse_resume
from cr_core.saved_resources import (
    MAX_RESOURCE_FILE_BYTES,
    SavedResourceError,
    SavedResourceRemoval,
    SaveResource,
    attach_saved_file,
    create_saved_resource,
    delete_saved_file,
    delete_saved_resources,
    get_saved_file,
    get_saved_resource,
    list_saved_resources,
    remove_resource,
    remove_saved_selection,
    save_resource,
    validate_resource_file,
)
from cr_core.sources.library import list_sources
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


class SavedFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    file_format: Literal["pdf", "txt", "md"]
    file_name: str = Field(min_length=1, max_length=160)
    content_base64: str = Field(min_length=4, max_length=4 * ((MAX_RESOURCE_FILE_BYTES + 2) // 3))


class SaveFileInput(SavedFileInput):
    expected_revision: int = Field(ge=0, le=100000)
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: str = Field(min_length=1, max_length=160)
    category: str = Field(default="", max_length=48)
    note: str = Field(default="", max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=8)


class CreateSavedResource(SaveResource):
    resource_id: UUID = Field(strict=False)
    file_name: StrictStr | None = Field(default=None, max_length=160)
    file_content_type: StrictStr | None = Field(default=None, max_length=64)
    file_content_base64: StrictStr | None = Field(
        default=None, max_length=4 * ((MAX_RESOURCE_FILE_BYTES + 2) // 3) + 100_000
    )


class RemoveSavedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    items: list[SavedResourceRemoval] = Field(min_length=1, max_length=100)


class BatchDeleteSavedResources(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    ids: list[UUID] = Field(min_length=1, max_length=100)
    expected_revision: StrictInt = Field(ge=0, le=100000)


def create_saved_resource_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/sources")
    async def read_sources(
        request: Request,
        q: Annotated[str, Query(max_length=160)] = "",
        kind: Literal["jd", "personal_file", "web", "paper", "repository"] | None = None,
        access_scope: Literal["all", "private", "workspace"] = "all",
        status: Literal["active", "disabled", "all"] = "active",
        sort: Literal["updated_desc", "name_asc", "name_desc"] = "updated_desc",
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    ):
        return await run_in_threadpool(
            list_sources,
            engine,
            identity_for(request),
            query=q,
            kind=kind,
            access_scope=access_scope,
            status=status,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    @router.get("/v1/saved-resources")
    async def read_saved_resources(
        request: Request,
        q: Annotated[str, Query(max_length=160)] = "",
        category: Annotated[str | None, Query(max_length=48)] = None,
        tag: Annotated[str | None, Query(max_length=32)] = None,
        kind: Literal["link", "note", "file"] | None = None,
        source: Literal["manual", "discover", "report"] | None = None,
        sort: Literal["updated_desc", "title_asc", "title_desc"] = "updated_desc",
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    ):
        return await run_in_threadpool(
            list_saved_resources,
            engine,
            identity_for(request),
            query=q,
            category=category,
            tag=tag,
            kind=kind,
            source=source,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    @router.get("/v1/saved-resources/{resource_id}")
    async def read_saved_resource(resource_id: UUID, request: Request):
        resource = await run_in_threadpool(
            get_saved_resource, engine, identity_for(request), resource_id
        )
        if resource is None:
            raise HTTPException(status_code=404, detail="Not found")
        return resource

    @router.put("/v1/saved-resources/{resource_id}")
    async def put_saved_resource(
        resource_id: UUID,
        payload: SaveResource,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            save_resource, engine, identity_for(request), resource_id, payload
        )

    @router.post("/v1/saved-resources")
    async def create_saved_resource_route(
        payload: CreateSavedResource,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        file_name = payload.file_name
        content_type = payload.file_content_type
        content = None
        if payload.file_content_base64 is not None:
            try:
                content = base64.b64decode(payload.file_content_base64, validate=True)
            except (ValueError, TypeError):
                raise SavedResourceError("saved_resource_file_invalid") from None
        metadata = SaveResource(
            expected_revision=payload.expected_revision,
            title=payload.title,
            url=payload.url,
            category=payload.category,
            note=payload.note,
            tags=payload.tags,
            origin=payload.origin,
            source_id=payload.source_id,
            source_version_id=payload.source_version_id,
        )
        return await run_in_threadpool(
            create_saved_resource,
            engine,
            identity,
            payload.resource_id,
            metadata,
            file_name=file_name,
            content_type=content_type,
            content=content,
        )

    async def collect_saved_file(request: Request, schema: type[SavedFileInput]):
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
        ):
            raise SavedResourceError("saved_resource_file_invalid")

        async def collect():
            value = bytearray()
            async for chunk in request.stream():
                if len(value) + len(chunk) > 4 * ((MAX_RESOURCE_FILE_BYTES + 2) // 3) + 100_000:
                    raise SavedResourceError("saved_resource_file_invalid")
                value.extend(chunk)
            return bytes(value)

        try:
            body = await asyncio.wait_for(collect(), timeout=10)
        except TimeoutError:
            raise HTTPException(status_code=408, detail="File upload timed out") from None
        try:
            payload = schema.model_validate_json(body)
            data = base64.b64decode(payload.content_base64, validate=True)
        except (ValidationError, ValueError):
            raise SavedResourceError("saved_resource_file_invalid") from None
        content_type = {"pdf": "application/pdf", "txt": "text/plain", "md": "text/markdown"}[
            payload.file_format
        ]
        await run_in_threadpool(validate_resource_file, payload.file_name, content_type, data)
        try:
            preview = await run_in_threadpool(parse_resume, data, payload.file_format)
        except ResumeImportError:
            raise SavedResourceError("saved_resource_file_invalid") from None
        return payload, data, content_type, preview["text"]

    @router.post("/v1/saved-resources/{resource_id}/file-preview")
    async def preview_saved_resource_file(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity_for(request)
        payload, data, _, preview = await collect_saved_file(request, SavedFileInput)
        return {
            "schema_version": "saved-resource-file-preview-v1",
            "file_name": payload.file_name,
            "file_size": len(data),
            "file_sha256": hashlib.sha256(data).hexdigest(),
            "preview_text": preview[:4000],
            "preview_truncated": len(preview) > 4000,
        }

    @router.put("/v1/saved-resources/{resource_id}/file")
    async def put_saved_resource_file(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        payload, data, content_type, _ = await collect_saved_file(request, SaveFileInput)
        if hashlib.sha256(data).hexdigest() != payload.expected_sha256:
            raise SavedResourceError("saved_resource_file_preview_stale")
        return await run_in_threadpool(
            attach_saved_file,
            engine,
            identity,
            resource_id,
            expected_revision=payload.expected_revision,
            title=payload.title,
            file_name=payload.file_name,
            content_type=content_type,
            content=data,
            category=payload.category,
            note=payload.note,
            tags=payload.tags,
        )

    @router.get("/v1/saved-resources/{resource_id}/file")
    async def read_saved_resource_file(resource_id: UUID, request: Request):
        file = await run_in_threadpool(get_saved_file, engine, identity_for(request), resource_id)
        if file is None:
            raise HTTPException(status_code=404, detail="Not found")
        return Response(
            content=file["content"],
            media_type="application/octet-stream",
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file['file_name'], safe='')}",
                "X-Content-Type-Options": "nosniff",
                "X-File-SHA256": file["sha256"],
            },
        )

    @router.delete("/v1/saved-resources/{resource_id}/file", status_code=204)
    async def delete_saved_resource_file(
        resource_id: UUID,
        request: Request,
        revision: Annotated[int, Query(ge=1, le=100000)],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        await run_in_threadpool(
            delete_saved_file, engine, identity_for(request), resource_id, revision
        )
        return Response(status_code=204)

    @router.delete("/v1/saved-resources/{resource_id}", status_code=204)
    async def delete_saved_resource(
        resource_id: UUID,
        request: Request,
        revision: Annotated[int, Query(ge=1, le=100000)],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        await run_in_threadpool(
            remove_resource, engine, identity_for(request), resource_id, revision
        )
        return Response(status_code=204)

    @router.post("/v1/saved-resources/batch-delete", status_code=200)
    async def batch_delete_saved_resources(
        payload: BatchDeleteSavedResources | RemoveSavedSelection,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        if isinstance(payload, RemoveSavedSelection):
            removed = await run_in_threadpool(
                remove_saved_selection, engine, identity_for(request), payload.items
            )
            return {"removed": removed}
        removed = await run_in_threadpool(
            delete_saved_resources,
            engine,
            identity_for(request),
            payload.ids,
            payload.expected_revision,
        )
        return {"removed": removed}

    return router
