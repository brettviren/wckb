"""The browser connector: kb's side of the wckb-connector add-on.

The add-on talks to kb by Firefox's *native messaging*: Firefox starts the
*native host* (``kb browser host``, through the script ``kb browser install``
writes) and exchanges JSON messages with it on its stdin and stdout, each
preceded by its length.  Only the add-on named in the host's manifest may
start it; no port is opened and no daemon runs.

The native host answers itself, or relays to a kb elsewhere along a *route*
(``browser.toml`` in the user's config directory, written by
``kb browser install``):

- ``local``: the store is on this computer; the host answers in-process;
- ``ssh://[USER@]HOST[:PORT]``: the host runs ``ssh HOST kb browser serve
  --stdio`` and relays (the SSH login must not ask for anything: keys, an
  agent);
- ``unix:PATH``: a Unix socket, usually forwarded by ``ssh -L`` from one where
  ``kb browser serve`` listens on the remote host; the socket's file
  permissions keep other users out;
- ``tcp://HOST:PORT``: a TCP port (forwarded by ``ssh -L``); the server wants
  a token first, whose secret spec is ``token``.

Between the host and a remote kb, messages are JSON lines.  Requests are
``{"id": N, "op": OP, ...}`` (OP: hello, contexts, info, lookup, add, jobs,
similar); replies ``{"id": N, "ok": true, "result": ...}`` or
``{"id": N, "ok": false, "error": "one line"}``; and the server may send
*events* (``{"event": "job", "job": {...}}``) when an add it started ends.

Every request names its store context, so the host keeps no state about
which store or source is in use: the add-on could switch between several.
A context is resolved as if from ``/`` (``context.NAME.location`` in the
user's config, else ``$XDG_DATA_HOME/kb/contexts/NAME``), never from a
working directory.

Adds run as *jobs*: ``kb add`` in a process of its own, detached, with its
output in files under the user cache, so a spider of many pages survives
the add-on's background page (and the host) being stopped.
"""

import json
import logging
import os
import secrets as pysecrets
import shlex
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import KBError

log = logging.getLogger(__name__)

PROTOCOL = 1
#: The native messaging host's name (Firefox: letters, digits, _ and . only).
HOST_NAME = "wckb_connector"
#: The add-on's ID (browser_specific_settings.gecko.id in its manifest).
ADDON_ID = "wckb-connector@wckb"
#: What made the items the connector adds (kb add --via).
VIA = "wckb-connector"
ROUTE_KINDS = ("local", "ssh", "unix", "tcp")
#: The add actions the add-on offers.
MODES = ("plain", "spider", "mirror", "spider+mirror")
#: Environment variables the host and its jobs drop: the request names the store, not the shell.
DROPPED_ENV = ("KB_ROOT", "KB_CONTEXT", "KB_COAUTHOR")
#: A job without a result after this long is taken as lost.
JOB_LIMIT = 24 * 3600
#: Jobs kept (their files) this long.
JOB_KEEP = 7 * 24 * 3600
#: Firefox takes at most 1 MB per message from a native host.
MAX_NATIVE = 1024 * 1024


# -- settings --------------------------------------------------------------------

def settings_path() -> Path:
    """``browser.toml`` beside the user's config.toml: the route, written by kb browser install."""
    from .config import user_config_path
    return user_config_path().parent / "browser.toml"


