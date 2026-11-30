"""Select expensive CI jobs from the Git diff, without installing Gusset."""

import json
import os
import subprocess
from pathlib import Path

UBUNTU = "ubuntu-latest"
VERIFY_RUNNERS = frozenset({UBUNTU, "windows-latest"})
LINT = frozenset({"lint"})
VERIFY = LINT | VERIFY_RUNNERS
LINUX = frozenset({"linux"})
WINDOWS = frozenset({"windows"})
INSTALLERS = LINUX | WINDOWS
ALL = VERIFY | INSTALLERS


def path_scope(path: str, *, pull_request: bool = False) -> frozenset[str]:
    # Shared inputs get Ubuntu feedback on PRs. Main still verifies both
    # platforms, and release tags/manual runs still build both installers.
    verify = LINT | {UBUNTU} if pull_request else VERIFY
    installers = LINUX if pull_request else INSTALLERS
    shared = verify | installers

    # These are direct inputs to the installers and to tests/unit/test_runtime.py.
    if path in {"LICENSE", "docs/licenses.md", "packaging/check_bundle.py", "packaging/entry.py", "packaging/licenses.py"}:
        return shared
    if path == "CHANGELOG.md":  # also shipped in the .deb
        return verify | LINUX

    if path in {"AGENTS.md", "CLAUDE.md", "README.md"} or (
        path.startswith(("docs/", ".claude/skills/")) and path.endswith(".md")
    ):
        return frozenset()

    if path == ".github/workflows/release.yml":  # defines both platform-specific installer jobs
        return INSTALLERS
    # the installed-app smoke test downloads every maker's stock from this local stand-in of the makers' sources
    if path == "tests/fixtures/stock_server.py" or path.startswith(
            ("tests/fixtures/stock/sources/", "tests/fixtures/makers/sendcutsend/")):
        return shared
    if path == ".github/workflows/ci.yml" or path.startswith(("tests/", "scripts/", "src/gusset/verify/")):
        return verify
    if path.startswith("src/gusset/data/stock_") and path.endswith(".toml"):  # never shipped: the bundle check fails
        return shared

    if path.startswith("packaging/windows/") or path == "packaging/icons/gusset.ico":
        return WINDOWS | LINT
    if path.startswith("packaging/linux/") or path in {
        f"packaging/icons/gusset-{size}.png" for size in (16, 24, 48, 128, 256)
    }:
        return LINUX | LINT
    if path.startswith("packaging/"):
        return installers | LINT

    # App code/data, bundled examples, dependency and Python pins, CI routing,
    # and anything new that hasn't been classified yet are shared by default.
    return shared


def changed_paths(base: str) -> list[str]:
    # A rename is a deletion and an addition: both paths can affect coverage.
    diff = subprocess.check_output(
        ["git", "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--"],
        stderr=subprocess.PIPE,
    )
    return [os.fsdecode(path) for path in diff.split(b"\0") if path]


def event_scope(event: str, payload: dict) -> frozenset[str]:
    if event == "pull_request":
        # checkout uses GitHub's test merge commit on PRs. Compare the tested
        # tree with the PR base, so changes already on the base don't count.
        base = payload.get("pull_request", {}).get("base", {}).get("sha")
    elif event == "push" and payload.get("ref") == "refs/heads/main":
        base = payload.get("before")
    else:  # tag builds, manual builds and any new trigger always run in full
        return ALL

    if not isinstance(base, str) or len(base) != 40 or any(c not in "0123456789abcdef" for c in base):
        print("Missing or invalid comparison base. Running all checks.")
        return ALL
    try:
        paths = changed_paths(base)
    except subprocess.CalledProcessError:
        print("Comparison base or diff unavailable. Running all checks.")
        return ALL
    if "README.md" in paths:
        # Prose edits are docs-only, but Hatch reads this file as project metadata.
        try:
            Path("README.md").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            print("README.md is missing or unreadable as build metadata. Running all checks.")
            return ALL
    return frozenset().union(*(path_scope(path, pull_request=event == "pull_request") for path in paths))


def main() -> None:
    event = os.environ["GITHUB_EVENT_NAME"]
    try:
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("GitHub event payload unreadable. Running all checks.")
        scope = ALL
    else:
        scope = event_scope(event, payload)
    outputs = "".join(f"{job}={str(job in scope).lower()}\n" for job in sorted(LINT | INSTALLERS))
    outputs += f"verify_os={json.dumps(sorted(scope & VERIFY_RUNNERS))}\n"
    print(outputs, end="")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
        out.write(outputs)


if __name__ == "__main__":
    main()
