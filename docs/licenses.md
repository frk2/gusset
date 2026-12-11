# Licenses of what the installers redistribute

Checked 2026-11-29 for Gusset 0.6.0 (M6).

**Gusset is licensed under the GNU General Public License, version 3 or later (GPL-3.0-or-later)**: `LICENSE`
in the repository and in every installer (`_internal/licenses/LICENSE`). Releases are a combined work with gmsh
(GPL-2.0-or-later) under the GPL; each installer carries the corresponding source
(`_internal/licenses/source/`: Gusset at the release commit and gmsh's release tarball). GPL-3.0-or-later is
compatible with gmsh's GPL-2.0-or-later (used under version 3), Qt's and PySide6's LGPL-3.0, OCCT's LGPL-2.1
("or any later version" through LGPL-3.0's GPL-3.0 conversion) and the permissive licenses below. The installers (Windows `Gusset-<version>-windows-x64-setup.exe`,
Ubuntu `gusset_<version>_amd64.deb` and the AppImage) ship a PyInstaller build of Gusset with everything below.
Every license text ships with them in `_internal/licenses/` (Linux: `/opt/gusset/_internal/licenses/`; Windows:
`%LOCALAPPDATA%\Programs\Gusset\_internal\licenses\`, also "Gusset licenses" in the Start menu):
`python-packages/<name>-<version>/` holds each Python distribution's own license files, `third-party/` the texts
a wheel does not carry, `python/LICENSE.txt` the Python runtime's, and `inventory.json` the machine-readable list.
`packaging/licenses.py` collects them at build time; `tests/unit/test_runtime.py` fails when a bundled
distribution is missing from this page.

Not redistributed: the `claude` CLI (the user installs Claude Code themselves), McMaster-Carr CAD or data
(`packaging/check_bundle.py` fails the build on any), OSH Cut's stock list (see below), and system libraries on
Linux (the `.deb` depends on the distribution's packages: X11/xcb, Mesa/GL/EGL, NSS, fontconfig, ALSA and so on).

## Flags: what the licenses require of a binary release

| # | Component | License | Issue | Status |
|---|---|---|---|---|
| 1 | **gmsh** 4.15.2 (`libgmsh`, the bridge's FE stiffness mesher) | **GPL-2.0-or-later** (with exceptions for linking Netgen, METIS, OCCT, ParaView only) | A build that bundles gmsh and the Gusset code that calls it is a combined work under the GPL, which would conflict with a closed binary. | **Decided (Faraz, 2026-11-29): option 1.** gmsh stays bundled; Gusset is GPL-3.0-or-later and releases are under the GPL. The installers ship gmsh's source tarball and license, and Gusset's source. |
| 2 | **Qt 6.12, PySide6, shiboken6, Qt WebEngine** | LGPL-3.0 (or GPL-2.0/3.0) | LGPL-3.0 allows a closed app if Qt is dynamically linked and replaceable: the user may swap in their own Qt build, the license text and a notice ship, and Qt's source (or an offer) is available. The installed app loads Qt and PySide6 as separate shared libraries from `_internal/PySide6/` (unmodified wheels), so a user can replace them. See "Qt and PySide6 relinking notice". No Qt commercial-only modules are used. | OK with the notice; Qt source is at download.qt.io (`qt-everywhere-src-6.12.0`) and PySide6's at code.qt.io/pyside. |
| 3 | **Chromium** (inside Qt WebEngine) | BSD-3-Clause plus many third-party licenses (MPL, LGPL, ...) | Chromium's notices must be reproduced. They are compiled into `qtwebengine_resources.pak` and shown at `chrome://credits` in Qt WebEngine. | OK: shipped inside the pak; `licenses.md` points to it. |
| 4 | **Open CASCADE Technology 8.0.1, modified** (in the OCP wheel `cadquery-ocp-novtk 8.0.1.1.0+frk2.6289747`, `cadquery_ocp_novtk.libs/libTK*`) | LGPL-2.1 with the OCCT exception | Dynamically linked shared libraries, built by Gusset from OCCT `V8_0_1` with two Boolean fixes (frk2/OCCT 4dbfdcc448..62897471d2, PRs #1 to #3, all in `BOPAlgo_PaveFiller_6.cxx`) and ocp-build-system's CMake order patch. LGPL-2.1 §2 and §6 ask that the changes are marked and the modified library's source is available. | OK: the complete diff ships as `_internal/licenses/source/occt-8.0.1-frk2.6289747.patch`, the base is OCCT's public `V8_0_1` tag, and the modified source is public at github.com/frk2/OCCT (the wheels' release notes there name the build). |
| 5 | **FreeImage** 3.17 (OCCT's image I/O, in the OCP wheel) | GPL-2.0, GPL-3.0 **or** FreeImage Public License 1.0 | Used under the FIPL (an MPL-1.1-style license), which allows closed distribution of unmodified FreeImage. | OK under FIPL (text shipped) |
| 6 | **libgomp, libgfortran, libquadmath** (OpenMP and Fortran runtimes in the NumPy/SciPy/scikit-learn/OCP wheels) | GPL-3.0 with the GCC Runtime Library Exception (libquadmath: LGPL-2.1) | The runtime exception allows closed distribution. | OK |
| 7 | **libraw** (OCP wheel) | LGPL-2.1 or CDDL-1.0 | Dynamically linked, unmodified. | OK |
| 8 | **certifi** | MPL-2.0 | File-level copyleft; shipped unmodified. | OK |
| 9 | **PyInstaller bootloader** (the `gusset`/`Gusset.exe` launcher) | GPL-2.0-or-later with the PyInstaller bootloader exception | The exception allows distributing frozen apps under any license. | OK |
| 12 | **Gusset** | GPL-3.0-or-later | Releases carry the license text and the corresponding source (`licenses/source/gusset-<version>-source.tar.gz`, from `git archive` of the built commit). | OK |
| 10 | **Python 3.12** runtime | PSF License 2.0 | Permissive. | OK |
| 11 | Everything else | MIT, BSD, Apache-2.0, ISC, PSF, MIT-CMU, MPL-2.0 | Permissive; notices ship. | OK |

No AGPL component and no other GPL component is bundled: the PySide6 GPL options are alternatives to its LGPL-3.0,
and PyInstaller's GPL applies to the build tool, not the frozen app (bootloader exception).

### gmsh: the options (decided: option 1)

gmsh (GPL-2.0-or-later) is used only by `gusset/bridge/stiffness.py` to tetrahedral-mesh a bridge variant for its
FE deflection estimate (scikit-fem solves it; scikit-fem is BSD). The options:

1. **Keep gmsh and accept GPL terms for releases.** No code change. Every installer is then GPL-licensed as a
   whole: Gusset's source must be offered to recipients under GPL-compatible terms. Fine if Gusset is or becomes
   open source; incompatible with a closed or proprietary release.
2. **Make gmsh an optional download.** The installers leave gmsh out; Settings offers "Install the FE mesher
   (gmsh, GPL)", which downloads the gmsh wheel's library into the user's data folder from PyPI on request. Without
   it the bridge falls back to a documented beam/plate estimate (Euler–Bernoulli beam for brackets and tubes,
   Kirchhoff plate for flat parts) marked "estimate" on the variant cards. Keeps Gusset closed; the stiffness
   numbers are coarser until the user opts in. Roughly a day, plus tests of the estimate against the FE goldens.
3. **Replace gmsh with an LGPL/BSD mesher**, e.g. Netgen (LGPL-2.1, `netgen-mesher` wheel, can mesh OCCT shapes
   directly) or TetGen (AGPL: not suitable). Keeps full FE accuracy in a closed binary; Netgen's wheel is large
   (it carries its own OCCT build) and the bridge's stiffness goldens need regenerating. Roughly two days.

The recommendation was option 3 if releases might ever be closed source, otherwise option 1. **Faraz chose option 1
(2026-11-29): Gusset is open source under GPL-3.0-or-later, gmsh stays bundled, and no mesher change follows.**

## Makers' stock

**No maker's stock ships with Gusset** (since the runtime stock change, 2026-11-29): not in the installers and not in
the Python package. Each maker's stock is downloaded on the user's machine from the public source the maker
publishes for tools and agents, into Gusset's maker data folder (Linux `~/.config/gusset/makers/`, Windows
`%APPDATA%\Gusset\makers\`), by `gusset.makers.stock`: on first use, when it is older than the setting (7 days)
and when the user refreshes. Requests carry `User-Agent: Gusset/<version>` and nothing about the user: no account,
no cookies, no contact details. `packaging/check_bundle.py` fails a build that contains any `stock_*.toml`, and
the release workflow's installed-app smoke test downloads every maker's stock from a local stand-in of the sources
(`tests/fixtures/stock_server.py`); no test or CI step contacts a maker. The test snapshots in
`tests/fixtures/stock/` are for tests only.

| Maker | Source (downloaded on the user's machine) | Terms and robots.txt (read 2026-11-29) |
|---|---|---|
| OSH Cut | `app.oshcut.com/api/mcp`, tool `list_materials` (public, unauthenticated MCP for agents) | Terms of service govern buying parts; no clause on site content or data reuse (the "Website Terms of Use" it refers to is not published). API docs: "provided as is". robots.txt (app): Cloudflare content signals `search=yes, ai-train=no, use=reference`, `Allow: /`. Redistributing the list is not clearly allowed, so it never ships; fetching it for the user's own DFM is what the endpoint is for. |
| RMFG | `www.rmfg.com/docs/manufacturing-rules.txt` ("can be read before designing ... without an account"; generated for agents and tools) | robots.txt disallows only `/api/`, `/ingest/`, `/auth/`. The file sends no ETag or Last-Modified. Shipped as a snapshot until this change; now downloaded. |
| SendCutSend | `app.sendcutsend.com/sendcutsend-catalog.json` and `-specs.json` (linked from its llms.txt for agents) | robots.txt on app.sendcutsend.com allows exactly these files and llms.txt. Its terms bar reproducing the service without written permission: never committed or shipped (tests use a synthetic fixture). |
| Fabworks | `www.fabworks.com/llms/catalog.json` and `llms/specs.json`, explicitly published for agents in `llms.txt` | Checked 2026-12-03. robots.txt allows both feeds. The terms permit authorized interfaces for the user's own internal use and prohibit scraping or harvesting quote data. Gusset downloads only the two public stock feeds to the user's machine, does not query Fabworks' quote API, and ships no feed contents. Tests use synthetic data. |
| JLCCNC | none: curated by Gusset (`gusset/data/jlccnc.toml`) | See below. |

TraceFrame is a reference-only listing based on its public manufacturer guides (see [maker sources](maker-sources.md)).
Gusset does not fetch TraceFrame content or bundle its documentation.
Digital Metal's casting limits and alloy list in `makers.toml` are Gusset's own numeric facts restated from its
public pages (read 2026-12-03, see [maker sources](maker-sources.md)). Gusset fetches nothing from digitalmetal.io,
does not call its key-protected API and bundles none of its text.
Arthan's machining limits, tolerance and instant-quote limits in `makers.toml` are Gusset's own numeric facts restated
from its public API capabilities and docs (`arthan.com/docs/api`, read 2026-12-11). Gusset downloads no stock from
arthan.com (it machines one material, 6061-T6) and bundles none of its text; its live quote runs on the user's own
Arthan sign-in, only after the user allows it for the project.

### JLCCNC and JLC3DP: curated, not downloaded

Checked 2026-11-29 before building any fetcher. jlccnc.com and jlc3dp.com robots.txt do not disallow
`/help/article/`, and both publish an llms.txt that only links to HTML pages (no machine-readable data). Their
footers link the JLCPCB "Terms & Conditions" (`jlcpcb.com/help/article/Terms-%26-Conditions`, last updated
2026-03-02). Section VI: users may view and download content "for personal, informational, and noncommercial
purposes only" and "may not copy, distribute, transmit, display, perform, reproduce, publish, license, create
derivative works from" it. No clause grants (or forbids) access by tools or agents. The sheet metal guidelines page
is server-rendered, but its flange and hole-to-bend table is an image. Automated fetching is therefore not
clearly allowed, and a parser could not read the flange limits anyway.

**Decision (Faraz, 2026-11-29, option A):** Gusset keeps JLCCNC's numeric limits as its own curated facts in
`gusset/data/jlccnc.toml` (thicknesses, minimum flange, hole-to-bend, outer radius, part size, restated by hand
with the source URL and the date), not as a stock file, and never fetches the page. The same holds for the other
maker data in `makers.toml` that came from makers' pages and has no machine-readable source: JLC3DP's print
technologies (build volumes, wall and hole minimums, materials), the machining envelopes and limits of JLCCNC and
SendCutSend, JLCCNC's turning limits and both JLC import duty tables. Settings ▸ Manufacturers shows JLCCNC as
"curated by Gusset, <date>, no download" with the source link and no Refresh. Update the numbers by hand from
the pages.

## McMaster-Carr

No McMaster-Carr CAD, API data or product data ships. `packaging/check_bundle.py` greps every file of the built
bundle and every compiled module in its archive: only Gusset's own modules, the URL templates in
`gusset/data/vendors.toml` and the `order_as` search terms Gusset wrote (catalog data and the examples'
`component.toml`) may name McMaster. bd_warehouse's heat-set insert table carries McMaster-Carr part numbers and
dimensions next to other makers'; Gusset uses only the CNC Kitchen sizes, so the build removes the McMaster-Carr
columns from the bundled copy (`packaging/build.py`, `scrub_vendor_data`).

## Qt and PySide6 relinking notice

Gusset uses Qt 6 and Qt for Python (PySide6) under the GNU Lesser General Public License v3 (texts in
`third-party/LGPL-3.0.txt` and `third-party/GPL-3.0.txt`). They are unmodified builds from the PySide6 wheels on
PyPI and are loaded at run time as separate shared libraries from `_internal/PySide6/` (`Qt6*.dll`/`libQt6*.so.6`,
the `PySide6` and `shiboken6` extension modules). You may replace them with your own builds of the same version
(Qt 6.12.0, PySide6 6.12.0): put your libraries in place of the bundled ones. Qt's source is at
https://download.qt.io/official_releases/qt/6.12/ and PySide6's at https://code.qt.io/cgit/pyside/pyside-setup.git
(tag v6.12.0); on request we provide the exact sources used for a release.

## Native components

| Component | Version | License | Where in the bundle |
|---|---|---|---|
| Qt (Core, Gui, Widgets, OpenGL, Network, DBus, Qml, Quick, WebChannel, Positioning, PrintSupport, Svg, XcbQpa, WebEngineCore, WebEngineWidgets) | 6.12.0 | LGPL-3.0 | `_internal/PySide6/Qt/lib` (Linux), `_internal/PySide6` (Windows) |
| Qt WebEngine's Chromium | as in Qt 6.12.0 | BSD-3-Clause and third-party notices (`chrome://credits`) | `libQt6WebEngineCore`, `QtWebEngineProcess`, `resources/` |
| ICU | 73 | Unicode-3.0 (ICU license) | `libicu*` (Linux) |
| Open CASCADE Technology | 8.0.1 + Boolean fixes (frk2.6289747) | LGPL-2.1 with OCCT exception | `_internal/cadquery_ocp_novtk.libs/libTK*`, `OCP/OCP*.so` (bindings: Apache-2.0) |
| FreeImage | 3.17 | FIPL-1.0 (or GPL-2.0/3.0) | `cadquery_ocp_novtk.libs/libfreeimage*` |
| OpenEXR / IlmBase | 2.2 | BSD-3-Clause | `cadquery_ocp_novtk.libs/libIlmImf*`, `libHalf*`, `libIex*`, `libImath*` |
| FreeType, fontconfig | 2.x | FTL (or GPL-2.0), MIT | OCP and Pillow wheels |
| libjpeg, libpng, libtiff, libwebp, OpenJPEG, JasPer, JPEG XR, LittleCMS, LibRaw, zlib, bzip2, liblzma, libuuid, fmt | various | IJG, libpng, libtiff, BSD, JasPer, BSD, MIT, LGPL-2.1/CDDL, zlib, bzip2, public domain, BSD, MIT | OCP and Pillow wheels |
| gmsh | 4.15.2 | GPL-2.0-or-later with exceptions | `_internal/libgmsh.so.4.15` / `gmsh-4.15.dll` |
| OpenBLAS | 0.3.x | BSD-3-Clause | `numpy.libs`, `scipy.libs` |
| GCC runtimes (libgomp, libgfortran, libquadmath) | as built into the wheels | GPL-3.0 + GCC Runtime Library Exception; LGPL-2.1 | `scipy.libs`, `scikit_learn.libs`, OCP wheel |
| lib3mf | 2.5.0 | BSD-3-Clause | `_internal/lib3mf` |
| OpenSSL (in cryptography's Rust extension) | 3.x | Apache-2.0 | `cryptography/hazmat/bindings` |
| Python | 3.12 | PSF-2.0 | `libpython3.12` / `python312.dll`, `base_library.zip` |
| PyInstaller bootloader | 6.22 | GPL-2.0-or-later with bootloader exception | the `gusset` / `Gusset.exe` / `gusset-cli.exe` launchers |

## Python packages

Every distribution in Gusset's runtime dependency tree (the installers bundle these; a few, such as parts of
IPython, are left out of the build where Gusset never imports them):

| Package | Version | License |
|---|---|---|
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| anytree | 2.13.0 | Apache-2.0 |
| asttokens | 3.0.2 | Apache 2.0 |
| attrs | 26.1.0 | MIT |
| bd_materials | 0.2.6 | Apache-2.0 |
| bd_warehouse | 0.4.0 | Apache-2.0 |
| build123d | 0.13.0 | Apache-2.0 |
| cadquery-ocp-novtk | 8.0.1.1.0 | Apache-2.0 |
| cadquery-ocp-proxy | 8.0.1.1.0 | Apache-2.0 |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| cloudpickle | 3.1.3 | BSD-3-Clause |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| dataclasses-json | 0.6.7 | MIT |
| Deprecated | 3.0.1 | MIT |
| executing | 2.3.0 | MIT |
| ezdxf | 1.4.5 | MIT License |
| fonttools | 4.69.1 | MIT |
| gmsh | 4.15.2 | GPLv2+ |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.16.2 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.16.2 | BSD-3-Clause |
| idna | 3.20 | BSD-3-Clause |
| ipython | 9.19.1 | BSD-3-Clause |
| ipython_pygments_lexers | 1.1.1 | BSD License |
| jaraco.classes | 3.4.0 | MIT License |
| jaraco.context | 6.1.2 | MIT |
| jaraco.functools | 4.6.0 | MIT |
| jeepney | 0.9.0 | MIT |
| joblib | 1.6.0 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| keyring | 25.7.0 | MIT |
| lib3mf | 2.5.0 | BSD License |
| markdown-it-py | 4.3.0 | MIT |
| marshmallow | 3.26.2 | MIT License |
| matplotlib-inline | 0.2.2 | BSD-3-Clause |
| mcmaster (mcmaster-cli, github.com/frk2/mcmaster-cli) | 0.1.0 | MIT |
| mcp | 2.3.0 | MIT |
| mcp-types | 2.3.0 | MIT |
| mdurl | 0.1.2 | MIT |
| more-itertools | 11.2.1 | MIT |
| mpmath | 1.3.0 | BSD |
| mypy_extensions | 1.2.0 | MIT |
| narwhals | 2.29.0 | MIT |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| ocp_gordon | 0.3.1 | Apache-2.0 |
| ocpsvg | 0.7.0 | Apache-2.0 |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| platformdirs | 4.14.9 | MIT |
| psutil | 7.2.2 | BSD-3-Clause |
| pure_eval | 0.2.4 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| pygltflib | 1.16.5 | MIT License |
| Pygments | 2.21.0 | BSD-2-Clause |
| PyJWT | 2.15.1 | MIT |
| pyparsing | 3.3.3 | MIT |
| PySide6_Addons | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_Essentials | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| PySide6_WebEngine | 6.12.0.140 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| python-multipart | 0.0.34 | Apache-2.0 |
| referencing | 0.37.0 | MIT |
| requests | 2.34.2 | Apache-2.0 |
| rich | 15.0.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| scikit-fem | 12.0.2 | BSD License |
| scikit-learn | 1.9.1 | BSD-3-Clause |
| scipy | 1.18.1 | BSD License |
| SecretStorage | 3.5.0 | BSD-3-Clause |
| shellingham | 1.5.4 | ISC |
| shiboken6 | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| sse-starlette | 3.7.1 | BSD-3-Clause |
| stack-data | 0.6.3 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| svgelements | 1.9.6 | MIT |
| svgpathtools | 1.8.0 | MIT |
| svgwrite | 1.4.3 | MIT License |
| sympy | 1.14.0 | BSD |
| threadpoolctl | 3.8.0 | BSD-3-Clause |
| threejs-materials | 1.2.5 | Apache-2.0 |
| traitlets | 5.16.1 | BSD License |
| trianglesolver | 1.2 | MIT |
| truststore | 0.10.5 | MIT |
| typer | 0.29.3 | MIT |
| typing-inspect | 0.9.0 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.55.0 | BSD-3-Clause |
| webcolors | 24.8.0 | BSD-3-Clause |
| wrapt | 2.5.2 | BSD-2-Clause |
| colorama (Windows only) | 0.4.6 | BSD-3-Clause |
| pywin32 (Windows only) | 312 | PSF-2.0 |
| pywin32-ctypes (Windows only) | 0.2.3 | BSD-3-Clause |

Gusset itself: © Gusset contributors, GPL-3.0-or-later (`LICENSE`).
