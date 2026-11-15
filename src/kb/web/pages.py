"""kb web's pages: home, search, browse, an item, similar items, artifacts, adding URLs and their jobs."""

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for

from ..errors import KBError
from . import nav, store

bp = Blueprint("pages", __name__)

PAGE_SIZE = 50
SEARCH_MODES = {"text": "words", "semantic": "meaning", "hybrid": "both"}

nav("pages.browse", "Browse", 10)
nav("pages.artifacts", "Artifacts", 20)
nav("pages.add", "Add", 30)
nav("pages.jobs", "Jobs", 40)


def _int(name: str, default: int, low: int = 1, high: int = 10_000) -> int:
    try:
        return max(low, min(high, int(request.args.get(name, default))))
    except ValueError:
        return default


@bp.route("/")
def home():
    from .. import query
    from ..connector import all_jobs
    kb = store()
    return render_template("home.html", kinds=query.kinds(kb), recent=query.ls(kb, limit=15),
                           subjects=query.subject_children(kb),
                           jobs=[j.state() for j in all_jobs(kb.root) if j.kind == "add"][-5:][::-1])


@bp.route("/search")
def search():
    from ..search import search as run
    q = request.args.get("q", "").strip()
    mode = request.args.get("mode", "text")
    if mode not in SEARCH_MODES:
        mode = "text"
    rows, error = [], None
    if q:
        try:
            rows = run(store(), q, mode, _int("limit", 30, high=200), bool(request.args.get("old")))
        except KBError as exc:
            error = str(exc)
    return render_template("search.html", q=q, mode=mode, modes=SEARCH_MODES, rows=rows, error=error)


