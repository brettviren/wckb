"""DocDB sites as sources: DataLad datasets filled by git-annex-remote-docdb, and their documents as items.

A ``docdb`` source is a DataLad dataset holding what kb was asked to take
from one DocDB site (https://github.com/ericvaandering/DocDB), made and kept
current with ``git docdb ingest`` (from git-annex-remote-docdb), run under
``datalad run``.  One dataset per site: each document is
``HOST/doc/N/document.json`` (every version seen), with its files in
``HOST/doc/N/vV/``, registered rather than downloaded (``datalad get``
downloads them through the dataset's ``docdb-<host>`` special remote, signed
in as the user; see git-annex-remote-docdb's ``git docdb check``).

**Selections.**  What the store takes from the site is a list of URLs of the
site's pages (a document, a topic and those below it, an event, an author, a
search ...), kept in the source item's ``selections`` with their options.
``kb source add URL`` adds one; ``kb source update`` asks each again.

**Documents become items.**  Each document a selection found is a
``document`` item: its title, authors and date; ``docdb`` (where it is in the
site's taxonomy: topics with their paths, events, type, keywords, groups;
which version it is); a ``docdb`` rendition, the metadata as text (indexed,
so ``kb search`` finds a document by its abstract, topics and keywords); and
one original rendition per file of the version, located in the dataset.
With ``-o text=yes`` the files are got and their text extracted (indexed
too).

**Versions.**  DocDB numbers versions, and changes a version's date when its
information is edited.  An item is for one (version, date): when the site
has a newer one, a new item supersedes the old (kb's rule for primary
items), keeping the tags, subjects and related items a person gave it.

A URL is taken for a DocDB URL when its path ends in one of DocDB's scripts
under a ``cgi-bin`` directory (``.../cgi-bin/sso/ShowDocument?docid=1``), or
with ``--type docdb``.
"""

import copy
import json
import logging
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .errors import KBError

log = logging.getLogger(__name__)

INSTALL = "uv tool install git+https://github.com/brettviren/git-annex-remote-docdb"

#: Options of ``git docdb ingest`` that ``kb source add -o KEY=VALUE`` passes on.
INGEST_OPTIONS = {
    "since": "a day (YYYY-MM-DD): only documents changed from then on",
    "until": "a day: only documents changed until then",
    "subtopics": "yes or no: for a topic, also the topics below it (default yes)",
    "versions": "latest or all: each document's latest version only (default), or every version",
    "files": "register (default: annexed, not downloaded), download (now), or none",
    "type": "only files of this kind (pdf; several separated by commas)",
    "limit": "at most this many documents per URL (the most recently changed)",
}
#: Options kb itself takes.
KB_OPTIONS = {"text": "yes or no: get each document's files and extract their text, so search finds it (default no)"}
OPTIONS = {**INGEST_OPTIONS, **KB_OPTIONS}

#: DocDB's scripts: what follows a site's URL in the URLs of its pages.
SCRIPTS = ("DocumentDatabase", "ShowDocument", "RetrieveFile", "ListBy", "Search", "ListTopics",
           "ListEventsBy", "DisplayMeeting", "ListAuthors", "ListTypes", "ShowCalendar", "ListAllMeetings")

#: Words in DocDB's document types, and kb's doctype for them (first match wins).
DOCTYPES = (("talk", "presentation"), ("slide", "presentation"), ("presentation", "presentation"),
            ("poster", "poster"), ("thes", "thesis"), ("minute", "minutes"), ("proposal", "proposal"),
            ("technical", "technote"), ("tech note", "technote"), ("note", "technote"),
            ("publication", "paper"), ("paper", "paper"), ("article", "paper"), ("preprint", "preprint"),
            ("manual", "manual"), ("specification", "manual"), ("guide", "manual"), ("report", "report"),
            ("review", "report"), ("book", "book"))


def need() -> None:
    if shutil.which("git-docdb") is None:
        raise KBError(f"DocDB sources need git-annex-remote-docdb (git docdb): {INSTALL}")


def is_url(target: str) -> bool:
    p = urlsplit(target)
    return p.scheme in ("http", "https") and bool(p.netloc)


