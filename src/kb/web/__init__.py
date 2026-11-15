"""kb web: a web UI for a store, by Flask (the optional extra ``wckb[web]``).

The app serves one store (a :class:`kb.config.StoreContext`), opened
read-only for each request; what it adds goes through the browser
connector's jobs (``kb add`` in a process of its own), so the app itself
never writes the store.

It is reached three ways (:mod:`kb.web.serve`, :mod:`kb.web.bridge`):

- over TCP (``kb web``, by default on 127.0.0.1): a token is wanted (given
  once in the URL, then kept in a cookie), the Host header must be one
  expected (against DNS rebinding), and forms carry a CSRF field;
- over a Unix socket (``kb web --socket PATH``): only its owner may connect,
  so no token by default (``ssh -L`` forwards it);
- in-process, from the wckb-connector add-on through the native host
  (:mod:`kb.web.bridge`): no port and no socket; such requests are trusted
  (Firefox lets only the add-on start the host).

**Extending.** Pages live in blueprints (``BLUEPRINTS``: module names, each
with a ``bp``); a blueprint adds itself to the navigation bar with
:func:`nav`.  Templates extend ``base.html`` (blocks ``title`` and
``main``); links are absolute paths made by ``url_for`` (the add-on's viewer
follows those), and pages work without JavaScript.
"""

import hashlib
import hmac
import logging
import secrets as pysecrets
from dataclasses import dataclass
from pathlib import Path

from ..errors import KBError

log = logging.getLogger(__name__)

#: Modules whose blueprint (``bp``) the app registers, in order.
BLUEPRINTS = ["kb.web.pages", "kb.web.files", "kb.web.sources"]


@dataclass
class NavEntry:
    endpoint: str
    label: str
    order: int = 50


#: The navigation bar: what blueprints put there (see nav()).
NAV: list[NavEntry] = []


def nav(endpoint: str, label: str, order: int = 50) -> None:
    """Put ENDPOINT in the navigation bar as LABEL (lower ORDER first); a blueprint calls it on import."""
    if not any(e.endpoint == endpoint for e in NAV):
        NAV.append(NavEntry(endpoint, label, order))
        NAV.sort(key=lambda e: e.order)


def available() -> str | None:
    """Why kb web cannot run here, or None."""
    try:
        import flask  # noqa: F401
    except ImportError:
        return "kb web needs Flask: install kb with the extra web (uv tool install 'wckb[web]', or pip install flask)"
    return None


#: Colour themes: auto follows the browser (prefers-color-scheme); the header switches, a cookie keeps it.
THEMES = ("auto", "light", "dark")
THEME_COOKIE = "kb-theme"


def create_app(ctx, token: str | None = None, allowed_hosts: set[str] | None = None, theme: str = "auto"):
    """The app for the store of CTX.  TOKEN: wanted from every client but trusted ones (None: no token).
    ALLOWED_HOSTS: the names the Host header may give (None: any).  THEME: the default colour theme."""
    import importlib

    from flask import Flask, abort, g, redirect, render_template, request, url_for

    why = available()
    if why:
        raise KBError(why)
    here = Path(__file__).parent
    app = Flask("kb.web", template_folder=str(here / "templates"), static_folder=str(here / "static"))
    if theme not in THEMES:
        raise KBError(f"theme {theme!r}: one of {', '.join(THEMES)}")
    app.config.update(KB_CONTEXT=ctx, KB_TOKEN=token, KB_HOSTS=allowed_hosts, KB_THEME=theme,
                      KB_CSRF=pysecrets.token_urlsafe(24), MAX_CONTENT_LENGTH=1024 * 1024)
    cookie = "kb-" + hashlib.sha256((token or "").encode()).hexdigest()[:10]
    from . import caps
    key = hashlib.sha256(b"kb web capabilities:" + token.encode()).digest() if token else pysecrets.token_bytes(32)
    app.config["KB_CAP"] = key
    app.wsgi_app = caps.Middleware(app.wsgi_app, key)

    def cap(path: str) -> str:
        return caps.url(key, path)
    app.jinja_env.globals.update(
        raw_url=lambda ident, sub="", **kw: cap(url_for("sources.raw", ident=ident, sub=sub, **kw)),
        file_url=lambda ident, name, sub="", **kw: cap(url_for("files.rendition", ident=ident, name=name, sub=sub, **kw)))

    @app.before_request
    def guard():
        if request.environ.get("kb.trusted"):
            return None
        hosts = app.config["KB_HOSTS"]
        if hosts is not None and request.host.rsplit(":", 1)[0].strip("[]") not in hosts:
            log.warning("kb web: refused a request for host %s", request.host)
            abort(400, f"unexpected Host header {request.host!r} (kb web --allow-host NAME accepts it)")
        want = app.config["KB_TOKEN"]
        if request.environ.get("kb.cap"):          # a capability URL: reading one tree of files (kb.web.caps)
            return None
        if want:
            given = request.args.get("token")
            if given is not None:
                if not hmac.compare_digest(given, want):
                    abort(403, "wrong token")
                args = {k: v for k, v in request.args.items(multi=True) if k != "token"}
                from urllib.parse import urlencode
                resp = redirect(request.path + ("?" + urlencode(args) if args else ""))
                # Lax, not Strict: a link out of a sandboxed page (an opaque origin) still reaches kb web
                resp.set_cookie(cookie, want, httponly=True, samesite="Lax")
                return resp
            bearer = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            if not (hmac.compare_digest(request.cookies.get(cookie, ""), want)
                    or (bearer and hmac.compare_digest(bearer, want))):
                abort(403, "kb web wants its token: open the address kb web printed (it ends in ?token=...)")
        if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf", ""),
                                                                app.config["KB_CSRF"]):
            abort(400, "the form is stale or came from another site: reload the page and try again")
        return None

    @app.teardown_appcontext
    def close(exc):
        kb = g.pop("kb", None)
        if kb is not None:
            kb.close()

    @app.context_processor
    def common():
        try:
            name = store().cfg.name
        except KBError:
            name = app.config["KB_CONTEXT"].name
        theme = request.cookies.get(THEME_COOKIE)
        return {"nav": NAV, "csrf": app.config["KB_CSRF"], "ctx": app.config["KB_CONTEXT"], "store_name": name,
                "theme": theme if theme in THEMES else app.config["KB_THEME"], "themes": THEMES}

    @app.errorhandler(KBError)
    def kb_error(exc):
        return render_template("error.html", code=400, message=str(exc)), 400

    for code in (400, 403, 404, 405):
        @app.errorhandler(code)
        def http_error(exc, code=code):
            return render_template("error.html", code=code, message=exc.description), code

    for name in BLUEPRINTS:
        app.register_blueprint(importlib.import_module(name).bp)
    from . import filters
    filters.install(app)
    return app


def cap_url(path: str) -> str:
    """PATH (in a tree of files) as a capability URL of this app (kb.web.caps)."""
    from flask import current_app

    from .caps import url
    return url(current_app.config["KB_CAP"], path)


def store():
    """The store of this request, opened read-only once."""
    from flask import current_app, g
    if "kb" not in g:
        from ..items import Store
        g.kb = Store.open(current_app.config["KB_CONTEXT"].location, readonly=True)
    return g.kb
