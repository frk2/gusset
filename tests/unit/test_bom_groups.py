"""The BOM panel's view (assembly/bom.py): each line's supplier, prices from a cached live quote or a vendor's price
breaks, and the groups' piece counts, lead times and totals with the lines Gusset has no price for."""

from gusset.assembly import bom


def _asm():
    def inst(name, source, prov):
        return {"name": name, "source": source, "provenance": prov}

    made = {"kind": "made", "process": "sheet_metal", "material": "5052-H32", "thickness": 2.0, "maker": "oshcut",
            "maker_name": "OSH Cut"}
    jlc = {"kind": "made", "process": "machined", "material": "6061-T6", "stock": [40, 46, 40], "maker": "jlccnc",
           "maker_name": "JLCCNC"}
    lib = {"kind": "bought", "vendor": "library", "library": {"generator": "bd_warehouse.fastener.HexNut", "size": "M5",
                                                              "order_as": {"vendor": "mcmaster", "search": "M5 nut"}}}
    mcm = {"kind": "bought", "vendor": "mcmaster", "part_number": "12345A678"}
    own = {"kind": "bought", "vendor": "own", "description": "end cap"}
    mock = {"kind": "mock", "becomes": "either"}
    return {"instances": [inst("plate", "plate", made), inst("plate2", "plate", made), inst("block", "block", jlc),
                          *[inst(f"nut{i}", "nut", lib) for i in range(4)], inst("bush", "bush", mcm),
                          inst("bush2", "bush", mcm), inst("bush3", "bush", mcm), inst("cap", "cap", own),
                          inst("pump", "pump", mock)]}


def test_rows_name_their_supplier():
    rows = {r["name"]: r for r in bom.rows(_asm(), {"plate": [{"part_number": "CLS-M3-1", "quantity": 2}]})}
    assert (rows["plate"]["supplier"], rows["plate"]["supplier_kind"], rows["plate"]["maker_id"]) == \
        ("OSH Cut", "maker", "oshcut")
    assert (rows["nut"]["supplier"], rows["nut"]["buy_vendor"], rows["nut"]["buy_pn"]) == ("McMaster-Carr", "mcmaster", "")
    assert (rows["bush"]["supplier"], rows["bush"]["buy_pn"]) == ("McMaster-Carr", "12345A678")
    assert rows["cap"]["supplier"] == bom.NO_VENDOR and rows["pump"]["supplier"] == bom.TO_BE_DECIDED
    assert rows["CLS-M3-1"]["supplier"] == "OSH Cut" and rows["CLS-M3-1"]["qty"] == 4  # pressed in by the shop
    assert "supplier" not in bom.to_csv(list(rows.values())).splitlines()[0]  # the CSV keeps its columns


def test_live_price_scales_another_quantity_as_an_estimate():
    quote = {"maker_name": "OSH Cut", "qty": 1, "price": {"quantity": 1, "options": [
        {"name": "Expedited", "days": 3, "total": 61.0}, {"name": "Standard", "days": 8, "total": 29.0}]}}
    same = bom.live_price(1, quote)
    assert same["total"] == 29.0 and not same["estimate"] and same["days"] == 8 and same["lead"] == "8 business days"
    two = bom.live_price(2, quote)
    assert two["total"] == 58.0 and two["estimate"] and "check live at 2" in two["note"]
    assert bom.live_price(1, quote, stale=True)["estimate"]
    assert bom.live_price(1, {"price": {"options": []}}) is None


def test_vendor_price_buys_whole_packs_at_the_break():
    lookup = {"price_text": "$4.10 per pack of 2", "price": [
        {"quantity": "1-9 Packs", "price": 4.10}, {"quantity": "10 or more", "price": 3.69}]}
    one = bom.vendor_price(3, lookup)  # 3 pieces: 2 packs of 2
    assert one["total"] == 8.20 and one["unit_text"] == "$4.10 / pack of 2" and one["packs"] == 2
    many = bom.vendor_price(25, lookup)  # 13 packs: the 10-or-more break
    assert round(many["total"], 2) == round(13 * 3.69, 2)
    each = bom.vendor_price(2, {"price_text": "$61.20 Each"})  # no break table: the price text
    assert each["total"] == 122.40 and each["unit_text"] == "$61.20 ea"
    assert bom.vendor_price(1, {"price_text": ""}) is None


def test_groups_total_known_prices_and_count_the_rest():
    table = bom.rows(_asm(), {"plate": [{"part_number": "CLS-M3-1", "quantity": 2}]})
    quote = {"qty": 2, "price": {"quantity": 2, "options": [{"name": "Standard", "days": 8, "total": 58.0}]}}
    prices = {"plate": bom.live_price(2, quote), "bush": bom.vendor_price(3, {"price_text": "$4.10 per pack of 2"})}
    view = bom.groups(table, prices, {"OSH Cut": "sheet 5 d", "JLCCNC": "CNC from 3 d"})
    names = [g["name"] for g in view["groups"]]
    assert names == ["JLCCNC", "OSH Cut", "McMaster-Carr", bom.NO_VENDOR, bom.TO_BE_DECIDED]
    g = {g["name"]: g for g in view["groups"]}
    assert g["OSH Cut"]["qty"] == 6 and g["OSH Cut"]["total"] == 58.0 and g["OSH Cut"]["lead"] == "8 business days"
    assert g["OSH Cut"]["unpriced"] == 0 and g["OSH Cut"]["rows"][-1]["included"]  # the PEM nut: in the part's quote
    assert g["JLCCNC"]["lead"] == "CNC from 3 d" and g["JLCCNC"]["unpriced"] == 1
    assert g["McMaster-Carr"]["qty"] == 7 and g["McMaster-Carr"]["total"] == 8.20 and g["McMaster-Carr"]["unpriced"] == 1
    assert (view["lines"], view["qty"], view["suppliers"]) == (7, 16, 3)
    assert round(view["total"], 2) == 66.20 and view["priced"] == 2 and view["unpriced"] == 4 and view["days"] == 8
    empty = bom.groups([])
    assert empty["groups"] == [] and empty["total"] == 0 and empty["days"] is None


def test_a_second_operation_follows_its_part_on_its_line():
    bore = {"kind": "bore", "diameter": 32.0, "class": "H7", "by": "homegrown", "by_name": "Homegrown", "count": 2}
    rows = {r["name"]: r for r in bom.rows(_asm(), None, None, {"block": [{**bore, "count": 1}, {**bore, "count": 1}]})}
    assert rows["block"]["process"] == "machined, then bore 2 × Ø32 H7 (Homegrown)"
    assert rows["plate"]["process"] == "sheet metal"
