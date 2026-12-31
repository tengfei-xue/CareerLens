from scripts import check_handoff


def test_status_buckets_keep_index_worktree_and_untracked_separate():
    buckets = check_handoff.status_buckets(
        [
            "M  staged.md",
            " m unstaged.md",
            "MM both.md",
            "?? new.txt",
        ]
    )

    assert buckets == {
        "staged": ["both.md", "staged.md"],
        "unstaged": ["both.md", "unstaged.md"],
        "untracked": ["new.txt"],
    }


def test_strict_evidence_requires_closeout_fields(monkeypatch):
    state = {"task_status": "completed"}

    assert check_handoff.evidence_conflicts(state, "head") == [
        "closeout evidence missing: evidence_command, evidence_commit, evidence_exit_code, qa_status"
    ]


def test_strict_evidence_binds_commit_and_exit_code(monkeypatch):
    state = {
        "task_status": "completed_with_follow_up",
        "qa_status": "PASS_WITH_FOLLOW_UP",
        "evidence_commit": "abc123",
        "evidence_command": "pytest tests/test_example.py -q",
        "evidence_exit_code": "1",
    }
    monkeypatch.setattr(check_handoff, "run_git", lambda *args: "different-head")

    assert check_handoff.evidence_conflicts(state, "actual-head") == [
        "evidence commit differs: recorded=abc123 actual=actual-head",
        "evidence exit code is not zero: 1",
    ]