def looks_like(target: str) -> bool:
    """Is TARGET the URL of a page of a DocDB site (a DocDB script under a cgi-bin directory)?"""
    if not is_url(target):
        return False
    path = urlsplit(target).path.rstrip("/")
    return "/cgi-bin/" in path + "/" and path.rsplit("/", 1)[-1] in SCRIPTS


def site(url: str) -> str:
    """The site's URL: the directory of its scripts (what comes before ShowDocument ...)."""
    p = urlsplit(url.strip())
    path = p.path.rstrip("/")
    if path.rsplit("/", 1)[-1] in SCRIPTS:
        path = path.rsplit("/", 1)[0]
    return f"{p.scheme}://{p.netloc}{path}"


def host(url: str) -> str:
    return urlsplit(url).hostname or "docdb"


def prefix(url: str) -> str:
    """Where git docdb puts the site's tree in the dataset: its host (and port)."""
    return urlsplit(url).netloc.replace(":", "_")


def sites(root: Path) -> list[str]:
    """The DocDB sites whose special remotes the repository at ROOT has (git-annex:remote.log)."""
    r = subprocess.run(["git", "-C", str(root), "cat-file", "-p", "git-annex:remote.log"],
                       capture_output=True, text=True)
    out = []
    for line in r.stdout.splitlines():
        fields = dict(f.split("=", 1) for f in line.split()[1:] if "=" in f)
        if fields.get("externaltype") == "docdb" and fields.get("url"):
            out.append(fields["url"].rstrip("/"))
    return out


def _yes(v: str) -> bool:
    return v.strip().lower() in ("yes", "true", "1", "on")


def check_options(options: dict[str, str]) -> None:
    for k, v in options.items():
        if k not in OPTIONS:
            raise KBError(f"-o {k}: not an option of DocDB sources (have: {', '.join(OPTIONS)})")
        if k in ("versions",) and v not in ("latest", "all"):
            raise KBError(f"-o versions: latest or all, not {v!r}")
        if k == "files" and v not in ("register", "download", "none"):
            raise KBError(f"-o files: register, download or none, not {v!r}")
        if k == "limit" and not v.isdigit():
            raise KBError(f"-o limit: a number, not {v!r}")


def ingest_args(urls: list[str], options: dict[str, str]) -> list[str]:
    args = ["git", "docdb", "ingest"]
    for k, v in options.items():
        if k in KB_OPTIONS:
            continue
        if k not in INGEST_OPTIONS:
            raise KBError(f"-o {k}: not an option of DocDB sources (have: {', '.join(OPTIONS)})")
        if k == "subtopics":
            args.append("--subtopics" if _yes(v) else "--no-subtopics")
        elif k == "type":
            args += [a for t in v.split(",") for a in ("--type", t.strip())]
        else:
            args += [f"--{k}", v]
    return args + list(urls)


def ingest(root: Path, urls: list[str], options: dict[str, str] | None = None) -> str:
    """Ingest URLS into the dataset at ROOT under ``datalad run`` (one commit); the commit message."""
    need()
    from . import datasets
    datasets.need()
    cmd = ingest_args(urls, options or {})
    import datalad.api as dl
    from datalad.distribution.dataset import Dataset
    message = "Ingest " + " ".join(urls)
    try:          # given a Dataset (not a path), datalad run runs the command at the dataset's top
        res = dl.run(cmd=shlex.join(cmd), dataset=Dataset(str(root)), message=message, result_renderer="disabled",
                     on_failure="ignore", return_type="list")
    except Exception as exc:          # DataLad's own error types
        raise KBError(f"git docdb ingest in {root}: {str(exc).splitlines()[0]}") from None
    bad = [r for r in res if r.get("status") in ("error", "impossible")]
    if bad:
        detail = bad[0].get("message") or bad[0].get("stderr") or bad[0]
        if isinstance(detail, tuple):
            detail = detail[0] % detail[1:] if len(detail) > 1 else detail[0]
        raise KBError(f"git docdb ingest in {root} failed: {str(detail).strip().splitlines()[-1]}")
    log.info("ingested %s into %s", " ".join(urls), root)
    return message


# -- selections ------------------------------------------------------------------------


