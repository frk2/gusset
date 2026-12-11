# Windows and macOS testing to do

Gusset is in development mode (AGENTS.md, "Development mode"): pull requests are checked locally on Linux only, with
lint and focused UI tests (no GitHub CI), and nothing is built, run or tested on Windows or macOS. Every pull request
merged in this mode adds one file here, so these checks can be run when development mode ends.

## The list

Print every entry as one list, oldest PR first:

```bash
python3 scripts/platform_backlog.py               # the whole list, as Markdown
python3 scripts/platform_backlog.py --check       # only check that every entry is well formed
```

## Add a pull request's entry

One file per pull request, `docs/platform-test-backlog/<PR number>.md`, so pull requests that merge in a row never
edit the same file (one shared table made each merge leave the next open pull request conflicting). Open the pull
request first to learn its number, then commit its file:

```markdown
# #142 The pull request's title

What to try on Windows and macOS: the feature, the UI to click through, installers or packaging when they changed.
```

The first line is `# #<number> <title>`, with the number the file is named after; the text after it is free
Markdown. Never edit this README or another pull request's file to add yours.

## Mark an entry done on a platform

After running an entry's checks on a platform, add a heading to its file, `## Windows: done` or `## macOS: done`, and
under it what ran, where, and what it showed (and the pull request that fixed what failed). `--todo windows` or
`--todo macos` then leaves the entry out:

```bash
python3 scripts/platform_backlog.py --todo macos   # what is left to check on macOS
```

## When development mode ends

Run each entry's checks on Windows and macOS, then delete the entry files (keep this README, or remove the folder
with the rest of development mode).
