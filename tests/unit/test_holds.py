"""What holds a component, in the model tree's words: "floating" only for what nothing holds (holds.py)."""

from gusset.assembly.holds import hold_text, holds_of, not_grounded_text

HOLDS = {"loose": {"kind": "floating", "free": 6}, "block": {"kind": "constrained", "free": 3},
         "wheel": {"kind": "on_floating", "free": 7, "on": "cart"}, "cart": {"kind": "floating", "free": 6}}


def test_hold_text_matches_the_tree():
    assert hold_text({"kind": "joint", "free": 1, "joint": "revolute"}) == "revolute · 1 DOF"
    assert hold_text({"kind": "constrained", "free": 3}) == "constrained · 3 DOF"
    assert hold_text({"kind": "on", "free": 1, "on": "arm"}) == "on arm · 1 DOF"
    assert hold_text({"kind": "on_floating", "free": 7, "on": "cart"}) == "on floating cart · 7 DOF"
    assert hold_text({"kind": "full", "free": 0}) == "fully constrained"
    assert hold_text({"kind": "floating", "free": 6}) == "floating"


def test_status_line_calls_only_what_nothing_holds_floating():
    names = ["loose", "block", "cart", "wheel"]
    assert not_grounded_text(names, HOLDS) == ("floating: loose, cart; block constrained · 3 DOF; "
                                               "wheel on floating cart · 7 DOF")
    assert not_grounded_text(["block"], HOLDS) == "nothing floating; block constrained · 3 DOF"
    assert not_grounded_text([], {}) == "nothing floating"
    assert not_grounded_text(["old"], {}) == "floating: old"  # a result without holds


def test_holds_of_reads_the_floating_instances():
    asm = {"floating": ["block"], "instances": [{"name": "block", "hold": HOLDS["block"]},
                                                {"name": "arm", "hold": {"kind": "joint", "free": 1, "joint": "revolute"}},
                                                {"name": "plate"}]}
    assert holds_of(asm) == {"block": HOLDS["block"]}
    assert holds_of(asm, ["arm", "plate"]) == {"arm": {"kind": "joint", "free": 1, "joint": "revolute"}}
