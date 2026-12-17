"""The user's Gusset skills: Claude Code skills the agent adds and changes for the user, loaded in every project.

Gusset ships its own skills (``agent/plugin/skills``: ``gusset:gusset-task`` ...). The user can have the agent add
their own: "always chamfer outside edges 0.5 mm", "my shop's fasteners". Each one is a folder in the user's Gusset
config folder, ``<config>/skills/<name>/SKILL.md`` (``user_dir()``), with Claude Code's skill format (``name`` and
``description`` frontmatter, then the instructions). They belong to the user, not to a project, so every project's
agent loads them, as the plugin ``user`` (``user:<name>``).

- **Built-in skills take precedence.** ``skill_save`` refuses a built-in skill's name, a folder with one (made by
  hand, or a built-in that came later) is not loaded and Settings -> Skills says why, and the system prompt tells
  the agent that where a ``user:`` skill disagrees with Gusset's, Gusset's wins.
- **The agent's change is a task.** In the app ``skill_save`` and ``skill_remove`` stage the change in the task's
  sandbox (``.gusset/skills.json``, not a project file); the task's card shows it and only the user's Approve
  writes the user's folder. Without the app (the standalone MCP server) they write it at once.
- **Loading.** The CLI takes one ``--plugin-dir`` (the command line is near Windows' limit): without user skills it
  is Gusset's plugin; with them a folder of two plugins, ``gusset`` and ``user``, built in Gusset's cache folder
  and named by a hash of its contents (``agent_plugin_dir``), so a running agent's copy never changes under it. A
  skill the user approves reaches agents started afterwards (each new task's agent).
- Settings -> Skills lists the built-in skills and the user's, shows each one's text and removes the user's.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

BUILTIN_PLUGIN = Path(__file__).resolve().parent / "agent" / "plugin"
PLUGIN = "user"  # the user's skills' plugin: the agent sees user:<name>
BUILTIN = "gusset"
STAGED = Path(".gusset") / "skills.json"
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_MAX = 64
DESCRIPTION_MAX = 1024
BODY_MAX = 60_000
PLUGIN_KEEP_S = 7 * 24 * 3600  # an older generated plugin folder is removed (a running agent's is newer)
MANIFEST = {"name": PLUGIN, "version": "1.0.0",
            "description": "The user's own Gusset skills (Settings -> Skills). Gusset's built-in skills take precedence."}


class SkillError(ValueError):
    pass


def user_dir() -> Path:
    """The user's skills: ``<Gusset's config folder>/skills`` (``GUSSET_CONFIG`` in tests)."""
    from .vendors.settings import config_dir

    return config_dir() / "skills"


def parse(text: str) -> tuple[dict[str, str], str]:
    """A SKILL.md's frontmatter (its ``key: value`` lines; a double-quoted value is unquoted) and its body."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    meta: dict[str, str] = {}
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:]).strip()
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                try:
                    value = json.loads(value)
                except ValueError:
                    value = value[1:-1]
            meta[key.strip()] = value
    return {}, text.strip()


def render(name: str, description: str, body: str) -> str:
    """A SKILL.md: Claude Code's frontmatter (the description quoted when YAML would misread it) and the body."""
    plain = not re.search(r"[:#\"'\[\]{}&*!|>%@`]|^[-?\s]|\s$", description)
    desc = description if plain else json.dumps(description, ensure_ascii=False)
    return f"---\nname: {name}\ndescription: {desc}\n---\n\n{body.strip()}\n"


def _entry(path: Path, plugin: str) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse(text)
    name = path.parent.name
    return {"name": name, "skill": f"{plugin}:{name}", "description": meta.get("description", ""),
            "path": str(path), "text": text, "body": body, "meta_name": meta.get("name", "")}


def builtins() -> dict[str, dict[str, Any]]:
    """Gusset's own skills, name -> entry (read-only)."""
    out = {}
    for p in sorted((BUILTIN_PLUGIN / "skills").glob("*/SKILL.md")):
        e = _entry(p, BUILTIN)
        out[e["name"]] = dict(e, builtin=True, loaded=True)
    return out


