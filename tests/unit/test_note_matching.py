"""How Gusset matches the agent's notes to the changes it measured (pure Python, synthetic diffs): a note placed at a
removed hole takes that hole, a note naming two holes' sizes explains both, a note naming a screw takes its fastener
over a note naming only the plate it goes into, a note naming a new component explains it, and what propose_task
refuses as unexplained."""

from gusset.partdiff import match_notes
from gusset.taskdiff import number_changes
from gusset.tasks import explain_by_name, unexplained_parts

# the wall of a bracket: a Ø8.5 hole at z 18 filled in, a Ø22.5 pilot hole cut at z 25 (its region covers z 18) and
# four Ø3.4 holes, as Gusset measured the NEMA 17 mount
REGIONS = [{"id": "R1", "kind": "added", "min": [0, -16, 8], "max": [1.6, 16, 47], "volume": 1379.0},
           {"id": "R2", "kind": "removed", "min": [0, -11.25, 13.75], "max": [1.6, 11.25, 36.25], "volume": 401.0}]
GROUPS = [{"id": "G1", "kind": "added", "regions": ["R1"], "volume": 1379.0, "text": "new hole Ø3.4 ×4",
           "feature": {"kind": "hole", "change": "added", "to": 3.4, "at": [[0.8, -15.5, 9.5], [0.8, 15.5, 40.5]]}},
          {"id": "G2", "kind": "added", "regions": ["R2"], "volume": 401.0, "text": "new hole Ø22.5",
           "feature": {"kind": "hole", "change": "added", "to": 22.5, "at": [[0.8, 0, 25]]}},
          {"id": "G3", "kind": "removed", "regions": [], "volume": 0.0, "text": "hole Ø8.5 removed",
           "feature": {"kind": "hole", "change": "removed", "from": 8.5, "at": [[0.8, 0, 18]]}}]


def test_a_note_placed_at_a_filled_hole_takes_that_hole():
    notes = [{"what": "4 new holes Ø3.4", "where": [0.8, -15.5, 9.5]},
             {"what": "New Ø22.5 pilot hole", "where": [0.8, 0, 25]},
             {"what": "Hole at 18 mm removed", "where": [0.8, 0, 18]}]  # inside the pilot's region too
    m = match_notes(GROUPS, REGIONS, notes)
    assert m["notes"] == ["G1", "G2", "G3"] and m["unexplained"] == [] and m["also"] == {}


def test_a_note_naming_two_holes_sizes_explains_both():
    notes = [{"what": "Wall 30 -> 47 mm, 4 new holes Ø3.4", "where": [0.8, -15.5, 9.5]},
             {"what": "Hole Ø8.5 at 18 mm removed -> Ø22.5 pilot hole at 25 mm", "where": [0.8, 0, 25]}]
    m = match_notes(GROUPS, REGIONS, notes)
    assert m["notes"] == ["G1", "G2"] and m["also"] == {"G3": 1} and m["unexplained"] == []


def change(id_, kind, name, instances, subject=None, source=None, text=""):
    c = {"id": id_, "kind": kind, "change": "added", "name": name, "instances": instances, "text": text or name}
    if subject:
        c.update(subject=subject, source=source or subject)
    return c


def test_a_note_naming_the_screw_takes_its_fastener_over_one_naming_the_plate():
    changes = [change("A1", "joint", "stepper_on_bracket", ["bracket", "stepper"]),
               change("A2", "fastener", "fasten_screw_1", ["bracket", "screw_1"], "screw_1", "shcs_m3x5"),
               change("A3", "fastener", "fasten_screw_2", ["bracket", "screw_2"], "screw_2", "shcs_m3x5")]
    notes = [{"part": "assembly", "what": "New joint stepper_on_bracket: the shaft on the bracket's pilot hole"},
             {"part": "assembly", "what": "Added 2 x shcs_m3x5 through the wall"}]
    numbered = number_changes(changes, notes, first=4)
    assert [c["pin"] for c in changes] == [4, 5, 5]
    assert [(n["n"], n["changes"]) for n in numbered] == [(4, ["A1"]), (5, ["A2", "A3"])]


