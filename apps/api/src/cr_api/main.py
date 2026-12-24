import asyncio
import base64
import hashlib
import json
import logging
import math
import re
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from cr_core.access_audit import list_access_events, record_access_decision
from cr_core.account_settings import (
    MAX_AVATAR_BYTES,
    AccountSettingsError,
    ChangePassword,
    RequestEmailChange,
    SaveAccountProfile,
    VerifyEmailChange,
    account_settings_capabilities,
    clear_research_history,
    delete_account,
    delete_account_avatar,
    get_account_avatar,
    get_account_settings,
    request_email_change,
    save_account_avatar,
    save_account_profile,
    verify_email_change,
)
from cr_core.config import Settings, get_settings
from cr_core.database import create_db_engine, database_health
from cr_core.job_intent import derive_job_intent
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
from cr_core.learning_results import latest_learning_results, save_learning_result
from cr_core.local_auth import (
    change_local_password,
    local_auth_version,
    read_local_auth,
)
from cr_core.memory.service import (
    CorrectFact,
    CreateFact,
    FactDecision,
    MemoryError,
    Selection,
    correct_fact,
    create_fact,
    decide_fact,
    list_facts,
    select_facts,
)
from cr_core.memory.suggestions import accept_suggestion, dismiss_suggestion, list_suggestions
from cr_core.model_credentials import (
    ModelCredentialError,
    delete_model_credential,
    model_credential_status,
    save_model_credential,
)
from cr_core.model_provider_probe import (
    ModelProviderProbeError,
    ProbeModelProvider,
    list_model_provider_models,
    probe_model_provider,
)
from cr_core.model_provider_settings import (
    ModelProviderError,
    SaveModelProvider,
    get_model_providers,
    remove_model_provider_key,
    save_model_provider,
)
from cr_core.operations import get_operations_access, get_operations_snapshot
from cr_core.personal_authorizations import (
    AuthorizationError,
    list_model_authorizations,
    withdraw_model_authorization,
)
from cr_core.personal_deletion import (
    PersonalDeletionError,
    erase_personal_data,
    personal_deletion_scope_binding,
    preview_personal_deletion,
)
from cr_core.personal_export import PersonalExportError, export_personal_data
from cr_core.preferences import (
    PreferenceConflict,
    SaveMemoryReuse,
    SavePreferences,
    get_memory_reuse,
    get_preferences,
    save_memory_reuse,
    save_preferences,
)
from cr_core.preparation import (
    PreparationError,
    get_role_preparation_context,
    get_role_profile_comparison,
)
from cr_core.preparation_execution import (
    ConvertPreparationPlan,
    PreparationSourceMissing,
    convert_preparation_plan,
)
from cr_core.preparation_model_policy import load_effective_preparation_model_policy
from cr_core.preparation_plans import (
    CreatePreparationPlan,
    PreparationDraftSummary,
    PreparationPlanError,
    create_preparation_plan,
    get_preparation_plan,
    list_preparation_drafts,
)
from cr_core.preparation_schedule_service import (
    AddManual,
    ApplyPreview,
    ChangeItem,
    ImportReport,
    ImportReportItem,
    PreviewRequest,
    RequirementItem,
    ScheduleError,
    add_manual_item,
    add_requirement_item,
    apply_plan_preview,
    change_schedule_item,
    get_schedule,
    import_report_actions,
    import_report_item,
    preview_plan,
)
from cr_core.profile import (
    ProfileError,
    ReplaceProfile,
    get_profile,
    list_profile_changes,
    replace_profile,
)
from cr_core.requirement_decisions import (
    RequirementDecisionError,
    SaveRequirementDecision,
    save_requirement_decision,
)
from cr_core.research.activity import MAX_SEQUENCE, list_task_activity
from cr_core.research.catalog import list_task_catalog, task_overview
from cr_core.research.citation_summary import MAX_SUMMARY_REPORTS, summarize_report_citations
from cr_core.research.model_plans import ModelPlanError, decide_model_plan, get_model_plan
from cr_core.research.model_resume import get_model_publish_recovery, resume_model_publish
from cr_core.research.plan_reader import get_research_plan
from cr_core.research.plan_writer import decide_research_plan, revise_research_plan
from cr_core.research.planning import PlanContent, ProfileInput
from cr_core.research.plans import create_plan
from cr_core.research.reminders import list_task_reminders
from cr_core.research.report import (
    ReportError,
    load_interview_expressions,
    load_task_report,
    read_citation_source,
)
from cr_core.research.tasks import (
    ResearchTaskError,
    close_unrecoverable_task,
    create_task,
    get_task,
    remove_failed_task,
    request_cancel,
    request_pause,
    resume_task,
    retry_failed_task,
)
from cr_core.research.user_interaction import (
    SaveTaskAnswers,
    SubmitTaskAnswers,
    get_task_interaction,
    save_task_answers,
)
from cr_core.resume_import import MAX_FILE_BYTES, ResumeImportError, parse_resume
from cr_core.resume_profile import ConfirmResume, confirm_resume
from cr_core.role_diagnostics import role_diagnostic_aggregate
from cr_core.role_import import RoleImportError, parse_role_url
from cr_core.roles import RoleError, SaveUserRole, get_role, list_roles, save_role
from cr_core.saved_resources import (
    MAX_RESOURCE_FILE_BYTES,
    SavedResourceError,
    SaveResource,
    active_saved_urls,
    attach_saved_file,
    bind_saved_source,
    create_saved_resource,
    delete_saved_file,
    delete_saved_resources,
    get_saved_file,
    get_saved_resource,
    list_saved_resources,
    remove_resource,
    save_resource,
    validate_resource_file,
)
from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.jobs.automation import ensure_profile_discovery
from cr_core.sources.jobs.storage import (
    JobDiscoveryError,
    JobDismissal,
    create_discovery_run,
    get_discovery_run,
    get_job_discovery_snapshot,
    get_nowcoder_comparison,
    save_nowcoder_role,
    set_job_dismissal,
)
from cr_core.sources.library import SourceLibraryError, list_sources
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import (
    WorkspaceContext,
    personal_data_operation,
    workspace_session,
)
from cr_core.worker_presence import read_worker_presence
from fastapi import APIRouter, FastAPI, File, Header, Path, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
)
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from cr_api.auth_identity import (
    provision_workspace_identity,
    resolve_workspace_identity,
)
from cr_api.auth_routes import auth_cookie_config, auth_router
from cr_api.auth_sessions import AuthSessions
from cr_api.diagnostic_routes import (
    DiagnosticPersistenceError,
    create_diagnostic_router,
    diagnostic_error_status,
)
from cr_api.local_auth import LocalAuthStore, hash_password, verify_password
from cr_api.local_auth_routes import local_auth_router
from cr_api.model_provisioning import ensure_local_model_authorization
from cr_api.oidc import OIDCProvider
from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key

logger = logging.getLogger("cr.api")


def schedule_profile_discovery(engine, identity: WorkspaceContext, profile: dict) -> None:
    try:
        ensure_profile_discovery(engine, identity, profile)
    except Exception:
        # A search can be retried from the roles page. It must never turn a
        # successfully saved profile into a failed save.
        logger.exception("profile_job_discovery_schedule_failed")


class CreateJobDiscovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    query: StrictStr = Field(min_length=1, max_length=120)
    city: StrictStr | None = Field(default=None, max_length=120)
    limit: StrictInt = Field(default=20, ge=1, le=100)
    platform: Literal["nowcoder"] = "nowcoder"

    @field_validator("query", "city")
    @classmethod
    def text_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("value must contain non-whitespace characters")
        return value


