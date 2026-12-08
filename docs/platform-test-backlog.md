# Windows and macOS testing to do

Gusset is in development mode (AGENTS.md, "Development mode"): pull requests are checked locally on Linux only, with
lint and focused UI tests (no GitHub CI), and nothing is built, run or tested on Windows or macOS. Every pull request merged in this
mode adds a line here, so these checks can be run when development mode ends.

Each line: the PR number and title, then what to try on Windows and macOS (the feature, the UI to click through,
installers or packaging when they changed).

| PR | Title | Try on Windows and macOS |
|---|---|---|
| #121 | Development mode: local Linux checks only, no CI, no Windows or macOS | Nothing in the app changed (workflow triggers, docs, `scripts/pr_checks.py`). On Windows: `uv run python scripts/pr_checks.py --plan` prints the plan. |
| #122 | References: dots for points, a chain as one line, the chain's own vertices snap, a REFERENCES tree section, unnamed references untagged | Points, line ends and part point datums draw as dots and the Origin as a ringed dot (a user-defined OCCT marker bitmap: check it shows, round, on Windows' and macOS' OpenGL). Draw a Line chain that clicks one of its own earlier points (it snaps and joins); click a segment: the whole chain lights and its one tree row selects; Delete removes it whole, Undo brings it back. Add a Point with an empty name: no tag; Name… gives it one. |
| #123 | Subtle highlights: hover, snap and pick in the thing's own colour, a little brighter | In both themes: hover a part, a face and an edge (Faces/Edges filters), select a part; hover and click a datum, reference, dimension, constraint and joint glyph; in the Dimension and Measure tools hover a vertex, centre and face and pick two; in Point/Axis/Plane hover and pick a primary plane; in Line, snap to a vertex and an edge. Each should light in its own colour a little brighter, never yellow or orange, and a selected part must stay visible against the light viewport. On a GPU (PBR) check a face hover is still visible. |
| #124 | Faster PR checks: narrower routing, a spare kernel worker in tests, `--failed` reruns | Nothing in the app changed (test fixtures, CI routing, `scripts/pr_checks.py`). On Windows and macOS: run a few UI probes with the spare worker (`uv run pytest tests/ui/test_window.py -m pr_ui`), and with `GUSSET_TEST_SPARE_KERNEL=0`; `uv run python scripts/pr_checks.py --plan`. |
| #125 | No agent starts after the window closed (a late CLI status left CLI processes running) | Open a project and close the window at once, before the agent panel shows the CLI's status: no `claude` process is left running (Task Manager / Activity Monitor), and the app quits cleanly. Run `uv run pytest tests/ui/test_gl_contexts.py tests/ui/test_hover.py tests/ui/test_window.py -m pr_ui`. |
| #126 | Constraints and dimensions apart: three tree sections, unnamed constraints as their symbol, a click lights what a constraint relates, solid reference lines | The model tree shows REFERENCES, DIMENSIONS and CONSTRAINTS. Add a constraint from the selection bar (its name is `<kind>_N`): the viewport shows its symbol alone (check ∥ ⊥ ◎ ≡ ⇋ render in the tag font on Windows and macOS), with no leader. Click its badge, then its row: the two references or datums light as selected, and a constraint on a part's face or edge tints it over the part. A floating reference line is solid. |