def read_settings() -> dict:
    p = settings_path()
    if not p.is_file():
        return {"route": "local"}
    import tomllib
    try:
        return {"route": "local"} | tomllib.loads(p.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise KBError(f"{p}: {exc}") from None


def write_settings(values: dict) -> Path:
    import tomli_w
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = ("# The browser connector's route to kb.  kb browser install writes this file;\n"
            "# kb browser status shows it and tests it.  See kb browser install --help.\n")
    p.write_text(text + tomli_w.dumps({k: v for k, v in values.items() if v not in (None, [], "")}))
    return p


@dataclass
class Route:
    """Where the native host finds kb: KIND is local, ssh, unix or tcp; WHERE the destination."""
    kind: str
    where: str = ""
    port: int | None = None

    def __str__(self) -> str:
        if self.kind == "local":
            return "local"
        if self.kind == "unix":
            return f"unix:{self.where}"
        return f"{self.kind}://{self.where}" + (f":{self.port}" if self.port else "")


def parse_route(text: str) -> Route:
    """local, ssh://[USER@]HOST[:PORT], unix:PATH or tcp://HOST:PORT."""
    text = (text or "local").strip()
    if text == "local":
        return Route("local")
    if text.startswith("unix:"):
        path = text[5:]
        if not path:
            raise KBError("route unix:PATH needs the socket's path")
        return Route("unix", str(Path(os.path.expandvars(path)).expanduser()))
    p = urlsplit(text)
    if p.scheme in ("ssh", "tcp") and p.hostname:
        try:
            port = p.port
        except ValueError:
            raise KBError(f"route {text}: the port is not a number") from None
        where = (f"{p.username}@" if p.username else "") + p.hostname
        if p.scheme == "tcp" and not port:
            raise KBError(f"route {text}: give the port (tcp://HOST:PORT)")
        return Route(p.scheme, where, port)
    raise KBError(f"route {text!r}: one of local, ssh://[USER@]HOST[:PORT], unix:PATH, tcp://HOST:PORT")


def default_socket() -> Path:
    """Where kb browser serve listens by default: ``$XDG_RUNTIME_DIR/kb/browser.sock``."""
    run = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(run) if run and Path(run).is_dir() else Path("/tmp") / f"kb-{os.getuid()}"
    return base / "kb" / "browser.sock"


def default_token_file() -> Path:
    from .config import user_config_path
    return user_config_path().parent / "browser-token"


# -- framing ---------------------------------------------------------------------

def read_native(stream) -> dict | None:
    """One message from Firefox: a 32-bit length in native byte order, then UTF-8 JSON; None at the end."""
    head = stream.read(4)
    if len(head) < 4:
        return None
    (n,) = struct.unpack("=I", head)
    body = stream.read(n)
    if len(body) < n:
        return None
    return json.loads(body.decode("utf-8"))


def write_native(stream, obj: dict) -> None:
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_NATIVE:
        body = json.dumps({k: obj[k] for k in ("id", "event") if k in obj}
                          | {"ok": False, "error": f"the reply is too large for the browser ({len(body)} bytes)"}
                          ).encode("utf-8")
    stream.write(struct.pack("=I", len(body)) + body)
    stream.flush()


def read_line(stream) -> dict | None:
    """One JSON line (the protocol between the native host and a remote kb); None at the end."""
    while True:
        line = stream.readline()
        if not line:
            return None
        if line.strip():
            return json.loads(line)


def write_line(stream, obj: dict) -> None:
    stream.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
    stream.flush()


# -- stores, sources and URLs --------------------------------------------------------

def context_store(name: str | None):
    """The store context NAME, resolved without regard to any working directory, whose store exists."""
    from . import config
    if not name:
        raise KBError("no store context given: set one in the add-on's options")
    if name in config.SPECIAL_CONTEXTS:
        raise KBError(f"the store context {name} is made from a directory, which the browser has not got: "
                      f"give a context's name (context.NAME.location in {config.user_config_path()})")
    ctx = config.resolve_context(Path("/"), name=name, named_by="the add-on")
    if not ctx.exists:
        raise KBError(f"no store for the context {name}: {ctx.location} holds none ({ctx.located_by}); "
                      f"set context.{name}.location in {config.user_config_path()}, or make the store there "
                      f"with kb --context {name} init PATH")
    return ctx


def contexts() -> list[dict]:
    """The named store contexts this user has: config's context.NAME.location, and stores under the data home."""
    from . import config
    from .db import DB_NAME
    raw = config.cascade(Path("/"))
    out = {}
    for name, entry in (raw.get("context") or {}).items():
        if isinstance(entry, dict) and entry.get("location"):
            out[name] = {"name": name, "location": entry["location"],
                         "exists": (Path(entry["location"]) / DB_NAME).exists()}
    base = config.data_home() / "contexts"
    for d in sorted(base.iterdir()) if base.is_dir() else ():
        if d.name not in out and (d / DB_NAME).exists():
            out[d.name] = {"name": d.name, "location": str(d), "exists": True}
    return sorted(out.values(), key=lambda c: c["name"])


def source_root(kb, source: str) -> Path:
    """Where SOURCE is on this machine: a source item (src-...) of the store, or a directory."""
    if source.startswith("src-"):
        from . import sources
        rec = kb.get(source)
        t = sources.TYPES.get(rec.data.get("source_type"))
        here = t.locate(kb, rec) if t else None
        if here is None:
            raise KBError(f"the source {source} ({rec.data.get('title')}) is not on this machine: "
                          f"kb source clone {source}, or kb source link {source} PATH")
        return Path(here)
    path = Path(os.path.expandvars(source)).expanduser()
    if not path.is_absolute():
        raise KBError(f"the source {source!r}: give a source item's ID (src-...) or an absolute path")
    if not path.is_dir():
        raise KBError(f"the source {source}: no such directory")
    return path


def target_for(root: Path, url: str, whole: bool) -> str:
    """Where in a source (at ROOT) what is read from URL goes, laid out as the web is: HOST/PATH.  WHOLE
    (a spider or mirror): the directory of the scope; else the page's directory (a directory URL: its
    index.html), the file named by kb."""
    from .spider import Scope
    p = urlsplit(url)
    host = (p.hostname or "host") + (f"_{p.port}" if p.port else "")
    if whole:
        path = urlsplit(Scope.of(url).root).path
    elif p.path.endswith("/") or not p.path:
        path = (p.path or "/") + "index.html"
        return str(root / host / path.lstrip("/"))
    else:
        path = p.path.rsplit("/", 1)[0] + "/"
    return str(root / host / path.lstrip("/")) + os.sep


def _variants(url: str) -> list[str]:
    from .spider import normalize
    base = url.split("#", 1)[0]
    n = normalize(base)
    out = {base, n}
    for u in (base, n):
        out.add(u[:-1] if u.endswith("/") and urlsplit(u).path != "/" else u + "/")
    return sorted(out)


def lookup(kb, url: str) -> dict:
    """What the store holds for URL: ``added`` (current items with the URL as an identifier or a rendition's
    location, or with an identifier the URL names: an arXiv abstract page's paper, a DOI), ``covered``
    (within the scope of a web document read page by page), or ``none``."""
    from .metadata import url_identifiers
    from .spider import normalize
    urls = _variants(url)
    marks = ",".join("?" * len(urls))
    named = url_identifiers(url.split("#", 1)[0])
    by_ids = "".join(" UNION SELECT id FROM identifiers WHERE scheme = ? AND value = ?" for _ in named)
    current = ("NOT EXISTS (SELECT 1 FROM refs s WHERE s.dst = x.id AND s.rel IN ('supersedes', 'retracts'))")
    q = (f"SELECT DISTINCT x.id FROM ("
         f" SELECT id FROM identifiers WHERE scheme = 'url' AND value IN ({marks})"
         f" UNION SELECT r.id FROM renditions r, json_each(r.locations) l"
         f"  WHERE json_extract(l.value, '$.type') = 'url' AND json_extract(l.value, '$.url') IN ({marks})"
         f"{by_ids}) x WHERE {current}")
    ids = [r[0] for r in kb.conn.execute(q, urls + urls + [v for kv in named.items() for v in kv])]
    covered = [r[0] for r in kb.conn.execute(
        "SELECT DISTINCT i.id FROM identifiers i JOIN renditions r ON r.id = i.id AND r.name = 'pages' "
        f"JOIN (SELECT ? AS u) WHERE i.scheme = 'url' AND substr(u, 1, length(i.value)) = i.value "
        f"AND {current.replace('x.id', 'i.id')}", (normalize(url.split("#", 1)[0]),))]
    covered = [i for i in covered if i not in ids]

    def brief(ident):
        r = kb.conn.execute("SELECT json_extract(json, '$.title'), json_extract(json, '$.kind') FROM items "
                            "WHERE id = ?", (ident,)).fetchone()
        return {"id": ident, "title": r[0], "kind": r[1]} if r else {"id": ident}
    state = "added" if ids else "covered" if covered else "none"
    return {"state": state, "items": [brief(i) for i in ids], "within": [brief(i) for i in covered]}


# -- jobs --------------------------------------------------------------------------

def jobs_dir() -> Path:
    from .config import cache_home
    return cache_home() / "browser" / "jobs"


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}


