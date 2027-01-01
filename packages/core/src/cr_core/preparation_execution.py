"""Atomic conversion of saved interview choices to an explicitly confirmed task."""

import re
from urllib.parse import quote, urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from cr_core.learning_catalog import LEARNING_DOCUMENTS
from cr_core.learning_discovery import TOPICS
from cr_core.memory.service import MemoryError, select_fact_copies
from cr_core.preparation import _profile_entries, _requirements, compare_role_to_profile
from cr_core.preparation_model_policy import PREPARATION_ADAPTER_ARTIFACTS
from cr_core.preparation_plans import (
    PreparationPlanError,
    _digest,
    _view,
    preparation_memory_references,
    require_current_decisions,
)
from cr_core.requirement_decisions import decision_overlay
from cr_core.research.model_planning import ConsentConfig, ModelPlanSnapshot, ModelQuota
from cr_core.research.model_plans import _create_model_plan_in_session
from cr_core.research.model_plans import _row as model_plan_row
from cr_core.research.model_plans import _view_with_coverage as model_plan_view
from cr_core.research.planning import (
    PlanBudget,
    PlanRevision,
    PlanSnapshot,
    PreparationBinding,
    ProfileInput,
    generate_plan,
)
from cr_core.research.plans import _create_plan_in_session, _row
from cr_core.research.plans import _view as plan_view
from cr_core.sources.acquire import normalize_public_markdown_urls, parse_github_raw_url
from cr_core.sources.keywords import tokenize
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session


class ConvertPreparationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    use_model: bool = True


class PreparationSourceMissing(PreparationPlanError):
    def __init__(self, topic: str | None):
        super().__init__("no_relevant_published_source")
        self.topic = topic


