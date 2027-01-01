"""Preview, apply or check an owner-scoped interview model budget."""

import argparse
import json
import sys
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from cr_core.config import Settings, get_settings
from cr_core.database import BASELINE_REVISION, create_migration_engine
from cr_core.models import ModelBudgetAccount
from cr_core.preparation_budget import (
    PRICE,
    PRICING_VERSION,
    GrantTerms,
    budget_summary,
    preparation_defaults,
)
from cr_core.preparation_model_policy import (
    OwnerPreparationModelPolicy,
    PreparationModelPolicy,
    PreparationModelRegistry,
    read_policy_document,
    write_policy_document,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ConsentConfig, ModelQuota, assemble_consent
from cr_core.tenancy import WorkspaceContext
from pydantic import ValidationError
from sqlalchemy import Connection, select, text
from sqlalchemy.exc import SQLAlchemyError


class BudgetError(Exception):
    pass


def _owner(conn: Connection, target: str | WorkspaceContext) -> WorkspaceContext:
    query = """
        SELECT m.workspace_id, m.user_id FROM memberships m
        JOIN users u ON u.id=m.user_id AND u.status='active'
        JOIN workspaces w ON w.id=m.workspace_id AND w.status='active'
    """
    if isinstance(target, str):
        query += """ JOIN local_auth_credentials c
            ON (c.workspace_id,c.user_id)=(m.workspace_id,m.user_id)
            WHERE c.username=:name"""
        params = {"name": target.strip().lower()}
    else:
        query += " WHERE m.workspace_id=:workspace AND m.user_id=:actor"
        params = {"workspace": target.workspace_id, "actor": target.actor_id}
    row = conn.execute(text(query + " AND m.status='active'"), params).one_or_none()
    if row is None:
        raise BudgetError("未找到对应的有效账号与工作区。")
    return WorkspaceContext(row.workspace_id, row.user_id)


def _registry(settings: Settings) -> PreparationModelRegistry:
    document = read_policy_document(settings)
    if document is None:
        return PreparationModelRegistry(
            schema_version="preparation-model-registry-v1", entries=[], provision_unlisted=False
        )
    if not isinstance(document, PreparationModelRegistry) or document.provision_unlisted:
        raise BudgetError("该文件为旧版或共享模板，请为按账号授权指定独立文件。")
    return document


def _grant_values(
    owner: WorkspaceContext,
    terms: GrantTerms,
    config: ConsentConfig,
    quota: ModelQuota,
    now: datetime,
    version: str,
) -> dict:
    evidence = canonical_sha256(
        {
            "owner": str(owner.actor_id),
            "workspace": str(owner.workspace_id),
            "terms": terms.model_dump(),
            "pricing": canonical_sha256(PRICE),
            "config": config.model_dump(),
            "quota": quota.model_dump(),
        }
    )
    return dict(
        workspace_id=owner.workspace_id,
        id=uuid4(),
        owner_actor_id=owner.actor_id,
        authorized_by=owner.actor_id,
        authorization_version=version,
        authorization_evidence_sha256=evidence,
        provider=config.provider,
        model=config.model,
        currency="CNY",
        pricing_version=PRICING_VERSION,
        pricing_json=PRICE,
        pricing_sha256=canonical_sha256(PRICE),
        enabled=True,
        valid_from=now,
        expires_at=now + timedelta(days=terms.days),
        authorized_at=now,
        **terms.limits(quota),
    )


def _prepare(
    conn: Connection,
    settings: Settings,
    target: str | WorkspaceContext,
    terms: GrantTerms,
    apply: bool,
) -> tuple[PreparationModelRegistry, dict]:
    if conn.scalar(text("SELECT version_num FROM alembic_version")) != BASELINE_REVISION:
        raise BudgetError(f"数据库迁移版本需为 {BASELINE_REVISION}。")
    if conn.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise BudgetError("模型授权台账未就绪。")
    owner = _owner(conn, target)
    registry = _registry(settings)
    existing = next(
        (
            entry
            for entry in registry.entries
            if (entry.workspace_id, entry.actor_id) == (owner.workspace_id, owner.actor_id)
        ),
        None,
    )
    config, quota = preparation_defaults(settings)
    table = ModelBudgetAccount.__table__
    prefix = f"interview-v1-{owner.actor_id.hex}-"
    version = f"{prefix}{terms.grant:06}"
    query = (
        select(table)
        .where(
            table.c.workspace_id == owner.workspace_id,
            table.c.owner_actor_id == owner.actor_id,
            table.c.authorization_version.startswith(prefix),
        )
        .order_by(table.c.authorization_version.desc())
        .limit(1)
    )
    row = conn.execute(query.with_for_update() if apply else query).mappings().first()
    now = conn.scalar(text("SELECT date_trunc('second', clock_timestamp())"))
    values = _grant_values(owner, terms, config, quota, now, version) if apply else None
    if apply and (row is None or row["authorization_version"] != version):
        if row is not None and (
            row["authorization_version"] > version
            or budget_summary(row, quota, now)["status"] not in {"expired", "exhausted"}
        ):
            raise BudgetError("当前授权仍有效、已被停用或版本较新，无法追加额度。")
        if existing and (row is None or row["id"] != existing.policy.account_id):
            raise BudgetError("策略与数据库账户不一致，请核对目标数据库。")
        row = conn.execute(table.insert().values(**values).returning(table)).mappings().one()
    if row is None or (not apply and existing is None):
        raise BudgetError("该账号尚未配置面试预算。")
    if apply and row["authorization_evidence_sha256"] != values["authorization_evidence_sha256"]:
        raise BudgetError("同一授权版本的条款与记录不一致。")
    policy = PreparationModelPolicy(account_id=row["id"], config=config, quota=quota)
    if not apply and existing.policy != policy:
        raise BudgetError("本机策略与当前模型、适配器或预算账户不匹配。")
    assemble_consent(row, config, quota)
    summary = budget_summary(row, quota, now)
    if apply and summary["status"] != "available":
        raise BudgetError("该版本的授权当前不可用，请检查状态及有效期。")
    if apply and (not existing or existing.policy != policy):
        entries = [entry for entry in registry.entries if entry != existing]
        entries.append(
            OwnerPreparationModelPolicy(
                workspace_id=owner.workspace_id, actor_id=owner.actor_id, policy=policy
            )
        )
        registry = PreparationModelRegistry(
            schema_version=registry.schema_version, entries=entries, provision_unlisted=False
        )
    return registry, summary


def manage_budget(
    settings: Settings, target: str | WorkspaceContext, terms: GrantTerms, *, apply: bool = False
) -> dict:
    path = settings.preparation_model_policy_file
    if path is None:
        raise BudgetError(
            "请设置 preparation_model_policy_file，例如 .local/preparation-model-policy.json。"
        )
    if not settings.chat_api_key:
        raise BudgetError("请先配置平台对话密钥。")
    engine = create_migration_engine(settings)
    try:
        with engine.connect() as conn:
            if not apply:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                return _prepare(conn, settings, target, terms, False)[1]
            # Serialize the read/merge/replace across commit. Closing this dedicated
            # connection releases the lock even if the file replacement failed.
            conn.detach()
            conn.execute(text("SELECT pg_advisory_lock(hashtext('cr:preparation-registry'))"))
            registry, summary = _prepare(conn, settings, target, terms, True)
            conn.commit()
            # A crash here is recoverable by reusing the unique grant version.
            write_policy_document(path, registry)
            return summary
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "apply", "check"])
    parser.add_argument("--username")
    parser.add_argument("--workspace-id", type=UUID)
    parser.add_argument("--actor-id", type=UUID)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--grant", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        terms = GrantTerms(requests=args.requests, days=args.days, grant=args.grant)
        settings = get_settings()
        if args.action == "preview":
            config, quota = preparation_defaults(settings)
            result = {
                "provider": config.provider,
                "model": config.model,
                "days": terms.days,
                "grant": terms.grant,
                "per_plan": quota.model_dump(),
                "total": terms.limits(quota),
                "pricing_version": PRICING_VERSION,
            }
        else:
            if args.username and not (args.workspace_id or args.actor_id):
                target = args.username
            elif not args.username and args.workspace_id and args.actor_id:
                target = WorkspaceContext(args.workspace_id, args.actor_id)
            else:
                parser.error("指定 --username 或同时指定 --workspace-id、--actor-id。")
            result = manage_budget(settings, target, terms, apply=args.action == "apply")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status", "available") == "available" else 1
    except BudgetError as error:
        print(error, file=sys.stderr)
    except ValidationError:
        print("检查配置、策略格式及范围（1–10000 次、1–365 天、正整数版本）。", file=sys.stderr)
    except ValueError:
        print("模型、端点或价格快照与已审阅的七牛 1214 配置不符。", file=sys.stderr)
    except (RuntimeError, SQLAlchemyError):
        print("预算数据库操作失败，请检查 migration_database_url、迁移和授权。", file=sys.stderr)
    except OSError:
        print("策略文件读写失败，修复路径与权限后用相同参数重试。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
