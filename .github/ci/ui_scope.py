"""Route PR UI probes by feature, without importing pytest or the application."""

# A target names a test module, not an integration journey. CI collects only
# cases marked pr_ui from it. "*" means all probes, never the full UI suite.
ALL_UI_PROBES = frozenset({"*"})
WINDOW = "test_window.py"
# test_startup_ui.py: the window on screen before OCCT loads; any module the window imports can break it
# test_ground_grid_ui.py: the GPU tier's ground and its grid (app/look.py, the theme's grid colours)
VIEWPORT = ("test_gl_contexts.py", "test_ground_grid_ui.py", "test_hover.py", "test_render_view_screen.py",
            "test_startup_ui.py", "test_view_glide.py", WINDOW)
AGENT = ("test_agent_panel.py",)
ASSEMBLY = ("test_assembly_ui.py",)
BRIDGE = ("test_bridge_ui.py",)
CATALOG = ("test_catalog_ui.py",)
DFM = ("test_dfm_panel.py", "test_tolerances_ui.py")  # the Process tab: DFM results, Tolerances
DIFF = ("test_diff_ui.py", "test_diff_focus_ui.py")
FIRST_RUN = ("test_first_run.py",)
MAKERS = ("test_makers_ui.py",)
MOCK = ("test_mock_ui.py",)
PART_IMPORT = ("test_part_import_ui.py",)
TASKS = ("test_task_panel_ui.py", "test_tasks_ui.py", "test_task_diff_ui.py", *AGENT, *DIFF)
VENDOR = CATALOG  # McMaster-Carr through mcmaster-cli: its probe is in the Components panel's
SCRATCHPAD = ("test_scratchpad_ui.py",)
ANNOTATIONS = ("test_annotations_ui.py", "test_dimension_tool_ui.py", "test_reference_tool_ui.py",
               "test_empty_project_references.py", "test_constrain_pair_ui.py", "test_symmetric_ui.py",
               "test_constrain_any_two_ui.py", "test_constraints_move_ui.py", "test_related_ui.py")
THREADS = ("test_threads_ui.py",)
STATUS = ("test_status_ui.py",)
LINE_CHAIN = ("test_line_chain_ui.py", "test_sketch_plane_ui.py", "test_sketch_on_face_ui.py")
MARKUP = ("test_markup_ui.py",)
REBUILD = ("test_rebuild_ui.py",)
WELD_DIFF = ("test_weld_diff_ui.py",)
RENDER = ("test_render_view_screen.py",)
VISIBILITY = ("test_visibility_ui.py", "test_diff_hide_ui.py")  # hide, Isolate, Unisolate; in a diff too
BUSY_GEAR = ("test_busy_gear_ui.py",)
PART_DRAG = ("test_part_drag_ui.py", "test_part_drag_held_ui.py")  # the held one: what constraints hold
TREE_DOF = ("test_tree_dof_ui.py", "test_checks_dof_ui.py")  # the tree, the Checks panel and status bar
SKILLS = ("test_skills_ui.py",)
BOM = ("test_bom_ui.py",)  # the BOM tab beside Components
STAGED = ("test_staged_ui.py",)  # an agent's changes as they land, Diff and the viewport
MODIFIED = ("test_modified_bought_ui.py",)  # a bought part machined to fit: tree badges, panel, Modify…, its card
TREE_FOCUS = ("test_tree_focus_ui.py",)  # a double-click on a model tree row: fly in to it (app/flyin.py)
TREE_THUMBS = ("test_tree_thumbs_ui.py",)  # each part's thumbnail beside its name in the model tree