def _select_sources(session, identity, role, *, allow_fallback=False, use_saved_sources=True):
    # Role terms admit candidates; unrelated profile interests cannot supply sources.
    from cr_core.research.model_preparation import text_supports_requirement

    requirements = [item["text"] for item in _requirements(role["description"])]
    terms = [
        term
        for term in tokenize(role["title"] + "\n" + role["description"])
        if len(term) >= 3 or len(term) >= 2 and not term.isascii()
    ][:64]
    if not terms:
        raise PreparationPlanError("no_relevant_published_source")
    topic_patterns = [
        re.compile(r"(?<![A-Za-z0-9_])" + re.escape(topic) + r"(?![A-Za-z0-9_])", re.I)
        for topic in TOPICS
    ]
    # A named technology in the title anchors retrieval. Use the description
    # when the title is generic, and keep lexical matching for unlisted topics.
    anchors = [p for p in topic_patterns if p.search(role["title"])] or [
        p for p in topic_patterns if p.search(role["description"])
    ]
    # A reviewed document may answer a requirement without appearing in the
    # title. Keep every topic named anywhere in the role as a replacement
    # candidate, ordered by where it was named.
    candidate_patterns = [
        *[p for p in topic_patterns if p.search(role["title"])],
        *[
            p
            for p in topic_patterns
            if not p.search(role["title"]) and p.search(role["description"])
        ],
    ]
    reviewed = [
        document
        for document in LEARNING_DOCUMENTS
        if any(pattern.fullmatch(document.topic) for pattern in candidate_patterns)
    ]
    reviewed_urls = {document.url for document in reviewed}
    expression = " | ".join("'" + term + "'" for term in terms)
    rows = session.execute(
        text("""
        WITH pinned AS (
            SELECT DISTINCT source_id,source_version_id
            FROM saved_resources
            WHERE workspace_id=:w AND owner_id=:actor AND removed_at IS NULL
              AND source_version_id IS NOT NULL
        )
        SELECT s.canonical_uri,v.id,v.commit_sha,c.text,pinned.source_version_id IS NOT NULL AS saved,
            ts_rank_cd(c.tsvector,to_tsquery('simple',:query),0) AS rank
        FROM sources s JOIN source_versions v
          ON v.workspace_id=s.workspace_id AND v.source_id=s.id
        LEFT JOIN pinned ON pinned.source_id=s.id AND pinned.source_version_id=v.id
        JOIN chunks c ON c.workspace_id=v.workspace_id AND c.source_version_id=v.id
        WHERE s.workspace_id=:w AND s.status='active' AND s.kind='repository'
          AND s.access_scope='workspace' AND v.index_status='ready'
          AND (:use_saved_sources OR NOT EXISTS (
              SELECT 1 FROM pinned excluded WHERE excluded.source_id=s.id
          ))
          AND (v.id=s.active_version_id OR pinned.source_version_id IS NOT NULL)
          AND v.published_at IS NOT NULL AND v.storage_format='sha256-v1'
          AND (v.index_config_version LIKE 'markdown-keyword-v1:%'
               OR v.index_config_version LIKE 'markdown-hybrid-v1:%')
          AND char_length(c.text)<=16000
          AND c.tsvector @@ to_tsquery('simple',:query)
        ORDER BY saved DESC,rank DESC,s.id,v.id,c.ordinal,c.id LIMIT 400
        """),
        {
            "w": identity.workspace_id,
            "actor": identity.actor_id,
            "query": expression,
            "use_saved_sources": use_saved_sources,
        },
    ).mappings()
    documents: dict[tuple[str, UUID], dict] = {}
    published_urls: set[str] = set()
    for row in rows:
        uri = row["canonical_uri"] or ""
        repository, separator, path = uri.partition("#")
        if not separator or not repository.startswith("https://github.com/"):
            continue
        url = (
            "https://raw.githubusercontent.com/"
            + urlsplit(repository).path.lstrip("/")
            + "/"
            + (row["commit_sha"] or "")
            + "/"
            + path
        )
        try:
            url = normalize_public_markdown_urls([url])[0]
            source = parse_github_raw_url(url)
        except SourceError:
            continue
        published_urls.add(url)
        if source.repository_uri + "#" + quote(source.path, safe="/-._~") != uri:
            continue
        if (
            anchors
            and url not in reviewed_urls
            and not any(pattern.search(row["text"]) for pattern in anchors)
        ):
            continue
        matched_terms = set(terms).intersection(tokenize(row["text"]))
        # A reviewed document can serve a role whose only shared word is its technology.
        reviewed_topic_match = any(
            url == document.url and document.topic.lower() in matched_terms for document in reviewed
        )
        if len(matched_terms) < 2 and not reviewed_topic_match and url not in reviewed_urls:
            continue
        key = (uri, row["id"])
        document = documents.get(key)
        if document is None:
            document = {
                "uri": uri,
                "url": url,
                "version": row["id"],
                "saved": bool(row["saved"]),
                "rank": float(row["rank"] or 0.0),
                "overlap": len(matched_terms),
                "texts": [],
            }
            documents[key] = document
        else:
            document["saved"] = document["saved"] or bool(row["saved"])
            document["rank"] = max(document["rank"], float(row["rank"] or 0.0))
            document["overlap"] = max(document["overlap"], len(matched_terms))
        document["texts"].append(row["text"])
    if not documents:
        raise PreparationSourceMissing(reviewed[0].topic if reviewed else None)

    best_by_uri: dict[str, dict] = {}
    for document in documents.values():
        document["covered"] = {
            index
            for index, requirement in enumerate(requirements)
            if any(text_supports_requirement(text, requirement) for text in document["texts"])
        }
        current = best_by_uri.get(document["uri"])
        if current is None or (
            document["saved"],
            len(document["covered"]),
            document["overlap"],
            document["rank"],
        ) > (
            current["saved"],
            len(current["covered"]),
            current["overlap"],
            current["rank"],
        ):
            best_by_uri[document["uri"]] = document

    pool = list(best_by_uri.values())
    covering = [document for document in pool if document["covered"]]
    if covering:
        # Prefer the documents that actually support a requirement; stop when the
        # remaining documents add nothing instead of padding the list to three.
        ranked: list[dict] = []
        covered_lines: set[int] = set()
        remaining = covering
        while remaining and len(ranked) < 3:
            best = max(
                remaining,
                key=lambda item: (
                    len(item["covered"] - covered_lines),
                    item["saved"],
                    len(item["covered"]),
                    item["overlap"],
                    item["rank"],
                    item["url"],
                ),
            )
            if ranked and not (best["covered"] - covered_lines):
                break
            ranked.append(best)
            covered_lines |= best["covered"]
            remaining = [item for item in remaining if item is not best]
    else:
        # The zero-citation case is exactly where another reviewed document may
        # answer the requirements. Ask the caller to publish the anchored topic,
        # then come back with one retry. If it was already published, keep the
        # lexical fallback so the honest zero-citation report is still produced.
        pending = [document for document in reviewed if document.url not in published_urls]
        if requirements and pending and not allow_fallback:
            raise PreparationSourceMissing(pending[0].topic)
        # Nothing covers the requirements yet: keep the previous lexical choice so
        # the honest zero-citation report can still be produced.
        ranked = sorted(
            pool,
            key=lambda item: (
                not item["saved"],
                -item["overlap"],
                -item["rank"],
                item["url"],
            ),
        )[:3]
    return [item["url"] for item in ranked], [item["version"] for item in ranked]


