"""Development mode's per-PR checks: lint, the changed feature's UI probes and the branch's own tests."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pr_checks", REPO / "scripts/pr_checks.py")
pr_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr_checks)

LINT = ["uv", "run", "ruff", "check", "."]


def test_docs_only_is_lint_only():
    assert pr_checks.plan(["AGENTS.md", "docs/platform-test-backlog.md"]) == [LINT]


def test_leaf_feature_runs_its_probes_and_the_branch_tests():
    assert pr_checks.plan(["src/gusset/app/mock_dialog.py", "tests/unit/test_pr_checks.py",
                           "tests/ui/test_mock_ui.py", "tests/live/test_live_scratchpad.py"]) == [
        LINT,
        ["uv", "run", "gusset-verify", "--only", "ui", "--pr-ui=test_mock_ui.py"],
        ["uv", "run", "pytest", "-q", "tests/unit/test_pr_checks.py"],
    ]


def test_shared_code_runs_every_probe_and_ci_edits_run_the_routing_tests():
    assert pr_checks.plan(["src/gusset/app/controller.py", ".github/ci/scope.py"]) == [
        LINT,
        ["uv", "run", "gusset-verify", "--only", "ui", "--pr-ui=*"],
        ["python3", "-m", "unittest", "discover", "-s", ".github/ci"],
    ]