@dataclass
class Job:
    """A kb add run for the add-on, in a process of its own; its files are under jobs_dir()."""
    id: str
    url: str
    context: str
    mode: str
    argv: list[str]
    started: float
    pid: int | None = None
    target: str | None = None

    @property
    def base(self) -> Path:
        return jobs_dir() / self.id

    def save(self) -> None:
        data = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        self.base.with_suffix(".json").write_text(json.dumps(data, indent=1) + "\n")

    @classmethod
    def load(cls, path: Path) -> "Job | None":
        try:
            return cls(**json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return None

    def _alive(self) -> bool:
        if not self.pid:
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def state(self) -> dict:
        """The job as the add-on sees it: state running, done or failed, with the item or the error."""
        out = {"id": self.id, "url": self.url, "context": self.context, "mode": self.mode,
               "started": self.started, "target": self.target}
        rc = self.base.with_suffix(".rc")
        if not rc.exists():
            if self._alive() and time.time() - self.started < JOB_LIMIT:
                return out | {"state": "running"}
            return out | {"state": "failed", "error": "the add stopped without a result"}
        code = rc.read_text().strip()
        if code == "0":
            try:
                item = json.loads(self.base.with_suffix(".out").read_text())
                return out | {"state": "done", "item": item.get("id"), "title": item.get("title")}
            except (OSError, ValueError):
                return out | {"state": "done"}
        err = self.base.with_suffix(".err")
        lines = [x.strip() for x in (err.read_text(errors="replace").splitlines() if err.exists() else [])]
        lines = [x for x in lines if x and not x.startswith("Usage:")]
        why = lines[-1] if lines else f"kb add ended with status {code}"
        return out | {"state": "failed", "error": why.removeprefix("Error: ")}


def all_jobs() -> list[Job]:
    d = jobs_dir()
    jobs = [j for j in (Job.load(p) for p in d.glob("*.json")) if j] if d.is_dir() else []
    return sorted(jobs, key=lambda j: j.started)


def _prune() -> None:
    d = jobs_dir()
    for p in d.iterdir() if d.is_dir() else ():
        try:
            if time.time() - p.stat().st_mtime > JOB_KEEP:
                p.unlink()
        except OSError:
            pass


#: Runs the command, keeping its output and then its exit status (the status last: it marks the end).
_RUNNER = 'out=$1 err=$2 rc=$3; shift 3; "$@" >"$out" 2>"$err"; echo $? >"$rc.tmp"; mv "$rc.tmp" "$rc"'


def add_argv(ctx_name: str, url: str, mode: str, target: str | None, doctype: str, creators: list[str],
             max_pages: int) -> list[str]:
    """The kb add command line of an add from the browser.  DOCTYPE and CREATORS are defaults: what the
    page says of itself (its author meta tag) comes first."""
    argv = [sys.executable, "-m", "kb", "--context", ctx_name, "add", url, "--json", "--via", VIA,
            "--default", f"doctype={doctype}", "--default", "creators=" + json.dumps(creators)]
    if mode != "plain":
        argv += ["--spider", "--max-pages", str(max_pages if "spider" in mode else 1)]
        if "mirror" in mode:
            argv.append("--mirror")
    if target:
        argv += ["--target", target]
    return argv


#: The doctype of what is added from the browser, unless the add-on says: a page, or a web document.
DOCTYPES = {"plain": "other", "whole": "manual"}


def start_add(msg: dict) -> Job:
    """Start kb add for the request MSG (url, context, mode or spider/mirror, source, doctype, creators)."""
    from .items import Store
    url = (msg.get("url") or "").strip()
    if urlsplit(url).scheme not in ("http", "https"):
        raise KBError(f"only web pages (http, https) can be added: {url or 'no URL given'}")
    mode = msg.get("mode") or ("spider+mirror" if msg.get("spider") and msg.get("mirror") else
                               "spider" if msg.get("spider") else "mirror" if msg.get("mirror") else "plain")
    if mode not in MODES:
        raise KBError(f"mode {mode!r}: one of {', '.join(MODES)}")
    ctx = context_store(msg.get("context"))
    running = [j for j in all_jobs() if j.url == url and j.context == ctx.name
               and j.state()["state"] == "running"]
    if running:
        raise KBError(f"{url} is being added already (since {time.strftime('%H:%M', time.localtime(running[0].started))})")
    target = None
    kb = Store.open(ctx.location, readonly=True)
    try:
        found = lookup(kb, url)
        if found["state"] == "added" and not msg.get("again"):
            raise KBError(f"{url} is in {kb.cfg.name} already as {', '.join(i['id'] for i in found['items'])}")
        if msg.get("source"):
            target = target_for(source_root(kb, msg["source"]), url, whole=mode != "plain")
        elif "mirror" in mode:
            raise KBError("a mirror needs a source to keep the files in: set one in the add-on's options")
    finally:
        kb.close()
    creators = [c.strip() for c in (msg.get("creators") or []) if c and c.strip()]
    creators = creators or [urlsplit(url).hostname or "unknown"]      # the site, when the page names no author
    doctype = msg.get("doctype") or DOCTYPES["plain" if mode == "plain" else "whole"]
    argv = add_argv(ctx.name, url, mode, target, doctype, creators, int(msg.get("max_pages") or 200))
    d = jobs_dir()
    d.mkdir(parents=True, exist_ok=True)
    _prune()
    job = Job(time.strftime("%Y%m%d-%H%M%S-") + pysecrets.token_hex(3), url, ctx.name, mode, argv, time.time(),
              target=target)
    b = job.base
    proc = subprocess.Popen(["/bin/sh", "-c", _RUNNER, "kb-job", str(b.with_suffix(".out")),
                             str(b.with_suffix(".err")), str(b.with_suffix(".rc")), *argv],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            cwd="/", env=_env(), start_new_session=True)
    job.pid = proc.pid
    job.save()
    log.info("adding %s to %s (%s): job %s", url, ctx.name, mode, job.id)
    job._proc = proc        # reaped by the session that started it
    return job


# -- a session: the requests of one connection ---------------------------------------------

class Session:
    """Answers one connection's requests, and tells it (events) when the adds it started end.
    SEND takes a message; it is called from more than one thread."""

    def __init__(self, send, route: str = "local", poll: float = 1.0):
        self._send = send
        self._lock = threading.Lock()
        self.route = route
        self.poll = poll
        self.watching: dict[str, Job] = {}
        self._wake = threading.Event()
        self._closed = False
        self._thread: threading.Thread | None = None

    def send(self, msg: dict) -> None:
        with self._lock:
            self._send(msg)

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    def handle(self, msg: dict) -> None:
        rid = msg.get("id")
        op = msg.get("op")
        fn = OPS.get(op)
        try:
            if fn is None:
                raise KBError(f"no such request: {op!r} (have: {', '.join(OPS)})")
            result = fn(self, msg)
        except KBError as exc:
            log.info("%s: %s", op, exc)
            self.send({"id": rid, "ok": False, "error": str(exc)})
        except Exception as exc:            # a bug: say so to the add-on, and keep serving
            log.exception("browser request %s", op)
            self.send({"id": rid, "ok": False, "error": f"kb failed: {type(exc).__name__}: {exc}"})
        else:
            self.send({"id": rid, "ok": True, "result": result})

    def watch(self, job: Job) -> None:
        self.watching[job.id] = job
        if self._thread is None:
            self._thread = threading.Thread(target=self._watch, name="kb-browser-jobs", daemon=True)
            self._thread.start()
        self._wake.set()

    def _watch(self) -> None:
        while not self._closed:
            for jid, job in list(self.watching.items()):
                proc = getattr(job, "_proc", None)
                if proc is not None:
                    proc.poll()
                s = job.state()
                if s["state"] != "running":
                    del self.watching[jid]
                    log.info("job %s %s: %s", jid, s["state"], s.get("item") or s.get("error"))
                    try:
                        self.send({"event": "job", "job": s})
                    except (OSError, ValueError):
                        return              # the connection is gone
            self._wake.wait(self.poll if self.watching else None)
            self._wake.clear()


def _op_hello(s: Session, msg: dict) -> dict:
    from . import __version__
    return {"protocol": PROTOCOL, "kb": __version__, "host": socket.gethostname(), "route": s.route,
            "python": sys.executable}


def _op_contexts(s: Session, msg: dict) -> dict:
    return {"contexts": contexts()}


def _op_info(s: Session, msg: dict) -> dict:
    """The store of a context, its sources, and where the source given is here."""
    from . import sources
    from .items import Store
    ctx = context_store(msg.get("context"))
    kb = Store.open(ctx.location, readonly=True)
    try:
        out = {"context": ctx.name, "store": kb.cfg.name, "location": str(ctx.location),
               "located_by": ctx.located_by, "host": socket.gethostname(),
               "sources": [{k: r[k] for k in ("id", "title", "type", "here")} for r in sources.report_all(kb)]}
        if msg.get("source"):
            try:
                out["source"] = {"given": msg["source"], "here": str(source_root(kb, msg["source"]))}
            except KBError as exc:
                out["source"] = {"given": msg["source"], "error": str(exc)}
        return out
    finally:
        kb.close()


def _op_lookup(s: Session, msg: dict) -> dict:
    from .items import Store
    ctx = context_store(msg.get("context"))
    urls = msg.get("urls") or ([msg["url"]] if msg.get("url") else [])
    running = {j.url: j for j in all_jobs() if j.context == ctx.name and j.state()["state"] == "running"}
    kb = Store.open(ctx.location, readonly=True)
    try:
        out = {}
        for u in urls:
            r = lookup(kb, u)
            if u in running:
                r |= {"state": "adding", "job": running[u].id}
            out[u] = r
        return {"store": kb.cfg.name, "results": out}
    finally:
        kb.close()


def web_url(data: dict) -> str | None:
    """Where an item can be read on the web: its URL, its arXiv abstract page, its DOI, else a rendition's URL."""
    ids = data.get("identifiers") or {}
    if ids.get("url"):
        return ids["url"]
    if ids.get("arxiv"):
        return f"https://arxiv.org/abs/{ids['arxiv']}"
    if ids.get("doi"):
        return f"https://doi.org/{ids['doi']}"
    for r in data.get("renditions", []):
        for loc in r.get("locations", []):
            if loc.get("type") == "url" and loc.get("url"):
                return loc["url"]
    return None


def _brief_item(kb, ident: str) -> dict:
    d = kb.get(ident).data
    return {"id": ident, "kind": d.get("kind"), "title": d.get("title"), "summary": d.get("summary"),
            "url": web_url(d), "date": d.get("date"), "creators": d.get("creators", [])[:5],
            "doctype": d.get("doctype"), "subject": d.get("subject", []), "status": d.get("status")}


def _op_similar(s: Session, msg: dict) -> dict:
    """Items like those the store holds for URL (or IDS): by meaning, else by words (kb.search.similar)."""
    from .items import Store
    from .search import similar
    ctx = context_store(msg.get("context"))
    kb = Store.open(ctx.location, readonly=True)
    try:
        ids = list(msg.get("ids") or [])
        if not ids and msg.get("url"):
            ids = [i["id"] for i in lookup(kb, msg["url"])["items"]]
        if not ids:
            raise KBError(f"{msg.get('url') or 'nothing'} is not in {kb.cfg.name}")
        got = similar(kb, ids, int(msg.get("limit") or 20))
        rows = [_brief_item(kb, r["id"]) | {"score": r["score"], "rendition": r.get("rendition"),
                                             "page": r.get("page")} for r in got["rows"]]
        return {"store": kb.cfg.name, "context": ctx.name, "of": [_brief_item(kb, i) for i in ids],
                "method": got["method"], "model": got.get("model"), "note": got["note"], "results": rows}
    finally:
        kb.close()


def _op_add(s: Session, msg: dict) -> dict:
    job = start_add(msg)
    s.watch(job)
    return {"job": job.state()}


def _op_jobs(s: Session, msg: dict) -> dict:
    ids = set(msg.get("ids") or [])
    jobs = [j for j in all_jobs() if not ids or j.id in ids]
    return {"jobs": [j.state() for j in jobs[-int(msg.get("limit") or 20):]]}


OPS = {"hello": _op_hello, "contexts": _op_contexts, "info": _op_info, "lookup": _op_lookup, "add": _op_add,
       "jobs": _op_jobs, "similar": _op_similar}


# -- links: to a kb that answers, here or along a route ------------------------------------------

def _resolve_token(spec) -> str:
    from . import secrets
    if not spec:
        raise KBError("a tcp route needs the server's token: kb browser install --token SPEC "
                      f"(e.g. file:{default_token_file()}, copied from the server)")
    return secrets.resolve(spec)


class Link:
    """A connection to a kb that answers requests: in-process (local), or along a route (ssh, unix, tcp).
    ON_MESSAGE gets each reply and event; a request lost with the connection gets an error reply."""

    def __init__(self, route: Route, settings: dict, on_message):
        self.route = route
        self.settings = settings
        self.on_message = on_message
        self.session: Session | None = None
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self.wfile = None
        self.pending: set = set()
        self.stderr: deque[str] = deque(maxlen=20)
        self._lock = threading.Lock()
        self._hellos: set = set()
        self._drainer: threading.Thread | None = None

    @property
    def connected(self) -> bool:
        return self.session is not None or self.wfile is not None

    def ssh_argv(self) -> list[str]:
        r = self.route
        argv = [self.settings.get("ssh") or "ssh", "-T", "-o", "BatchMode=yes"]
        argv += list(self.settings.get("ssh_options") or [])
        if r.port:
            argv += ["-p", str(r.port)]
        remote = self.settings.get("remote_kb") or "kb"
        return argv + [r.where, f"{remote} browser serve --stdio"]

    def connect(self) -> None:
        if self.connected:
            return
        r = self.route
        if r.kind == "local":
            self.session = Session(self.on_message, "local")
            return
        if r.kind == "ssh":
            argv = self.ssh_argv()
            log.info("browser route: %s", shlex.join(argv))
            try:
                self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, env=_env())
            except OSError as exc:
                raise KBError(f"cannot run {argv[0]}: {exc}") from None
            rfile, self.wfile = self.proc.stdout, self.proc.stdin
            self._drainer = threading.Thread(target=self._drain, args=(self.proc.stderr,), daemon=True)
            self._drainer.start()
        else:
            try:
                if r.kind == "unix":
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.connect(r.where)
                else:
                    self.sock = socket.create_connection((r.where.split("@")[-1], r.port), timeout=10)
                    self.sock.settimeout(None)
            except OSError as exc:
                self.sock = None
                hint = " (is kb browser serve running there, and the SSH forward up?)"
                raise KBError(f"cannot reach kb at {r}: {exc.strerror or exc}{hint}") from None
            rfile, self.wfile = self.sock.makefile("rb"), self.sock.makefile("wb")
            if r.kind == "tcp":
                write_line(self.wfile, {"id": 0, "op": "auth", "token": _resolve_token(self.settings.get("token"))})
                got = read_line(rfile)
                if not got or not got.get("ok"):
                    self._close()
                    raise KBError(f"kb at {r} refused the token: {(got or {}).get('error', 'no answer')}")
        threading.Thread(target=self._read, args=(rfile,), daemon=True).start()

    def _drain(self, stream) -> None:
        for line in iter(stream.readline, b""):
            text = line.decode(errors="replace").rstrip()
            if text:
                self.stderr.append(text)
                log.warning("browser route %s: %s", self.route, text)

    def _read(self, rfile) -> None:
        try:
            while True:
                msg = read_line(rfile)
                if msg is None:
                    break
                self.pending.discard(msg.get("id"))
                if msg.get("id") in self._hellos and msg.get("ok"):
                    msg["result"]["via"] = str(self.route)
                self.on_message(msg)
        except (OSError, ValueError) as exc:
            log.warning("browser route %s: %s", self.route, exc)
        self._lost()

    def why_lost(self) -> str:
        if self.proc is not None:
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        if self._drainer is not None:
            self._drainer.join(timeout=1)
        tail = [x for x in self.stderr if x]
        return f"lost the connection to kb at {self.route}" + (f": {tail[-1]}" if tail else "")

    def _lost(self) -> None:
        why = self.why_lost()
        with self._lock:
            lost, self.pending = self.pending, set()
            self._close()
        for rid in lost:
            self.on_message({"id": rid, "ok": False, "error": why})
        self.on_message({"event": "disconnected", "error": why})

    def _close(self) -> None:
        for f in (self.wfile,):
            try:
                f and f.close()
            except OSError:
                pass
        self.wfile = None
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
            self.proc = None

    def close(self) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None
        with self._lock:
            self._close()

    def send(self, msg: dict) -> None:
        """Send a request; if kb cannot be reached, ON_MESSAGE gets an error reply instead."""
        try:
            self.connect()
        except KBError as exc:
            self.on_message({"id": msg.get("id"), "ok": False, "error": str(exc)})
            return
        if self.session is not None:
            return self.session.handle(msg)
        if msg.get("op") == "hello":
            self._hellos.add(msg.get("id"))
        with self._lock:
            self.pending.add(msg.get("id"))
            try:
                write_line(self.wfile, msg)
                return
            except (OSError, ValueError, AttributeError):
                self.pending.discard(msg.get("id"))
        self.on_message({"id": msg.get("id"), "ok": False, "error": self.why_lost()})