def user_skills() -> list[dict[str, Any]]:
    """The user's skills, each with ``loaded`` and, when it is not, ``why`` (a built-in's name wins)."""
    root = user_dir()
    if not root.is_dir():
        return []
    taken = set(builtins())
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        md = d / "SKILL.md"
        if not md.is_file():
            out.append({"name": d.name, "skill": f"{PLUGIN}:{d.name}", "description": "", "path": str(md),
                        "text": "", "body": "", "loaded": False, "why": "it has no SKILL.md"})
            continue
        e = dict(_entry(md, PLUGIN), builtin=False, loaded=True)
        if d.name in taken:
            e.update(loaded=False, why=f"the built-in skill {d.name} takes precedence: rename its folder to use it")
        elif not NAME_RE.match(d.name) or len(d.name) > NAME_MAX:
            e.update(loaded=False, why="its folder name is not a skill name (a-z, 0-9 and hyphens)")
        elif e["meta_name"] and e["meta_name"] != d.name:
            e.update(loaded=False, why=f"its SKILL.md says name: {e['meta_name']}, not its folder's name")
        elif not e["description"]:
            e.update(loaded=False, why="its SKILL.md has no description")
        out.append(e)
    return out


def find(name: str) -> dict[str, Any] | None:
    """A skill by name: Gusset's (which wins) or the user's."""
    b = builtins().get(name)
    if b is not None:
        return b
    return next((s for s in user_skills() if s["name"] == name), None)


def validate(name: str, description: str, body: str) -> tuple[str, str, str]:
    name = str(name or "").strip()
    description = " ".join(str(description or "").split())
    body = str(body or "").replace("\r\n", "\n").strip()
    if not NAME_RE.match(name) or len(name) > NAME_MAX:
        raise SkillError(f"skill name {name!r}: use a-z, 0-9 and single hyphens, at most {NAME_MAX} characters "
                         "(e.g. deburr-edges)")
    if name in builtins():
        raise SkillError(f"{name} is one of Gusset's built-in skills (gusset:{name}), which take precedence: save "
                         "the user's skill under another name")
    if not description:
        raise SkillError("description is required: what the skill is for and when to use it, in one or two "
                         "sentences (the agent reads it to decide when to load the skill)")
    if len(description) > DESCRIPTION_MAX:
        raise SkillError(f"description is {len(description)} characters; at most {DESCRIPTION_MAX}")
    if not body:
        raise SkillError("body is required: the instructions, in Markdown")
    if len(body) > BODY_MAX:
        raise SkillError(f"body is {len(body)} characters; at most {BODY_MAX}")
    if body.startswith("---"):
        raise SkillError("body is the instructions only: Gusset writes the frontmatter (name, description)")
    return name, description, body


# ------------------------------------------------------------------ the user's folder
def save(name: str, description: str, body: str) -> Path:
    """Write the user's skill (a new one or a change)."""
    name, description, body = validate(name, description, body)
    d = user_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / "SKILL.md"
    tmp = d / f".SKILL.md.{uuid.uuid4().hex[:8]}"
    tmp.write_text(render(name, description, body), encoding="utf-8")
    os.replace(tmp, path)
    return path


