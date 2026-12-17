"""The whole-task diff's assembly side (gusset.taskdiff): what a task changed in the assembly, the note numbers its
pins get, and the viewer's spec. Pure Python, synthetic solver results."""

import math

import pytest

from gusset.taskdiff import assembly_changes, change_items, movement, number_changes, task_spec

ID = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]


def at(x=0.0, y=0.0, z=0.0, turn=0.0):
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return [c, -s, 0, x, s, c, 0, y, 0, 0, 1, z]


def inst(name, source=None, placement=ID, kind="component"):
    return {"name": name, "source": source or name, "ok": True, "placement": placement, "brep": f"/cache/{source or name}.brep",
            "kind": kind, "provenance": {"tag": "BOUGHT"}}


def joint(name, a, b, type_="rigid", values=None, origin=(0, 0, 0), fasten=None):
    j = {"name": name, "type": type_, "a": {"instance": a, "label": f"{a} · face 1"},
         "b": {"instance": b, "label": f"{b} · head"}, "values": values or {}, "offset": [0, 0, 0],
         "offset_rotate": [0, 0, 0], "limits": {}, "world": {"origin": list(origin)}}
    if fasten:
        j["fasten"] = {"screw": fasten}
    return j


def asm(instances, joints, tree=()):
    return {"ok": True, "instances": instances, "joints": joints, "tree": list(tree)}


BEFORE = asm([inst("plate", kind="part"), inst("bearing"), inst("shaft", kind="part"), inst("knob", kind="part"),
              inst("screw_1", "screw"), inst("screw_2", "screw"), inst("lever", kind="part", placement=at(50))],
             [joint("in_bore", "plate", "bearing"),
              joint("spin", "bearing", "shaft", "revolute", {"angle": 0.0}, (0, 0, 2)),
              joint("knob_on", "shaft", "knob", origin=(0, 0, 40)),
              joint("fasten_screw_1", "plate", "screw_1", fasten="screw_1", origin=(-30, -20, 8)),
              joint("fasten_screw_2", "plate", "screw_2", fasten="screw_2", origin=(-30, 20, 8))])

AFTER = asm([inst("plate", kind="part"), inst("bearing"), inst("shaft", kind="part", placement=at(turn=90)),
             inst("knob", kind="part", placement=at(turn=90)), inst("screw_1", "screw"),
             inst("lever", kind="part", placement=at(60)), inst("screw_3", "screw", at(30, 20, 8)),
             inst("washer", placement=at(0, 0, 9))],
            [joint("in_bore", "plate", "bearing"),
             joint("spin", "bearing", "shaft", "revolute", {"angle": 90.0}, (0, 0, 2)),
             joint("knob_on", "shaft", "knob", origin=(0, 0, 40)),
             joint("fasten_screw_1", "plate", "screw_1", fasten="screw_1", origin=(-30, -20, 8)),
             joint("fasten_screw_3", "plate", "screw_3", fasten="screw_3", origin=(30, 20, 8))],
            tree=[{"parent": "plate", "child": "bearing", "joint": "in_bore"},
                  {"parent": "bearing", "child": "shaft", "joint": "spin"},
                  {"parent": "shaft", "child": "knob", "joint": "knob_on"}])


def test_movement():
    assert movement(ID, at(3, 4)) == pytest.approx((5.0, 0.0))
    assert movement(ID, at(turn=90)) == pytest.approx((0.0, 90.0))
    assert movement(None, ID) == (0.0, 0.0)


def test_assembly_changes_name_joints_fasteners_and_components():
    changes = assembly_changes(BEFORE, AFTER, centers={"washer": [0, 0, 1], "lever": [5, 0, 0]})
    texts = {c["id"]: c["text"] for c in changes}
    assert list(texts.values()) == [
        "+ fastener screw_3 in plate",
        "spin: angle 0 → 90° (moves shaft, knob)",
        "− fastener screw_2 from plate",
        "+ washer",
        "lever moved 10.0 mm",
    ]
    fasten = changes[0]
    assert fasten["kind"] == "fastener" and fasten["point"] == [30, 20, 8]
    assert [b["instance"] for b in fasten["bodies"]] == ["screw_3"] and fasten["bodies"][0]["kind"] == "added"
    spin = changes[1]
    assert spin["change"] == "changed" and spin["instances"] == ["bearing", "shaft", "knob"]
    assert [(b["instance"], b["kind"], b["far"]) for b in spin["bodies"]] == [("shaft", "moved", False),
                                                                             ("knob", "moved", False)]
    removed = changes[2]
    assert removed["change"] == "removed" and removed["bodies"][0]["instance"] == "screw_2"
    assert changes[3]["point"] == [0, 0, 10] and changes[3]["kind"] == "component"  # its centre, where it sits
    lever = changes[4]
    assert lever["kind"] == "moved" and lever["point"] == [65, 0, 0] and lever["bodies"][0]["far"]
    assert [c["id"] for c in changes] == ["A1", "A2", "A3", "A4", "A5"]


