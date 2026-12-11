---
name: user-projects
description: The rule for the user's own Gusset projects (a project folder outside this repo, its parts, joints or assembly, "my bracket"). Never change one; read the request as a hint of what to fix in Gusset, and check it only on a copy with scratch settings on a virtual display. Use whenever a task, a note or a message names, quotes or asks to change, check or fix a user's project, or when a fix in Gusset should be shown on the user's model.
---

# The user's projects

A user's project is their design, not Gusset's. An agent working on Gusset (this repo) **never changes it**: not with
a diff checked on a copy, not through Gusset's history, not after asking. The user changes their project
themselves, in their Gusset, with its agent.

A request that names one ("mark my bushings pressed", "add a bore to my tube") is **a hint and an
example of what to fix in Gusset**: why did the user have to ask? Find what Gusset got wrong or does not offer, fix
it here, and show the fix on a repo example. The user's project tells you what to fix; it is never the thing you
change.

## Rules

- **Never write to the project.** No edits, no new files, and no Gusset run in place: a regen writes the
  project's build cache, and the app writes its settings. Read its files, or copy them (below).
- **Don't offer to change it.** No "shall I apply this to your project?" questions or options. Report what Gusset
  does now and what the copy shows; the user decides what to do in their project.
- **Never touch the user's Gusset**: not their running app (it does not reload files changed from outside, and its
  Undo would not know), not `~/.config/Gusset`, their settings, Homegrown shop, maker data or caches. Check
  with the scratch environment below, on Xvfb (`WAYLAND_DISPLAY` unset), and close every window you open.
- **Keep it private.** This repo is public. No name, path, part, number or screenshot from the user's project goes
  into a commit, test, fixture, example, doc, PR, issue or any other public place. Reproduce the problem with a
  repo example (`examples/`) or a synthetic fixture; keep copies and screenshots in the task's temporary folder.
- **Nothing leaves the machine.** No upload of the project or its files to a maker, vendor or other service;
  `GUSSET_NO_NETWORK=1` in the scratch environment refuses Gusset's own requests.

## Turn the request into a Gusset fix

1. Read the request and the project's files it names (read-only). Write down the hint in one line: what the user
   wanted Gusset to do or to know.
2. Copy the project and check the copy as it is (below): does Gusset show the problem? Often the request's
   premise is wrong (an overlap that is not there, a size the maker does not stock); say so.
3. Find the gap in Gusset: a check that stays silent, advice the agent does not give, a tool the agent lacks, a
   default that is wrong, a BOM line that leaves something out.
4. Reproduce the gap in a repo example or fixture, fix Gusset (a PR, the repo's usual rules and checks), and show
   the fix on that example.
5. Optionally, show what the user's project gets from the fix: check the copy again on the PR's branch. Report it
   to the user in the task (never in the PR): what Gusset now says about their model, and the change they could
   ask their Gusset's agent for. Do not make that change.
6. Report follow-up work in your reply for the coordinator; do not create tasks.

Example: a request to mark a project's bushing joints `join=pressed()` and give its tube bored H7 seats
(`tb.bore(...)`). The copy showed the bushings already sat with a little clearance, so there was no overlap to
resolve, and the joints had no `join=` because one side was a mock, which tools may leave unjoined. The hint for
Gusset: a rigid joint on a mock seated in a bore says nothing about its fit, so the user had to know to ask. The fix
belongs in Gusset (a hint or a check on such joints, shown on a repo example), not in the user's files.

## Check a copy

```bash
T=<the task's temporary folder>          # toastty task get --json: temporaryDirectory
.claude/skills/user-projects/scripts/copy_project.sh <project> "$T/user" before   # prints the copy's path
source "$T/user/env.sh"                  # scratch settings, config, shop, maker data, caches; no network
uv run python .claude/skills/user-projects/scripts/check_copy.py "$T/user/before" --part <part> > "$T/before.json"
```

- `copy_project.sh` copies with rsync (reading the project only), leaving out its tasks, history, versions,
  staging, the agent's MCP files and the makers' consent; it refuses a scratch folder inside the project. Run it
  again with another name (`after`) for a second copy to try a change on.
- The scratch Homegrown shop is the tests' (`tests/fixtures/makers/homegrown.toml`), not the user's; a finding
  that depends on the user's machines (a second operation's maker, a lathe or mill) says so. The maker stock is
  the tests' snapshot (`tests/fixtures/stock`), not today's.
- `check_copy.py` prints JSON: the assembly checks' summary and findings, every part's DFM errors and warnings,
  each `--part`'s whole DFM result, and the BOM's lines.

Screenshots of the copy in the app (Assembly checks, BOM, a part's Process tab), on Xvfb:

```bash
source "$T/user/env.sh"
SHOT_COPY="$T/user/before" SHOT_DIR="$T/shots" SHOT_TAG=before SHOT_PART=<part> \
PATH=~/.local/opt/xvfb-user/root/usr/bin:$PATH QT_QPA_PLATFORM=xcb \
  xvfb-run -a -s "-screen 0 1920x1080x24" uv run pytest -q -p no:cacheprovider \
  .claude/skills/user-projects/scripts/shots.py
```

Run it in the background with a watchdog (it takes about a minute on a small project, longer on a big one;
`SHOT_COUNT` waits for that many instances first). Look at each screenshot before you show it, and show them only in
the task's Scratchpad, never in a PR.
