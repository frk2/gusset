# Installers and releases (M6)

Gusset installs from a release download on Windows 11 and Ubuntu 24.04 or later, with no Python, uv or
checkout: the installers carry a frozen build of the app.

## What is in a build

`packaging/build.py` freezes the app with PyInstaller (onedir) from `packaging/gusset.spec`:

```
dist/gusset/
  gusset                      Linux: the app; "gusset -m MODULE" runs a Gusset module
  Gusset.exe, gusset-cli.exe  Windows: the windowed app and its console twin (for -m and the tools)
  _internal/                  Python 3.12, Qt 6 + PySide6 + Qt WebEngine, OCCT (OCP), build123d,
                              bd_warehouse, gmsh, scikit-fem, NumPy/SciPy, gusset and gusset.data
  _internal/examples/         the example projects (as committed; File ▸ Open example copies one
                              to Documents/Gusset/examples)
  _internal/licenses/         docs/licenses.md and every license text
```

**One executable, several processes.** The frozen build has no Python interpreter, so it accepts `-m MODULE`
(`packaging/entry.py`). `gusset.runtime.module_command` builds every child-process command from it: the kernel
worker (`-m gusset.kernel.worker`), offscreen renders (`-m gusset.render`) and Gusset's MCP server, which the
agent's MCP config now names as `<install dir>/gusset -m gusset.agent.mcp_server` (Windows:
`gusset-cli.exe`, the console executable; `Gusset.exe` has no console and sends stray output to
`%LOCALAPPDATA%\Gusset\logs\gusset.log`). `-m` only runs Gusset's own modules. `gusset-cli smoke` runs the smoke
test, `gusset-cli version` prints the version, `gusset-cli -m gusset.runtime` prints where it runs from.

**Startup** is unchanged: `qtenv.prepare_qt_platform` (xcb on Linux, also under Wayland through XWayland; the
Windows software-GL preload; `AA_ShareOpenGLContexts`) runs before the QApplication.

**The user's own environment for other programs.** PyInstaller's launcher sets `LD_LIBRARY_PATH` and Qt's
plugin variables to the bundle. Gusset removes them for programs that are not Gusset (`runtime.external_env`):
the `claude` CLI, and links opened in the user's browser (`app/external.py` opens http/https/file/mailto with
`xdg-open` and the user's environment on Linux).

**Trimmed** (`packaging/build.py`): Qt translations other than English, Qt's QML modules and unused plugins, the
WebEngine devtools pak and its locales except English (Chromium falls back to en-US), type stubs and test
folders, the editable install's `direct_url.json` (the build machine's checkout path), then every Qt library
nothing left in the bundle links to (Qt Quick 3D, Charts, Multimedia, ...: about
170 MB). On Linux, system libraries are not bundled at all (X11/xcb, GL/EGL, NSS, glib, ALSA, libstdc++, ...):
the `.deb` depends on the distribution's packages, so the GPU driver's GL stack is the one used.
Debug symbols are stripped (PyInstaller `strip` on Linux).

**Not in the build:** McMaster-Carr CAD or data (`packaging/check_bundle.py` fails the build on any: see
docs/licenses.md), and any maker's stock: `check_bundle.py` fails a build with a `stock_*.toml` (the spec also
excludes them). Gusset downloads every maker's stock (OSH Cut, RMFG, SendCutSend) from its public source on first
start, in the background, into the maker data folder (`~/.config/gusset/makers`, `%APPDATA%\Gusset\makers`), and
refreshes stock older than 7 days on start (Settings ▸ Manufacturers ▸ Stock, where each maker also has Refresh;
Settings ▸ Refresh all maker stock). JLCCNC's sheet limits are Gusset's curated data (`gusset/data/jlccnc.toml`).

**mcmaster-cli** (the `mcmaster` package, McMaster-Carr's client) is not on PyPI: `pyproject.toml`'s
`[tool.uv.sources]` pins a commit of github.com/frk2/mcmaster-cli (`rev = "<sha>"`) and `uv.lock` records it, so
`uv sync --locked` installs that commit into the environment PyInstaller freezes. `gusset.spec` names its modules as
hidden imports (Gusset imports it inside functions) and copies its package metadata; its Playwright extra is not
installed (Gusset makes the session with Qt WebEngine, `vendors/mcmaster_session.py`). To take a newer commit, set
the new `rev`, run `uv lock` and rebuild; `check_bundle.py` allows its code and metadata, never McMaster data.

**What changes before the first download:** a maker without stock yet is one whose catalog is not downloaded: its
parts' stock findings say "catalog not downloaded" with Refresh in the Process / DFM panel, and sheet parts bend
with the generic inside radius instead of the gauge's tooling radius (in `catalog_demo` the bracket moves 0.08 mm
and a joint frame reports "moved"). When the download lands, the app rebuilds the open project if its parts use
that maker, so the "moved" joint goes away without a manual Regenerate. Offline, the first start keeps trying at
each start and on Refresh; it never retries in a loop.

