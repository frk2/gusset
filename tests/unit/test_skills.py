"""The user's Gusset skills (gusset.skills): validated, kept in the user's config folder for every project, never
under a built-in skill's name (built-ins take precedence), staged in a task and written on Approve, and loaded by
the agent's CLI through one --plugin-dir that holds Gusset's plugin and the user's."""

import json
from pathlib import Path

import pytest

from gusset import skills
from gusset.agent import cli
from gusset.tasks import READ_TOOLS, is_mutating

BODY = "# Deburred edges\n\n- Chamfer every outside edge of a machined part 0.5 mm x 45°.\n- Sheet parts: no chamfer."
DESC = "Use when you design a machined part's outside edges: chamfer them 0.5 mm unless told otherwise."


def _hand_made(name: str, text: str) -> Path:
    d = skills.user_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(text, encoding="utf-8")
    return d


@pytest.mark.parametrize("name, description, body, error", [
    ("Deburr Edges", DESC, BODY, "a-z, 0-9 and single hyphens"),
    ("deburr--edges", DESC, BODY, "a-z, 0-9 and single hyphens"),
    ("gusset-task", DESC, BODY, "built-in skills .* take precedence"),
    ("deburr", "", BODY, "description is required"),
    ("deburr", DESC, "", "body is required"),
    ("deburr", DESC, "---\nname: x\n---\nhi", "Gusset writes the frontmatter"),
    ("deburr", "x" * 1100, BODY, "at most 1024"),
])
def test_validate_refuses_what_a_skill_cannot_be(name, description, body, error):
    with pytest.raises(skills.SkillError, match=error):
        skills.validate(name, description, body)


def test_saved_skill_round_trips_and_is_listed():
    desc = "Use when: a part needs edges deburred # always"  # YAML would misread it unquoted
    path = skills.save("deburr", desc, BODY)
    assert path == skills.user_dir() / "deburr" / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\nname: deburr\ndescription: \"Use when:")
    meta, body = skills.parse(text)
    assert meta == {"name": "deburr", "description": desc} and body == BODY
    (mine,) = skills.user_skills()
    assert mine["skill"] == "user:deburr" and mine["loaded"] and mine["description"] == desc
    assert skills.find("deburr")["body"] == BODY
    assert skills.remove("deburr") and skills.user_skills() == [] and not skills.remove("deburr")


def test_builtin_name_is_not_loaded_and_says_why():
    """A folder made by hand with a built-in skill's name (or a built-in that came later) is skipped: Gusset's wins."""
    _hand_made("gusset-task", "---\nname: gusset-task\ndescription: mine\n---\n\nDo it my way.")
    _hand_made("empty", "")
    (skills.user_dir() / "nofile").mkdir()
    by = {s["name"]: s for s in skills.user_skills()}
    assert not by["gusset-task"]["loaded"] and "built-in skill gusset-task takes precedence" in by["gusset-task"]["why"]
    assert not by["empty"]["loaded"] and "no description" in by["empty"]["why"]
    assert not by["nofile"]["loaded"] and "no SKILL.md" in by["nofile"]["why"]
    assert skills.find("gusset-task")["builtin"]  # the built-in answers to the name
    assert skills.agent_plugin_dir() == skills.BUILTIN_PLUGIN  # nothing of the user's loads


def test_agent_plugin_dir_holds_both_plugins():
    """Without user skills the CLI gets Gusset's plugin as before; with them one folder of two plugins (one
    --plugin-dir: the command line is near Windows' limit), named by its contents, without a skill that clashes."""
    args = cli.turn_args(Path("mcp.json"), None)
    assert Path(args[args.index("--plugin-dir") + 1]) == cli.PLUGIN_DIR == skills.BUILTIN_PLUGIN
    skills.save("deburr", DESC, BODY)
    _hand_made("gusset-casting", "---\nname: gusset-casting\ndescription: mine\n---\n\nNo.")
    folder = skills.agent_plugin_dir()
    assert folder.parent.name == "agent-plugins" and args.count("--plugin-dir") == 1
    assert (folder / "gusset" / ".claude-plugin" / "plugin.json").is_file()
    assert (folder / "gusset" / "skills" / "gusset-task" / "SKILL.md").read_bytes() == \
        (skills.BUILTIN_PLUGIN / "skills" / "gusset-task" / "SKILL.md").read_bytes()
    assert json.loads((folder / "user" / ".claude-plugin" / "plugin.json").read_text())["name"] == "user"
    assert sorted(p.name for p in (folder / "user" / "skills").iterdir()) == ["deburr"]
    assert skills.agent_plugin_dir() == folder  # unchanged: the same folder
    args = cli.turn_args(Path("mcp.json"), None)
    assert Path(args[args.index("--plugin-dir") + 1]) == folder
    skills.save("deburr", DESC, BODY + "\n- Say so in the note.")
    assert skills.agent_plugin_dir() != folder  # a change is a new folder; a running agent keeps its own


