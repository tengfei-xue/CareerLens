"""Exercise explicit governance checks with real temporary Git repositories."""

from __future__ import annotations

import copy
import json
import subprocess

import pytest

from scripts import ci_gate
from scripts import execution_policy as policy


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    remote = tmp_path / "remote.git"
    policy.git(tmp_path, "init", "--bare", str(remote))
    policy.git(root, "init", "-b", "governance-test")
    policy.git(root, "config", "user.name", "Governance Test")
    policy.git(root, "config", "user.email", "governance@example.invalid")
    policy.git(root, "config", "commit.gpgsign", "false")
    (root / ".gitignore").write_text(".local/\n", encoding="utf-8")
    (root / "AGENTS.md").write_bytes(b"# Root contract\r\nCommit and push each task.\r\n")
    (root / "source.txt").write_text("original\n", encoding="utf-8")
    policy.git(root, "add", ".")
    policy.git(root, "commit", "-m", "test: initial fixture")
    policy.git(root, "remote", "add", "origin", str(remote))
    policy.git(root, "push", "-u", "origin", "HEAD")
    return root


def test_receipt_reads_contract_and_allows_clean_pushed_boundary(repository):
    entered = policy.enter_slice(repository, "governance", ["."])
    assert entered["contract_texts"]["AGENTS.md"].startswith("# Root contract")
    assert entered["receipt"]["read_at_utc"]
    assert (repository / policy.RECEIPT).exists()
    checked = policy.ready_for_followup(repository, "governance", ["."])
    assert checked["git_boundary"]["head"] == checked["git_boundary"]["remote_head"]
    assert policy.git(repository, "status", "--porcelain=v1") == ""


@pytest.mark.parametrize("state", ["unstaged", "staged", "untracked"])
def test_verified_dirty_changes_block_followup(repository, state):
    policy.enter_slice(repository, "governance", [])
    target = "new.txt" if state == "untracked" else "source.txt"
    (repository / target).write_text("verified change\n", encoding="utf-8")
    if state == "staged":
        policy.git(repository, "add", target)
    with pytest.raises(RuntimeError, match="working_tree_not_closed"):
        policy.ready_for_followup(repository, "governance", [])


def test_commit_does_not_replace_push(repository):
    policy.enter_slice(repository, "governance", [])
    (repository / "source.txt").write_text("verified change\n", encoding="utf-8")
    policy.git(repository, "add", "source.txt")
    policy.git(repository, "commit", "-m", "test: independent task")
    with pytest.raises(RuntimeError, match="push_required"):
        policy.ready_for_followup(repository, "governance", [])
    policy.git(repository, "push", "origin", "HEAD")
    assert policy.ready_for_followup(repository, "governance", [])["git_boundary"]


def test_cached_upstream_is_not_remote_push_evidence(repository):
    head = policy.git(repository, "rev-parse", "HEAD")
    policy.git(repository, "commit", "--allow-empty", "-m", "test: not pushed")
    policy.git(repository, "update-ref", "refs/remotes/origin/governance-test", "HEAD")
    assert policy.git(repository, "rev-parse", "@{u}") != head
    with pytest.raises(RuntimeError, match="push_required"):
        policy.require_clean_and_pushed(repository)


def test_remote_divergence_is_not_hidden_by_cached_upstream(repository):
    head = policy.git(repository, "rev-parse", "HEAD")
    policy.git(repository, "commit", "--allow-empty", "-m", "test: remote advances")
    policy.git(repository, "push", "origin", "HEAD")
    policy.git(repository, "update-ref", "refs/heads/governance-test", head)
    policy.git(repository, "update-ref", "refs/remotes/origin/governance-test", head)
    with pytest.raises(RuntimeError, match="push_required"):
        policy.require_clean_and_pushed(repository)


def test_missing_upstream_is_blocked(repository):
    policy.git(repository, "branch", "--unset-upstream")
    with pytest.raises(RuntimeError, match="remote_upstream_required"):
        policy.require_clean_and_pushed(repository)


def test_missing_receipt_is_blocked(repository):
    with pytest.raises(RuntimeError, match="contract_receipt_missing"):
        policy.ready_for_followup(repository, "governance", [])


def test_wrong_slice_receipt_is_blocked(repository):
    policy.enter_slice(repository, "previous", [])
    with pytest.raises(RuntimeError, match="contract_receipt_stale"):
        policy.ready_for_followup(repository, "next", [])


