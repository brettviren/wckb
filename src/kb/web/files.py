"""kb web serves the content of items: each rendition at /item/ID/files/NAME/FILENAME.

The file's own name ends the path, so a web page (an HTML artifact, a page
kept by kb add) finds what it loads beside it by relative links: the files
in its directory are served too, and nothing outside it.  What is served
runs sandboxed (Content-Security-Policy: sandbox): a page added from the
web never runs as kb web itself.  Content not on this machine (a URL never
fetched) is a redirect to its URL.
"""

from flask import Blueprint, abort, redirect, request, send_file

from ..errors import KBError
from . import store

bp = Blueprint("files", __name__)

HTML = ("text/html", "application/xhtml+xml")
SANDBOX = "sandbox allow-scripts allow-popups allow-forms allow-downloads"


def _send(path, media_type=None, name=None):
    resp = send_file(path, mimetype=media_type, conditional=True, as_attachment=bool(request.args.get("download")),
                     download_name=name or path.name)
    resp.headers["Content-Security-Policy"] = SANDBOX
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _in_tree(kb, rendition) -> str | None:
    """Where kb web serves the rendition from its source's tree, when it is a file of one here: the whole
    tree is served there, so a page (a mirror, a site laid out as the web is) finds all it loads."""
    from flask import url_for

    from .. import trees
    for loc in rendition.get("locations", []):
        src = kb.items.get(loc.get("source")) if loc.get("type") in ("datalad", "source") else None
        if src is None or src.kind != "source" or not loc.get("path"):
            continue
        root = trees.source_root(kb, src)
        if root is not None and (root / loc["path"]).exists():
            from . import cap_url
            return cap_url(url_for("sources.raw", ident=src.id, sub=loc["path"]))
    return None


@bp.route("/item/<ident>/files/<name>/", defaults={"sub": ""})
@bp.route("/item/<ident>/files/<name>/<path:sub>")
def rendition(ident, name, sub):
    from .. import content
    kb = store()
    try:
        rec = kb.get(ident)
        r = rec.rendition(name)
    except KBError as exc:
        abort(404, str(exc))
    if not request.args.get("download"):
        there = _in_tree(kb, r)
        if there:
            return redirect(there)
    path = content.resolve(kb, rec, r, fetch_urls=False)
    if path is None:
        url = next((loc["url"] for loc in r.get("locations", []) if loc.get("type") == "url"), None)
        if url:
            return redirect(url)
        abort(404, f"{ident}#{name} is not on this machine (kb rendition path {ident}#{name} gets it, if it can)")
    if not sub or sub == path.name:
        return _send(path, r["media_type"], path.name)
    if r["media_type"] not in HTML:                 # only a web page has files beside it to load
        abort(404, f"{ident}#{name} is one file: {path.name}")
    base = path.parent.resolve()
    f = (base / sub).resolve()
    if not f.is_relative_to(base) or not f.is_file():
        abort(404, f"no {sub} beside {path.name}")
    return _send(f)