def _profile_facts(content, role_text="", *, capacity=12):
    facts = []
    for entry in _profile_entries(content):
        # Split losslessly into the existing bounded executor contract. Never silently truncate.
        value = entry["text"]
        for start in range(0, len(value), 500):
            if value[start : start + 500].strip():
                facts.append(
                    {"statement": value[start : start + 500], "evidence_status": "self_reported"}
                )
    if not facts:
        raise PreparationPlanError("preparation_background_unsupported")
    total = len(facts)
    if total <= capacity:
        return facts, total
    # Full profile-to-role comparison is already frozen in the preparation draft.
    # Only the executor's bounded question input is selected here, never the saved profile.
    terms = [
        {term for term in tokenize(line) if len(term) >= 2}
        for line in role_text.splitlines()
        if line.strip()
    ]
    indexed = []
    for index, fact in enumerate(facts):
        found = {term for term in tokenize(fact["statement"]) if len(term) >= 2}
        overlaps = [len(found.intersection(requirement)) for requirement in terms]
        indexed.append(
            (index, fact, {i for i, score in enumerate(overlaps) if score}, sum(overlaps))
        )
    selected, covered = [], set()
    while indexed and len(selected) < capacity:
        best = max(indexed, key=lambda item: (len(item[2] - covered), item[3], -item[0]))
        indexed.remove(best)
        selected.append(best[1])
        covered.update(best[2])
    return selected, total