**The smoke test's stock check** (`gusset smoke --fetch-stock`) downloads every maker's stock into a scratch
folder with the installed app's own downloaders. In the release workflow and `gusset-verify --package` the sources
are the local stand-in (`tests/fixtures/stock_server.py`, `GUSSET_STOCK_ORIGIN`), so CI never contacts a maker.

## Sizes (0.6.0)

Measured by the release workflow (run 46333159814, commit 0e05c7a):

| | Download | Installed |
|---|---|---|
| Windows installer `Gusset-0.6.0-windows-x64-setup.exe` | 239 MB | 811 MB |
| Ubuntu `gusset_0.6.0_amd64.deb` | 257 MB | 1,051 MB |
| AppImage `Gusset-0.6.0-x86_64.AppImage` | 322 MB | (runs in place) |

The largest parts (Linux): Qt WebEngine's Chromium (`libQt6WebEngineCore`, 204 MB, plus 25 MB of resources),
OCCT's bindings (`OCP`, 154 MB) and libraries (`cadquery_ocp_novtk.libs`, 228 MB, much of it zero padding from
the wheel's 2 MB segment alignment, which compresses away), gmsh (93 MB), SciPy/NumPy with OpenBLAS (about
110 MB), ICU data (32 MB), Python (21 MB), and the GPL sources (`licenses/source`, 19 MB). On Windows the OCCT
libraries carry no padding (OCP 108 MB + 67 MB) and `Gusset.exe` and `gusset-cli.exe` each embed the 28 MB
Python archive. `dist/size-report.md` lists the top folders and files of each build.

## Windows

`packaging/windows/gusset.iss` (Inno Setup 6), built by `packaging/windows/build_installer.ps1`:

- Per-user install, no admin rights: `%LOCALAPPDATA%\Programs\Gusset`. A Start menu entry ("Gusset", and
  "Gusset licenses"), an optional desktop icon, "Open in Gusset" on folders and folder backgrounds in File
  Explorer (optional task), and Gusset in "Open with" for `.toml` files (a project's `gusset.toml`; never the
  default for `.toml`).
- The uninstaller (Settings ▸ Apps, or the Start menu) removes the app and its registry entries. It says, before
  and after, that projects, My library (`%APPDATA%\Gusset\library`) and settings stay; they are not touched.
- The version comes from `src/gusset/__init__.py` into the installer name, its version info and both executables'
  version resources.

**Signing (off by default).** `packaging/windows/sign.ps1` signs `Gusset.exe`, `gusset-cli.exe` and the installer
with signtool when the repository has the secrets `WINDOWS_CERT_PFX_BASE64` (the .pfx, base64) and
`WINDOWS_CERT_PASSWORD`; without them the build is unsigned. No certificate has been bought.

**Unsigned builds and SmartScreen.** On first run of an unsigned installer, Windows shows "Windows protected your
PC — Microsoft Defender SmartScreen prevented an unrecognized app from starting". Click **More info**, check that
the app is `Gusset-<version>-windows-x64-setup.exe` and the publisher is "Unknown publisher", then **Run anyway**.
The browser may also warn on download ("not commonly downloaded"): choose Keep. A signed build (an OV or EV
code-signing certificate) removes the publisher warning; SmartScreen reputation still builds up per certificate.

## Ubuntu

`packaging/linux/build_deb.py` builds `gusset_<version>_amd64.deb` (and with `--appimage` an AppImage):

- `/opt/gusset` (the build), `/usr/bin/gusset`, `/usr/share/applications/gusset.desktop` (app launcher;
  `StartupWMClass=gusset`), hicolor icons, the `application/x-gusset-project` MIME type for `gusset.toml` (opening
  one opens its project; a folder cannot be associated on Linux), `/usr/share/doc/gusset/copyright`.
- **Depends** is computed from what the bundle links to (`objdump`, `dpkg -S` on the build machine, ubuntu-24.04
  in CI) plus what Qt and Chromium load at run time (xcb, EGL/GLX, libxkbcommon, NSS, ALSA, ...).
  `apt install ./gusset_<version>_amd64.deb` pulls them in.