def add_selections(kb, rec, urls: list[str], options: dict[str, str]):
    """The source item REC with URLS among its selections (with OPTIONS); saved if that changed it."""
    from .items import Item
    data = copy.deepcopy(rec.data)
    have = data.setdefault("selections", [])
    for url in urls:
        entry = {"url": url, **({"options": dict(options)} if options else {})}
        old = next((s for s in have if s["url"] == url), None)
        if old is None:
            have.append(entry)
        elif old != entry:
            old.clear()
            old.update(entry)
    if data == rec.data:
        return rec
    return kb.save(Item(data, kb), "source", {"selections": urls})


def update(kb, rec, root: Path) -> "Imported":
    """Ask each selection of the docdb source REC again (one datalad run per set of options), and import."""
    selections = rec.data.get("selections") or []
    if not selections:
        raise KBError(f"{rec.id} has no selections (kb source add URL adds one)")
    work = _origin_or(root)
    groups: dict[str, list[str]] = {}
    for s in selections:
        groups.setdefault(json.dumps(s.get("options") or {}, sort_keys=True), []).append(s["url"])
    for options, urls in groups.items():
        ingest(work, urls, json.loads(options))
    if work != root:
        import datalad.api as dl
        dl.update(dataset=str(root), how="merge", result_renderer="disabled", on_failure="ignore")
    out = Imported()
    for options, urls in groups.items():
        out.add(import_selections(kb, rec, root, urls, json.loads(options)))
    return out


def _origin_or(root: Path) -> Path:
    from .sharing import origin_of
    return origin_of(root) or root


# -- documents as items -----------------------------------------------------------------


@dataclass
class Imported:
    new: list[str] = field(default_factory=list)
    superseded: dict[str, str] = field(default_factory=dict)     # new id -> old id
    same: list[str] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)             # listed, but no record (refused by the site)
    text: list[str] = field(default_factory=list)                # renditions of extracted text
    failed: list[str] = field(default_factory=list)

    def add(self, other: "Imported") -> None:
        for k in self.__dataclass_fields__:
            v = getattr(self, k)
            v.update(getattr(other, k)) if isinstance(v, dict) else v.extend(getattr(other, k))

    def summary(self) -> str:
        parts = [f"{len(self.new)} new", f"{len(self.superseded)} newer versions", f"{len(self.same)} unchanged"]
        if self.missing:
            parts.append(f"{len(self.missing)} not had from the site")
        if self.text:
            parts.append(f"text of {len(self.text)} files")
        if self.failed:
            parts.append(f"{len(self.failed)} failed")
        return "documents: " + ", ".join(parts)


def handle(project: str | None, docid: int, version: int | None = None) -> str:
    name = f"{project or 'DocDB'}-doc-{int(docid)}"
    return f"{name}-v{int(version)}" if version is not None else name


def doctype(name: str | None) -> str:
    low = (name or "").lower()
    return next((kind for word, kind in DOCTYPES if word in low), "other")


def docids(root: Path, base: str, urls: list[str]) -> list[int]:
    """The documents the selections URLS found when last asked (the dataset's selections.json)."""
    recorded = _read_json(root / prefix(base) / "selections.json") or {}
    found: set[int] = set()
    for url in urls:
        sel = (recorded.get("selections") or {}).get(url)
        if sel is None:
            raise KBError(f"{url}: not in {prefix(base)}/selections.json of {root} (was it ingested?)")
        found.update(sel.get("docids") or ())
    return sorted(found)


def import_selections(kb, src, root: Path, urls: list[str], options: dict[str, str] | None = None) -> Imported:
    """Make (or supersede) the document items of what the selections URLS of the source SRC found."""
    base = src.data.get("service") or sites(root)[0]
    return import_documents(kb, src, root, base, docids(root, base, urls),
                            text=_yes((options or {}).get("text", "no")))