def remove(name: str) -> bool:
    """Remove the user's skill (its whole folder). Never a built-in's."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return False
    d = user_dir() / name
    if not d.is_dir():
        return False
    shutil.rmtree(d)
    return True


# ------------------------------------------------------------------ a task's staged changes
def staged(root: Path) -> dict[str, dict[str, str] | None]:
    """What a task staged: name -> {description, body} (add or change) or None (remove)."""
    try:
        raw = json.loads((Path(root) / STAGED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): (v if isinstance(v, dict) else None) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _write_staged(root: Path, cur: dict[str, dict[str, str] | None]) -> None:
    path = Path(root) / STAGED
    if not cur:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cur, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def stage(root: Path, name: str, description: str, body: str) -> dict[str, str]:
    name, description, body = validate(name, description, body)
    cur = staged(root)
    cur[name] = {"description": description, "body": body}
    _write_staged(root, cur)
    return cur[name]


def stage_remove(root: Path, name: str) -> str:
    """Stage removing the user's skill; a skill this task only added is simply dropped. Returns what happened."""
    cur = staged(root)
    exists = any(s["name"] == name for s in user_skills())
    if name in builtins() and not exists:
        raise SkillError(f"{name} is a built-in skill (gusset:{name}); built-in skills cannot be removed")
    if not exists:
        if cur.get(name):
            del cur[name]
            _write_staged(root, cur)
            return "dropped"
        raise SkillError(f"the user has no skill {name!r}; skills() lists them")
    cur[name] = None
    _write_staged(root, cur)
    return "staged"


def apply_staged(changes: dict[str, dict[str, str] | None]) -> list[str]:
    """Approve: write the task's skill changes to the user's folder."""
    done = []
    for name, entry in sorted(changes.items()):
        if entry is None:
            remove(name)
        else:
            save(name, entry.get("description", ""), entry.get("body", ""))
        done.append(name)
    return done


def summary(name: str, entry: dict[str, str] | None) -> dict[str, Any]:
    """What a task's card shows of a skill change: add, change (with a line diff of the body) or remove."""
    cur = next((s for s in user_skills() if s["name"] == name), None)
    out: dict[str, Any] = {"name": name, "skill": f"{PLUGIN}:{name}"}
    if entry is None:
        return {**out, "action": "remove", "description": (cur or {}).get("description", ""),
                "body": (cur or {}).get("body", "")}
    out.update(description=entry.get("description", ""), body=entry.get("body", ""))
    if cur is None:
        return {**out, "action": "add"}
    diff = ["…" if line.startswith("@@") else line
            for line in list(difflib.unified_diff(cur.get("body", "").splitlines(), out["body"].splitlines(),
                                                  lineterm="", n=2))[2:]]
    return {**out, "action": "change", "diff": diff,
            "old_description": cur.get("description", "") if cur.get("description") != out["description"] else None}


