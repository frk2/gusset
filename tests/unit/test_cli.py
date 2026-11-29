import json
import sys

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


def test_api_key_is_never_passed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert "ANTHROPIC_API_KEY" not in cli.cli_env()


def test_turn_args_restrict_tools(tmp_path):
    args = cli.turn_args(tmp_path / "mcp.json", "sess")
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--allowedTools") + 1] == "mcp__gusset"
    assert "--strict-mcp-config" in args and args[args.index("--resume") + 1] == "sess"
    cfg = cli.mcp_config(tmp_path, {"GUSSET_CONTROL": "127.0.0.1:1"})
    assert cfg["mcpServers"]["gusset"]["args"] == ["-m", "gusset.agent.mcp_server"]
    json.dumps(cfg)
