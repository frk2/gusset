# Gusset: notes for agents and contributors

Gusset is an agent-first CAD on build123d: a PySide6 desktop app with an OCCT
viewer, a kernel worker process that runs part scripts, and an agent loop
that drives the user's own Claude Code CLI with Gusset's MCP tools. The spec
is `docs/design.md`; read it before changing behaviour.

## Development mode (since 2026-12-08)

Gusset is in development mode: pull requests should be fast. Per PR:

- Run only lint and very focused UI tests: `xvfb-run -a -s "-screen 0 1920x1080x24" uv run python
  scripts/pr_checks.py` runs `ruff check .`, the short `pr_ui` probes of the UI modules mapped to the files the
  branch changes (the same routing as PR CI, `.github/ci/ui_scope.py`), the test files the branch itself adds or
  edits, and the CI routing tests when `.github/` changes (`--plan` prints the commands). The window, controller,
  theme, kernel and project model select only the viewport probes; `--all-probes` runs every probe. After a
  failure, `--failed` repeats lint and only what failed (by name); run the whole checks once more before you push.
  Linux uses the host GL driver by default. Pass `--software` for Mesa. A `pr_ui` probe has 45 seconds
  including setup and teardown. On a stall the runner names it, saves the last output, Python frames, a native
  trace (install `eu-stack` or `gdb`) and an Xvfb screenshot in `.gusset-verify/pr-checks/stall-*/`, then
  continues with the next probe. Keep those diagnostics private. Use `--failed` to repeat stalled probes too.
  Add or mark a `pr_ui` probe for the behaviour you changed, and map a new module in `ui_scope.py`. A full
  `gusset-verify`, other suites and geometry goldens are not per-PR checks now: run them only when the change is
  in their area and a probe cannot show it, or when asked.
- Only local Linux checks: no GitHub CI. The CI workflow runs only when started by hand and the Release workflow
  only on a `v*` tag or by hand, so nothing runs on a pull request or a push to `main`. Don't start a workflow
  (`gh workflow run`) or wait for `gh pr checks`. Don't put `[skip ci]` in PR titles or commits.
- No Windows or macOS builds, runs or tests of any kind: no `toastty-win-run`, no Tiger VM, no toastty-mini,
  no installers.
- Every PR adds its own file to the platform test backlog, `docs/platform-test-backlog/<PR number>.md`: first
  line `# #<number> <title>`, then what to try on Windows and macOS (open the PR first to learn its number). Never
  edit another PR's file or a shared list: one file per PR keeps PRs merged in a row from conflicting.
  `python3 scripts/platform_backlog.py` prints the whole list (`--check` checks the entries; `pr_checks.py` runs it
  when the branch adds one, and reminds you when it has none). Leaving development mode means running those
  checks, deleting the entries, and restoring the `push` and `pull_request` triggers in `.github/workflows/ci.yml`
  and `release.yml` (their comments say what).

The rest of this file describes the full checks; where it says what a PR runs, development mode wins.

## Setup