def test_a_changed_part_draws_itself_and_a_new_part_is_its_own_entry():
    changes = assembly_changes(BEFORE, AFTER, touched={"knob": "modified", "washer": "added"})
    spin = next(c for c in changes if c["name"] == "spin")
    assert [b["instance"] for b in spin["bodies"]] == ["shaft"]  # the knob's own entry draws it
    assert not any(c["name"] == "washer" for c in changes)  # the new part's entry shows it, all green
    assert assembly_changes(BEFORE, {"ok": False}) == []
    first = assembly_changes(None, AFTER)
    assert first and {c["change"] for c in first} == {"added"}


def test_numbers_follow_the_parts_notes_and_names_pick_the_note():
    changes = assembly_changes(BEFORE, AFTER)
    notes = [{"part": "assembly", "what": "Lever slides out 10 mm"},
             {"part": "assembly", "what": "Turned the knob to 90°"},
             {"part": "assembly", "what": "Swapped screw_2 for screw_3"}]
    numbered = number_changes(changes, notes, first=3)
    assert [(c["text"].split(" (")[0], c["pin"]) for c in changes] == [
        ("+ fastener screw_3 in plate", 5), ("spin: angle 0 → 90°", 4), ("− fastener screw_2 from plate", 5),
        ("+ washer", "?"), ("lever moved 10.0 mm", 3)]
    assert [(n["n"], n["changes"]) for n in numbered] == [(3, ["A5"]), (4, ["A2"]), (5, ["A1", "A3"])]
    # a note that names nothing takes the first change left; with no notes every change is "?"
    changes = assembly_changes(BEFORE, AFTER)
    number_changes(changes, [{"part": "assembly", "what": "Tidied up"}], first=1)
    assert [c["pin"] for c in changes] == [1, "?", "?", "?", "?"]


def test_task_diff_does_not_repeat_an_assembly_note_that_explains_two_changes(tmp_path):
    changes = assembly_changes(BEFORE, AFTER)
    notes = number_changes(changes, [{"part": "assembly", "what": "Swapped screw_2 for screw_3"}], first=1)
    assert [c["pin"] for c in changes].count(1) == 2
    spec = task_spec(tmp_path, {"id": "T-1", "revisions": [
        {"rev": 1, "assembly": {"changes": changes, "notes": notes}}]})
    explained = [p for p in spec["pins"] if not p["unexplained"]]
    assert [(p["label"], p["text"]) for p in explained] == [("1", "Swapped screw_2 for screw_3")]
    assert explained[0]["points"] == [[30.0, 20.0, 8.0], [-30.0, 20.0, 8.0]]