# Paths ending with "/" match a directory. Multiple matching areas are unioned.
# Shared entry points (the window, controller, theme, kernel, project model) select
# the viewport probes, which open the window, build a project and pick in it: a
# change there that breaks one feature shows in that feature's probes only when
# the feature's own files change too. A file in no area (a new one) selects all probes.
SOURCE_AREAS = (
    (VIEWPORT, ("__init__.py", "app/__init__.py", "app/window.py", "app/controller.py", "app/main.py",
                "app/theme.py", "app/icons.py", "app/gusset.svg", "app/settings.py", "app/stall.py", "app/heap.py",
                "app/turns.py", "app/capture.py", "app/scripted.py", "kernel/", "geometry.py", "runtime.py",
                "provenance.py", "data/__init__.py", "verify/")),
    (VIEWPORT + ANNOTATIONS, ("topology.py",)),
    (VIEWPORT + TASKS, ("service.py", "project.py", "history.py")),
    (VIEWPORT + DIFF + ANNOTATIONS + THREADS + VISIBILITY + PART_DRAG + STAGED + TREE_FOCUS, ("app/viewer.py", "app/viewport.py", "app/scene.py", "app/look.py", "app/motion.py", "data/appearance.toml")),
    (VIEWPORT + ASSEMBLY + THREADS + WELD_DIFF, ("app/cosmetics.py", "data/welds.toml")),
    (THREADS, ("threads.py",)),
    (VIEWPORT + VENDOR, ("qtenv.py",)),
    (AGENT + FIRST_RUN + TASKS, ("app/agent_session.py", "agent/")),
    (AGENT + TASKS + BRIDGE + SCRATCHPAD, ("app/agent_panel.py",)),
    (ASSEMBLY + BRIDGE + MOCK + DIFF + ANNOTATIONS + PART_DRAG + TREE_DOF, ("assembly/", "app/assembly_panels.py", "data/joins.toml")),
    (BRIDGE + MOCK + ASSEMBLY + ANNOTATIONS, ("app/bridge_panels.py",)),  # the selection bar: pairs too
    (BRIDGE, ("bridge/", "data/bridge.toml", "data/mechanics.toml")),
    (CATALOG + PART_IMPORT + VENDOR, ("app/components_panel.py",)),
    (BOM, ("app/bom_panel.py", "assembly/bom.py", "assembly/tools.py")),
    (BOM + MODIFIED, ("assembly/bom.py",)),
    (CATALOG + THREADS + TREE_DOF, ("catalog/", "data/catalog.toml", "data/catalog_index.json", "data/catalogs/")),
    (CATALOG + VENDOR, ("webguard.py",)),
    (PART_IMPORT + DFM, ("part_import.py",)),
    (DFM + MOCK + ASSEMBLY + MAKERS + ANNOTATIONS + VISIBILITY + PART_DRAG + TREE_DOF + MODIFIED + TREE_FOCUS
     + TREE_THUMBS, ("app/panels.py",)),
    (TREE_THUMBS, ("app/tree_thumbs.py", "part_thumbnails.py", "data/appearance.toml", "catalog/thumbnail.py")),
    (MODIFIED, ("modify.py", "app/modify_dialog.py", "processes/modified.py")),
    (PART_DRAG, ("app/part_drag.py",)),
    (VISIBILITY, ("app/visibility.py",)),
    (ANNOTATIONS + LINE_CHAIN + VISIBILITY, ("app/annotations.py", "app/annotation_keys.py", "app/dimension_tool.py", "app/reference_tool.py",
                                "app/constrain.py", "app/line_chain.py", "data/annotations.toml")),
    (DFM + MAKERS + PART_IMPORT + THREADS, ("processes/", "makers/")),
    (DFM + MAKERS, ("data/casting.toml", "data/jlccnc.toml", "data/machines.toml", "data/machining.toml",
                    "data/makers.toml", "data/materials.toml", "data/pem.toml", "data/printing.toml",
                    "data/sheet_metal.toml", "data/threads.toml", "data/tube.toml", "data/turning.toml")),
    (ASSEMBLY, ("data/interference.toml",)),
    (REBUILD, ("processes/rebuild.py", "data/rebuild.toml")),
    (PART_IMPORT + REBUILD, ("import_review.py",)),
    (MAKERS + FIRST_RUN, ("app/maker_dialog.py", "app/stock.py")),
    (MOCK, ("app/mock_dialog.py", "mocks.py")),
    (TASKS + MODIFIED, ("app/task_panel.py", "app/task_report.py", "app/task_buttons.py", "tasks.py", "taskdiff.py")),
    (DIFF, ("app/diff_view.py", "app/diff_callouts.py", "partdiff.py", "versions.py")),
    (DIFF + MARKUP, ("app/markup.py",)),
    (DIFF + WELD_DIFF, ("cosmeticdiff.py",)),
    (SCRATCHPAD, ("app/showme.py", "showme_geometry.py")),
    (RENDER, ("render.py",)),
    (VENDOR, ("app/vendor_settings.py", "vendors/", "data/vendors.toml")),
    (FIRST_RUN, ("app/external.py",)),
    (SCRATCHPAD + TASKS, ("scratchpad.py", "app/scratchpad_view.py")),
    (STATUS, ("app/status_panel.py",)),
    (STATUS + BUSY_GEAR, ("activity.py",)),
    (BUSY_GEAR, ("app/busy_gear.py",)),
    (STAGED + PART_DRAG, ("app/staged.py", "app/incoming.py")),
    (STAGED + TREE_FOCUS + DIFF, ("app/flyin.py",)),  # the one fly-in: a join, a tree row's, a diff change's
    (SKILLS, ("skills.py", "app/skills_dialog.py")),
)
TEST_AREAS = {
    "test_incoming_ui.py": STAGED,  # deletion of the old animation probes
    **{target: (target,) for targets, _ in SOURCE_AREAS for target in targets},
    "test_ui_responsive.py": VIEWPORT,  # no short probe of its own
    "test_readme_screenshots.py": (),  # the README's pictures, taken by hand (GUSSET_README_SHOTS): no probe
}
# files no UI probe covers: the frozen build's smoke test and the provenance CLI
NO_PROBES = ("smoke.py", "validate.py")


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
    if relative in NO_PROBES:
        return frozenset()
    selected = frozenset(
        target for targets, paths in SOURCE_AREAS
        if any(relative.startswith(p) if p.endswith("/") else relative == p for p in paths)
        for target in targets
    )
    return selected or ALL_UI_PROBES
