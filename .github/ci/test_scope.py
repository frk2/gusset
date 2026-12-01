import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scope import (
    ALL,
    BUILD_WHEEL,
    INSTALLERS,
    LINT,
    LINUX,
    UBUNTU,
    VERIFY,
    VERIFY_RUNNERS,
    WINDOWS,
    WINDOWS_RUNNER,
    path_scope,
)

QUICK = "geometry,provenance,unit"
PR_SHARED = (VERIFY, {UBUNTU: QUICK, WINDOWS_RUNNER: QUICK})
PR_DEPENDENCIES = (VERIFY | BUILD_WHEEL, PR_SHARED[1])


class PathsTest(unittest.TestCase):
    def test_paths(self):
        cases = {
            "README.md": set(),
            "docs/packaging.md": set(),
            ".claude/skills/gusset-verify/SKILL.md": set(),
            "CHANGELOG.md": VERIFY | LINUX,
            "LICENSE": ALL,
            "docs/licenses.md": ALL,
            "examples/catalog_demo/parts/bracket.py": ALL,
            "src/gusset/data/mechanics.toml": ALL,
            "src/gusset/app/viewer.py": ALL,
            "src/gusset/data/stock_oshcut.toml": ALL,
            "tests/fixtures/stock/stock_oshcut.toml": VERIFY,
            "tests/fixtures/stock_server.py": ALL,
            "tests/fixtures/stock/sources/oshcut_mcp.json": ALL,
            "src/gusset/verify/run.py": VERIFY,
            "tests/conftest.py": VERIFY,
            "tests/ui/test_vendor_browser.py": VERIFY,
            "scripts/catalog_index.py": VERIFY,
            "packaging/linux/build_deb.py": LINUX | {"lint"},
            "packaging/icons/gusset-256.png": LINUX | {"lint"},
            "packaging/icons/gusset-64.png": LINUX | {"lint"},
            "packaging/windows/gusset.iss": WINDOWS | {"lint"},
            "packaging/icons/gusset.ico": WINDOWS | {"lint"},
            "packaging/gusset.spec": INSTALLERS | {"lint"},
            "packaging/check_bundle.py": ALL,
            ".github/workflows/ci.yml": VERIFY,
            ".github/workflows/release.yml": INSTALLERS,
            ".github/workflows/ci-scope.yml": ALL,
            ".github/ci/scope.py": ALL,
            ".python-version": ALL,
            "uv.lock": ALL,
            "pyproject.toml": ALL,
            "new-config.toml": ALL,
            "scripts/install_desktop_launcher.py": LINT | {UBUNTU},
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(path_scope(path), expected)


class GitEventTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "CI Test")
        self.git("config", "user.email", "ci@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.project = self.root / "pyproject.toml"
        self.project.write_text('[project]\nname = "gusset"\n', encoding="utf-8")
        self.base = self.commit("README.md", "src/gusset/old.py")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, *files):
        for path in files:
            dest = self.root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("a", encoding="utf-8") as out:
                out.write(f"{path}\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "test changes")
        return self.git("rev-parse", "HEAD")

    def select(self, event, payload):
        event_file = self.root / ".git/event.json"
        output_file = self.root / ".git/outputs"
        event_file.write_text(json.dumps(payload), encoding="utf-8")
        output_file.write_text("", encoding="utf-8")
        cmd = [sys.executable, str(Path(__file__).with_name("scope.py").resolve())]
        env = dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_EVENT_PATH=str(event_file), GITHUB_OUTPUT=str(output_file))
        subprocess.check_output(cmd, cwd=self.root, env=env, text=True)
        outputs = dict(line.split("=", 1) for line in output_file.read_text(encoding="utf-8").splitlines())
        self.assertEqual(outputs.keys(), LINT | INSTALLERS | BUILD_WHEEL | {"verify_matrix"})
        matrix = json.loads(outputs.pop("verify_matrix"))
        runners = {row["os"]: row["pr_steps"] for row in matrix}
        self.assertEqual(list(runners), sorted(set(runners) & VERIFY_RUNNERS))
        self.assertEqual(len(runners), len(matrix))
        self.assertTrue(set(outputs.values()) <= {"true", "false"})
        jobs = set(runners) | {job for job, enabled in outputs.items() if enabled == "true"}
        if event == "pull_request":
            self.assertFalse(jobs & INSTALLERS)
            return jobs, runners
        self.assertTrue(all(value == "" for value in runners.values()))
        return jobs

    def pr(self, base=None, head=None):
        return self.select("pull_request", {"pull_request": {"base": {"sha": base or self.base}, "head": {"sha": head}}})

    def push(self, before=None):
        return self.select("push", {"ref": "refs/heads/main", "before": before or self.base})

    def test_pr_uses_the_test_merge_base_even_when_the_event_base_is_stale(self):
        self.git("switch", "-qc", "topic")
        pr_head = self.commit("README.md", "docs/a note\nwith newline.md", "packaging/windows/gusset.iss")
        self.git("switch", "-q", "main")
        self.commit("src/gusset/shared.py", "tests/ui/test_window.py", "uv.lock")
        self.git("merge", "--no-ff", "-qm", "test merge", "topic")
        self.assertEqual(self.pr(self.base, pr_head), (LINT | {WINDOWS_RUNNER}, {WINDOWS_RUNNER: ""}))

    def test_pr_does_not_use_the_first_parent_of_an_unrelated_merge(self):
        self.git("switch", "-qc", "topic")
        self.commit("docs/packaging.md")
        self.git("switch", "-q", "main")
        self.commit("src/gusset/shared.py")
        self.git("merge", "--no-ff", "-qm", "not the test merge", "topic")
        self.assertEqual(self.pr(self.base, self.git("rev-parse", "HEAD")), PR_SHARED)

    def test_main_push_compares_the_entire_range(self):
        self.commit("packaging/linux/build_deb.py")
        self.commit("packaging/windows/gusset.iss", "docs/packaging.md")
        self.assertEqual(self.push(), INSTALLERS | {"lint"})

    def test_python_only_change_tests_both_platforms_without_building(self):
        self.commit("src/gusset/app/viewer.py")
        self.assertEqual(self.pr(), PR_SHARED)
        self.assertEqual(self.push(), ALL)
        self.assertEqual(self.select("push", {"ref": "refs/tags/v0.6.0"}), ALL)

    def test_pr_builds_for_lockfile_or_python_pin_changes(self):
        lock_head = self.commit("uv.lock")
        self.assertEqual(self.pr(), PR_DEPENDENCIES)
        self.commit(".python-version")
        self.assertEqual(self.pr(lock_head), PR_DEPENDENCIES)
        self.assertEqual(self.push(lock_head), ALL)

    def test_pr_builds_for_dependency_config_changes(self):
        changes = [
            'dependencies = ["example>=2"]\n',
            'requires-python = ">=3.12"\n',
            '[project.optional-dependencies]\nextras = ["example"]\n',
            '[dependency-groups]\ndev = ["pytest"]\n',
            '[build-system]\nrequires = ["hatchling"]\n',
            '[tool.uv.sources]\nexample = { index = "local" }\n',
        ]
        base = self.base
        for change in changes:
            with self.subTest(change=change):
                with self.project.open("a", encoding="utf-8") as out:
                    out.write(change)
                head = self.commit()
                self.assertEqual(self.pr(base), PR_DEPENDENCIES)
                base = head

    def test_pr_skips_build_for_non_dependency_pyproject_edits(self):
        with self.project.open("a", encoding="utf-8") as out:
            out.write('description = "New description"\n[tool.ruff]\nline-length = 100\n')
        self.commit()
        self.assertEqual(self.pr(), PR_SHARED)

    def test_platform_only_package_change_does_not_select_other_platform(self):
        linux_head = self.commit("packaging/linux/build_deb.py")
        self.assertEqual(self.pr(), (LINT | {UBUNTU}, {UBUNTU: ""}))
        self.assertEqual(self.push(), LINT | LINUX)
        self.commit("packaging/windows/gusset.iss")
        self.assertEqual(self.pr(linux_head), (LINT | {WINDOWS_RUNNER}, {WINDOWS_RUNNER: ""}))
        self.assertEqual(self.push(linux_head), LINT | WINDOWS)
        self.assertEqual(self.pr(), (VERIFY, {UBUNTU: "", WINDOWS_RUNNER: ""}))

    def test_mixed_pr_only_smoke_tests_platform_with_source_changes(self):
        self.commit("scripts/install_desktop_launcher.py", "packaging/windows/gusset.iss")
        self.assertEqual(self.pr(), (VERIFY, {UBUNTU: QUICK, WINDOWS_RUNNER: ""}))

    def test_test_only_change_runs_edited_suites_without_installer(self):
        self.commit("tests/ui/test_window.py", "tests/gl/test_render.py", "tests/live/test_real.py")
        self.assertEqual(self.pr(), (VERIFY, dict.fromkeys(VERIFY_RUNNERS, "geometry,provenance,render,ui,unit")))
        self.assertEqual(self.push(), VERIFY)

    def test_release_workflow_change_selects_both_platforms_without_a_pr_installer(self):
        self.commit(".github/workflows/release.yml")
        self.assertEqual(self.pr(), (VERIFY_RUNNERS, dict.fromkeys(VERIFY_RUNNERS, "")))
        self.assertEqual(self.push(), INSTALLERS)

    def test_a_rename_counts_source_and_destination(self):
        self.git("mv", "src/gusset/old.py", "CLAUDE.md")
        self.commit()
        self.assertEqual(self.pr(), PR_SHARED)

    def test_a_deletion_counts(self):
        self.commit("packaging/windows/settings.iss")
        old_head = self.git("rev-parse", "HEAD")
        self.git("rm", "-q", "packaging/windows/settings.iss")
        self.commit()
        self.assertEqual(self.push(old_head), WINDOWS | {"lint"})

    def test_deleted_readme_is_a_missing_build_input(self):
        self.git("rm", "-q", "README.md")
        self.commit()
        self.assertEqual(self.pr(), PR_SHARED)
        self.assertEqual(self.push(), ALL)

    def test_missing_baseline_and_full_release_triggers(self):
        self.assertEqual(self.pr("bogus"), PR_SHARED)
        self.assertEqual(self.pr("a" * 40), PR_SHARED)
        self.assertEqual(self.push("0" * 40), ALL)
        self.assertEqual(self.select("push", {"ref": "refs/tags/v0.6.0"}), ALL)
        self.assertEqual(self.select("workflow_dispatch", {}), ALL)

    def test_no_changed_files(self):
        self.assertEqual(self.push(), set())
