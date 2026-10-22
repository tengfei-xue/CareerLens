-- Frozen 0012 schema; do not regenerate from future ORM revisions.
ALTER TABLE research_tasks ADD COLUMN model_ledger_required boolean NOT NULL DEFAULT false;
ALTER TABLE research_runs ADD COLUMN model_ledger_required boolean NOT NULL DEFAULT false;


CREATE TABLE model_budget_accounts (
	workspace_id UUID NOT NULL,
	id UUID NOT NULL,
	authorization_version VARCHAR(128) NOT NULL,
	owner_actor_id UUID NOT NULL,
	authorized_by UUID NOT NULL,
	authorization_evidence_sha256 VARCHAR(64) NOT NULL,
	provider VARCHAR(32) NOT NULL,
	model VARCHAR(64) NOT NULL,
	currency VARCHAR(3) NOT NULL,
	pricing_version VARCHAR(128) NOT NULL,
	pricing_json JSONB NOT NULL,
	pricing_sha256 VARCHAR(64) NOT NULL,
	enabled BOOLEAN DEFAULT 'false' NOT NULL,
	blocked BOOLEAN DEFAULT 'false' NOT NULL,
	breached BOOLEAN DEFAULT 'false' NOT NULL,
	valid_from TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	authorized_at TIMESTAMP WITH TIME ZONE NOT NULL,
	request_limit BIGINT NOT NULL,
	input_token_limit BIGINT NOT NULL,
	output_token_limit BIGINT NOT NULL,
	cost_limit_micro BIGINT NOT NULL,
	requests_committed BIGINT DEFAULT '0' NOT NULL,
	input_tokens_committed BIGINT DEFAULT '0' NOT NULL,
	output_tokens_committed BIGINT DEFAULT '0' NOT NULL,
	held_cost_micro BIGINT DEFAULT '0' NOT NULL,
	settled_cost_micro BIGINT DEFAULT '0' NOT NULL,
	version BIGINT DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (workspace_id, id),
	FOREIGN KEY(workspace_id, owner_actor_id) REFERENCES memberships (workspace_id, user_id),
	FOREIGN KEY(workspace_id, authorized_by) REFERENCES memberships (workspace_id, user_id),
	UNIQUE (workspace_id, authorization_version),
	CONSTRAINT ck_model_account_identity CHECK (provider='deepseek' AND model='deepseek-flash' AND currency='CNY' AND btrim(authorization_version)<>'' AND btrim(pricing_version)<>'' AND expires_at>valid_from AND authorized_at<=expires_at),
	CONSTRAINT ck_model_account_price CHECK (pricing_sha256=public.cr_model_json_sha(pricing_json) AND public.cr_model_price_valid(pricing_json) AND authorization_evidence_sha256 ~ '^[0-9a-f]{64}$'),
	CONSTRAINT ck_model_account_nonnegative CHECK (request_limit>=0 AND input_token_limit>=0 AND output_token_limit>=0 AND cost_limit_micro>=0 AND requests_committed>=0 AND input_tokens_committed>=0 AND output_tokens_committed>=0 AND held_cost_micro>=0 AND settled_cost_micro>=0),
	CONSTRAINT ck_model_account_limits CHECK (requests_committed<=request_limit AND input_tokens_committed<=input_token_limit AND output_tokens_committed<=output_token_limit AND (breached OR held_cost_micro::numeric+settled_cost_micro<=cost_limit_micro) AND (NOT breached OR blocked) AND version>0),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;

CREATE INDEX ix_model_account_expiry ON model_budget_accounts (workspace_id, enabled, expires_at);


CREATE TABLE model_run_budgets (
	workspace_id UUID NOT NULL,
	run_id UUID NOT NULL,
	task_id UUID NOT NULL,
	account_id UUID NOT NULL,
	plan_schema VARCHAR(64) NOT NULL,
	plan_revision INTEGER NOT NULL,
	plan_digest VARCHAR(64) NOT NULL,
	authorization_digest VARCHAR(64) NOT NULL,
	authorized_by UUID NOT NULL,
	authorized_at TIMESTAMP WITH TIME ZONE NOT NULL,
	config_json JSONB NOT NULL,
	config_sha256 VARCHAR(64) NOT NULL,
	request_limit BIGINT NOT NULL,
	input_token_limit BIGINT NOT NULL,
	output_token_limit BIGINT NOT NULL,
	cost_limit_micro BIGINT NOT NULL,
	requests_committed BIGINT DEFAULT '0' NOT NULL,
	input_tokens_committed BIGINT DEFAULT '0' NOT NULL,
	output_tokens_committed BIGINT DEFAULT '0' NOT NULL,
	held_cost_micro BIGINT DEFAULT '0' NOT NULL,
	settled_cost_micro BIGINT DEFAULT '0' NOT NULL,
	blocked BOOLEAN DEFAULT 'false' NOT NULL,
	breached BOOLEAN DEFAULT 'false' NOT NULL,
	version BIGINT DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (workspace_id, run_id),
	FOREIGN KEY(workspace_id, task_id, run_id) REFERENCES research_runs (workspace_id, task_id, id),
	FOREIGN KEY(workspace_id, account_id) REFERENCES model_budget_accounts (workspace_id, id),
	FOREIGN KEY(workspace_id, authorized_by) REFERENCES memberships (workspace_id, user_id),
	UNIQUE (workspace_id, run_id, account_id),
	CONSTRAINT ck_model_run_config CHECK (plan_schema='profile-plan-v1' AND plan_revision>0 AND plan_digest ~ '^[0-9a-f]{64}$' AND authorization_digest ~ '^[0-9a-f]{64}$' AND config_sha256=public.cr_model_json_sha(config_json) AND public.cr_model_config_valid(config_json)),
	CONSTRAINT ck_model_run_nonnegative CHECK (request_limit>=0 AND input_token_limit>=0 AND output_token_limit>=0 AND cost_limit_micro>=0 AND requests_committed>=0 AND input_tokens_committed>=0 AND output_tokens_committed>=0 AND held_cost_micro>=0 AND settled_cost_micro>=0),
	CONSTRAINT ck_model_run_limits CHECK (requests_committed<=request_limit AND input_tokens_committed<=input_token_limit AND output_tokens_committed<=output_token_limit AND (breached OR held_cost_micro::numeric+settled_cost_micro<=cost_limit_micro) AND (NOT breached OR blocked) AND version>0),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;


CREATE TABLE tool_operations (
	workspace_id UUID NOT NULL,
	id UUID NOT NULL,
	task_id UUID NOT NULL,
	run_id UUID NOT NULL,
	account_id UUID NOT NULL,
	operation_slot VARCHAR(128) NOT NULL,
	classification VARCHAR(32) NOT NULL,
	status VARCHAR(16) NOT NULL,
	plan_revision INTEGER NOT NULL,
	plan_digest VARCHAR(64) NOT NULL,
	binding_json JSONB NOT NULL,
	binding_sha256 VARCHAR(64) NOT NULL,
	payload_sha256 VARCHAR(64) NOT NULL,
	payload_bytes INTEGER NOT NULL,
	provider VARCHAR(32) NOT NULL,
	model VARCHAR(64) NOT NULL,
	adapter_version VARCHAR(128) NOT NULL,
	report_schema VARCHAR(128) NOT NULL,
	config_sha256 VARCHAR(64) NOT NULL,
	result_json JSONB,
	result_sha256 VARCHAR(64),
	error_code VARCHAR(64),
	version BIGINT DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (workspace_id, id),
	FOREIGN KEY(workspace_id, task_id, run_id) REFERENCES research_runs (workspace_id, task_id, id),
	FOREIGN KEY(workspace_id, run_id, account_id) REFERENCES model_run_budgets (workspace_id, run_id, account_id),
	UNIQUE (workspace_id, task_id, operation_slot),
	UNIQUE (workspace_id, id, run_id),
	UNIQUE (workspace_id, id, account_id),
	CONSTRAINT ck_model_operation_identity CHECK (operation_slot='report.generate.v1' AND classification='paid_model' AND provider='deepseek' AND model='deepseek-flash' AND adapter_version='deepseek-strict-report-v1' AND report_schema='research-report-v1' AND payload_bytes BETWEEN 1 AND 131072 AND plan_revision>0 AND version>0 AND payload_sha256 ~ '^[0-9a-f]{64}$' AND config_sha256 ~ '^[0-9a-f]{64}$' AND plan_digest ~ '^[0-9a-f]{64}$'),
	CONSTRAINT ck_model_operation_binding CHECK (status IN ('PREPARED','STARTED','SUCCEEDED','FAILED','UNKNOWN') AND binding_sha256=public.cr_model_json_sha(binding_json) AND public.cr_model_binding_valid(binding_json) AND octet_length(public.cr_model_canonical(binding_json))<=32768),
	CONSTRAINT ck_model_operation_result CHECK ((status='SUCCEEDED' AND result_json IS NOT NULL AND result_sha256 IS NOT NULL AND error_code IS NULL AND jsonb_typeof(result_json)='object' AND result_sha256=public.cr_model_json_sha(result_json) AND octet_length(public.cr_model_canonical(result_json))<=1048576) OR (status<>'SUCCEEDED' AND result_json IS NULL AND result_sha256 IS NULL)),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;

CREATE INDEX ix_model_operation_status ON tool_operations (workspace_id, status, updated_at);


CREATE TABLE tool_operation_evidence (
	workspace_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	ordinal INTEGER NOT NULL,
	evidence_id VARCHAR(8) NOT NULL,
	source_id UUID NOT NULL,
	source_version_id UUID NOT NULL,
	chunk_id UUID NOT NULL,
	source_sha256 VARCHAR(64) NOT NULL,
	manifest_sha256 VARCHAR(64) NOT NULL,
	chunk_sha256 VARCHAR(64) NOT NULL,
	locator_sha256 VARCHAR(64) NOT NULL,
	locator_json JSONB NOT NULL,
	PRIMARY KEY (workspace_id, operation_id, ordinal),
	FOREIGN KEY(workspace_id, operation_id) REFERENCES tool_operations (workspace_id, id),
	FOREIGN KEY(workspace_id, source_id, source_version_id) REFERENCES source_versions (workspace_id, source_id, id),
	FOREIGN KEY(workspace_id, source_version_id, chunk_id) REFERENCES chunks (workspace_id, source_version_id, id),
	UNIQUE (workspace_id, operation_id, chunk_id),
	UNIQUE (workspace_id, operation_id, evidence_id),
	CONSTRAINT ck_model_evidence CHECK (ordinal BETWEEN 1 AND 20 AND evidence_id='e'||ordinal::text AND source_sha256 ~ '^[0-9a-f]{64}$' AND manifest_sha256 ~ '^[0-9a-f]{64}$' AND chunk_sha256 ~ '^[0-9a-f]{64}$' AND jsonb_typeof(locator_json)='object' AND locator_sha256=public.cr_model_json_sha(locator_json)),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;


CREATE TABLE tool_attempts (
	workspace_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	attempt_no INTEGER NOT NULL,
	run_id UUID NOT NULL,
	owner VARCHAR(128) NOT NULL,
	fencing_token INTEGER NOT NULL,
	status VARCHAR(16) NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE NOT NULL,
	network_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
	ended_at TIMESTAMP WITH TIME ZONE,
	error_code VARCHAR(64),
	http_status INTEGER,
	response_sha256 VARCHAR(64),
	provider_request_id VARCHAR(128),
	PRIMARY KEY (workspace_id, operation_id, attempt_no),
	FOREIGN KEY(workspace_id, operation_id, run_id) REFERENCES tool_operations (workspace_id, id, run_id),
	CONSTRAINT ck_model_attempt CHECK (attempt_no=1 AND fencing_token>0 AND btrim(owner)<>'' AND status IN ('STARTED','SUCCEEDED','FAILED','UNKNOWN') AND network_deadline>started_at AND network_deadline<=started_at+interval '60 seconds' AND ((status='STARTED' AND ended_at IS NULL) OR (status<>'STARTED' AND ended_at IS NOT NULL AND ended_at>=started_at)) AND (http_status IS NULL OR http_status BETWEEN 100 AND 599) AND (response_sha256 IS NULL OR response_sha256 ~ '^[0-9a-f]{64}$')),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;


CREATE TABLE approvals (
	workspace_id UUID NOT NULL,
	id UUID NOT NULL,
	operation_id UUID NOT NULL,
	account_id UUID NOT NULL,
	actor_id UUID NOT NULL,
	decision VARCHAR(32) NOT NULL,
	operation_version BIGINT NOT NULL,
	binding_sha256 VARCHAR(64) NOT NULL,
	payload_sha256 VARCHAR(64) NOT NULL,
	plan_digest VARCHAR(64) NOT NULL,
	pricing_sha256 VARCHAR(64) NOT NULL,
	evidence_sha256 VARCHAR(64) NOT NULL,
	reason_code VARCHAR(64) NOT NULL,
	invoice_cost_micro BIGINT,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	consumed_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (workspace_id, id),
	FOREIGN KEY(workspace_id, operation_id, account_id) REFERENCES tool_operations (workspace_id, id, account_id),
	FOREIGN KEY(workspace_id, actor_id) REFERENCES memberships (workspace_id, user_id),
	UNIQUE (workspace_id, operation_id, id),
	UNIQUE (workspace_id, operation_id, operation_version, decision, evidence_sha256),
	CONSTRAINT ck_model_approval CHECK (operation_version>0 AND decision IN ('STOP_KEEP_HOLD','RECONCILE_BILLING') AND reason_code IN ('unverifiable_execution','final_invoice_verified') AND expires_at>created_at AND (consumed_at IS NULL OR consumed_at<expires_at) AND ((decision='STOP_KEEP_HOLD' AND invoice_cost_micro IS NULL) OR (decision='RECONCILE_BILLING' AND invoice_cost_micro IS NOT NULL AND invoice_cost_micro>=0)) AND binding_sha256 ~ '^[0-9a-f]{64}$' AND payload_sha256 ~ '^[0-9a-f]{64}$' AND plan_digest ~ '^[0-9a-f]{64}$' AND pricing_sha256 ~ '^[0-9a-f]{64}$' AND evidence_sha256 ~ '^[0-9a-f]{64}$'),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;


CREATE TABLE usage_ledger (
	workspace_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	account_id UUID NOT NULL,
	pricing_version VARCHAR(128) NOT NULL,
	pricing_sha256 VARCHAR(64) NOT NULL,
	request_units BIGINT NOT NULL,
	reserved_input_tokens BIGINT NOT NULL,
	reserved_output_tokens BIGINT NOT NULL,
	reserved_cost_micro BIGINT NOT NULL,
	held_cost_micro BIGINT NOT NULL,
	settled_cost_micro BIGINT NOT NULL,
	cost_status VARCHAR(16) NOT NULL,
	reported_input_tokens BIGINT,
	reported_output_tokens BIGINT,
	reported_estimate_micro BIGINT,
	invoice_cost_micro BIGINT,
	reconciliation_id UUID,
	version BIGINT DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (workspace_id, operation_id),
	FOREIGN KEY(workspace_id, operation_id, account_id) REFERENCES tool_operations (workspace_id, id, account_id),
	FOREIGN KEY(workspace_id, account_id) REFERENCES model_budget_accounts (workspace_id, id),
	FOREIGN KEY(workspace_id, operation_id, reconciliation_id) REFERENCES approvals (workspace_id, operation_id, id) DEFERRABLE INITIALLY DEFERRED,
	CONSTRAINT ck_model_usage CHECK (request_units=1 AND reserved_input_tokens>=0 AND reserved_output_tokens>=0 AND reserved_cost_micro>=0 AND held_cost_micro>=0 AND settled_cost_micro>=0 AND version>0 AND pricing_sha256 ~ '^[0-9a-f]{64}$' AND btrim(pricing_version)<>'' AND cost_status IN ('RESERVED','UNKNOWN','REPORTED','RECONCILED') AND ((reported_input_tokens IS NULL AND reported_output_tokens IS NULL AND reported_estimate_micro IS NULL) OR (reported_input_tokens IS NOT NULL AND reported_output_tokens IS NOT NULL AND reported_estimate_micro IS NOT NULL AND reported_input_tokens>=0 AND reported_output_tokens>=0 AND reported_estimate_micro>=0)) AND (cost_status<>'REPORTED' OR reported_input_tokens IS NOT NULL) AND ((cost_status='RECONCILED' AND invoice_cost_micro IS NOT NULL AND invoice_cost_micro>=0 AND reconciliation_id IS NOT NULL AND held_cost_micro=0 AND settled_cost_micro=invoice_cost_micro) OR (cost_status<>'RECONCILED' AND invoice_cost_micro IS NULL AND reconciliation_id IS NULL AND held_cost_micro=reserved_cost_micro AND settled_cost_micro=0))),
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
)

;