def test_mounting_pattern_keeps_all_holes_and_screws_in_old_task(tmp_path):
    """T2 shape: one new screw source, four placements, and an old host-only match for every fastener."""
    holes = [[0, y, z] for z in (10, 40) for y in (-15, 15)]
    screws = [f"screw_{i}" for i in range(4)]
    before = asm([inst("plate")], [])
    pattern = list(zip(screws, holes, strict=True))
    after = asm([inst("plate"), inst("motor"), *(inst(n, "m3", at(0, y, z)) for n, (_, y, z) in pattern)],
                [joint("motor_mount", "plate", "motor", origin=(0, 0, 25)),
                 *(joint(f"fasten_{n}", "plate", n, origin=p, fasten=n) for n, p in pattern)])
    changes = assembly_changes(before, after, touched={"plate": "modified", "m3": "added", "motor": "added"})
    notes = number_changes(changes, [{"what": "motor_mount seats the motor on the plate"},
                                     {"what": f"Installed {', '.join(screws)} through the plate"}], first=3)
    assert [c["pin"] for c in changes] == [3, 4, 4, 4, 4]
    for c in changes:
        c.pop("screw", None)
        c["pin"] = 3  # snapshots saved before the screw-specific matching
    parts = [
        {"name": "plate", "status": "modified", "diff": {"after": "plate.brep", "groups": [
            {"id": "G1", "pin": 1, "points": holes, "text": "four holes"}]}},
        {"name": "m3", "status": "added", "explained_by": [2], "diff": {"after": "m3.brep",
         "regions": [{"id": "R1", "centroid": [1, 0, 0]}],
         "groups": [{"id": "G1", "pin": "?", "points": [[1, 0, 0]], "text": "new screw"}]}},
    ]
    spec = task_spec(tmp_path, {"id": "T-2", "revisions": [{"rev": 2, "parts": parts,
                     "scene": {"after": {e["name"]: e for e in after["instances"]}},
                     "assembly": {"changes": changes, "notes": notes}}]})
    assert spec["bodies"][0]["pins"][0]["points"] == holes
    assert [b["instance"] for b in spec["bodies"][1:]] == screws
    assert not spec["additions_only"]
    assert all(b["pins"][0]["point"] == [1, 0, 0] and b["pins"][0]["label"] == "2" for b in spec["bodies"][1:])
    motor_note, fastener_note = spec["pins"]
    assert motor_note["label"] == "3" and motor_note["points"] == [[0, 0, 25]]
    assert fastener_note["label"] == "4" and fastener_note["part"] == "m3"
    assert fastener_note["points"] == [[1, y, z] for _, y, z in holes]


def test_task_spec_places_every_part_and_numbers_every_pin(tmp_path):
    entry = {"name": "knob", "kind": "part", "status": "modified", "changes": [{"what": "x", "n": 1}],
             "before": {"tag": "PRINTED"}, "after": {"tag": "PRINTED", "maker": "homegrown"},
             "diff": {"before": "r1-knob-before.brep", "after": "r1-knob-after.brep", "added": "r1-knob-added.brep",
                      "removed": None, "regions": [{"id": "R1", "centroid": [0, 0, 11]}],
                      "groups": [{"id": "G1", "kind": "added", "regions": ["R1"], "text": "+9 mm³ added", "pin": 1}]}}
    changes = assembly_changes(BEFORE, AFTER, touched={"knob": "modified"})
    number_changes(changes, [{"part": "assembly", "what": "Turned the knob"}], first=2)
    for c in changes:
        for b in c["bodies"]:
            b["file"] = f"r1-{b.pop('source', b['instance'])}.brep"
    task = {"id": "T-4", "versions": {"knob": [2, 3]},
            "revisions": [{"rev": 1, "parts": [entry], "assembly": {"changes": changes},
                           "scene": {"before": {"knob": {"source": "knob", "placement": ID}},
                                     "after": {"knob": {"source": "knob", "placement": at(turn=90)}}}}]}
    spec = task_spec(tmp_path, task)
    assert spec["task"] == "T-4" and spec["rev"] == 1 and spec["scope"] == "task"
    knob = spec["bodies"][0]
    assert knob["instance"] == "knob" and knob["placement"] == at(turn=90) and knob["before_placement"] == ID
    assert knob["label"] == "knob v2 → v3" and knob["after"] == str(tmp_path / "r1-knob-after.brep")
    assert [p["label"] for p in knob["pins"]] == ["1"]
    kinds = [(b["instance"], [k for k in ("before", "after", "added", "removed") if b.get(k)]) for b in spec["bodies"][1:]]
    assert ("screw_3", ["after", "added"]) in kinds and ("screw_2", ["before", "removed"]) in kinds
    assert ("shaft", ["after"]) in kinds and ("shaft", ["before"]) in kinds  # turned in place: no red ghost
    assert ("lever", ["before", "removed"]) in kinds  # moved 10 mm: its old place see-through red
    assert {"knob", "shaft", "screw_2", "screw_3", "lever", "washer"} <= set(spec["hide"])
    assert [(g["part"], g["pin"]) for g in spec["groups"]][:3] == [("knob", 1), ("assembly", "?"), ("assembly", 2)]
    assert [p["label"] for p in spec["pins"]] == ["?", "2", "?", "?", "?"]
    with pytest.raises(ValueError):
        task_spec(tmp_path, {"id": "T-5", "revisions": []})


def test_a_changed_join_is_a_joint_change():
    """A rigid joint that now says it is held another way is a changed joint, named by its join."""

    before = joint("seat", "plate", "block")
    after = dict(before, join={"kind": "fastened", "screws": ["screw_1"]}, join_label="fastened by screw_1")
    a = asm([inst("plate", kind="part"), inst("block", kind="part")], [before])
    b = asm([inst("plate", kind="part"), inst("block", kind="part")], [after])
    changes = assembly_changes(a, b)
    assert [(c["kind"], c["change"], c["text"]) for c in changes] == [
        ("joint", "changed", "seat changed: held unassigned → fastened by screw_1")]


