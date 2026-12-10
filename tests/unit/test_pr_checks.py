"""Development mode's per-PR checks: lint, the changed feature's UI probes and the branch's own tests."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pr_checks", REPO / "scripts/pr_checks.py")
pr_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr_checks)

LINT = ("lint", ["uv", "run", "ruff", "check", "."])
OUT = "--out=.gusset-verify/pr-checks"
VIEWPORT = ("test_gl_contexts.py,test_hover.py,test_render_view_screen.py,test_startup_ui.py,test_view_glide.py,test_window.py")


def ui(modules: str) -> tuple[str, list[str]]:
    return "ui", ["uv", "run", "gusset-verify", "--only", "ui", f"--pr-ui={modules}", OUT]


def test_docs_only_is_lint_only():
    assert pr_checks.plan(["AGENTS.md", "docs/design.md"]) == [LINT]


def test_a_backlog_entry_adds_the_backlog_check():
    backlog = ("backlog", ["python3", "scripts/platform_backlog.py", "--check"])
    assert pr_checks.plan(["AGENTS.md", "docs/platform-test-backlog/142.md"]) == [LINT, backlog]
    assert pr_checks.adds_backlog_entry(["src/gusset/app/window.py", "docs/platform-test-backlog/142.md"])
    assert not pr_checks.adds_backlog_entry(["src/gusset/app/window.py", "docs/platform-test-backlog/README.md"])
    assert pr_checks.rerun_plan({"ui": [], "tests": [], "ci": False, "backlog": True}) == [LINT, backlog]


def test_leaf_feature_runs_its_probes_and_the_branch_tests():
    assert pr_checks.plan(["src/gusset/app/mock_dialog.py", "tests/unit/test_pr_checks.py",
                           "tests/ui/test_mock_ui.py", "tests/live/test_live_scratchpad.py"]) == [
        LINT,
        ui("test_mock_ui.py"),
        ("tests", ["uv", "run", "pytest", "-q", "--junitxml=.gusset-verify/pr-checks/junit-tests.xml",
                   "tests/unit/test_pr_checks.py"]),
    ]


def test_window_and_controller_run_the_viewport_probes_and_ci_edits_only_the_routing_tests():
    assert pr_checks.plan(["src/gusset/app/controller.py", "src/gusset/app/window.py", "src/gusset/app/theme.py",
                           ".github/ci/ui_scope.py"]) == [
        LINT,
        ui(VIEWPORT),
        ("ci", ["python3", "-m", "unittest", "discover", "-s", ".github/ci"]),
    ]


def test_all_probes_on_request_and_for_a_shared_test_helper():
    assert pr_checks.plan(["AGENTS.md"], all_probes=True) == [LINT, ui("*")]
    assert pr_checks.plan(["tests/ui/helpers.py"]) == [LINT, ui("*")]


def test_a_rerun_repeats_only_what_failed():
    state = {"ui": ["tests/ui/test_window.py::test_layout_a_regions"], "tests": ["tests/unit/test_x.py::test_y"],
             "ci": False}
    assert pr_checks.rerun_plan(state) == [
        LINT,
        ("rerun", ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider",
                   "--junitxml=.gusset-verify/pr-checks/junit-rerun.xml",
                   "tests/ui/test_window.py::test_layout_a_regions", "tests/unit/test_x.py::test_y"]),
    ]
    assert pr_checks.rerun_plan({"ui": [], "tests": [], "ci": True})[1][0] == "ci"
    assert pr_checks.rerun_plan({"ui": [], "tests": [], "ci": False}) == [LINT]


def test_failed_node_ids_from_junit(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite name="pytest">'
        '<testcase classname="tests.ui.test_window" name="test_ok"/>'
        '<testcase classname="tests.ui.test_render_view_screen" name="test_render[task diff]">'
        '<failure message="boom"/></testcase>'
        '<testcase classname="tests.unit.test_pr_checks.TestGroup" name="test_x"><error message="e"/></testcase>'
        '<testcase classname="tests.ui.test_window" name="test_skip"><skipped/></testcase>'
        "</testsuite></testsuites>", encoding="utf-8")
    assert pr_checks.failed_nodes(junit) == [
        "tests/ui/test_render_view_screen.py::test_render[task diff]",
        "tests/unit/test_pr_checks.py::TestGroup::test_x",
    ]
    assert pr_checks.failed_nodes(tmp_path / "missing.xml") == []
