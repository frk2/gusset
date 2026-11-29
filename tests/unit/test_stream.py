from gusset.agent.prompt import SELECTION_OPEN, compose_message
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