def test_a_screw_removed_with_its_fastener_does_not_change_its_joint():
    """Removing a screw takes it out of its joint's fastened list: the fastener's own change says so."""
    held = joint("seat", "plate", "block")
    before = asm([inst("plate", kind="part"), inst("block", kind="part"), inst("screw_1", "screw")],
                 [dict(held, join={"kind": "fastened", "screws": ["screw_1"]}),
                  joint("fasten_screw_1", "block", "screw_1", fasten="screw_1")])
    after = asm([inst("plate", kind="part"), inst("block", kind="part")],
                [dict(held, join={"kind": "fastened", "screws": []})])
    assert [(c["kind"], c["change"]) for c in assembly_changes(before, after)] == [("fastener", "removed")]


def test_change_items_list_every_note_once_in_order_with_its_kind_and_targets(tmp_path):
    """The diff's list (taskdiff.change_items): one row per note number, the fullest wording of it, a kind for its
    colour (added, removed, changed; ? unexplained), the body or world points it is at, and the instances it is
    about; a note no change took still gets a row, on the instances it names."""
    entry = {"name": "knob", "kind": "part", "status": "modified", "changes": [{"what": "Grip ribs", "n": 1}],
             "after": {"tag": "PRINTED"},
             "diff": {"before": "b.brep", "after": "a.brep", "added": "add.brep", "removed": "rem.brep",
                      "regions": [{"id": "R1", "kind": "added", "centroid": [0, 0, 11], "min": [-1, -1, 10],
                                   "max": [1, 1, 12]},
                                  {"id": "R2", "kind": "removed", "centroid": [5, 0, 0], "min": [4, -1, -1],
                                   "max": [6, 1, 1]}],
                      "groups": [{"id": "G1", "kind": "added", "regions": ["R1"], "text": "+9 mm³ added", "pin": 1},
                                 {"id": "G2", "kind": "removed", "regions": ["R2"], "text": "−2 mm³ removed",
                                  "pin": "?"}]}}
    changes = assembly_changes(BEFORE, AFTER, touched={"knob": "modified"})
    notes = number_changes(changes, [{"part": "assembly", "what": "Turned the knob a quarter turn on spin"},
                                     {"part": "assembly", "what": "Swapped screw_2 for screw_3"},
                                     {"part": "assembly", "what": "Added a washer under the knob"}], first=2)
    for c in changes:
        for b in c["bodies"]:
            b["file"] = f"r1-{b.pop('source', b['instance'])}.brep"
    scene = {"before": {e["name"]: e for e in BEFORE["instances"]}, "after": {e["name"]: e for e in AFTER["instances"]}}
    spec = task_spec(tmp_path, {"id": "T-6", "revisions": [{"rev": 1, "parts": [entry], "scene": scene,
                                                             "assembly": {"changes": changes, "notes": notes}}]})
    items = change_items(spec)
    rows = [(it["label"], it["kind"]) for it in items]
    assert rows[:4] == [("1", "added"), ("2", "changed"), ("3", "changed"), ("4", "added")]
    assert all(label == "?" for label, _ in rows[4:]) and len({it["key"] for it in items}) == len(items)
    ribs, turn, swap, washer = items[:4]
    assert ribs["text"] == "Grip ribs" and ribs["bodies"] == [0]
    assert ribs["targets"] == [{"body": 0, "points": [[0, 0, 11]], "boxes": [[[-1, -1, 10], [1, 1, 12]]]}]
    assert turn["text"] == "Turned the knob a quarter turn on spin" and "shaft" in turn["instances"]
    assert {"screw_2", "screw_3"} <= set(swap["subjects"])  # one added, one removed: changed
    assert washer["subjects"] == ["washer"] and washer["targets"][0]["points"] == [[0.0, 0.0, 9.0]]
    unexplained = next(it for it in items if it["text"] == "−2 mm³ removed")
    assert unexplained["kind"] == "unexplained" and unexplained["bodies"] == [0]
    loose = task_spec(tmp_path, {"id": "T-7", "revisions": [{"rev": 1, "parts": [entry], "scene": scene, "assembly": {
        "changes": [], "notes": [{"n": 2, "part": "assembly", "what": "Added washer and screw_3 under the knob"}]}}]})
    note = change_items(loose)[1]  # no change took the note: a row on the instances it names
    assert (note["label"], note["kind"], note["subjects"], note["targets"]) == ("2", "added", ["screw_3", "washer"], [])
    one = change_items({"part": "bracket", "pins": [
        {"label": "1", "point": [0, 0, 0], "text": "Hole Ø3.4 → Ø5.1", "kind": "changed"},
        {"label": "1", "point": [9, 0, 0], "text": "Hole Ø3.4 → Ø5.1", "kind": "changed"}]})
    assert [(it["label"], it["kind"], len(it["targets"])) for it in one] == [("1", "changed", 2)]


