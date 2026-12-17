---
name: raven-publish
description: Check a MyST Markdown document for The Stacks (thestacks.org) and send it with the `raven` CLI. Use when the user wants to publish, upload, push, validate, or check a paper or publication for The Stacks, or mentions `raven pubs create`, `raven pubs push`, or a raven error or exit code. Runs local integrity checks (frontmatter, publication type, license, ORCID iDs against the ORCID registry, MyST syntax, unsupported directives, files, citations, DOIs, cross-references), fixes what it can with the author's approval, runs raven, and recovers from raven errors. Never releases a publication.
argument-hint: <paper.md | project-dir> [--page <file>] [--org <slug>] [--slug <slug>]
allowed-tools: Bash(uv run *), Bash(raven auth status*), Bash(raven pubs create * --dry-run*), Bash(raven pubs push * --dry-run*), Bash(raven pubs get *), Bash(raven orgs *), Bash(raven --version), Bash(raven version*), Read, Grep, Glob
---

# raven-publish

Prepare a MyST document for The Stacks, then send it with `raven`. The author stays in charge: show every change to the document before making it, and never release a publication.

Arguments: `$ARGUMENTS`. The first argument is a `.md` file or a MyST project directory (with `myst.yml`). Pass `--page`, `--org` and `--slug` through to raven. If no path is given, look for a single `.md` file (or `myst.yml`) in the current directory, and ask if there is more than one.

The rules this skill applies are in [references/stacks-rules.md](references/stacks-rules.md), with links to The Stacks documentation. Read it when you need to explain a finding or a raven error.

## Prerequisites

Check once, and stop with a clear message if one is missing:

- `raven --version` works. If not, point the user to the install steps in the rules reference.
- `uv --version` works (the checker is a `uv` script). Fallback: `python3 scripts/check.py` with PyYAML installed.

## Stage 1–3: run the checker

```bash
uv run <skill-dir>/scripts/check.py <path> [--page <file>] --json
```

`<skill-dir>` is the folder that holds this SKILL.md (the base directory shown when the skill loads). The checker exits 0 (no errors), 1 (errors found) or 2 (usage). It reports findings in three stages (`frontmatter`, `myst`, `integrity`), each with a severity, a code, a message, a line, and sometimes a `fix`. It prints the rules version it was built against; include it in your summary.

It looks things up at doi.org and pub.orcid.org. If the user is offline, or asks you not to make network calls, add `--offline` and say that DOI and ORCID name checks were skipped.

## Handle the findings

Summarise the report for the author, grouped by stage, errors first. Then work through it:

1. **Mechanical fixes with a `fix` value** (license spelling, publication type case, status tag case, CRediT role spelling). Propose them together as one list, showing old and new values. Apply them with Edit only after the author agrees.
2. **ORCID findings.** The checker confirms each ORCID in up to three steps (checksum, record check, then a name string match only if the record check failed):
   - `orcid-name-near`: the ORCID is probably right and the name has a typo. Show the name on the ORCID record and ask whether to update `name` in the frontmatter. Do not change it without a yes.
   - `orcid-name-mismatch` or `orcid-not-found`: the ORCID is probably mistyped or belongs to someone else. Warn, show the record's name, and ask the author for the correct iD. Never guess one.
   - `orcid-checksum` or `orcid-format`: a digit is wrong. Ask for the correct iD.
3. **Body changes** (inline an `{include}` or `{literalinclude}`, replace raw HTML, close a fence, fix a heading level, fix a table row, rename a label). Show the exact edit (a short before and after) and apply it only after the author agrees. Never rewrite prose for style.
4. **Missing files, undefined citation keys, unresolved DOIs, DOI title mismatches.** These need the author's knowledge. Explain each one and suggest where to look; do not invent a DOI, a BibTeX entry or a file.
5. **Notes** (`info`) need no action. Mention the ones that matter (for example, `key-not-sent` for `community`, which means passing `--org`).

Re-run the checker after making changes, until it reports no errors or the author decides to go ahead anyway. Warnings do not block an upload, but say what each one will cost (for example, an author without an ORCID iD or email is dropped from the byline).

## Stage 4: run raven

1. `raven auth status`. Exit code 3 means not logged in or expired: ask the user to run `raven auth login` (it opens a browser), using `! raven auth login` in Claude Code, then continue. Note which server the profile points at (staging or production) and tell the author.
2. Decide between create and push. If `.raven/publications.json` next to the document already links this file to a publication, this is an update: use `raven pubs push`. Otherwise use `raven pubs create`.
3. Dry run first: `raven pubs create <path> [--page] [--org] [--slug] --dry-run` (or `push ... --dry-run`). Show the output.
4. Ask the author to confirm, then run the same command without `--dry-run`. For a push, remind them first that `push` replaces the title, subtitle, abstract, body and tags on the draft, so edits made on the draft page to those fields are lost.

### If raven fails

Read the exit code and act on the cause:

| Exit code | Meaning | What to do |
|---|---|---|
| 2 | Usage error, or the publication has been released | If released, explain that a new version is needed and offer `raven pubs push <path> --new-version`. Otherwise fix the command. |
| 3 | Not logged in, or no permission | Ask the user to run `raven auth login`, then retry. If logged in, they may not have edit rights to this publication. |
| 4 | Not found | The publication or organization does not exist on this server. Check the profile (staging or production) and `raven orgs list`. |
| 5 | Validation error | Map the message to a line in the document, fix it with the author (as above), re-run the checker, then retry. |
| 6 | Network error | Retry once, then report. |
| 7 | Server error | Retry once, then report; it is not the author's fault. |
| 8 | The draft changed on the server | Run `raven pubs get <path> --draft --rebuild > server.md`, show the author a diff between `server.md` and their file, help them merge, then push again. Use `--force` only if the author explicitly asks to discard the server's changes. |

## After a successful upload

1. Read raven's warnings (unmatched authors, undefined keys, images it could not upload) and explain each one.
2. List what is left to do on the draft page. The checker's `todo_on_draft_page` has the list: Subject (required), community (unless `--org` was passed), additional assets, the feedback form, author affiliations and the Byline switch, and the Import issues and Figures sections.
3. Print the draft page link with `raven pubs publish <path>` (it prints the link and does not release).
4. Remind the author that release happens on the draft page, that it registers DOIs, and that it cannot be undone. **Never release a publication or pass `--yes` or `--authors-consented` to `raven pubs publish`**; confirming that every byline author has consented is the author's decision.

## Rules for this skill

- The document is the author's. Show each change before making it, and keep changes to what a finding requires.
- Never invent identifiers (ORCID iDs, DOIs, BibTeX entries, slugs, organization slugs).
- Never use `raven pubs push --force` or release a publication unless the author explicitly asks, and never release from the command line.
- Keep `.raven/publications.json` with the document; `raven pubs push` needs it.