class SaveNowcoderRole(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    fetched_at: AwareDatetime = Field(strict=False)


class PersonalDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    scope_binding: str = Field(pattern=r"^[0-9a-f]{64}$")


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


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    service: str = "cr-api"


class OperationsAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: bool
    scope: Literal["current_workspace"]
    workspace_name: str
    role: Literal["owner", "admin", "member"]
    identity_mode: Literal["oidc", "local", "controlled_local"]


class SaveModelCredential(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    api_key: SecretStr = Field(min_length=8, max_length=512)


class ConfirmAccountDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmation: Literal["DELETE"]


class ParseRoleUrl(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: StrictStr = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def url_must_have_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("url must contain non-whitespace characters")
        return value


class LearningDismissal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    url: str = Field(max_length=220)
    dismissed: bool


class CreateSavedResource(SaveResource):
    resource_id: UUID = Field(strict=False)
    file_name: StrictStr | None = Field(default=None, max_length=160)
    file_content_type: StrictStr | None = Field(default=None, max_length=64)
    file_content_base64: StrictStr | None = Field(
        default=None, max_length=4 * ((MAX_RESOURCE_FILE_BYTES + 2) // 3) + 100_000
    )


class BatchDeleteSavedResources(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    ids: list[UUID] = Field(min_length=1, max_length=100)
    expected_revision: StrictInt = Field(ge=0, le=100000)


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


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
    request_id: str


class RoleRequirementDecisionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    role_id: UUID
    requirement_line: StrictInt = Field(ge=1)
    revision: StrictInt = Field(ge=1, le=100000)
    requirement_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    role_revision: StrictInt = Field(ge=1)
    role_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    profile_revision: StrictInt = Field(ge=1)
    profile_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["has_experience", "no_experience", "unsure"] | None
    detail: StrictStr
    origin: Literal["user_self_report"]
    created_at: datetime


class ResearchBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_rounds: StrictInt = Field(default=1, ge=1, le=1)
    max_results: StrictInt = Field(default=10, ge=1, le=10)
    timeout_seconds: StrictInt = Field(default=1200, ge=1, le=1200)


class CreateResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    goal: str = Field(min_length=1, max_length=4000)
    source_urls: list[StrictStr] = Field(min_length=1, max_length=3)
    budget: ResearchBudget = Field(default_factory=ResearchBudget)

    @field_validator("goal")
    @classmethod
    def goal_must_contain_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("goal must contain non-whitespace characters")
        return value

    @field_validator("source_urls")
    @classmethod
    def source_urls_must_be_allowed(cls, value: list[str]) -> list[str]:
        try:
            return list(normalize_public_markdown_urls(value))
        except SourceError:
            raise ValueError("source URLs are not allowed") from None


class ResearchTaskCreated(BaseModel):
    task_id: UUID
    run_id: UUID
    generation: int


class RetryFailedTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)
    expected_run_id: UUID = Field(strict=False)
    request_id: UUID = Field(strict=False)


class CreateProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    input: ProfileInput


class EditProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=1, le=20)
    content: PlanContent


class DecideProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=1, le=20)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["confirmed", "rejected"]


class ControlResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["pause", "cancel"]
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class ResumeResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class CloseResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class ResumeModelPublish(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    run_id: UUID = Field(strict=False)
    request_id: UUID = Field(strict=False)
    expected_resume_no: StrictInt = Field(ge=0, lt=2147483647)


LOCAL_WEB_ORIGIN = "http://127.0.0.1:3000"
AUTHENTICATION_READ_ATTEMPTS = 2
AUTHENTICATION_READ_RETRY_DELAY_SECONDS = 0.05


def redis_reachable(settings: Settings) -> bool:
    """One bounded connectivity check; no keys, credentials or broker payloads."""
    try:
        with Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_connect_timeout=1,
            socket_timeout=1,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            return client.ping() is True
    except (RedisError, ValueError):
        return False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    oidc_enabled = bool(settings.oidc_issuer)
    local_auth_enabled = bool(settings.local_auth_enabled)
    session_auth_enabled = oidc_enabled or local_auth_enabled
    if oidc_enabled and local_auth_enabled:
        raise ValueError("OIDC and local authentication are mutually exclusive")
    if settings.environment == "production" and not session_auth_enabled:
        raise RuntimeError(
            "Production API requires OIDC authentication, or explicitly enabled local "
            "authentication, which is not configured"
        )
    if settings.environment == "production" and (
        settings.oidc_allow_insecure_loopback
        or (local_auth_enabled and settings.local_auth_allow_insecure_loopback)
    ):
        raise ValueError("Insecure loopback authentication is only available outside production")
    if oidc_enabled and settings.local_research_api_enabled:
        raise ValueError("OIDC requires provisioned identities and disables local identity")
    if local_auth_enabled and settings.local_research_api_enabled:
        raise ValueError("Local authentication disables the controlled local identity")
    local_auth_secret = b""
    if local_auth_enabled:
        if not settings.web_origin:
            raise ValueError("Local authentication requires CR_WEB_ORIGIN")
        if settings.local_auth_secret is None:
            raise ValueError("Local authentication requires CR_LOCAL_AUTH_SECRET")
        local_auth_secret = settings.local_auth_secret.get_secret_value().encode("utf-8")
        if len(local_auth_secret) < 32:
            raise ValueError("CR_LOCAL_AUTH_SECRET must contain at least 32 bytes")
    engine = create_db_engine(settings)
    memory_engine = (
        create_db_engine(settings, pool_size=1, max_overflow=0)
        if settings.memory_api_enabled
        else None
    )
    app_redis = AsyncRedis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await app_redis.aclose()
            if oidc_enabled:
                await oidc_client.aclose()
            engine.dispose()
            if memory_engine is not None:
                memory_engine.dispose()

    app = FastAPI(title="CR API", version="0.1.0", lifespan=lifespan)
    sessions = AuthSessions(app_redis) if session_auth_enabled else None
    session_cookie = ""
    cookie_options: dict[str, object] = {}
    if session_auth_enabled:
        allow_insecure_loopback = (
            settings.oidc_allow_insecure_loopback
            if oidc_enabled
            else settings.local_auth_allow_insecure_loopback
        )
        session_cookie, _, cookie_options = auth_cookie_config(allow_insecure_loopback)
    candidates: tuple[WorkspaceContext, ...] = ()
    if oidc_enabled:
        provider = OIDCProvider(
            settings.oidc_issuer,
            settings.oidc_client_id,
            settings.oidc_client_secret.get_secret_value(),
            settings.oidc_token_endpoint,
            settings.oidc_jwks_uri,
            settings.oidc_redirect_uri,
            settings.oidc_allow_insecure_loopback,
        )
        candidates = tuple(WorkspaceContext(*pair) for pair in settings.oidc_memberships)
        if len(set(candidates)) != len(candidates):
            raise ValueError("OIDC memberships must be unique")
        oidc_client = httpx.AsyncClient(trust_env=False)

        async def resolve_identity(subject):
            if candidates:
                identity = await run_in_threadpool(
                    resolve_workspace_identity, engine, subject, candidates
                )
            else:
                identity = await run_in_threadpool(provision_workspace_identity, engine, subject)
            if identity is not None:
                await run_in_threadpool(ensure_local_model_authorization, settings, identity)
            return identity

        app.include_router(
            auth_router(
                provider,
                settings.oidc_authorization_endpoint,
                settings.web_origin,
                sessions,
                oidc_client,
                resolve_identity,
                allow_insecure_loopback=settings.oidc_allow_insecure_loopback,
            )
        )

    if local_auth_enabled:
        local_store = LocalAuthStore(app_redis, local_auth_secret)
        app.include_router(
            local_auth_router(
                engine=engine,
                store=local_store,
                sessions=sessions,
                web_origin=settings.web_origin,
                secret=local_auth_secret,
                allow_insecure_loopback=settings.local_auth_allow_insecure_loopback,
            )
        )

    if session_auth_enabled:

        def verify_membership(identity: WorkspaceContext) -> None:
            with workspace_session(engine, identity, read_only=True):
                pass

        def verify_local_session(identity: WorkspaceContext, expected_version: int) -> bool:
            return local_auth_version(engine, identity) == expected_version

        async def read_authenticated_session(request: Request):
            token = request.cookies.get(session_cookie, "")
            for attempt in range(AUTHENTICATION_READ_ATTEMPTS):
                try:
                    auth_session = await sessions.get_session(token)
                    if auth_session is None:
                        return None
                    identity = auth_session.identity
                    if oidc_enabled:
                        if auth_session.kind != "oidc":
                            return None
                        if candidates and identity not in candidates:
                            return None
                        await run_in_threadpool(verify_membership, identity)
                    else:
                        if auth_session.kind != "local" or auth_session.auth_version is None:
                            return None
                        if not await run_in_threadpool(
                            verify_local_session, identity, auth_session.auth_version
                        ):
                            return None
                    return auth_session
                except (RedisError, SQLAlchemyError):
                    if attempt + 1 >= AUTHENTICATION_READ_ATTEMPTS:
                        raise
                    logger.warning(
                        "authentication_read_retry request_id=%s",
                        request.state.request_id,
                    )
                    await asyncio.sleep(AUTHENTICATION_READ_RETRY_DELAY_SECONDS)
            return None

    resume_slots = asyncio.Semaphore(2)
    personal_export_slots = asyncio.Semaphore(1)
    personal_deletion_preview_slots = asyncio.Semaphore(1)
    personal_deletion_slots = asyncio.Semaphore(1)
    operations_slots = asyncio.Semaphore(2)
    learning_search_slots = asyncio.Semaphore(2)
    preparation_source_slots = asyncio.Semaphore(1)
    next_learning_preview = 0.0
    next_learning_publish = 0.0
    learning_search_cooldowns: dict[tuple[str, str], float] = {}

    def learning_search_retry_after(identity: WorkspaceContext) -> int:
        """Per-owner cooldown: one account's refresh must never throttle another account."""
        now = time.monotonic()
        key = (str(identity.workspace_id), str(identity.actor_id))
        remaining = learning_search_cooldowns.get(key, 0.0) - now
        if remaining <= 0:
            learning_search_cooldowns.pop(key, None)
            return 0
        if len(learning_search_cooldowns) > 2048:
            for stale in [item for item, until in learning_search_cooldowns.items() if until <= now]:
                learning_search_cooldowns.pop(stale, None)
        return max(1, math.ceil(remaining))

    def mark_learning_search(identity: WorkspaceContext, seconds: float) -> None:
        learning_search_cooldowns[(str(identity.workspace_id), str(identity.actor_id))] = time.monotonic() + seconds
    identity_mode = (
        "oidc" if oidc_enabled else "local" if local_auth_enabled else "controlled_local"
    )

    def controlled_identity(request: Request) -> WorkspaceContext:
        if session_auth_enabled:
            identity = getattr(request.state, "identity", None)
            if identity is None:
                raise HTTPException(status_code=401, detail="Login required")
            return identity
        if not (settings.local_research_api_enabled or settings.diagnostic_api_enabled):
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return WorkspaceContext(
                UUID(settings.research_workspace_id or ""),
                UUID(settings.research_actor_id or ""),
            )
        except (ValueError, TypeError):
            raise HTTPException(status_code=503, detail="Controlled research unavailable") from None

    try:
        identity_ready = bool(
            UUID(settings.research_workspace_id or "") and UUID(settings.research_actor_id or "")
        )
    except (ValueError, TypeError):
        identity_ready = False

    def require_local_host(request: Request) -> None:
        if session_auth_enabled:
            return
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise HTTPException(status_code=404, detail="Not found")

    def require_local_write_origin(request: Request, origin: str | None) -> None:
        if session_auth_enabled:
            if origin != settings.web_origin:
                raise HTTPException(status_code=403, detail="Request origin rejected")
            return
        require_local_host(request)
        if origin != LOCAL_WEB_ORIGIN or request.headers.get("sec-fetch-site") not in {
            "same-site",
            "same-origin",
        }:
            raise HTTPException(status_code=403, detail="Request origin rejected")

    def error(request: Request, status: int, code: str, message: str):
        return JSONResponse(
            status_code=status,
            content=ErrorResponse(
                error=ErrorDetail(code=code, message=message), request_id=request.state.request_id
            ).model_dump(),
            headers={"X-Request-ID": request.state.request_id},
        )

    async def authenticated_response(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            request.headers.get("origin") != settings.web_origin
        ):
            return error(request, 403, "ORIGIN_REJECTED", "Request origin rejected")
        try:
            auth_session = await read_authenticated_session(request)
            if auth_session is None:
                return error(request, 401, "LOGIN_REQUIRED", "Login required")
        except PermissionError:
            return error(request, 403, "ACCESS_DENIED", "No active workspace membership")
        except (RedisError, SQLAlchemyError):
            return error(request, 503, "AUTH_UNAVAILABLE", "Authentication temporarily unavailable")
        request.state.identity = auth_session.identity
        request.state.auth_session = auth_session
        response = await call_next(request)
        if auth_session.cookie_max_age is not None:
            response.set_cookie(
                session_cookie,
                request.cookies.get(session_cookie, ""),
                max_age=auth_session.cookie_max_age,
                **cookie_options,
            )
        return response

    public_local_auth = {
        "/v1/auth/captcha",
        "/v1/auth/register",
        "/v1/auth/login",
        "/v1/auth/recover-password",
        "/v1/auth/logout",
    }

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        try:
            request.state.request_id = str(UUID(request.headers.get("x-request-id", "")))
        except ValueError:
            request.state.request_id = str(uuid4())
        protected = (
            session_auth_enabled
            and request.url.path.startswith("/v1/")
            and request.url.path not in public_local_auth
        )
        try:
            with personal_data_operation():
                response = (
                    await authenticated_response(request, call_next)
                    if protected
                    else await call_next(request)
                )
        except Exception:
            logger.error("request_failed request_id=%s", request.state.request_id)
            response = error(request, 500, "INTERNAL_ERROR", "Internal service error")
        response.headers["X-Request-ID"] = request.state.request_id
        if (
            protected
            or request.url.path.startswith("/v1/auth/")
            or request.url.path == "/auth/logout"
            or request.url.path == "/v1/roles"
            or request.url.path.startswith(
                (
                    "/v1/privacy/",
                    "/v1/admin/",
                    "/v1/learning-resources/",
                    "/v1/memory/",
                    "/v1/roles/",
                    "/v1/jobs/",
                    "/v1/workspaces/",
                )
            )
            or request.url.path.endswith(
                (
                    "/model-publish-recovery",
                    "/interaction",
                    "/interaction/draft",
                    "/interaction/submit",
                    "/report",
                )
            )
        ):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Wrap request_context so CORS handles preflight and decorates auth errors.
    if session_auth_enabled or (
        (settings.local_research_api_enabled or settings.diagnostic_api_enabled) and identity_ready
    ):
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.web_origin if session_auth_enabled else LOCAL_WEB_ORIGIN],
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type"],
            expose_headers=["Content-Disposition", "X-File-SHA256"],
            allow_credentials=session_auth_enabled,
        )

    validation_labels = {
        "base_url": "API 地址",
        "api_key": "API Key",
        "models": "模型列表",
        "active_model": "当前模型",
        "enabled": "启用状态",
        "expected_revision": "配置版本",
        "provider": "服务商",
        "display_name": "显示昵称",
        "email": "邮箱",
        "code": "验证码",
        "current_password": "当前密码",
        "new_password": "新密码",
        "time_budget_seconds": "每日时间预算",
        "timezone": "时区",
        "feedback_tone": "反馈语气",
        "daily_minutes": "每日准备时长",
        "preferred_days": "准备日",
        "global_note": "全局备注",
        "notify_report_done": "报告完成通知",
        "notify_overdue": "逾期提醒",
        "use_personal_background": "使用个人背景",
        "use_saved_sources": "使用已保存资料",
    }

    def validation_error_message(exc: RequestValidationError) -> str:
        messages: list[str] = []
        for item in exc.errors():
            location = item.get("loc") or ()
            field = next(
                (str(part) for part in reversed(location) if not isinstance(part, int)),
                "",
            )
            label = validation_labels.get(field, field or "请求参数")
            validator = str((item.get("ctx") or {}).get("error", ""))
            if validator == "model_provider_active_model_not_in_list":
                message = "当前模型必须位于模型列表中，请先获取模型列表并重新选择"
            elif validator == "model_provider_model_invalid":
                message = "模型 ID 只能包含可见 ASCII 字符，且长度不超过 200"
            elif validator == "model_provider_active_model_invalid":
                message = "当前模型 ID 格式无效"
            elif item.get("type") == "missing":
                message = f"缺少必填字段：{label}"
            elif item.get("type") == "extra_forbidden":
                message = f"请求包含不支持的字段：{field or label}"
            elif item.get("type") in {"string_too_short", "too_short"}:
                message = f"{label}不能为空或长度不足"
            elif item.get("type") in {"string_too_long", "too_long"}:
                message = f"{label}过长"
            else:
                message = f"{label}格式无效"
            if message not in messages:
                messages.append(message)
        return "；".join(messages) or "请求参数校验失败，请检查填写内容"

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/v1/settings/model-providers"):
            return error(request, 422, "MODEL_PROVIDER_INVALID", validation_error_message(exc))
        if request.url.path.startswith("/v1/settings/account"):
            return error(request, 422, "ACCOUNT_SETTINGS_INVALID", validation_error_message(exc))
        if request.url.path == "/v1/preferences":
            return error(request, 422, "PREFERENCES_INVALID", validation_error_message(exc))
        # Only location and type: custom validator messages may echo the input value.
        details = [
            {
                "field": ".".join(str(part) for part in item["loc"]),
                "type": item["type"],
            }
            for item in exc.errors()
        ]
        return error(request, 422, "INVALID_REQUEST", json.dumps(details))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        detail = exc.detail
        message = detail if isinstance(detail, str) else json.dumps(detail)
        return error(request, exc.status_code, "HTTP_ERROR", message)

    @app.exception_handler(PermissionError)
    async def denied(request: Request, exc: PermissionError):
        return error(request, 403, "ACCESS_DENIED", "No active membership for this operation")

    @app.exception_handler(DBAPIError)
    async def database_error(request: Request, exc: DBAPIError):
        if (
            getattr(exc.orig, "sqlstate", None) == "40001"
            and getattr(getattr(exc.orig, "diag", None), "message_primary", None)
            == "personal data transaction is stale"
        ):
            return error(
                request,
                409,
                "PERSONAL_DATA_OPERATION_EXPIRED",
                "Personal data changed; refresh before starting a new operation",
            )
        original = exc.orig
        logger.error(
            "database_request_failed request_id=%s sqlstate=%s driver=%s path=%s",
            request.state.request_id,
            getattr(original, "sqlstate", None),
            type(original).__name__,
            request.url.path,
        )
        return error(request, 500, "INTERNAL_ERROR", "Internal service error")

    @app.exception_handler(PersonalExportError)
    async def personal_export_error(request: Request, exc: PersonalExportError):
        statuses = {
            "personal_export_too_large": (413, "Personal data exceeds the download limit"),
            "personal_export_timeout": (503, "Personal data export timed out; retry later"),
            "personal_export_unavailable": (503, "Personal data export is unavailable"),
        }
        code = str(exc) if str(exc) in statuses else "personal_export_unavailable"
        status, message = statuses[code]
        return error(request, status, code.upper(), message)

    @app.exception_handler(PersonalDeletionError)
    async def personal_deletion_error(request: Request, exc: PersonalDeletionError):
        code = str(exc)
        blockers = {
            "tasks_must_stop": "Tasks must finish before your data can be deleted",
            "model_request_in_flight": "A model request must finish before your data can be deleted",
            "model_usage_requires_reconciliation": "Model usage must be reconciled before your data can be deleted",
            "linked_sources_require_ownership_review": "Linked source ownership must be reviewed before deletion",
            "background_work_must_finish": "Background processing must finish before deletion",
            "linked_records_require_ownership_review": "Linked records require an ownership review before deletion",
        }
        if code in blockers:
            return error(request, 409, code.upper(), blockers[code])
        if code == "personal_deletion_busy":
            response = error(
                request,
                409,
                "PERSONAL_DELETION_BUSY",
                "Personal data is being changed; retry shortly",
            )
            response.headers["Retry-After"] = "3"
            return response
        if code == "personal_deletion_unavailable":
            return error(
                request,
                503,
                "PERSONAL_DELETION_UNAVAILABLE",
                "Personal data deletion is unavailable",
            )
        if code not in {
            "personal_deletion_preview_timeout",
            "personal_deletion_preview_unavailable",
        }:
            code = "personal_deletion_preview_unavailable"
        return error(request, 503, code.upper(), "Deletion impact could not be checked")

    @app.exception_handler(LearningDiscoveryError)
    async def learning_discovery_error(request: Request, exc: LearningDiscoveryError):
        statuses = {
            "learning_topic_invalid": 422,
            "learning_repository_invalid": 422,
            "learning_candidate_missing": 404,
            "learning_readme_missing": 404,
            "learning_readme_too_large": 422,
            "learning_url_invalid": 422,
            "learning_dismissal_limit": 409,
            "learning_search_rate_limited": 429,
            "learning_search_invalid_response": 502,
            "learning_search_unavailable": 503,
        }
        code = exc.code if exc.code in statuses else "learning_search_unavailable"
        return error(request, statuses[code], code.upper(), "Learning resource search failed")

    @app.exception_handler(DiagnosticPersistenceError)
    async def diagnostic_error(request: Request, exc: DiagnosticPersistenceError):
        status, message = diagnostic_error_status(exc.code)
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(SourceLibraryError)
    async def source_library_error(request: Request, exc: SourceLibraryError):
        return error(request, 422, exc.code.upper(), "Source library filters are invalid")

    @app.exception_handler(ResearchTaskError)
    async def plan_error(request: Request, exc: ResearchTaskError):
        messages = {
            "preparation_model_unavailable": (503, "Model preparation is unavailable"),
            "model_authorization_not_found": (403, "Model authorization is unavailable"),
            "model_quota_exceeded": (409, "Model allowance is insufficient"),
            "plan_authorization_denied": (403, "Plan authorization was denied"),
            "model_consent_invalid": (409, "Model consent changed; review the plan again"),
            "interaction_answers_required": (
                409,
                "Complete the background questions before confirming the plan",
            ),
            "plan_not_found": (404, "Research plan not found"),
            "task_not_found": (404, "Research task not found"),
            "task_id_conflict": (409, "Task id conflicts with an existing request"),
            "plan_not_confirmed": (409, "Confirm the current research plan before execution"),
            "plan_not_editable": (409, "Only a pending plan can be edited or decided"),
            "plan_version_conflict": (409, "Plan changed; reload and review the current version"),
            "plan_revision_limit": (409, "Plan revision limit reached; create a new task"),
        }
        status, message = messages.get(exc.code, (422, "Research plan request is invalid"))
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(MemoryError)
    async def memory_error(request: Request, exc: MemoryError):
        statuses = {
            "memory_not_found": (404, "Memory fact not found"),
            "memory_id_conflict": (409, "Memory request id conflicts with saved content"),
            "memory_suggestion_stale": (409, "Memory suggestion changed; reload the suggestions"),
            "memory_reuse_disabled": (409, "Enable Memory reuse before selecting facts"),
            "memory_revision_conflict": (409, "Memory fact changed; reload before editing"),
            "memory_duplicate_or_conflict": (409, "An equivalent Memory fact already exists"),
            "memory_invalid_selection": (422, "Memory selection is invalid"),
            "memory_selection_stale": (409, "Selected Memory changed or is unavailable"),
            "memory_selection_budget": (422, "Selected Memory exceeds the input budget"),
        }
        status, message = statuses.get(exc.code, (422, "Memory request is invalid"))
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(ProfileError)
    async def profile_error(request: Request, exc: ProfileError):
        if exc.code in {"profile_revision_conflict", "profile_request_id_conflict"}:
            return error(
                request,
                409,
                exc.code.upper(),
                "Personal background changed or the request id was reused; reload before saving",
            )
        if exc.code == "profile_source_not_found":
            return error(request, 422, "PROFILE_SOURCE_NOT_FOUND", "Source version is unavailable")
        return error(request, 422, exc.code.upper(), "Personal background request is invalid")

    @app.exception_handler(ResumeImportError)
    async def resume_error(request: Request, exc: ResumeImportError):
        status = 413 if exc.code == "resume_file_too_large" else 422
        response = error(request, status, exc.code.upper(), "Resume preview could not be created")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(JobDiscoveryError)
    async def job_discovery_error(request: Request, exc: JobDiscoveryError):
        status = (
            404
            if exc.code in {"run_not_found", "job_posting_not_found"}
            else 409
            if exc.code.endswith(
                ("conflict", "required", "limit", "query", "in_progress", "platform")
            )
            else 503
        )
        return error(request, status, exc.code.upper(), "Job discovery could not be completed")

    @app.exception_handler(RoleError)
    async def role_error(request: Request, exc: RoleError):
        if exc.code in {"role_revision_conflict", "role_request_id_conflict"}:
            return error(
                request,
                409,
                exc.code.upper(),
                "Role changed or the request id was reused; reload before saving",
            )
        return error(request, 422, exc.code.upper(), "Role request is invalid")

    @app.exception_handler(ScheduleError)
    async def schedule_error(request: Request, exc: ScheduleError):
        code = str(exc)
        status = (
            404
            if code
            in {
                "schedule_item_not_found",
                "schedule_report_not_found",
                "schedule_role_not_found",
                "schedule_report_item_not_found",
                "schedule_requirement_not_found",
            }
            else (
                409
                if code
                in {
                    "schedule_revision_conflict",
                    "schedule_preview_expired",
                    "schedule_item_exists",
                    "schedule_invalid_transition",
                    "schedule_profile_not_found",
                    "schedule_role_focus_stale",
                }
                else 422
            )
        )
        return error(
            request,
            status,
            code.upper(),
            "Preparation plan changed or is invalid; reload before retrying",
        )

    @app.exception_handler(PreferenceConflict)
    async def preference_conflict(request: Request, exc: PreferenceConflict):
        return error(
            request,
            409,
            "PREFERENCES_REVISION_CONFLICT",
            "Preferences changed; reload before saving",
        )

    @app.exception_handler(SavedResourceError)
    async def saved_resource_error(request: Request, exc: SavedResourceError):
        status = (
            404
            if exc.code
            in {
                "saved_resource_not_found",
                "saved_resource_file_not_found",
            }
            else (
                409
                if exc.code
                in {
                    "saved_resource_revision_conflict",
                    "saved_resource_duplicate_url",
                    "saved_resource_file_already_attached",
                    "saved_resource_file_must_be_deleted_first",
                    "saved_resource_file_preview_stale",
                }
                else 422
            )
        )
        return error(
            request, status, exc.code.upper(), "Saved resource request could not be completed"
        )

    @app.exception_handler(RoleImportError)
    async def role_import_error(request: Request, exc: RoleImportError):
        status = (
            422
            if exc.code
            in {
                "unsupported_url",
                "invalid_url",
                "robots_disallowed",
                "job_details_not_found",
                "not_html",
                "unsafe_address",
                "job_unavailable",
                "multiple_jobs_found",
                "job_details_too_long",
            }
            else 502
        )
        messages = {
            "unsupported_url": "Only public Nowcoder HTTPS job pages are supported",
            "invalid_url": "The recruitment URL is invalid",
            "robots_disallowed": "The platform does not permit automated reading of this page; enter the job details manually",
            "robots_unavailable": "The platform's access policy could not be verified; enter the job details manually",
            "redirect_denied": "The page redirected; open the latest recruitment link and try again",
            "job_unavailable": "This job page is unavailable or has expired",
            "job_details_not_found": "Could not identify job details; enter them manually",
        }
        return error(
            request,
            status,
            exc.code.upper(),
            messages.get(exc.code, "Could not read this recruitment page"),
        )

    @app.exception_handler(PreparationError)
    async def preparation_error(request: Request, exc: PreparationError):
        if exc.code == "role_not_found":
            return error(request, 404, "ROLE_NOT_FOUND", "Target role is unavailable")
        if exc.code == "profile_not_found":
            return error(request, 409, "PROFILE_NOT_FOUND", "Save your personal background first")
        return error(request, 422, "PREPARATION_INVALID", "Preparation request is invalid")

    @app.exception_handler(RequirementDecisionError)
    async def requirement_decision_error(request: Request, exc: RequirementDecisionError):
        statuses = {
            "role_not_found": (404, "ROLE_NOT_FOUND", "Target role is unavailable"),
            "profile_not_found": (409, "PROFILE_NOT_FOUND", "Save your personal background first"),
            "requirement_not_found": (
                404,
                "REQUIREMENT_NOT_FOUND",
                "Role requirement is unavailable",
            ),
            "requirement_decision_context_stale": (
                409,
                "REQUIREMENT_DECISION_CONTEXT_STALE",
                "Role, background, or requirement changed; reload the role context",
            ),
            "requirement_decision_revision_conflict": (
                409,
                "REQUIREMENT_DECISION_REVISION_CONFLICT",
                "This decision changed elsewhere; reload the role context",
            ),
            "requirement_decision_request_conflict": (
                409,
                "REQUIREMENT_DECISION_REQUEST_CONFLICT",
                "Request id was reused for a different decision",
            ),
        }
        status, code, message = statuses.get(
            exc.code, (422, "REQUIREMENT_DECISION_INVALID", "Requirement decision is invalid")
        )
        return error(request, status, code, message)

    @app.exception_handler(PreparationPlanError)
    async def preparation_plan_error(request: Request, exc: PreparationPlanError):
        statuses = {
            "preparation_plan_not_found": (404, "Preparation draft is unavailable"),
            "no_relevant_published_source": (422, "No relevant published sources are available"),
            "preparation_background_unsupported": (
                422,
                "Saved background exceeds the task input limits",
            ),
            "role_not_found": (404, "Target role is unavailable"),
            "profile_not_found": (409, "Save your personal background first"),
            "preparation_context_stale": (
                409,
                "Role or personal background changed; reload the preparation context",
            ),
            "preparation_request_id_conflict": (
                409,
                "Request id was reused for different preparation settings",
            ),
            "preparation_plan_conflict": (
                409,
                "Preparation draft conflicts with an existing request",
            ),
        }
        status, message = statuses.get(exc.code, (422, "Preparation request is invalid"))
        return error(request, status, exc.code.upper(), message)

    class ReviewMemorySuggestion(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
        profile_revision: StrictInt = Field(ge=0, le=100000)

    def require_memory(request: Request) -> None:
        require_local_host(request)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")

    memory_routes = APIRouter()

    @memory_routes.get("/v1/memory/reuse")
    async def read_memory_reuse(request: Request):
        require_memory(request)
        return await run_in_threadpool(get_memory_reuse, engine, controlled_identity(request))

    @memory_routes.put("/v1/memory/reuse")
    async def put_memory_reuse(
        payload: SaveMemoryReuse, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        return await run_in_threadpool(
            save_memory_reuse, engine, controlled_identity(request), payload
        )

    @memory_routes.get("/v1/memory/suggestions")
    async def read_memory_suggestions(request: Request, include_task_answers: bool = False):
        require_memory(request)
        try:
            return await run_in_threadpool(
                list_suggestions,
                memory_engine,
                controlled_identity(request),
                include_task_answers=include_task_answers,
            )
        except (HTTPException, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )

    @memory_routes.post("/v1/memory/suggestions/{suggestion_id}/acceptance", status_code=201)
    async def accept_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        try:
            return await run_in_threadpool(
                accept_suggestion,
                memory_engine,
                controlled_identity(request),
                suggestion_id,
                payload.profile_revision,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )

    @memory_routes.post("/v1/memory/suggestions/{suggestion_id}/dismissal", status_code=204)
    async def dismiss_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        try:
            await run_in_threadpool(
                dismiss_suggestion,
                memory_engine,
                controlled_identity(request),
                suggestion_id,
                payload.profile_revision,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )
        return Response(status_code=204)

    @memory_routes.get("/v1/memory/facts")
    async def read_memory_facts(request: Request, page: Annotated[int, Query(ge=0, le=100000)] = 0):
        require_memory(request)
        try:
            return await run_in_threadpool(
                list_facts, memory_engine, controlled_identity(request), page=page
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; enter profile facts manually",
            )

    @memory_routes.post("/v1/memory/facts", status_code=201)
    async def save_memory_fact(
        payload: CreateFact, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                create_fact, memory_engine, controlled_identity(request), payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not saved"
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/correction")
    async def correct_memory_fact(
        fact_id: UUID,
        payload: CorrectFact,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                correct_fact, memory_engine, controlled_identity(request), fact_id, payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; correction was not saved",
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/invalidation")
    async def invalidate_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                decide_fact, memory_engine, controlled_identity(request), fact_id, payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not changed"
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/deletion")
    async def delete_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                decide_fact,
                memory_engine,
                controlled_identity(request),
                fact_id,
                payload,
                delete=True,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not deleted"
            )

    @memory_routes.post("/v1/memory/facts/selection")
    async def choose_memory_facts(
        payload: Selection, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        if not settings.memory_api_enabled or memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                select_facts, memory_engine, controlled_identity(request), payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; enter profile facts manually",
            )

    if settings.memory_api_enabled:
        app.include_router(memory_routes)

    @app.get("/v1/preparation-schedule")
    async def read_preparation_schedule(request: Request):
        require_local_host(request)
        return await run_in_threadpool(get_schedule, engine, controlled_identity(request))

    @app.post("/v1/preparation-schedule/items")
    async def create_schedule_item(
        payload: AddManual, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            add_manual_item, engine, controlled_identity(request), payload
        )

    @app.patch("/v1/preparation-schedule/items/{item_id}")
    async def patch_schedule_item(
        item_id: UUID,
        payload: ChangeItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            change_schedule_item, engine, controlled_identity(request), item_id, payload
        )

    @app.post("/v1/preparation-schedule/preview")
    async def preview_preparation_schedule(
        payload: PreviewRequest, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(preview_plan, engine, controlled_identity(request), payload)

    @app.post("/v1/preparation-schedule/import-report")
    async def import_preparation_report(
        payload: ImportReport, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            import_report_actions, engine, controlled_identity(request), payload
        )

    @app.post("/v1/preparation-schedule/import-report-item")
    async def import_preparation_report_item(
        payload: ImportReportItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            import_report_item, engine, controlled_identity(request), payload
        )

    @app.post("/v1/preparation-schedule/requirement-items")
    async def create_requirement_schedule_item(
        payload: RequirementItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            add_requirement_item, engine, controlled_identity(request), payload
        )

    @app.post("/v1/preparation-schedule/apply")
    async def apply_preparation_schedule(
        payload: ApplyPreview, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            apply_plan_preview, engine, controlled_identity(request), payload
        )

    @app.post("/v1/privacy/deletion/preview")
    async def preview_personal_data_deletion(
        request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if personal_deletion_preview_slots.locked():
            response = error(
                request, 429, "PERSONAL_DELETION_PREVIEW_BUSY", "An impact check is in progress"
            )
            response.headers["Retry-After"] = "3"
            return response
        async with personal_deletion_preview_slots:
            return await run_in_threadpool(preview_personal_deletion, engine, identity)

    @app.post("/v1/privacy/deletion")
    async def delete_personal_data(
        payload: PersonalDeletionRequest,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if payload.scope_binding != personal_deletion_scope_binding(identity):
            return error(
                request, 409, "PERSONAL_DELETION_SCOPE_CHANGED", "Deletion scope has changed"
            )
        if personal_deletion_slots.locked():
            response = error(
                request, 429, "PERSONAL_DELETION_BUSY", "A deletion is already in progress"
            )
            response.headers["Retry-After"] = "3"
            return response
        async with personal_deletion_slots:
            return await run_in_threadpool(
                erase_personal_data, engine, identity, payload.request_id
            )

    @app.get("/v1/privacy/model-authorizations")
    async def read_model_authorizations(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ):
        require_local_host(request)
        return await run_in_threadpool(
            list_model_authorizations,
            engine,
            controlled_identity(request),
            limit=limit,
            offset=offset,
        )

    @app.post("/v1/privacy/model-authorizations/{run_id}/withdrawal")
    async def withdraw_authorization(
        run_id: UUID, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                withdraw_model_authorization, engine, controlled_identity(request), run_id
            )
        except AuthorizationError as exc:
            code = str(exc)
            status = 404 if code == "model_authorization_not_found" else 409
            return error(request, status, code.upper(), "Authorization could not be withdrawn")

    @app.post("/v1/privacy/export", response_class=Response)
    async def download_personal_data(
        request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        # There are no client-selected identities, tables or export filters.
        # Do not queue unbounded snapshots while a download is being prepared.
        if personal_export_slots.locked():
            response = error(request, 429, "PERSONAL_EXPORT_BUSY", "An export is being prepared")
            response.headers["Retry-After"] = "3"
            return response
        async with personal_export_slots:
            content = await run_in_threadpool(export_personal_data, engine, identity)
        return Response(
            content=content,
            media_type="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="cr-personal-data.json"',
            },
        )

    @app.get("/v1/preferences")
    async def read_preferences(request: Request):
        require_local_host(request)
        return await run_in_threadpool(get_preferences, engine, controlled_identity(request))

    def model_credential_failure(request: Request, exc: ModelCredentialError):
        statuses = {
            "model_api_key_invalid": (
                422,
                "MODEL_CREDENTIAL_INVALID",
                "Model key format is invalid",
            ),
            "model_provider_unavailable": (
                503,
                "MODEL_PROVIDER_UNAVAILABLE",
                "Model provider is unavailable",
            ),
            "model_provider_mismatch": (
                422,
                "MODEL_PROVIDER_MISMATCH",
                "Model provider does not match",
            ),
            "model_credential_key_unavailable": (
                503,
                "MODEL_CREDENTIAL_STORAGE_UNAVAILABLE",
                "Model credential storage is unavailable",
            ),
            "model_credential_key_invalid": (
                503,
                "MODEL_CREDENTIAL_STORAGE_UNAVAILABLE",
                "Model credential storage is unavailable",
            ),
            "model_credential_unreadable": (
                503,
                "MODEL_CREDENTIAL_UNREADABLE",
                "Stored model credential cannot be unlocked",
            ),
        }
        status, code, message = statuses.get(
            exc.code,
            (422, "MODEL_CREDENTIAL_INVALID", "Model credential is invalid"),
        )
        return error(request, status, code, message)

    @app.get("/v1/settings/model-credential")
    async def read_model_credential(request: Request):
        require_local_host(request)
        try:
            return await run_in_threadpool(
                model_credential_status, engine, controlled_identity(request), settings
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    @app.put("/v1/settings/model-credential")
    async def put_model_credential(
        payload: SaveModelCredential,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                save_model_credential,
                engine,
                controlled_identity(request),
                settings,
                payload.api_key.get_secret_value(),
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    @app.delete("/v1/settings/model-credential")
    async def remove_model_credential(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                delete_model_credential, engine, controlled_identity(request), settings
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    def model_provider_failure(request: Request, exc: ModelProviderError):
        messages = {
            "model_provider_unavailable": (404, "模型服务商不存在"),
            "model_provider_revision_conflict": (409, "模型服务商配置已被其他位置更新"),
            "model_api_key_invalid": (422, "API Key 格式无效"),
            "model_provider_base_url_required": (422, "请填写服务商 API 地址"),
            "model_provider_active_model_required": (422, "请先获取模型列表并选择当前模型"),
            "model_provider_models_unavailable": (
                422,
                "暂时无法获取可用模型，请稍后重试或手动填写模型",
            ),
            "model_provider_key_required": (422, "请填写 API Key"),
            "model_platform_key_not_supported": (422, "平台默认模型不接受自定义密钥"),
            "model_platform_probe_not_supported": (422, "平台默认模型由部署环境管理"),
            "model_base_url_invalid": (422, "API 地址格式无效"),
            "model_base_url_blocked": (422, "API 地址不能指向内网或本机"),
            "model_provider_network_error": (422, "无法解析服务商域名"),
            "model_credential_key_unavailable": (503, "服务端尚未配置模型密钥加密密钥"),
            "model_credential_key_invalid": (503, "服务端模型密钥加密配置无效"),
            "model_credential_unreadable": (503, "已保存的模型密钥无法解密"),
        }
        status, message = messages.get(exc.code, (422, "模型服务商配置无效"))
        if exc.message:
            message = exc.message
        return error(request, status, exc.code.upper(), message)

    def model_provider_probe_failure(request: Request, exc: ModelProviderProbeError):
        if exc.code in {"model_base_url_invalid", "model_base_url_blocked"}:
            status = 422
        elif exc.code == "model_provider_timeout":
            status = 504
        else:
            status = 502
        return error(request, status, exc.code.upper(), exc.message)

    @app.get("/v1/settings/model-providers")
    async def read_model_providers(request: Request):
        require_local_host(request)
        try:
            return await run_in_threadpool(
                get_model_providers, engine, controlled_identity(request), settings
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @app.put("/v1/settings/model-providers/{provider}")
    async def put_model_provider(
        provider: str,
        payload: SaveModelProvider,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                save_model_provider,
                engine,
                controlled_identity(request),
                settings,
                provider,
                payload,
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @app.delete("/v1/settings/model-providers/{provider}/api-key")
    async def delete_model_provider_key(
        provider: str,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                remove_model_provider_key,
                engine,
                controlled_identity(request),
                settings,
                provider,
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @app.post("/v1/settings/model-providers/{provider}/test")
    async def test_model_provider(
        provider: str,
        request: Request,
        payload: ProbeModelProvider | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            outcome = await run_in_threadpool(
                probe_model_provider,
                engine,
                controlled_identity(request),
                settings,
                provider,
                payload or ProbeModelProvider(),
            )
            return outcome.public()
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)
        except ModelProviderProbeError as exc:
            return model_provider_probe_failure(request, exc)

    async def read_or_refresh_provider_models(
        provider: str,
        request: Request,
        payload: ProbeModelProvider,
    ):
        try:
            models = await run_in_threadpool(
                list_model_provider_models,
                engine,
                controlled_identity(request),
                settings,
                provider,
                payload,
            )
            return {"provider": provider, "models": models}
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)
        except ModelProviderProbeError as exc:
            return model_provider_probe_failure(request, exc)

    @app.get("/v1/settings/model-providers/{provider}/models")
    async def read_model_provider_models(provider: str, request: Request):
        require_local_host(request)
        return await read_or_refresh_provider_models(
            provider, request, ProbeModelProvider()
        )

    @app.post("/v1/settings/model-providers/{provider}/models")
    async def refresh_model_provider_models(
        provider: str,
        request: Request,
        payload: ProbeModelProvider | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await read_or_refresh_provider_models(
            provider, request, payload or ProbeModelProvider()
        )

    def account_settings_failure(request: Request, exc: AccountSettingsError):
        messages = {
            "account_revision_conflict": (409, "账户设置已在其他位置更新"),
            "avatar_size_invalid": (413, "头像文件过大，不能超过 5 MB"),
            "avatar_type_invalid": (
                422,
                "无法识别为图片，请上传 JPG、PNG、WebP、BMP 或 GIF 图片",
            ),
            "email_service_not_configured": (503, "当前部署尚未配置发信服务，无法更换邮箱"),
            "email_delivery_failed": (502, "验证码邮件发送失败，请稍后重试"),
            "email_verification_invalid": (422, "邮箱验证码无效或已过期"),
            "tasks_must_stop": (409, "仍有任务正在运行，请先停止或等待任务结束"),
            "model_request_in_flight": (409, "仍有模型请求尚未结束，请稍后重试"),
            "model_usage_requires_reconciliation": (409, "仍有模型用量等待核对，请稍后重试"),
            "linked_sources_require_ownership_review": (409, "存在共享资料关联，需先解除关联"),
            "background_work_must_finish": (409, "仍有后台任务尚未结束，请稍后重试"),
            "linked_records_require_ownership_review": (409, "存在需要核对的关联记录"),
            "account_operation_busy": (409, "数据正在被其他操作使用，请稍后重试"),
            "account_operation_unavailable": (503, "账户数据操作暂不可用"),
            "account_access_denied": (403, "当前账户无权执行该操作"),
        }
        status, message = messages.get(exc.code, (422, "账户设置操作未完成"))
        return error(request, status, exc.code.upper(), message)

    def account_settings_view(value: dict) -> dict:
        return {
            **value,
            "auth_method": identity_mode,
            **account_settings_capabilities(
                settings,
                oidc_enabled=oidc_enabled,
                local_auth_enabled=local_auth_enabled,
            ),
        }

    @app.get("/v1/settings/account")
    async def read_account_settings(request: Request):
        require_local_host(request)
        try:
            value = await run_in_threadpool(
                get_account_settings, engine, controlled_identity(request)
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.put("/v1/settings/account")
    async def put_account_settings(
        payload: SaveAccountProfile,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            value = await run_in_threadpool(
                save_account_profile, engine, controlled_identity(request), payload
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.post("/v1/settings/account/avatar")
    async def put_account_avatar(
        request: Request,
        file: UploadFile = File(...),
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        content = await file.read(MAX_AVATAR_BYTES + 1)
        try:
            value = await run_in_threadpool(
                save_account_avatar,
                engine,
                controlled_identity(request),
                content,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.get("/v1/settings/account/avatar")
    async def read_account_avatar(request: Request):
        require_local_host(request)
        avatar = await run_in_threadpool(
            get_account_avatar, engine, controlled_identity(request)
        )
        if avatar is None:
            return error(request, 404, "ACCOUNT_AVATAR_NOT_FOUND", "尚未上传头像")
        return Response(
            content=avatar["content"],
            media_type=avatar["content_type"],
            headers={
                "Cache-Control": "private, no-store",
                "ETag": f'"{avatar["sha256"]}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.delete("/v1/settings/account/avatar")
    async def remove_account_avatar(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            value = await run_in_threadpool(
                delete_account_avatar, engine, controlled_identity(request)
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.post("/v1/settings/account/email/change")
    async def start_email_change(
        payload: RequestEmailChange,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            value = await run_in_threadpool(
                request_email_change,
                engine,
                controlled_identity(request),
                settings,
                payload.email,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.post("/v1/settings/account/email/verify")
    async def finish_email_change(
        payload: VerifyEmailChange,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            value = await run_in_threadpool(
                verify_email_change,
                engine,
                controlled_identity(request),
                payload.email,
                payload.code,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.post("/v1/settings/account/password")
    async def change_account_password(
        payload: ChangePassword,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if local_auth_enabled:
            auth_session = getattr(request.state, "auth_session", None)
            if (
                auth_session is None
                or auth_session.kind != "local"
                or auth_session.username is None
                or auth_session.auth_version is None
            ):
                return error(request, 401, "LOGIN_REQUIRED", "请先登录")
            identity = controlled_identity(request)
            try:
                record = await run_in_threadpool(read_local_auth, engine, auth_session.username)
            except SQLAlchemyError:
                return error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
            if (
                record is None
                or not record.active
                or record.auth_version != auth_session.auth_version
            ):
                return error(request, 401, "LOGIN_REQUIRED", "登录状态已失效，请重新登录")
            if not await run_in_threadpool(
                verify_password, payload.current_password, record.password_hash
            ):
                return error(request, 400, "INVALID_CURRENT_PASSWORD", "当前密码不正确")
            try:
                new_password_hash = await run_in_threadpool(hash_password, payload.new_password)
                outcome, new_version = await run_in_threadpool(
                    change_local_password,
                    engine,
                    auth_session.username,
                    identity,
                    record.auth_version,
                    new_password_hash,
                )
            except SQLAlchemyError:
                return error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
            if outcome == "conflict":
                return error(
                    request,
                    409,
                    "PASSWORD_CHANGED_ELSEWHERE",
                    "密码已在其他位置修改，请重新登录",
                )
            if outcome != "updated" or new_version is None:
                return error(request, 401, "LOGIN_REQUIRED", "登录状态已失效，请重新登录")
            try:
                await sessions.revoke_session(request.cookies.get(session_cookie, ""))
                token = await sessions.open_session(
                    identity,
                    kind="local",
                    remember_me=auth_session.remember_me,
                    auth_version=new_version,
                    username=auth_session.username,
                )
            except (RedisError, RuntimeError):
                return error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
            value = await run_in_threadpool(get_account_settings, engine, identity)
            response = JSONResponse(content=account_settings_view(value))
            max_age = auth_session.cookie_max_age
            if max_age is not None:
                response.set_cookie(
                    session_cookie,
                    token,
                    max_age=max_age,
                    **cookie_options,
                )
            else:
                response.set_cookie(session_cookie, token, **cookie_options)
            return response
        controlled_identity(request)
        code = (
            "PASSWORD_MANAGED_BY_IDENTITY_PROVIDER"
            if oidc_enabled
            else "PASSWORD_LOGIN_NOT_CONFIGURED"
        )
        return error(
            request,
            409,
            code,
            "当前登录密码由组织身份服务管理，请在该服务中修改"
            if oidc_enabled
            else "当前部署使用受控本机身份，没有独立的登录密码",
        )

    @app.post("/v1/settings/privacy/clear-history")
    async def clear_account_research_history(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                clear_research_history, engine, controlled_identity(request)
            )
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @app.delete("/v1/settings/account")
    async def remove_account(
        request: Request,
        payload: ConfirmAccountDeletion | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            result = await run_in_threadpool(delete_account, engine, identity)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)
        response = JSONResponse(content=result)
        if session_auth_enabled:
            token = request.cookies.get(session_cookie, "")
            try:
                await sessions.revoke_session(token)
            except RedisError:
                logger.warning("account session token cleanup deferred to revoked membership")
            response.delete_cookie(session_cookie, **cookie_options)
        return response

    @app.get("/v1/task-reminders")
    async def read_task_reminders(request: Request):
        require_local_host(request)
        return await run_in_threadpool(list_task_reminders, engine, controlled_identity(request))

    @app.put("/v1/preferences")
    async def put_preferences(
        payload: SavePreferences,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_preferences, engine, controlled_identity(request), payload
        )

    @app.get("/v1/learning-resources/context/{role_id}")
    async def learning_resource_context(role_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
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

    @app.get("/v1/learning-resources/context/{role_id}/snapshot")
    async def read_learning_snapshot(
        role_id: UUID, request: Request, topic: Annotated[str, Query(min_length=1, max_length=32)]
    ):
        from cr_core.learning_publication import reviewed_snapshot_status

        require_local_host(request)
        identity = controlled_identity(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        return await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)

    @app.post("/v1/learning-resources/context/{role_id}/snapshot")
    async def import_learning_snapshot(
        role_id: UUID,
        request: Request,
        topic: Annotated[str, Query(min_length=1, max_length=32)],
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_catalog import reviewed_learning_document
        from cr_core.learning_publication import reviewed_snapshot_status

        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context) or reviewed_learning_document(topic) is None:
            raise LearningDiscoveryError("learning_topic_invalid")
        current = await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)
        if current and current["source_version_id"]:
            return current
        await publish_preparation_source(identity, topic)
        return await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)

    @app.get("/v1/learning-resources/automatic")
    async def read_automatic_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
    ):
        require_local_host(request)
        return await run_in_threadpool(
            read_refresh,
            engine,
            controlled_identity(request),
            page=page,
            page_size=page_size,
        )

    @app.post("/v1/learning-resources/dismissals", status_code=204)
    async def update_learning_dismissal(
        payload: LearningDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(
            set_learning_dismissal,
            engine,
            controlled_identity(request),
            payload.url,
            payload.dismissed,
        )
        return Response(status_code=204)

    @app.post("/v1/learning-resources/discover")
    async def discover_learning_resources(
        payload: DiscoverLearningResources,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        topics = discovery_topics(context)
        topic = payload.topic or next(iter(topics), None)
        if topic is None or topic not in topics:
            raise LearningDiscoveryError("learning_topic_invalid")
        # Anonymous provider quota: one new search per owner every 10s; the concurrency
        # semaphore protects the shared upstream without letting one account block another.
        retry_after = learning_search_retry_after(identity)
        if retry_after or learning_search_slots.locked():
            code = "LEARNING_SEARCH_RATE_LIMITED" if retry_after else "LEARNING_SEARCH_BUSY"
            response = error(request, 429, code, "Retry search later")
            response.headers["Retry-After"] = str(retry_after or 2)
            return response
        mark_learning_search(identity, 10)
        async with learning_search_slots:
            result = await run_in_threadpool(search_learning_repositories, topic)
        result = {
            **result,
            "role_id": payload.role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
        }
        await run_in_threadpool(save_learning_result, engine, identity, result)
        items = result["items"]
        if items:
            dismissed = await run_in_threadpool(dismissed_learning_urls, engine, identity)
            items = visible_learning_items(items, dismissed)
        page_items, pagination = paginate_learning_items(
            items, page=payload.page, page_size=payload.page_size
        )
        saved = await run_in_threadpool(
            active_saved_urls, engine, identity, [item["url"] for item in page_items]
        )
        return {
            **result,
            "items": [{**item, "saved": item["url"] in saved} for item in page_items],
            **pagination,
            "role_id": payload.role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
        }

    @app.post("/v1/learning-resources/refresh")
    async def refresh_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
        role_id: UUID | None = None,
        topic: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        """Re-run discovery for the owner's current role instead of replaying the last result."""
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if role_id is None and topic is None:
            context_status = await run_in_threadpool(refresh_context_status, engine, identity)
        else:
            context_status = await run_in_threadpool(
                refresh_context_status,
                engine,
                identity,
                role_id=role_id,
                topic=topic,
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
        retry_after = learning_search_retry_after(identity)
        if retry_after or learning_search_slots.locked():
            code = "LEARNING_SEARCH_RATE_LIMITED" if retry_after else "LEARNING_SEARCH_BUSY"
            response = error(request, 429, code, "Retry search later")
            response.headers["Retry-After"] = str(retry_after or 2)
            return response
        mark_learning_search(identity, 10)
        async with learning_search_slots:
            selection = (
                {"role_id": role_id, "topic": topic}
                if role_id is not None or topic is not None
                else {}
            )
            return await run_in_threadpool(
                refresh_learning_now,
                engine,
                identity,
                **selection,
                page=page,
                page_size=page_size,
            )

    @app.post("/v1/learning-resources/preview")
    async def preview_learning_resource(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        nonlocal next_learning_preview
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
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
        if learning_search_slots.locked() or time.monotonic() < next_learning_preview:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_preview = time.monotonic() + 2
        async with learning_search_slots:
            return await run_in_threadpool(read_learning_preview, payload.repository)

    @app.post("/v1/learning-resources/publish")
    async def publish_learning_candidate(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_publication import publish_candidate_document

        nonlocal next_learning_publish
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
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
        if learning_search_slots.locked() or time.monotonic() < next_learning_publish:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_publish = time.monotonic() + 2

        def publish():
            client = storage_client(settings)
            try:
                result = publish_candidate_document(
                    engine,
                    identity,
                    SnapshotObjects(client, settings.s3_bucket),
                    payload.repository,
                )
            finally:
                client.close()
            bind_saved_source(
                engine,
                identity,
                f"https://github.com/{payload.repository}",
                result.source_id,
                result.source_version_id,
            )
            return {
                "repository": payload.repository,
                "source_id": str(result.source_id),
                "source_version_id": str(result.source_version_id),
                "reused": result.reused,
            }

        try:
            async with learning_search_slots:
                return await run_in_threadpool(publish)
        except SourceError as exc:
            learning_codes = {
                "learning_readme_missing",
                "learning_readme_too_large",
                "learning_search_rate_limited",
                "learning_search_invalid_response",
                "learning_search_unavailable",
            }
            if exc.code in learning_codes:
                raise LearningDiscoveryError(exc.code) from None
            logger.warning("Learning candidate publication failed: %s", exc.code)
            raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.post("/v1/saved-resources/{resource_id}/publish")
    async def publish_saved_resource(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_publication import publish_candidate_document

        nonlocal next_learning_publish
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if learning_search_slots.locked() or time.monotonic() < next_learning_publish:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_publish = time.monotonic() + 2

        def publish():
            row = get_saved_resource(engine, identity, resource_id)
            repository = saved_github_repository(row["url"])
            if repository is None:
                raise LearningDiscoveryError("learning_repository_invalid")
            if row["source_version_id"] is not None:
                return row
            client = storage_client(settings)
            try:
                result = publish_candidate_document(
                    engine,
                    identity,
                    SnapshotObjects(client, settings.s3_bucket),
                    repository,
                )
            finally:
                client.close()
            bind_saved_source(
                engine, identity, row["url"], result.source_id, result.source_version_id
            )
            return get_saved_resource(engine, identity, resource_id)

        try:
            async with learning_search_slots:
                return await run_in_threadpool(publish)
        except SourceError as exc:
            if exc.code.startswith("learning_"):
                raise LearningDiscoveryError(exc.code) from None
            logger.warning("Saved resource publication failed: %s", exc.code)
            raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.get("/v1/sources")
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
        require_local_host(request)
        return await run_in_threadpool(
            list_sources,
            engine,
            controlled_identity(request),
            query=q,
            kind=kind,
            access_scope=access_scope,
            status=status,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    @app.get("/v1/saved-resources")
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
        require_local_host(request)
        return await run_in_threadpool(
            list_saved_resources,
            engine,
            controlled_identity(request),
            query=q,
            category=category,
            tag=tag,
            kind=kind,
            source=source,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    @app.get("/v1/saved-resources/{resource_id}")
    async def read_saved_resource(resource_id: UUID, request: Request):
        require_local_host(request)
        resource = await run_in_threadpool(
            get_saved_resource, engine, controlled_identity(request), resource_id
        )
        if resource is None:
            raise HTTPException(status_code=404, detail="Not found")
        return resource

    @app.put("/v1/saved-resources/{resource_id}")
    async def put_saved_resource(
        resource_id: UUID,
        payload: SaveResource,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_resource, engine, controlled_identity(request), resource_id, payload
        )

    @app.post("/v1/saved-resources")
    async def create_saved_resource_route(
        payload: CreateSavedResource,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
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

    @app.post("/v1/saved-resources/{resource_id}/file-preview")
    async def preview_saved_resource_file(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        controlled_identity(request)
        payload, data, _, preview = await collect_saved_file(request, SavedFileInput)
        return {
            "schema_version": "saved-resource-file-preview-v1",
            "file_name": payload.file_name,
            "file_size": len(data),
            "file_sha256": hashlib.sha256(data).hexdigest(),
            "preview_text": preview[:4000],
            "preview_truncated": len(preview) > 4000,
        }

    @app.put("/v1/saved-resources/{resource_id}/file")
    async def put_saved_resource_file(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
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

    @app.get("/v1/saved-resources/{resource_id}/file")
    async def read_saved_resource_file(resource_id: UUID, request: Request):
        require_local_host(request)
        file = await run_in_threadpool(
            get_saved_file, engine, controlled_identity(request), resource_id
        )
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

    @app.delete("/v1/saved-resources/{resource_id}/file", status_code=204)
    async def delete_saved_resource_file(
        resource_id: UUID,
        request: Request,
        revision: Annotated[int, Query(ge=1, le=100000)],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(
            delete_saved_file, engine, controlled_identity(request), resource_id, revision
        )
        return Response(status_code=204)

    @app.delete("/v1/saved-resources/{resource_id}", status_code=204)
    async def delete_saved_resource(
        resource_id: UUID,
        request: Request,
        revision: Annotated[int, Query(ge=1, le=100000)],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(
            remove_resource, engine, controlled_identity(request), resource_id, revision
        )
        return Response(status_code=204)

    @app.post("/v1/saved-resources/batch-delete", status_code=200)
    async def batch_delete_saved_resources(
        payload: BatchDeleteSavedResources,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        removed = await run_in_threadpool(
            delete_saved_resources,
            engine,
            controlled_identity(request),
            payload.ids,
            payload.expected_revision,
        )
        return {"removed": removed}

    @app.post("/v1/profile/parse-resume")
    async def preview_resume(
        request: Request,
        file_format: Literal["pdf", "txt", "md"],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        controlled_identity(request)
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        expected = "application/pdf" if file_format == "pdf" else "text/plain"
        if content_type != expected:
            raise ResumeImportError("resume_unsupported_format")

        async def collect():
            result = bytearray()
            async for chunk in request.stream():
                if len(result) + len(chunk) > MAX_FILE_BYTES:
                    raise ResumeImportError("resume_file_too_large")
                result.extend(chunk)
            return bytes(result)

        # reason=owned parser capacity; dependency=two slots; timeout=1s;
        # poll=single acquire; critical_path=true; fallback=429 without reading file.
        try:
            await asyncio.wait_for(resume_slots.acquire(), timeout=1)
        except TimeoutError:
            return error(request, 429, "RESUME_BUSY", "Resume parser is busy; retry later")
        try:
            # reason=bounded upload; dependency=request body; timeout=10s;
            # poll=stream; critical_path=true; fallback=408 without persistence.
            try:
                data = await asyncio.wait_for(collect(), timeout=10)
            except TimeoutError:
                return error(request, 408, "RESUME_UPLOAD_TIMEOUT", "Resume upload timed out")
            preview = await run_in_threadpool(parse_resume, data, file_format)
            return JSONResponse(preview, headers={"Cache-Control": "no-store"})
        finally:
            resume_slots.release()

    @app.post("/v1/profile/import-resume")
    async def save_reviewed_resume(
        payload: ConfirmResume,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def persist():
            saved = confirm_resume(engine, identity, payload)
            schedule_profile_discovery(engine, identity, saved)
            return saved

        value = await run_in_threadpool(persist)
        from fastapi.encoders import jsonable_encoder

        return JSONResponse(jsonable_encoder(value), headers={"Cache-Control": "no-store"})

    @app.get("/v1/profile")
    async def read_profile(request: Request):
        require_local_host(request)
        return await run_in_threadpool(get_profile, engine, controlled_identity(request))

    @app.get("/v1/profile/job-intent")
    async def read_profile_job_intent(request: Request):
        require_local_host(request)
        profile = await run_in_threadpool(get_profile, engine, controlled_identity(request))
        result = derive_job_intent(profile)
        return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})

    @app.get("/v1/profile/changes")
    async def read_profile_changes(request: Request, limit: Annotated[int, Query(ge=1, le=20)] = 8):
        require_local_host(request)
        return await run_in_threadpool(
            list_profile_changes, engine, controlled_identity(request), limit=limit
        )

    @app.put("/v1/profile")
    async def save_profile(
        payload: ReplaceProfile,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def persist():
            saved = replace_profile(engine, identity, payload)
            schedule_profile_discovery(engine, identity, saved)
            return saved

        return await run_in_threadpool(persist)

    @app.get("/v1/roles")
    async def read_roles(request: Request, archived: bool = False):
        require_local_host(request)
        return await run_in_threadpool(
            list_roles, engine, controlled_identity(request), archived=archived
        )

    @app.post("/v1/workspaces/{workspace_id}/jobs/discover", status_code=202)
    async def create_job_discovery(
        workspace_id: UUID,
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        result = await run_in_threadpool(
            create_discovery_run,
            engine,
            identity,
            payload.request_id,
            query=payload.query,
            city=payload.city,
            limit=payload.limit,
            platform=payload.platform,
        )
        return JSONResponse(
            status_code=202,
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/workspaces/{workspace_id}/jobs")
    async def list_job_discovery(workspace_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        return await run_in_threadpool(get_job_discovery_snapshot, engine, identity)

    @app.get("/v1/workspaces/{workspace_id}/jobs/discovery-runs/{run_id}")
    async def read_job_discovery_run(workspace_id: UUID, run_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        result = await run_in_threadpool(get_discovery_run, engine, identity, run_id)
        if result is None:
            return error(request, 404, "JOB_DISCOVERY_RUN_NOT_FOUND", "Discovery run not found")
        return result

    @app.post("/v1/jobs/discover", status_code=202)
    async def create_current_job_discovery(
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        result = await run_in_threadpool(
            create_discovery_run,
            engine,
            identity,
            payload.request_id,
            query=payload.query,
            city=payload.city,
            limit=payload.limit,
            platform=payload.platform,
        )
        return JSONResponse(
            status_code=202,
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/jobs")
    async def read_current_job_discovery(request: Request):
        require_local_host(request)
        result = await run_in_threadpool(
            get_job_discovery_snapshot, engine, controlled_identity(request)
        )
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.post("/v1/jobs/dismissals", status_code=204)
    async def dismiss_current_job(
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(set_job_dismissal, engine, controlled_identity(request), payload)
        return Response(status_code=204)

    @app.post("/v1/workspaces/{workspace_id}/jobs/dismissals", status_code=204)
    async def dismiss_workspace_job(
        workspace_id: UUID,
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        await run_in_threadpool(set_job_dismissal, engine, identity, payload)
        return Response(status_code=204)

    @app.get("/v1/jobs/discovery-runs/{run_id}")
    async def read_current_job_discovery_run(run_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        result = await run_in_threadpool(get_discovery_run, engine, identity, run_id)
        if result is None:
            return error(request, 404, "JOB_DISCOVERY_RUN_NOT_FOUND", "Discovery run not found")
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/jobs/nowcoder/{job_id}/comparison")
    async def compare_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        fetched_at: AwareDatetime,
        request: Request,
    ):
        require_local_host(request)
        return await run_in_threadpool(
            get_nowcoder_comparison, engine, controlled_identity(request), job_id, fetched_at
        )

    @app.post("/v1/jobs/nowcoder/{job_id}/save")
    async def save_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        payload: SaveNowcoderRole,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_nowcoder_role,
            engine,
            controlled_identity(request),
            job_id,
            payload.fetched_at,
            payload.request_id,
        )

    @app.post("/v1/roles/discover", include_in_schema=False)
    @app.post("/v1/roles/discover/save", include_in_schema=False)
    async def retired_role_discovery(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        controlled_identity(request)
        response = error(request, 410, "ROLE_DISCOVERY_RETIRED", "Use Nowcoder job discovery")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/v1/roles/parse")
    async def parse_role(
        request: Request,
        payload: ParseRoleUrl,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            await enforce_sliding_window(
                app_redis,
                hashed_key("cr:roles:parse-rate", f"{identity.workspace_id}:{identity.actor_id}"),
                settings.role_parse_rate_limit,
                settings.role_parse_rate_window_seconds,
            )
        except RateLimitExceeded as exceeded:
            response = error(request, 429, "ROLE_PARSE_RATE_LIMITED", "Retry job parsing later")
            response.headers["Retry-After"] = str(exceeded.retry_after)
            return response
        except RedisError:
            return error(
                request, 503, "ROLE_PARSE_RATE_LIMIT_UNAVAILABLE", "Job parsing is unavailable"
            )
        return await run_in_threadpool(parse_role_url, payload.url)

    @app.get("/v1/roles/{role_id}")
    async def read_role(role_id: UUID, request: Request):
        require_local_host(request)
        role = await run_in_threadpool(get_role, engine, controlled_identity(request), role_id)
        if role is None:
            raise HTTPException(status_code=404, detail="Not found")
        return role

    @app.put("/v1/roles/{role_id}")
    async def put_role(
        role_id: UUID,
        payload: SaveUserRole,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if payload.role_id != role_id:
            raise HTTPException(status_code=422, detail="Role id mismatch")
        return await run_in_threadpool(save_role, engine, controlled_identity(request), payload)

    @app.get("/v1/roles/{role_id}/profile-comparison")
    async def compare_role_profile(role_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_role_profile_comparison, engine, controlled_identity(request), role_id
        )

    @app.get("/v1/diagnostics/aggregate")
    async def read_role_diagnostic_aggregate(request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            role_diagnostic_aggregate, engine, controlled_identity(request)
        )

    @app.get("/v1/roles/{role_id}/preparation-context")
    async def role_preparation_context(role_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_role_preparation_context, engine, controlled_identity(request), role_id
        )

    @app.put(
        "/v1/roles/{role_id}/requirements/{line}/decision",
        response_model=RoleRequirementDecisionReceipt,
    )
    async def save_role_requirement_decision_route(
        role_id: UUID,
        line: Annotated[int, Path(ge=1, le=12000)],
        payload: SaveRequirementDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_requirement_decision,
            engine,
            controlled_identity(request),
            role_id,
            line,
            payload,
        )

    @app.post("/v1/interview-preparation-plans", status_code=201)
    async def submit_interview_preparation_plan(
        payload: CreatePreparationPlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if payload.memory_references and memory_engine is None:
            raise MemoryError("memory_reuse_disabled")
        return await run_in_threadpool(
            create_preparation_plan, engine, controlled_identity(request), payload
        )

    @app.get("/v1/interview-preparation-plans", response_model=list[PreparationDraftSummary])
    async def read_interview_preparation_drafts(request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            list_preparation_drafts, engine, controlled_identity(request)
        )

    @app.get("/v1/interview-preparation-plans/{plan_id}")
    async def read_interview_preparation_plan(plan_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_preparation_plan, engine, controlled_identity(request), plan_id
        )

    @app.post("/v1/interview-preparation-plans/{plan_id}/research-plan", status_code=201)
    async def convert_interview_preparation_plan(
        plan_id: UUID,
        payload: ConvertPreparationPlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        policy = await run_in_threadpool(
            load_effective_preparation_model_policy, engine, identity, settings
        )
        if policy is None:
            raise ModelPlanError("preparation_model_unavailable")
        options = {
            "model_account_id": policy.account_id,
            "model_config": policy.config,
            "model_quota": policy.quota,
        }

        async def convert(*, allow_fallback: bool = False):
            return await run_in_threadpool(
                convert_preparation_plan,
                engine,
                identity,
                plan_id,
                payload.digest,
                memory_enabled=memory_engine is not None,
                allow_source_fallback=allow_fallback,
                **options,
            )

        attempted: set[str] = set()
        while True:
            try:
                return await convert()
            except PreparationSourceMissing as missing:
                if missing.topic is None or preparation_source_slots.locked():
                    raise
                topic = missing.topic
            if topic in attempted or len(attempted) >= 4:
                # Every candidate this role names was tried more than once.
                # Keep the honest zero-citation report instead of looping.
                return await convert(allow_fallback=True)
            attempted.add(topic)
            try:
                await publish_preparation_source(identity, topic)
            except LearningDiscoveryError:
                raise PreparationPlanError("no_relevant_published_source") from None

    async def publish_preparation_source(identity: WorkspaceContext, topic: str):
        if preparation_source_slots.locked():
            raise LearningDiscoveryError("learning_search_rate_limited")
        async with preparation_source_slots:

            def publish():
                from cr_core.learning_publication import publish_learning_document
                from cr_core.sources.publication import SnapshotObjects

                client = storage_client(settings)
                try:
                    publish_learning_document(
                        engine, identity, SnapshotObjects(client, settings.s3_bucket), topic
                    )
                finally:
                    client.close()

            try:
                await run_in_threadpool(publish)
            except SourceError as exc:
                logger.warning("Preparation source publication failed: %s", exc.code)
                raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.post("/v1/research-plans", status_code=201)
    async def submit_profile_plan(
        payload: CreateProfilePlan, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            create_plan, engine, controlled_identity(request), payload.task_id, payload.input
        )

    @app.get("/v1/research-tasks/{task_id}/plan")
    async def read_profile_plan(task_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_research_plan, engine, controlled_identity(request), task_id
        )

    @app.get("/v1/research-tasks/{task_id}/model-plan")
    async def read_model_plan(task_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_model_plan, engine, controlled_identity(request), task_id
        )

    @app.post("/v1/research-tasks/{task_id}/model-plan/decision")
    async def decide_preparation_model_plan(
        task_id: UUID,
        payload: DecideProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        policy = None
        if payload.decision == "confirmed":
            policy = await run_in_threadpool(
                load_effective_preparation_model_policy, engine, identity, settings
            )
            if policy is None:
                raise ModelPlanError("preparation_model_unavailable")
        return await run_in_threadpool(
            decide_model_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.digest,
            payload.decision,
            policy.config if policy is not None else None,
        )

    @app.post("/v1/research-tasks/{task_id}/plan")
    async def edit_profile_plan(
        task_id: UUID,
        payload: EditProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def load_policy():
            return load_effective_preparation_model_policy(engine, identity, settings)

        return await run_in_threadpool(
            revise_research_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.content,
            load_policy,
        )

    @app.post("/v1/research-tasks/{task_id}/plan/decision")
    async def decide_profile_plan(
        task_id: UUID,
        payload: DecideProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def load_policy():
            return load_effective_preparation_model_policy(engine, identity, settings)

        return await run_in_threadpool(
            decide_research_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.digest,
            payload.decision,
            load_policy if payload.decision == "confirmed" else None,
        )

    @app.get("/health/live", response_model=Health)
    def live():
        return Health(status="ok")

    @app.get("/health", response_model=Health)
    def health():
        return Health(status="ok")

    def require_admin_origin(request: Request) -> None:
        require_local_host(request)
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(status_code=403, detail="Request origin rejected")
        if request.headers.get("origin") is not None:
            require_local_write_origin(request, request.headers.get("origin"))

    @app.get("/v1/admin/access", response_model=OperationsAccess)
    async def admin_access(request: Request):
        require_admin_origin(request)
        identity = controlled_identity(request)
        try:
            access = await run_in_threadpool(get_operations_access, engine, identity)
        except SQLAlchemyError:
            return error(request, 503, "OPERATIONS_UNAVAILABLE", "Access check unavailable")
        return {**access, "identity_mode": identity_mode}

    @app.get("/v1/admin/operations")
    async def admin_operations(request: Request):
        require_admin_origin(request)
        identity = controlled_identity(request)
        if operations_slots.locked():
            response = error(request, 429, "OPERATIONS_BUSY", "Operations check is busy")
            response.headers["Retry-After"] = "3"
            return response
        async with operations_slots:
            try:
                if not await run_in_threadpool(
                    record_access_decision, engine, identity, "operations_view"
                ):
                    raise HTTPException(status_code=403, detail="Workspace administrator required")
                snapshot = await run_in_threadpool(get_operations_snapshot, engine, identity)
            except SQLAlchemyError:
                return error(request, 503, "OPERATIONS_UNAVAILABLE", "Operations check unavailable")
            # Permission is checked before probing infrastructure. Network I/O is
            # outside the short workspace transaction and never inspects user data.
            redis_ok = await run_in_threadpool(redis_reachable, settings)
            worker_presence = (
                await run_in_threadpool(read_worker_presence, settings.redis_url.get_secret_value())
                if redis_ok
                else "unavailable"
            )
        return {
            **snapshot,
            "identity_mode": identity_mode,
            "services": {
                "api": "ready",
                "database": "ready",
                "redis": "ready" if redis_ok else "unavailable",
                "worker_heartbeat": worker_presence,
            },
            "connections": {
                "recruitment": "nowcoder_public",
                # Capability declaration, not a live provider health probe.
                "learning_search": "github_public_repositories",
            },
            "access_audit": "ready",
        }

    @app.get("/v1/admin/access-audit")
    async def admin_access_audit(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        decision: Literal["allowed", "denied"] | None = None,
        action: Literal["operations_view", "audit_view"] | None = None,
    ):
        require_admin_origin(request)
        identity = controlled_identity(request)
        if operations_slots.locked():
            response = error(request, 429, "OPERATIONS_BUSY", "Operations check is busy")
            response.headers["Retry-After"] = "3"
            return response
        async with operations_slots:
            try:
                if not await run_in_threadpool(
                    record_access_decision, engine, identity, "audit_view"
                ):
                    raise HTTPException(status_code=403, detail="Workspace administrator required")
                result = await run_in_threadpool(
                    list_access_events,
                    engine,
                    identity,
                    limit=limit,
                    cursor=cursor,
                    decision=decision,
                    action=action,
                )
            except SQLAlchemyError:
                return error(request, 503, "OPERATIONS_UNAVAILABLE", "Access audit unavailable")
            except ValueError:
                return error(request, 422, "INVALID_AUDIT_QUERY", "Invalid access audit query")
        return {**result, "identity_mode": identity_mode}

    @app.get("/health/ready", response_model=Health, responses={503: {"model": ErrorResponse}})
    async def ready(request: Request):
        try:
            await run_in_threadpool(database_health, engine)
        except Exception:
            logger.warning("database_not_ready request_id=%s", request.state.request_id)
            return error(request, 503, "DATABASE_NOT_READY", "Database or migration unavailable")
        return Health(status="ready")

    @app.post(
        "/v1/research-tasks",
        response_model=ResearchTaskCreated,
        status_code=201,
        responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    )
    async def submit_research_task(
        payload: CreateResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            handle = await run_in_threadpool(
                create_task,
                engine,
                identity,
                payload.goal,
                task_id=payload.task_id,
                input_snapshot={"goal": payload.goal, "source_urls": payload.source_urls},
                budget=payload.budget.model_dump(),
            )
        except ResearchTaskError as exc:
            if exc.code == "task_id_conflict":
                return error(
                    request, 409, "TASK_ID_CONFLICT", "Task id conflicts with an existing request"
                )
            if exc.code == "invalid_goal":
                return error(request, 422, "INVALID_GOAL", "Invalid goal")
            if exc.code == "invalid_budget":
                return error(request, 422, "INVALID_BUDGET", "Invalid budget")
            raise
        return ResearchTaskCreated(
            task_id=handle.task_id, run_id=handle.run_id, generation=handle.generation
        )

    async def catalog_response(
        request,
        limit,
        page,
        page_size,
        cursor,
        query,
        status,
        role_id,
        task_kind,
        deliverable,
        date_from,
        date_to,
        timezone_name,
        *,
        results_only=False,
    ):
        require_local_host(request)
        identity = controlled_identity(request)
        try:
            return await run_in_threadpool(
                list_task_catalog,
                engine,
                identity,
                limit=limit,
                page=page,
                page_size=page_size,
                cursor=cursor,
                query=query,
                status=status,
                role_id=role_id,
                task_kind=task_kind,
                deliverable=deliverable,
                date_from=date_from,
                date_to=date_to,
                timezone_name=timezone_name,
                results_only=results_only,
            )
        except ResearchTaskError as exc:
            if exc.code.startswith("invalid_catalog_"):
                return error(request, 422, "INVALID_CATALOG_QUERY", "Invalid catalog query")
            raise

    @app.get("/v1/research-tasks")
    async def research_task_index(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        query: Annotated[str, Query(max_length=200)] = "",
        status: Annotated[str | None, Query(max_length=24)] = None,
        role_id: UUID | None = None,
        task_kind: Annotated[str | None, Query(max_length=32)] = None,
        deliverable: Annotated[str | None, Query(max_length=32)] = None,
        date_from: date | None = None,
        date_to: date | None = None,
        timezone: Annotated[str, Query(max_length=64)] = "Asia/Shanghai",
    ):
        return await catalog_response(
            request,
            limit,
            page,
            page_size,
            cursor,
            query,
            status,
            role_id,
            task_kind,
            deliverable,
            date_from,
            date_to,
            timezone,
        )

    @app.get("/v1/research-results")
    async def research_result_index(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        query: Annotated[str, Query(max_length=200)] = "",
        status: Annotated[str | None, Query(max_length=24)] = None,
        role_id: UUID | None = None,
        task_kind: Annotated[str | None, Query(max_length=32)] = None,
        deliverable: Annotated[str | None, Query(max_length=32)] = None,
        date_from: date | None = None,
        date_to: date | None = None,
        timezone: Annotated[str, Query(max_length=64)] = "Asia/Shanghai",
    ):
        return await catalog_response(
            request,
            limit,
            page,
            page_size,
            cursor,
            query,
            status,
            role_id,
            task_kind,
            deliverable,
            date_from,
            date_to,
            timezone,
            results_only=True,
        )

    @app.get("/v1/research-results/citation-sources")
    async def research_citation_sources(
        request: Request,
        role_id: UUID | None = None,
        report_limit: Annotated[int, Query(ge=1, le=MAX_SUMMARY_REPORTS)] = MAX_SUMMARY_REPORTS,
    ):
        require_local_host(request)
        return await run_in_threadpool(
            summarize_report_citations,
            engine,
            controlled_identity(request),
            role_id=role_id,
            report_limit=report_limit,
        )

    @app.get("/v1/research-tasks/overview")
    async def research_task_overview(request: Request):
        require_local_host(request)
        return await run_in_threadpool(task_overview, engine, controlled_identity(request))

    @app.get("/v1/research-tasks/{task_id}")
    async def research_task_status(task_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        try:
            return await run_in_threadpool(get_task, engine, identity, task_id)
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Research task not found")
            raise

    @app.post("/v1/research-tasks/{task_id}/control", status_code=204)
    async def control_research_task(
        task_id: UUID,
        payload: ControlResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        operation = request_pause if payload.action == "pause" else request_cancel
        try:
            await run_in_threadpool(
                operation, engine, identity, task_id, expected_version=payload.expected_version
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_not_pausable",
                "task_not_cancellable",
                "plan_decision_required",
            }:
                return error(request, 409, exc.code.upper(), "Task control requires a fresh status")
            raise
        return Response(status_code=204)

    @app.post("/v1/research-tasks/{task_id}/close", status_code=204)
    async def close_research_task(
        task_id: UUID,
        payload: CloseResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            await run_in_threadpool(
                close_unrecoverable_task,
                engine,
                controlled_identity(request),
                task_id,
                expected_version=payload.expected_version,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {"task_version_conflict", "task_not_closable"}:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be closed from the current state"
                )
            raise
        return Response(status_code=204)

    @app.post("/v1/research-tasks/{task_id}/remove", status_code=204)
    async def remove_research_task(
        task_id: UUID,
        payload: CloseResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            await run_in_threadpool(
                remove_failed_task,
                engine,
                controlled_identity(request),
                task_id,
                expected_version=payload.expected_version,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {"task_version_conflict", "task_not_removable", "invalid_task_version"}:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be removed from the current state"
                )
            raise
        return Response(status_code=204)

    @app.post("/v1/research-tasks/{task_id}/retry", status_code=201)
    async def retry_research_task(
        task_id: UUID,
        payload: RetryFailedTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        try:
            return await run_in_threadpool(
                retry_failed_task,
                engine,
                controlled_identity(request),
                task_id,
                expected_version=payload.expected_version,
                expected_run_id=payload.expected_run_id,
                request_id=payload.request_id,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_run_conflict",
                "retry_request_conflict",
                "task_retry_not_allowed",
                "task_retry_limit",
                "interaction_answers_required",
                "interaction_questions_conflict",
            }:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be retried from the current state"
                )
            if exc.code in {"invalid_task_version", "invalid_retry_request"}:
                return error(request, 422, "INVALID_RETRY_REQUEST", "Invalid retry request")
            raise

    @app.post("/v1/research-tasks/{task_id}/resume", status_code=204)
    async def resume_research_task(
        task_id: UUID,
        payload: ResumeResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            await run_in_threadpool(
                resume_task, engine, identity, task_id, expected_version=payload.expected_version
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_not_resumable",
                "model_recovery_required",
                "plan_not_confirmed",
                "model_result_unknown",
                "resume_key_required",
            }:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be resumed through this operation"
                )
            raise
        return Response(status_code=204)

    @app.get("/v1/research-tasks/{task_id}/model-publish-recovery")
    async def model_publish_recovery(task_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        try:
            return await run_in_threadpool(get_model_publish_recovery, engine, identity, task_id)
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            raise

    @app.get("/v1/research-tasks/{task_id}/interaction")
    async def task_interaction(task_id: UUID, request: Request):
        require_local_host(request)
        return await run_in_threadpool(
            get_task_interaction, engine, controlled_identity(request), task_id
        )

    async def write_task_answers(task_id, payload, request, origin, *, submit):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            model_policy = await run_in_threadpool(
                load_effective_preparation_model_policy, engine, identity, settings
            )
        except ModelPlanError:
            model_policy = None
        try:
            return await run_in_threadpool(
                save_task_answers,
                engine,
                identity,
                task_id,
                payload,
                submit=submit,
                model_policy=model_policy,
            )
        except ResearchTaskError as exc:
            status = 404 if exc.code in {"task_not_found", "interaction_not_found"} else 409
            return error(request, status, exc.code.upper(), "Reload the current task questions")
        except ValueError:
            return error(request, 422, "INVALID_ANSWERS", "Check each answer before continuing")

    @app.put("/v1/research-tasks/{task_id}/interaction/draft")
    async def save_answers_draft(
        task_id: UUID,
        payload: SaveTaskAnswers,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        return await write_task_answers(task_id, payload, request, origin, submit=False)

    @app.post("/v1/research-tasks/{task_id}/interaction/submit")
    async def submit_answers(
        task_id: UUID,
        payload: SubmitTaskAnswers,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        return await write_task_answers(task_id, payload, request, origin, submit=True)

    @app.post("/v1/research-tasks/{task_id}/model-publish-recovery")
    async def recover_model_publish(
        task_id: UUID,
        payload: ResumeModelPublish,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            return await run_in_threadpool(
                resume_model_publish,
                engine,
                identity,
                task_id,
                payload.run_id,
                str(payload.request_id),
                expected_resume_no=payload.expected_resume_no,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "resume_key_conflict",
                "resume_generation_conflict",
                "model_publish_not_eligible",
                "task_cancelled",
                "task_paused",
            }:
                return error(request, 409, exc.code.upper(), "Recovery requires a fresh status")
            raise

    @app.get("/v1/research-tasks/{task_id}/activity")
    async def research_task_activity(
        task_id: UUID,
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        before: Annotated[int | None, Query(ge=1, le=MAX_SEQUENCE)] = None,
    ):
        require_local_host(request)
        identity = controlled_identity(request)
        try:
            return await run_in_threadpool(
                list_task_activity, engine, identity, task_id, limit=limit, before=before
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Research task not found")
            if exc.code == "invalid_activity_query":
                return error(request, 422, "INVALID_ACTIVITY_QUERY", "Invalid activity query")
            raise

    @app.get("/v1/research-tasks/{task_id}/report")
    async def research_task_report(task_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        try:

            def read_report():
                report = load_task_report(engine, identity, task_id)
                expressions = load_interview_expressions(engine, identity, report)
                return {**report, "interview_expressions": expressions} if expressions else report

            return await run_in_threadpool(read_report)
        except ReportError as exc:
            if exc.code == "report_not_found":
                return error(request, 404, "REPORT_NOT_FOUND", "Research report not found")
            raise

    if settings.diagnostic_api_enabled:
        app.include_router(
            create_diagnostic_router(
                engine,
                controlled_identity,
                require_local_host,
                require_local_write_origin,
            )
        )

    @app.get("/v1/research-tasks/{task_id}/citations/{chunk_id}/source")
    async def research_citation_source(task_id: UUID, chunk_id: UUID, request: Request):
        require_local_host(request)
        identity = controlled_identity(request)
        try:
            source = await run_in_threadpool(
                read_citation_source,
                engine,
                identity,
                SnapshotObjects(storage_client(settings), settings.s3_bucket),
                task_id,
                chunk_id,
            )
            return Response(
                source.text,
                media_type="text/plain",
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        except (ReportError, SourceError, PermissionError, ValueError):
            return error(
                request,
                404,
                "CITATION_SOURCE_NOT_FOUND",
                "Citation source unavailable",
            )

    return app
