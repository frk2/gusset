"""Development mode's per-PR checks: lint, the changed feature's UI probes and the branch's own tests."""

import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pr_checks", REPO / "scripts/pr_checks.py")
pr_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr_checks)

LINT = ("lint", ["uv", "run", "ruff", "check", "."])
OUT = "--out=.gusset-verify/pr-checks"
VIEWPORT = ("test_gl_contexts.py,test_ground_grid_ui.py,test_hover.py,test_render_view_screen.py,test_startup_ui.py,test_view_glide.py,test_window.py")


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
        ("tests", [*pr_checks.PYTEST, "--junitxml=.gusset-verify/pr-checks/junit-tests.xml",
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
    assert pr_checks.plan(["AGENTS.md"], all_probes=True) == [
        LINT, ui("*"), ("tests", [*pr_checks.PYTEST, "--junitxml=.gusset-verify/pr-checks/junit-tests.xml",
                                 "tests/agent/test_interference_card.py"]),
    ]
    assert pr_checks.plan(["tests/ui/helpers.py"]) == [LINT, ui("*")]


def test_a_rerun_repeats_only_what_failed():
    state = {"ui": ["tests/ui/test_window.py::test_layout_a_regions"], "tests": ["tests/unit/test_x.py::test_y"],
             "ci": False}
    assert pr_checks.rerun_plan(state) == [
        LINT,
        ("rerun", [*pr_checks.PYTEST,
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


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux PR supervisor")
def test_native_stall_keeps_previous_failures_and_runs_remaining_probes(tmp_path, capsys):
    from gusset.verify.probes import run_probes
    from gusset.verify.run import junit_counts

    # PyDLL holds the GIL throughout the C call. A pytest timeout handler can't run.
    path = tmp_path / "test_stall.py"
    path.write_text("""
import ctypes
import pytest

@pytest.mark.pr_ui
@pytest.mark.parametrize("index", [0, 1, 2])
def test_probe(index):
    with open("order", "a") as f:
        print(index, file=f)
    if index == 1:
        print("last output", flush=True)
        ctypes.PyDLL(None).sleep(15)
    assert index != 0
""")
    xml = tmp_path / "results.xml"
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    assert run_probes(["-q"], [path.name], tmp_path, env, xml, tmp_path / "run.log", limit=0.5) == 1
    assert "test_stall.py::test_probe[1] timed out" in capsys.readouterr().out
    assert (tmp_path / "order").read_text().splitlines() == ["0", "1", "2"]
    counts = junit_counts(xml)
    assert [c["status"] for c in counts["cases"]] == ["failed", "failed", "passed"]
    assert counts["tests"] == 3 and counts["errors"] == counts["failures"] == 1
    diagnostic, = tmp_path.glob("stall-*")
    assert "test_probe" in (diagnostic / "python.log").read_text()
    assert "last output" in (diagnostic / "output.log").read_text()
    assert (diagnostic / "native.log").stat().st_size


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux PR supervisor")
@pytest.mark.parametrize("sig", [signal.SIGTERM, 9])
def test_cancelling_supervisor_stops_its_private_worker(tmp_path, sig):
    path = tmp_path / "test_cancel.py"
    path.write_text(f"""
import os
import time
from pathlib import Path

def test_cancel():
    Path("worker").write_text(str(os.getpid()))
    os.kill(os.getppid(), {int(sig)})
    time.sleep(5)
""")
    result = subprocess.run(
        [sys.executable, "-m", "gusset.verify.probes", "--junitxml=results.xml", path.name],
        cwd=tmp_path, env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"),
    )
    assert result.returncode == (128 + sig if sig == signal.SIGTERM else -sig)
    worker = Path("/proc", (tmp_path / "worker").read_text(), "stat")
    deadline = time.monotonic() + 2
    while worker.exists():
        try:
            if worker.read_text().split()[2] == "Z":  # orphan waiting to be reaped
                break
        except FileNotFoundError:
            break
        assert time.monotonic() < deadline, "probe worker survived its supervisor"
        time.sleep(0.01)


def test_renderer_choice_is_local_to_the_checks(monkeypatch):
    monkeypatch.setenv("QT_WIDGETS_RHI", "1")
    monkeypatch.setenv("QT_WIDGETS_RHI_BACKEND", "opengl")
    monkeypatch.setenv("__GLX_VENDOR_LIBRARY_NAME", "nvidia")
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--other")
    host = pr_checks.check_env(False)
    assert host["__GLX_VENDOR_LIBRARY_NAME"] == "nvidia"
    assert "QT_WIDGETS_RHI" not in host and "QT_WIDGETS_RHI_BACKEND" not in host
    software = pr_checks.check_env(True)
    assert software["__GLX_VENDOR_LIBRARY_NAME"] == "mesa" and software["LIBGL_ALWAYS_SOFTWARE"] == "1"
    assert software["QTWEBENGINE_CHROMIUM_FLAGS"] == "--other --disable-gpu"
    assert os.environ["__GLX_VENDOR_LIBRARY_NAME"] == "nvidia"
