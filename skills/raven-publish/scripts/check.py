#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6"]
# ///
"""Local integrity checks for a MyST document before `raven pubs create` / `raven pubs push`.

Usage:
    uv run check.py paper.md                 # a single MyST file
    uv run check.py . --page article.md      # a MyST project (myst.yml)
    uv run check.py paper.md --json          # machine-readable report
    uv run check.py paper.md --offline       # skip DOI and ORCID lookups

Exit codes: 0 no errors, 1 errors found, 2 usage error.

Each finding has a severity (error, warning, info), a stage (frontmatter, myst,
integrity), a code, a message, an optional line number in the source file, and
an optional `fix` (the exact replacement value the skill may propose).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

RULES_VERSION = "2026-12-17"   # date of the The Stacks / raven docs these rules follow
USER_AGENT = "raven-publish-skill/0.1 (+https://github.com/alexwade/raven-publish)"
TIMEOUT = 15

PUB_TYPES = ["Idea", "Open question", "Observation", "Method", "Result", "Dataset",
             "Resource", "Informative failure", "Perspective"]
PUB_TYPE_ALIASES = {"negative data": "Informative failure", "negative result": "Informative failure",
                    "tool": "Resource", "software": "Resource", "question": "Open question",
                    "hypothesis": "Idea", "opinion": "Perspective", "data": "Dataset"}
STATUS_TAGS = ["Feedback requested", "Revised after community feedback",
               "Not actively updating", "Paused"]
LICENSES = ["CC-BY-4.0", "CC0-1.0"]
LICENSE_ALIASES = {
    "cc-by": "CC-BY-4.0", "cc by": "CC-BY-4.0", "cc-by 4.0": "CC-BY-4.0", "cc by 4.0": "CC-BY-4.0",
    "cc-by-4": "CC-BY-4.0", "cc-by4.0": "CC-BY-4.0", "ccby": "CC-BY-4.0", "cc-by-4.0": "CC-BY-4.0",
    "https://creativecommons.org/licenses/by/4.0": "CC-BY-4.0",
    "http://creativecommons.org/licenses/by/4.0": "CC-BY-4.0",
    "cc0": "CC0-1.0", "cc-0": "CC0-1.0", "cc0 1.0": "CC0-1.0", "cc-zero": "CC0-1.0", "cc0-1.0": "CC0-1.0",
    "public domain": "CC0-1.0",
    "https://creativecommons.org/publicdomain/zero/1.0": "CC0-1.0",
}
CREDIT_ROLES = ["Conceptualization", "Data curation", "Formal analysis", "Funding acquisition",
                "Investigation", "Methodology", "Project administration", "Resources", "Software",
                "Supervision", "Validation", "Visualization", "Writing – original draft",
                "Writing – review & editing", "Writing"]
READ_BY_RAVEN = {"title", "subtitle", "abstract", "license", "keywords", "doi", "authors",
                 "numbering", "math", "bibliography"}
AUTHOR_KEYS_READ = {"name", "orcid", "email", "roles"}
UNSUPPORTED = {   # directive -> (severity, message)
    "include": ("error", "`{include}` stops `raven pubs create` (exit code 5). Inline the content."),
    "literalinclude": ("error", "`{literalinclude}` stops `raven pubs create` (exit code 5). Paste the code into a code block."),
    "embed": ("error", "`{embed}` is not supported on The Stacks. Copy the content in."),
    "bibliography": ("info", "`{bibliography}` has no effect; The Stacks builds the reference list from cited works. It can be removed."),
    "toc": ("info", "`{toc}` has no effect on The Stacks. It can be removed."),
    "tableofcontents": ("info", "`{tableofcontents}` has no effect on The Stacks. It can be removed."),
    "index": ("info", "`{index}` has no effect on The Stacks. It can be removed."),
    "code-cell": ("warning", "`{code-cell}` is shown but not run, so it has no outputs. Check the text does not refer to an output."),
}
CODE_DIRECTIVES = {"code", "code-block", "sourcecode", "literal", "code-cell", "mermaid", "math"}
FILE_DIRECTIVES = {"figure", "image", "iframe"}
HTML_RE = re.compile(r"<(/?)(div|span|img|br|p|table|tr|td|th|sup|sub|a|iframe|details|summary|"
                     r"center|font|b|i|u|em|strong|video|audio|section|style|script)\b[^>]*>", re.I)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s`<>\]\[)(\"'{}]+)")


@dataclass
class Finding:
    severity: str
    stage: str
    code: str
    message: str
    line: int | None = None
    fix: dict | None = None


@dataclass
class Report:
    path: str
    rules_version: str = RULES_VERSION
    findings: list[Finding] = field(default_factory=list)
    todo_on_draft_page: list[str] = field(default_factory=list)

    def add(self, *a, **k):
        self.findings.append(Finding(*a, **k))

    @property
    def errors(self):
        return [f for f in self.findings if f.severity == "error"]


# ── Helpers ──────────────────────────────────────────────────────────────────

def fold(s: str) -> str:
    """Lower case, accents removed, punctuation to spaces, single-spaced."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