def test_an_existing_source_replaces_a_mock_in_the_same_slot(tmp_path):
    before = {"ok": True, "instances": [inst("roller", "placeholder", at(1))]}
    after = {"ok": True, "instances": [inst("roller", "wheel", at(2))]}
    changes = assembly_changes(before, after, touched={"placeholder": "deleted"})
    added, = changes
    assert (added["kind"], added["change"]) == ("component", "added")
    added["bodies"][0]["file"] = "wheel.brep"
    added.update(pin=2, reason="Support the carriage")
    rev = {"rev": 1, "parts": [{"name": "placeholder", "status": "deleted", "diff": {"before": "old.brep"}}],
           "scene": {"before": {"roller": before["instances"][0]}, "after": {"roller": after["instances"][0]}},
           "assembly": {"changes": changes}}
    spec = task_spec(tmp_path, {"id": "T-1", "revisions": [rev]})
    body, = spec["bodies"]
    assert body["before_placement"] == at(1) and body["placement"] == at(2)
    assert body["replaces"] == "placeholder"
    assert all(pin["point"] is not None for pin in body["pins"])  # offscreen renders need real anchors
    children = [c for row in change_items(spec) for c in row["children"]]
    assert [c["kind"] for c in children] == ["added"]
    assert "wheel" in children[0]["text"]


def test_non_geometric_edit_uses_staged_detail_or_saved_note(tmp_path):
    entry = {"name": "pad", "status": "modified", "reason": "Control the fit",
             "before": {"size": [2, 3, 4]}, "after": {"size": [2, 3, 4]},
             "diff": {"before": "old.brep", "after": "new.brep", "groups": []}}
    task = {"id": "T-1", "revisions": [{"rev": 1, "parts": [entry]}]}
    entry["changes"] = [{"n": 1, "what": "Edge tolerance ±0.2 → ±0.1 mm"}]
    for key in ("changes", "what"):
        row, = change_items(task_spec(tmp_path, task))
        child, = row["children"]
        assert child["kind"] == "changed"
        assert "Edge tolerance ±0.2 → ±0.1 mm" in child["text"]
        if key == "changes":
            entry["what"] = entry.pop("changes")[0]["what"]


def test_joint_and_constraint_belong_to_the_part_even_without_a_move(tmp_path):
    from gusset.taskdiff import playback_context, scene_of

    before = asm([inst("plate"), inst("idler")], [])
    after = asm([inst("plate"), dict(inst("idler"), placed_by="seat")], [joint("seat", "plate", "idler")])
    after["annotations"] = {"constraints": [
        {"name": "centre", "kind": "concentric", "refs": ["plate/face/1", "idler/face/1"],
         "anchors": [["plate", [0, 0, 0]], ["idler", [0, 0, 0]]]}
    ]}
    assemblies = {"before": before, "after": after}
    changes = assembly_changes(before, after)
    for i, change in enumerate(changes, 1):
        change.update(reason="Hold the idler on centre.", pin=i)
    revision = {"rev": 1, "assembly": {"changes": changes},
                "scene": {side: scene_of(a) for side, a in assemblies.items()},
                "playback": playback_context(assemblies, {"idler"}, {"seat": [0, 1, 0]})}
    spec = task_spec(tmp_path, {"id": "T-1", "revisions": [revision]})
    row, = change_items(spec)
    line, = row["children"]
    assert line["name"] == "idler" and line["kind"] == "changed"
    assert line["text"] == "idler · Changed"
    assert line["joints"] == ["+ rigid joint plate↔idler"]
    assert line["constraints"] == ["+ concentric centre: plate/face/1 ↔ idler/face/1"]
    assert line["playback"]["direction"] == [0, 1, 0]
    assert line["playback"]["after"]["joint"] == "seat"