def test_changed_contract_requires_reread(repository):
    policy.enter_slice(repository, "governance", [])
    (repository / "AGENTS.md").write_text("# Updated contract\n", encoding="utf-8")
    policy.git(repository, "add", "AGENTS.md")
    policy.git(repository, "commit", "-m", "test: contract revised")
    policy.git(repository, "push", "origin", "HEAD")
    with pytest.raises(RuntimeError, match="contract_receipt_stale"):
        policy.ready_for_followup(repository, "governance", [])
    policy.enter_slice(repository, "governance", [])
    assert policy.ready_for_followup(repository, "governance", [])["git_boundary"]


def test_scoped_contracts_and_scope_changes_are_checked(repository):
    scoped = repository / "module"
    scoped.mkdir()
    (scoped / "AGENTS.override.md").write_text("# Scoped constraint\n", encoding="utf-8")
    policy.git(repository, "add", "module")
    policy.git(repository, "commit", "-m", "test: scoped contract")
    policy.git(repository, "push", "origin", "HEAD")
    result = policy.enter_slice(repository, "governance", ["module"])
    assert set(result["contract_texts"]) == {"AGENTS.md", "module/AGENTS.override.md"}
    with pytest.raises(RuntimeError, match="contract_receipt_stale"):
        policy.ready_for_followup(repository, "governance", ["."])
    (scoped / "AGENTS.override.md").write_text("# Changed\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="contract_receipt_stale"):
        policy.ready_for_followup(repository, "governance", ["module"])


def test_contract_hash_matches_actual_file_bytes(repository):
    import hashlib

    result = policy.enter_slice(repository, "governance", [])
    assert (
        result["receipt"]["contracts"]["AGENTS.md"]
        == hashlib.sha256((repository / "AGENTS.md").read_bytes()).hexdigest()
    )


def test_scope_cannot_escape_repository(repository):
    with pytest.raises(ValueError, match="scope_outside_repository"):
        policy.enter_slice(repository, "governance", [".."])


def test_receipt_must_remain_ignored(repository):
    (repository / ".gitignore").write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="git_failed:check-ignore"):
        policy.enter_slice(repository, "governance", [])
    assert not (repository / policy.RECEIPT).exists()


@pytest.mark.parametrize("error", ["timeout", "failure"])
def test_git_wait_is_bounded_and_does_not_echo_credentials(monkeypatch, tmp_path, error):
    def fail(command, **kwargs):
        assert kwargs["timeout"] == 30
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        if error == "timeout":
            raise subprocess.TimeoutExpired(command, 30)
        raise subprocess.CalledProcessError(1, command, stderr="secret-credential")

    monkeypatch.setattr(policy.subprocess, "run", fail)
    with pytest.raises(
        RuntimeError, match=f"git_{error if error == 'timeout' else 'failed'}"
    ) as exc:
        policy.git(tmp_path, "ls-remote", "secret-credential")
    assert "secret-credential" not in str(exc.value)


@pytest.fixture
def metadata():
    return json.loads(policy.PLAN.read_text(encoding="utf-8"))


def test_actual_metadata_and_ci_validation_entry(metadata, capsys):
    policy.validate_plan_metadata(metadata)
    ci_gate.validate_execution_plan()
    assert "metadata: PASS" in capsys.readouterr().out
    assert policy.main(["validate-plan"]) == 0


@pytest.mark.parametrize(
    "key",
    [
        "commit_boundary",
        "stop_rule",
        "validation_level",
        "timeout_policy",
        "git_policy",
        "safety_override",
        "acceptance_gates",
        "wait_dependencies",
    ],
)
def test_plan_cannot_redefine_hard_rules(metadata, key):
    document = copy.deepcopy(metadata)
    document["slices"][0][key] = "defer until slice end"
    with pytest.raises(ValueError, match="metadata_keys_invalid"):
        policy.validate_plan_metadata(document)


def test_top_level_policy_source_is_rejected(metadata):
    metadata["policy_defaults"] = {}
    with pytest.raises(ValueError, match="metadata_keys_invalid"):
        policy.validate_plan_metadata(metadata)


