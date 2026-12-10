"""The Windows and macOS testing to do (docs/platform-test-backlog/): every entry as one list, or a check of them.

Each pull request merged in development mode adds its own file, `docs/platform-test-backlog/<PR number>.md`, whose
first line is `# #<number> <title>` and whose text after it says what to try on Windows and macOS. One file per pull
request means pull requests merged in a row never conflict on the backlog.

    python3 scripts/platform_backlog.py                # print the list, oldest PR first
    python3 scripts/platform_backlog.py --todo macos   # only the entries not yet done on macOS (or windows)
    python3 scripts/platform_backlog.py --check        # check every entry; exit 1 on a malformed one

An entry checked on a platform says so under a heading of its own, `## Windows: done` or `## macOS: done`, with what
ran and what it showed.
"""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKLOG = ROOT / "docs" / "platform-test-backlog"
HEADING = re.compile(r"# #(\d+) (\S.*)")
DONE = re.compile(r"^## (Windows|macOS): done\b", re.MULTILINE)
PLATFORMS = {"windows": "Windows", "macos": "macOS"}


@dataclass(frozen=True)
class Entry:
    number: int
    title: str
    body: str

    @property
    def done(self) -> set[str]:
        """The platforms the entry was checked on (its `## Windows: done` and `## macOS: done` headings)."""
        return set(DONE.findall(self.body))


def read_entry(path: Path) -> Entry:
    """One PR's entry; ValueError says what is wrong with it."""
    if not re.fullmatch(r"\d+\.md", path.name):
        raise ValueError(f"{path.name}: name it <PR number>.md")
    first, _, body = path.read_text(encoding="utf-8").partition("\n")
    match = HEADING.fullmatch(first.strip())
    if not match:
        raise ValueError(f"{path.name}: the first line must be '# #<number> <title>'")
    if int(match[1]) != int(path.stem):
        raise ValueError(f"{path.name}: its heading names #{match[1]}")
    if not body.strip():
        raise ValueError(f"{path.name}: say what to try on Windows and macOS under the heading")
    return Entry(int(match[1]), match[2].strip(), body.strip())


def entries(folder: Path = BACKLOG) -> tuple[list[Entry], list[str]]:
    """Every entry, oldest PR first, and the problems of the malformed ones."""
    found, problems = [], []
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        try:
            found.append(read_entry(path))
        except ValueError as error:
            problems.append(str(error))
    return sorted(found, key=lambda e: e.number), problems


def render(found: list[Entry], todo: str | None = None) -> str:
    if todo:
        lines = [f"# {todo} testing to do", "",
                 f"{len(found)} pull requests merged in development mode are not yet checked on {todo} "
                 "(docs/platform-test-backlog/README.md).", ""]
    else:
        lines = ["# Windows and macOS testing to do", "",
                 f"{len(found)} pull requests merged in development mode skipped Windows and macOS "
                 "(docs/platform-test-backlog/README.md).", ""]
    for entry in found:
        lines += [f"## #{entry.number} {entry.title}", "", entry.body, ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only check the entries")
    parser.add_argument("--todo", choices=sorted(PLATFORMS), help="only the entries not yet done on this platform")
    args = parser.parse_args(argv)
    found, problems = entries()
    if args.todo:
        found = [e for e in found if PLATFORMS[args.todo] not in e.done]
    for problem in problems:
        print(f"platform backlog: {problem}", file=sys.stderr)
    if args.check:
        if not problems:
            print(f"platform backlog: {len(found)} entries, all well formed")
    else:
        sys.stdout.reconfigure(encoding="utf-8")  # the entries hold ⌘, ⚠ and ∥; a Windows console is cp1252
        sys.stdout.write(render(found, PLATFORMS[args.todo] if args.todo else None))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
