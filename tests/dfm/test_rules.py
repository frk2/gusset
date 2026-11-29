"""Every DFM rule has a passing fixture that it accepts and a firing fixture that it flags."""

import json

import pytest

from gusset.processes.rules import RULES
from tests.dfm.cases import CASES, sources


@pytest.fixture(scope="module")
def built(kernel, tmp_path_factory, evidence_dir):
    root = tmp_path_factory.mktemp("dfm") / "cases"
    (root / "parts").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "DFM cases"\n', encoding="utf-8")
    for name, src in sources().items():
        (root / "parts" / f"{name}.py").write_text(src, encoding="utf-8")
    items = {i["name"]: i for i in kernel.build(root)["items"]}
    summary = {name: {"ok": i["ok"], "error": i.get("error"),
                      "findings": [(f["rule"], f["severity"], f["message"]) for f in i.get("dfm", [])]}
               for name, i in items.items()}
    (evidence_dir / "dfm-rule-cases.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return items


def test_every_rule_has_cases():
    assert set(CASES) == set(RULES)


@pytest.mark.parametrize("rule", sorted(RULES))
def test_rule_passes_and_fires(built, rule):
    stem = rule.replace(".", "_")
    good, bad = built[f"{stem}__pass"], built[f"{stem}__fire"]
    assert good["ok"], good.get("error")
    assert bad["ok"], bad.get("error")
    assert not good.get("dfm_error") and not bad.get("dfm_error"), (good.get("dfm_error"), bad.get("dfm_error"))
    good_rules = {f["rule"] for f in good["dfm"]}
    fired = [f for f in bad["dfm"] if f["rule"] == rule]
    if rule == "sheet.flat_pattern":  # bends always report the blank as info; the rule fails on overlap
        assert not any(f["severity"] == "error" for f in good["dfm"] if f["rule"] == rule)
        assert any(f["severity"] == "error" for f in fired), bad["dfm"]
    else:
        assert rule not in good_rules, [f for f in good["dfm"] if f["rule"] == rule]
        assert fired, f"{rule} did not fire: {bad['dfm']}"
    for f in fired:
        assert f["severity"] in ("error", "warning", "info")
        assert f["message"] and f["title"] == RULES[rule].title


def test_findings_reference_real_topology(built):
    """Findings point at faces/edges of the built part, as selection references."""
    with_refs = 0
    for item in built.values():
        for f in item.get("dfm", []):
            for ref in f["refs"]:
                assert ref["component"] == item["name"]
                assert ref["topology"] in ("face", "edge") and ref["index"] >= 1
                limit = item["metrics"]["faces"] if ref["topology"] == "face" else item["metrics"]["edges"]
                assert ref["index"] <= limit
                assert ref["id"] == f"{item['name']}/{ref['topology']}/{ref['index']}"
                with_refs += 1
    assert with_refs > 20