@pytest.mark.parametrize(
    "key,value",
    [
        ("max_duration_seconds", True),
        ("max_duration_seconds", 0),
        ("dependencies", ["unknown"]),
        ("dependencies", ["S4-0"]),
        ("resources", ["repository", "repository"]),
        ("resources", [None]),
        ("kind", []),
    ],
)
def test_invalid_metadata_is_rejected(metadata, key, value):
    metadata["slices"][0][key] = value
    with pytest.raises(ValueError):
        policy.validate_plan_metadata(metadata)


def test_cli_returns_blocked_for_missing_receipt(repository, monkeypatch, capsys):
    monkeypatch.setattr(policy, "ROOT", repository)
    assert policy.main(["ready-for-followup", "--slice", "governance"]) == 1
    assert "contract_receipt_missing" in capsys.readouterr().err


def test_cli_contract_output_is_portable_and_lossless(repository, monkeypatch, capsys):
    contract = "# \u9879\u76ee\u5951\u7ea6\n"
    (repository / "AGENTS.md").write_bytes(contract.encode("utf-8"))
    monkeypatch.setattr(policy, "ROOT", repository)
    assert policy.main(["enter-slice", "--slice", "governance"]) == 0
    output = capsys.readouterr().out
    output.encode("ascii")
    assert json.loads(output)["contract_texts"]["AGENTS.md"] == contract


def test_direct_script_entry_validates_metadata():
    import sys

    result = subprocess.run(
        [sys.executable, str(policy.ROOT / "scripts/execution_policy.py"), "validate-plan"],
        cwd=policy.ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "no agent enforcement claim" in result.stdout


@pytest.mark.parametrize(
    "message",
    ["fix(governance): check commit syntax", "docs: explain limits", "feat(api)!: change contract"],
)
def test_conventional_commit_syntax_accepts_valid_subjects(message):
    policy.validate_commit_message(message)


@pytest.mark.parametrize(
    "message",
    ["", "plain subject", "Fix(api): wrong case", "fix(api): ", "fix(api): ok\nno blank"],
)
def test_commit_syntax_rejects_invalid_subject_or_body(message):
    with pytest.raises(ValueError):
        policy.validate_commit_message(message)


def test_coauthor_is_checked_only_when_explicitly_required():
    message = "fix(governance): check syntax"
    policy.validate_commit_message(message)
    with pytest.raises(ValueError, match="declared_coauthor"):
        policy.validate_commit_message(message, require_coauthor=True)
    policy.validate_commit_message(
        message + "\n\n" + policy.COAUTHOR_TRAILER, require_coauthor=True
    )
    with pytest.raises(ValueError, match="declared_coauthor"):
        policy.validate_commit_message(
            message + "\n\n" + policy.COAUTHOR_TRAILER + "\n\nLater prose",
            require_coauthor=True,
        )
    assert policy.COAUTHOR_TRAILER in (policy.ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_nonconventional_pushed_commit_blocks_followup(repository):
    policy.enter_slice(repository, "governance", [])
    policy.git(repository, "commit", "--allow-empty", "-m", "bad subject")
    policy.git(repository, "push", "origin", "HEAD")
    with pytest.raises(ValueError, match="conventional_commit"):
        policy.ready_for_followup(repository, "governance", [])


def test_commit_cli_checks_message_and_actual_head(repository, monkeypatch, capsys):
    monkeypatch.setattr(policy, "ROOT", repository)
    message = repository / ".local" / "message.txt"
    message.parent.mkdir()
    message.write_text("bad subject", encoding="utf-8")
    assert policy.main(["check-commit", "--message-file", str(message)]) == 1
    assert "conventional_commit" in capsys.readouterr().err
    message.write_text("docs: valid subject", encoding="utf-8")
    assert policy.main(["check-commit", "--message-file", str(message)]) == 0
    assert policy.main(["check-commit", "--message-file", str(message), "--require-coauthor"]) == 1
    assert policy.main(["check-commit"]) == 0
    assert "NOT_ASSESSED" in capsys.readouterr().out


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "module/.env.production",
        ".local/data.txt",
        "private/resume.txt",
        "user-data/profile.json",
        "tests/sensitive/input.txt",
        "secrets/key.txt",
        "config/credentials/data.txt",
        "config/credentials.json",
        "config/tokens.json",
        "module/tokens.css",
        "apps/web/src/styles/credentials.css",
        "config/secrets.yaml",
        "key.pem",
        "module/key.key",
        "settings.local",
        ".ENV",
    ],
)
def test_known_sensitive_paths_cannot_hide_behind_force_add(repository, path):
    target = repository / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("synthetic fixture, never a real secret", encoding="utf-8")
    policy.git(repository, "add", "-f", "--", path)
    with pytest.raises(ValueError, match="sensitive_paths_present") as exc:
        policy.check_sensitive_paths(repository, staged=True)
    assert path not in str(exc.value)
    assert policy.check_sensitive_paths(repository)["known_sensitive_paths"] == "PASS"


