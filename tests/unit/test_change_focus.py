"""Where an option card's zoomed pictures look (``partdiff.focus``, pure Python, synthetic diffs): changes close
together share one picture, changes far apart get their own (largest first, at most ``zoom_pictures``), and equal
changes far apart ("in 4 places") are shown by one of them."""

from gusset.partdiff import focus


def region(id_, kind, lo, hi, volume):
    return {"id": id_, "kind": kind, "min": lo, "max": hi, "volume": volume}


def test_a_boss_beside_a_hole_shares_one_picture():
    diff = {"regions": [region("R1", "added", [6, 1, 1], [14, 9, 3.5], 159.0),
                        region("R2", "removed", [11.5, 2.5, -1], [14.5, 5.5, 1], 14.0)],
            "groups": [{"regions": ["R1"], "pin": 1}, {"regions": ["R2"], "pin": 2}]}
    f = focus(diff)
    assert f == {"views": [{"min": [6, 1, -1], "max": [14.5, 9, 3.5], "pins": [1, 2], "places": None}], "more": 0}


def test_four_equal_holes_at_the_corners_show_one_of_them():
    holes = [region(f"R{i}", "removed", [x - 1.5, y - 1.5, -1], [x + 1.5, y + 1.5, 1], 14.1 - i * 0.01)
             for i, (x, y) in enumerate([(-19, -14), (19, -14), (-19, 14), (19, 14)], 1)]
    f = focus({"regions": holes, "groups": [{"regions": [h["id"] for h in holes]}]})
    assert f["views"] == [{"min": [-20.5, -15.5, -1], "max": [-17.5, -12.5, 1], "pins": [1], "places": 4}]


def test_changes_far_apart_get_their_own_pictures_largest_first():
    far = [region(f"R{i}", "added", [100 * i, 0, 0], [100 * i + 5, 5, 5], float(i)) for i in range(1, 6)]
    f = focus({"regions": far, "groups": [{"regions": [r["id"]], "pin": i} for i, r in enumerate(far, 1)]},
              opts={"zoom_pictures": 3})
    assert [v["pins"] for v in f["views"]] == [[5], [4], [3]] and f["more"] == 2


def test_no_change_has_nothing_to_zoom_onto():
    assert focus({"regions": [], "groups": []}) == {"views": [], "more": 0}
    # a feature change with no region (a hole that moved within itself) is left to View diff
    assert focus({"regions": [], "groups": [{"regions": [], "text": "hole moved"}]})["views"] == []