def import_documents(kb, src, root: Path, base: str, numbers: list[int], text: bool = False) -> Imported:
    out = Imported()
    taxonomy = _read_json(root / prefix(base) / "taxonomy.json") or {}
    topics = taxonomy.get("topics") or {}
    current = _current_by_handle(kb)
    for number in numbers:
        record = _read_json(root / prefix(base) / "doc" / str(number) / "document.json")
        if record is None:
            out.missing.append(number)
            continue
        rev = record["versions"][str(record["latest"])]
        name = handle(record.get("project"), number)
        old = current.get(name)
        if old is not None and (old.data.get("docdb") or {}).get("version") == rev["version"] \
                and old.data["docdb"].get("modified") == rev.get("modified", ""):
            out.same.append(old.id)
            if text and needs_text(kb, old):          # taken before without text=yes
                made, failed = extract_text(kb, old.id)
                out.text += made
                out.failed += failed
            continue
        fields = item_fields(kb, src, root, base, record, rev, topics, current)
        rec = _write(kb, fields, old)
        current[name] = rec
        if old is None:
            out.new.append(rec.id)
        else:
            out.superseded[rec.id] = old.id
        if text:
            made, failed = extract_text(kb, rec.id)
            out.text += made
            out.failed += failed
    return out


def extract_text(kb, ident: str) -> tuple[list[str], list[str]]:
    """Get the files of item IDENT and make them searchable: text extracted from those that need it (PDF,
    slides ...), and text files indexed as they are.  (What was made, what failed.)"""
    from .transforms import extract_missing
    made, failed = extract_missing(kb, kb.get(ident))
    kb.reindex_item(ident, fetch=True)
    return [f"{ident}#{m['name']}" for m in made], failed


def needs_text(kb, rec) -> bool:
    """Whether item REC has files whose text isn't searchable yet: one to extract text from, or a text
    file not on this machine."""
    from . import locations
    from .content import MARKUP, is_text
    from .transforms import unextracted
    if unextracted(kb, rec):
        return True
    for r in rec.renditions:
        if r["role"] != "original" or not is_text(r["media_type"]) or r["media_type"] in MARKUP:
            continue
        try:
            if locations.resolve(kb, rec, r, fetch=False) is None:
                return True
        except KBError:
            return True
    return False


def _current_by_handle(kb) -> dict:
    out = {}
    for rec in kb.items.values():
        name = (rec.data.get("identifiers") or {}).get("docdb")
        if rec.kind == "document" and name and kb.is_current(rec.id):
            out[name] = rec
    return out


#: Fields a person may have given an item, kept when a newer version supersedes it.
KEPT = ("subject", "tags", "related", "status")


def _write(kb, fields: dict, old):
    from . import authoring
    if old is None:
        return authoring.new(kb, "document", fields)
    for k in KEPT:
        if old.data.get(k) and k not in fields:
            fields[k] = copy.deepcopy(old.data[k])
    fields["supersedes"] = [old.id]
    return authoring.new(kb, "document", fields)


