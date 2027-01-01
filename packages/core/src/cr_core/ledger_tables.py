"""Mapped durable model ledger schema and R1b operation configuration."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID


def ledger_tables(metadata):
    def col(name, kind=Text, *, nullable=False, default=None, pk=False):
        return Column(name, kind, nullable=nullable, server_default=default, primary_key=pk)

    def fk(local, target, remote, **kw):
        return ForeignKeyConstraint(local, [f"{target}.{key}" for key in remote], **kw)

    def check(sql, name):
        return CheckConstraint(sql, name=name)

    def common(name, *items):
        return Table(
            name,
            metadata,
            col("workspace_id", UUID, pk=True),
            *items,
            fk(["workspace_id"], "workspaces", ["id"]),
        )

    def digest(name):
        return col(name, String(64))

    def caps():
        return [
            col(key, BigInteger)
            for key in (
                "request_limit",
                "input_token_limit",
                "output_token_limit",
                "cost_limit_micro",
            )
        ]

    def counters():
        return [
            col(key, BigInteger, default="0")
            for key in (
                "requests_committed",
                "input_tokens_committed",
                "output_tokens_committed",
                "held_cost_micro",
                "settled_cost_micro",
            )
        ]

    def budget_checks(prefix):
        return [
            check(
                " AND ".join(
                    f"{key}>=0"
                    for key in (
                        "request_limit",
                        "input_token_limit",
                        "output_token_limit",
                        "cost_limit_micro",
                        "requests_committed",
                        "input_tokens_committed",
                        "output_tokens_committed",
                        "held_cost_micro",
                        "settled_cost_micro",
                    )
                ),
                f"ck_{prefix}_nonnegative",
            ),
            check(
                "requests_committed<=request_limit AND input_tokens_committed<=input_token_limit "
                "AND output_tokens_committed<=output_token_limit AND "
                "(breached OR held_cost_micro::numeric+settled_cost_micro<=cost_limit_micro) "
                "AND (NOT breached OR blocked) AND version>0",
                f"ck_{prefix}_limits",
            ),
        ]

    def version():
        return col("version", BigInteger, default="1")

    def created():
        return col("created_at", DateTime(timezone=True), default=func.now())

    accounts = common(
        "model_budget_accounts",
        col("id", UUID, pk=True),
        col("authorization_version", String(128)),
        col("owner_actor_id", UUID),
        col("authorized_by", UUID),
        digest("authorization_evidence_sha256"),
        col("provider", String(32)),
        col("model", String(64)),
        col("currency", String(3)),
        col("pricing_version", String(128)),
        col("pricing_json", JSONB),
        digest("pricing_sha256"),
        col("enabled", Boolean, default="false"),
        col("blocked", Boolean, default="false"),
        col("breached", Boolean, default="false"),
        *[col(k, DateTime(timezone=True)) for k in ("valid_from", "expires_at", "authorized_at")],
        *caps(),
        *counters(),
        version(),
        created(),
        fk(["workspace_id", "owner_actor_id"], "memberships", ["workspace_id", "user_id"]),
        fk(["workspace_id", "authorized_by"], "memberships", ["workspace_id", "user_id"]),
        UniqueConstraint("workspace_id", "authorization_version"),
        check(
            "((provider='deepseek' AND model='deepseek-flash') OR "
            "(provider='siliconflow' AND model='deepseek-ai/DeepSeek-V4.1-Flash') OR "
            "(provider='zhipu' AND model='glm-5.3-flash') OR "
            "(provider='qiniu' AND model IN ('deepseek/deepseek-v4.1-flash-1017','deepseek/deepseek-v4.1-flash-1214'))) AND currency='CNY' "
            "AND btrim(authorization_version)<>'' AND btrim(pricing_version)<>'' "
            "AND expires_at>valid_from AND authorized_at<=expires_at",
            "ck_model_account_identity",
        ),
        check(
            "pricing_sha256=public.cr_model_json_sha(pricing_json) "
            "AND public.cr_model_price_valid(pricing_json) "
            "AND authorization_evidence_sha256 ~ '^[0-9a-f]{64}$'",
            "ck_model_account_price",
        ),
        *budget_checks("model_account"),
    )
    Index(
        "ix_model_account_expiry",
        accounts.c.workspace_id,
        accounts.c.enabled,
        accounts.c.expires_at,
    )
    budgets = common(
        "model_run_budgets",
        col("run_id", UUID, pk=True),
        col("task_id", UUID),
        col("account_id", UUID),
        col("plan_schema", String(64)),
        col("plan_revision", Integer),
        digest("plan_digest"),
        digest("authorization_digest"),
        col("authorized_by", UUID),
        col("authorized_at", DateTime(timezone=True)),
        col("config_json", JSONB),
        digest("config_sha256"),
        *caps(),
        *counters(),
        col("blocked", Boolean, default="false"),
        col("breached", Boolean, default="false"),
        version(),
        created(),
        fk(
            ["workspace_id", "task_id", "run_id"],
            "research_runs",
            ["workspace_id", "task_id", "id"],
        ),
        fk(["workspace_id", "account_id"], "model_budget_accounts", ["workspace_id", "id"]),
        fk(["workspace_id", "authorized_by"], "memberships", ["workspace_id", "user_id"]),
        UniqueConstraint("workspace_id", "run_id", "account_id"),
        check(
            "plan_schema='profile-plan-v1' AND plan_revision>0 "
            "AND plan_digest ~ '^[0-9a-f]{64}$' AND authorization_digest ~ '^[0-9a-f]{64}$' "
            "AND config_sha256=public.cr_model_json_sha(config_json) "
            "AND public.cr_model_config_valid(config_json)",
            "ck_model_run_config",
        ),
        *budget_checks("model_run"),
    )
    operations = common(
        "tool_operations",
        col("id", UUID, pk=True),
        col("task_id", UUID),
        col("run_id", UUID),
        col("account_id", UUID),
        col("operation_slot", String(128)),
        col("classification", String(32)),
        col("status", String(16)),
        col("plan_revision", Integer),
        digest("plan_digest"),
        col("binding_json", JSONB),
        digest("binding_sha256"),
        digest("payload_sha256"),
        col("payload_bytes", Integer),
        col("provider", String(32)),
        col("model", String(64)),
        col("adapter_version", String(128)),
        col("report_schema", String(128)),
        digest("config_sha256"),
        col("operation_config_json", JSONB, nullable=True),
        col("result_json", JSONB, nullable=True),
        col("result_sha256", String(64), nullable=True),
        col("error_code", String(64), nullable=True),
        version(),
        created(),
        col("updated_at", DateTime(timezone=True), default=func.now()),
        fk(
            ["workspace_id", "task_id", "run_id"],
            "research_runs",
            ["workspace_id", "task_id", "id"],
        ),
        fk(
            ["workspace_id", "run_id", "account_id"],
            "model_run_budgets",
            ["workspace_id", "run_id", "account_id"],
        ),
        UniqueConstraint("workspace_id", "run_id", "operation_slot"),
        UniqueConstraint("workspace_id", "id", "run_id"),
        UniqueConstraint("workspace_id", "id", "account_id"),
        check(
            "operation_slot='report.generate.v1' AND classification='paid_model' "
            "AND ((provider='deepseek' AND model='deepseek-flash') OR "
            "(provider='siliconflow' AND model='deepseek-ai/DeepSeek-V4.1-Flash' "
            "AND adapter_version IN ('deepseek-strict-preparation-report-v3',"
            "'deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5')) OR "
            "(provider='zhipu' AND model='glm-5.3-flash' "
            "AND adapter_version IN ('deepseek-strict-preparation-report-v3',"
            "'deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5')) OR "
            "(provider='qiniu' AND model IN ('deepseek/deepseek-v4.1-flash-1017','deepseek/deepseek-v4.1-flash-1214') "
            "AND adapter_version IN ('deepseek-strict-preparation-report-v3',"
            "'deepseek-strict-preparation-report-v4','deepseek-strict-preparation-report-v5'))) "
            "AND report_schema='research-report-v1' "
            "AND payload_bytes BETWEEN 1 AND 131072 AND plan_revision>0 AND version>0 "
            "AND payload_sha256 ~ '^[0-9a-f]{64}$' AND config_sha256 ~ '^[0-9a-f]{64}$' "
            "AND plan_digest ~ '^[0-9a-f]{64}$' AND ((adapter_version='deepseek-strict-report-v1' "
            "AND operation_config_json->>'config_version' IN ('model-config-v1','model-config-v2')) "
            "OR (adapter_version='deepseek-strict-profile-report-v2' "
            "AND operation_config_json->>'config_version'='model-config-v3' "
            "AND operation_config_json->>'payload_version'='profile-report-payload-v2') "
            "OR (adapter_version='deepseek-strict-preparation-report-v3' "
            "AND operation_config_json->>'config_version'='model-config-v3' "
            "AND operation_config_json->>'payload_version'='preparation-report-payload-v3') "
            "OR (adapter_version='deepseek-strict-preparation-report-v4' "
            "AND operation_config_json->>'config_version'='model-config-v3' "
            "AND operation_config_json->>'payload_version'='preparation-report-payload-v4') "
            "OR (adapter_version='deepseek-strict-preparation-report-v5' "
            "AND operation_config_json->>'config_version'='model-config-v3' "
            "AND operation_config_json->>'payload_version'='preparation-report-payload-v5'))",
            "ck_model_operation_identity",
        ),
        check(
            "status IN ('PREPARED','STARTED','SUCCEEDED','FAILED','UNKNOWN') "
            "AND binding_sha256=public.cr_model_json_sha(binding_json) "
            "AND public.cr_model_binding_valid(binding_json) "
            "AND octet_length(public.cr_model_canonical(binding_json))<=32768",
            "ck_model_operation_binding",
        ),
        check(
            "(status='SUCCEEDED' AND result_json IS NOT NULL AND result_sha256 IS NOT NULL "
            "AND error_code IS NULL AND jsonb_typeof(result_json)='object' "
            "AND result_sha256=public.cr_model_json_sha(result_json) "
            "AND octet_length(public.cr_model_canonical(result_json))<=1048576) OR "
            "(status<>'SUCCEEDED' AND result_json IS NULL AND result_sha256 IS NULL)",
            "ck_model_operation_result",
        ),
    )
    Index(
        "ix_model_operation_status",
        operations.c.workspace_id,
        operations.c.status,
        operations.c.updated_at,
    )
    evidence = common(
        "tool_operation_evidence",
        col("operation_id", UUID, pk=True),
        col("ordinal", Integer, pk=True),
        col("evidence_id", String(8)),
        col("source_id", UUID),
        col("source_version_id", UUID),
        col("chunk_id", UUID),
        *[
            digest(k)
            for k in ("source_sha256", "manifest_sha256", "chunk_sha256", "locator_sha256")
        ],
        col("locator_json", JSONB),
        fk(["workspace_id", "operation_id"], "tool_operations", ["workspace_id", "id"]),
        fk(
            ["workspace_id", "source_id", "source_version_id"],
            "source_versions",
            ["workspace_id", "source_id", "id"],
        ),
        fk(
            ["workspace_id", "source_version_id", "chunk_id"],
            "chunks",
            ["workspace_id", "source_version_id", "id"],
        ),
        UniqueConstraint("workspace_id", "operation_id", "chunk_id"),
        UniqueConstraint("workspace_id", "operation_id", "evidence_id"),
        check(
            "ordinal BETWEEN 1 AND 20 AND evidence_id='e'||ordinal::text "
            "AND source_sha256 ~ '^[0-9a-f]{64}$' AND manifest_sha256 ~ '^[0-9a-f]{64}$' "
            "AND chunk_sha256 ~ '^[0-9a-f]{64}$' AND jsonb_typeof(locator_json)='object' "
            "AND locator_sha256=public.cr_model_json_sha(locator_json)",
            "ck_model_evidence",
        ),
    )
    attempts = common(
        "tool_attempts",
        col("operation_id", UUID, pk=True),
        col("attempt_no", Integer, pk=True),
        col("run_id", UUID),
        col("owner", String(128)),
        col("fencing_token", Integer),
        col("status", String(16)),
        col("started_at", DateTime(timezone=True)),
        col("network_deadline", DateTime(timezone=True)),
        col("ended_at", DateTime(timezone=True), nullable=True),
        col("error_code", String(64), nullable=True),
        col("http_status", Integer, nullable=True),
        col("response_sha256", String(64), nullable=True),
        col("provider_request_id", String(128), nullable=True),
        fk(
            ["workspace_id", "operation_id", "run_id"],
            "tool_operations",
            ["workspace_id", "id", "run_id"],
        ),
        check(
            "attempt_no=1 AND fencing_token>0 AND btrim(owner)<>'' "
            "AND status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN') "
            "AND network_deadline>started_at AND network_deadline<=started_at+interval '180 seconds' "
            "AND ((status='STARTED' AND ended_at IS NULL) OR (status<>'STARTED' AND ended_at IS NOT NULL AND ended_at>=started_at)) "
            "AND (http_status IS NULL OR http_status BETWEEN 100 AND 599) "
            "AND (response_sha256 IS NULL OR response_sha256 ~ '^[0-9a-f]{64}$')",
            "ck_model_attempt",
        ),
    )
    approvals = common(
        "approvals",
        col("id", UUID, pk=True),
        col("operation_id", UUID),
        col("account_id", UUID),
        col("actor_id", UUID),
        col("decision", String(32)),
        col("operation_version", BigInteger),
        *[
            digest(k)
            for k in (
                "binding_sha256",
                "payload_sha256",
                "plan_digest",
                "pricing_sha256",
                "evidence_sha256",
            )
        ],
        col("reason_code", String(64)),
        col("invoice_cost_micro", BigInteger, nullable=True),
        col("expires_at", DateTime(timezone=True)),
        col("consumed_at", DateTime(timezone=True), nullable=True),
        created(),
        fk(
            ["workspace_id", "operation_id", "account_id"],
            "tool_operations",
            ["workspace_id", "id", "account_id"],
        ),
        fk(["workspace_id", "actor_id"], "memberships", ["workspace_id", "user_id"]),
        UniqueConstraint("workspace_id", "operation_id", "id"),
        UniqueConstraint(
            "workspace_id", "operation_id", "operation_version", "decision", "evidence_sha256"
        ),
        check(
            "operation_version>0 AND decision IN ('STOP_KEEP_HOLD','RECONCILE_BILLING') "
            "AND reason_code IN ('unverifiable_execution','final_invoice_verified') "
            "AND expires_at>created_at AND (consumed_at IS NULL OR consumed_at<expires_at) "
            "AND ((decision='STOP_KEEP_HOLD' AND invoice_cost_micro IS NULL) OR "
            "(decision='RECONCILE_BILLING' AND invoice_cost_micro IS NOT NULL AND invoice_cost_micro>=0)) "
            "AND binding_sha256 ~ '^[0-9a-f]{64}$' AND payload_sha256 ~ '^[0-9a-f]{64}$' "
            "AND plan_digest ~ '^[0-9a-f]{64}$' AND pricing_sha256 ~ '^[0-9a-f]{64}$' "
            "AND evidence_sha256 ~ '^[0-9a-f]{64}$'",
            "ck_model_approval",
        ),
    )
    usage = common(
        "usage_ledger",
        col("operation_id", UUID, pk=True),
        col("account_id", UUID),
        col("pricing_version", String(128)),
        digest("pricing_sha256"),
        *[
            col(k, BigInteger)
            for k in (
                "request_units",
                "reserved_input_tokens",
                "reserved_output_tokens",
                "reserved_cost_micro",
                "held_cost_micro",
                "settled_cost_micro",
            )
        ],
        col("cost_status", String(16)),
        *[
            col(k, BigInteger, nullable=True)
            for k in (
                "reported_input_tokens",
                "reported_output_tokens",
                "reported_estimate_micro",
                "invoice_cost_micro",
            )
        ],
        col("reconciliation_id", UUID, nullable=True),
        version(),
        created(),
        col("updated_at", DateTime(timezone=True), default=func.now()),
        fk(
            ["workspace_id", "operation_id", "account_id"],
            "tool_operations",
            ["workspace_id", "id", "account_id"],
        ),
        fk(["workspace_id", "account_id"], "model_budget_accounts", ["workspace_id", "id"]),
        fk(
            ["workspace_id", "operation_id", "reconciliation_id"],
            "approvals",
            ["workspace_id", "operation_id", "id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        check(
            "request_units=1 AND reserved_input_tokens>=0 AND reserved_output_tokens>=0 "
            "AND reserved_cost_micro>=0 AND held_cost_micro>=0 AND settled_cost_micro>=0 "
            "AND version>0 AND pricing_sha256 ~ '^[0-9a-f]{64}$' "
            "AND btrim(pricing_version)<>'' "
            "AND cost_status IN ('RESERVED','UNKNOWN','REPORTED','RECONCILED') "
            "AND ((reported_input_tokens IS NULL AND reported_output_tokens IS NULL AND reported_estimate_micro IS NULL) "
            "OR (reported_input_tokens IS NOT NULL AND reported_output_tokens IS NOT NULL AND reported_estimate_micro IS NOT NULL "
            "AND reported_input_tokens>=0 AND reported_output_tokens>=0 AND reported_estimate_micro>=0)) "
            "AND (cost_status<>'REPORTED' OR reported_input_tokens IS NOT NULL) "
            "AND ((cost_status='RECONCILED' AND invoice_cost_micro IS NOT NULL AND invoice_cost_micro>=0 "
            "AND reconciliation_id IS NOT NULL AND held_cost_micro=0 AND settled_cost_micro=invoice_cost_micro) "
            "OR (cost_status<>'RECONCILED' AND invoice_cost_micro IS NULL AND reconciliation_id IS NULL "
            "AND held_cost_micro=reserved_cost_micro AND settled_cost_micro=0))",
            "ck_model_usage",
        ),
    )
    consents = common(
        "model_run_consents",
        col("run_id", UUID, pk=True),
        col("task_id", UUID),
        col("account_id", UUID),
        col("plan_revision", Integer),
        digest("plan_digest"),
        col("consent_version", String(64)),
        col("consent_json", JSONB),
        digest("consent_sha256"),
        col("config_json", JSONB),
        digest("config_sha256"),
        digest("pricing_sha256"),
        digest("authorization_digest"),
        col("valid_from", DateTime(timezone=True)),
        col("expires_at", DateTime(timezone=True)),
        col("confirmed_by", UUID),
        col("confirmed_at", DateTime(timezone=True)),
        fk(
            ["workspace_id", "task_id", "run_id"],
            "research_runs",
            ["workspace_id", "task_id", "id"],
        ),
        fk(
            ["workspace_id", "run_id", "account_id"],
            "model_run_budgets",
            ["workspace_id", "run_id", "account_id"],
        ),
        fk(["workspace_id", "confirmed_by"], "memberships", ["workspace_id", "user_id"]),
        UniqueConstraint("workspace_id", "task_id", "run_id"),
        check(
            "plan_revision BETWEEN 1 AND 20 AND consent_version='model-consent-v1' "
            "AND consent_sha256=public.cr_model_json_sha(consent_json) "
            "AND public.cr_model_consent_valid(consent_json) "
            "AND config_sha256=public.cr_model_json_sha(config_json) "
            "AND public.cr_model_config_v3_valid(config_json) "
            "AND expires_at>valid_from AND confirmed_at>=valid_from AND confirmed_at<expires_at",
            "ck_model_consent",
        ),
    )
    evidence_seals = Table(
        "model_run_evidence_seals",
        metadata,
        col("workspace_id", UUID),
        col("id", UUID),
        col("task_id", UUID),
        col("run_id", UUID),
        col("plan_revision", Integer),
        digest("plan_digest"),
        col("source_scope_json", JSONB),
        digest("source_scope_sha256"),
        digest("manifest_sha256"),
        col("created_at", DateTime(timezone=True), default=func.now()),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_model_run_evidence_seals_run",
        ),
        PrimaryKeyConstraint("workspace_id", "id", name="pk_model_run_evidence_seals"),
        UniqueConstraint("workspace_id", "run_id", name="uq_model_run_evidence_seals_run"),
        check(
            "jsonb_typeof(source_scope_json)='array' AND jsonb_array_length(source_scope_json) BETWEEN 1 AND 3 "
            "AND source_scope_sha256 ~ '^[0-9a-f]{64}$' AND manifest_sha256 ~ '^[0-9a-f]{64}$' "
            "AND source_scope_sha256=public.cr_model_json_sha(source_scope_json)",
            "ck_model_run_evidence_seals_json",
        ),
    )
    evidence_seal_items = Table(
        "model_run_evidence_seal_items",
        metadata,
        col("workspace_id", UUID),
        col("seal_id", UUID),
        col("ordinal", Integer),
        col("evidence_id", String(8)),
        col("source_id", UUID),
        col("source_version_id", UUID),
        col("chunk_id", UUID),
        *[
            digest(k)
            for k in ("source_sha256", "manifest_sha256", "chunk_sha256", "locator_sha256")
        ],
        col("locator_json", JSONB),
        ForeignKeyConstraint(
            ["workspace_id", "seal_id"],
            ["model_run_evidence_seals.workspace_id", "model_run_evidence_seals.id"],
            name="fk_model_run_evidence_seal_items_seal",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id", "source_version_id"],
            ["source_versions.workspace_id", "source_versions.source_id", "source_versions.id"],
            name="fk_model_run_evidence_seal_items_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_version_id", "chunk_id"],
            ["chunks.workspace_id", "chunks.source_version_id", "chunks.id"],
            name="fk_model_run_evidence_seal_items_chunk",
        ),
        PrimaryKeyConstraint(
            "workspace_id", "seal_id", "ordinal", name="pk_model_run_evidence_seal_items"
        ),
        UniqueConstraint(
            "workspace_id", "seal_id", "chunk_id", name="uq_model_run_evidence_seal_items_chunk"
        ),
        UniqueConstraint(
            "workspace_id", "seal_id", "evidence_id", name="uq_model_run_evidence_seal_items_id"
        ),
        check(
            "ordinal BETWEEN 1 AND 20 AND evidence_id='e'||ordinal::text "
            "AND source_sha256 ~ '^[0-9a-f]{64}$' AND manifest_sha256 ~ '^[0-9a-f]{64}$' "
            "AND chunk_sha256 ~ '^[0-9a-f]{64}$' AND locator_sha256=public.cr_model_json_sha(locator_json) "
            "AND jsonb_typeof(locator_json)='object'",
            "ck_model_run_evidence_seal_items_shape",
        ),
    )
    report_publications = Table(
        "model_report_publications",
        metadata,
        col("workspace_id", UUID),
        col("run_id", UUID),
        col("task_id", UUID),
        col("operation_id", UUID),
        col("report_id", UUID),
        col("evidence_set_id", UUID),
        digest("plan_digest"),
        digest("result_sha256"),
        digest("readback_sha256"),
        col("created_at", DateTime(timezone=True), default=func.now()),
        ForeignKeyConstraint(
            ["workspace_id", "task_id", "run_id"],
            ["research_runs.workspace_id", "research_runs.task_id", "research_runs.id"],
            name="fk_model_report_publications_run",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "report_id"],
            ["research_reports.workspace_id", "research_reports.id"],
            name="fk_model_report_publications_report",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "operation_id"],
            ["tool_operations.workspace_id", "tool_operations.id"],
            name="fk_model_report_publications_operation",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "evidence_set_id"],
            ["model_run_evidence_seals.workspace_id", "model_run_evidence_seals.id"],
            name="fk_model_report_publications_seal",
        ),
        PrimaryKeyConstraint("workspace_id", "run_id", name="pk_model_report_publications"),
        UniqueConstraint("workspace_id", "report_id", name="uq_model_report_publications_report"),
        UniqueConstraint(
            "workspace_id", "operation_id", name="uq_model_report_publications_operation"
        ),
        check(
            "plan_digest ~ '^[0-9a-f]{64} AND result_sha256 ~ '^[0-9a-f]{64} "
            "AND readback_sha256 ~ '^[0-9a-f]{64}",
            "ck_model_report_publications_digests",
        ),
    )
    return (
        accounts,
        budgets,
        operations,
        evidence,
        attempts,
        approvals,
        usage,
        consents,
        evidence_seals,
        evidence_seal_items,
        report_publications,
    )