# ------------------------------------------------------------------ what the CLI loads
def signature() -> tuple[tuple[str, int, int], ...]:
    """The user's skills as a running agent loaded them (each SKILL.md's name, time and size): an agent process
    whose signature differs starts again (resumed) for its next message, so it loads the change."""
    root = user_dir()
    if not root.is_dir():
        return ()
    out = []
    for p in sorted(root.glob("*/SKILL.md")):
        try:
            st = p.stat()
        except OSError:
            continue
        out.append((p.parent.name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def agent_plugin_dir() -> Path:
    """The ``--plugin-dir`` for an agent: Gusset's plugin, or, when the user has skills that load, a folder with
    Gusset's plugin and theirs (in Gusset's cache folder, named by its contents' hash)."""
    mine = [s for s in user_skills() if s["loaded"]]
    if not mine:
        return BUILTIN_PLUGIN
    files: list[tuple[str, bytes]] = []
    for p in sorted(BUILTIN_PLUGIN.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            files.append((f"{BUILTIN}/{p.relative_to(BUILTIN_PLUGIN).as_posix()}", p.read_bytes()))
    files.append((f"{PLUGIN}/.claude-plugin/plugin.json", json.dumps(MANIFEST, indent=1).encode()))
    for s in mine:
        src = Path(s["path"]).parent
        for p in sorted(src.rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                files.append((f"{PLUGIN}/skills/{s['name']}/{p.relative_to(src).as_posix()}", p.read_bytes()))
    h = hashlib.sha256()
    for rel, data in files:
        h.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
    from .catalog.images import cache_dir

    base = cache_dir() / "agent-plugins"
    target = base / h.hexdigest()[:16]
    if target.is_dir():
        return target
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f".tmp-{uuid.uuid4().hex[:8]}"
    for rel, data in files:
        out = tmp / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    try:
        os.replace(tmp, target)
    except OSError:  # another agent built the same folder first
        shutil.rmtree(tmp, ignore_errors=True)
    _prune(base, keep=target)
    return target


def _prune(base: Path, keep: Path) -> None:
    now = time.time()
    for d in base.iterdir():
        try:
            if d != keep and d.is_dir() and now - d.stat().st_mtime > PLUGIN_KEEP_S:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# ------------------------------------------------------------------ the agent's tools (ProjectService)
class SkillToolsMixin:
    def skills(self, name: str | list[str] | None = None) -> dict[str, Any]:
        """List available skills or read the named skills, including what this task staged."""
        from .service import ServiceError, read_many

        if isinstance(name, list):
            return read_many(name, self.skills)
        pending = staged(self.root) if getattr(self, "in_task", False) else {}
        if name:
            # Accept the same qualified names that skills() advertises, without crossing namespaces.
            prefix, sep, short = name.partition(":")
            if sep and ((prefix == BUILTIN and short in builtins())
                        or (prefix == PLUGIN and short not in builtins())):
                name = short
            if name in pending:
                p = pending[name]
                if p is None:
                    return {"name": name, "skill": f"{PLUGIN}:{name}", "staged": "remove"}
                return {"name": name, "skill": f"{PLUGIN}:{name}", "staged": "save", "builtin": False, **p}
            s = find(name)
            if s is None:
                raise ServiceError(f"no skill {name!r}; skills() lists them")
            return {k: s[k] for k in ("name", "skill", "description", "body", "builtin", "loaded")
                    if k in s} | ({"why": s["why"]} if s.get("why") else {})
        out: dict[str, Any] = {
            "builtin": [{"skill": s["skill"], "description": s["description"]} for s in builtins().values()],
            "user": [{"skill": s["skill"], "description": s["description"], "loaded": s["loaded"],
                      **({"why": s["why"]} if s.get("why") else {})} for s in user_skills()],
            "note": "user:* skills are the user's, in every project; Gusset's built-in gusset:* skills take "
                    "precedence over them. Pass one name or a list to skills(name) for the text."}
        if pending:
            out["staged"] = {n: ("remove" if e is None else "save") for n, e in pending.items()}
        return out

    def skill_save(self, name: str, description: str, body: str) -> dict[str, Any]:
        """Add or change one of the user's skills: staged in the app's task (saved on Approve), else saved now."""
        from .service import ServiceError

        try:
            if getattr(self, "in_task", False):
                entry = stage(self.root, name, description, body)
                return {"skill": summary(name, entry),
                        "where": "staged in this task: saved for the user (every project) when they approve it",
                        "next": "propose_task with a note naming the skill (part \"project\")"}
            path = save(name, description, body)
        except SkillError as exc:
            raise ServiceError(str(exc)) from exc
        return {"skill": f"{PLUGIN}:{name}", "saved": str(path),
                "note": "Agents started from now on load it (the user's Gusset skills, every project)."}

    def skill_remove(self, name: str) -> dict[str, Any]:
        """Remove one of the user's skills: staged in the app's task, else removed now."""
        from .service import ServiceError

        try:
            if getattr(self, "in_task", False):
                what = stage_remove(self.root, name)
                return {"skill": f"{PLUGIN}:{name}", "staged": what,
                        "next": "propose_task with a note naming the skill" if what == "staged" else
                        "nothing left to remove: this task had only added it"}
            if not remove(name):
                raise SkillError(f"{name} is a built-in skill (gusset:{name}); built-in skills cannot be removed"
                                 if name in builtins() else f"the user has no skill {name!r}; skills() lists them")
        except SkillError as exc:
            raise ServiceError(str(exc)) from exc
        return {"skill": f"{PLUGIN}:{name}", "removed": True}
