"""A vendor catalog's spec filters (catalog/spec_filters.py): the Components panel's value chips per spec column,
narrowed in memory. Pure data, no Qt and no vendor."""

from __future__ import annotations

from gusset.catalog import spec_filters as sf


def _row(thread, lg, material="Steel", threading="Full"):
    return {"columns": {"Thread Size": thread, "Lg.": lg, "Threading": threading, "Material": material}}


ROWS = [_row("M3", "10 mm"), _row("M10", "20 mm"), _row("M2", "4 mm"), _row("M3", "10 mm", "Stainless"),
        _row("M2.5", "6 mm"), _row("M3", "40 mm", threading="Partial"), _row("M3", "6 mm")]


def test_sizes_sort_as_numbers():
    values = ["M10", "M2.5", "M3", "M2", "#10-32", "#4-40", '5/16"', '1/4"', '1-1/4"', '3/4"', "12 mm", "4 mm"]
    ordered = sorted(values, key=sf.value_key)
    assert ordered.index("M2") < ordered.index("M2.5") < ordered.index("M3") < ordered.index("M10")
    assert ordered.index("#4-40") < ordered.index("#10-32")
    assert ordered.index('1/4"') < ordered.index('5/16"') < ordered.index('3/4"') < ordered.index('1-1/4"')
    assert ordered.index("4 mm") < ordered.index("12 mm")


def test_facets_list_columns_in_order_with_counts_and_sizes_sorted():
    facets = sf.facets(ROWS, {})
    assert [f["column"] for f in facets] == ["Thread Size", "Lg.", "Threading", "Material"]
    assert facets[0]["values"] == [("M2", 1), ("M2.5", 1), ("M3", 4), ("M10", 1)]
    assert facets[1]["values"] == [("4 mm", 1), ("6 mm", 2), ("10 mm", 2), ("20 mm", 1), ("40 mm", 1)]


def test_a_pick_narrows_the_rows_and_the_other_columns_counts():
    picks = {"Thread Size": "M3"}
    assert len(sf.matching(ROWS, picks)) == 4
    facets = {f["column"]: f["values"] for f in sf.facets(ROWS, picks)}
    assert facets["Thread Size"] == [("M2", 1), ("M2.5", 1), ("M3", 4), ("M10", 1)]  # its own column: every choice
    assert facets["Lg."] == [("6 mm", 1), ("10 mm", 2), ("40 mm", 1)]  # 4 mm and 20 mm would leave nothing: hidden
    picks["Lg."] = "10 mm"
    assert [r["columns"]["Material"] for r in sf.matching(ROWS, picks)] == ["Steel", "Stainless"]
    facets = {f["column"]: f["values"] for f in sf.facets(ROWS, picks)}
    assert "Threading" not in facets  # one value left: nothing to choose
    assert facets["Material"] == [("Stainless", 1), ("Steel", 1)]


def test_a_column_of_one_value_has_no_chips_and_rows_without_columns_use_specs():
    rows = [{"specs": {"OD": "12 mm", "Lg.": "10 mm"}}, {"specs": {"OD": "12 mm", "Lg.": "12 mm"}}]
    assert [f["column"] for f in sf.facets(rows, {})] == ["Lg."]
    assert sf.matching(rows, {}) == rows and sf.matching(rows, {"Lg.": "12 mm"}) == rows[1:]
