"""Renaming and removing a datum where it is written (a part's DATUMS, a component's [datums]), and what uses one."""

import pytest

from gusset.assembly import datums

PART = '''from build123d import *
from gusset import Tube, made

PART = made(by="oshcut", process=Tube(material="6063-T52", profile="round", size=25.4, wall=3.175))
result = PART.builder().part()

DATUMS = {
    "pivot": Axis((0, 0, 400), (1, 0, 0)),  # the swing arm turns about it
    "axle": Axis((0, 0, 30),
                 (1, 0, 0)),
    "centre_plane": Plane(origin=(0, 0, 0), z_dir=(1, 0, 0)),  # the wheel's mid plane
}
'''

ASSEMBLY = '''from gusset.assembly import *

ASSEMBLY = Assembly("t")
ASSEMBLY.add("left", "swingarm", ground=True)
ASSEMBLY.add("right", "swingarm")
ASSEMBLY.add("axle")
ASSEMBLY.revolute("spin", datum("left", "axle"), frame("axle", "axis"))
ASSEMBLY.dimension("span", point(datum("right", "pivot"), "start"), frame("axle", "axis"))
ASSEMBLY.constrain("square", "perpendicular", datum("axle", "pivot"), frame("left", "mount"))
'''


def test_part_rename_keeps_the_rest_byte_for_byte():
    new = datums.rename_in_part(PART, "centre_plane", "mid_plane")
    assert new == PART.replace('"centre_plane"', '"mid_plane"')
    assert datums.part_datums(new) == ["pivot", "axle", "mid_plane"]


def test_part_remove_takes_its_lines_and_comment():
    new = datums.remove_from_part(PART, "pivot")
    assert "pivot" not in new and "turns about" not in new and new.count("\n") == PART.count("\n") - 1
    new = datums.remove_from_part(PART, "axle")  # an entry over two lines
    assert datums.part_datums(new) == ["pivot", "centre_plane"] and "(0, 0, 30)" not in new
    assert new.count("\n") == PART.count("\n") - 2


def test_part_remove_on_one_line():
    code = 'DATUMS = {"a": Axis((0, 0, 0), (1, 0, 0)), "b": Plane.XY}\n'
    assert datums.remove_from_part(code, "a") == 'DATUMS = {"b": Plane.XY}\n'
    assert datums.part_datums(datums.remove_from_part(code, "b")) == ["a"]


def test_part_refuses_what_it_cannot_edit():
    with pytest.raises(datums.DatumError, match="no 'nope'"):
        datums.rename_in_part(PART, "nope", "x")
    with pytest.raises(datums.DatumError, match="not written as a dict"):
        datums.remove_from_part('DATUMS = dict(a=Plane.XY)\n', "a")
    with pytest.raises(datums.DatumError, match="not written as a dict"):
        datums.remove_from_part('result = 1\n', "a")


TOML = '''[source]
kind = "library"

[datums]
inline = { kind = "axis", origin = [0, 0, 0], z = [0, 0, 1] }

[datums.bore]
kind = "axis"
origin = [0, 0, 0]
z = [0, 0, 1]

[frames.mount]
origin = [0, 0, 0]
z = [0, 0, 1]
'''


def test_toml_rename_and_remove():
    new = datums.rename_in_toml(TOML, "bore", "shaft")
    assert "[datums.shaft]" in new and set(datums._table(new)) == {"inline", "shaft"}
    new = datums.rename_in_toml(TOML, "inline", "hub")
    assert set(datums._table(new)) == {"hub", "bore"}
    new = datums.remove_from_toml(TOML, "bore")
    assert set(datums._table(new)) == {"inline"} and "[frames.mount]" in new
    new = datums.remove_from_toml(TOML, "inline")
    assert set(datums._table(new)) == {"bore"}
    with pytest.raises(datums.DatumError, match="no 'mount'"):
        datums.remove_from_toml(TOML, "mount")  # a frame, not a datum


def test_users_on_any_instance_of_the_part():
    assert datums.instances_of(ASSEMBLY, "swingarm") == {"left", "right"}
    assert datums.users(ASSEMBLY, "swingarm", "axle") == ["spin"]
    assert datums.users(ASSEMBLY, "swingarm", "pivot") == ["span"]  # inside point(...), on the other instance
    assert datums.users(ASSEMBLY, "swingarm", "centre_plane") == []
    assert datums.users(ASSEMBLY, "axle", "pivot") == ["square"]
