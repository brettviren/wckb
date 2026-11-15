"""kb web without a port: the wckb-connector add-on's requests, answered in-process.

The add-on's viewer sends ``{"op": "web", "context", "method", "path",
"query", "form", "offset"}`` through the native host (kb.connector), which
calls the app here as a WSGI application.  Such requests are trusted: only
the add-on can start the host.  A reply holds at most CHUNK bytes of the
body (base64; Firefox takes at most 1 MB per message); for more, the add-on
asks again from ``offset`` (files are served with ranges, so only that part
is read).
"""

import base64
from urllib.parse import urlencode

#: Bytes of a body per reply.
CHUNK = 600 * 1024
#: Response headers passed on to the add-on.
HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Location", "Content-Disposition", "Set-Cookie")

_apps: dict[str, object] = {}


def app_for(ctx):
    """The app of CTX's store (made once per store)."""
    from . import create_app
    key = str(ctx.location)
    if key not in _apps:
        _apps[key] = create_app(ctx)
    return _apps[key]


def call(ctx, msg: dict) -> dict:
    """Answer the request MSG with kb web's app for CTX: status, headers, the body (or part of it) in base64,
    and the body's whole size when it is known."""
    app = app_for(ctx)
    method = (msg.get("method") or "GET").upper()
    path = msg.get("path") or "/"
    path, _, qs = path.partition("?")
    query = msg.get("query")
    if isinstance(query, dict):
        qs = urlencode(query, doseq=True)
    offset = int(msg.get("offset") or 0)
    form = msg.get("form") or None
    if isinstance(form, list):
        form = {k: v for k, v in form}
    ranged = method == "GET"
    cookie = msg.get("cookie") or None                # the viewer's own (kb-theme): it keeps them itself
    code, hdrs, body = _run(app, method, path, qs, form, (offset, offset + CHUNK - 1) if ranged else None, cookie)
    if code == 416 and offset == 0:                  # an empty file has no bytes 0-
        code, hdrs, body = _run(app, method, path, qs, form, None, cookie)
    out = {"status": code, "headers": {k: v for k, v in hdrs.items() if k in HEADERS}}
    if code == 206:                                  # the range asked for
        total = hdrs.get("Content-Range", "").rpartition("/")[2]
        out |= {"offset": offset, "size": int(total) if total.isdigit() else None}
        chunk = bytes(body)
    else:                                            # the whole body, of which this part
        length = hdrs.get("Content-Length")
        out |= {"offset": offset, "size": int(length) if length and length.isdigit() else
                (len(body) if len(body) <= offset + CHUNK else None)}
        chunk = bytes(body[offset:offset + CHUNK])
    out["body"] = base64.b64encode(chunk).decode("ascii")
    out["more"] = out["size"] is None or offset + len(chunk) < out["size"]
    return out


def _run(app, method, path, qs, form, byte_range, cookie=None):
    """Status, headers and (up to the end of BYTE_RANGE) the body of APP's answer to the request."""
    from werkzeug.test import EnvironBuilder, run_wsgi_app
    headers = {"Range": f"bytes={byte_range[0]}-{byte_range[1]}"} if byte_range else {}
    if cookie:
        headers["Cookie"] = cookie
    b = EnvironBuilder(path=path, method=method, query_string=qs, data=form, headers=headers,
                       environ_overrides={"kb.trusted": True})
    try:
        it, status, hdrs = run_wsgi_app(app, b.get_environ(), buffered=False)
        body = bytearray()
        try:
            for part in it:
                body += part
                if byte_range and len(body) > byte_range[1] + 1:
                    break
        finally:
            if hasattr(it, "close"):
                it.close()
    finally:
        b.close()
    return int(status.split()[0]), hdrs, body
