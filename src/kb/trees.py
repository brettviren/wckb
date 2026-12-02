"""Source trees: the files of a source item (a directory tree, a DataLad dataset, a git repository) on this
machine, for people to browse (kb web), with what kb and DataLad know of them.

- :func:`listing`: a directory's entries; for a DataLad dataset, which files are annexed and whether
  their content is here; for every file, the items whose renditions are it.
- :func:`file_info`: one file: its size, annex key, where its content is (``git annex whereis``), its
  last changes, the items using it.
- :func:`dataset`: a dataset's or repository's identity and state: its DataLad ID, branch and commit,
  remotes, subdatasets, tags, recent history.
- :func:`start_get`: ``datalad get`` of an annexed file whose content is not here, as a job
  (kb.jobs), so a person can ask for it from kb web and open it when it has come.
- :func:`localize`: a mirrored web page or style sheet with its links to its own site made to point into
  the tree, so it loads its styles and scripts where it is served (``wget -k`` does this to files; kb does
  it when serving, and the files stay as they were received).

Nothing here writes the store; only start_get fetches content, into the dataset's clone.
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .errors import KBError
from .items import Item, Store

#: A directory named for a web site, as kb lays out what it reads from the web (HOST or HOST_PORT).
SITE_DIR = re.compile(r"^(?:localhost|[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}|\d{1,3}(?:\.\d{1,3}){3})(?:_(\d+))?$",
                      re.I)
#: Files kb hides unless asked: version control's own.
HIDDEN = {".git", ".datalad", ".gitattributes", ".gitmodules", ".noannex"}


def source_root(kb: Store, rec: Item) -> Path | None:
    """Where the source REC is on this machine, if it is."""
    from .sources import TYPES
    if rec.kind != "source":
        raise KBError(f"{rec.id} is a {rec.kind}, not a source")
    t = TYPES.get(rec.data.get("source_type"))
    root = t.locate(kb, rec) if t else None
    return Path(root) if root else None


def is_dataset(rec: Item) -> bool:
    from .datasets import ANNEX_TYPES
    return rec.data.get("source_type") in ANNEX_TYPES


def within(root: Path, rel: str) -> Path:
    """ROOT/REL, refused when REL leaves ROOT (``..``, a link that points out of it)."""
    rel = (rel or "").strip("/")
    parts = PurePosixPath(rel).parts
    if any(p in ("..", "") for p in parts) or rel.startswith("/"):
        raise KBError(f"{rel}: not a path within the source")
    p = root / rel if rel else root
    real = root.resolve()
    if _annex_key(p) and p.parent.resolve().is_relative_to(real):
        return p                     # an annexed file: its content may be in an annex shared with other clones
    if not (p.resolve() == real or p.resolve().is_relative_to(real)):
        raise KBError(f"{rel}: leads out of the source")
    return p


def used_by(kb: Store, src: str) -> dict[str, list[str]]:
    """The current items whose renditions are files of the source SRC: path -> item IDs."""
    out: dict[str, list[str]] = {}
    for ident, path in kb.conn.execute(
            "SELECT DISTINCT r.id, json_extract(l.value, '$.path') FROM renditions r, json_each(r.locations) l "
            "WHERE json_extract(l.value, '$.source') = ?", (src,)):
        if path and kb.is_current(ident):
            out.setdefault(path, []).append(ident)
    return out


@dataclass
class Entry:
    name: str
    rel: str
    dir: bool
    size: int | None = None
    annexed: bool = False
    present: bool = True            # the content is here (an annexed file's may not be)
    key: str | None = None
    items: list[str] = field(default_factory=list)
    used: int = 0                   # a directory: files in it that items use
    getting: dict | None = None     # the latest datalad get of it (kb.jobs state), if any


def _annex_key(p: Path) -> str | None:
    if p.is_symlink():
        t = os.readlink(p)
        if "annex/objects/" in t:
            return t.rsplit("/", 1)[-1]
    return None


def _key_size(key: str) -> int | None:
    m = re.match(r"^[A-Z0-9]+-s(\d+)", key)
    return int(m[1]) if m else None


def listing(kb: Store, rec: Item, rel: str = "", hidden: bool = False) -> dict:
    """The directory REL of the source REC: its entries (directories first), each with what kb and DataLad
    know of it.  HIDDEN: also .git, .datalad and other names starting with a dot."""
    root = source_root(kb, rec)
    if root is None:
        raise KBError(f"the source {rec.id} is not on this machine (kb source clone {rec.id})")
    d = within(root, rel)
    if not d.is_dir():
        raise KBError(f"{rel}: not a directory of {rec.id}")
    uses = used_by(kb, rec.id)
    gets = latest_gets(kb, rec)
    rel = rel.strip("/")
    entries = []
    for e in sorted(os.scandir(d), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower())):
        if not hidden and (e.name.startswith(".") or e.name in HIDDEN):
            continue
        r = f"{rel}/{e.name}" if rel else e.name
        p = Path(e.path)
        if e.is_dir(follow_symlinks=False):
            entries.append(Entry(e.name, r, True, used=sum(1 for k in uses if k.startswith(r + "/"))))
            continue
        key = _annex_key(p)
        present = p.exists()
        size = p.stat().st_size if present else None
        if key:
            size = size if present else _key_size(key)
        entries.append(Entry(e.name, r, False, size, bool(key), present, key, uses.get(r, []),
                             getting=gets.get(r) if key and not present else None))
    parts = PurePosixPath(rel).parts
    crumbs = [(parts[i], "/".join(parts[:i + 1])) for i in range(len(parts))]
    site = site_of(rel)
    return {"root": str(root), "rel": rel, "crumbs": crumbs, "entries": entries,
            "annexed": sum(1 for e in entries if e.annexed), "absent": sum(1 for e in entries if e.annexed and not e.present),
            "getting": any(e.getting and e.getting["state"] == "running" for e in entries),
            "site": site[1] if site else None, "index": (d / "index.html").is_file()}


def _git(root: Path, *args: str) -> str | None:
    from .datasets import _git as git
    try:
        r = git(root, *args, check=False)
    except (OSError, KBError):
        return None
    return r.stdout if r.returncode == 0 else None


def file_info(kb: Store, rec: Item, rel: str) -> dict:
    """One file of the source REC: size, annex key, whether its content is here and where else it is,
    its last changes (git), and the items whose renditions are it."""
    root = source_root(kb, rec)
    if root is None:
        raise KBError(f"the source {rec.id} is not on this machine")
    p = within(root, rel)
    if not (p.is_file() or p.is_symlink()):
        raise KBError(f"{rel}: no such file in {rec.id}")
    key = _annex_key(p)
    out = {"rel": rel.strip("/"), "name": p.name, "annexed": bool(key), "key": key, "present": p.exists(),
           "size": p.stat().st_size if p.exists() else (_key_size(key) if key else None),
           "items": used_by(kb, rec.id).get(rel.strip("/"), []), "whereis": [], "log": []}
    if (root / ".git").exists():
        text = _git(root, "log", "-8", "--format=%h%x09%ad%x09%an%x09%s", "--date=short", "--", rel)
        out["log"] = [dict(zip(("commit", "date", "author", "subject"), line.split("\t", 3)))
                      for line in (text or "").splitlines() if line.count("\t") >= 3]
    if key:
        text = _git(root, "annex", "whereis", "--json", "--", rel)
        try:
            got = json.loads((text or "").splitlines()[0]) if text else {}
        except (ValueError, IndexError):
            got = {}
        out["whereis"] = [{"description": w.get("description") or w.get("uuid"), "here": w.get("here", False),
                           "urls": w.get("urls", [])} for w in got.get("whereis", [])]
    return out


def dataset(kb: Store, rec: Item) -> dict:
    """What a source's repository says of itself: DataLad ID, branch, commit, remotes, subdatasets, tags,
    recent history; with where the source item says it can be had."""
    d = rec.data
    out = {"type": d.get("source_type"), "source_id": d.get("source_id"), "urls": d.get("urls", []),
           "paths": d.get("paths", []), "here": None}
    root = source_root(kb, rec)
    if root is None:
        return out
    out["here"] = str(root)
    if not (root / ".git").exists():
        return out
    cfg = root / ".datalad" / "config"
    if cfg.is_file():
        out["datalad_id"] = (_git(root, "config", "-f", str(cfg), "datalad.dataset.id") or "").strip() or None
    out["branch"] = (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip() or None
    head = (_git(root, "log", "-1", "--format=%h%x09%ad%x09%s", "--date=short") or "").strip().split("\t")
    if len(head) == 3:
        out["head"] = dict(zip(("commit", "date", "subject"), head))
    out["remotes"] = []
    for line in (_git(root, "remote", "-v") or "").splitlines():
        name, _, rest = line.partition("\t")
        url = rest.rsplit(" ", 1)[0]
        if rest.endswith("(fetch)"):
            out["remotes"].append({"name": name, "url": url})
    subs = {}
    if (root / ".gitmodules").is_file():
        for line in (_git(root, "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.(path|url|datalad-id)$")
                     or "").splitlines():
            k, _, v = line.partition(" ")
            name, attr = k[len("submodule."):].rsplit(".", 1)
            subs.setdefault(name, {})[attr] = v
    out["subdatasets"] = [{"path": s.get("path", n), "url": s.get("url"), "id": s.get("datalad-id")}
                          for n, s in sorted(subs.items())]
    out["tags"] = (_git(root, "tag", "--sort=-creatordate") or "").split()[:12]
    out["log"] = [dict(zip(("commit", "date", "author", "subject"), line.split("\t", 3)))
                  for line in (_git(root, "log", "-10", "--format=%h%x09%ad%x09%an%x09%s", "--date=short") or "")
                  .splitlines() if line.count("\t") >= 3]
    out["annex"] = (root / ".git" / "annex").is_dir()
    return out


# -- datalad get: content that is not here, fetched as a job ---------------------------------------

def latest_gets(kb: Store, rec: Item) -> dict[str, dict]:
    """The latest datalad get job of each path of the source REC, by path (kb.jobs states)."""
    from .jobs import all_jobs
    out = {}
    for j in all_jobs(kb.root):
        if j.kind == "get" and j.source == rec.id and j.path:
            out[j.path] = j.state()                  # oldest first: the last one stays
    return out


#: DataLad's command line, run by this Python (``python -m datalad`` is not it: that is a deprecated shim).
_DATALAD = "import sys; from datalad.cli.main import main; sys.argv[0] = 'datalad'; main()"


def get_argv(root: Path, rel: str) -> list[str]:
    import sys
    return [sys.executable, "-c", _DATALAD, "get", "-d", str(root), "--", str(root / rel)]   # paths are by cwd


def start_get(kb: Store, rec: Item, rel: str):
    """Start ``datalad get`` of the annexed file REL of the dataset REC (a kb.jobs.Job), unless one is
    running for it already (that one is returned).  Refused for a file whose content is here, one not
    annexed, and a source that is not a DataLad dataset."""
    from . import datasets
    from .jobs import running, spawn
    if not is_dataset(rec):
        raise KBError(f"{rec.id} is a {rec.data.get('source_type')} source, not a DataLad dataset: nothing to get")
    why = datasets.available()
    if why:
        raise KBError(why)
    root = source_root(kb, rec)
    if root is None:
        raise KBError(f"the dataset {rec.id} is not on this machine (kb source clone {rec.id})")
    rel = rel.strip("/")
    p = within(root, rel)
    if not _annex_key(p):
        raise KBError(f"{rel}: not an annexed file of {rec.id}" if p.exists() or p.is_symlink()
                      else f"{rel}: no such file in {rec.id}")
    if p.exists():
        raise KBError(f"{rel}: its content is here already")
    busy = running(kb.root, "get", source=rec.id, path=rel)
    if busy:
        return busy[-1]
    return spawn(get_argv(root, rel), "get", context=kb.cfg.name, mode="get", store=str(kb.root),
                 source=rec.id, path=rel)


# -- mirrors: links to their own site made to point into the tree ------------------------------------

def site_of(rel: str) -> tuple[str, str] | None:
    """The site a path of a tree is in, when the tree is laid out as the web is (HOST/PATH, as kb's spider
    and the browser connector make it): the site's directory and its host[:port]; else None."""
    first = PurePosixPath(rel).parts[0] if rel and PurePosixPath(rel).parts else ""
    m = SITE_DIR.match(first)
    if not m:
        return None
    host = first[:m.start(1) - 1] if m.group(1) else first
    return first, host + (f":{m.group(1)}" if m.group(1) else "")


