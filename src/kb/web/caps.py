"""Capability URLs: read access to one tree of files, granted by the URL itself.

What kb web serves from a store runs sandboxed (its own, opaque origin), so a browser does not send kb
web's token cookie with what such a page loads: its styles, scripts and images would be refused.  A page
in a tree (a source's files, ``/item/SRC/raw/``; an item's rendition and the files beside it,
``/item/ID/files/NAME/``) is therefore linked as ``/cap/SIG/item/...``, where SIG signs the tree's
prefix.  Relative links stay under it, so everything the page loads comes with the capability, and it
reaches nothing else: not the store's other pages, not another tree.

The key is derived from kb web's token (stable while the token is), else made per run.
"""

import hashlib
import hmac
import re

#: Trees a capability can grant: a source's files, an item's rendition and its directory.
TREE = re.compile(r"^(/item/[^/]+/raw/|/item/[^/]+/files/[^/]+/)")
SIG_CHARS = 20


def sign(key: bytes, prefix: str) -> str:
    return hmac.new(key, prefix.encode(), hashlib.sha256).hexdigest()[:SIG_CHARS]


def tree_of(path: str) -> str | None:
    """The tree prefix PATH is in (``/item/X/raw`` counts as its tree), or None."""
    m = TREE.match(path if path.endswith("/") or path.count("/") > 3 else path + "/")
    return m[1] if m else None


def url(key: bytes, path: str) -> str:
    """PATH (in a tree) as a capability URL; a path in no tree as it is."""
    prefix = tree_of(path)
    return f"/cap/{sign(key, prefix)}{path}" if prefix else path


class Middleware:
    """Takes /cap/SIG/PATH to PATH, marking the request as granted (environ ``kb.cap``) when SIG signs PATH's
    tree; refuses a capability that does not, and anything but reading."""

    def __init__(self, app, key: bytes):
        self.app, self.key = app, key

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path.startswith("/cap/"):
            parts = path.split("/", 3)
            rest = "/" + (parts[3] if len(parts) > 3 else "")
            prefix = tree_of(rest)
            ok = (len(parts) > 3 and prefix is not None and hmac.compare_digest(parts[2], sign(self.key, prefix))
                  and environ.get("REQUEST_METHOD") in ("GET", "HEAD"))
            if not ok:
                start_response("403 Forbidden", [("Content-Type", "text/plain")])
                return [b"this link grants nothing (kb web was restarted with a new token?)\n"]
            environ["PATH_INFO"] = rest
            environ["kb.cap"] = prefix
        return self.app(environ, start_response)