- **Wayland and X11.** OCCT's viewer needs an X11 window, so Gusset runs on xcb: on a Wayland session through
  XWayland, with the hardware GPU (Mesa or the NVIDIA driver's GLX). Gusset skips native Wayland entries
  in `QT_QPA_PLATFORM` (including Omarchy's `wayland;xcb`) and defaults to `xcb` if no choices remain.
- **Qt WebEngine sandbox** (an agentic catalog's background browser, McMaster-Carr's session). Ubuntu 24.04+ restricts unprivileged user namespaces to programs with an AppArmor
  profile, which Chromium's namespace sandbox needs. The package installs `/etc/apparmor.d/gusset` (like Ubuntu's
  own profiles for Chrome and the system QtWebEngineProcess: unconfined, `userns`) for `/opt/gusset/gusset`, whose
  browser process creates the sandboxed zygote, and for the bundled `QtWebEngineProcess`, and loads it.
  `gusset smoke --require-sandbox` reads Chromium's `chrome://sandbox` report. Only manual builds and release
  tags require the namespace and seccomp-BPF layers on the installed `.deb`. Without the profile (an unpacked
  package, the AppImage, or a run from a checkout) Chromium runs with seccomp-BPF only.
- Removing the package leaves projects, My library (`~/.local/share/gusset/library`) and settings
  (`~/.config/gusset`, `~/.config/Gusset`, the keyring) in place, and says so.

**AppImage** (`Gusset-<version>-x86_64.AppImage`): the same build, for other distributions. It needs FUSE
(`fuse3`) or `--appimage-extract-and-run`; no AppArmor profile can name its mount point, so Qt WebEngine
runs with Chromium's seccomp sandbox only on Ubuntu 24.04+.

## Pull request and release CI

`.github/ci/scope.py` selects the affected platforms from the tested Git diff.

**Development mode** (AGENTS.md): CI runs neither on pull requests nor on pushes to `main`; each PR is checked
locally on Linux with `scripts/pr_checks.py` (lint and the focused UI probes this routing selects). A manual CI run,
a manual Release run and a `v*` tag still check and build both platforms. The PRs that skipped Windows and macOS
are listed in `docs/platform-test-backlog/`, one file per PR (`python3 scripts/platform_backlog.py` prints them). The rules below are the full routing, used again when the mode ends.

- **Pull requests** run checks on Ubuntu, Windows, or both. App and test changes run a checkout smoke test
  (kernel, software-GL render, local Qt WebEngine and MCP) and the `unit,geometry,provenance` checks.
  Edits in a non-UI test suite add that suite to the PR run. The jobs install locked dependencies without
  building or installing Gusset. An explicit wheel build only runs when `uv.lock`, `.python-version`, or
  dependency settings in `pyproject.toml` change.
  The unit suite checks the real bundled agent skill with the release bundle scanner without freezing the app.
  Platform-specific packaging changes run only on their platform, with no app tests for installer-only changes.
  Packaging syntax checks do not build the app or its installers. Edits to shared packaging inputs such as
  the PyInstaller spec or release workflow select both platforms.
- **PR UI checks** select the short `pr_ui` cases in the test modules mapped to each affected feature in
  `.github/ci/ui_scope.py`, even when no test file was edited. For example, a change to the mock dialog runs
  its request-building check, without starting the agent or building the mock demo. The shared entry points (the
  window, controller, theme, kernel and project model) run the viewport probes, which open the window, build a
  project and pick in it. Shared test code, a source file in no area, dependency changes, and an unavailable Git
  diff run all short probes on both platforms. Main and manual CI
  run the entire UI suite, including the longer agent, assembly, browser, and undo/redo journeys. A regression
  that only appears when those pieces interact may therefore first show up after merge or in a manual run.
- **Pushes to `main`** run full checkout verification for affected platforms and the full installer checks
  for affected installers. Shared app and dependency changes select both installers. A change confined to
  a platform's packaging inputs selects that installer only. Source-test changes do not build installers.
- **Manually running CI** (`gh workflow run ci.yml --ref <branch>`) runs full checkout verification on
  both platforms without building installers.
- **Tags matching `v*` and manual Release runs** build and test both installers. Only these events can create a
  draft release. Ordinary documentation changes skip builds, and unclassified paths are treated as shared.
  If the Git comparison is unavailable, CI checks both platforms using the profile for that event,
  without building a PR wheel unless a dependency change is confirmed.

When adding UI coverage, mark small, single-behavior checks with `@pytest.mark.pr_ui` and update the feature
map when a new module needs its own route. Leave multi-step journeys unmarked. To reproduce one PR UI
selection, run `uv run gusset-verify --only ui --pr-ui=test_mock_ui.py` (under Xvfb on headless Linux).
Use `--pr-ui='*'` for all probes or omit the option for the full UI suite.

PR CI does not run PyInstaller, compile installers or test installation and uninstall. In
particular, generated package dependencies, frozen resources and Windows installer integration are tested by
the release workflow, not by the PR smoke test. The installed `.deb` Chromium namespace sandbox assertion
runs on release tags and manual runs only, not on pushes to `main`.

For the selected platforms:

1. **version**: reads `__version__`; a tag must equal `v<version>`.
2. **linux** (ubuntu-24.04): freeze, build the `.deb` and the AppImage, `apt install` the `.deb`, check the
   launcher entry, icon and AppArmor profile, run `gusset smoke --fetch-stock` under Xvfb with Mesa llvmpipe
   (add `--require-sandbox` for a tag or manual run), smoke-test the AppImage, `apt remove`, check
   `/opt/gusset` is gone and My library is not.
3. **windows** (windows-latest): freeze, build the installer (signed when the secrets exist), install silently for
   the current user, check the Start menu entry and registry, run `gusset-cli smoke --fetch-stock` with Mesa
   llvmpipe software GL, uninstall silently, check the app and its registry entries are gone and My library is not.
4. **release** (tags, or a dispatch with `draft_release` and a tag name): a **draft** GitHub Release with the
   installers and `SHA256SUMS.txt`. Publishing it is a manual step.

Each build keeps its installer artifacts (`gusset-linux` or `gusset-windows`) and the evidence (smoke reports, the render, size
report, bundle check, Depends) as artifacts. GitHub can dispatch a workflow only once it is on the default branch.

The smoke test (`src/gusset/smoke.py`) on an installed build: frozen resources (`gusset.data` through
importlib.resources, the examples, the licenses), OSH Cut's stock list downloaded as on first use, the kernel
worker building `examples/catalog_demo` (every part and component, the assembly at 1 DOF), an offscreen render in
its own process, Qt WebEngine's helper loading a page served on 127.0.0.1 (and on Linux Chromium's sandbox
report), and Gusset's MCP server started from the agent's MCP config, listing its tools and answering
`list_project`. `gusset-verify --package` runs it on the local build with the bundle check.