class Client:
    """Requests and their replies, one at a time (kb browser status): along ROUTE, or here."""

    def __init__(self, route: Route | None = None, settings: dict | None = None):
        import queue
        settings = settings if settings is not None else read_settings()
        self.route = route or parse_route(settings.get("route"))
        self.replies = queue.Queue()
        self.link = Link(self.route, settings, self.replies.put)
        self.n = 0

    def call(self, op: str, timeout: float = 30, **args) -> dict:
        import queue
        self.n += 1
        self.link.send({"id": self.n, "op": op, **args})
        end = time.time() + timeout
        while True:
            try:
                msg = self.replies.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                raise KBError(f"no answer from kb at {self.route} to {op} in {timeout:g} s") from None
            if msg.get("id") == self.n:
                if not msg.get("ok"):
                    raise KBError(msg.get("error") or "failed")
                return msg["result"]

    def close(self) -> None:
        self.link.close()


# -- the native host and the server ----------------------------------------------------------------

def _clean_env() -> None:
    for k in DROPPED_ENV:
        os.environ.pop(k, None)


def host(stdin=None, stdout=None) -> None:
    """The native messaging host: messages from Firefox on STDIN, answered here or along the route."""
    _clean_env()
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    lock = threading.Lock()

    def reply(msg):
        with lock:
            write_native(stdout, msg)
    settings = read_settings()
    try:
        route = parse_route(settings.get("route"))
    except KBError as exc:
        route, bad = None, str(exc)
    link = Link(route, settings, reply) if route else None
    log.info("browser host started (route %s)", route)
    try:
        while True:
            try:
                msg = read_native(stdin)
            except ValueError as exc:
                log.warning("browser host: a message that is not JSON: %s", exc)
                continue
            if msg is None:
                break
            if link is None:
                reply({"id": msg.get("id"), "ok": False, "error": f"{settings_path()}: {bad}"})
            else:
                link.send(msg)
    finally:
        if link:
            link.close()


