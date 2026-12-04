from pathlib import Path

from gusset.agent.prompt import (
    SELECTION_OPEN,
    SHORTCUT_OPEN,
    SYSTEM_PROMPT,
    compose_message,
    compose_shortcut,
    compose_step_import,
)
from gusset.agent.stream import parse_line, short_tool_name


def test_parse_init_and_deltas_and_tools():
    init = parse_line('{"type":"system","subtype":"init","session_id":"s1","model":"m","tools":["Read","mcp__gusset__new_part"],"mcp_servers":[{"name":"gusset","status":"connected"}]}')
    assert init[0].kind == "init" and init[0].data["session_id"] == "s1"
    assert init[0].data["tools"] == ["mcp__gusset__new_part"]
    delta = parse_line('{"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}}')
    assert delta[0].kind == "text_delta" and delta[0].text == "Hi"
    msg = parse_line('{"type":"assistant","message":{"content":[{"type":"text","text":"Hello"},{"type":"tool_use","id":"t1","name":"mcp__gusset__regen","input":{}}]}}')
    assert [e.kind for e in msg] == ["text", "tool_use"]
    res = parse_line('{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1","is_error":true,"content":[{"type":"text","text":"boom"}]}]}}')
    assert res[0].kind == "tool_result" and res[0].data["is_error"] and res[0].text == "boom"
    done = parse_line('{"type":"result","subtype":"success","is_error":false,"result":"ok","session_id":"s1"}')
    assert done[0].kind == "result" and not done[0].data["is_error"]


def test_parse_noise():
    assert parse_line("") == []
    assert parse_line("not json")[0].kind == "error"
    assert parse_line('{"type":"rate_limit_event"}') == []


def test_short_tool_name():
    assert short_tool_name("mcp__gusset__new_part") == "new_part"
    assert short_tool_name("Read") == "Read"


def test_compose_message_with_selection():
    assert compose_message(" hi ", []) == "hi"
    msg = compose_message("hold this", [{"component": "plate", "topology": "face", "index": 3, "id": "plate/face/3"}])
    assert msg.startswith("hold this\n\n" + SELECTION_OPEN) and '"plate/face/3"' in msg


def test_compose_shortcut_names_the_exact_tool_call():
    import json

    refs = [{"component": "shaft", "topology": "face", "index": 2, "id": "shaft/face/2"}]
    msg = compose_shortcut("Mate: rigid joint shaft ↔ knob", "add_joint",
                           {"type": "rigid", "a": {"component": "shaft", "topology": "face", "index": 2}}, "mate", refs,
                           task={"id": "T-3", "title": "Fit the knob", "status": "proposed", "revisions": []})
    assert msg.startswith("Mate: rigid joint shaft ↔ knob\n\n" + SHORTCUT_OPEN)
    block = json.loads(msg.split(SHORTCUT_OPEN, 1)[1].split("</gusset-shortcut>", 1)[0])
    assert block == {"shortcut": "mate", "tool": "add_joint",
                     "args": {"type": "rigid", "a": {"component": "shaft", "topology": "face", "index": 2}}}
    assert '<gusset-task id="T-3"' in msg and msg.index("<gusset-task") < msg.index(SELECTION_OPEN)
    assert compose_shortcut("Make bracket with RMFG", "set_maker", {"part": "bracket", "maker": "rmfg"},
                            "maker").endswith("</gusset-shortcut>")
    # the system prompt tells the agent what a shortcut is
    assert "SHORTCUTS" in SYSTEM_PROMPT and "<gusset-shortcut>" in SYSTEM_PROMPT and "no manual edits" in SYSTEM_PROMPT


def test_step_import_prompt_keeps_the_baseline_but_delegates_staged_changes():
    msg = compose_step_import(Path("part.step"))
    assert msg.index("import_step_parts") < msg.index("including remodelling a part") < msg.index("preview_staged")
    assert "without waiting for me to select an option" in msg
    assert "Keep the original STEP unchanged" in msg and "a note and a why per change" in msg
    assert "PART.imported(path, modify=fn)" in SYSTEM_PROMPT


def test_step_import_keeps_option_cards_with_alternatives_to_editing_geometry():
    msg = compose_step_import(Path("part.step"))
    assert "one show_part_options card per part that needs a decision" in msg
    assert "viable no-geometry options (another maker, material, process or setup)" in msg
    assert "Keep as drawn with its original code" in msg and "what errors, if any, it leaves" in msg
    assert "Recommend a no-geometry option when" in SYSTEM_PROMPT