def convert_preparation_plan(
    engine,
    identity: WorkspaceContext,
    plan_id: UUID,
    digest: str,
    *,
    model_account_id: UUID | None = None,
    model_config: ConsentConfig | None = None,
    model_quota: ModelQuota | None = None,
    memory_enabled: bool = True,
    allow_source_fallback: bool = False,
):
    model_requested = any(
        value is not None for value in (model_account_id, model_config, model_quota)
    )
    if model_requested and (
        not isinstance(model_account_id, UUID)
        or not isinstance(model_config, ConsentConfig)
        or model_config.adapter_version not in PREPARATION_ADAPTER_ARTIFACTS
        or not isinstance(model_quota, ModelQuota)
    ):
        raise PreparationPlanError("preparation_model_config_invalid")
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        row = (
            session.execute(
                text("""
            SELECT * FROM interview_preparation_plans
            WHERE workspace_id=:w AND owner_id=:a AND id=:p
            """),
                {"w": identity.workspace_id, "a": identity.actor_id, "p": plan_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise PreparationPlanError("preparation_plan_not_found")
        draft = _view(row, dict(row["snapshot_json"]))
        if draft["digest"] != digest:
            raise PreparationPlanError("preparation_context_stale")
        task_id = uuid5(
            NAMESPACE_URL, f"cr:preparation:{identity.workspace_id}:{identity.actor_id}:{plan_id}"
        )
        exists = session.scalar(
            text("""SELECT r.input_snapshot->>'schema_version'
                FROM research_tasks t JOIN research_runs r
                ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:w AND t.id=:t"""),
            {"w": identity.workspace_id, "t": task_id},
        )
        if exists:
            is_model = exists == "profile-plan-v2"
            read_row = model_plan_row if is_model else _row
            current = read_row(session, identity, task_id, lock=True)
            snapshot = (
                ModelPlanSnapshot.model_validate(current["input_snapshot"])
                if is_model
                else PlanSnapshot.model_validate(current["input_snapshot"])
            )
            if (
                (is_model and not model_requested)
                or snapshot.preparation is None
                or snapshot.preparation.draft_id != plan_id
                or snapshot.preparation.draft_digest != digest
            ):
                raise PreparationPlanError("preparation_plan_conflict")
            replayed = {**current, "task_id": task_id}
            if is_model:
                return model_plan_view(session, identity, replayed, snapshot)
            return plan_view(replayed, snapshot)

        params = {"w": identity.workspace_id, "a": identity.actor_id, "role": row["role_id"]}
        role = (
            session.execute(
                text("""SELECT revision,content_sha256,archived FROM role_versions
            WHERE workspace_id=:w AND owner_id=:a AND role_id=:role
            ORDER BY revision DESC LIMIT 1"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        profile = (
            session.execute(
                text("""SELECT id,revision,content_json,content_sha256 FROM profile_versions
            WHERE workspace_id=:w AND owner_id=:a ORDER BY revision DESC LIMIT 1"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if (
            role is None
            or role["archived"]
            or profile is None
            or role["revision"] != row["role_revision"]
            or role["content_sha256"] != row["role_sha256"]
            or profile["id"] != row["profile_version_id"]
            or profile["content_sha256"] != row["profile_sha256"]
        ):
            raise PreparationPlanError("preparation_context_stale")
        if _digest(profile["content_json"]) != row["profile_sha256"]:
            raise PreparationPlanError("preparation_snapshot_corrupt")
        saved = draft["snapshot"]
        privacy = saved.get("privacy", {})
        use_personal_background = privacy.get("use_personal_background", True) is not False
        use_saved_sources = privacy.get("use_saved_sources", True) is not False
        comparison = compare_role_to_profile(
            {
                "content": profile["content_json"],
                "revision": profile["revision"],
                "content_sha256": profile["content_sha256"],
            },
            {
                "id": row["role_id"],
                "description": saved["role"]["description"],
                "revision": role["revision"],
                "content_sha256": role["content_sha256"],
            },
            include_details=True,
        )
        require_current_decisions(
            saved.get("decisions_sha256"), decision_overlay(session, identity, comparison)
        )
        memory = []
        references = preparation_memory_references(saved)
        if references and use_personal_background:
            if not memory_enabled:
                raise MemoryError("memory_reuse_disabled")
            memory = select_fact_copies(session, identity, references, lock=True)
            if [
                {**reference.model_dump(mode="json"), **copy}
                for reference, copy in zip(references, memory, strict=True)
            ] != saved["memory_selection"]:
                raise MemoryError("memory_selection_stale")
        urls, versions = _select_sources(
            session,
            identity,
            saved["role"],
            allow_fallback=allow_source_fallback,
            use_saved_sources=use_saved_sources,
        )
        if not versions:
            raise PreparationPlanError("no_relevant_published_source")
        supplements = [
            {
                "statement": f"岗位要求第 {answer['line']} 项的经历补充：{answer['answer']}",
                "excerpt": (
                    f"{question['prompt']}\n岗位要求第 {answer['line']} 项的经历补充："
                    f"{answer['answer']}"
                ),
                "evidence_status": "self_reported",
            }
            for answer, question in zip(
                saved.get("followup_answers", []), saved.get("followup_questions", []), strict=True
            )
        ]
        try:
            if use_personal_background:
                facts, total_fragments = _profile_facts(
                    profile["content_json"],
                    saved["role"]["description"],
                    capacity=12 - len(memory) - len(supplements),
                )
            elif supplements:
                facts, total_fragments = [], 0
            else:
                # The execution contract requires an evidence assessment even
                # when the user chose to provide no personal evidence.
                facts = [
                    {"statement": "本次未使用已保存的个人背景。", "evidence_status": "insufficient"}
                ]
                total_fragments = 1
            goal = f"围绕 {saved['role']['title']} 整理本次面试准备内容"
            if saved.get("focus"):
                goal += f"；本次重点：{saved['focus']}"
            if saved.get("interview_date"):
                goal += f"；面试日期：{saved['interview_date']}"
            request = ProfileInput(
                goal=goal,
                profile=[*supplements, *facts, *memory],
                job={"title": saved["role"]["title"], "text": saved["role"]["description"]},
                source_urls=urls,
                budget=PlanBudget(timeout_seconds=row["time_budget_seconds"]),
            )
            snapshot = PlanSnapshot(
                request=request,
                plan=PlanRevision(
                    revision=1, status="pending_confirmation", content=generate_plan(request)
                ),
                preparation=PreparationBinding(
                    draft_id=plan_id,
                    draft_digest=digest,
                    role_id=row["role_id"],
                    role_revision=row["role_revision"],
                    profile_version_id=row["profile_version_id"],
                    profile_revision=row["profile_revision"],
                    deliverables=row["deliverables_json"],
                    time_budget_seconds=row["time_budget_seconds"],
                    source_version_ids=versions,
                    background_fragments_total=total_fragments + len(memory) + len(supplements),
                ),
            )
        except ValueError as exc:
            raise PreparationPlanError("preparation_background_unsupported") from exc
        if model_requested:
            return _create_model_plan_in_session(
                session,
                identity,
                task_id,
                snapshot.request,
                model_account_id,
                model_config,
                model_quota,
                preparation=snapshot.preparation,
            )
        return _create_plan_in_session(session, identity, task_id, snapshot)
