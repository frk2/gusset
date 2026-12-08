"""Route PR UI probes by feature, without importing pytest or the application."""

# A target names a test module, not an integration journey. CI collects only
# cases marked pr_ui from it. "*" means all probes, never the full UI suite.
ALL_UI_PROBES = frozenset({"*"})
WINDOW = "test_window.py"
VIEWPORT = ("test_gl_contexts.py", "test_hover.py", "test_render_view_screen.py", "test_view_glide.py", WINDOW)
AGENT = ("test_agent_panel.py",)
ASSEMBLY = ("test_assembly_ui.py",)
BRIDGE = ("test_bridge_ui.py",)
CATALOG = ("test_catalog_ui.py",)
DFM = ("test_dfm_panel.py",)
DIFF = ("test_diff_ui.py",)
FIRST_RUN = ("test_first_run.py",)
MAKERS = ("test_makers_ui.py",)
MOCK = ("test_mock_ui.py",)
PART_IMPORT = ("test_part_import_ui.py",)
TASKS = ("test_task_panel_ui.py", *AGENT, *DIFF)
VENDOR = ("test_vendor_browser.py",)
SCRATCHPAD = ("test_scratchpad_ui.py",)
ANNOTATIONS = ("test_annotations_ui.py", "test_dimension_tool_ui.py", "test_reference_tool_ui.py",
               "test_empty_project_references.py", "test_constrain_pair_ui.py", "test_symmetric_ui.py")
THREADS = ("test_threads_ui.py",)
STATUS = ("test_status_ui.py",)

# Paths ending with "/" match a directory. Multiple matching areas are unioned.
# Shared entry points (window, controller, kernel, etc.) intentionally use the
# conservative fallback below.
SOURCE_AREAS = (
    (VIEWPORT + DIFF + ANNOTATIONS + THREADS, ("app/viewer.py", "app/scene.py", "app/look.py", "app/motion.py", "data/appearance.toml")),
    (VIEWPORT + ASSEMBLY + THREADS, ("app/cosmetics.py", "data/welds.toml")),
    (THREADS, ("threads.py",)),
    (VIEWPORT + VENDOR, ("qtenv.py",)),
    (AGENT + FIRST_RUN + TASKS, ("app/agent_session.py", "agent/")),
    (AGENT + TASKS + BRIDGE + SCRATCHPAD, ("app/agent_panel.py",)),
    (ASSEMBLY + BRIDGE + MOCK + DIFF + ANNOTATIONS, ("assembly/", "app/assembly_panels.py", "data/joins.toml")),
    (BRIDGE + MOCK + ASSEMBLY, ("app/bridge_panels.py",)),
    (BRIDGE, ("bridge/", "data/bridge.toml", "data/mechanics.toml")),
    (CATALOG + PART_IMPORT + VENDOR, ("app/components_panel.py",)),
    (CATALOG + THREADS, ("catalog/", "data/catalog.toml", "data/catalog_index.json", "data/catalogs/")),
    (CATALOG + VENDOR, ("webguard.py",)),
    (PART_IMPORT + DFM, ("part_import.py",)),
    (DFM + MOCK + ASSEMBLY + MAKERS + ANNOTATIONS, ("app/panels.py",)),
    (ANNOTATIONS, ("app/annotations.py", "app/dimension_tool.py", "app/reference_tool.py", "app/constrain.py",
                   "data/annotations.toml")),
    (DFM + MAKERS + PART_IMPORT + THREADS, ("processes/", "makers/")),
    (MAKERS + FIRST_RUN, ("app/maker_dialog.py", "app/stock.py")),
    (MOCK, ("app/mock_dialog.py", "mocks.py")),
    (TASKS, ("app/task_panel.py", "app/task_report.py", "app/task_buttons.py", "tasks.py", "taskdiff.py")),
    (DIFF, ("app/diff_view.py", "app/markup.py", "partdiff.py", "versions.py")),
    (VENDOR, ("app/vendor_browser.py", "app/vendor_settings.py", "vendors/", "data/vendors.toml")),
    (FIRST_RUN, ("app/external.py",)),
    (SCRATCHPAD + TASKS, ("scratchpad.py", "app/scratchpad_view.py")),
    (STATUS, ("app/status_panel.py", "activity.py")),
)
TEST_AREAS = {
    **{target: (target,) for targets, _ in SOURCE_AREAS for target in targets},
    "test_tasks_ui.py": TASKS,
    "test_task_diff_ui.py": TASKS,
}


def ui_probes(path: str) -> frozenset[str]:
    if path.startswith("tests/ui/"):
        name = path.removeprefix("tests/ui/")
        return frozenset(TEST_AREAS.get(name, ALL_UI_PROBES))
    if path == "tests/fake_claude.py":
        return frozenset(TASKS + FIRST_RUN + MOCK + CATALOG + SCRATCHPAD)
    if path == "tests/conftest.py" or path.startswith(("tests/fixtures/", "examples/")):
        return ALL_UI_PROBES
    if path in {".python-version", "uv.lock", "pyproject.toml", ".github/workflows/ci.yml",
                ".github/workflows/ci-scope.yml"} or path.startswith(".github/ci/"):
        return ALL_UI_PROBES
    if not path.startswith("src/gusset/"):
        return frozenset()
    relative = path.removeprefix("src/gusset/")
    selected = frozenset(
        target for targets, paths in SOURCE_AREAS
        if any(relative.startswith(p) if p.endswith("/") else relative == p for p in paths)
        for target in targets
    )
    return selected or ALL_UI_PROBES