def item_fields(kb, src, root: Path, base: str, record: dict, rev: dict, topics: dict, current: dict) -> dict:
    """The fields of the item for version REV of the document RECORD (from the source SRC at ROOT)."""
    from . import content
    project, number = record.get("project"), record["docid"]
    authors = [a.get("fullname") or "" for a in rev.get("authors") or ()]
    authors = [a for a in authors if a]
    title = (rev.get("title") or "").strip() or handle(project, number, rev["version"])
    groups = [g.get("name", "") for g in rev.get("viewgroups") or ()]
    meta: dict = {"site": base, "docid": number, "version": rev["version"], "modified": rev.get("modified", "")}
    if project:
        meta["project"] = project
    if rev.get("doctype"):
        meta["doctype"] = {"id": rev["doctype"]["id"], "name": rev["doctype"].get("name", "")}
    if rev.get("topics"):
        meta["topics"] = [{"id": t["id"], "name": t.get("name", ""),
                           "path": [p["name"] for p in _topic_path(topics, t)]} for t in rev["topics"]]
    if rev.get("events"):
        meta["events"] = [{k2: e[k1] for k1, k2 in (("id", "id"), ("name", "name"), ("eventgroupid", "group"),
                                                    ("start", "start"), ("end", "end"), ("location", "location"),
                                                    ("href", "url"))
                           if e.get(k1) not in (None, "")} for e in rev["events"]]
        if not meta["events"][0].get("name") and rev["events"][0].get("fullname"):
            meta["events"][0]["name"] = rev["events"][0]["fullname"]
    if rev.get("authors"):
        meta["authors"] = [{"id": a["id"], "name": a.get("fullname", "")} for a in rev["authors"]]
    if rev.get("submitter"):
        meta["submitter"] = {"id": rev["submitter"]["id"], "name": rev["submitter"].get("fullname", "")}
    if rev.get("keywords"):
        meta["keywords"] = list(rev["keywords"])
    if groups:
        meta["groups"] = groups
    xrefs = [{k: x[k2] for k, k2 in (("docid", "docid"), ("version", "version"), ("project", "shortproject"))
              if x.get(k2) not in (None, "")} for x in rev.get("xrefto") or ()]
    if xrefs:
        meta["xrefs"] = xrefs
    refs = [{k2: r[k1] for k1, k2 in (("citation", "citation"), ("journal", "journal"), ("volume", "volume"),
                                      ("page", "page"), ("href", "url")) if r.get(k1)}
            for r in rev.get("references") or ()]
    if refs:
        meta["references"] = refs
    if rev.get("note"):
        meta["note"] = rev["note"]
    if rev.get("publicationinfo"):
        meta["publication"] = rev["publicationinfo"]

    renditions, files = [], []
    used: set[str] = set()
    tree_files = _tree_files(root, prefix(base), number, rev["version"])
    ordered = sorted(rev.get("files") or (), key=lambda f: not f.get("main"))
    for f in ordered:
        entry = {"name": f["name"]}
        if f.get("description"):
            entry["description"] = f["description"]
        if f.get("main"):
            entry["main"] = True
        rel = str(PurePosixPath(prefix(base)) / "doc" / str(number) / f"v{rev['version']}" / _file_name(f["name"]))
        tf = tree_files.get(rel)
        if tf is not None:
            rname = "original" if f is ordered[0] and len(ordered) == 1 else _rendition_name(f["name"], used)
            used.add(rname)
            loc = {"type": "datalad", "source": src.id, "path": rel}
            if tf.key:
                loc["key"] = tf.key
            renditions.append({"name": rname, "role": "original", "media_type": content.media_type(f["name"]),
                               "locations": [loc]})
            entry["rendition"] = rname
        files.append(entry)
    if files:
        meta["files"] = files
    text = metadata_text(base, record, rev, meta)
    locs, sha, size = content.place_bytes(kb, text.encode(), "docdb.md")
    renditions.insert(0, {"name": "docdb", "role": "metadata", "media_type": "text/markdown",
                          "sha256": sha, "size": size, "locations": locs})

    first = (record.get("history") or [{}])[0].get("modified", "")[:10]
    day = (rev.get("modified") or "")[:10]
    fields: dict = {
        "title": title[:200],
        "summary": summary_of(rev, meta, authors, project, number),
        "creators": authors or [handle(project, number)],
        "doctype": doctype((rev.get("doctype") or {}).get("name")),
        "version": str(rev["version"]),
        "identifiers": {"docdb": handle(project, number),
                        "url": f"{base}/ShowDocument?docid={number}&version={rev['version']}"},
        "access": "public" if any(g.lower() == "public" for g in groups) else "collaboration",
        "docdb": meta,
        "renditions": renditions,
    }
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        fields["date"] = day
        dates = {"modified": day}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", first) and first != day:
            dates["created"] = first
        fields["dates"] = dates
    if rev.get("events"):
        e = rev["events"][0]
        event = {"title": e.get("fullname") or e.get("name") or f"event {e['id']}"}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", (e.get("start") or "")[:10]):
            event["date"] = e["start"][:10]
        if e.get("href"):
            event["url"] = e["href"]
        fields["event"] = event
    if refs and refs[0].get("journal"):
        fields["venue"] = refs[0]["journal"]
    cites = []
    for x in xrefs:
        if x.get("project", project) != project:
            continue
        hit = current.get(handle(project, x["docid"]))
        if hit is not None and hit.id not in [c["ref"] for c in cites]:
            cites.append({"rel": "cites", "ref": hit.id})
    if cites:
        fields["links"] = cites
    return fields


