import json
import sys
from pathlib import Path

from gusset.agent import cli
from tests.conftest import FAKE_CLAUDE


def test_missing_cli_is_reported(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", "definitely-not-installed-claude")
    status = cli.check_cli()
    assert not status.ok and "not found" in status.message


def test_signed_out_is_reported(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    status = cli.check_cli()
    assert not status.ok and "not signed in" in status.message


def test_signed_in(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.delenv("FAKE_CLAUDE_LOGGED_OUT", raising=False)
    status = cli.check_cli()
    assert status.ok and "max" in status.message
    assert status.command == [sys.executable, str(FAKE_CLAUDE)]
    assert status.models == (
        cli.ModelOption("default", "Default (recommended)", ("low", "high")),
        cli.ModelOption("sonnet", "Sonnet", ("low", "high", "xhigh")),
        cli.ModelOption("opus", "Opus", ("low", "high", "max")),
        cli.ModelOption("haiku", "Haiku"),
    )


def test_discovery_failure_does_not_block_agent(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.setenv("FAKE_CLAUDE_NO_MODELS", "1")
    status = cli.check_cli()
    assert status.ok and status.models == ()


def test_api_key_is_never_passed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert "ANTHROPIC_API_KEY" not in cli.cli_env()


def test_skill_processes_carry_their_builder_and_rules():
    """A process whose details live in a skill (the system prompt is near Windows' command line limit): the prompt
    names the skill and the header; the skill has the prompt's example and every rule of the process."""
    from gusset.agent.prompt import EXAMPLES, SKILL_PROCESSES
    from gusset.processes.rules import rules_for

    for kind, name in SKILL_PROCESSES.items():
        skill = (cli.PLUGIN_DIR / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        assert skill.startswith(f"---\nname: {name}\n")
        assert f"gusset:{name}" in cli.SYSTEM_PROMPT and EXAMPLES[kind].splitlines()[2] in cli.SYSTEM_PROMPT
        assert EXAMPLES[kind].strip() in skill
        for rule in rules_for(kind):
            if rule.process == kind:
                assert f"{rule.id} ({rule.severity})" in skill
                assert f"{rule.id} ({rule.severity})" not in cli.SYSTEM_PROMPT


def test_turn_args_restrict_tools(tmp_path):
    args = cli.turn_args(tmp_path / "mcp.json", "sess")
    t = args.index("--tools")  # no built-in tool but Skill (Gusset's skills) and WebSearch (a maker's site)
    assert args[t + 1 : t + 3] == ["Skill", "WebSearch"] and args[t + 3].startswith("--")
    i = args.index("--allowedTools")
    assert args[i + 1 : i + 4] == ["mcp__gusset", "Skill", "WebSearch"] and args[i + 4].startswith("--")
    plugin = Path(args[args.index("--plugin-dir") + 1])
    assert plugin == cli.PLUGIN_DIR and (plugin / ".claude-plugin" / "plugin.json").is_file()
    skill = (plugin / "skills" / "gusset-task" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: gusset-task\n") and "propose_task" in skill
    assert "gusset:gusset-task" in cli.SYSTEM_PROMPT
    assert "--strict-mcp-config" in args and args[args.index("--resume") + 1] == "sess"
    cfg = cli.mcp_config(tmp_path, {"GUSSET_CONTROL": "127.0.0.1:1"})
    assert cfg["mcpServers"]["gusset"]["command"] == sys.executable
    assert cfg["mcpServers"]["gusset"]["args"] == ["-m", "gusset.agent.mcp_server"]
    json.dumps(cfg)


def test_mcp_server_imports_this_gusset_from_a_checkout(tmp_path, monkeypatch):
    """The server's env carries ``src`` on PYTHONPATH (not the user's own PYTHONPATH), so it starts where Gusset
    is not installed in the environment (CI's pull request checks)."""
    import gusset

    monkeypatch.setenv("PYTHONPATH", "/somewhere/else")
    env = cli.mcp_config(tmp_path, {"GUSSET_CONTROL": "127.0.0.1:1"})["mcpServers"]["gusset"]["env"]
    assert env["PYTHONPATH"] == str(Path(gusset.__file__).resolve().parents[1])
    assert env["GUSSET_PROJECT"] == str(tmp_path) and env["GUSSET_CONTROL"] == "127.0.0.1:1"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_turn_args_add_only_explicit_overrides(tmp_path):
    path = tmp_path / "mcp.json"
    assert not {"--model", "--effort"} & set(cli.turn_args(path, None))
    assert cli.turn_args(path, "sess", "opus", "high")[-6:] == [
        "--model", "opus", "--effort", "high", "--resume", "sess",
    ]
    assert "--model" not in cli.turn_args(path, None, effort="high")
    assert "--effort" not in cli.turn_args(path, None, model="haiku")


def test_mcp_config_in_a_frozen_build_runs_the_console_executable(tmp_path, monkeypatch):
    exe = tmp_path / ("Gusset.exe" if sys.platform == "win32" else "gusset")
    exe.write_bytes(b"")
    (tmp_path / "gusset-cli.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    cfg = cli.mcp_config(tmp_path, {})["mcpServers"]["gusset"]
    want = str((tmp_path / "gusset-cli.exe").resolve()) if sys.platform == "win32" else str(exe)
    assert cfg["command"] == want
    assert cfg["args"] == ["-m", "gusset.agent.mcp_server"]
    assert "PYTHONPATH" not in cfg["env"]  # a frozen server imports from its own bundle


def test_setup_help_without_the_cli(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", "definitely-not-installed-claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-matter")
    help_ = cli.setup_help(cli.check_cli())
    assert help_["state"] == "missing" and "not installed" in help_["title"]
    text = json.dumps(help_)
    assert "claude auth login" in text and "install" in text
    assert all(url.startswith("https://") for _, url in help_["links"])
    assert "sk-should-not-matter" not in text and "never asks for an API key" in help_["note"]


def test_setup_help_signed_out(monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    help_ = cli.setup_help(cli.check_cli())
    assert help_["state"] == "signed_out" and "claude auth login" in json.dumps(help_["steps"])


def test_turn_command_fits_a_windows_command_line(tmp_path):
    """Windows' CreateProcess takes at most 32,767 characters, quoting included; past that the CLI never starts and
    every agent turn fails on Windows only. The task agents' system prompt alone neared that (32,075 characters on
    2026-12-10), so it goes in a file beside the MCP config (--append-system-prompt-file), never on the command
    line. Long user and temp paths, a session and the longest model name as given."""
    import subprocess

    from gusset.agent.cli import DISPATCHER_PROMPT, SYSTEM_PROMPT, turn_args, write_prompt

    exe = r"C:\Users\someone-with-a-long-name\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe"
    config = Path(r"C:\Users\someone-with-a-long-name\AppData\Local\Temp\gusset-abcdefgh\mcp-config-1234567890.json")
    for dispatcher in (False, True):
        args = turn_args(config, "7f6a9f0e-1d2c-4b5a-9e8f-5667b2e3e179", "claude-sonnet-5-5", "xhigh", dispatcher)
        length = len(subprocess.list2cmdline([exe, *args]))
        assert length < 4000, f"the claude command line is {length} characters; Windows allows 32,767"
        assert "--append-system-prompt" not in args and SYSTEM_PROMPT not in args
    for dispatcher, text in ((False, SYSTEM_PROMPT), (True, DISPATCHER_PROMPT)):
        mcp = tmp_path / ("mcp.json" if dispatcher else "mcp-T-1.json")
        path = write_prompt(mcp, dispatcher)
        args = turn_args(mcp, None, dispatcher=dispatcher)
        assert Path(args[args.index("--append-system-prompt-file") + 1]) == path and path.parent == tmp_path
        assert path.read_text(encoding="utf-8") == text


def test_agent_processes_read_stream_json_messages(tmp_path):
    args = cli.turn_args(tmp_path / "mcp.json", None)
    assert args[args.index("--input-format") + 1] == "stream-json"
    line = cli.user_message("make a plate ⌀5")
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert json.loads(line) == {"type": "user", "message": {"role": "user", "content": "make a plate ⌀5"}}


def test_the_mock_cli_reads_messages_as_utf8_like_the_real_one(tmp_path):
    """Gusset writes UTF-8 (the real CLI reads UTF-8 on every system); the mock read the locale's code page, so on
    Windows (cp1252) a Keep pose title's "°" arrived as "Â°". PYTHONIOENCODING stands in for that code page here."""
    import os
    import subprocess

    log = tmp_path / "log.jsonl"
    text = "Keep pose: shaft_spin at angle 90° ⌀5"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "FAKE_CLAUDE_LOG": str(log)}
    # no MCP config: the turn fails at once, after the mock has logged the message it read
    subprocess.run([sys.executable, str(FAKE_CLAUDE), "-p", "--input-format", "stream-json", "--mcp-config",
                    str(tmp_path / "missing.json")], input=cli.user_message(text), env=env, capture_output=True,
                   timeout=60)
    assert json.loads(log.read_text(encoding="utf-8"))["prompt"] == text


def test_quick_effort_is_low_where_the_model_takes_it():
    models = (cli.ModelOption("default", "Default", ("low", "high")), cli.ModelOption("haiku", "Haiku"),
              cli.ModelOption("opus", "Opus", ("low", "max")))
    assert cli.quick_effort(models, "") == "low" and cli.quick_effort(models, None) == "low"
    assert cli.quick_effort(models, "opus") == "low"
    assert cli.quick_effort(models, "haiku") is None  # no effort levels: the user's own setting applies
    assert cli.quick_effort((), "opus") is None  # the CLI reported no models