def serve_stream(rfile, wfile, route: str = "stdio", token: str | None = None) -> None:
    """Answer JSON-line requests from RFILE on WFILE until it ends; with TOKEN, the first must be auth."""
    lock = threading.Lock()

    def send(msg):
        with lock:
            write_line(wfile, msg)
    session = Session(send, route)
    try:
        if token is not None:
            import hmac
            first = read_line(rfile)
            if not first or first.get("op") != "auth" or not hmac.compare_digest(
                    str(first.get("token", "")).encode(), token.encode()):
                send({"id": (first or {}).get("id"), "ok": False, "error": "wrong or missing token"})
                log.warning("browser server: a connection without the right token")
                return
            send({"id": first.get("id"), "ok": True, "result": {}})
        while True:
            try:
                msg = read_line(rfile)
            except ValueError as exc:
                send({"ok": False, "error": f"not JSON: {exc}"})
                continue
            if msg is None:
                break
            session.handle(msg)
    except (OSError, ValueError):
        pass
    finally:
        session.close()


def ensure_token(spec: str | None) -> tuple[str, str]:
    """The token a tcp server wants, and where it comes from: SPEC, else browser.token, else a new
    0600 file (made once)."""
    from . import secrets
    spec = spec or read_settings().get("token")
    if spec:
        return secrets.resolve(spec), secrets.parse(spec).describe()
    f = default_token_file()
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(pysecrets.token_urlsafe(32) + "\n")
        from .logs import tell
        tell(log, logging.INFO, f"made a token for the browser connector: {f} (copy it to the browser's "
                                f"computer, and kb browser install --token file:PATH there)")
    return secrets.resolve(f"file:{f}"), f"file: {f}"


