"""Real PostgreSQL/cr_app. All documents/objects are SYNTHETIC; model tests labelled."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
from cr_core.models import Chunk, ChunkEmbedding, EmbeddingModel, Source, SourceVersion
from cr_core.sources.embedding import LocalEmbedding, model_config_id
from cr_core.sources.hybrid import search_hybrid
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import read_evidence, search_keywords
from cr_core.sources.search_cli import main as search_main
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import delete, event, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_source_embedding import SyntheticEmbedding
from test_source_publication import SyntheticS3
from test_source_publication import artifact as artifact
from test_source_retrieval import legacy, reference

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    """Admin provisions only a fresh SYNTHETIC actor/space; runtime remains cr_app."""
    saved = db.a
    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic hybrid fixture')"),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    try:
        yield
    finally:
        db.a = saved


class SyntheticVectorFixture(SyntheticEmbedding):
    """A known geometric fixture for rank mechanics, NOT semantic model evidence."""

    # Deliberately not the historical 4096: the schema must accept any registered dimension.
    dimension = 1024

    def __init__(self, engine):
        self.engine = engine
        self.calls = 0

    @property
    def config(self):
        return {**super().config, "dimension": self.dimension}

    def embed(self, text):
        assert self.engine.pool.checkedout() == 0, "inference inside DB transaction"
        self.calls += 1
        first = "alpha" in text or "first" in text
        return (float(first), float(not first)) + (0.0,) * (self.dimension - 2)


@pytest.fixture
def store(db):
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


@pytest.fixture
def backend(db):
    return SyntheticVectorFixture(db.app)


def test_hybrid_roundtrip_duplicate_and_rrf(
    db, artifact, store, backend, record_testsuite_property
):
    record_testsuite_property("hybrid_test_database", db.database)
    record_testsuite_property("hybrid_objects", "SYNTHETIC S3 + documents; real PostgreSQL/cr_app")
    a = publish_bundle(
        artifact("alpha synthetic first", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    publish_bundle(
        artifact("beta synthetic second", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    hits = search_hybrid(db.app, db.a.context, "alpha", backend, top_k=2)
    assert hits[0].source_version_id == a.source_version_id
    assert hits[0].keyword_rank == hits[0].vector_rank == 1
    assert hits[0].rrf_score == pytest.approx(2 / 61)
    assert hits[1].keyword_rank is None and hits[1].vector_rank == 2
    assert hits[1].rrf_score == pytest.approx(1 / 62)
    assert hits == search_hybrid(db.app, db.a.context, "alpha", backend, top_k=2)
    restricted = search_hybrid(
        db.app,
        db.a.context,
        "alpha",
        backend,
        top_k=10,
        source_version_ids=(a.source_version_id,),
    )
    assert restricted and all(hit.source_version_id == a.source_version_id for hit in restricted)
    assert read_evidence(db.app, db.a.context, store, hits[0]) == "alpha synthetic first"
    assert (
        search_keywords(db.app, db.a.context, "alpha")[0].source_version_id == a.source_version_id
    )
    with workspace_session(db.app, db.a.context) as session:
        version = session.get(SourceVersion, a.source_version_id)
        assert version.embedding_model_id == model_config_id(backend.config)
        row = session.scalars(
            select(ChunkEmbedding).where(ChunkEmbedding.source_version_id == version.id)
        ).one()
        assert row.windows_json and len(row.vector) == backend.dimension
        assert np.linalg.norm(row.vector) == pytest.approx(1)


def test_all_candidate_filters_before_limit(db, artifact, store, backend):
    path = uuid4().hex + ".md"
    old = publish_bundle(
        artifact("alpha beta first", path=path, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    ref = reference(db, old)
    current = publish_bundle(
        artifact("alpha", path=path, commit="b" * 40, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    fixed_old = search_hybrid(
        db.app,
        db.a.context,
        "alpha beta",
        backend,
        top_k=5,
        source_version_ids=(old.source_version_id,),
    )
    assert fixed_old and all(hit.source_version_id == old.source_version_id for hit in fixed_old)
    publish_bundle(
        artifact("alpha beta first", max_chars=100)[0],
        db.app,
        db.b.context,
        store,
        embedding=backend,
    )
    for status in ("disabled", "deleted", "pending", "inactive", "tombstone"):
        result = publish_bundle(
            artifact("alpha beta first", max_chars=100)[0],
            db.app,
            db.a.context,
            store,
            embedding=backend,
        )
        with workspace_session(db.app, db.a.context) as session:
            source = session.get(Source, result.source_id)
            if status in {"inactive", "tombstone"}:
                source.active_version_id = None
                session.flush()
                if status == "tombstone":
                    session.get(SourceVersion, result.source_version_id).index_status = "deleted"
            else:
                source.status = status
    hits = search_hybrid(db.app, db.a.context, "alpha beta", backend, top_k=1)
    assert len(hits) == 1 and hits[0].source_version_id == current.source_version_id
    assert hits[0].keyword_rank == hits[0].vector_rank == 1
    assert read_evidence(db.app, db.a.context, store, ref) == "alpha beta first"


def test_legacy_keyword_and_hybrid_versions_keep_history(db, artifact, store, backend):
    run, snapshot, bundle = artifact("historyvector alpha", max_chars=100)
    old = legacy(db, store, snapshot, bundle)
    old_ref = reference(db, old)
    keyword = publish_bundle(run, db.app, db.a.context, store)
    keyword_ref = reference(db, keyword)
    hybrid = publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    assert len({r.source_version_id for r in (old, keyword, hybrid)}) == 3
    before = len(store.client.puts)
    calls = backend.calls
    again = publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    assert again.reused and again.source_version_id == hybrid.source_version_id
    assert len(store.client.puts) == before and backend.calls == calls
    assert (
        search_hybrid(db.app, db.a.context, "historyvector", backend)[0].source_version_id
        == hybrid.source_version_id
    )
    assert read_evidence(db.app, db.a.context, store, old_ref) == snapshot.verify()
    assert read_evidence(db.app, db.a.context, store, keyword_ref) == snapshot.verify()


def test_rls_seals_dimensions_and_binding(db, artifact, store, backend):
    result = publish_bundle(
        artifact("constraints alpha", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    ref = reference(db, result)
    mid = model_config_id(backend.config)
    with workspace_session(db.app, db.b.context) as session:
        assert session.get(EmbeddingModel, (db.a.w, mid)) is None
        assert session.get(ChunkEmbedding, (db.a.w, ref.chunk_id, mid)) is None
    with db.app.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM chunk_embeddings")) == 0
    for statement in (
        update(ChunkEmbedding)
        .where(ChunkEmbedding.chunk_id == ref.chunk_id)
        .values(windows_json=[]),
        delete(ChunkEmbedding).where(ChunkEmbedding.chunk_id == ref.chunk_id),
        update(EmbeddingModel).where(EmbeddingModel.id == mid).values(dimension=1),
        update(SourceVersion)
        .where(SourceVersion.id == result.source_version_id)
        .values(embedding_model_id=None),
    ):
        with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
            session.execute(statement)
    with pytest.raises(DBAPIError), workspace_session(db.app, db.b.context) as session:
        session.execute(
            insert(EmbeddingModel).values(
                workspace_id=db.a.w, id=mid, dimension=backend.dimension, config_json=backend.config
            )
        )
    with pytest.raises(PermissionError):
        search_hybrid(db.app, WorkspaceContext(db.b.w, db.a.u), "alpha", backend)


def test_incomplete_index_cannot_be_published(db, artifact, store, backend):
    result = publish_bundle(
        artifact("completeness alpha", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    mid = model_config_id(backend.config)
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        v = SourceVersion(
            workspace_id=db.a.w,
            source_id=result.source_id,
            content_hash="c" * 64,
            object_key="synthetic/incomplete",
            parser_version="synthetic",
            index_config_version="markdown-hybrid-v1:synthetic",
            embedding_model_id=mid,
            index_status="indexing",
        )
        session.add(v)
        session.flush()
        session.add(
            Chunk(
                workspace_id=db.a.w,
                source_version_id=v.id,
                ordinal=0,
                text="synthetic",
                content_hash="d" * 64,
                locator_json={"synthetic": True},
            )
        )
        session.flush()
        v.index_status = "ready"


@pytest.mark.parametrize("mismatch", ["workspace", "model", "version", "dimension", "zero", "nan"])
def test_database_rejects_vector_binding_mismatches(db, artifact, store, backend, mismatch):
    published = publish_bundle(
        artifact("binding alpha", max_chars=100)[0], db.app, db.a.context, store, embedding=backend
    )
    mid = model_config_id(backend.config)
    with workspace_session(db.app, db.a.context) as session:
        versions = []
        for _ in range(2):
            v = SourceVersion(
                workspace_id=db.a.w,
                source_id=published.source_id,
                content_hash=uuid4().hex * 2,
                object_key="synthetic/unpublished",
                parser_version="synthetic",
                index_config_version="markdown-hybrid-v1:" + uuid4().hex,
                embedding_model_id=mid,
                index_status="indexing",
            )
            session.add(v)
            session.flush()
            versions.append(v.id)
        chunk = Chunk(
            workspace_id=db.a.w,
            source_version_id=versions[0],
            ordinal=0,
            text="synthetic",
            content_hash="d" * 64,
            locator_json={"synthetic": True},
        )
        session.add(chunk)
        session.flush()
        cid = chunk.id
    zeros = backend.dimension - 1
    vector = "[1," + ",".join(["0"] * zeros) + "]"
    if mismatch == "dimension":
        vector = "[1,0]"
    elif mismatch == "zero":
        vector = "[" + ",".join(["0"] * backend.dimension) + "]"
    elif mismatch == "nan":
        vector = "[NaN," + ",".join(["0"] * zeros) + "]"
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "INSERT INTO chunk_embeddings(workspace_id,chunk_id,source_version_id,model_id,vector,windows_json) "
                "VALUES(:w,:c,:v,:m,CAST(:vector AS vector),CAST(:windows AS jsonb))"
            ),
            {
                "w": db.b.w if mismatch == "workspace" else db.a.w,
                "c": cid,
                "v": versions[1] if mismatch == "version" else versions[0],
                "m": "embedding-v1:" + "e" * 64 if mismatch == "model" else mid,
                "vector": vector,
                "windows": json.dumps([{"synthetic": True}]),
            },
        )


def test_vector_rls_catalog_and_minimum_grants(db):
    with db.app.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('embedding_models','chunk_embeddings')"
            )
        ).all()
        assert len(rows) == 2 and all(r[1] and r[2] for r in rows)
        assert conn.execute(
            text(
                "SELECT has_table_privilege(current_user,'embedding_models','UPDATE'), "
                "has_table_privilege(current_user,'embedding_models','DELETE'), "
                "has_table_privilege(current_user,'chunk_embeddings','UPDATE')"
            )
        ).one() == (False, False, False)


@pytest.mark.parametrize("fault", ["inference", "dimension", "nan", "activation", "vectors"])
def test_failures_keep_old_active_and_rollback(db, artifact, store, backend, monkeypatch, fault):
    path = uuid4().hex + ".md"
    old = publish_bundle(
        artifact("rollback alpha", path=path, max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    ref = reference(db, old)
    run = artifact("new rollback beta", path=path, commit="b" * 40, max_chars=100)[0]

    def fail_inference(*args):
        raise SourceError("synthetic_inference_failed")

    def fail_sql(conn, cursor, statement, parameters, context, executemany):
        if (fault == "activation" and statement.startswith("UPDATE sources SET")) or (
            fault == "vectors" and statement.startswith("INSERT INTO chunk_embeddings")
        ):
            raise RuntimeError("synthetic publication failure")

    if fault == "inference":
        monkeypatch.setattr(backend, "embed", fail_inference)
    if fault in {"dimension", "nan"}:
        monkeypatch.setattr(
            backend,
            "embed",
            lambda _: (
                [1.0] * (backend.dimension - 1)
                if fault == "dimension"
                else [float("nan")] * backend.dimension
            ),
        )
    event.listen(db.app, "before_cursor_execute", fail_sql)
    try:
        with pytest.raises(SourceError):
            publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    finally:
        event.remove(db.app, "before_cursor_execute", fail_sql)
    assert read_evidence(db.app, db.a.context, store, ref) == "rollback alpha"
    with workspace_session(db.app, db.a.context) as session:
        source = session.get(Source, old.source_id)
        assert source.active_version_id == old.source_version_id
        versions = session.scalars(
            select(SourceVersion).where(SourceVersion.source_id == source.id)
        ).all()
        assert len(versions) == 1
    assert len(store.client.data) == (6 if fault in {"activation", "vectors"} else 3)


def test_configuration_mismatch_and_vector_query_failure_are_explicit(db, artifact, store, backend):
    publish_bundle(
        artifact("mismatch alpha", max_chars=100)[0], db.app, db.a.context, store, embedding=backend
    )

    class Other(SyntheticVectorFixture):
        @property
        def config(self):
            return {**super().config, "test_double": "different-model"}

    with pytest.raises(SourceError, match="embedding_configuration_unavailable"):
        search_hybrid(db.app, db.a.context, "alpha", Other(db.app))

    def fail(conn, cursor, statement, parameters, context, executemany):
        if "WITH eligible" in statement:
            conn.exec_driver_sql("SELECT 1/0")

    event.listen(db.app, "before_cursor_execute", fail)
    try:
        with pytest.raises(SourceError, match="hybrid_vector_query_failed"):
            search_hybrid(db.app, db.a.context, "alpha", backend)
    finally:
        event.remove(db.app, "before_cursor_execute", fail)


@pytest.mark.local_model
def test_real_local_semantic_recall_and_cli(
    db, artifact, store, monkeypatch, tmp_path, capsys, record_testsuite_property
):
    root = os.environ.get("local_embedding_dir")
    if not root:
        pytest.skip("UNVERIFIED real local model; no automatic download")
    backend = LocalEmbedding(Path(root))
    # Explicit synthetic sentences, small semantic mechanism regression only.
    target = publish_bundle(
        artifact("小猫在窗边睡觉。", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    publish_bundle(
        artifact("PostgreSQL 数据库事务提交和回滚。", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
        embedding=backend,
    )
    query = "A kitten is sleeping by the window."
    assert not search_keywords(db.app, db.a.context, query)
    hits = search_hybrid(db.app, db.a.context, query, backend, top_k=1)
    assert hits[0].source_version_id == target.source_version_id and hits[0].keyword_rank is None
    assert read_evidence(db.app, db.a.context, store, hits[0]) == "小猫在窗边睡觉。"
    from cr_core.config import Settings

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://synthetic",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("import_workspace_id", str(db.a.w))
    monkeypatch.setenv("import_actor_id", str(db.a.u))
    monkeypatch.setattr("cr_core.sources.search_cli.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.sources.search_cli.storage_client", lambda _: store.client)
    assert search_main(["hybrid", query, "--model-dir", root, "--top-k", "1"]) == 0
    hit = json.loads(capsys.readouterr().out)["hits"][0]
    path = tmp_path / "synthetic-reference.json"
    path.write_text(json.dumps(hit), encoding="utf-8")
    assert search_main(["evidence", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["verified"]
    assert search_main(["hybrid", query, "--model-dir", str(tmp_path / "missing")]) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "embedding_model_missing"
    record_testsuite_property("hybrid_real_model", model_config_id(backend.config))
    record_testsuite_property(
        "hybrid_semantic_fixture",
        "SYNTHETIC Chinese kitten sentence / English query; NOT quality evaluation",
    )


@pytest.mark.parametrize("provider", ["openai", "jina"])
def test_remote_dimension_is_bound_across_import_duplicate_and_fresh_query(
    db, artifact, store, monkeypatch, provider
):
    from cr_core.sources.embedding import RemoteEmbedding
    from test_remote_embedding import KEY, capture

    calls = capture(monkeypatch, 256)
    run, _, _ = artifact("alpha vector passage", max_chars=100)
    backend = RemoteEmbedding(provider, KEY)
    published = publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    assert backend.dimension == 256
    count = len(calls)
    duplicate = publish_bundle(
        run, db.app, db.a.context, store, embedding=RemoteEmbedding(provider, KEY)
    )
    assert duplicate.source_version_id == published.source_version_id and len(calls) == count
    fresh = RemoteEmbedding(provider, KEY)
    hits = search_hybrid(db.app, db.a.context, "alpha", fresh)
    assert fresh.dimension == 256 and hits[0].source_version_id == published.source_version_id
    assert len(calls) == count + 1
    with pytest.raises(SourceError, match="embedding_configuration_unavailable"):
        search_hybrid(db.app, db.a.context, "alpha", RemoteEmbedding(provider, KEY, dimension=128))
    assert len(calls) == count + 1


def test_multiple_registered_dimensions_require_an_explicit_selection(db, monkeypatch):
    from cr_core.sources.embedding import RemoteEmbedding
    from cr_core.sources.vector_index import register_model
    from test_remote_embedding import KEY, capture

    with workspace_session(db.app, db.a.context) as session:
        for dimension in (256, 512):
            register_model(
                session, db.a.w, RemoteEmbedding("openai", KEY, dimension=dimension).config
            )
    calls = capture(monkeypatch, 512)
    with pytest.raises(SourceError, match="embedding_configuration_mismatch"):
        search_hybrid(db.app, db.a.context, "alpha", RemoteEmbedding("openai", KEY))
    assert not calls
    assert not search_hybrid(
        db.app, db.a.context, "alpha", RemoteEmbedding("openai", KEY, dimension=512)
    )
    assert len(calls) == 1
