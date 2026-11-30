# Changelog

Gusset's version lives in one place, `src/gusset/__init__.py` (`__version__`); `pyproject.toml`, the
About box, the window title and the installers read it. A release is a `v<version>` tag.

## 0.6.0 — M6: installers and release CI

- Installed builds: a PyInstaller onedir app for Windows (per-user Inno Setup installer, no admin rights,
  Start menu entry, "Open in Gusset" on folders, an uninstaller that keeps your projects, My library and
  settings) and Ubuntu 24.04+ (a `.deb` with a launcher entry, icons, the `gusset.toml` file type, an
  AppArmor profile for the in-app browser's sandbox; an AppImage too). No Python, uv or checkout needed.
- The frozen app starts its kernel worker, offscreen renders and the MCP server the `claude` CLI loads
  from its own executable (`gusset-cli -m <module>`), and writes that command into the agent's MCP config.
- First run without Claude Code: the agent panel shows how to install and sign in (links as text that
  open in your browser) and a Check again button; the rest of the app works without it. Help ▸ Set up
  Claude Code, Help ▸ About (version, OpenGL renderer, licenses), File ▸ Open example.
- Release workflow on `v*` tags and manual dispatch: builds both installers, installs and smoke-tests
  each one (catalog demo build, offscreen render, Qt WebEngine on a local page, MCP server tools),
  uninstalls, and attaches them with SHA-256 checksums to a draft release.
- Gusset is licensed GPL-3.0-or-later (`LICENSE`). Releases bundle gmsh (GPL-2.0-or-later) as a combined GPL work
  and carry Gusset's and gmsh's source. `docs/licenses.md` lists every bundled component and its license; the
  texts ship in the installers. About shows the license.
- OSH Cut's stock list is not redistributed: an installed Gusset downloads it on first use and on demand
  (Settings ▸ Refresh OSH Cut stock); a checkout keeps the snapshot for development.
- `gusset-verify` gains a `package` step (the frozen build's smoke test and the McMaster bundle check).

## 0.5.0 — M5: catalog

- Built-in catalog (bd_warehouse and Gusset's generators, ISO 15 deep groove bearings), offline search,
  drop in with the family's mounting joint, STEP import with proposed frames and a spec card, My library.
- Vendor addons (`gusset.vendors`): McMaster-Carr through an in-app Qt WebEngine browser the user drives
  and the Product Information API for approved accounts; McMaster CAD stays in its project.

## 0.4.0 — M4: bridge and history

- Bridge: select bodies and get variants on different processes, previewed as ghosts with mass and an FE
  stiffness estimate; apply one as a single undoable step.
- Project history: undo and redo over several files, byte for byte.

## 0.3.0 — M3: assemblies and joints

- `assembly.py`: component instances and five joint types between named frames, faces and edges; pose
  math, DOF counting, interference and motion checks, the Mate bar, the BOM.

## 0.2.0 — M2: process builders and DFM

- Builders for sheet metal, tube, machined, turned and printed parts; DFM rules with limits in data files;
  the OSH Cut sheet and tube stock snapshot; flat patterns and exports.

## 0.1.0 — M1: app shell

- PySide6 window (layout A) with the OCCT viewer and B-rep selection, the kernel worker process, the
  project folder and provenance schema, the agent loop over the user's Claude Code subscription,
  `gusset-verify` and CI on Ubuntu and Windows.
