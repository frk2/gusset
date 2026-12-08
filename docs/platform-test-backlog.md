# Windows and macOS testing to do

Gusset is in development mode (AGENTS.md, "Development mode"): pull requests are checked locally on Linux only, with
lint and focused UI tests (no GitHub CI), and nothing is built, run or tested on Windows or macOS. Every pull request merged in this
mode adds a line here, so these checks can be run when development mode ends.

Each line: the PR number and title, then what to try on Windows and macOS (the feature, the UI to click through,
installers or packaging when they changed).

| PR | Title | Try on Windows and macOS |
|---|---|---|
| #121 | Development mode: local Linux checks only, no CI, no Windows or macOS | Nothing in the app changed (workflow triggers, docs, `scripts/pr_checks.py`). On Windows: `uv run python scripts/pr_checks.py --plan` prints the plan. |