_ATTR = re.compile(r"""(\b(?:href|src|action|poster|data)\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_SRCSET = re.compile(r"""(\bsrcset\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_CSS_URL = re.compile(r"""(url\(\s*)(["']?)([^"')]+)(\2\s*\))""", re.I)
_CSS_IMPORT = re.compile(r"""(@import\s+)(["'])(.+?)(\2)""", re.I)


def localize(text: str, media_type: str, prefix: str, host: str) -> str:
    """TEXT (HTML or CSS of a site mirrored in a tree) with its links to the site itself (``/path``,
    ``//HOST/path``, ``http(s)://HOST/path``) pointing under PREFIX, where the site's directory is served.
    Relative links already work and are left alone, as are links elsewhere."""
    prefix = prefix.rstrip("/")
    own = re.compile(r"^(?:https?:)?//" + re.escape(host) + r"(?=/|$)", re.I)

    def fix(url: str) -> str:
        u = url.strip()
        if u.startswith("//") or "://" in u:
            m = own.match(u)
            return prefix + (u[m.end():] or "/") if m else url
        return prefix + u if u.startswith("/") else url

    def css(t: str) -> str:
        t = _CSS_URL.sub(lambda m: m[1] + m[2] + fix(m[3]) + m[4], t)
        return _CSS_IMPORT.sub(lambda m: m[1] + m[2] + fix(m[3]) + m[4], t)
    if media_type == "text/css":
        return css(text)
    text = _ATTR.sub(lambda m: m[1] + m[2] + fix(m[3]) + m[2], text)
    text = _SRCSET.sub(lambda m: m[1] + m[2] + ", ".join(
        " ".join([fix(c.split()[0])] + c.split()[1:]) for c in m[3].split(",") if c.split()) + m[2], text)
    text = re.sub(r"(<style\b[^>]*>)(.*?)(</style>)", lambda m: m[1] + css(m[2]) + m[3], text, flags=re.I | re.S)
    return re.sub(r"""(\bstyle\s*=\s*)(["'])(.*?)\2""", lambda m: m[1] + m[2] + css(m[3]) + m[2], text, flags=re.I | re.S)