def serve(stdio: bool = False, socket_path: Path | None = None, listen: str | None = None,
          token: str | None = None, ready=None) -> None:
    """Answer the add-on's requests (relayed by a native host elsewhere): on stdin/stdout (ssh runs this),
    a Unix socket (default) or a TCP address (HOST:PORT, with a token).  READY(address) is called once
    listening."""
    import socketserver
    _clean_env()
    if stdio:
        return serve_stream(sys.stdin.buffer, sys.stdout.buffer, "stdio")
    if listen:
        hostname, _, port = listen.rpartition(":")
        if not port.isdigit():
            raise KBError(f"--listen {listen}: give HOST:PORT, e.g. 127.0.0.1:7766")
        hostname = hostname.strip("[]") or "127.0.0.1"
        if hostname not in ("127.0.0.1", "::1", "localhost"):
            from .logs import tell
            tell(log, logging.WARNING, f"listening on {hostname}, not only this computer: the token is all that "
                                       f"keeps others out, and the traffic is not encrypted")
        secret, where = ensure_token(token)

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                serve_stream(self.rfile, self.wfile, f"tcp {listen}", secret)

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True
        with Server((hostname, int(port)), Handler) as srv:
            addr = f"{srv.server_address[0]}:{srv.server_address[1]}"
            log.info("browser server on tcp %s (token from %s)", addr, where)
            if ready:
                ready(addr)
            srv.serve_forever()
        return
    path = Path(socket_path) if socket_path else default_socket()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists() or path.is_symlink():
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(str(path))
            raise KBError(f"{path}: a server is listening there already")
        except OSError:
            path.unlink()                           # left by a server that is gone
        finally:
            probe.close()

    class UHandler(socketserver.StreamRequestHandler):
        def handle(self):
            serve_stream(self.rfile, self.wfile, f"unix {path}")

    class UServer(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
    old = os.umask(0o177)
    try:
        srv = UServer(str(path), UHandler)
    finally:
        os.umask(old)
    with srv:
        log.info("browser server on %s", path)
        if ready:
            ready(str(path))
        try:
            srv.serve_forever()
        finally:
            path.unlink(missing_ok=True)