## Build it yourself

```bash
uv sync --locked --group package
uv run --group package python packaging/build.py          # dist/gusset, size report, bundle check
dist/gusset/gusset smoke --out smoke-out                  # Linux; Windows: dist\gusset\gusset-cli.exe
uv run --group package python packaging/linux/build_deb.py [--appimage]   # Linux
pwsh packaging/windows/build_installer.ps1                                  # Windows, Inno Setup 6
uv run gusset-verify --only package --package             # the package step of gusset-verify
```

`packaging/make_icons.py` renders the icons from `src/gusset/app/gusset.svg`.

## Check by hand on a Windows PC

CI runs the Windows installer on windows-latest with software OpenGL (Mesa llvmpipe); no real Windows hardware
was available. On a Windows 11 PC with a GPU:

1. Download the installer from the release run; SmartScreen warns (unsigned): More info ▸ Run anyway. It
   installs without an admin prompt.
2. Start Gusset from the Start menu. The title bar says "Gusset 0.6.0"; Help ▸ About shows the GPU (not
   "GDI Generic" or llvmpipe) as the OpenGL renderer; the taskbar groups it under the Gusset icon.
3. File ▸ Open example ▸ catalog_demo: it builds (10 items, 1 DOF), the viewer rotates smoothly, faces select.
4. Within a minute of the first start the status bar says the OSH Cut stock list was updated; the sheet bracket's
   DFM panel shows the OSH Cut gauge.
5. Components ▸ type `socket head cap screw M3` and press Enter: McMaster-Carr's group lists part numbers and prices
   (its session opens in the background, no window); Drop in on a row imports its STEP into the project.
6. Without Claude Code installed, the agent panel shows the install and sign-in steps; the links open in the
   default browser. After installing (`irm https://claude.ai/install.ps1 | iex`) and `claude auth login`,
   Check again, then ask the agent for a part: it works (the MCP server is `gusset-cli.exe`).
7. Right-click a project folder in File Explorer ▸ Open in Gusset; double-click a `gusset.toml` ▸ Open with ▸
   Gusset.
8. Uninstall from Settings ▸ Apps: the message says your projects and My library stay; `%APPDATA%\Gusset`
   is still there, `%LOCALAPPDATA%\Programs\Gusset` is gone.
