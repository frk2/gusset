"""The agent CLIs Gusset can drive besides Claude Code: Codex (``codex exec --json``) and Antigravity (``agy acp``).

The event shapes below were recorded from the real CLIs (codex-cli 0.176, agy 1.5.29) on 2026-12-11; the CLI checks
run the stand-ins (tests/fake_codex.py, tests/fake_agy.py), which the ``other_agent_clis`` fixture points Gusset at.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gusset.agent import antigravity, backends, codex
from gusset.agent.backends import Launch, join_session, split_session

TOKEN = "secret-token-123"


def launch(tmp_path: Path, agent: str = "T-1", session: str | None = None, **kw) -> Launch:
    return Launch(tmp_path, {"GUSSET_CONTROL": "127.0.0.1:5000", "GUSSET_CONTROL_TOKEN": TOKEN}, agent, session, **kw)


def lines(*objs) -> list[str]:
    return [json.dumps(o) for o in objs]


def feed(driver, *objs):
    events, out = [], b""
    for line in lines(*objs):
        ev, reply = driver.feed(line)
        events += ev
        out += reply
    return events, [json.loads(x) for x in out.decode().splitlines()]


# ------------------------------------------------------------------ sessions
def test_session_ids_keep_their_cli():
    assert split_session("6f0c-claude-uuid") == ("claude", "6f0c-claude-uuid")  # Claude's, stored as before
    assert split_session("codex:01a2") == ("codex", "01a2")
    assert split_session("antigravity:af1d") == ("antigravity", "af1d")
    assert split_session(None) == ("claude", None)
    assert join_session("claude", "abc") == "abc" and join_session("codex", "01a2") == "codex:01a2"
    assert join_session("codex", None) is None
    assert backends.backend("codex").name == "codex" and backends.backend("nonsense").name == "claude"


def test_other_agents_learn_how_skills_load():
    text = backends.prompt_text("codex", dispatcher=False)
    assert "You run in Codex" in text and 'skills tool with name="<name>"' in text and "web search" in text
    assert "web search" not in backends.prompt_text("antigravity", dispatcher=True).split("# This harness")[1]


# --------------------------------------------------------------------- codex
def test_codex_first_turn_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(codex.sys, "platform", "linux")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-the-cli")
    spec = codex.CodexBackend().launch(launch(tmp_path, model="gpt-fake-6", effort="high"))
    argv = spec.command
    assert argv[argv.index("exec") + 1] == "--json" and argv[-1] == "-"  # the message comes on stdin
    assert not any(TOKEN in a for a in argv)  # the token is forwarded by name, never on the command line
    cfg = " ".join(argv)
    assert 'mcp_servers.gusset.env_vars=["GUSSET_CONTROL", "GUSSET_CONTROL_TOKEN"' in cfg
    assert '"GUSSET_AGENT" = "T-1"' in cfg and "--disable shell_tool" in cfg and "--ignore-user-config" in cfg
    assert 'sandbox_mode="read-only"' in cfg and 'approval_policy="never"' in cfg and 'web_search="live"' in cfg
    assert argv[argv.index("-m") + 1] == "gpt-fake-6" and 'model_reasoning_effort="high"' in cfg
    assert any(a.startswith("developer_instructions=") and "You run in Codex" in a for a in argv)
    assert spec.env["GUSSET_CONTROL_TOKEN"] == TOKEN and "OPENAI_API_KEY" not in spec.env
    assert spec.cwd == tmp_path and not spec.driver.multi_turn
    assert spec.driver.message("hello") == b"hello"


def test_codex_resumes_its_thread_without_the_prompt_again(tmp_path):
    spec = codex.CodexBackend().launch(launch(tmp_path, agent="dispatcher", session="01a2"))
    argv = spec.command
    assert argv[argv.index("exec") + 1: argv.index("exec") + 3] == ["resume", "01a2"]
    assert 'web_search="disabled"' in " ".join(argv)  # the main agent has no web search, as with Claude Code
    assert not any(a.startswith("developer_instructions=") for a in argv)  # the thread keeps it


def test_codex_prompt_goes_in_the_message_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(codex.sys, "platform", "win32")
    spec = codex.CodexBackend().launch(launch(tmp_path))
    assert not any(a.startswith("developer_instructions=") for a in spec.command)
    assert sum(len(a) for a in spec.command) < 32767 - 2000  # Windows' command line
    sent = spec.driver.message("make a plate").decode()
    assert sent.startswith("<gusset-instructions>\n") and "You run in Codex" in sent and sent.endswith("make a plate")


def test_codex_events_become_gusset_events():
    driver = codex.CodexDriver(model="gpt-fake-6")
    events, out = feed(
        driver,
        {"type": "thread.started", "thread_id": "01a266d5"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "I'll check."}},
        {"type": "item.started", "item": {"id": "item_1", "type": "mcp_tool_call", "server": "gusset",
                                          "tool": "list_project", "arguments": {}, "result": None, "error": None,
                                          "status": "in_progress"}},
        {"type": "item.completed", "item": {"id": "item_1", "type": "mcp_tool_call", "server": "gusset",
                                            "tool": "list_project", "arguments": {}, "error": None,
                                            "result": {"content": [{"type": "text", "text": "{\"parts\": 6}"}]},
                                            "status": "completed"}},
        {"type": "item.started", "item": {"id": "item_2", "type": "web_search", "query": ""}},
        {"type": "item.completed", "item": {"id": "item_2", "type": "web_search", "query": "OSH Cut site"}},
        {"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": "6 parts."}},
        {"type": "turn.completed", "usage": {"input_tokens": 1}},
    )
    assert out == []
    kinds = [(e.kind, e.text) for e in events]
    assert kinds == [("init", ""), ("message_start", ""), ("text", "I'll check."),
                     ("tool_use", "mcp__gusset__list_project"), ("tool_result", '{"parts": 6}'),
                     ("tool_use", "WebSearch"), ("tool_result", "OSH Cut site"), ("message_start", ""),
                     ("text", "6 parts."), ("result", "6 parts.")]
    assert events[0].data == {"session_id": "codex:01a266d5", "model": "gpt-fake-6", "agent": "Codex",
                              "mcp_servers": [], "tools": []}
    assert events[-1].data["session_id"] == "codex:01a266d5" and not events[-1].data["is_error"]


def test_codex_failed_turn_and_tool_error():
    driver = codex.CodexDriver()
    events, _ = feed(
        driver,
        {"type": "thread.started", "thread_id": "t"},
        {"type": "item.completed", "item": {"id": "i", "type": "mcp_tool_call", "server": "gusset", "tool": "new_part",
                                            "arguments": {"name": "x"}, "status": "failed",
                                            "error": {"message": "missing provenance header"}}},
        {"type": "error", "message": "stream disconnected"},
        {"type": "turn.failed", "error": {"message": "usage limit reached"}},
    )
    use, result = events[1], events[2]
    assert use.kind == "tool_use" and use.data["input"] == {"name": "x"}
    assert result.kind == "tool_result" and result.data["is_error"] and "provenance" in result.text
    assert events[-1].kind == "result" and events[-1].data["is_error"] and events[-1].text == "usage limit reached"
    assert driver.failure == "stream disconnected"
    assert driver.feed("not json")[0][0].kind == "error"


def test_codex_check_and_models_from_the_cli():
    status = codex.check_cli()
    assert status.ok and status.message == "Codex · ChatGPT plan"
    assert [(m.value, m.label, m.effort_levels) for m in status.models] == [
        ("gpt-fake-6", "GPT-Fake-6", ("low", "medium", "high")), ("gpt-fake-mini", "GPT-Fake-Mini", ("low",))]
    assert codex.setup_help(status)["state"] == "ok"


def test_codex_signed_out_and_missing(monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_LOGGED_OUT", "1")
    status = codex.check_cli()
    assert not status.ok and codex.setup_help(status)["state"] == "signed_out"
    monkeypatch.setenv("GUSSET_CODEX", "no-such-codex-cli")
    status = codex.check_cli()
    assert not status.ok and status.command is None and codex.setup_help(status)["state"] == "missing"


# --------------------------------------------------------------- antigravity
def test_antigravity_session_turn_and_permissions(tmp_path):
    spec = antigravity.AntigravityBackend().launch(launch(tmp_path, model="gemini-fake-low"))
    assert spec.command[-1] == "acp" and spec.cwd == tmp_path / ".gusset" / "agents" / "antigravity" / "task"
    assert not any(TOKEN in a for a in spec.command)
    driver = spec.driver
    init = json.loads(driver.start())
    assert init["method"] == "initialize" and init["params"]["clientCapabilities"]["terminal"] is False
    assert driver.message("how many parts?") == b""  # waits for the session
    events, out = feed(driver, {"jsonrpc": "2.0", "id": 1, "result": {"agentCapabilities": {"loadSession": True}}})
    new = out[0]
    assert events == [] and new["method"] == "session/new"
    server = new["params"]["mcpServers"][0]
    env = {e["name"]: e["value"] for e in server["env"]}
    assert server["name"] == "gusset" and env["GUSSET_CONTROL_TOKEN"] == TOKEN and env["GUSSET_AGENT"] == "T-1"
    assert "You run in Antigravity" in new["params"]["_meta"]["antigravity"]["systemPrompt"]["append"]
    events, out = feed(driver, {"jsonrpc": "2.0", "id": 2, "result": {
        "sessionId": "af1d", "models": {"currentModelId": "gemini-fake-high"}}})
    assert events[0].kind == "init" and events[0].data["session_id"] == "antigravity:af1d"
    assert [m["method"] for m in out] == ["session/set_model", "session/prompt"]
    assert out[1]["params"]["prompt"] == [{"type": "text", "text": "how many parts?"}]
    prompt_id = out[1]["id"]

    def ask(rid, name, raw, title=""):
        return {"jsonrpc": "2.0", "id": rid, "method": "session/request_permission", "params": {
            "sessionId": "af1d", "toolCall": {"toolCallId": f"c{rid}", "name": name, "rawInput": raw, "title": title},
            "options": [{"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]}}

    _, answers = feed(driver, ask("1", "run_command", {"CommandLine": "ls"}),
                      ask("2", "call_mcp_tool", {"ServerName": "gusset", "ToolName": "list_project", "Arguments": {}}),
                      ask("3", "call_mcp_tool", {"ServerName": "github", "ToolName": "push", "Arguments": {}}),
                      ask("4", "write_file", {"Path": "/tmp/x"}),
                      ask("5", "search_web", {"query": "OSH Cut"}),
                      {"jsonrpc": "2.0", "id": "6", "method": "fs/write_text_file", "params": {}})
    picks = [a.get("result", {}).get("outcome", {}).get("optionId") for a in answers]
    assert picks == ["deny", "allow", "deny", "deny", "allow", None]  # a task agent may search the web
    assert answers[-1]["error"]["code"] == -32601  # no file system or terminal for Antigravity

    events, out = feed(
        driver,
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "tool_call", "toolCallId": "c2", "name": "call_mcp_tool", "status": "in_progress",
            "rawInput": {"ServerName": "gusset", "ToolName": "list_project", "Arguments": {"x": 1}}}}},
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "tool_call_update", "toolCallId": "c2", "name": "call_mcp_tool", "status": "completed",
            "content": [{"type": "content", "content": {"type": "text", "text": "6 parts"}}]}}},
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking"}}}},
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Six "}}}},
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "parts."}}}},
        {"jsonrpc": "2.0", "id": prompt_id, "result": {"stopReason": "end_turn"}},
    )
    assert [(e.kind, e.text) for e in events] == [
        ("tool_use", "mcp__gusset__list_project"), ("tool_result", "6 parts"), ("message_start", ""),
        ("text_delta", "Six "), ("text_delta", "parts."), ("text", "Six parts."), ("result", "Six parts.")]
    assert events[0].data["input"] == {"x": 1} and events[-1].data["session_id"] == "antigravity:af1d"
    assert out == []
    assert json.loads(driver.message("again"))["method"] == "session/prompt"  # the process takes the next turn


def test_antigravity_main_agent_has_no_web_search():
    tool = {"name": "search_web", "rawInput": {"query": "x"}}
    assert not antigravity.allowed(tool, dispatcher=True) and antigravity.allowed(tool, dispatcher=False)


def test_antigravity_resumes_or_starts_again(tmp_path):
    driver = antigravity.AntigravityBackend().launch(launch(tmp_path, agent="dispatcher", session="af1d")).driver
    driver.start()
    driver.message("hello again")
    _, out = feed(driver, {"jsonrpc": "2.0", "id": 1, "result": {"agentCapabilities": {"loadSession": True}}})
    assert out[0]["method"] == "session/load" and out[0]["params"]["sessionId"] == "af1d"
    # the replayed history is not shown again
    events, _ = feed(driver, {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "old reply"}}}})
    assert events == []
    # its conversation is gone: a new one, and the message still goes
    _, out = feed(driver, {"jsonrpc": "2.0", "id": 2, "error": {"code": -32002, "message": "not found"}})
    assert out[0]["method"] == "session/new"
    events, out = feed(driver, {"jsonrpc": "2.0", "id": 3, "result": {"sessionId": "b2"}})
    assert events[0].data["session_id"] == "antigravity:b2" and out[0]["method"] == "session/prompt"


def test_antigravity_failed_turn_and_tool_output_file(tmp_path):
    out_file = tmp_path / "output.txt"
    out_file.write_text('{"parts": 6}', encoding="utf-8")
    driver = antigravity.AntigravityBackend().launch(launch(tmp_path)).driver
    driver.start()
    feed(driver, {"jsonrpc": "2.0", "id": 1, "result": {}})
    feed(driver, {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s"}})
    prompt = json.loads(driver.message("go"))
    events, _ = feed(
        driver,
        {"jsonrpc": "2.0", "method": "session/update", "params": {"update": {
            "sessionUpdate": "tool_call_update", "toolCallId": "c", "name": "call_mcp_tool", "status": "completed",
            "rawInput": {"ServerName": "gusset", "ToolName": "list_project"},
            "content": [{"type": "content", "content": {"type": "resource_link", "uri": out_file.as_uri()}}]}}},
        {"jsonrpc": "2.0", "id": prompt["id"], "error": {"code": -32603, "message": "quota exhausted"}},
    )
    assert events[1].kind == "tool_result" and events[1].text == '{"parts": 6}'  # read from Antigravity's file
    assert events[-1].kind == "result" and events[-1].data["is_error"] and events[-1].text == "quota exhausted"


def test_antigravity_check_and_models_from_the_cli(monkeypatch):
    status = antigravity.check_cli()
    assert status.ok and [(m.value, m.label) for m in status.models] == [
        ("gemini-fake-high", "Gemini Fake (High)"), ("gemini-fake-low", "Gemini Fake (Low)")]
    monkeypatch.setenv("FAKE_AGY_LOGGED_OUT", "1")
    status = antigravity.check_cli()
    assert not status.ok and antigravity.setup_help(status)["state"] == "signed_out"
    monkeypatch.setenv("GUSSET_ANTIGRAVITY", "no-such-agy-cli")
    assert antigravity.setup_help(antigravity.check_cli())["state"] == "missing"


@pytest.mark.parametrize("name", ["codex", "antigravity"])
def test_no_provider_key_reaches_a_cli(name, monkeypatch, tmp_path):
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.setenv(key, "must-not-reach-the-cli")
    spec = backends.backend(name).launch(launch(tmp_path))
    assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"} & set(spec.env)


# ------------------------------------------------------------------ makers' MCP servers
@pytest.fixture
def arthan_by_mcp(monkeypatch, tmp_path):
    """Arthan reached by MCP (the Manufacturers tab's choice), its server set up in every CLI under the user's
    own names; RMFG's is set up too but RMFG stays on REST."""
    from gusset.makers import mcp, registry

    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {
        "my-arthan": {"type": "http", "url": "https://arthan.com/api/v1/mcp"},
        "rmfg": {"type": "http", "url": "https://api.rmfg.com/mcp"}}}))
    (home / ".codex" / "config.toml").write_text('[mcp_servers.arthan]\nurl = "https://arthan.com/api/v1/mcp"\n')
    (home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps({"mcpServers": {
        "arthan": {"serverUrl": "https://arthan.com/api/v1/mcp"}}}))
    monkeypatch.setenv("GUSSET_CLI_HOME", str(home))
    mcp.set_connection(registry.get("arthan"), "mcp")


