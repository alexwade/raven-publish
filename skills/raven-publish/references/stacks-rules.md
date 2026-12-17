# The Stacks and raven: rules the skill applies

Rules as of 2026-12-17 (the `RULES_VERSION` in `scripts/check.py`). Sources:

- Quickstart with MyST: https://docs.thestacks.org/thestacks/publish/quickstart-myst/
- Write in MyST: https://docs.thestacks.org/thestacks/publish/write-myst/
- Publication types: https://docs.thestacks.org/thestacks/publish/publication-types/
- Create and release (publication fields): https://docs.thestacks.org/thestacks/publish/create-and-release/
- Citations: https://docs.thestacks.org/thestacks/publish/citations/
- raven CLI reference: https://docs.thestacks.org/raven/developers/cli/

## Install raven

Download the archive for your platform from https://github.com/Astera-org/raven/releases/latest (`raven-<version>-darwin-arm64.tar.gz`, `darwin-x64`, `linux-x64`, `linux-arm64`, or `raven-<version>-windows-x64.zip`), then:

```bash
tar -xzf raven-*-darwin-arm64.tar.gz
mkdir -p ~/.local/bin && mv raven ~/.local/bin/
xattr -d com.apple.quarantine ~/.local/bin/raven   # macOS, if downloaded with a browser
raven auth login https://api.thestacks.org
```

## Frontmatter that raven reads

`title`, `subtitle`, `abstract`, `license`, `keywords`, `doi`, `authors` (`name`, `orcid`, `email`, `roles`), `bibliography`; `numbering` and `math` are kept with the version. Everything else (`date`, `affiliations`, `corresponding`, `community`, …) stays in the file but is not sent.

| Field | Rule |
|---|---|
| `title` | Required. A declarative statement of what the work is. |
| `subtitle` | Optional, at most 280 characters. |
| `abstract` | Optional. Shown to readers as **Purpose**. |
| `license` | `CC-BY-4.0` or `CC0-1.0` (SPDX IDs). Locked on release. |
| `keywords` | Become the tags. Exactly one publication type: Idea, Open question, Observation, Method, Result, Dataset, Resource, Informative failure (formerly Negative data), Perspective. At most one status tag: Feedback requested, Revised after community feedback, Not actively updating, Paused. |
| `authors` | Matched to Stacks users by ORCID iD, then email. Unmatched authors are reported as warnings and dropped from the byline. Roles are CRediT roles; an author with no role gets Writing. |
| `doi` | Locked on release. |
| `bibliography` | Local `.bib` files only; URLs are refused. Only cited entries are published. |

Set on the draft page, not in the frontmatter: Subject (required), Community (or `--org`), Additional assets, Feedback form, contributor affiliations and the Byline switch. Slug, license, subject and DOI are locked on release.

## MyST support

| Feature | On The Stacks |
|---|---|
| `{include}`, `{literalinclude}` | Stops `raven pubs create` (exit code 5) |
| `{embed}` | Not supported |
| Raw HTML | Dropped |
| `{bibliography}`, `{toc}`, `{index}` | No effect |
| `{code-cell}` | Shown, not run (no outputs) |
| `math` macros | Kept, not yet applied on the page |
| Images, figures, `{iframe}` | Local files (uploaded by raven) or absolute URLs |
| Citations | `{cite}` with a DOI or BibTeX key, `@key`, `[@a; @b]`, or `[](https://doi.org/...)` |

## raven commands

```text
raven auth login [<api-url>]          raven auth status (exit 3 if expired)
raven orgs list | raven orgs get <slug>
raven pubs create <path> [--slug] [--org]... [--page] [--dry-run]
raven pubs push <path> [--page] [--force] [--new-version] [--dry-run]
raven pubs get [<path>] [--draft [--rebuild]] [--bibliography [<file>]] [--format md|json]
raven pubs publish [<path>]           prints the draft page link
```

Exit codes: 0 success; 1 other error; 2 usage error (also: push after release without `--new-version`); 3 auth or permission; 4 not found; 5 validation; 6 network; 7 server error; 8 conflict (the draft changed on the server).

`raven` links the document to its publication in `.raven/publications.json`. Keep it with the document.