def summary_of(rev: dict, meta: dict, authors: list[str], project: str | None, number: int) -> str:
    """One to three sentences: the abstract's first, else what and whose it is, and where it is filed."""
    abstract = " ".join((rev.get("abstract") or "").split())
    if abstract:
        sentences = re.split(r"(?<=[.!?])\s+", abstract)
        out = ""
        for s in sentences[:3]:
            if len(out) + len(s) + 1 > 380:
                break
            out = f"{out} {s}".strip()
        return (out or abstract[:379] + "…")[:400]
    kind = (meta.get("doctype") or {}).get("name") or "Document"
    who = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "") if authors else "unknown authors"
    where = "; ".join(" › ".join(t["path"] or [t["name"]]) for t in meta.get("topics") or ())
    text = f"{kind} {handle(project, number, rev['version'])} in DocDB by {who}."
    if where:
        text += f" Filed under {where}."
    if meta.get("events"):
        text += f" For {meta['events'][0].get('name') or 'an event'}."
    return text[:400]


def metadata_text(base: str, record: dict, rev: dict, meta: dict) -> str:
    """The document's DocDB information as Markdown, for people and for the search index."""
    project, number = record.get("project"), record["docid"]
    lines = [f"# {rev.get('title') or handle(project, number)}", "",
             f"{handle(project, number, rev['version'])} · {(rev.get('modified') or '')[:10]}"
             + (f" · {meta['doctype']['name']}" if meta.get("doctype") else ""),
             f"<{base}/ShowDocument?docid={number}&version={rev['version']}>", ""]
    if meta.get("authors"):
        lines.append("Authors: " + ", ".join(a["name"] for a in meta["authors"]))
    for t in meta.get("topics") or ():
        lines.append("Topic: " + " › ".join(t["path"] or [t["name"]]))
    for e in meta.get("events") or ():
        lines.append("Event: " + " · ".join(str(e[k]) for k in ("name", "start", "location") if e.get(k)))
    if meta.get("keywords"):
        lines.append("Keywords: " + ", ".join(meta["keywords"]))
    if meta.get("groups"):
        lines.append("Viewable by: " + ", ".join(meta["groups"]))
    if rev.get("abstract"):
        lines += ["", "## Abstract", "", rev["abstract"].strip()]
    if meta.get("note"):
        lines += ["", "## Note", "", meta["note"].strip()]
    if meta.get("files"):
        lines += ["", "## Files", ""]
        lines += [f"- {f['name']}" + (" (main)" if f.get("main") else "")
                  + (f": {f['description']}" if f.get("description") else "") for f in meta["files"]]
    if meta.get("references") or meta.get("publication"):
        lines += ["", "## Published", ""]
        lines += [f"- {r.get('citation') or r.get('journal', '')}" + (f" <{r['url']}>" if r.get("url") else "")
                  for r in meta.get("references") or ()]
        if meta.get("publication"):
            lines.append(meta["publication"])
    if meta.get("xrefs"):
        lines += ["", "Refers to: " + ", ".join(handle(x.get("project", project), x["docid"], x.get("version"))
                                                 for x in meta["xrefs"])]
    versions = record.get("history") or []
    if len(versions) > 1:
        lines += ["", "Versions: " + ", ".join(f"v{h['version']} ({(h.get('modified') or '')[:10]})"
                                                for h in versions)]
    return "\n".join(lines).rstrip() + "\n"


def _topic_path(topics: dict, t: dict) -> list[dict]:
    path, seen, current = [], set(), topics.get(str(t["id"])) or t
    while current is not None and current.get("id") not in seen:
        seen.add(current.get("id"))
        path.insert(0, {"id": current.get("id"), "name": current.get("name", "")})
        parent = current.get("parentid")
        current = topics.get(str(parent)) if parent is not None else None
    return path


def _file_name(name: str) -> str:
    return name.strip().replace("/", "_").replace("\0", "_")


def _rendition_name(filename: str, used: set[str]) -> str:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", Path(filename).stem).strip("-.") or "file"
    name = stem
    while name in used or name in ("docdb", "original", "text"):
        name += "_"
    return name


def _tree_files(root: Path, pre: str, number: int, version: int) -> dict:
    """The committed files of one version of a document, by path (with their annex keys)."""
    from . import datasets
    path = f"{pre}/doc/{number}/v{version}"
    try:
        return {f.path: f for f in datasets.ls(root, "HEAD", path)}
    except KBError:
        return {}


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