@bp.route("/browse")
def browse():
    from .. import query
    kb = store()
    kind = request.args.get("kind") or None
    subject = (request.args.get("subject") or "").strip("/") or None
    tag = request.args.get("tag") or None
    rows = query.ls(kb, kind=kind, subject=subject, tags=(tag,) if tag else (),
                    include_old=bool(request.args.get("old")))
    page = _int("page", 1)
    shown = rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    return render_template("browse.html", rows=shown, total=len(rows), page=page,
                           pages=max(1, -(-len(rows) // PAGE_SIZE)), kind=kind, subject=subject, tag=tag,
                           kinds=query.kinds(kb), children=query.subject_children(kb, subject or ""),
                           tags=sorted(query.tags(kb).items(), key=lambda t: -t[1])[:30])


def _item(ident: str):
    kb = store()
    try:
        return kb, kb.get(ident)
    except KBError:
        abort(404, f"no item {ident} in {kb.cfg.name}")


@bp.route("/item/<ident>")
def item(ident):
    from ..render import Lookup, item_view, web_url
    kb, rec = _item(ident)
    v = item_view(rec, Lookup(kb), kb, kb.cfg.raw)
    from ..graph import associations
    text = _full_text(kb, rec)
    extra = {}
    if rec.kind == "source":
        from .. import trees
        extra["dataset"] = trees.dataset(kb, rec)
        try:
            extra["tree"] = trees.listing(kb, rec, "")
        except KBError as exc:
            extra["tree_error"] = str(exc)
    return render_template("item.html", v=v, rec=rec, web=web_url(rec.data), text=text,
                           current=kb.is_current(rec.id), replaced_by=kb.superseded_by.get(rec.id, []),
                           files=_files(rec), assoc=associations(kb, rec.id, limit=ASSOCIATED), **extra)


#: Items shown per kind of association on an item's page (the rest on its own page).
ASSOCIATED = 25


@bp.route("/item/<ident>/related/<direction>/<path:label>")
def related(ident, direction, label):
    """Every item in one group of an item's associations (DIRECTION: out or in)."""
    from ..graph import related_all
    kb, rec = _item(ident)
    if direction not in ("out", "in"):
        abort(404)
    return render_template("related.html", rec=rec, direction=direction, label=label,
                           items=related_all(kb, rec.id, direction, label))


def _files(rec) -> list[dict]:
    """Each rendition and where kb web serves it (by its file name, so relative links in it work)."""
    from pathlib import PurePosixPath
    out = []
    for r in rec.renditions:
        name = next((PurePosixPath(loc[k]).name for loc in r.get("locations", [])
                     for k in ("filename", "path") if loc.get(k)), None)
        if not name:
            url = next((loc["url"] for loc in r.get("locations", []) if loc.get("url")), "")
            name = PurePosixPath(url.split("?")[0].rstrip("/")).name or r["name"]
        out.append({"name": r["name"], "file": name, "media_type": r["media_type"], "role": r["role"]})
    return out


#: Text renditions shown whole on an item's page (a note, a topic's page), up to this many characters.
FULL_TEXT = 200_000


def _full_text(kb, rec) -> dict | None:
    """The item's own text (a content rendition: a note, a topic's page), if it has one."""
    from ..render import Lookup
    for r in rec.renditions:
        if r["role"] == "content" and r["media_type"].startswith("text/"):
            t = Lookup(kb).text(rec, r)
            if t:
                return {"name": r["name"], "text": t[:FULL_TEXT], "cut": len(t) > FULL_TEXT,
                        "markdown": r["media_type"] == "text/markdown"}
    return None


@bp.route("/item/<ident>/json")
def item_json(ident):
    _, rec = _item(ident)
    import json
    return current_app.response_class(json.dumps(rec.data, indent=2, ensure_ascii=False) + "\n",
                                      mimetype="application/json")


@bp.route("/item/<ident>/similar")
def similar(ident):
    from ..render import web_url
    from ..search import similar as like
    kb, rec = _item(ident)
    got = like(kb, [rec.id], _int("limit", 25, high=200))
    rows = [r | {"web": web_url(kb.get(r["id"]).data), "date": kb.get(r["id"]).data.get("date"),
                 "creators": kb.get(r["id"]).data.get("creators", [])[:4]} for r in got["rows"]]
    return render_template("similar.html", rec=rec, web=web_url(rec.data), got=got, rows=rows)


@bp.route("/similar")
def similar_url():
    """Items like what the store holds for the page at ?url= (the add-on's Show similar knowledge)."""
    from ..connector import lookup
    url = request.args.get("url", "")
    found = lookup(store(), url) if url else {"items": []}
    if not found["items"]:
        return render_template("not_found.html", url=url), 404
    return redirect(url_for("pages.similar", ident=found["items"][0]["id"]))


@bp.route("/theme/<choice>")
def theme(choice):
    """Keep the colour theme CHOICE (auto, light, dark) in a cookie, and go back to ?next=."""
    from . import THEME_COOKIE, THEMES
    if choice not in THEMES:
        abort(404, f"no theme {choice}: one of {', '.join(THEMES)}")
    back = request.args.get("next", "/")
    resp = redirect(back if back.startswith("/") and not back.startswith("//") else "/")
    resp.set_cookie(THEME_COOKIE, choice, max_age=365 * 24 * 3600, samesite="Lax")
    return resp


@bp.route("/artifacts")
def artifacts():
    from ..artifacts import listing
    return render_template("artifacts.html", rows=listing(store(), include_old=bool(request.args.get("old"))))


@bp.route("/add", methods=["GET", "POST"])
def add():
    from ..connector import DOCTYPES, MODES, start_add
    from ..sources import report_all
    kb = store()
    if request.method == "POST":
        f = request.form
        msg = {"url": f.get("url", "").strip(), "mode": f.get("mode", "plain"), "source": f.get("source", "").strip(),
               "doctype": f.get("doctype") or None, "creators": [c for c in [f.get("creators", "").strip()] if c],
               "max_pages": f.get("max_pages") or 200}
        try:
            start_add(msg, current_app.config["KB_CONTEXT"])
        except KBError as exc:
            return render_template("add.html", error=str(exc), form=f, modes=MODES, doctypes=_doctypes(),
                                   defaults=DOCTYPES, sources=report_all(kb)), 400
        return redirect(url_for("pages.jobs"))
    return render_template("add.html", error=None, form=request.args, modes=MODES, doctypes=_doctypes(),
                           defaults=DOCTYPES, sources=report_all(kb))


def _doctypes() -> list[str]:
    from ..schema import show
    try:
        return show("document")["properties"]["doctype"]["enum"]
    except (KBError, KeyError, TypeError):
        return ["other", "note", "report", "manual", "paper", "preprint"]


@bp.route("/jobs")
def jobs():
    from ..connector import all_jobs
    rows = [j.state() for j in all_jobs(store().root)][-50:][::-1]
    return render_template("jobs.html", rows=rows, running=any(r["state"] == "running" for r in rows))