def test_prompts_say_builtins_win():
    assert "the user's (user:*) skills; Gusset's win" in cli.SYSTEM_PROMPT
    assert "take precedence over the user's" in cli.DISPATCHER_PROMPT
    task_skill = (cli.PLUGIN_DIR / "skills" / "gusset-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "## The user's own skills" in task_skill and "skill_save" in task_skill


def test_tools_are_mutating_except_the_list():
    assert "skills" in READ_TOOLS and not is_mutating("skills")
    assert is_mutating("skill_save") and is_mutating("skill_remove")


# ------------------------------------------------------------------ staged in a task (no kernel: the mixin alone)
class _Sandbox(skills.SkillToolsMixin):
    def __init__(self, root: Path, in_task: bool):
        self.root, self.in_task = root, in_task


def test_task_stages_and_apply_writes(tmp_path):
    skills.save("old-notes", "Use for my old notes.", "Keep it.")
    sb = _Sandbox(tmp_path / ".gusset" / "staging" / "tasks" / "T-1", True)
    out = sb.skill_save("deburr", DESC, BODY)
    assert "staged in this task" in out["where"] and out["skill"]["action"] == "add"
    assert [s["name"] for s in skills.user_skills()] == ["old-notes"]  # nothing saved yet
    sb.skill_save("old-notes", "Use for my old notes.", "Keep it.\nAnd this.")
    change = skills.summary("old-notes", skills.staged(sb.root)["old-notes"])
    assert change["action"] == "change" and "+And this." in change["diff"] and change["old_description"] is None
    listed = sb.skills()
    assert listed["staged"] == {"deburr": "save", "old-notes": "save"}
    assert {s["skill"] for s in listed["builtin"]} >= {"gusset:gusset-task"}
    assert sb.skills("deburr")["staged"] == "save"
    assert sb.skills("user:deburr") == sb.skills("deburr")
    assert sb.skills("gusset:gusset-task") == sb.skills("gusset-task")
    batch = sb.skills(["user:deburr", "user:gusset-task", "gusset:gusset-task"])["results"]
    assert batch[0] == sb.skills("deburr") and "no skill" in batch[1]["error"]
    assert batch[2] == sb.skills("gusset-task")
    from gusset.service import ServiceError

    for wrong in ("user:gusset-task", "gusset:deburr"):
        with pytest.raises(ServiceError, match="no skill"):
            sb.skills(wrong)
    with pytest.raises(ServiceError, match="built-in skill"):
        sb.skill_save("gusset-show-me", DESC, BODY)
    with pytest.raises(ServiceError, match="no skill"):
        sb.skill_remove("nothing")
    with pytest.raises(ServiceError, match="built-in skill"):
        sb.skill_remove("gusset-task")
    assert skills.apply_staged(skills.staged(sb.root)) == ["deburr", "old-notes"]
    assert skills.find("old-notes")["body"] == "Keep it.\nAnd this." and skills.find("deburr")["loaded"]
    sb2 = _Sandbox(tmp_path / "T-2", True)
    assert sb2.skill_remove("deburr")["staged"] == "staged"
    assert skills.summary("deburr", None)["action"] == "remove"
    skills.apply_staged(skills.staged(sb2.root))
    assert skills.find("deburr") is None


def test_without_the_app_tools_write_at_once(tmp_path):
    s = _Sandbox(tmp_path, False)
    assert s.skill_save("deburr", DESC, BODY)["skill"] == "user:deburr" and skills.find("deburr")
    assert s.skill_remove("deburr")["removed"] and skills.find("deburr") is None


def test_agents_get_the_tools():
    """A task agent can list, save and remove the user's skills; the main agent only lists them."""
    import asyncio

    from gusset.agent.mcp_server import build_server
    from gusset.app.controller import AGENT_TOOLS

    class Backend:
        def call(self, tool, **args):
            return {}

    def names(agent):
        return {t.name for t in asyncio.run(build_server(Backend(), agent=agent).list_tools())}

    assert {"skills", "skill_save", "skill_remove"} <= names("T-1") and {"skills", "skill_save"} <= set(AGENT_TOOLS)
    assert "skills" in names("dispatcher") and not {"skill_save", "skill_remove"} & names("dispatcher")