def test_example_paths_are_allowed_but_contents_are_not_assessed(repository):
    (repository / ".env.example").write_text("SYNTHETIC=example", encoding="utf-8")
    policy.git(repository, "add", ".env.example")
    result = policy.check_sensitive_paths(repository, staged=True)
    assert result["known_sensitive_paths"] == "PASS"
    assert result["contents_and_private_data"] == "NOT_ASSESSED"


def test_design_tokens_stylesheet_is_not_a_credential_file(repository):
    target = repository / "apps/web/src/styles/tokens.css"
    target.parent.mkdir(parents=True)
    target.write_text(":root { --color-primary: #155745; }\n", encoding="utf-8")
    policy.git(repository, "add", "--", target.relative_to(repository).as_posix())
    assert policy.check_sensitive_paths(repository, staged=True)["known_sensitive_paths"] == "PASS"


def test_committed_sensitive_path_blocks_followup_even_after_push(repository):
    policy.enter_slice(repository, "governance", [])
    (repository / ".env").write_text("SYNTHETIC=example", encoding="utf-8")
    policy.git(repository, "add", "-f", ".env")
    policy.git(repository, "commit", "-m", "test: synthetic forbidden path fixture")
    policy.git(repository, "push", "origin", "HEAD")
    with pytest.raises(ValueError, match="sensitive_paths_present"):
        policy.ready_for_followup(repository, "governance", [])
    policy.git(repository, "rm", ".env")
    assert policy.check_sensitive_paths(repository, staged=True)["known_sensitive_paths"] == "PASS"
    with pytest.raises(ValueError, match="sensitive_paths_present"):
        policy.check_sensitive_paths(repository)


def test_path_cli_reports_failure_without_disclosing_path(repository, monkeypatch, capsys):
    monkeypatch.setattr(policy, "ROOT", repository)
    (repository / ".env").write_text("SYNTHETIC=example", encoding="utf-8")
    policy.git(repository, "add", "-f", ".env")
    assert policy.main(["check-paths", "--staged"]) == 1
    output = capsys.readouterr()
    assert "sensitive_paths_present:1" in output.err
    assert ".env" not in output.err
    assert policy.main(["check-paths"]) == 0


@pytest.mark.parametrize("require_coauthor", [False, True])
@pytest.mark.parametrize("key", ["Co-authored-by", "Co-Authored-by", "co-authored-by"])
def test_coauthor_trailer_rejects_incorrect_case(key, require_coauthor):
    message = chr(10).join(
        ["fix(governance): check syntax", "", f"{key}: Claude Opus 5.5 <noreply@anthropic.com>"]
    )
    with pytest.raises(ValueError, match="coauthor_trailer_case_mismatch"):
        policy.validate_commit_message(message, require_coauthor=require_coauthor)


@pytest.mark.parametrize("require_coauthor", [False, True])
def test_coauthor_trailer_accepts_exact_user_spelling(require_coauthor):
    message = chr(10).join(
        [
            "fix(governance): check syntax",
            "",
            "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>",
        ]
    )
    policy.validate_commit_message(message, require_coauthor=require_coauthor)


def test_reviewed_design_token_stylesheet_is_not_a_credential(repository):
    path = "apps/web/src/styles/tokens.css"
    target = repository / path
    target.parent.mkdir(parents=True)
    target.write_text(":root { --paper: #fff; }", encoding="utf-8")
    policy.git(repository, "add", "--", path)
    assert policy.check_sensitive_paths(repository, staged=True)["known_sensitive_paths"] == "PASS"
    suspicious = repository / "config/tokens.css"
    suspicious.parent.mkdir()
    suspicious.write_text("synthetic-only", encoding="utf-8")
    policy.git(repository, "add", "--", "config/tokens.css")
    with pytest.raises(ValueError, match="sensitive_paths_present"):
        policy.check_sensitive_paths(repository, staged=True)