def test_a_screw_named_like_a_word_goes_to_the_note_that_also_names_its_component():
    changes = [change("A1", "fastener", "screw_in_bracket", ["bracket", "screw"], "screw", "shcs_m5x16")]
    notes = [{"part": "assembly", "what": "Knob turned so its set screw faces the bracket"},
             {"part": "assembly", "what": "Swapped screw_2 for screw, a new M5 x 16 (shcs_m5x16)"}]
    number_changes(changes, notes, first=1)
    assert changes[0]["pin"] == 2


def entry(name, status, kind="component", changes=(), groups=()):
    return {"name": name, "kind": kind, "status": status, "changes": list(changes),
            "diff": {"groups": [dict(g) for g in groups]}}


def test_a_note_naming_a_component_or_its_instance_explains_it():
    scene = {"screw_1": {"source": "shcs_m3x5"}, "bracket": {"source": "bracket"}}
    by_name = entry("shcs_m3x5", "added", groups=[{"id": "G1", "pin": "?", "text": "new part"}])
    by_instance = entry("shcs_m3x5", "added", groups=[{"id": "G1", "pin": "?", "text": "new part"}])
    bracket = entry("bracket", "modified", "part", [{"what": "New Ø3.4 holes", "n": 1}])
    explain_by_name([bracket, by_name], [{"n": 2, "part": "assembly", "what": "Added 4 x shcs_m3x5"}], scene)
    assert by_name["explained_by"] == [2] and by_name["diff"]["groups"][0]["pin"] == 2
    explain_by_name([bracket, by_instance], [{"n": 2, "part": "assembly", "what": "Fastened screw_1 in it"}], scene)
    assert by_instance["explained_by"] == [2]
    # a note naming the component wins over one that only happens to use an instance's name ("its set screw")
    word = entry("shcs_m5x16", "added")
    explain_by_name([word], [{"n": 1, "part": "assembly", "what": "Knob turned so its set screw faces the bracket"},
                             {"n": 2, "part": "assembly", "what": "Swapped screw_2 for screw, an M5 x 16 (shcs_m5x16)"}],
                    {"screw": {"source": "shcs_m5x16"}})
    assert word["explained_by"] == [2]
    alone = entry("shcs_m3x5", "added")
    explain_by_name([alone], [{"n": 1, "part": "assembly", "what": "Added some screws"}], scene)
    assert "explained_by" not in alone


def test_what_propose_task_refuses_as_unexplained():
    notes = [{"n": 2, "part": "assembly", "what": "Added 4 x shcs_m3x5", "why": "M3 holes in the motor"},
             {"n": 3, "part": "assembly", "what": "Dropped screw_9"}]
    ok = [entry("bracket", "modified", "part", [{"what": "Wall 30 -> 47", "n": 1}]),  # a change needs no why
          dict(entry("shcs_m3x5", "added"), explained_by=[2])]
    removed = dict(change("A1", "fastener", "fasten_screw_9", ["plate", "screw_9"], "screw_9"), change="removed",
                   text="− fastener screw_9 from plate", pin=3)
    assert unexplained_parts(ok, [], notes) == []
    assert unexplained_parts(ok + [entry("knob", "modified", "part"), entry("nut", "deleted")], [removed], notes) == [
        "knob (part changed): no note explains it", "nut (component removed): no note explains it",
        "assembly − fastener screw_9 from plate: note 3 does not say why"]
    assert unexplained_parts([entry("lever", "added", "part", [{"what": "New lever", "n": 1}])], [], []) == [
        "lever (part added): its note does not say why"]
    assert unexplained_parts([], [dict(removed, pin="?")], []) == [
        "assembly − fastener screw_9 from plate: no note explains it"]


def test_the_card_shows_the_note_that_explains_a_component_under_it(tmp_path):
    from gusset.app.task_report import revision_html

    rev = {"parts": [dict(entry("shcs_m3x5", "added", groups=[{"id": "G1", "pin": 2, "text": "new part"}]),
                          explained_by=[2])],
           "assembly": {"notes": [{"n": 2, "what": "Added 4 x shcs_m3x5", "why": "M3 holes in the motor"}],
                        "changes": []}, "checks": {}}
    html = revision_html({"id": "T-1"}, rev, tmp_path, 340)
    part = html[html.index("shcs_m3x5"):html.index("Added 4 x shcs_m3x5")]
    assert "Unexplained" not in html and "Found" not in html and "&nbsp;2&nbsp;" in part
    assert html.count("M3 holes in the motor") == 2  # under the component and in the assembly's notes
