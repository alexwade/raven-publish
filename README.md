# raven-publish

A Claude skill for publishing MyST Markdown documents to [The Stacks](https://thestacks.org) with the [`raven`](https://github.com/Astera-org/raven) command line interface (CLI).

`raven pubs create` sends the paper that it is given and reports problems as exit codes and warnings. `raven-publish` checks the document first, fixes the mechanical problems (with your approval), runs `raven` for you, and recovers from `raven` errors. You stay in charge of the content and of release; the skill will never publicly release a publication.

## What it checks

| Stage | Checks |
|---|---|
| **Frontmatter** | `title`; `subtitle` length (280 characters); `license` is `CC-BY-4.0` or `CC0-1.0` (fixes common variants); exactly one publication type in `keywords` (Idea, Open question, Observation, Method, Result, Dataset, Resource, Informative failure, Perspective) and at most one status tag; CRediT roles; keys that raven does not send (for example `community`, which needs `--org`) |
| **ORCID iDs** | (1) form and check digit (ISO 7064 MOD 11-2); (2) the frontmatter name is on the public ORCID record; (3) only if step 2 fails, a closer name comparison decides whether the *name* has a typo (proposes a fix) or the *ORCID* is wrong (warns) |
| **MyST** | unclosed fences; unsupported directives (`{include}`, `{literalinclude}`, `{embed}`); directives with no effect (`{bibliography}`, `{toc}`, `{index}`); `{code-cell}`; raw HTML; skipped heading levels; ragged tables; `math` macros (not yet applied on The Stacks) |
| **Integrity** | local images and `{iframe}` files exist, with exact case; bibliography files are local and parse; each cited key is defined once; uncited entries; each DOI resolves at doi.org, and its registered title matches the BibTeX title; each cross-reference points to a label that exists |

It then runs `raven auth status`, a `--dry-run`, and `raven pubs create` (or `raven pubs push` for a document that is already linked to a publication). It handles each raven exit code: for example, after a conflict (exit code 8) it fetches the server draft with `raven pubs get --draft --rebuild` and helps you merge, without `--force`.

## Requirements

- [Claude Code](https://claude.com/claude-code) (CLI, desktop or IDE). The skill runs commands on your machine, so it does not work in the claude.ai web chat.
- [`raven`](https://github.com/Astera-org/raven/releases/latest), installed and logged in (`raven auth login`). See the [raven CLI reference](https://docs.thestacks.org/raven/developers/cli/).
- [`uv`](https://docs.astral.sh/uv/) to run the checker (it installs PyYAML on first use). Without `uv`: Python 3.10 or later with PyYAML, and `python3 scripts/check.py`.
- Network access for the DOI and ORCID lookups (optional; `--offline` skips them).

## Install

Choose one of the following.

### a) As a Claude Code plugin (recommended)

In Claude Code:

```text
/plugin install raven-publish --marketplace alexwade/raven-publish
```

On Claude Code versions before 2.1.275, add the marketplace first:

```text
/plugin marketplace add alexwade/raven-publish
/plugin install raven-publish@raven-publish
```

Updates arrive with `/plugin update raven-publish`. As a plugin, the skill is named `/raven-publish:raven-publish`.

### b) As a personal skill (git)

```bash
git clone https://github.com/alexwade/raven-publish.git ~/src/raven-publish
mkdir -p ~/.claude/skills
ln -s ~/src/raven-publish/skills/raven-publish ~/.claude/skills/raven-publish
```

Update with `git -C ~/src/raven-publish pull`. To share the skill with everyone working in one project instead, link or copy it into that project's `.claude/skills/` folder.

### c) As a personal skill (no git)

```bash
curl -L https://github.com/alexwade/raven-publish/archive/refs/heads/main.tar.gz | tar -xz -C /tmp
mkdir -p ~/.claude/skills
cp -R /tmp/raven-publish-main/skills/raven-publish ~/.claude/skills/
```

Start a new Claude Code session after installing (b) or (c); the skill is then available as `/raven-publish`.

## Use

```text
/raven-publish paper.md
/raven-publish paper.md --org thestacks --slug my-slug
/raven-publish . --page article.md          # a MyST project with myst.yml
```

Or ask in plain words: "check this paper for The Stacks", "push my edits to the draft".

The checker also runs on its own (for example in CI):

```bash
uv run skills/raven-publish/scripts/check.py paper.md            # readable report
uv run skills/raven-publish/scripts/check.py paper.md --json     # for tools
uv run skills/raven-publish/scripts/check.py paper.md --offline  # no network calls
```

It exits with 0 if there are no errors and 1 if there are errors. Example output (shortened):

```text
raven-publish check · paper.md · rules as of 2026-12-17
3 error(s), 2 warning(s), 1 note(s)

[ERROR  ] frontmatter license-invalid   line 4   `license: CC BY 4.0` is not one of CC-BY-4.0, CC0-1.0. It looks like `CC-BY-4.0`.
[ERROR  ] integrity   file-case         line 32  `figures/fig1.png` exists only with different upper/lower case; the server is case sensitive.
[ERROR  ] myst        unsupported-literalinclude line 43  `{literalinclude}` stops `raven pubs create` (exit code 5).
[WARNING] frontmatter orcid-name-near   line 10  `Alex D. Wde` is close to, but not the same as, the name on ORCID 0000-0002-9366-1507: `Alex D. Wade`. Update the frontmatter to match?
[WARNING] integrity   doi-title-mismatch line 25 DOI `10.1038/sdata.2016.18` is registered as “The FAIR Guiding Principles …”, but the BibTeX title is “Ravens and their tools”. Wrong DOI?
```

## Privacy

The checker sends ORCID iDs to the public ORCID API (`pub.orcid.org`) and DOIs to `doi.org`, and nothing else. Use `--offline` to skip both. Everything sent to The Stacks goes through `raven`, under your own login.

## How it is built

```text
.claude-plugin/                plugin and marketplace manifests
skills/raven-publish/
  SKILL.md                     the workflow Claude follows
  scripts/check.py             the local checker (Python standard library + PyYAML)
  references/stacks-rules.md   the rules, with links to The Stacks documentation
tests/                         pytest tests and fixtures
```

The rules follow The Stacks and raven documentation as of the date in `RULES_VERSION` (printed in every report), so a stale copy is easy to spot. Run the tests with:

```bash
uv run --with pytest --with pyyaml pytest tests                              # offline
RAVEN_PUBLISH_NETWORK=1 uv run --with pytest --with pyyaml pytest tests      # with ORCID and DOI lookups
```

## License

[Apache-2.0](LICENSE)