- Python 3.12 (pinned in `.python-version`), managed with [uv](https://docs.astral.sh/uv/).
  The lock file is `uv.lock`; use `uv sync --locked`.
- `uv sync` installs build123d 0.13 (OCP 8 / OCCT 8 with AIS, V3d, OpenGl), PySide6 Essentials,
  bd_warehouse, the MCP SDK (2.x), gmsh and scikit-fem (bridge stiffness), PySide6-WebEngine (an agentic
  catalog's background browser, McMaster-Carr's session), mcmaster-cli (McMaster-Carr's search, prices and STEP;
  from GitHub, `[tool.uv.sources]`, without its Playwright extra) and keyring (vendor credentials). On Linux gmsh needs libGLU, libXcursor,
  libXft and libXinerama; Qt WebEngine needs libnss3 and the X11 libraries in `.github/workflows/ci.yml`.
- OCCT is 8.0.1 with two Boolean fixes on Linux x86_64, Windows and Intel macOS:
  `cadquery-ocp-novtk==8.0.1.1.0+frk2.6289747`, wheels from the frk2/OCCT release in `[tool.uv.sources]`
  (Apple silicon keeps PyPI's build: no arm64 wheel yet). Keep the exact
  `+frk2` version: a plain `==8.0.1.1.0` resolves to PyPI's unpatched wheel. The diff against OCCT `V8_0_1` is
  `packaging/source/`, shipped in the installers (OCCT is LGPL-2.1). Interference is OCCT's Common alone
  (`interference.apart` only skips a pair whose faces' boxes never meet and neither is inside the other,
  `meshes_apart` one whose coarse meshes never come near, and `near` gives Common only the solids that come near;
  many pairs not known yet run in worker processes, `kernel/pairpool.py`, with the same results).

## Run

```bash
uv run gusset examples/demo_bracket        # the app
uv run python -m gusset.render examples/demo_bracket --out view.png   # offscreen render
uv run python -m gusset.validate examples/demo_bracket --build        # provenance check
uv run gusset-mcp                          # MCP server alone (uses GUSSET_PROJECT or cwd)
uv run --group package python packaging/build.py   # the installed (frozen) app in dist/gusset
```

Installers (Windows Inno Setup, Ubuntu .deb and AppImage), the release workflow and the frozen app's rules:
`docs/packaging.md`. Licenses of everything the installers ship: `docs/licenses.md`.

On Linux the app uses Qt's xcb platform (OCCT renders into an X11 window), so
under Wayland it runs through XWayland. Gusset skips native Wayland entries in
`QT_QPA_PLATFORM` and keeps other overrides.

## Test and verify

- `uv run pytest tests/unit tests/assembly` - fast, no OpenGL.
- `uv run gusset-verify` - every check plus an evidence report in `.gusset-verify/<timestamp>/`.
  Add `--gpu` on a machine with a GPU and `--live` to run a real agent turn over the signed-in
  Claude Code subscription. See `.claude/skills/gusset-verify/SKILL.md`.
- Linux without a display: `xvfb-run -a -s "-screen 0 1920x1080x24" uv run gusset-verify`.
- Xvfb has no window manager, so nothing activates a shown window, and Qt runs a window's shortcuts only in the
  active window. `tests/ui/helpers.py`'s `open_window` activates it (`activate`), so a probe's key press runs
  the window's shortcuts as on a desktop: press the real key, never call its handler (`w._escape()`). Activate
  again after another top-level window (a dialog) had the focus.
- `uv run gusset-verify --only package --package` - the frozen build's smoke test and bundle check (Linux;
  builds dist/gusset with `uv sync --group package` when missing).
- `uv run ruff check .` - lint.
- Geometry goldens live in `tests/golden/`; after an intended change regenerate with
  `GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry` and say so in the PR.
- `uv run python scripts/pr_checks.py` - a PR's checks in development mode (above).
- PR CI (off in development mode) runs focused tests from the checkout for app or test changes on the affected
  platforms.
  It builds a Python wheel only when dependency inputs change and never builds installers.
  Full `gusset-verify` and affected installer builds run on `main`; tags and manual release runs always build both
  installers. See `docs/packaging.md` for the routing. Run
  `python3 -m unittest discover -s .github/ci -v` after editing it. The `gpu` and `live` checks
  run only on a workstation.

## Layout

```
src/gusset/
  provenance.py     made()/SheetMetal/Tube/Machined/Turned/Printed/Cast, mock(), component.toml schema
  mocks.py          mock parts (source not decided): new_mock at attach points, mocks, lock_mock to a component
  modify.py         modified bought parts (a bought part machined or turned to fit): modify_bought, refused until
                    the user allowed it (tasks.py's modify card, or their Modify…); the builder is
                    processes/modified.py
  processes/        builders per process (sheet, tube, machined, turned, printed, cast), DFM rules, data loader, made
                    parts from a STEP file (imported.py: PART.imported, DFM on the file's geometry), a STEP import's
                    rebuild from first principles, checked against the STEP (rebuild.py, data/rebuild.toml)
  data/             DFM limits: materials, makers (makers.toml), JLCCNC's curated sheet limits (jlccnc.toml; no
                    maker's stock ships), Homegrown machine templates (machines.toml), factors, PEM, tools,
                    threads, bars, printers, casting; mechanics (density, E) and bridge defaults (load, processes, screws);
                    viewer finishes (appearance.toml)
  makers/           manufacturers: the Maker interface (base.py), registry (built-ins + entry points), Homegrown
                    shops (homegrown.py), makers the user had the agent add (added.py: validate, stage in a task,
                    added.toml, maker_page), compare_makers (compare.py), every maker's stock downloaded on the
                    user's machine (stock/: one StockSource per maker, the HTTP client, state, refresh), live
                    checks, quotes and carts (live.py: opt-in, cache, the one HTTP request; oshcut_api.py,
                    rmfg_api.py, arthan_api.py), REST or MCP per maker and the makers' MCP servers in the user's agent
                    CLIs (mcp.py), service tools (tools.py), CLI (python -m gusset.makers)
scripts/stock_snapshot.py refreshes the test snapshots in tests/fixtures/stock/ from the makers (run by hand)
scripts/catalog_index.py regenerates data/catalog_index.json from bd_warehouse's size tables
scripts/pr_checks.py runs a PR's checks in development mode (lint, focused UI probes, the branch's tests)
scripts/platform_backlog.py prints the Windows and macOS testing to do (docs/platform-test-backlog/, one file per PR)
scripts/website.py packages website/ as an EmptyOS static Thing (what ./emptyos-package runs)
  skills.py         the user's own agent skills (<config>/skills, user:<name>, every project): validated, never a
                    built-in's name (Gusset's skills take precedence), staged in a task and saved on Approve, the
                    one --plugin-dir with Gusset's plugin and the user's (agent_plugin_dir); Settings → Skills is
                    app/skills_dialog.py
  project.py        project folder format (and staging overlays), static part-header checks
  part_thumbnails.py the model tree's image of each part: its cache key and path (by BREP hash and finish), the kernel's
                    render (catalog/thumbnail.py's rasterizer); app/tree_thumbs.py fetches them off the UI thread
  history.py        project history: undoable steps over several files, byte-for-byte
  versions.py       part versions: each part's BREP per change, linked to its history step (task or edit)
  partdiff.py       the part diff (kernel): added and removed regions, round features, change groups, notes matched
  taskdiff.py       the whole-task diff: the assembly's changes (joints, fasteners, instances added, removed, moved),
                    their note numbers, the viewer's spec of every part a task touched
  scratchpad.py     what an agent shows (the code's name only): a task's Diff (its staged changes, shown as a diff)
                    and the Show me's of the agent's `show_me` tool (notes, dimensions) checked against the model,
                    released with the task; agents' skills, prompts and tools never say scratchpad
  showme_geometry.py a Show me's refs as world shapes and the dimensions Gusset measures between them (OCP only)
  tasks.py          agent tasks: a change staged in a sandbox copy, proposed with notes, applied as one step; several
                    open at once, each with its own task agent; the agent's part cards and ready card
  import_review.py  the cards' data from Gusset's: stock rows, the materials a maker offers that fit a part, the
                    verified corner repair of a machined STEP import (repair_options)
  bridge/           bridge context (context.py), part templates (templates.py), FE stiffness (stiffness.py,
                    kernel only, load cases from data/bridge.toml), propose/apply tools (tools.py)
  catalog/          the catalog: index (index.py, data/catalog.toml + catalog_index.json), search, Gusset's
                    generators incl. ISO 15 bearings and the kernel build (generators.py, build.py), the result
                    images (images.py: cache, memory, the guarded image fetch; thumbnail.py: the kernel's render), STEP
                    import (stepfile.py), My library (library.py), service tools (tools.py); catalogs
                    (sources.py: data/catalogs/*.toml and the user's <config>/catalogs), agentic catalogs' search
                    agent (agentic.py), its background browser (browser_server.py) and robots.txt (robots.py), a
                    vendor catalog's search (vendor_search.py: McMaster-Carr's own search on Enter, cached in memory)
  webguard.py       what Gusset's Qt WebEngine browsers share: the tests' rewrites and McMaster guard
  vendors/          vendor addons: the Vendor interface (base.py), registry (built-ins + entry points),
                    settings (keyring), McMaster-Carr (mcmaster.py: mcmaster-cli; its session from Qt WebEngine in a
                    child process, mcmaster_session.py), tools.py
  assembly/         assembly.py model (model.py), joint frames (frames.py, library.py), pose math (pose.py),
                    solver and checks (solve.py, kernel only), datums, dimensions and constraints measured
                    (annotations.py, kernel only, data/annotations.toml; the pure math in measure.py), the assembly's reference points,
                    axes, planes and lines placed on the primary planes and left floating (references.py, pure math), the solver that places
                    them from their dimensions (refsolve.py, numpy), how a rigid joint is held (joins.py, data/joins.toml),
                    weld beads, a cosmetic mesh per welded joint (welds.py, kernel only, data/welds.toml),
                    what holds a component in the tree's words, for the checks and status bar (holds.py),
                    a pressed joint's seat, its press-fit overlap and the fit's advice (fitcheck.py, kernel only),
                    file edits (source.py), tools (tools.py), BOM, Mate
  fits.py           press fits and tolerances: ISO 286 limits, a bought part's tolerance (vendor data first), makers'
                    tolerance tiers, the plan (the maker's tolerance, a ream or bore after); data/fits.toml
  geometry.py       BREP/STEP I/O and metrics (OCP only)
  topology.py       selection references (component, topology, index, geometry)
  threads.py        cosmetic threads: each tapped hole's, turned thread's, screw's and nut's thread found in the
                    B-rep for the viewer to draw (kernel only)
  kernel/           worker process (runner.py, worker.py) and its client; events.py: the worker's activity events;
                    a part's last build reused while nothing it read changed (partcache.py); interference pairs
                    checked in a few worker processes (pairpool.py)
  activity.py       the activity log the Status tab shows (any thread appends; the tab drains it on a timer)
  service.py        project operations shared by the app and the MCP tools
  part_import.py    made STEP inspection and atomic multi-solid import (parts/<name>.py + .step)
  agent/            the agent CLIs (backends.py: Claude Code, the default; codex.py; antigravity.py, an ACP client),
                    claude CLI driver, stream-json parser, prompts (the main agent's and the task agents'), MCP server
                    (each role's tools), control channel; plugin/: the
                    agent's built-in skills (gusset:gusset-task), loaded with --plugin-dir
  app/              Qt window (layout A), OCCT viewer (ghosts; PBR finishes, studio lighting, quality tiers and the shadow ground in look.py), panels,
                    assembly panels (checks, joints, Mate), bridge panels (selection bar, variant cards), components
                    panel (Ctrl+Shift+K), the BOM tab beside it (bom_panel.py: lines by maker and vendor, lead times,
                    known prices and totals), task report cards (task_report.py), Tasks tab (task_panel.py), diff
                    mode for a part or a whole task and its numbered change list (diff_view.py), markup (markup.py), cosmetics the viewer draws
                    that are not parts, such as weld beads and threads (cosmetics.py; the view bar's Cosmetics toggle), datums,
                    dimensions and constraints (annotations.py; the view bar's Dimensions toggle), the Dimension tool
                    (dimension_tool.py: on the main toolbar; hover snaps, picks, the Dimension bar; the Measure tool and its bar,
                    which save nothing), the Point, Axis, Plane and Line tools (reference_tool.py: a primary plane picked, the
                    Reference bar; the view bar's Reference toggle; line_chain.py: Line's chain, what its points snap
                    to and join), the Show me pill every "show me" uses (showme.py) and Settings → Vendors, the Manufacturers tab and Settings → Manufacturers
                    (maker_dialog.py), agent panel (the main agent's and each task's conversation, opened by its
                    task card; the one-line message box), agent sessions (one per agent), controller,
                    the Status tab (status_panel.py: the activity log, what runs now, unseen errors on its tab),
                    the busy gears in the viewport's corner while the kernel or an agent works (busy_gear.py),
                    staged edits, departures and joint animations (staged.py),
                    theme (theme.py: Ubuntu orange on Linux, classic blue elsewhere, each dark by default or light) and transitions (motion.py), Gusset's own settings (settings.py: `GUSSET_SETTINGS`, a scratch file in tests)
  render.py         offscreen render CLI
  validate.py       provenance validation CLI
  runtime.py        checkout vs installed (frozen) build: child-process commands (-m), the user's environment
                    for other programs, bundled examples and licenses
  smoke.py          smoke test of a build (the release workflow runs it on each installed app)
  verify/run.py     gusset-verify
packaging/          PyInstaller spec and build (build.py), entry point, bundle check, licenses, icons,
                    linux/ (.deb, AppImage, AppArmor profile), windows/ (Inno Setup, signing)
website/            Gusset's website (index.html, site.css, the Thing's icon.svg); its images are docs/images/
emptyos-package     writes the website's EmptyOS Thing package into a fresh directory (emptyos-deploy runs it on main)
examples/demo_bracket/   one part per process, all DFM clean, + two bd_warehouse components, as an assembly
examples/dfm_violations/ every DFM rule fires at least once
examples/joints_zoo/     all five joint types
examples/assembly_problems/ every assembly check fires
examples/bridge_demo/    a bearing floating 58 mm above a sheet plate, beside a swinging lever: bridge it
examples/catalog_demo/   a NEMA 17 on a sheet bracket, coupling, shaft in two 608s, 2020 rail, an imported STEP
examples/mock_demo/      a mock gear pump (vendor not chosen) on the rail, driven through the coupler: two attach points
examples/swingarm/       a bent-tube swing arm: pivot and axle datums, a 420 mm pivot-to-axle dimension, constraints
tests/              unit, geometry, dfm, makers (synthetic SendCutSend catalog, test shop, mock OSH Cut, RMFG and Arthan
                    APIs), stock (downloaders against the local stand-in of the makers' sources), assembly,
                    bridge, catalog, vendors (mock McMaster API, fake addon), gl (render), ui (pytest-qt), agent
                    (mock CLI), live, package (the frozen build)
```

## Rules

- Every part and component carries provenance. A part file starts with
  `PART = made(by="<maker>", process=...)` before any geometry and assigns its shape to `result`; a
  component has `components/<name>/component.toml` with a `[source]` table. Missing or invalid
  provenance (no maker, an unknown maker, a maker that does not make the process) is an error, never a
  warning. The one part without a maker is a mock (`PART = mock("what it is", becomes=...)`, `mocks.py`): a
  stand-in whose source is not decided, plain build123d with at least one attach point in `FRAMES`, no DFM,
  quote or maker until it is locked down; every maker tool refuses it and the BOM lists it as to be decided.
- A bought part a maker machines or turns to fit is a modified bought part (`PART = modified("<component>", by=...,
  process=Machined(...)|Turned(...), changes=[...])`): material removed only, the component unchanged in
  `components/` as its stock, DFM on the changed faces only. It costs a purchase plus a machining job, so the agent
  never makes one by default: `modify_bought` (and `new_part`/`edit_part` with that header) refuse until the user's
  Allow on `ask_modify_bought`'s card or their own Modify… (design.md, "Modified bought parts").
- Makers are addons too (`src/gusset/makers/`, the `gusset.makers` entry point group); built-ins live in
  `data/makers.toml`. A maker's stock, tooling and limits are data (its stock file and makers.toml),
  never numbers in rule code. No maker's stock ships: each maker's `stock_<maker>.toml` is downloaded on the
  user's machine by its downloader in `makers/stock/` (a new maker: a `StockSource` and a `stock_url`); tests read
  `tests/fixtures/stock/` (`scripts/stock_snapshot.py`) and serve sources from `tests/fixtures/stock_server.py`.
  A downloader reads only a public source the maker publishes for tools or agents (terms and robots.txt checked);
  otherwise the maker's numbers are Gusset's curated data (`data/jlccnc.toml`, docs/licenses.md). A maker the user
  had the agent add (`add_maker`, researched with `maker_page`) is the user's data: approved in a task, saved in
  `added.toml` in the maker data folder (every project), never in a project or in Gusset.
  SendCutSend's catalog is never committed: its tests use the synthetic fixture. Two places reach a maker: `makers/stock/http.py`
  (stock, and `maker_page`'s read of a maker's public page) and `makers/live.py`'s `request()`, the only way to OSH
  Cut's, RMFG's and Arthan's APIs (and to the upload link a maker's MCP server gives, `maker_upload`), used only after
  the user allowed that maker for the project (`.gusset/makers/consent.json`; the agent never sets it). The user picks
  how Gusset reaches RMFG and Arthan in the Manufacturers tab (`makers/mcp.py`, `connections` in makers.toml): their
  REST API, or their MCP server as the user set it up in their agent CLI (found by URL, only names and URLs read),
  which Gusset then passes to its task agents; a missing server sends the user to the maker's setup page. Arthan's REST
  API uses the sign-in the user made with Arthan's arthan-quote skill (Gusset adds none). Only the user's
  click prepares a cart (`prepare_cart` is not an agent tool). Nothing places an order, checks out, pays, creates
  an account or accepts terms; RMFG's project key lives only in the OS keyring. No test or CI step contacts a
  maker (`tests/fixtures/mock_makers.py`, the stock stand-in, `GUSSET_NO_NETWORK`). Homegrown checks the user's machines
  (`<config>/homegrown.toml`, or a project's `[[homegrown.machine]]`); tests use
  `tests/fixtures/makers/homegrown.toml`.
- The agent is the user's Claude Code subscription through the installed `claude` CLI by default, or the CLI they
  pick in the Agent panel: Codex (their ChatGPT plan, `agent/codex.py`) or Antigravity (their Google account, `agy acp`,
  `agent/antigravity.py`); `agent/backends.py` starts each and turns its output into the same events (design.md,
  "Agent CLIs"). Never set, read or ask for an API key (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`…);
  Gusset strips them from every CLI's environment. Each CLI gets only Gusset's MCP tools (and a task agent's web
  search and the makers' MCP servers the user chose to reach by MCP, `backends.maker_servers`, minus each maker's
  `deny` tools); tests use the stand-ins `tests/fake_claude.py`, `fake_codex.py` and `fake_agy.py`, never a real CLI.
- Vendors are addons (`src/gusset/vendors/`, the `gusset.vendors` entry point group); Gusset's core
  talks only to the `Vendor` interface and applies the vendor's policy. McMaster-Carr is reached only
  through mcmaster-cli in `vendors/mcmaster.py`, with a session `vendors/mcmaster_session.py` opens in Qt WebEngine
  (Qt's own user agent, never a script in the page), and only when the user presses Enter (or Search, a family
  chip, Drop in, Get STEP, a re-fetch, the BOM tab's Get prices) or the agent calls `catalog_search(catalog="mcmaster")`, `vendor_lookup` or
  `vendor_fetch_cad`; no other code may reach McMaster, and it needs no account or credential (design.md,
  "McMaster-Carr rules", decided 2026-12-09: no in-app browser, no Product Information API, no request-rate
  limit). Tests and CI never contact mcmaster.com (the `mcmaster_standin` fixture: a stand-in client with made-up
  parts; `GUSSET_NO_NETWORK` refuses the real one). McMaster's CAD stays in its project (git-ignored, never in My library or a global cache);
  never commit McMaster CAD. Vendor secrets live only in the OS keyring. McMaster URLs are data in
  `data/vendors.toml`.
- Catalogs are data (`data/catalogs/*.toml`, the user's `<config>/catalogs/*.toml`), never code; the agent writes
  only the user's folder (`catalog_save`), never Gusset's files or the project. An agentic catalog's search is one
  agent turn with only its own tools: the background browser (`catalog/browser_server.py`: the catalog's hosts
  only, `max_pages`, robots.txt for GussetBot, says it is GussetBot, an off-the-record profile) or the CLI's
  WebSearch, plus `report_results`; parts it reports keep to the catalog's hosts. Tests run it with the mock CLI on
  the local stand-in site. Result images (design.md, "Result images"): built-in renders run in the kernel worker and
  are cached in the user's cache folder; an image from the network comes only through `catalog/images.py`'s
  `fetch` (the catalog's hosts, robots.txt, GussetBot, size-capped) and stays in memory; never for a vendor whose
  policy says `product_images = false` (McMaster: a placeholder).
- The user's skills (`skills.py`) are theirs, in `<config>/skills`, never in Gusset or a project; the agent changes
  one only in a task the user approves (`skill_save`, `skill_remove`). Gusset's built-in skills take precedence:
  never load a user skill under a built-in's name, and keep the CLI at one `--plugin-dir` (`agent_plugin_dir`).
- Bought parts come from the catalog. A catalog family and its dimensions live in `data/catalog.toml`
  (bd_warehouse sizes in the generated `catalog_index.json`), never in code; a new family needs a
  representative size in `tests/catalog/test_catalog.py`.
- A made part's `result` comes from its process's builder (`PART.builder()`); the kernel rejects
  anything else. Plain build123d is for inputs (sketches, profiles, a printed or cast part's solid).
- DFM limits live in `src/gusset/data/*.toml` (and a project's `materials.toml`), never as numbers in
  rule code. A new rule goes in
  `processes/rules.py` with a passing and a firing fixture in `tests/dfm/cases.py`, and fires in
  `examples/dfm_violations`.
- Part code and assembly.py run only in the kernel worker process, never in the UI process. The UI
  may pose instances with `assembly/pose.py` (OCP math only) for slider previews.
- Joints connect components only: each side is a component instance or a named frame, face or edge
  of one. A rigid joint says how it is held (`join=fastened(...)`, `clamped(...)`, `welded(edge(...))` or
  `pressed()`; `assembly.rigid_join`): tools never write one without it, unless a side is hardware or a
  mock. A new assembly check goes in `assembly/solve.py` (`RULES`) with a passing and a firing case
  in `tests/assembly/cases.py`, and fires in `examples/assembly_problems`.
- A STEP import (a made part or a bought component) may carry a rebuild from first principles
  (`PART.imported(path, rebuild=fn)`, `components/<name>/rebuild.py`). The kernel uses it only when its comparison
  with the STEP passes the limits in `data/rebuild.toml`, else the STEP, and records why; the STEP file never
  changes. Use STEP / Use rebuild are shortcuts (`set_part_geometry`). Its tests use synthetic geometry only.
- A cosmetic (a weld bead, a thread) is only drawn: built or found in the kernel (`assembly/welds.py`, its
  numbers in `data/welds.toml`; `threads.py`, its look in `data/appearance.toml`), never part of a part's B-rep,
  DFM, mass, BOM or STEP, never an error, never pickable, and hidden by the view bar's Cosmetics toggle.
- A user's own project (a folder outside this repo) is never changed by an agent working on Gusset: a request that
  names one is a hint of what to fix in Gusset. Check it only on a copy with scratch settings, and keep it out of
  everything public (`.claude/skills/user-projects`).
- Every change to a project's files goes through `ProjectService.history` (a transaction is one
  undoable step); never write project files directly from a tool.
- In the app, an agent change is a task (`tasks.py`): the agent's tools work on the open task's sandbox,
  `propose_task` asks for review, and only the user's Approve (or their auto-apply setting) applies it.
  There is no agent tool that applies, approves or rejects a task. A new agent tool that changes files is
  mutating by default (`is_mutating`); a read-only one goes in `READ_TOOLS`.
- Gusset has no manual edits: a UI button that changes a part or the assembly (Mate, Use on a bridge card,
  Keep pose, Lock down, Use <maker>, Edit value of a driving dimension, Rename or Delete of a datum) is a shortcut that sends the agent the exact
  call (`MainWindow.send_shortcut`, `compose_shortcut`), never a direct service call. Only Drop in, bought STEP
  import, Undo/Redo, Revert to, settings, the Dimension tool's dimensions and constraints (add, driving or
  variable, rename, remove: no geometry changes) and a Ctrl-drag of a component through its degrees of freedom
  (`app/part_drag.py`: release writes its `at=`, `rotate=` or joint values) act directly. Made STEP import goes to the agent (design.md, "UI
  shortcuts", "Dimensions by hand").
- A bridge variant builds in `.gusset/staging/` only and never changes a bought component. Bridge
  defaults (load, processes, screws) live in `data/bridge.toml`, material densities and moduli in
  `data/mechanics.toml`.
- A child process of Gusset starts with `runtime.module_command(...)` and `runtime.child_env()`, never
  `sys.executable -m` (an installed build has no Python); a program that is not Gusset (the `claude` CLI, the
  user's browser) gets `runtime.external_env()`. A new Gusset module run that way needs nothing else; a new
  dependency with data files or native libraries may need `packaging/gusset.spec`.
- The installers never ship McMaster CAD or data or a vendor stock snapshot (`packaging/check_bundle.py`), and
  every bundled package is listed in `docs/licenses.md` (a unit test checks it).
- The README and the website (`website/index.html`) share the big picture and the message: the tagline, the
  overview, the workflow steps in the same order with the same screenshots, the makers with their logos and the
  trademark note, quick start, examples and license. A PR that changes one changes the other; the design may differ.
  The site serves the README's own images (`images/` is `docs/images/`, copied at package time, never committed
  twice) and keeps EmptyOS's page rules (the badge, the manifest links, nothing from a third party, 360 px wide with
  no sideways scroll). Its social preview card (Open Graph and X's `summary_large_image`) is
  `docs/images/social-card.png`, rendered from `website/social-card.html` by `python3 scripts/website.py card`: render
  it again when the tagline or the hero changes. `tests/unit/test_website.py` checks what it can. Preview: `./emptyos-package /tmp/gusset-site`
  then `python3 -m http.server -d /tmp/gusset-site/public`. A merge into main deploys it (emptyos-deploy).
- Version: `src/gusset/__init__.py` only; add a `CHANGELOG.md` entry with each release.
- Colours come from `app/theme.py` (its constants such as `ACCENT` and `MUTE`, or `$token` placeholders
  filled by `qss()`), never as literals in widget code; `tests/unit/test_theme.py` checks it. Fade only widgets without a
  native window (never the OCCT viewport).
- Keep the code ready for the later milestones in `docs/design.md`, and extend `gusset-verify` with each one.