def plain(s: str) -> str:
    """Lower case, punctuation to spaces, accents KEPT (so a missing accent is a difference)."""
    return " ".join(re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", s).lower()).split())


def http_json(url: str, accept: str = "application/json"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def exists_exact_case(base: Path, rel: str) -> bool:
    """True if rel exists under base with exactly this case (macOS disks ignore case; the server does not)."""
    p = base
    for part in Path(rel).parts:
        if part in (".", ""):
            continue
        if part == "..":
            p = p.parent
            continue
        try:
            if part not in os.listdir(p):
                return False
        except (FileNotFoundError, NotADirectoryError):
            return False
        p = p / part
    return p.exists()


def is_url(s: str) -> bool:
    return bool(re.match(r"^[a-z][a-z0-9+.-]*:", s, re.I))


CODE_SPAN_RE = re.compile(r"(?<![}`])(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def strip_code(s: str) -> str:
    """Remove inline code spans, but keep role content such as {cite}`key`."""
    return CODE_SPAN_RE.sub("", s)


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")


# ── ORCID ────────────────────────────────────────────────────────────────────

def orcid_checksum_ok(orcid: str) -> bool:
    digits = orcid.replace("-", "")
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    result = (12 - total % 11) % 11
    return digits[-1].upper() == ("X" if result == 10 else str(result))


def orcid_names(orcid: str) -> dict | None:
    """Public names on an ORCID record, or None if the record hides its name."""
    d = http_json(f"https://pub.orcid.org/v3.0/{orcid}/person")
    n = d.get("name") or {}
    given = ((n.get("given-names") or {}).get("value") or "").strip()
    family = ((n.get("family-name") or {}).get("value") or "").strip()
    credit = ((n.get("credit-name") or {}).get("value") or "").strip()
    others = [o.get("content", "").strip()
              for o in ((d.get("other-names") or {}).get("other-name") or []) if o.get("content")]
    if not (given or family or credit or others):
        return None
    full = " ".join(x for x in (given, family) if x)
    return {"given": given, "family": family, "full": full, "credit": credit, "others": others,
            "display": credit or full}


def _tokens_compatible(a: list[str], b: list[str]) -> bool:
    """Same family name (last token) and given names agree, allowing initials and a dropped middle name."""
    if not a or not b or a[-1] != b[-1]:
        return False
    ga, gb = a[:-1], b[:-1]
    if not ga or not gb:
        return True
    if not (ga[0] == gb[0] or (len(ga[0]) == 1 and gb[0].startswith(ga[0]))
            or (len(gb[0]) == 1 and ga[0].startswith(gb[0]))):
        return False
    i = j = 1
    while i < len(ga) and j < len(gb):
        x, y = ga[i], gb[j]
        if x == y or (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y)):
            i += 1
        j += 1
    return True


def name_matches(name: str, rec: dict, norm=plain) -> bool:
    cands = [rec["full"], rec["credit"], *rec["others"]]
    t = norm(name).split()
    return any(c and _tokens_compatible(t, norm(c).split()) for c in cands)


def classify_orcid_name(name: str, rec: dict) -> tuple[str, str]:
    """('match'|'near'|'mismatch', suggested name). Step 3 runs only when step 2 finds no match."""
    if name_matches(name, rec):                        # step 2: record check
        return "match", ""
    suggestion = rec["display"]
    # step 3: name string match, to decide whether the name or the ORCID is wrong
    if name_matches(name, rec, norm=fold):             # differs only in accents
        return "near", suggestion
    t = plain(name).split()
    if len(t) > 1 and name_matches(" ".join(t[1:] + t[:1]), rec):   # family name written first
        return "near", suggestion
    # a typo: both the given and the family name are close to a name on the record
    def close(x, y):
        if len(x) == 1 or len(y) == 1:                 # an initial: compare first letters
            return x[0] == y[0]
        return difflib.SequenceMatcher(None, x, y).ratio() >= 0.8
    t = fold(name).split()
    for c in [rec["full"], rec["credit"], *rec["others"]]:
        u = fold(c).split() if c else []
        if len(t) >= 2 and len(u) >= 2 and close(t[-1], u[-1]) and close(t[0], u[0]):
            return "near", suggestion
        if c and difflib.SequenceMatcher(None, fold(name), fold(c)).ratio() >= 0.9:
            return "near", suggestion
    return "mismatch", suggestion


# ── DOIs ─────────────────────────────────────────────────────────────────────

def norm_doi(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^(doi:|https?://(dx\.)?doi\.org/)", "", s, flags=re.I)
    return s.rstrip(".,;:").lower()


def doi_lookup(doi: str) -> tuple[bool | None, str]:
    """(exists, registered title). exists is None if the lookup failed."""
    try:
        h = http_json(f"https://doi.org/api/handles/{urllib.parse.quote(doi, safe='/')}")
        if h.get("responseCode") != 1:
            return False, ""
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False, ""
        return None, ""
    except Exception:
        return None, ""
    try:
        csl = http_json(f"https://doi.org/{urllib.parse.quote(doi, safe='/')}",
                        accept="application/vnd.citationstyles.csl+json")
        t = csl.get("title") or ""
        return True, t[0] if isinstance(t, list) and t else t
    except Exception:
        return True, ""


def titles_agree(a: str, b: str) -> bool:
    a, b = fold(re.sub(r"[{}]", "", a)), fold(re.sub(r"[{}]", "", b))
    if not a or not b:
        return True
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


# ── BibTeX (just enough to check keys, DOIs and titles) ──────────────────────

def _read_value(s: str, i: int) -> str:
    while i < len(s) and s[i] in " \t\r\n":
        i += 1
    if i >= len(s):
        return ""
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            depth += {"{": 1, "}": -1}.get(s[j], 0)
            if depth == 0:
                return s[i + 1:j]
            j += 1
        return s[i + 1:]
    if s[i] == '"':
        j = s.find('"', i + 1)
        return s[i + 1:j if j > 0 else None]
    m = re.match(r"[^,}\s]+", s[i:])
    return m.group(0) if m else ""


def parse_bib(text: str) -> list[dict]:
    entries = []
    starts = [m for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text)]
    for k, m in enumerate(starts):
        if m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        body = text[m.end(): starts[k + 1].start() if k + 1 < len(starts) else len(text)]
        e = {"key": m.group(2), "type": m.group(1).lower(), "line": text.count("\n", 0, m.start()) + 1}
        for fld in ("doi", "title", "url"):
            fm = re.search(rf"(?<![\w-]){fld}\s*=\s*", body, re.I)
            if fm:
                e[fld] = " ".join(_read_value(body, fm.end()).split())
        entries.append(e)
    return entries


# ── Document loading ─────────────────────────────────────────────────────────

def split_frontmatter(text: str):
    """(frontmatter text, body text, line number where the body starts)."""
    if not text.startswith("---"):
        return None, text, 1
    m = re.match(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|$)", text, re.S)
    if not m:
        return "", text, 1
    return m.group(1), text[m.end():], text.count("\n", 0, m.end()) + 1


def fm_line(fm_text: str, key: str) -> int | None:
    for i, line in enumerate(fm_text.splitlines(), start=2):
        if re.match(rf"\s*-?\s*{re.escape(key)}\s*:", line):
            return i
    return None


def load(path: Path, page: str | None):
    """Return (doc_path, base_dir, project_defaults, bib_candidates)."""
    if path.is_dir():
        myst = path / "myst.yml"
        project = {}
        if myst.exists():
            project = (yaml.safe_load(myst.read_text()) or {}).get("project", {}) or {}
        if page:
            doc = path / page
        else:
            toc_files = [t.get("file") for t in project.get("toc", []) if isinstance(t, dict) and t.get("file")]
            mds = toc_files or sorted(p.name for p in path.glob("*.md") if p.name.lower() != "readme.md")
            if len(mds) != 1:
                raise SystemExit(f"usage: {path} has {len(mds)} pages; pass --page <file>")
            doc = path / mds[0]
        bibs = project.get("bibliography") or [str(p.relative_to(path)) for p in path.rglob("*.bib")
                                               if "_build" not in p.parts]
        return doc, path, project, list(bibs) if isinstance(bibs, list) else [bibs]
    return path, path.parent, {}, []


# ── Checks ───────────────────────────────────────────────────────────────────

def check_frontmatter(rep: Report, fm: dict, fm_text: str, project: dict, offline: bool):
    st = "frontmatter"
    merged = {**{k: v for k, v in project.items() if k in ("license", "keywords", "authors", "numbering", "math")}, **fm}

    title = merged.get("title") or project.get("title")
    if not title or not str(title).strip():
        rep.add("error", st, "title-missing", "No `title`. The Stacks requires one.", fm_line(fm_text, "title"))
    sub = fm.get("subtitle")
    if sub and len(str(sub)) > 280:
        rep.add("error", st, "subtitle-too-long",
                f"`subtitle` is {len(str(sub))} characters; The Stacks allows 280.", fm_line(fm_text, "subtitle"))
    if not fm.get("abstract"):
        rep.add("info", st, "abstract-missing",
                "No `abstract`. It is optional, and is shown to readers as Purpose.")

    # license
    lic = merged.get("license")
    if isinstance(lic, dict):
        lic = lic.get("content") or lic.get("id")
    if not lic:
        rep.add("warning", st, "license-missing",
                "No `license`. Set `CC-BY-4.0` or `CC0-1.0` here, or on the draft page before release.")
    elif str(lic) not in LICENSES:
        key = str(lic).strip().lower().rstrip("/")
        fix = LICENSE_ALIASES.get(key)
        rep.add("error", st, "license-invalid",
                f"`license: {lic}` is not one of {', '.join(LICENSES)}."
                + (f" It looks like `{fix}`." if fix else ""),
                fm_line(fm_text, "license"), {"key": "license", "value": fix} if fix else None)
    else:
        rep.add("info", st, "license-locks", f"`license: {lic}` is locked when the publication is released.")

    # keywords: publication type and status tags
    kws = merged.get("keywords") or []
    if isinstance(kws, str):
        kws = [k.strip() for k in kws.split(",") if k.strip()]
    types = [k for k in kws if str(k) in PUB_TYPES]
    near = []
    for k in kws:
        s = str(k)
        if s in PUB_TYPES:
            continue
        exact_ci = next((t for t in PUB_TYPES if t.lower() == s.lower()), None)
        alias = PUB_TYPE_ALIASES.get(s.lower()) if s.lower() in ("negative data", "negative result") else None
        if exact_ci or alias:
            near.append((s, exact_ci or alias))
    line = fm_line(fm_text, "keywords")
    for wrong, right in near:
        rep.add("error" if not types else "warning", st, "pub-type-spelling",
                f"Keyword `{wrong}` looks like the publication type `{right}`; types are matched exactly.",
                line, {"key": "keywords", "replace": wrong, "value": right})
    n_types = len(types) + (len(near) if not types else 0)
    if n_types == 0:
        rep.add("warning", st, "pub-type-missing",
                "No publication type in `keywords`. Add exactly one of: " + ", ".join(PUB_TYPES) + ".", line)
    elif len(types) > 1:
        rep.add("warning", st, "pub-type-multiple",
                f"More than one publication type in `keywords` ({', '.join(types)}); a publication has exactly one.", line)
    statuses = [k for k in kws if str(k) in STATUS_TAGS]
    for k in kws:
        m = next((t for t in STATUS_TAGS if t.lower() == str(k).lower() and t != k), None)
        if m:
            rep.add("warning", st, "status-tag-spelling", f"Keyword `{k}` looks like the status tag `{m}`.",
                    line, {"key": "keywords", "replace": k, "value": m})
    if len(statuses) > 1:
        rep.add("warning", st, "status-tag-multiple",
                f"More than one status tag ({', '.join(statuses)}); use at most one.", line)
    if not kws:
        rep.add("warning", st, "keywords-missing", "No `keywords`; The Stacks needs at least one tag (the publication type).")

    # authors
    authors = merged.get("authors") or []
    if not authors:
        rep.add("warning", st, "authors-missing",
                "No `authors`. You will need to add contributors on the draft page.")
    lookups = {}
    for a in authors:
        if not isinstance(a, dict):
            rep.add("warning", st, "author-format", f"Author `{a}` has no `name`/`orcid` keys; it may not match a Stacks user.")
            continue
        name = str(a.get("name") or "").strip()
        line = fm_line(fm_text, "name") if name else None
        for i, l in enumerate(fm_text.splitlines(), start=2):
            if name and name in l:
                line = i
                break
        orcid = str(a.get("orcid") or "").strip()
        orcid = re.sub(r"^https?://(www\.)?orcid\.org/", "", orcid)
        if not orcid:
            if a.get("email"):
                rep.add("info", st, "author-email-only",
                        f"{name or 'An author'} has no `orcid`; The Stacks will try to match the email.", line)
            else:
                rep.add("warning", st, "author-no-orcid",
                        f"{name or 'An author'} has no `orcid` or `email`, so The Stacks cannot match them to a user. "
                        "Unmatched authors are dropped from the byline.", line)
        elif not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dXx]", orcid):
            rep.add("error", st, "orcid-format",
                    f"ORCID `{orcid}` for {name} is not in the form 0000-0000-0000-000X.", line)
        elif not orcid_checksum_ok(orcid):
            rep.add("error", st, "orcid-checksum",
                    f"ORCID `{orcid}` for {name} fails its check digit (ISO 7064 MOD 11-2); a digit is probably mistyped.", line)
        elif not offline and name:
            lookups[(name, orcid)] = line
        roles = a.get("roles") or []
        if isinstance(roles, str):
            roles = [roles]
        if not roles:
            rep.add("info", st, "author-no-roles", f"{name} has no `roles`; The Stacks will assign Writing.", line)
        for r in roles:
            rn = fold(str(r)).replace(" and ", " ")
            ok = any(fold(c).replace(" and ", " ") == rn for c in CREDIT_ROLES)
            if not ok:
                close = difflib.get_close_matches(str(r), CREDIT_ROLES, n=1, cutoff=0.6)
                rep.add("warning", st, "role-unknown",
                        f"Role `{r}` for {name} is not a CRediT role." + (f" Did you mean `{close[0]}`?" if close else ""),
                        line, {"author": name, "replace": r, "value": close[0]} if close else None)
        extra = sorted(set(a) - AUTHOR_KEYS_READ)
        if extra:
            rep.add("info", st, "author-keys-not-sent",
                    f"{name}: {', '.join('`'+k+'`' for k in extra)} stay in the file but raven does not send them "
                    "(set affiliations on the draft page).", line)

    # ORCID record checks, in parallel
    def look(item):
        (name, orcid), line = item
        try:
            return name, orcid, line, orcid_names(orcid), None
        except urllib.error.HTTPError as e:
            return name, orcid, line, None, "notfound" if e.code == 404 else f"HTTP {e.code}"
        except Exception as e:
            return name, orcid, line, None, f"{type(e).__name__}"
    with ThreadPoolExecutor(4) as ex:
        for name, orcid, line, rec, err in ex.map(look, lookups.items()):
            if err == "notfound":
                rep.add("error", st, "orcid-not-found",
                        f"ORCID `{orcid}` for {name} passes its checksum but no such record exists.", line)
            elif err:
                rep.add("info", st, "orcid-unchecked",
                        f"Could not reach the ORCID API for {name} ({err}); relied on the checksum only.", line)
            elif rec is None:
                rep.add("info", st, "orcid-name-private",
                        f"The ORCID record {orcid} keeps its name private; relied on the checksum only.", line)
            else:
                verdict, suggestion = classify_orcid_name(name, rec)
                if verdict == "match":
                    rep.add("info", st, "orcid-confirmed",
                            f"ORCID {orcid} is {name}'s record (`{rec['display']}`).", line)
                elif verdict == "near":
                    rep.add("warning", st, "orcid-name-near",
                            f"`{name}` is close to, but not the same as, the name on ORCID {orcid}: `{suggestion}`. "
                            "Update the frontmatter to match?", line,
                            {"author": name, "key": "name", "value": suggestion})
                elif verdict == "mismatch":
                    rep.add("warning", st, "orcid-name-mismatch",
                            f"ORCID {orcid} belongs to `{suggestion}`, not `{name}`. The ORCID is probably mistyped "
                            "or belongs to someone else.", line)

    doi = fm.get("doi")
    if doi and not DOI_RE.search(norm_doi(str(doi))):
        rep.add("error", st, "doi-format", f"`doi: {doi}` is not a DOI.", fm_line(fm_text, "doi"))

    for k in sorted(set(fm) - READ_BY_RAVEN):
        hint = " Pass `--org <slug>` to `raven pubs create` instead." if k in ("community", "communities", "org", "orgs") else ""
        rep.add("info", st, "key-not-sent", f"`{k}` stays in the file but raven does not send it.{hint}",
                fm_line(fm_text, k))
    rep.todo_on_draft_page = ["Subject (required, locked on release)",
                              "Community, unless you pass --org",
                              "Additional assets (links to code, data or materials)",
                              "Feedback form (optional)",
                              "Author affiliations and the Byline switch for each contributor",
                              "Review the Import issues and Figures sections"]


def scan_body(rep: Report, body: str, start: int, base: Path, fm: dict):
    """MyST structure, unsupported features, files, labels and references."""
    lines = body.split("\n")
    stack: list[tuple[str, int, str, int]] = []      # (char, length, directive, line)
    labels: dict[str, int] = {}
    heading_slugs: set[str] = set()
    refs: list[tuple[str, int]] = []
    files: list[tuple[str, int]] = []
    prose: list[tuple[str, int]] = []                # (text, line) outside literal code
    last_level = 1
    table: list[tuple[int, int]] = []

    def flush_table():
        if len(table) >= 2:
            want = table[0][1]
            for ln, n in table[1:]:
                if n != want:
                    rep.add("warning", "myst", "table-ragged",
                            f"Table row has {n} cells; the header has {want}.", ln)
        table.clear()

    for i, raw in enumerate(lines):
        ln = start + i
        s = raw.strip()
        # closing fences
        if stack:
            c, n, d, _ = stack[-1]
            if re.fullmatch(rf"{re.escape(c)}{{{n},}}", s):
                stack.pop()
                continue
        if stack and stack[-1][0] in "`~" and (stack[-1][2] in CODE_DIRECTIVES or stack[-1][2] == ""):
            continue                                    # literal code: no further parsing
        m = re.match(r"^(`{3,}|~{3,}|:{3,})\s*(\{([\w:-]+)\})?\s*(.*)$", s)
        if m and (m.group(1)[0] != ":" or m.group(2)):
            fence, directive, arg = m.group(1), (m.group(3) or "").lower(), m.group(4).strip()
            if fence[0] != ":" and not m.group(2):
                directive = ""                          # plain code block (```python)
            stack.append((fence[0], len(fence), directive, ln))
            if directive in UNSUPPORTED:
                sev, msg = UNSUPPORTED[directive]
                rep.add(sev, "myst", f"unsupported-{directive}", msg, ln)
            if directive in FILE_DIRECTIVES and arg:
                files.append((arg, ln))
            continue
        flush_table() if not s.startswith("|") else table.append((ln, len(re.findall(r"(?<!\\)\|", s.strip("|"))) + 1))
        lm = re.match(r"^:label:\s*(\S+)", s)
        if lm:
            if lm.group(1) in labels:
                rep.add("error", "integrity", "label-duplicate", f"Label `{lm.group(1)}` is defined twice.", ln)
            labels.setdefault(lm.group(1), ln)
        tm = re.match(r"^\(([\w:.-]+)\)=\s*$", s)
        if tm:
            if tm.group(1) in labels:
                rep.add("error", "integrity", "label-duplicate", f"Label `{tm.group(1)}` is defined twice.", ln)
            labels.setdefault(tm.group(1), ln)
        hm = re.match(r"^(#{1,6})\s+(.*)$", raw)
        if hm and not raw.startswith("#!"):
            lvl = len(hm.group(1))
            heading_slugs.add(slugify(hm.group(2)))
            if lvl > last_level + 1:
                rep.add("warning", "myst", "heading-skip",
                        f"Heading jumps from level {last_level} to {lvl}.", ln)
            last_level = lvl
        prose.append((raw, ln))
    flush_table()
    for c, n, d, ln in stack:
        rep.add("error", "myst", "fence-unclosed",
                f"The `{c * n}{'{' + d + '}' if d else ''}` opened here is never closed.", ln)

    # inline scanning (outside literal code blocks)
    for raw, ln in prose:
        no_code = strip_code(raw)
        for m in re.finditer(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)", no_code):
            files.append((m.group(1), ln))
        for m in re.finditer(r"\{(?:numref|ref|eq)\}`([^`]+)`", no_code):
            t = m.group(1)
            t = re.search(r"<([^>]+)>", t).group(1) if "<" in t else t
            refs.append((t.strip(), ln))
        for m in re.finditer(r"\[[^\]]*\]\(#([^)\s]+)\)", no_code):
            refs.append((m.group(1), ln))
        for m in HTML_RE.finditer(no_code):
            rep.add("warning", "myst", "raw-html",
                    f"Raw HTML `{m.group(0)[:40]}` is dropped by The Stacks. Use MyST syntax instead.", ln)
            break
    for t, ln in refs:
        if t not in labels and t not in heading_slugs:
            rep.add("error", "integrity", "ref-missing", f"Reference to `#{t}` but no such label exists.", ln)

    # files
    for f, ln in files:
        if is_url(f) or f.startswith("#"):
            continue
        rel = urllib.parse.unquote(f.split("#")[0].split("?")[0])
        if not (base / rel).exists():
            rep.add("error", "integrity", "file-missing", f"`{f}` does not exist (relative to the document).", ln)
        elif not exists_exact_case(base, rel):
            rep.add("error", "integrity", "file-case",
                    f"`{f}` exists only with different upper/lower case; the server is case sensitive.", ln)

    # math macros
    macros = fm.get("math") if isinstance(fm.get("math"), dict) else {}
    for mac in macros:
        used = [ln for raw, ln in prose if mac in raw]
        if used:
            rep.add("warning", "myst", "math-macro",
                    f"Macro `{mac}` is defined in `math` but macros are not yet applied on The Stacks "
                    f"(used on line{'s' if len(used) > 1 else ''} {', '.join(map(str, used[:8]))}).", used[0])

    if not body.strip():
        rep.add("error", "myst", "body-empty", "The document has no body. The Stacks requires one.")
    return prose


def check_citations(rep: Report, prose, base: Path, bib_names: list, offline: bool):
    st = "integrity"
    keys_used: dict[str, int] = {}
    dois: dict[str, tuple[int, str]] = {}          # doi -> (line, local title or "")
    for raw, ln in prose:
        for m in re.finditer(r"\{cite(?::\w+)?\}`([^`]+)`", raw):
            for part in re.split(r"[,;]", m.group(1)):
                p = part.strip()
                if not p:
                    continue
                if p.lower().startswith(("10.", "doi:", "https://doi.org/")):
                    dois.setdefault(norm_doi(p), (ln, ""))
                else:
                    keys_used.setdefault(p, ln)
        no_code = strip_code(raw)
        for m in re.finditer(r"\[([^\]]*@[^\]]*)\]", no_code):
            for k in re.findall(r"(?<![\w@/])@([A-Za-z0-9_][\w:.\-/]*[\w])", m.group(1)):
                keys_used.setdefault(k, ln)
        for k in re.findall(r"(?<![\w@/.\[;])@([A-Za-z_][\w:.\-]*[\w])", re.sub(r"\[[^\]]*\]", "", no_code)):
            keys_used.setdefault(k, ln)
        for m in re.finditer(r"\]\((?:https?://(?:dx\.)?doi\.org/)(10\.[^)\s]+)\)", no_code):
            dois.setdefault(norm_doi(m.group(1)), (ln, ""))
    # BibTeX
    entries: dict[str, dict] = {}
    for b in bib_names:
        b = str(b)
        if is_url(b):
            rep.add("error", st, "bib-url", f"Bibliography `{b}` is a URL; raven refuses these. Download it and name the local copy.")
            continue
        p = base / b
        if not p.exists():
            rep.add("error", st, "bib-missing", f"Bibliography `{b}` does not exist.")
            continue
        try:
            for e in parse_bib(p.read_text(encoding="utf-8")):
                if e["key"] in entries:
                    rep.add("warning", st, "bib-duplicate", f"BibTeX key `{e['key']}` is defined twice ({b}:{e['line']}).")
                entries[e["key"]] = {**e, "file": b}
        except Exception as e:
            rep.add("error", st, "bib-unparseable", f"Could not read `{b}`: {e}")
    for k, ln in keys_used.items():
        if k not in entries:
            if bib_names or not k.startswith(("10.",)):
                rep.add("error", st, "cite-undefined",
                        f"Citation `{k}` is not defined in any bibliography file" +
                        ("" if bib_names else " (no `bibliography` is set)") + ".", ln)
        else:
            e = entries[k]
            if e.get("doi"):
                dois.setdefault(norm_doi(e["doi"]), (ln, e.get("title", "")))
    uncited = [k for k in entries if k not in keys_used]
    if uncited:
        rep.add("info", st, "bib-uncited",
                f"{len(uncited)} BibTeX entr{'y is' if len(uncited) == 1 else 'ies are'} not cited and will not be "
                f"published: {', '.join(uncited[:10])}{'…' if len(uncited) > 10 else ''}.")
    if offline or not dois:
        if dois:
            rep.add("info", st, "doi-unchecked", f"{len(dois)} DOI(s) not checked (--offline).")
        return

    def look(item):
        d, (ln, title) = item
        return d, ln, title, *doi_lookup(d)
    with ThreadPoolExecutor(6) as ex:
        for d, ln, local_title, ok, reg_title in ex.map(look, dois.items()):
            if ok is False:
                rep.add("error", st, "doi-unresolved", f"DOI `{d}` does not resolve at doi.org.", ln)
            elif ok is None:
                rep.add("info", st, "doi-unchecked", f"Could not check DOI `{d}` (network error).", ln)
            elif local_title and reg_title and not titles_agree(local_title, reg_title):
                rep.add("warning", st, "doi-title-mismatch",
                        f"DOI `{d}` is registered as “{reg_title}”, but the BibTeX title is “{local_title}”. "
                        "Wrong DOI?", ln)


def run(path: Path, page: str | None, offline: bool) -> Report:
    doc, base, project, bibs = load(path, page)
    rep = Report(path=str(doc))
    text = doc.read_text(encoding="utf-8")
    fm_text, body, body_start = split_frontmatter(text)
    fm = {}
    if fm_text is None:
        rep.add("error", "frontmatter", "frontmatter-missing", "No YAML frontmatter (--- ... ---) at the top of the file.", 1)
    else:
        try:
            fm = yaml.safe_load(fm_text) or {}
            if not isinstance(fm, dict):
                raise yaml.YAMLError("frontmatter is not a mapping")
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            rep.add("error", "frontmatter", "yaml-invalid", f"The frontmatter is not valid YAML: {e}".split("\n")[0],
                    (mark.line + 2) if mark else 1)
            fm = {}
    check_frontmatter(rep, fm, fm_text or "", project, offline)
    prose = scan_body(rep, body, body_start, base, fm)
    fb = fm.get("bibliography") or []
    fb = [fb] if isinstance(fb, str) else list(fb)
    check_citations(rep, prose, base, list(dict.fromkeys([*bibs, *fb])), offline)
    order = {"error": 0, "warning": 1, "info": 2}
    rep.findings.sort(key=lambda f: (order[f.severity], f.line or 0))
    return rep


def print_text(rep: Report):
    print(f"raven-publish check · {rep.path} · rules as of {rep.rules_version}")
    counts = {s: sum(f.severity == s for f in rep.findings) for s in ("error", "warning", "info")}
    print(f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} note(s)\n")
    for f in rep.findings:
        where = f"line {f.line}" if f.line else ""
        print(f"[{f.severity.upper():7}] {f.stage:11} {f.code:22} {where:9} {f.message}")
        if f.fix:
            print(f"{'':52}fix: {json.dumps(f.fix, ensure_ascii=False)}")
    print("\nStill to do on the draft page after upload:")
    for t in rep.todo_on_draft_page:
        print(f"  - {t}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check a MyST document before raven pubs create/push.")
    ap.add_argument("path", help="a .md file, or a MyST project directory")
    ap.add_argument("--page", help="the page to check in a project with several pages")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--offline", action="store_true", help="skip DOI and ORCID lookups")
    a = ap.parse_args(argv)
    p = Path(a.path).expanduser()
    if not p.exists():
        print(f"usage: {p} does not exist", file=sys.stderr)
        return 2
    rep = run(p, a.page, a.offline)
    if a.json:
        print(json.dumps(asdict(rep), indent=2, ensure_ascii=False))
    else:
        print_text(rep)
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