def test_a_task_agent_gets_the_makers_mcp_servers_the_user_chose(tmp_path, arthan_by_mcp, monkeypatch):
    from gusset.agent import cli

    monkeypatch.setattr(cli, "cli_command", lambda: ["claude"])
    spec = backends.ClaudeBackend().launch(launch(tmp_path))
    argv = spec.command
    cfg = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())
    assert cfg["mcpServers"]["my-arthan"] == {"type": "http", "url": "https://arthan.com/api/v1/mcp"}
    assert "rmfg" not in cfg["mcpServers"]  # RMFG stays on Gusset's REST client
    assert cfg["mcpServers"]["gusset"]["env"]["GUSSET_AGENT_CLI"] == "claude"
    allowed = argv[argv.index("--allowedTools") + 1:]
    assert "mcp__my-arthan" in allowed and "mcp__rmfg" not in allowed
    # the dispatcher gets none
    spec = backends.ClaudeBackend().launch(launch(tmp_path, agent="dispatcher"))
    cfg = json.loads(Path(spec.command[spec.command.index("--mcp-config") + 1]).read_text())
    assert list(cfg["mcpServers"]) == ["gusset"]


def test_codex_and_antigravity_get_them_too(tmp_path, arthan_by_mcp, monkeypatch):
    from gusset.makers import mcp, registry

    cfg = " ".join(codex.exec_args(launch(tmp_path), None))
    assert 'mcp_servers.arthan.url="https://arthan.com/api/v1/mcp"' in cfg
    assert 'mcp_servers.arthan.default_tools_approval_mode="approve"' in cfg and "mcp_servers.rmfg" not in cfg
    servers = antigravity.mcp_servers(launch(tmp_path))
    assert servers[1] == {"type": "http", "name": "arthan", "url": "https://arthan.com/api/v1/mcp", "headers": []}
    makers = backends.maker_servers(launch(tmp_path), "antigravity")
    call = {"name": "call_mcp_tool", "rawInput": {"ServerName": "arthan", "ToolName": "create_quote"}}
    assert antigravity.allowed(call, False, makers) and not antigravity.allowed(call, True, makers)
    # RMFG by MCP: its account and order tools are denied
    mcp.set_connection(registry.get("rmfg"), "mcp")
    argv = codex.exec_args(launch(tmp_path), None)
    assert not any("mcp_servers.rmfg" in a for a in argv)  # not set up in Codex
    from gusset.agent import cli

    args = cli.turn_args(tmp_path / "mcp.json", None, makers=backends.maker_servers(launch(tmp_path), "claude"))
    denied = args[args.index("--disallowedTools") + 1:]
    assert "mcp__rmfg__connect_account" in denied and "mcp__rmfg__list_orders" in denied
