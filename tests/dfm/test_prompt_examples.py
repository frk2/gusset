"""The builder examples in the agent's system prompt build and are DFM clean."""

import pytest

from gusset.agent.prompt import EXAMPLES, SYSTEM_PROMPT


@pytest.fixture(scope="module")
def built(kernel, tmp_path_factory):
    root = tmp_path_factory.mktemp("prompt") / "examples"
    (root / "parts").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "prompt examples"\n', encoding="utf-8")
    for kind, code in EXAMPLES.items():
        (root / "parts" / f"{kind}.py").write_text(code, encoding="utf-8")
    return {i["name"]: i for i in kernel.build(root)["items"]}


@pytest.mark.parametrize("kind", sorted(EXAMPLES))
def test_prompt_example_is_dfm_clean(built, kind):
    item = built[kind]
    assert item["ok"], item.get("error")
    assert item["provenance"]["process"] == kind
    bad = [f for f in item["dfm"] if f["severity"] in ("error", "warning")]
    assert not bad, bad
    assert EXAMPLES[kind].splitlines()[2].strip() in SYSTEM_PROMPT
