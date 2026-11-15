"""kb web: the files of a source item (a directory tree, a DataLad dataset, a git repository).

- ``/item/SRC/tree/PATH``: a directory as a list (DataLad: annexed or not, content here or not; the items
  that use each file), or a file's page (its history, where its content is, the items using it);
- ``/item/SRC/get`` (POST: path, then): ``datalad get`` of a file whose content is not here, as a job; then
  back to the directory (then=list) or to ``/item/SRC/getting/PATH`` (then=open), which waits for it and
  opens the file when it has come;
- ``/item/SRC/raw/PATH``: the file itself (a directory: its index.html), sandboxed like every file kb web
  serves.  The whole tree is served under one prefix, so a page finds what it loads by relative links;
  in a tree laid out as the web is (HOST/PATH, a mirror), links to the site's own root are pointed into the
  tree as the page or style sheet is served (kb.trees.localize).
"""

from flask import Blueprint, abort, redirect, render_template, request, url_for

from ..errors import KBError
from . import cap_url, store
from .files import SANDBOX, _send

bp = Blueprint("sources", __name__)

#: Mirrored text files are localized up to this size (larger ones are served as they are).
LOCALIZE_MAX = 8 * 1024 * 1024


def _source(ident: str):
    kb = store()
    try:
        rec = kb.get(ident)
    except KBError as exc:
        abort(404, str(exc))
    if rec.kind != "source":
        abort(404, f"{ident} is a {rec.kind}, not a source")
    return kb, rec


@bp.route("/item/<ident>/tree/", defaults={"sub": ""})
@bp.route("/item/<ident>/tree/<path:sub>")
def tree(ident, sub):
    from .. import trees
    kb, rec = _source(ident)
    root = trees.source_root(kb, rec)
    if root is None:
        abort(404, f"the source {ident} is not on this machine (kb source clone {ident})")
    try:
        p = trees.within(root, sub)
        if p.is_dir():
            t = trees.listing(kb, rec, sub, hidden=bool(request.args.get("hidden")))
            return render_template("tree.html", rec=rec, t=t)
        info = trees.file_info(kb, rec, sub)
    except KBError as exc:
        abort(404, str(exc))
    return render_template("tree_file.html", rec=rec, f=info, dataset=trees.is_dataset(rec), crumbs=_crumbs(sub))


def _crumbs(rel: str) -> list[tuple[str, str]]:
    parts = [p for p in rel.strip("/").split("/") if p]
    return [(parts[i], "/".join(parts[:i + 1])) for i in range(len(parts))]


@bp.route("/item/<ident>/raw/", defaults={"sub": ""})
@bp.route("/item/<ident>/raw/<path:sub>")
def raw(ident, sub):
    from .. import trees
    kb, rec = _source(ident)
    root = trees.source_root(kb, rec)
    if root is None:
        abort(404, f"the source {ident} is not on this machine")
    try:
        p = trees.within(root, sub)
    except KBError as exc:
        abort(404, str(exc))
    if p.is_dir():
        if (p / "index.html").is_file():
            if sub and not sub.endswith("/"):           # relative: a capability URL stays one
                return redirect(sub.rsplit("/", 1)[-1] + "/")
            p, sub = p / "index.html", sub + "index.html"
        else:
            return redirect(url_for("sources.tree", ident=ident, sub=sub))
    if not p.exists():
        return _waiting(kb, rec, sub, root)
    site = trees.site_of(sub)
    from ..content import media_type
    mtype = media_type(p.name)
    if site and mtype in ("text/html", "text/css") and p.stat().st_size <= LOCALIZE_MAX:
        text = p.read_text(encoding="utf-8", errors="surrogateescape")
        prefix = cap_url(url_for("sources.raw", ident=ident, sub=site[0]))
        body = trees.localize(text, mtype, prefix, site[1]).encode("utf-8", errors="surrogateescape")
        from flask import current_app
        resp = current_app.response_class(body, mimetype=mtype)
        resp.headers["Content-Security-Policy"] = SANDBOX
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp
    return _send(p, mtype, p.name)


# -- datalad get -----------------------------------------------------------------------------------

#: Seconds between looks while a get runs.
WAIT = 2


@bp.route("/item/<ident>/get", methods=["POST"])
def get(ident):
    """Start datalad get of the file PATH (form), then back to its directory, or wait to open it."""
    from .. import trees
    kb, rec = _source(ident)
    rel = request.form.get("path", "").strip("/")
    then = request.form.get("then", "open")
    root = trees.source_root(kb, rec)
    here = root is not None and rel and (root / rel).exists()
    if not here:
        try:
            trees.start_get(kb, rec, rel)
        except KBError as exc:
            abort(400, str(exc))
    if then == "list":
        return redirect(url_for("sources.tree", ident=ident, sub=rel.rpartition("/")[0]))
    return redirect(url_for("sources.getting", ident=ident, sub=rel))


@bp.route("/item/<ident>/getting/<path:sub>")
def getting(ident, sub):
    """The file SUB once its content is here; until then, how its get goes."""
    from .. import trees
    kb, rec = _source(ident)
    root = trees.source_root(kb, rec)
    if root is None:
        abort(404, f"the source {ident} is not on this machine")
    try:
        p = trees.within(root, sub)
    except KBError as exc:
        abort(404, str(exc))
    if p.exists():
        return redirect(cap_url(url_for("sources.raw", ident=ident, sub=sub)))
    return _waiting(kb, rec, sub, root)


def _waiting(kb, rec, rel: str, root):
    """The page of a file whose content is not here: why, the get running (it looks again until the file can
    be opened), or how the last one failed; with a button to get it."""
    from .. import trees
    rel = rel.strip("/")
    p = root / rel
    annexed = trees.is_dataset(rec) and p.is_symlink() and trees._annex_key(p) is not None
    job = trees.latest_gets(kb, rec).get(rel) if annexed else None
    running = bool(job and job["state"] == "running")
    return render_template("getting.html", rec=rec, rel=rel, name=p.name, root=root, annexed=annexed, job=job,
                           running=running, wait=WAIT), 202 if running else 404
